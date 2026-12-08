"""Construct the authorized 1999–2014 dataset for the five development gauges."""

import argparse
import csv
import io
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from math import isfinite
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import json_bytes, load_inputs, utc_string
from colab_stage_03_gap_recovery import (
    BASELINE as PARTIAL_BASELINE, STEM as CORE_RECOVERY, check_object, reopened_recovery,
)
from colab_stage_03_multiyear_2000_2004 import (
    COMMON_DAYMET, DAYMET_FIELDS, GAUGES, HISTORY_FIELDS, PAD, PARDIG_FIELDS, RAIN_FIELDS, build_table,
    coverage, csv_bytes, daymet_weather, extract_new, sensitivity, validate_coordinates,
)
from colab_stage_03_test_batch_2000 import load_cached_inputs, sha256
from pardig_full_period_transfer import APPROVED, CAP, approved_objects, fetch_coordinates
from src.data.multiyear_coverage import DAY, add_history_availability, calendar_labels, minute
from src.data.pilot_processing import CADENCE_MINUTES, discharge_depth


ROOT = Path(__file__).resolve().parents[1]
STEM = "stage_03_full_period_1999_2014"
FIRST, END = date(1999, 1, 1), date(2015, 1, 1)
CORE_FIRST, CORE_END = date(2000, 1, 1), date(2005, 1, 1)
DATES = calendar_labels(FIRST, END)
CORE_REPORT_SHA256 = "c408cf1b8d94d50df71c446e0cb84a1d704001aedaa2c07a9acbf9721d5d0c75"
SEASONS = ("DJF", "MAM", "JJA", "SON")
MAGNITUDES = ("dry_0", "positive_below_1", "1_to_below_10", "10_to_below_25", "25_to_below_50", "50_or_more", "utc_missing")


def new_windows():
    return [(date(year, 1, 1), date(year + 1, 1, 1), minute(date(year, 1, 1)), minute(date(year + 1, 1, 1)) + PAD)
            for year in range(FIRST.year, END.year) if not CORE_FIRST.year <= year < CORE_END.year]


def preflight(paths):
    raw = ROOT / paths["pardig_raw"]
    tables = ROOT / paths["outputs"] / "tables"
    accepted = json.loads(read_verified(tables / f"{CORE_RECOVERY}.json", CORE_REPORT_SHA256))
    if accepted["status"] != "passed" or accepted["coverage"]["eligible_within_block_pairs_all_windows"] != 9130:
        raise ValueError("The accepted recovered core is required.")
    inventory_path = tables / f"{CORE_RECOVERY}_inventory_1999_2014.json"
    data = read_verified(inventory_path, accepted["storage"]["outputs"][str(inventory_path.relative_to(ROOT))]["sha256"])
    inventory = json.loads(data)
    objects = inventory["coordinate_objects"]
    records = approved_objects(objects)
    if (inventory["gauges"] != GAUGES or inventory["first_label"] != FIRST.isoformat()
            or inventory["last_label_inclusive"] != (END - DAY).isoformat()
            or inventory["padded_last_utc_inclusive"] != utc_string(minute(END) + PAD)
            or [item["key"] for item in objects] != [f"time/c/{index}" for index in range(11)]
            or {item["key"] for item in inventory["missing_coordinate_objects"]} != APPROVED.keys()
            or inventory["missing_coordinate_provider_bytes"] != CAP):
        raise ValueError("The accepted archive inventory differs from the authorized period or population.")
    provider_path = tables / "stage_03_tile_inventory.json"
    provider_digest = json.loads((tables / "stage_03_test_batch_2000.json").read_bytes())["inventory_sha256"]
    provider = json.loads(read_verified(provider_path, provider_digest))
    current_metadata = read_verified(raw / "zarr_metadata/zarr/time/zarr.json", provider["source_hashes"]["time_zarr_metadata"])
    metadata = json.loads(current_metadata)
    size, = metadata["chunk_grid"]["configuration"]["chunk_shape"]
    if (size != 54_786 or metadata["data_type"] != "int64"
            or metadata["attributes"]["calendar"] != "proleptic_gregorian"
            or metadata["attributes"]["units"] != "minutes since 1999-01-01 00:00:00"):
        raise ValueError("Unexpected coordinate metadata.")
    for index, item in enumerate(objects):
        start = index * size * CADENCE_MINUTES
        stop = (index + 1) * size * CADENCE_MINUTES - CADENCE_MINUTES
        if (item["nominal_first_utc"], item["nominal_last_utc"]) != (utc_string(start), utc_string(stop)):
            raise ValueError(f"Inventory coordinate limits disagree with the provider grid: {item['key']}.")
        if item["key"] not in APPROVED:
            content = read_verified(raw / item["local_path"], item["sha256"])
            check_object(content, item)
    return raw, tables, accepted, inventory, records, provider, metadata


def load_core(paths, accepted, camels, weather):
    path = Path(paths["processed"]) / f"{PARTIAL_BASELINE}_recovered.csv"
    digest = accepted["storage"]["outputs"][str(path)]["sha256"]
    original = read_verified(ROOT / path, digest)
    rain = {}
    for row in csv.DictReader(io.StringIO(original.decode())):
        key = (row["gauge_id"], date.fromisoformat(row["date_label"]))
        if key in rain or key[0] not in GAUGES or not CORE_FIRST <= key[1] < CORE_END:
            raise ValueError(f"Invalid or duplicated recovered core key: {key}.")
        rain[key] = {field: float(row[field]) for field in PARDIG_FIELDS}
        rain[key]["pardig_valid_right_frames_of_96"] = int(row["pardig_valid_right_frames_of_96"])
        rain[key]["pardig_provenance"] = row["pardig_provenance"]
    expected = {(gauge, label) for gauge in GAUGES for label in calendar_labels(CORE_FIRST, CORE_END)}
    if rain.keys() != expected:
        raise ValueError("The recovered core basin-date coverage has changed.")
    core = build_table(rain, camels, weather)
    if csv_bytes(core) != original:
        raise ValueError("The current CAMELS files and accepted rainfall values do not reproduce the core CSV.")
    return core, digest


def complete_inventory(raw, inventory):
    result = []
    for index, record in enumerate(inventory["coordinate_objects"]):
        data = (raw / record["local_path"]).read_bytes()
        check_object(data, record)
        digest = sha256(data)
        if "sha256" in record and digest != record["sha256"]:
            raise ValueError(f"A verified cached coordinate object changed: {record['key']}.")
        first = index * 54_786 * CADENCE_MINUTES
        result.append({**record, "sha256": digest, "first_minute": first,
                       "last_minute": first + (54_786 - 1) * CADENCE_MINUTES, "cache_status": "cached_verified"})
    return {**inventory, "operation": f"{STEM}_inventory", "coordinate_objects": result,
            "verified_cached_coordinate_objects": result, "missing_coordinate_objects": [],
            "required_coordinate_keys": [item["key"] for item in result], "missing_coordinate_provider_bytes": 0,
            "authorized_transfer_keys": list(APPROVED), "authorized_cumulative_archive_bytes": CAP}


def validate_full_coordinates(raw, inventory, metadata, decoder):
    check = validate_coordinates(raw, inventory, metadata, decoder)
    if len(check["chunk_boundaries"]) != 10 or any(seam["status"] != "verified" or seam["interval_minutes"] != CADENCE_MINUTES
                                                   for seam in check["chunk_boundaries"]):
        raise ValueError("The full study scope requires all ten chunk boundaries.")
    first, last = minute(FIRST), minute(END) + PAD
    frames = sum((min(last, item["last_minute"]) - max(first, item["first_minute"])) // CADENCE_MINUTES + 1
                 for item in inventory["coordinate_objects"]
                 if max(first, item["first_minute"]) <= min(last, item["last_minute"]))
    expected = (last - first) // CADENCE_MINUTES + 1
    if frames != expected:
        raise ValueError("The full-period coordinate grid is incomplete.")
    return {**check, "required_first_utc": utc_string(first), "required_last_utc": utc_string(last),
            "required_frames": expected, "verified_frames": frames}


def extract_blocks(raw, tables, plan, extraction, windows, directory, digest, report, *, resume_only=False):
    result = {}
    for window in windows:
        block = {}
        payloads = extract_new(raw, tables, plan, extraction, [window], directory, digest, block, resume_only=resume_only)
        report[str(window[0])] = block
        for (_, gauge), payload in payloads.items():
            for row in payload["rows"]:
                key = (gauge, date.fromisoformat(row["date_label"]))
                if key in result:
                    raise ValueError(f"Overlapping year checkpoints: {key}.")
                result[key] = row
    return result


def restart_checkpoint_hashes(blocks):
    return {key: digest for info in blocks.values() for key, digest in info["payload_sha256"].items()}


def new_row(gauge, label, rain, camels, weather):
    area, daymet, discharge = camels
    successor = label + DAY
    hour, precipitation = daymet.get(label, (None, None))
    met = weather.get(label, dict.fromkeys(DAYMET_FIELDS))
    if (label in daymet) != (label in weather) or met["daymet_precip_mm"] != precipitation:
        raise ValueError(f"Daymet meteorology and precipitation sources disagree: {gauge} {label}.")
    flow, flag = discharge.get(label, (None, None))
    target, target_flag = discharge.get(successor, (None, None))
    return {
        "gauge_id": gauge, "date_label": label, "daymet_row_present": label in daymet, "daymet_source_hour": hour,
        "daymet_area_m2": area, **met, "daymet_weather_complete": all(met[field] is not None for field in COMMON_DAYMET),
        **{field: rain[field] for field in PARDIG_FIELDS}, "pardig_provenance": "full_period_cache_extraction",
        "discharge_row_present": label in discharge, "discharge_ft3_s": flow, "discharge_qc": flag,
        "flow_depth_mm_day_using_daymet_area": None if flow is None else discharge_depth(flow, area),
        "target_date_label": successor, "target_discharge_present": successor in discharge,
        "target_discharge_ft3_s": target, "target_discharge_qc": target_flag,
        "target_flow_depth_mm_day": None if target is None else discharge_depth(target, area),
    }


def assemble(core, rain, camels, weather):
    reference = {(row["gauge_id"], row["date_label"]): row for row in core}
    required = {(gauge, label) for gauge in GAUGES for label in DATES}
    if reference.keys() & rain.keys() or (reference.keys() | rain.keys()) != required:
        raise ValueError("New checkpoint coverage must complement the core exactly.")
    rows = []
    for gauge in GAUGES:
        series = []
        for label in DATES:
            key = (gauge, label)
            row = reference[key].copy() if key in reference else new_row(gauge, label, rain[key], camels[gauge], weather[gauge])
            row["target_within_block"] = row["target_date_label"] < END
            row["common_rain_available"] = row["daymet_precip_mm"] is not None and row["pardig_right_mm"] is not None
            eligible = (row["target_within_block"] and row["common_rain_available"]
                        and row["daymet_weather_complete"] and row["target_discharge_ft3_s"] is not None)
            row["eligible_within_block"] = eligible
            row["eligible_within_block_all_windows"] = eligible and all(row[field] is not None for field in RAIN_FIELDS)
            series.append(row)
        add_history_availability(series)
        rows.extend(series)
    return rows


def verify_core_preservation(before, after):
    after_core = [row for row in after if CORE_FIRST <= row["date_label"] < CORE_END]
    history_changes = Counter()
    scope_changes = Counter()
    untouched = 0
    scope_fields = {"target_within_block", "eligible_within_block", "eligible_within_block_all_windows"}
    for prior, current in zip(before, after_core, strict=True):
        changes = {name for name in prior if prior[name] != current[name]}
        allowed = set(HISTORY_FIELDS)
        if prior["target_date_label"] == CORE_END:
            allowed.update(scope_fields)
        if changes - allowed or any(current[field] < prior[field] for field in HISTORY_FIELDS):
            raise ValueError(f"An accepted core value changed at {prior['gauge_id']} {prior['date_label']}.")
        history_changes.update(changes.intersection(HISTORY_FIELDS))
        scope_changes.update(changes.intersection(scope_fields))
        untouched += not changes
    return {"core_basin_days_verified": len(before), "fully_unchanged_rows": untouched,
            "derived_history_field_changes": dict(history_changes),
            "relative_period_edge_field_changes": dict(scope_changes)}


def rainfall_magnitude(depth):
    if depth is None:
        return "utc_missing"
    if depth == 0:
        return "dry_0"
    for ceiling, label in zip((1, 10, 25, 50), MAGNITUDES[1:5], strict=True):
        if depth < ceiling:
            return label
    return "50_or_more"


def validate_rows(rows):
    indexed = {(row["gauge_id"], row["date_label"]): row for row in rows}
    if len(rows) != len(indexed) or indexed.keys() != {(gauge, label) for gauge in GAUGES for label in DATES}:
        raise ValueError("The daily table has missing or duplicate basin-date keys.")
    transitions = defaultdict(list)
    for row in rows:
        gauge, label, target = row["gauge_id"], row["date_label"], row["target_date_label"]
        successor = indexed.get((gauge, target))
        if target != label + DAY or (successor and (
            row["target_discharge_ft3_s"], row["target_discharge_qc"], row["target_discharge_present"]
        ) != (successor["discharge_ft3_s"], successor["discharge_qc"], successor["discharge_row_present"])):
            raise ValueError(f"Successor mismatch: {gauge} {label}.")
        for field in ("daymet_precip_mm", *RAIN_FIELDS):
            if row[field] is not None and (not isfinite(row[field]) or row[field] < 0):
                raise ValueError(f"Invalid rainfall depth: {gauge} {label} {field}.")
        if row["pardig_right_mm"] is not None and (
            row["pardig_valid_right_frames_of_96"] != 96 or row["pardig_minimum_valid_area_fraction"] != 1
        ):
            raise ValueError(f"Incomplete support for a UTC rainfall depth: {gauge} {label}.")
        if row["pardig_local_standard_mm"] is not None and row["local_minimum_valid_area_fraction"] != 1:
            raise ValueError(f"Incomplete support for a shifted rainfall depth: {gauge} {label}.")
        if label.year != target.year or (label.month, label.day) == (2, 29) or (target.month, target.day) == (2, 29):
            transitions[f"{label}_to_{target}"].append(
                {"gauge_id": gauge, "target_discharge_qc": row["target_discharge_qc"],
                 "inside_period": row["target_within_block"], "eligible": row["eligible_within_block"],
                 "all_variants": row["eligible_within_block_all_windows"]})
    return dict(transitions)


def diagnostics(rows):
    subsets = defaultdict(list)
    for row in rows:
        date_label = row["date_label"]
        keys = (
            ("catchment", row["gauge_id"]), ("year", str(date_label.year)),
            ("season", SEASONS[(date_label.month % 12) // 3]),
            ("archive_era", "1999_2007" if date_label.year < 2008 else "2008_2014"),
            ("utc_depth_class_mm", rainfall_magnitude(row["pardig_right_mm"])),
        )
        for group in keys:
            subsets[group].append(row)
    expected_magnitude_groups = {("utc_depth_class_mm", group) for group in MAGNITUDES}
    for group in expected_magnitude_groups:
        subsets.setdefault(group, [])
    return [{"group_type": group_type, "group": name, "coverage": coverage(group),
             "sensitivity": sensitivity(group),
             "all_rainfall_variants_basin_days": sum(all(row[field] is not None for field in ("daymet_precip_mm", *RAIN_FIELDS))
                                                    for row in group)}
            for (group_type, name), group in sorted(subsets.items())]


def coverage_csv(groups, group_type):
    return csv_bytes([{"group": group["group"], "basin_days": group["coverage"]["basin_days"],
                       **group["coverage"]["depths_available_basin_days"],
                       "all_rainfall_variants_basin_days": group["all_rainfall_variants_basin_days"],
                       "daymet_weather_complete_basin_days": group["coverage"]["daymet_weather_complete_basin_days"],
                       "discharge_available_basin_days": group["coverage"]["discharge_available_basin_days"],
                       "eligible_within_period_pairs": group["coverage"]["eligible_within_block_pairs"],
                       "eligible_within_period_pairs_all_windows": group["coverage"]["eligible_within_block_pairs_all_windows"]}
                      for group in groups if group["group_type"] == group_type])


def sensitivity_csv(groups):
    rows = []
    for group in groups:
        stats = group["sensitivity"].copy()
        peak = stats.pop("largest_absolute_daily_change") or {}
        rows.append({"group_type": group["group_type"], "group": group["group"], "basin_days": group["coverage"]["basin_days"],
                     "all_rainfall_variants_basin_days": group["all_rainfall_variants_basin_days"], **stats,
                     "peak_change_gauge": peak.get("gauge_id"), "peak_change_date": peak.get("date_label"),
                     "peak_signed_change_mm": peak.get("local_minus_utc_mm")})
    return csv_bytes(rows)


def verify_restart(paths, digest):
    directory = ROOT / paths["interim"] / STEM / digest
    manifest = json.loads(read_verified(directory / "manifest.json", digest))
    sources, plan, extraction, _, _ = load_inputs(paths)
    if sha256(json_bytes(sources)) != manifest["sources_sha256"]:
        raise ValueError("The source manifest changed before restart.")
    if manifest["new_windows"] != [[str(first), str(end), start, stop] for first, end, start, stop in new_windows()]:
        raise ValueError("The restart date blocks differ from the approved full-period scope.")
    blocks = {}
    extract_blocks(None, None, plan, extraction, new_windows(), directory, digest, blocks, resume_only=True)
    return {"reopened_shards": sum(item["reused_shards"] for item in blocks.values()),
            "payload_sha256": restart_checkpoint_hashes(blocks)}


def run(paths, report):
    import requests
    from colab_pardig_sample import decode_chunk

    raw, tables, accepted, inventory, _, provider, metadata = preflight(paths)
    sources, plan, extraction, _, _ = load_inputs(paths)
    _, _, _, camels = load_cached_inputs(paths, provider, report)
    date_set = set(DATES)
    weather = {receipt["gauge_id"]: daymet_weather(ROOT / paths["camels_raw"], receipt, date_set)
               for receipt in sources["camels_sources"] if receipt["kind"] == "daymet"}
    core, core_digest = load_core(paths, accepted, camels, weather)
    core_restart = reopened_recovery(paths, accepted["manifest_sha256"], plan, extraction)
    if core_restart["payload_sha256"] != accepted["restart"]["payload_sha256"] or core_restart["reused_shards"] != 5:
        raise ValueError("The accepted recovery checkpoints changed.")
    report["accepted_core"] = {"qc_sha256": CORE_REPORT_SHA256, "recovered_csv_sha256": core_digest,
                               "recovery_checkpoint_payloads_verified": core_restart["reused_shards"]}
    staging = ROOT / paths["interim"] / STEM / "transfer"
    report["transfer"] = {"archive_body_cap_bytes": CAP,
                          "ledger_path": str((staging / "transfer_ledger.json").relative_to(ROOT))}
    with requests.Session() as session:
        session.trust_env = False
        session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
        fetch_coordinates(raw, staging, inventory["coordinate_objects"], report["transfer"], session)

    verified = complete_inventory(raw, inventory)
    verified["transfer_ledger_path"] = report["transfer"]["ledger_path"]
    verified["archive_bytes_charged_cumulative"] = report["transfer"]["archive_bytes_charged_cumulative"]
    verified["archive_bytes_observed_cumulative"] = report["transfer"]["archive_bytes_observed_cumulative"]
    report["coordinate_validation"] = validate_full_coordinates(raw, verified, metadata, decode_chunk)
    windows = new_windows()
    manifest = {"operation": STEM, "scope": [str(FIRST), str(END)], "gauges": GAUGES, "archive_byte_cap": CAP,
                "core_report_sha256": CORE_REPORT_SHA256, "core_csv_sha256": core_digest,
                "sources_sha256": sha256(json_bytes(sources)),
                "coordinate_sha256": {record["key"]: record["sha256"] for record in verified["coordinate_objects"]},
                "new_windows": [[str(first), str(end), start, stop] for first, end, start, stop in windows],
                "processing_code_sha256": {name: sha256((ROOT / name).read_bytes()) for name in (
                    f"notebooks/{Path(__file__).name}", "notebooks/pardig_full_period_transfer.py",
                    "notebooks/colab_stage_03_multiyear_2000_2004.py", "notebooks/colab_stage_03_gap_recovery.py",
                    "notebooks/colab_stage_03_pilot_raw_audit.py", "notebooks/colab_stage_03_test_batch_2000.py",
                    "src/data/multiyear_coverage.py", "src/data/pilot_processing.py",
                )}}
    manifest_data = json_bytes(manifest)
    digest = sha256(manifest_data)
    directory = ROOT / paths["interim"] / STEM / digest
    write_atomic(directory / "manifest.json", manifest_data)
    report["manifest_sha256"] = digest
    blocks = report["extraction_blocks"] = {}
    new_rain = extract_blocks(raw, tables, plan, extraction, windows, directory, digest, blocks)
    process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--verify-restart", digest],
                             capture_output=True, text=True)
    if process.returncode:
        report["restart_failure"] = {"returncode": process.returncode, "stderr": process.stderr}
        raise RuntimeError("Fresh-process restart verification failed.")
    restart = json.loads(process.stdout)
    if restart["payload_sha256"] != restart_checkpoint_hashes(blocks) or restart["reopened_shards"] != len(windows) * len(GAUGES):
        raise ValueError("Checkpoint hashes or counts changed during restart.")
    report["restart"] = {**restart, "status": "passed"}
    rows = assemble(core, new_rain, camels, weather)
    report["preservation"] = verify_core_preservation(core, rows)
    report["transition_checks"] = validate_rows(rows)
    report["calendar"] = {"days": len(DATES), "unique_basin_days": len(rows), "duplicate_basin_days": 0,
                          "expected_within_period_pairs": (len(DATES) - 1) * len(GAUGES),
                          "leap_years": sorted({label.year for label in DATES if (label.month, label.day) == (2, 29)})}
    report["calendar"]["leap_day_basin_days"] = sum((row["date_label"].month, row["date_label"].day) == (2, 29) for row in rows)
    report["coverage"] = coverage(rows)
    report["all_rainfall_variants_basin_days"] = sum(all(row[field] is not None for field in ("daymet_precip_mm", *RAIN_FIELDS)) for row in rows)
    report["sensitivity"] = sensitivity(rows)
    report["stratified_diagnostics"] = groups = diagnostics(rows)
    report["diagnostic_conventions"] = {
        "season": "DJF, MAM, JJA and SON. Each daily record keeps its Gregorian calendar year.",
        "archive_era": "Calendar labels before 2008 and from 2008 onward. This grouping does not establish a causal change.",
        "magnitude": "Fixed bins based on UTC right-endpoint depth in mm. Missing UTC depths have a separate group. Positive values are retained.",
        "history": "Consecutive complete common weather days within the authorized period, ending at t; missing values reset the relevant count.",
    }
    report["processing_io"] = {
        "new_basin_days": len(new_rain), "checkpoint_bytes": sum(item["checkpoint_bytes"] for item in blocks.values()),
        "compressed_rainfall_bytes_read_for_extraction": sum(tile["compressed_bytes"] for item in blocks.values()
                                                            for tile in item.get("tiles", [])),
        "decoded_rainfall_bytes_for_extraction": sum(tile["decoded_bytes"] for item in blocks.values()
                                                    for tile in item.get("tiles", [])),
    }
    out = report["storage"] = {"checkpoint_directory": str(directory.relative_to(ROOT)),
                               "manifest_bytes": len(manifest_data), "outputs": {}}
    # Use the accepted core's field order for every row, including the first newly processed year.
    ordered_rows = [{field: row[field] for field in core[0]} for row in rows]
    outputs = (
        (ROOT / paths["processed"] / f"{STEM}.csv", csv_bytes(ordered_rows)),
        (tables / f"{STEM}_annual_coverage.csv", coverage_csv(groups, "year")),
        (tables / f"{STEM}_catchment_coverage.csv", coverage_csv(groups, "catchment")),
        (tables / f"{STEM}_sensitivity.csv", sensitivity_csv(groups)),
        (tables / f"{STEM}_coordinate_inventory.json", (json.dumps(verified, allow_nan=False, indent=2) + "\n").encode()),
    )
    for path, data in outputs:
        write_atomic(path, data)
        read_verified(path, sha256(data))
        out["outputs"][str(path.relative_to(ROOT))] = {"bytes": len(data), "sha256": sha256(data)}
    read_verified(ROOT / paths["processed"] / f"{PARTIAL_BASELINE}_recovered.csv", core_digest)
    report["status"] = ("passed" if report["coverage"]["eligible_within_block_pairs_all_windows"]
                        == report["calendar"]["expected_within_period_pairs"] else "passed_with_source_gaps")


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-restart", help=argparse.SUPPRESS)
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    paths, forecast = config["paths"], config["forecast"]
    if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
            or forecast["lead_days"] != 1 or forecast["last_weather_day_relative_to_issue"] != 0
            or forecast["issue_time_verified"]):
        raise ValueError("The full-period run requires the approved retrospective nominal alignment.")
    if args.verify_restart:
        print(json.dumps(verify_restart(paths, args.verify_restart)))
        return
    report = {"operation": STEM, "schema_version": 1, "status": "running", "archive_body_cap_bytes": CAP,
              "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
              "study_frame": "Retrospective nominal calendar labels. Historical observation windows and reconstruction dependencies remain unresolved.",
              "units": {"pardig_source_rate": "m/h instantaneous", "daily_precipitation_depth": "mm",
                        "discharge": "ft3/s", "discharge_depth": "mm/day using Daymet header area"}}
    started = perf_counter()
    try:
        run(paths, report)
    except Exception as error:
        report.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        report["peak_rss_bytes"] = process_peak_rss_bytes()
        report["archive_download_bytes"] = report.get("transfer", {}).get("archive_bytes_observed_this_run", 0)
        name = f"{STEM}_failure.json" if report["status"] == "stopped" else f"{STEM}.json"
        output = ROOT / paths["outputs"] / "tables" / name
        write_report(output, report)
        print("Saved", output, flush=True)
    summary = {key: report[key] for key in ("status", "calendar", "coverage", "all_rainfall_variants_basin_days",
                                          "sensitivity", "preservation", "processing_io", "archive_download_bytes",
                                          "wall_seconds", "peak_rss_bytes")}
    summary["transfer_cumulative_bytes"] = report["transfer"]["archive_bytes_charged_cumulative"]
    summary["verified_coordinate_frames"] = report["coordinate_validation"]["verified_frames"]
    summary["verified_chunk_boundaries"] = len(report["coordinate_validation"]["chunk_boundaries"])
    summary["checkpoint_shards_reopened"] = report["restart"]["reopened_shards"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
