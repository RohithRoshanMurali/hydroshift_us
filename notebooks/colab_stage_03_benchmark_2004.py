"""Run the approved five-gauge 2004 benchmark using only existing archive bytes."""

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
from collections import Counter
from datetime import date, timedelta
from functools import partial
from itertools import pairwise
from math import fsum, isclose, isfinite
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_pilot_raw_audit import cached_pardig
from colab_stage_03_window_sensitivity import STANDARD_UTC_OFFSETS_H, summarize_window
from src.data.pilot_processing import (
    CADENCE_MINUTES, CAP_TOLERANCE_MM_H, MINUTES_PER_DAY, ORIGIN_DATE, ORIGIN_UTC, RATE_CAP_MM_H, TOLERANCE_MM, compare_rows,
    index_basin_dates, integrate_rates, integrate_window, merge_basin, verify_cell_weights, weighted_basin_rate,
)


ROOT = Path(__file__).resolve().parents[1]
START = date(2004, 1, 1)
END = date(2005, 1, 1)
ONE_DAY = timedelta(days=1)
FIRST_LABEL = START - ONE_DAY
END_OF_EXTENDED_WINDOW = END + ONE_DAY
YEAR_DAYS = (END - START).days
EXTENDED_DAYS = (END_OF_EXTENDED_WINDOW - FIRST_LABEL).days
TIME_CHUNK = 3
STEM = "stage_03_benchmark_2004"


def json_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_inputs(paths):
    tables = ROOT / paths["outputs"] / "tables"
    verification_payload = (tables / "stage_03_processing_check.json").read_bytes()
    verification = json.loads(verification_payload)
    if verification["status"] != "passed":
        raise ValueError("A passed Task 03.3 processing report is required.")
    alignment = json.loads(read_verified(
        tables / "stage_03_alignment_check.json",
        verification["reproduced_reports"]["stage_03_alignment_check"]["reference_sha256"],
    ))
    comparison_path = tables / "stage_02_pilot_comparison.json"
    comparison_sha = alignment["inputs_sha256"][str(comparison_path.relative_to(ROOT))]
    comparison = json.loads(read_verified(comparison_path, comparison_sha))
    source_hashes = comparison["source_reports_sha256"]
    plan = json.loads(read_verified(tables / "stage_02_pardig_pilot_plan.json", source_hashes["pardig_pilot_plan"]))
    archive = json.loads(read_verified(tables / "stage_02_pardig_pilot_extract.json", source_hashes["pardig_pilot_extract"]))
    camels = json.loads(read_verified(tables / "stage_02_camels_pilot_audit.json", source_hashes["camels_pilot_audit"]))
    if archive["plan_sha256"] != source_hashes["pardig_pilot_plan"]:
        raise ValueError("Tile extraction and approved spatial plan differ.")
    if len(plan["basins"]) != 5 or {basin["gauge_id"] for basin in plan["basins"]} != PILOT_GAUGES:
        raise ValueError("Expected only the five approved development gauges.")
    files = {(item["gauge_id"], item["kind"]): item for item in camels["series_sources"]}
    for basin in plan["basins"]:
        if basin["population"] != "development only":
            raise ValueError("Benchmark source plan contains a gauge outside development.")
        for kind in ("daymet", "discharge"):
            member, _ = basin["source_members"][kind]
            if member != files[basin["gauge_id"], kind]["member"]:
                raise ValueError("CAMELS member and prior source-audit receipt disagree.")
    (time_source,) = [item for item in archive["time_sources"] if item["local_path"].endswith(f"/time/c/{TIME_CHUNK}")]
    time_metadata = tables / "stage_02_pardig_metadata_probe.json"
    code_paths = (
        "notebooks/colab_stage_03_benchmark_2004.py", "notebooks/colab_stage_03_pilot_raw_audit.py",
        "notebooks/colab_stage_03_window_sensitivity.py", "notebooks/colab_stage_02_pilot_compare.py",
        "notebooks/colab_camels_pilot_audit.py", "notebooks/colab_pardig_pilot_extract.py",
        "notebooks/colab_pardig_sample.py", "src/data/pilot_processing.py",
    )
    manifest = {
        "schema_version": 1, "gauges": sorted(PILOT_GAUGES), "start_label": START.isoformat(),
        "end_label_exclusive": END.isoformat(), "adjacent_boundary_labels": [FIRST_LABEL.isoformat(), END.isoformat()],
        "mode": "retrospective", "nominal_lead_days": 1, "archive_download_budget_bytes": 0,
        "station_utc_offset_hours": STANDARD_UTC_OFFSETS_H, "time_source": time_source,
        "time_metadata_receipt_sha256": sha256(time_metadata.read_bytes()), "pilot_comparison_sha256": comparison_sha,
        "source_reports_sha256": source_hashes, "processing_receipt_sha256": sha256(verification_payload),
        "processing_code_sha256": {path: sha256((ROOT / path).read_bytes()) for path in code_paths},
        "precipitation_metadata_sha256": archive["precipitation_metadata_sha256"],
        "tiles": [{key: tile[key] for key in ("url", "local_path", "generation", "sha256", "compressed_bytes")}
                  for tile in archive["tiles"]],
        "camels_sources": camels["series_sources"],
    }
    return manifest, plan, archive, files, comparison


def missing_cache(paths, manifest):
    raw_pardig = ROOT / paths["pardig_raw"]
    raw_camels = ROOT / paths["camels_raw"]
    relative_precipitation = Path(manifest["tiles"][0]["local_path"]).parts[1]
    required = [raw_pardig / "zarr_metadata/zarr/time/zarr.json",
                raw_pardig / "zarr_metadata" / relative_precipitation / "precipitation/zarr.json",
                raw_pardig / manifest["time_source"]["local_path"]]
    required.extend(raw_pardig / tile["local_path"] for tile in manifest["tiles"])
    for receipt in manifest["camels_sources"]:
        member = raw_camels / receipt["member"]
        required.extend((member, member.with_name(member.name + ".provenance.json")))
    return sorted(str(path.relative_to(ROOT)) for path in required if not path.is_file())


def utc_string(minute):
    return (ORIGIN_UTC + timedelta(minutes=minute)).isoformat()


def cadence_diagnostics(minutes, expected):
    observed = set(minutes)
    expected_set = set(expected)
    missing = sorted(expected_set - observed)
    extra = observed - expected_set
    return {
        "expected_frames": len(expected), "decoded_frames": len(minutes),
        "missing_timestamps": len(missing), "duplicate_timestamps": len(minutes) - len(observed),
        "off_grid_or_unexpected_timestamps": len(extra),
        "out_of_order_steps": sum(right < left for left, right in pairwise(minutes)),
        "missing_timestamp_examples_utc": [utc_string(minute) for minute in missing[:5]],
        "first_timestamp_utc": utc_string(minutes[0]) if minutes else None,
        "last_timestamp_utc": utc_string(minutes[-1]) if minutes else None,
    }


def benchmark_time_window(raw, store, layout, extraction, chunk_shape, decode_chunk, *, report):
    metadata = json.loads((raw / "zarr_metadata/zarr/time/zarr.json").read_bytes())
    attrs = metadata["attributes"]
    if (attrs.get("units") != "minutes since 1999-01-01 00:00:00" or attrs.get("calendar") != "proleptic_gregorian"
            or metadata["data_type"] != "int64"):
        raise ValueError("Cached coordinate calendar, time units or storage type changed.")
    size, = chunk_shape(metadata)
    (receipt,) = [item for item in extraction["time_sources"] if item["url"] == f"{store}/time/c/{TIME_CHUNK}"]
    relative = f"zarr_chunks/{layout}/time/c/{TIME_CHUNK}"
    if relative != receipt["local_path"]:
        raise ValueError("Unexpected cached time object path.")
    coordinates = decode_chunk(read_verified(raw / relative, receipt["sha256"]), metadata).tolist()
    first_index = TIME_CHUNK * size
    grid = range(first_index * CADENCE_MINUTES, (first_index + size) * CADENCE_MINUTES, CADENCE_MINUTES)
    first = (FIRST_LABEL - ORIGIN_DATE).days * MINUTES_PER_DAY
    last = (END_OF_EXTENDED_WINDOW - ORIGIN_DATE).days * MINUTES_PER_DAY - min(STANDARD_UTC_OFFSETS_H.values()) * 60
    requested = range(first, last + CADENCE_MINUTES, CADENCE_MINUTES)
    actual = [minute for minute in coordinates if first <= minute <= last]
    report["coordinates"] = {"object": receipt, "cached_chunk": cadence_diagnostics(coordinates, grid),
                             "required_window": cadence_diagnostics(actual, requested)}
    if coordinates != list(grid) or actual != list(requested):
        raise ValueError("Cached UTC coordinates are incomplete or off-grid. See coordinate diagnostics.")
    slots = slice(first // CADENCE_MINUTES, last // CADENCE_MINUTES + 1)
    return [(FIRST_LABEL, actual, slots)]


def add_targets(rows, gauge):
    indexed = index_basin_dates(rows, "date_label", {gauge})
    for (_, label), row in indexed.items():
        target_label = label + ONE_DAY
        target = indexed.get((gauge, target_label), {})
        flow = target.get("discharge_ft3_s")
        rainfall = row["daymet_precip_mm"] is not None and row["pardig_right_mm"] is not None
        same_year = START <= label < END and START <= target_label < END
        row.update({
            "target_date_label": target_label.isoformat(),
            "target_discharge_row_present": target.get("discharge_row_present", False),
            "target_discharge_ft3_s": flow,
            "target_discharge_qc": target.get("discharge_qc"),
            "target_flow_depth_mm_day": target.get("flow_depth_mm_day_using_daymet_area"),
            "target_within_2004": START <= target_label < END,
            "common_rain_available": rainfall,
            "eligible_with_adjacent_year": rainfall and flow is not None,
            "eligible_common_2004": same_year and rainfall and flow is not None,
            "eligible_with_shift_2004": same_year and rainfall and flow is not None
            and row["pardig_local_standard_mm"] is not None,
        })


def integrate_basin(minutes, cells, weights, standard_offset):
    frames_per_day = MINUTES_PER_DAY // CADENCE_MINUTES
    frames = zip(*cells, strict=True)
    rates, coverage = zip(*(weighted_basin_rate(frame, weights) for frame in frames), strict=True)
    utc_days, shifted = [], {}
    for offset in range(EXTENDED_DAYS):
        label = FIRST_LABEL + offset * ONE_DAY
        start_index = offset * frames_per_day
        stop_index = start_index + frames_per_day
        section = slice(start_index, stop_index + 1)
        start, stop = minutes[start_index], minutes[stop_index]
        right, trapezoid = integrate_rates(minutes[section], rates[section], start, stop)
        if right is not None and trapezoid is not None:
            endpoint_difference = (rates[stop_index] - rates[start_index]) * CADENCE_MINUTES / 120
            if not isclose(right - trapezoid, endpoint_difference, rel_tol=0, abs_tol=TOLERANCE_MM):
                raise ValueError(f"Right-endpoint and trapezoidal depths disagree with the endpoint rule at {label}.")
        utc_days.append({
            "date_utc": label.isoformat(), "pardig_right_mm": right, "pardig_trapezoid_mm": trapezoid,
            "valid_right_frames_of_96": sum(rate is not None for rate in rates[start_index + 1:stop_index + 1]),
            "minimum_valid_area_fraction_at_right_endpoints": min(coverage[start_index + 1:stop_index + 1]),
        })
        local_start = start - standard_offset * 60
        local_depth, local_coverage = integrate_window(minutes, rates, coverage, local_start)
        shifted[label.isoformat()] = {
            "pardig_local_standard_mm": local_depth,
            "local_minimum_valid_area_fraction": local_coverage,
            "local_window_start_utc": utc_string(local_start),
            "local_window_end_utc": utc_string(local_start + MINUTES_PER_DAY),
        }
    limits = {"missing_or_nonfinite_cell_samples": 0, "negative_cell_samples": 0,
              "above_reported_cap_samples": 0, "max_cell_rate_mm_h": None}
    for cell in cells:
        finite = [rate for rate in cell if rate is not None and isfinite(rate)]
        limits["missing_or_nonfinite_cell_samples"] += len(cell) - len(finite)
        limits["negative_cell_samples"] += sum(rate < 0 for rate in finite)
        limits["above_reported_cap_samples"] += sum(rate > RATE_CAP_MM_H + CAP_TOLERANCE_MM_H for rate in finite)
        if finite:
            previous = limits["max_cell_rate_mm_h"]
            limits["max_cell_rate_mm_h"] = max(max(finite), previous) if previous is not None else max(finite)
    return utc_days, shifted, limits


def build_basin(paths, basin, receipts, minutes, series):
    from colab_camels_pilot_audit import verified_series
    from colab_stage_02_pilot_compare import indexed_camels

    gauge = basin["gauge_id"]
    sources = {}
    for kind in ("daymet", "discharge"):
        member, size = basin["source_members"][kind]
        sources[kind], provenance = verified_series(ROOT / paths["camels_raw"], member, size, None)
        if provenance["sha256"] != receipts[gauge, kind]["sha256"]:
            raise ValueError(f"CAMELS cached bytes differ from the saved receipt for {gauge} {kind}.")
    area, daymet, discharge = indexed_camels(sources["daymet"], sources["discharge"], gauge)
    coverage = verify_cell_weights(basin)
    indices = [(cell["latitude_index"], cell["longitude_index"]) for cell in basin["cell_weights"]]
    weights = [cell["weight"] for cell in basin["cell_weights"]]
    utc_days, shifted, limits = integrate_basin(minutes, [series[key][0] for key in indices], weights,
                                                STANDARD_UTC_OFFSETS_H[gauge])
    rows = merge_basin(gauge, [{"start_date_utc": FIRST_LABEL.isoformat(), "days": utc_days}], daymet, discharge, area,
                       window_starts=(FIRST_LABEL,), window_days=EXTENDED_DAYS)
    for row in rows:
        row.update(shifted[row["date_label"]])
    add_targets(rows, gauge)
    return {"gauge_id": gauge, "footprint": basin["footprint"], "cells": len(indices),
            "spatial_overlap_fraction": coverage, "weight_sum": sum(weights), "rate_quality": limits, "rows": rows}


def checkpoint_payload(path, manifest_sha, gauge):
    envelope = json.loads(path.read_bytes())
    payload = envelope["payload"]
    if (envelope["manifest_sha256"] != manifest_sha or payload["gauge_id"] != gauge
            or envelope["payload_sha256"] != sha256(json_bytes(payload))):
        raise ValueError(f"Checkpoint integrity failure for {gauge} at {path.name}.")
    return payload


def save_checkpoint(path, manifest_sha, basin):
    write_atomic(path, json_bytes({"manifest_sha256": manifest_sha,
                                   "payload_sha256": sha256(json_bytes(basin)), "payload": basin}))


def run_phase(phase, paths, expected_manifest_sha, result):
    manifest, plan, archive, receipts, _ = load_inputs(paths)
    manifest_sha = sha256(json_bytes(manifest))
    if manifest_sha != expected_manifest_sha:
        raise ValueError("Benchmark inputs or processing code changed between phases.")
    result["missing_cache"] = missing_cache(paths, manifest)
    if result["missing_cache"]:
        raise FileNotFoundError("Required cached objects or receipts are missing. See missing_cache.")
    directory = ROOT / paths["interim"] / STEM / manifest_sha
    staged = {}
    builds = []
    for basin in plan["basins"]:
        gauge = basin["gauge_id"]
        path = directory / f"{gauge}.json"
        if phase != "rebuild" and path.is_file():
            staged[gauge] = checkpoint_payload(path, manifest_sha, gauge)
        else:
            builds.append(basin)
    result["reused_gauges"] = sorted(staged)
    if phase == "checkpoint":
        builds = builds[:1]
    if builds:
        tables = ROOT / paths["outputs"] / "tables"
        windows, series = cached_pardig(ROOT / paths["pardig_raw"], tables, plan, archive, result,
                                       window_loader=partial(benchmark_time_window, report=result))
        (_, minutes, _), = windows
        for basin in builds:
            gauge = basin["gauge_id"]
            payload = build_basin(paths, basin, receipts, minutes, series)
            staged[gauge] = payload
            if phase != "rebuild":
                save_checkpoint(directory / f"{gauge}.json", manifest_sha, payload)
            result["built_gauges"].append(gauge)
    result["shard_sha256"] = {gauge: sha256(json_bytes(payload)) for gauge, payload in sorted(staged.items())}


def worker(phase, paths, manifest_sha):
    result = {"phase": phase, "status": "passed", "archive_download_bytes": 0, "built_gauges": [], "tiles": []}
    started = perf_counter()
    peak_start = process_peak_rss_bytes()
    try:
        run_phase(phase, paths, manifest_sha, result)
    except Exception as error:
        result["status"] = "failed"
        result["error"] = {"type": type(error).__name__, "message": str(error)}
    result["resources"] = {
        "wall_seconds": round(perf_counter() - started, 3),
        "peak_rss_bytes_at_start": peak_start,
        "peak_rss_bytes_at_end": process_peak_rss_bytes(),
        "compressed_pardig_bytes_read": sum(tile["compressed_bytes"] for tile in result["tiles"]),
        "total_pardig_bytes_decoded": sum(tile["decoded_bytes"] for tile in result["tiles"]),
    }
    print(json.dumps(result, allow_nan=False))


def compare_pilot(paths, comparison, rows):
    with io.StringIO(read_verified(ROOT / comparison["table"], comparison["table_sha256"]).decode("utf-8")) as content:
        saved = index_basin_dates((row for row in csv.DictReader(content) if row["date_label"].startswith("2004-")),
                                  "date_label", PILOT_GAUGES)
    if len(saved) != 14 * len(PILOT_GAUGES):
        raise ValueError("The saved 2004 pilot must include 14 days for each approved gauge.")
    by_date = index_basin_dates(rows, "date_label", PILOT_GAUGES)
    rebuilt = {}
    for key, saved_row in saved.items():
        rebuilt[key] = {field: by_date[key][field] for field in saved_row}
        # The stored 14-day pilot and this benchmark have different run-window labels.
        rebuilt[key]["window_start"] = saved_row["window_start"]
    return compare_rows(rebuilt, saved)


def summarize_basin(basin):
    gauge, rows = basin["gauge_id"], basin["rows"]
    index = index_basin_dates(rows, "date_label", {gauge})
    expected = {(gauge, FIRST_LABEL + day * ONE_DAY) for day in range(EXTENDED_DAYS)}
    if index.keys() != expected:
        raise ValueError(f"Daily source dates do not cover the planned year and boundary labels for {gauge}.")
    annual = [row for (_, label), row in index.items() if START <= label < END]
    counts = {"expected_source_basin_days": YEAR_DAYS, "published_rows": len(annual),
              "eligible_2004_pair_candidates": YEAR_DAYS - 1}
    counts.update({field: sum(bool(row[field]) for row in annual) for field in (
        "daymet_row_present", "discharge_row_present", "common_rain_available", "eligible_common_2004",
        "eligible_with_shift_2004",
    )})
    missing = {}
    for field in ("daymet_precip_mm", "pardig_right_mm", "pardig_trapezoid_mm", "pardig_local_standard_mm",
                  "discharge_ft3_s"):
        missing[field] = [row["date_label"] for row in annual if row[field] is None]
        counts[f"available_{field}"] = len(annual) - len(missing[field])
    missing["target_discharge_ft3_s_within_2004"] = [row["target_date_label"] for row in annual
                                                   if row["target_within_2004"] and row["target_discharge_ft3_s"] is None]
    counts["available_next_day_targets_within_2004"] = YEAR_DAYS - 1 - len(missing["target_discharge_ft3_s_within_2004"])
    periods = {}
    for name, predictor in (("2003_to_2004", FIRST_LABEL), ("2004_to_2005", END - ONE_DAY),
                            ("feb28_to_feb29", date(2004, 2, 28)), ("feb29_to_mar1", date(2004, 2, 29))):
        row = index[gauge, predictor]
        expected_target = index[gauge, predictor + ONE_DAY]
        if (row["target_date_label"] != expected_target["date_label"]
                or row["target_discharge_ft3_s"] != expected_target["discharge_ft3_s"]
                or row["target_discharge_qc"] != expected_target["discharge_qc"]):
            raise ValueError(f"Nominal target does not agree with the exact boundary date for {gauge}.")
        periods[name] = {
            "predictor_date_label": row["date_label"], "target_date_label": row["target_date_label"],
            "predictor_utc_endpoint_count": row["pardig_valid_right_frames_of_96"],
            "predictor_daymet_present": row["daymet_row_present"],
            "predictor_pardig_utc_mm": row["pardig_right_mm"],
            "predictor_pardig_local_standard_mm": row["pardig_local_standard_mm"],
            "target_daymet_present": expected_target["daymet_row_present"],
            "target_discharge_present": row["target_discharge_row_present"],
            "target_discharge_qc": row["target_discharge_qc"], "target_discharge_ft3_s": row["target_discharge_ft3_s"],
            "eligible_across_boundary": row["eligible_with_adjacent_year"],
            "eligible_in_annual_pairs": row["eligible_common_2004"],
        }
    shifted_comparison = []
    for row in annual:
        utc, shifted = row["pardig_right_mm"], row["pardig_local_standard_mm"]
        shifted_comparison.append({
            "date_label": row["date_label"], "utc_right_mm": utc, "local_standard_right_mm": shifted,
            "local_minus_utc_mm": shifted - utc if utc is not None and shifted is not None else None,
            "exclusion_reason": None if row["eligible_with_shift_2004"] else "outside_common_2004_support",
        })
    sensitivity = summarize_window(shifted_comparison)
    return annual, {
        "gauge_id": gauge, "footprint": basin["footprint"], "cells": basin["cells"], "weight_sum": basin["weight_sum"],
        "spatial_overlap_fraction": basin["spatial_overlap_fraction"], "decoded_cell_sample_quality": basin["rate_quality"],
        "counts": counts, "missing_dates_by_source": missing, "duplicate_daily_keys": 0,
        "target_qc_on_common_pairs": dict(Counter(row["target_discharge_qc"] for row in annual
                                                  if row["eligible_common_2004"])),
        "boundary_and_leap_checks": periods, "shifted_window_sensitivity": sensitivity,
    }, shifted_comparison


def benchmark_summary(basins, report):
    rows, summaries, changes = [], [], []
    for basin in basins:
        annual, summary, sensitivity = summarize_basin(basin)
        rows.extend(annual)
        summaries.append(summary)
        changes.extend({"gauge_id": basin["gauge_id"], **item} for item in sensitivity if item["exclusion_reason"] is None)
    if len(index_basin_dates(rows, "date_label", PILOT_GAUGES)) != YEAR_DAYS * len(PILOT_GAUGES):
        raise ValueError("Benchmark did not retain one daily row per approved gauge and 2004 date.")
    report["counts"] = {key: sum(basin["counts"][key] for basin in summaries) for key in summaries[0]["counts"]}
    report["target_qc_on_common_pairs"] = dict(Counter(row["target_discharge_qc"] for row in rows
                                                      if row["eligible_common_2004"]))
    report["basins"] = summaries
    report["sensitivity"] = {
        "common_eligible_basin_days": len(changes),
        "changed_depth_dates": sum(abs(item["local_minus_utc_mm"]) > TOLERANCE_MM for item in changes),
        "comparison_tolerance_mm": TOLERANCE_MM,
        "mean_absolute_change_mm": fsum(abs(item["local_minus_utc_mm"]) for item in changes) / len(changes) if changes else None,
        "mean_signed_change_mm": fsum(item["local_minus_utc_mm"] for item in changes) / len(changes) if changes else None,
        "largest_absolute_daily_change": max(changes, key=lambda item: abs(item["local_minus_utc_mm"]), default=None),
        "gauges_with_changed_peak_date": sum(item["shifted_window_sensitivity"]["utc_peak"]["dates"]
                                            != item["shifted_window_sensitivity"]["local_standard_peak"]["dates"]
                                            for item in summaries),
    }
    return rows


def run_benchmark(paths, report):
    manifest, _, _, _, comparison = load_inputs(paths)
    report["missing_cache"] = missing_cache(paths, manifest)
    if report["missing_cache"]:
        raise FileNotFoundError("Required cached objects or receipts are missing. See missing_cache.")
    manifest_sha = sha256(json_bytes(manifest))
    report["manifest_sha256"] = manifest_sha
    directory = ROOT / paths["interim"] / STEM / manifest_sha
    write_atomic(directory / "manifest.json", json_bytes(manifest))
    phases = {}
    for name in ("checkpoint", "resume", "rebuild"):
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--phase", name,
                                  "--manifest-sha", manifest_sha], capture_output=True, text=True, check=False)
        if process.returncode:
            report["phase_process_failure"] = {"phase": name, "returncode": process.returncode, "stderr": process.stderr}
            raise RuntimeError(f"Benchmark {name} process terminated.")
        result = json.loads(process.stdout)
        phases[name] = result
        report["restart_phases"] = list(phases.values())
        if result["status"] != "passed":
            raise RuntimeError(f"Benchmark {name} phase stopped. See its diagnostics.")
    checkpoint, resumed, rebuilt = (phases[name] for name in ("checkpoint", "resume", "rebuild"))
    for gauge, digest in checkpoint["shard_sha256"].items():
        if gauge not in resumed["reused_gauges"] or resumed["shard_sha256"].get(gauge) != digest:
            raise ValueError(f"A completed shard was not reused unchanged for {gauge}.")
    if set(resumed["shard_sha256"]) != PILOT_GAUGES or resumed["shard_sha256"] != rebuilt["shard_sha256"]:
        raise ValueError("Independent rebuild and resumed output have different gauge payloads.")
    report["restart_verification"] = {"status": "passed", "matched_gauge_payloads": len(rebuilt["shard_sha256"]),
                                      "checkpoint_gauges_reused": resumed["reused_gauges"],
                                      "gauges_rebuilt_from_cache_for_verification": rebuilt["built_gauges"]}
    report["coordinates"] = rebuilt["coordinates"]
    basins = [checkpoint_payload(directory / f"{gauge}.json", manifest_sha, gauge) for gauge in sorted(PILOT_GAUGES)]
    annual = benchmark_summary(basins, report)
    report["pilot_reproduction"] = compare_pilot(paths, comparison, annual)
    buffer = io.StringIO(newline="")
    columns = list(annual[0])
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(annual)
    daily_csv = ROOT / paths["processed"] / f"{STEM}.csv"
    payload = buffer.getvalue().encode("utf-8")
    write_atomic(daily_csv, payload)
    stored = read_verified(daily_csv, sha256(payload))
    report["storage"] = {
        "daily_csv_path": str(daily_csv.relative_to(ROOT)), "daily_csv_bytes": len(stored), "daily_csv_sha256": sha256(stored),
        "checkpoint_directory": str(directory.relative_to(ROOT)),
        "checkpoint_bytes": sum((directory / f"{gauge}.json").stat().st_size for gauge in PILOT_GAUGES),
        "manifest_bytes": (directory / "manifest.json").stat().st_size,
    }
    report["status"] = "passed_with_coverage_gaps" if any(
        any(basin["missing_dates_by_source"].values())
        or any(not boundary["eligible_across_boundary"] for boundary in basin["boundary_and_leap_checks"].values())
        for basin in report["basins"]
    ) else "passed"


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("checkpoint", "resume", "rebuild"))
    parser.add_argument("--manifest-sha")
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    paths = config["paths"]
    forecast = config["forecast"]
    if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
            or forecast["lead_days"] != 1 or forecast["issue_time_verified"]):
        raise ValueError("This benchmark requires a retrospective one-day calendar-label lead.")
    if args.phase:
        worker(args.phase, paths, args.manifest_sha)
        return
    report = {"operation": STEM, "schema_version": 1, "status": "running", "archive_download_bytes": 0,
              "benchmark_year": 2004, "lead_days": 1, "timing": "Retrospective nominal labels. Source windows and reconstruction dependencies unresolved.",
              "measurement_units": {"source_pardig_rate": "m/h", "weighted_rate": "mm/h", "daily_pardig_depth": "mm",
                                    "source_daymet_daily_precipitation": "mm/day", "source_discharge": "ft^3/s",
                                    "discharge_depth_using_daymet_header_area": "mm/day"},
              "wider_extraction_proposal": "Inventory verified unique tiles and endpoint coverage before costing a wider batch. Decode by tile, checkpoint partial results, and apply the same integrity and coverage checks to all batches."}
    started = perf_counter()
    try:
        run_benchmark(paths, report)
    except Exception as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        suffix = "_failure" if report["status"] == "failed" else ""
        path = ROOT / paths["outputs"] / "tables" / f"{STEM}{suffix}.json"
        write_report(path, report)
        print("Saved", path)
    print(json.dumps({"status": report["status"], "counts": report["counts"], "sensitivity": report["sensitivity"],
                      "restart_verification": report["restart_verification"], "wall_seconds": report["wall_seconds"],
                      "archive_download_bytes": report["archive_download_bytes"]}, indent=2))


if __name__ == "__main__":
    main()
