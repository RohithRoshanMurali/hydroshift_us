"""Run the approved July 2000 monthly benchmark from verified cached objects."""

import argparse
import csv
import io
import json
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from math import fsum
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_benchmark_2004 import checkpoint_payload, json_bytes, save_checkpoint
from colab_stage_03_pilot_raw_audit import cached_pardig
from colab_stage_03_test_batch_2000 import (
    APPROVED, CAP, LAYOUT, STORE, assert_payload, assess_basin, coordinate_window, load_cached_inputs, sha256,
)
from colab_stage_03_window_sensitivity import STANDARD_UTC_OFFSETS_H
from src.data.pilot_processing import CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, ORIGIN_UTC, TOLERANCE_MM


ROOT = Path(__file__).resolve().parents[1]
FIRST = date(2000, 7, 1)
END = date(2000, 8, 1)
DAYS = (END - FIRST).days
STEM = "stage_03_monthly_2000"
PHASES = ("checkpoint", "resume", "rebuild")


def month_grid(offsets=STANDARD_UTC_OFFSETS_H):
    start = (FIRST - ORIGIN_DATE).days * MINUTES_PER_DAY
    end = (END - ORIGIN_DATE).days * MINUTES_PER_DAY - min(offsets.values()) * 60
    return range(start, end + CADENCE_MINUTES, CADENCE_MINUTES)


def preflight(paths, output):
    tables = ROOT / paths["outputs"] / "tables"
    inventory_bytes = (tables / "stage_03_tile_inventory.json").read_bytes()
    inventory = json.loads(inventory_bytes)
    previous_bytes = (tables / "stage_03_test_batch_2000.json").read_bytes()
    previous = json.loads(previous_bytes)
    if previous["status"] != "passed" or previous["inventory_sha256"] != sha256(inventory_bytes):
        raise ValueError("The verified short batch and approved inventory must match.")
    if sorted(basin["gauge_id"] for basin in inventory["gauges"]) != sorted(PILOT_GAUGES):
        raise ValueError("The inventory does not match the five approved development gauges.")
    required = month_grid()
    raw = ROOT / paths["pardig_raw"]
    metadata_bytes = (raw / "zarr_metadata/zarr/time/zarr.json").read_bytes()
    if sha256(metadata_bytes) != inventory["source_hashes"]["time_zarr_metadata"]:
        raise ValueError("The cached time grid metadata differs from the inventory.")
    chunk_size, = json.loads(metadata_bytes)["chunk_grid"]["configuration"]["chunk_shape"]
    chunk_ids = range(required[0] // (CADENCE_MINUTES * chunk_size), required[-1] // (CADENCE_MINUTES * chunk_size) + 1)
    by_key = {record["key"]: record for record in inventory["time_coordinate_objects"]}
    keys = [f"time/c/{index}" for index in chunk_ids]
    if any(key not in APPROVED or key not in by_key for key in keys):
        raise ValueError(f"The padded month requires objects outside the verified coordinate cache plan: {keys}.")
    objects = [by_key[key] for key in keys]
    receipts = {record["key"]: record for record in previous["coordinates_objects"]}
    missing = []
    for record in objects:
        key = record["key"]
        relative = f"zarr_chunks/{LAYOUT}/{key}"
        if ((record["size_bytes"], record["generation"], record["md5_base64"]) != APPROVED[key]
                or record["url"] != f"{STORE}/{key}" or record["local_path"] != relative):
            raise ValueError(f"The cached object manifest is inconsistent for {key}.")
        path = raw / relative
        if not path.is_file():
            missing.append(record)
            continue
        data = path.read_bytes()
        assert_payload(data, record)
        if receipts[key]["sha256"] != sha256(data) or receipts[key]["generation"] != record["generation"]:
            raise ValueError(f"The cached object differs from the verified short-batch receipt for {key}.")
    missing_bytes = sum(record["size_bytes"] for record in missing)
    output["coordinate_preflight"] = {
        "required_keys": keys, "verified_cached_objects": len(objects) - len(missing),
        "missing_keys": [record["key"] for record in missing], "provider_bytes_needed": missing_bytes,
        "provider_bytes_cached": sum(record["size_bytes"] for record in objects) - missing_bytes,
        "first_required_utc": (ORIGIN_UTC + timedelta(minutes=required[0])).isoformat(),
        "last_required_utc": (ORIGIN_UTC + timedelta(minutes=required[-1])).isoformat(),
        "required_frames": len(required),
    }
    if len(missing) > 2 or missing_bytes > CAP:
        raise ValueError("Missing coordinate objects exceed the approved monthly object or byte limit.")
    if missing:
        raise FileNotFoundError("Previously verified coordinate objects are missing from the mounted cache. See coordinate preflight.")
    code = (Path(__file__).resolve(), ROOT / "notebooks/colab_stage_03_test_batch_2000.py",
            ROOT / "notebooks/colab_stage_03_pilot_raw_audit.py", ROOT / "notebooks/colab_stage_03_window_sensitivity.py",
            ROOT / "src/data/pilot_processing.py")
    manifest = {
        "operation": STEM, "gauges": sorted(PILOT_GAUGES), "predictor_first_label": FIRST.isoformat(),
        "predictor_end_exclusive": END.isoformat(), "archive_byte_cap": CAP,
        "archive_payload_plan_bytes": 0, "coordinate_keys": keys, "station_utc_offset_hours": STANDARD_UTC_OFFSETS_H,
        "coordinate_sha256": {key: receipts[key]["sha256"] for key in keys},
        "inventory_sha256": sha256(inventory_bytes), "short_batch_report_sha256": sha256(previous_bytes),
        "processing_code_sha256": {str(path.relative_to(ROOT)): sha256(path.read_bytes()) for path in code},
    }
    return inventory, previous, objects, required, manifest


def phase_run(name, paths, expected_sha, result):
    inventory, _, objects, required, manifest = preflight(paths, result)
    if sha256(json_bytes(manifest)) != expected_sha:
        raise ValueError("Monthly inputs or processing code changed between phases.")
    directory = ROOT / paths["interim"] / STEM / expected_sha
    cached, todo = {}, []
    for gauge in sorted(PILOT_GAUGES):
        path = directory / f"{gauge}.json"
        if name != "rebuild" and path.is_file():
            cached[gauge] = checkpoint_payload(path, expected_sha, gauge)
        else:
            todo.append(gauge)
    result["reused_gauges"] = sorted(cached)
    if name == "checkpoint":
        todo = todo[:1]
    if todo:
        raw, plan, extraction, camels = load_cached_inputs(paths, inventory, result)

        def window_loader(raw_path, store, layout, _, chunk_shape, decode_chunk):
            if (store, layout) != (STORE, LAYOUT):
                raise ValueError("The rainfall cache layout differs from the approved layout.")
            return coordinate_window(raw_path, objects, required, chunk_shape, decode_chunk, result)

        tables = ROOT / paths["outputs"] / "tables"
        (window,), series = cached_pardig(raw, tables, plan, extraction, result, window_loader=window_loader)
        by_gauge = {basin["gauge_id"]: basin for basin in plan["basins"]}
        for gauge in todo:
            cached[gauge] = assess_basin(by_gauge[gauge], camels[gauge], window[1], series, first_day=FIRST, days=DAYS)
            if name != "rebuild":
                save_checkpoint(directory / f"{gauge}.json", expected_sha, cached[gauge])
            result["built_gauges"].append(gauge)
    result["shard_sha256"] = {gauge: sha256(json_bytes(payload)) for gauge, payload in sorted(cached.items())}


def worker(name, paths, manifest_sha):
    started = perf_counter()
    result = {"phase": name, "status": "passed", "archive_download_bytes": 0, "tiles": [], "built_gauges": []}
    try:
        phase_run(name, paths, manifest_sha, result)
    except Exception as error:
        result.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
    result["resources"] = {
        "wall_seconds": round(perf_counter() - started, 3), "peak_rss_bytes": process_peak_rss_bytes(),
        "cached_rainfall_tiles_read": len(result["tiles"]),
        "compressed_rainfall_bytes_read": sum(tile["compressed_bytes"] for tile in result["tiles"]),
        "rainfall_bytes_decoded": sum(tile["decoded_bytes"] for tile in result["tiles"]),
    }
    print(json.dumps(result, allow_nan=False))


def summarize(gauges, previous, report):
    rows = []
    expected_dates = {(FIRST + timedelta(days=day)).isoformat() for day in range(DAYS)}
    diagnostics, boundary, changes = [], [], []
    same_day_flags = Counter()
    target_flags = {"within_july": Counter(), "july_to_august": Counter()}
    for basin in gauges:
        gauge = basin["gauge_id"]
        daily = basin["rows"]
        if len(daily) != DAYS or {row["date_label"] for row in daily} != expected_dates:
            raise ValueError(f"Missing or duplicated July daily keys for {gauge}.")
        gauge_counts = Counter(within_july=0, july_to_august=0)
        gauge_changes = []
        missing = {"daymet": [], "pardig_utc": [], "pardig_shifted": [], "same_day_discharge": [], "target_discharge": []}
        for row in daily:
            label = date.fromisoformat(row["date_label"])
            target = date.fromisoformat(row["target_date_label"])
            if row["gauge_id"] != gauge or target != label + timedelta(days=1):
                raise ValueError(f"Invalid same-gauge successor join at {gauge}, {label}.")
            scope = "within_july" if target < END else "july_to_august"
            eligible = row["eligible_common_next_day_pair"]
            if eligible:
                gauge_counts[scope] += 1
                target_flags[scope][row["target_discharge_qc"]] += 1
            if scope == "july_to_august":
                boundary.append({"gauge_id": gauge, "predictor_date_label": row["date_label"],
                                 "target_date_label": row["target_date_label"], "eligible": eligible,
                                 "target_discharge_qc": row["target_discharge_qc"]})
            same_day_flags[row["discharge_qc"] or "missing"] += 1
            for name, field in (("daymet", "daymet_precip_mm"), ("pardig_utc", "pardig_right_mm"),
                                ("pardig_shifted", "pardig_local_standard_mm"), ("same_day_discharge", "discharge_ft3_s"),
                                ("target_discharge", "target_discharge_ft3_s")):
                if row[field] is None:
                    missing[name].append(row["date_label"])
            if row["pardig_right_mm"] is not None and row["pardig_local_standard_mm"] is not None:
                gauge_changes.append({"gauge_id": gauge, "date_label": row["date_label"],
                                      "utc_right_mm": row["pardig_right_mm"],
                                      "local_standard_right_mm": row["pardig_local_standard_mm"],
                                      "local_minus_utc_mm": row["pardig_local_standard_mm"] - row["pardig_right_mm"]})
            rows.append({**row, "pair_scope": scope})
        changes.extend(gauge_changes)
        diagnostics.append({"gauge_id": gauge, "counts": basin["counts"], "eligible_pairs_by_scope": dict(gauge_counts),
                            "missing_by_predictor_date": missing, "source_rate_diagnostics_utc": basin["source_rate_diagnostics_utc"],
                            "polygon_coverage": basin["polygon_coverage"], "native_cells": basin["native_cells"],
                            "window_sensitivity": window_statistics(gauge_changes)})
    keyed = {(row["gauge_id"], row["date_label"]): row for row in rows}
    if len(rows) != DAYS * len(PILOT_GAUGES) or len(keyed) != len(rows):
        raise ValueError("Monthly daily keys do not match the approved gauge-day scope.")
    short_rows = [row for basin in previous["gauges"] for row in basin["rows"]]
    for old in short_rows:
        updated = keyed[old["gauge_id"], old["date_label"]]
        if any(updated[field] != value for field, value in old.items() if field != "window_start"):
            raise ValueError(f"The new month does not reproduce short-batch values for {old['gauge_id']} {old['date_label']}.")
    from_short = Counter((row["date_label"], row["target_date_label"]) for row in short_rows
                         if row["eligible_common_next_day_pair"])
    if from_short != {("2000-07-23", "2000-07-24"): 5, ("2000-07-24", "2000-07-25"): 5, ("2000-07-25", "2000-07-26"): 5}:
        raise ValueError("The verified short-batch pair dates differ from the reference record.")
    report["short_batch_reproduction"] = {
        "matched_rows": len(short_rows), "both_labels_in_july_23_to_25": 10, "pairs_targeting_july_26": 5,
        "date_pairs": [{"predictor": first, "target": second, "pairs": count} for (first, second), count in sorted(from_short.items())],
    }
    counts = {field: sum(g["counts"][field] for g in diagnostics) for field in diagnostics[0]["counts"]}
    counts.update({
        "unique_basin_days": len(keyed), "duplicate_basin_days": 0,
        "common_daymet_and_utc_pardig_basin_days": sum(row["daymet_precip_mm"] is not None and row["pardig_right_mm"] is not None for row in rows),
        "expected_possible_within_july_pairs": (DAYS - 1) * len(PILOT_GAUGES),
        "eligible_within_july_pairs": sum(target_flags["within_july"].values()),
        "possible_july_to_august_pairs": len(PILOT_GAUGES),
        "eligible_july_to_august_pairs": sum(target_flags["july_to_august"].values()),
    })
    report["counts"] = counts
    report["discharge_qc"] = {"observed_july_flags": dict(same_day_flags),
                              "eligible_targets_by_scope": {scope: dict(flags) for scope, flags in target_flags.items()}}
    report["july_to_august_pairs"] = boundary
    report["gauges"] = diagnostics
    report["window_sensitivity"] = window_statistics(changes)
    return rows


def window_statistics(changes):
    deltas = [item["local_minus_utc_mm"] for item in changes]
    count = len(deltas)
    return {
        "common_pardig_basin_days": count,
        "changed_basin_days": sum(abs(delta) > TOLERANCE_MM for delta in deltas),
        "utc_right_total_mm": fsum(row["utc_right_mm"] for row in changes) if count else None,
        "local_standard_total_mm": fsum(row["local_standard_right_mm"] for row in changes) if count else None,
        "mean_absolute_change_mm": fsum(abs(delta) for delta in deltas) / count if count else None,
        "mean_signed_change_mm": fsum(deltas) / count if count else None,
        "largest_absolute_daily_change": max(changes, key=lambda item: abs(item["local_minus_utc_mm"]), default=None),
        "comparison_tolerance_mm": TOLERANCE_MM,
    }


def run_month(paths, report):
    _, previous, _, _, manifest = preflight(paths, report)
    manifest_bytes = json_bytes(manifest)
    manifest_sha = sha256(manifest_bytes)
    directory = ROOT / paths["interim"] / STEM / manifest_sha
    write_atomic(directory / "manifest.json", manifest_bytes)
    report["manifest_sha256"] = manifest_sha
    phases = report["restart_phases"] = []
    for phase in PHASES:
        proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--phase", phase,
                               "--manifest-sha", manifest_sha], capture_output=True, text=True, check=False)
        if proc.returncode:
            report["phase_process_failure"] = {"phase": phase, "returncode": proc.returncode, "stderr": proc.stderr}
            raise RuntimeError(f"Monthly benchmark {phase} subprocess stopped.")
        result = json.loads(proc.stdout)
        phases.append(result)
        if result["status"] != "passed":
            raise RuntimeError(f"Monthly benchmark {phase} failed. See restart phase diagnostics.")
    first, resume, rebuilt = phases
    if not first["shard_sha256"] or any(gauge not in resume["reused_gauges"] or resume["shard_sha256"].get(gauge) != digest
                                       for gauge, digest in first["shard_sha256"].items()):
        raise ValueError("Resume did not preserve the committed first-phase checkpoints.")
    if set(resume["shard_sha256"]) != PILOT_GAUGES or resume["shard_sha256"] != rebuilt["shard_sha256"]:
        raise ValueError("Resumed and independently rebuilt monthly payloads differ.")
    report["restart_verification"] = {"status": "passed", "matched_gauge_payloads": len(rebuilt["shard_sha256"]),
                                      "checkpoint_gauges_reused": resume["reused_gauges"]}
    report["timestamp_chunks"] = rebuilt["timestamp_chunks"]
    report["batch_timestamp_diagnostics"] = rebuilt["batch_timestamp_diagnostics"]
    report["chunk_boundary"] = rebuilt["chunk_boundary"]
    report["rainfall_tiles_reused"] = len(rebuilt["tiles"])
    report["cached_camels_files_reused"] = rebuilt["verified_cached_camels_files_before_transfer"]
    gauges = [checkpoint_payload(directory / f"{gauge}.json", manifest_sha, gauge) for gauge in sorted(PILOT_GAUGES)]
    rows = summarize(gauges, previous, report)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    csv_path = ROOT / paths["processed"] / f"{STEM}.csv"
    data = buffer.getvalue().encode()
    write_atomic(csv_path, data)
    if sha256(csv_path.read_bytes()) != sha256(data):
        raise ValueError("The published monthly CSV checksum differs from the computed table.")
    report["storage"] = {"daily_csv_path": str(csv_path.relative_to(ROOT)), "daily_csv_bytes": len(data),
                         "daily_csv_sha256": sha256(data), "checkpoint_directory": str(directory.relative_to(ROOT)),
                         "checkpoint_bytes": sum((directory / f"{gauge}.json").stat().st_size for gauge in PILOT_GAUGES),
                         "manifest_bytes": len(manifest_bytes)}
    report["peak_worker_rss_bytes"] = max(phase["resources"]["peak_rss_bytes"] for phase in phases)
    report["status"] = ("passed_with_coverage_gaps" if any(any(basin["missing_by_predictor_date"].values())
                                                            for basin in report["gauges"]) else "passed")


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=PHASES)
    parser.add_argument("--manifest-sha")
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    paths, forecast = config["paths"], config["forecast"]
    if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
            or forecast["lead_days"] != 1 or forecast["issue_time_verified"]):
        raise ValueError("The monthly benchmark is approved for retrospective nominal one-day joins.")
    if args.phase:
        worker(args.phase, paths, args.manifest_sha)
        return
    report = {"operation": STEM, "schema_version": 1, "status": "running", "archive_download_bytes": 0,
              "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
              "study_frame": "Retrospective nominal next-day calendar labels. Historical observation windows and reconstruction dependencies remain unresolved."}
    started = perf_counter()
    try:
        run_month(paths, report)
    except Exception as error:
        report.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        name = f"{STEM}_failure.json" if report["status"] == "stopped" else f"{STEM}.json"
        output = ROOT / paths["outputs"] / "tables" / name
        write_report(output, report)
        print("Saved", output)
    fields = ("status", "counts", "coordinate_preflight", "chunk_boundary", "window_sensitivity", "restart_verification",
              "archive_download_bytes", "wall_seconds", "peak_worker_rss_bytes")
    print(json.dumps({field: report[field] for field in fields}, indent=2))


if __name__ == "__main__":
    main()
