"""Run the approved calendar-year 2000 benchmark from verified cached data."""

import argparse
import csv
import io
import json
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import checkpoint_payload, json_bytes, load_inputs, save_checkpoint, utc_string
from colab_stage_03_monthly_2000 import PHASES, preflight as july_preflight, window_statistics
from colab_stage_03_pilot_raw_audit import cached_pardig
from colab_stage_03_test_batch_2000 import LAYOUT, STORE, assess_basin, coordinate_window, load_cached_inputs, sha256
from colab_stage_03_window_sensitivity import STANDARD_UTC_OFFSETS_H
from src.data.pilot_processing import (
    CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, TOLERANCE_MM, compare_rows, index_basin_dates,
)


ROOT = Path(__file__).resolve().parents[1]
STEM = "stage_03_annual_2000"
FIRST, END = date(2000, 1, 1), date(2001, 1, 1)
DAY = timedelta(days=1)
FIRST_BOUNDARY = FIRST - DAY
BLOCK_EDGES = (FIRST_BOUNDARY, date(2000, 4, 1), date(2000, 7, 1), date(2000, 10, 1), END)
BLOCKS = dict(zip(BLOCK_EDGES[:-1], BLOCK_EDGES[1:], strict=True))
GAUGES = sorted(PILOT_GAUGES)
JULY = date(2000, 7, 1)
REQUIRED_RAIN = ("daymet_precip_mm", "pardig_right_mm", "pardig_trapezoid_mm", "pardig_local_standard_mm")


def padded_grid(first, end):
    first_minute = (first - ORIGIN_DATE).days * MINUTES_PER_DAY
    last_minute = (end - ORIGIN_DATE).days * MINUTES_PER_DAY - min(STANDARD_UTC_OFFSETS_H.values()) * 60
    return range(first_minute, last_minute + CADENCE_MINUTES, CADENCE_MINUTES)


def preflight(paths, report):
    # Reuse the July coordinate receipt and identity checks. Recompute the required keys for this scope.
    required = padded_grid(FIRST_BOUNDARY, END)
    report["coordinate_preflight"] = coordinates = {
        "first_required_utc": utc_string(required[0]), "last_required_utc": utc_string(required[-1]),
        "required_frames": len(required),
    }
    july_cache = {}
    try:
        inventory, _, objects, _, july_manifest = july_preflight(paths, july_cache)
    finally:
        coordinates.update({key: value for key, value in july_cache.get("coordinate_preflight", {}).items()
                            if key not in coordinates})
    raw = ROOT / paths["pardig_raw"]
    time_meta = json.loads((raw / "zarr_metadata/zarr/time/zarr.json").read_bytes())
    chunk_size, = time_meta["chunk_grid"]["configuration"]["chunk_shape"]
    chunk_minutes = chunk_size * CADENCE_MINUTES
    keys = [f"time/c/{index}" for index in range(required[0] // chunk_minutes, required[-1] // chunk_minutes + 1)]
    coordinates["required_keys"] = keys
    if keys != [record["key"] for record in objects] or coordinates["provider_bytes_needed"] != 0:
        raise ValueError("The annual window requires time coordinates outside the verified zero-byte cache plan.")

    sources, _, _, _, _ = load_inputs(paths)
    cache_paths = [raw / tile["local_path"] for tile in sources["tiles"]]
    for receipt in sources["camels_sources"]:
        member = ROOT / paths["camels_raw"] / receipt["member"]
        cache_paths.extend((member, member.with_name(member.name + ".provenance.json")))
    report["missing_cached_inputs"] = [str(path.relative_to(ROOT)) for path in cache_paths if not path.is_file()]
    if report["missing_cached_inputs"]:
        raise FileNotFoundError("Required rainfall or CAMELS cache files are missing. See missing_cached_inputs.")

    july_path = ROOT / paths["outputs"] / "tables" / "stage_03_monthly_2000.json"
    july_bytes = july_path.read_bytes()
    july = json.loads(july_bytes)
    if july["status"] != "passed" or july["counts"]["actual_basin_days"] != 155 or july["archive_download_bytes"]:
        raise ValueError("A verified July monthly benchmark is required for comparison.")
    csv_reference = ROOT / paths["processed"] / "stage_03_monthly_2000.csv"
    if str(csv_reference.relative_to(ROOT)) != july["storage"]["daily_csv_path"]:
        raise ValueError("The verified July daily table path differs from the expected path.")
    july_csv = read_verified(csv_reference, july["storage"]["daily_csv_sha256"])
    manifest = {
        "operation": STEM, "gauges": GAUGES, "archive_download_budget_bytes": 0,
        "first_predictor_label": FIRST.isoformat(), "end_label_exclusive": END.isoformat(),
        "block_edges": [edge.isoformat() for edge in BLOCK_EDGES],
        "coordinate_keys": keys, "coordinate_sha256": july_manifest["coordinate_sha256"],
        "inventory_sha256": july_manifest["inventory_sha256"],
        "source_manifest_sha256": sha256(json_bytes(sources)),
        "july_monthly_report_sha256": sha256(july_bytes), "july_monthly_csv_sha256": sha256(july_csv),
        "processing_code_sha256": {
            **july_manifest["processing_code_sha256"],
            "notebooks/colab_stage_03_annual_2000.py": sha256(Path(__file__).read_bytes()),
        },
    }
    return manifest, inventory, objects, required, july_csv


def shard_path(directory, block, gauge):
    return directory / block.isoformat() / f"{gauge}.json"


def run_phase(phase, paths, manifest_sha, result):
    manifest, inventory, objects, required, _ = preflight(paths, result)
    if sha256(json_bytes(manifest)) != manifest_sha:
        raise ValueError("Source identities or benchmark code changed between phases.")
    directory = ROOT / paths["interim"] / STEM / manifest_sha
    candidate_blocks = [FIRST_BOUNDARY] if phase == "checkpoint" else list(BLOCKS)
    todo = {}
    for block in candidate_blocks:
        for gauge in GAUGES:
            key = f"{block}/{gauge}"
            path = shard_path(directory, block, gauge)
            if phase != "rebuild" and path.is_file():
                payload = checkpoint_payload(path, manifest_sha, gauge)
                if payload["rows"][0]["window_start"] != block.isoformat():
                    raise ValueError(f"Checkpoint belongs to a different date block: {key}.")
                result["reused_shards"].append(key)
                result["shard_sha256"][key] = sha256(json_bytes(payload))
            else:
                todo.setdefault(block, []).append(gauge)
    if not todo:
        return
    raw, plan, extraction, camels = load_cached_inputs(paths, inventory, result)

    def load_window(raw_path, store, layout, _, chunk_shape, decode_chunk):
        if (store, layout) != (STORE, LAYOUT):
            raise ValueError("The rainfall cache layout differs from the verified plan.")
        return coordinate_window(raw_path, objects, required, chunk_shape, decode_chunk, result)

    load_started = perf_counter()
    tables = ROOT / paths["outputs"] / "tables"
    (window,), cells = cached_pardig(raw, tables, plan, extraction, result, window_loader=load_window)
    result["decode_and_slice_wall_seconds"] = round(perf_counter() - load_started, 3)
    by_gauge = {basin["gauge_id"]: basin for basin in plan["basins"]}
    for block, gauges in todo.items():
        started = perf_counter()
        grid = padded_grid(block, BLOCKS[block])
        offset = (grid[0] - required[0]) // CADENCE_MINUTES
        slots = slice(offset, offset + len(grid))
        minutes = window[1][slots]
        block_cells = {key: [series[0][slots]] for key, series in cells.items()}
        checkpoint_bytes = 0
        for gauge in gauges:
            payload = assess_basin(by_gauge[gauge], camels[gauge], minutes, block_cells,
                                   first_day=block, days=(BLOCKS[block] - block).days)
            key = f"{block}/{gauge}"
            result["shard_sha256"][key] = sha256(json_bytes(payload))
            if phase != "rebuild":
                path = shard_path(directory, block, gauge)
                save_checkpoint(path, manifest_sha, payload)
                checkpoint_bytes += path.stat().st_size
        result["blocks_processed"].append({
            "start_label": block.isoformat(), "end_label_exclusive": BLOCKS[block].isoformat(),
            "num_gauges_built": len(gauges), "coordinate_frames": len(minutes),
            "processing_and_checkpoint_wall_seconds": round(perf_counter() - started, 3),
            "checkpoint_bytes_written": checkpoint_bytes,
        })


def worker(phase, paths, manifest_sha):
    started = perf_counter()
    result = {"phase": phase, "status": "passed", "archive_download_bytes": 0, "tiles": [],
              "reused_shards": [], "shard_sha256": {}, "blocks_processed": []}
    try:
        run_phase(phase, paths, manifest_sha, result)
    except Exception as error:
        result.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
    result["resources"] = {"wall_seconds": round(perf_counter() - started, 3),
                           "peak_rss_bytes": process_peak_rss_bytes(),
                           "rainfall_tiles_decoded": len(result["tiles"]),
                           "compressed_rainfall_bytes_for_decode": sum(tile["compressed_bytes"] for tile in result["tiles"]),
                           "rainfall_bytes_decoded": sum(tile["decoded_bytes"] for tile in result["tiles"])}
    print(json.dumps(result, allow_nan=False))


def summarize(rows, july_csv, report):
    index = index_basin_dates(rows, "date_label", PILOT_GAUGES)
    expected_dates = [FIRST_BOUNDARY + day * DAY for day in range((END - FIRST_BOUNDARY).days)]
    if set(index) != {(gauge, label) for gauge in GAUGES for label in expected_dates}:
        raise ValueError("The daily keys do not cover the approved annual scope and leading boundary exactly.")

    boundaries = {scope: [] for scope in ("prior_year_to_2000", "2000_to_next_year")}
    leap_day = {label: [] for label in ("2000-02-28", "2000-02-29")}
    gauges = []
    daily = []
    for gauge in GAUGES:
        possible = Counter()
        eligible_flags = {scope: Counter() for scope in ("prior_year_to_2000", "within_2000", "2000_to_next_year")}
        observed_flags = Counter()
        missing = {field: [] for field in (*REQUIRED_RAIN, "discharge_ft3_s", "target_discharge_ft3_s")}
        for label in expected_dates:
            row = index[gauge, label]
            successor = label + DAY
            if row["target_date_label"] != successor.isoformat():
                raise ValueError(f"Non-successor target label at {gauge} {label}.")
            target = index.get((gauge, successor))
            if target and any(row[f"target_discharge_{field}"] != target[f"discharge_{field}"]
                              for field in ("ft3_s", "qc")):
                raise ValueError(f"Successor discharge does not match the same gauge at {gauge} {label}.")
            if target and row["target_discharge_present"] != target["discharge_row_present"]:
                raise ValueError(f"Successor discharge row status differs at {gauge} {label}.")
            scope = "within_2000"
            if label == FIRST_BOUNDARY:
                scope = "prior_year_to_2000"
            elif successor == END:
                scope = "2000_to_next_year"
            possible[scope] += 1
            missing_for_pair = [field for field in ("daymet_precip_mm", "pardig_right_mm", "target_discharge_ft3_s")
                                if row[field] is None]
            if (row["eligible_common_next_day_pair"] != (not missing_for_pair)
                    or row["eligible_with_local_standard"] != (not missing_for_pair and row["pardig_local_standard_mm"] is not None)):
                raise ValueError(f"Rainfall or discharge availability disagrees with pair eligibility at {gauge} {label}.")
            pair = {
                "gauge_id": gauge, "predictor_date_label": row["date_label"], "target_date_label": row["target_date_label"],
                "eligible": row["eligible_common_next_day_pair"], "eligible_with_shift": row["eligible_with_local_standard"],
                "target_discharge_qc": row["target_discharge_qc"],
                "target_discharge_present": row["target_discharge_present"],
                "missing_predictor_or_target_fields": missing_for_pair,
            }
            if pair["eligible"]:
                eligible_flags[scope][row["target_discharge_qc"]] += 1
            if scope in boundaries:
                boundaries[scope].append(pair)
            if row["date_label"] in leap_day:
                leap_day[row["date_label"]].append(pair)
            if label == FIRST_BOUNDARY:
                continue
            observed_flags[row["discharge_qc"] or "missing row"] += 1
            for field in missing:
                if row[field] is None:
                    missing[field].append(row["date_label"])
            daily.append({**row, "pair_scope": scope})
        gauges.append({"gauge_id": gauge, "observed_discharge_flags": dict(observed_flags),
                       "possible_pairs_by_scope": dict(possible),
                       "eligible_target_flags_by_scope": {scope: dict(flags) for scope, flags in eligible_flags.items()},
                       "missing_by_predictor_date": missing})

    reproduced = compare_july(daily, july_csv)
    report["july_reproduction"] = {"matched_basin_days": reproduced}
    report["leap_day_pairs"] = leap_day
    report["year_boundary_pairs"] = boundaries
    report["gauges"] = gauges
    annual_pairs = Counter(row["pair_scope"] for row in daily if row["eligible_common_next_day_pair"])
    report["counts"] = {
        "expected_basin_days": (END - FIRST).days * len(GAUGES), "unique_basin_days": len(daily),
        "duplicate_basin_days": 0,
        "daymet_rows_present": sum(row["daymet_row_present"] for row in daily),
        "discharge_rows_present": sum(row["discharge_row_present"] for row in daily),
        "same_day_discharge_available": sum(row["discharge_ft3_s"] is not None for row in daily),
        "target_discharge_available": sum(row["target_discharge_ft3_s"] is not None for row in daily),
        "complete_rainfall_basin_days": {field: sum(row[field] is not None for row in daily) for field in REQUIRED_RAIN},
        "common_daymet_and_utc_basin_days": sum(all(row[field] is not None for field in REQUIRED_RAIN[:2]) for row in daily),
        "expected_possible_within_year_pairs": ((END - FIRST).days - 1) * len(GAUGES),
        "eligible_within_year_pairs": annual_pairs["within_2000"],
        "eligible_within_year_pairs_with_shift": sum(row["eligible_with_local_standard"] for row in daily
                                                     if row["pair_scope"] == "within_2000"),
        "expected_possible_pairs_per_year_edge": len(GAUGES),
        "eligible_prior_year_to_2000_pairs": sum(pair["eligible"] for pair in boundaries["prior_year_to_2000"]),
        "eligible_2000_to_next_year_pairs": annual_pairs["2000_to_next_year"],
        "leap_day_basin_days": sum(row["date_label"] == "2000-02-29" for row in daily),
    }
    changes = [{"gauge_id": row["gauge_id"], "date_label": row["date_label"],
                "utc_right_mm": row["pardig_right_mm"], "local_standard_right_mm": row["pardig_local_standard_mm"],
                "local_minus_utc_mm": row["pardig_local_standard_mm"] - row["pardig_right_mm"]}
               for row in daily if row["pardig_right_mm"] is not None and row["pardig_local_standard_mm"] is not None]
    report["window_sensitivity"] = window_statistics(changes)
    endpoint_differences = [abs(row["pardig_right_mm"] - row["pardig_trapezoid_mm"]) for row in daily
                            if row["pardig_right_mm"] is not None and row["pardig_trapezoid_mm"] is not None]
    report["utc_integration_sensitivity"] = {
        "common_basin_days": len(endpoint_differences),
        "changed_basin_days": sum(value > TOLERANCE_MM for value in endpoint_differences),
        "max_absolute_difference_mm": max(endpoint_differences, default=None),
        "comparison_tolerance_mm": TOLERANCE_MM,
    }
    for gauge in gauges:
        gauge["window_sensitivity"] = window_statistics([row for row in changes if row["gauge_id"] == gauge["gauge_id"]])
    return daily


def compare_july(rows, july_csv):
    # These two columns describe benchmark partitions rather than physical or source values.
    metadata_columns = {"window_start", "pair_scope"}
    reference_rows = list(csv.DictReader(io.StringIO(july_csv.decode())))
    reference = index_basin_dates(reference_rows, "date_label", PILOT_GAUGES)
    july_keys = {(gauge, JULY + day * DAY) for gauge in GAUGES for day in range(31)}
    if reference.keys() != july_keys:
        raise ValueError("Saved July table does not cover exactly the 155 expected keys.")
    annual = index_basin_dates([row for row in rows if row["date_label"].startswith("2000-07-")],
                              "date_label", PILOT_GAUGES)
    return compare_rows(
        {key: {column: value for column, value in row.items() if column not in metadata_columns}
         for key, row in annual.items()},
        {key: {column: value for column, value in row.items() if column not in metadata_columns}
         for key, row in reference.items()},
    )["matched_basin_dates"]


def run(paths, report):
    manifest, _, _, _, july_csv = preflight(paths, report)
    manifest_bytes = json_bytes(manifest)
    digest = sha256(manifest_bytes)
    directory = ROOT / paths["interim"] / STEM / digest
    write_atomic(directory / "manifest.json", manifest_bytes)
    report["manifest_sha256"] = digest
    phases = report["restart_phases"] = []
    for phase in PHASES:
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--phase", phase, "--manifest-sha", digest],
                                 capture_output=True, text=True)
        if process.returncode:
            report["phase_process_failure"] = {"phase": phase, "returncode": process.returncode, "stderr": process.stderr}
            raise RuntimeError(f"Annual {phase} worker stopped.")
        result = json.loads(process.stdout)
        phases.append(result)
        if result["status"] != "passed":
            raise RuntimeError(f"Annual {phase} worker stopped. See its structured diagnostics.")
    first, resume, rebuild = phases
    first_keys = {f"{FIRST_BOUNDARY}/{gauge}" for gauge in GAUGES}
    all_keys = {f"{block}/{gauge}" for block in BLOCKS for gauge in GAUGES}
    if (first["shard_sha256"].keys() != first_keys or resume["shard_sha256"].keys() != all_keys
            or not first_keys.issubset(resume["reused_shards"])
            or any(resume["shard_sha256"][key] != first["shard_sha256"][key] for key in first_keys)
            or resume["shard_sha256"] != rebuild["shard_sha256"]):
        raise ValueError("Resume or independent rebuild differs from the committed block payloads.")
    report["restart_verification"] = {"status": "passed", "matched_gauge_block_payloads": len(all_keys),
                                      "checkpoint_shards_reused": resume["reused_shards"]}
    for field in ("timestamp_chunks", "batch_timestamp_diagnostics", "chunk_boundary",
                  "verified_cached_camels_files_before_transfer", "verified_cached_rainfall_tiles_before_transfer"):
        report[field] = rebuild[field]

    shards = [shard_path(directory, block, gauge) for gauge in GAUGES for block in BLOCKS]
    rows = []
    for path in shards:
        payload = checkpoint_payload(path, digest, path.stem)
        if sha256(json_bytes(payload)) != resume["shard_sha256"][f"{path.parent.name}/{path.stem}"]:
            raise ValueError(f"Checkpoint changed after restart verification: {path}.")
        rows.extend(payload["rows"])
    daily = summarize(rows, july_csv, report)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(daily[0]))
    writer.writeheader()
    writer.writerows(daily)
    table = ROOT / paths["processed"] / f"{STEM}.csv"
    data = stream.getvalue().encode()
    write_atomic(table, data)
    read_verified(table, sha256(data))
    report["storage"] = {"daily_csv_path": str(table.relative_to(ROOT)), "daily_csv_bytes": len(data),
                         "daily_csv_sha256": sha256(data), "checkpoint_directory": str(directory.relative_to(ROOT)),
                         "checkpoint_bytes": sum(path.stat().st_size for path in shards), "manifest_bytes": len(manifest_bytes)}
    report["peak_worker_rss_bytes"] = max(result["resources"]["peak_rss_bytes"] for result in phases)
    missing_annual = any(any(basin["missing_by_predictor_date"].values()) for basin in report["gauges"])
    missing_prior_join = not all(pair["eligible_with_shift"] for pair in report["year_boundary_pairs"]["prior_year_to_2000"])
    report["status"] = "passed_with_coverage_gaps" if missing_annual or missing_prior_join else "passed"


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=PHASES)
    parser.add_argument("--manifest-sha")
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    paths, forecast = config["paths"], config["forecast"]
    if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
            or forecast["lead_days"] != 1 or forecast["last_weather_day_relative_to_issue"] != 0
            or forecast["issue_time_verified"]):
        raise ValueError("The benchmark requires the approved retrospective one-day label convention.")
    if args.phase:
        worker(args.phase, paths, args.manifest_sha)
        return
    report = {"operation": STEM, "schema_version": 1, "status": "running", "archive_download_bytes": 0,
              "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
              "study_frame": "Retrospective nominal next-day labels. Historical observation windows and reconstruction dependencies remain unresolved.",
              "units": {"pardig_source": "m/h instantaneous", "rainfall_depth": "mm", "discharge": "ft3/s",
                        "area_normalized_discharge": "mm/day using Daymet header area"}}
    started = perf_counter()
    try:
        run(paths, report)
    except Exception as error:
        report.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        name = f"{STEM}_failure.json" if report["status"] == "stopped" else f"{STEM}.json"
        output = ROOT / paths["outputs"] / "tables" / name
        write_report(output, report)
        print("Saved", output)
    fields = ("status", "counts", "coordinate_preflight", "chunk_boundary", "july_reproduction", "window_sensitivity",
              "restart_verification", "archive_download_bytes", "wall_seconds", "peak_worker_rss_bytes")
    print(json.dumps({field: report[field] for field in fields}, indent=2))


if __name__ == "__main__":
    main()
