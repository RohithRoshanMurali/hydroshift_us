"""Consolidate the approved development gauges over 2000–2004 from cache."""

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

from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import cadence_diagnostics, checkpoint_payload, json_bytes, load_inputs, save_checkpoint, utc_string
from colab_stage_03_monthly_2000 import window_statistics
from colab_stage_03_pilot_raw_audit import cached_pardig
from colab_stage_03_test_batch_2000 import LAYOUT, STORE, assert_payload, load_cached_inputs, sha256
from colab_stage_03_window_sensitivity import STANDARD_UTC_OFFSETS_H
from src.data.multiyear_coverage import (
    DAY, HISTORY_LENGTHS, QUALITY_FIELDS, RAIN_FIELDS, add_history_availability, calendar_labels,
    continuous_intervals, extraction_windows, integrate_basin_dates, minute,
)
from src.data.pilot_processing import (
    CADENCE_MINUTES, MINUTES_PER_DAY, TOLERANCE_MM, discharge_depth, index_basin_dates, verify_cell_weights,
)


ROOT = Path(__file__).resolve().parents[1]
STEM = "stage_03_multiyear_2000_2004"
FIRST, END = date(2000, 1, 1), date(2005, 1, 1)
GAUGES = sorted(PILOT_GAUGES)
DATES = calendar_labels(FIRST, END)
YEARS = range(FIRST.year, END.year)
PAD = -min(STANDARD_UTC_OFFSETS_H.values()) * 60
PARDIG_FIELDS = (*RAIN_FIELDS, *QUALITY_FIELDS)
DAYMET_FIELDS = ("daymet_day_length_s", "daymet_precip_mm", "daymet_srad_w_m2", "daymet_swe_mm",
                 "daymet_tmax_c", "daymet_tmin_c", "daymet_vp_pa")
COMMON_DAYMET = ("daymet_precip_mm", "daymet_srad_w_m2", "daymet_tmax_c", "daymet_tmin_c", "daymet_vp_pa")
HISTORY_FIELDS = ("daymet_history_days", "common_utc_history_days", "common_all_windows_history_days")


def preflight(paths):
    tables = ROOT / paths["outputs"] / "tables"
    raw = ROOT / paths["pardig_raw"]
    saved = (tables / "stage_03_tile_inventory.json").read_bytes()
    inventory = json.loads(saved)
    batch = json.loads((tables / "stage_03_test_batch_2000.json").read_bytes())
    if batch["status"] != "passed" or batch["inventory_sha256"] != sha256(saved):
        raise ValueError("The verified transfer receipt must match the provider inventory.")
    sources, plan, extraction, _, _ = load_inputs(paths)
    tiles = sorted(inventory["rainfall_tiles"], key=lambda tile: tile["local_path"])
    if sorted((tile["local_path"], tile["sha256"]) for tile in tiles) != sorted(
        (tile["local_path"], tile["sha256"]) for tile in sources["tiles"]
    ):
        raise ValueError("Rainfall cache inventory differs from the approved footprint plan.")
    for tile in tiles:
        if (raw / tile["local_path"]).stat().st_size != tile["compressed_bytes"]:
            raise ValueError(f"Unexpected cached rainfall object size: {tile['local_path']}.")

    metadata = json.loads(read_verified(raw / "zarr_metadata/zarr/time/zarr.json",
                                        inventory["source_hashes"]["time_zarr_metadata"]))
    chunk_size, = metadata["chunk_grid"]["configuration"]["chunk_shape"]
    attrs = metadata["attributes"]
    if (chunk_size != 54_786 or metadata["data_type"] != "int64"
            or attrs["units"] != "minutes since 1999-01-01 00:00:00" or attrs["calendar"] != "proleptic_gregorian"):
        raise ValueError("Unexpected time coordinate shape, dtype, origin or calendar.")
    chunk_minutes = chunk_size * CADENCE_MINUTES
    minimum, maximum = minute(FIRST), minute(END) + PAD
    indices = range(minimum // chunk_minutes, maximum // chunk_minutes + 1)
    by_key = {item["key"]: item for item in inventory["time_coordinate_objects"]}
    known_sha = {obj["key"]: obj["sha256"] for obj in batch["coordinates_objects"]}
    cached, missing = [], []
    for index in indices:
        key = f"time/c/{index}"
        record = by_key[key]
        first, last = index * chunk_minutes, (index + 1) * chunk_minutes - CADENCE_MINUTES
        if (record["url"] != f"{STORE}/{key}" or record["local_path"] != f"zarr_chunks/{LAYOUT}/{key}"
                or record["nominal_first_utc"] != utc_string(first) or record["nominal_last_utc"] != utc_string(last)):
            raise ValueError(f"Provider inventory and coordinate grid disagree for {key}.")
        entry = {**record, "first_minute": first, "last_minute": last}
        path = raw / record["local_path"]
        if path.is_file():
            data = path.read_bytes()
            assert_payload(data, record)
            digest = sha256(data)
            if digest != known_sha.get(key, record.get("sha256", digest)):
                raise ValueError(f"Cached coordinates failed receipt verification: {key}.")
            cached.append({**entry, "cache_status": "cached_verified", "sha256": digest})
        else:
            missing.append({**entry, "cache_status": "missing_locally"})
    needed = sum(item["size_bytes"] for item in missing)
    all_present = {item["key"] for item in cached}
    candidate_missing = [item for key, item in by_key.items() if key not in all_present
                         and not (raw / item["local_path"]).is_file()]
    required_frames = (maximum - minimum) // CADENCE_MINUTES + 1
    runs = continuous_intervals((item["first_minute"], item["last_minute"]) for item in cached)
    candidate = {
        "first_label": inventory["candidate_label_start"], "last_label": inventory["candidate_label_end_inclusive"],
        "missing_coordinate_objects": candidate_missing,
        "missing_coordinate_bytes_including_this_request": sum(item["size_bytes"] for item in candidate_missing),
        "missing_coordinate_bytes_after_this_request": sum(item["size_bytes"] for item in candidate_missing) - needed,
        "additional_rainfall_tiles_for_same_five_gauges": 0,
    }
    consolidated = {
        "operation": f"{STEM}_inventory", "schema_version": 1, "first_label": FIRST.isoformat(),
        "end_label_exclusive": END.isoformat(), "gauges": GAUGES, "archive_bytes_authorized": 0,
        "archive_bytes_transferred": 0, "provider_inventory_sha256": sha256(saved),
        "provider_size_evidence": inventory["remote_size_evidence"],
        "required_coordinate_frames": required_frames,
        "required_first_utc": utc_string(minimum), "required_last_utc": utc_string(maximum),
        "required_coordinate_keys": [f"time/c/{index}" for index in indices],
        "verified_cached_coordinate_objects": cached, "missing_coordinate_objects": missing,
        "verified_cached_coordinate_bytes": sum(item["size_bytes"] for item in cached),
        "proposed_hard_cap_bytes_including_retries": needed,
        "rainfall_tiles_to_reuse": tiles, "verified_camels_source_receipts": sources["camels_sources"],
        "expected_padded_coordinate_frames_from_cache": sum(
            (min(last, maximum) - max(first, minimum)) // CADENCE_MINUTES + 1
            for first, last in runs if max(first, minimum) <= min(last, maximum)
        ),
        "full_candidate_period_planning": candidate,
    }
    return raw, tables, inventory, consolidated, sources, plan, extraction, metadata


def read_benchmarks(tables):
    rain = {}
    provenance = {}
    for stem in ("stage_03_annual_2000", "stage_03_benchmark_2004"):
        data = (tables / f"{stem}.json").read_bytes()
        report = json.loads(data)
        if report["status"] != "passed" or report["archive_download_bytes"] != 0:
            raise ValueError(f"The saved benchmark did not pass its cache-only checks: {stem}.")
        storage = report["storage"]
        digest = report["manifest_sha256"]
        directory = ROOT / storage["checkpoint_directory"]
        read_verified(directory / "manifest.json", digest)
        read_verified(ROOT / storage["daily_csv_path"], storage["daily_csv_sha256"])
        phases = {phase["phase"]: phase["shard_sha256"] for phase in report["restart_phases"]}
        if phases["resume"] != phases["rebuild"]:
            raise ValueError(f"Saved benchmark restart receipts differ: {stem}.")
        matching = []
        for key, expected in phases["resume"].items():
            path = directory / f"{key}.json"
            gauge = path.stem
            if gauge not in PILOT_GAUGES:
                raise ValueError(f"Unexpected benchmark gauge: {gauge}.")
            payload = checkpoint_payload(path, digest, gauge)
            if sha256(json_bytes(payload)) != expected:
                raise ValueError(f"Saved checkpoint differs from its benchmark receipt: {key}.")
            matching.append(key)
            for row in payload["rows"]:
                label = date.fromisoformat(row["date_label"])
                if FIRST <= label < END:
                    index = (gauge, label)
                    if row["gauge_id"] != gauge or index in rain:
                        raise ValueError(f"Invalid or duplicate checkpoint basin-date: {index}.")
                    rain[index] = {field: row[field] for field in PARDIG_FIELDS}
                    rain[index]["pardig_provenance"] = stem
        provenance[stem] = {"report_sha256": sha256(data), "manifest_sha256": digest,
                            "daily_csv_sha256": storage["daily_csv_sha256"], "checkpoint_payloads": sorted(matching)}
    expected = {(gauge, label) for gauge in GAUGES for label in DATES
                if label.year in (2000, 2004) or label == date(2003, 12, 31)}
    if rain.keys() != expected or any(any(row[field] is None for field in RAIN_FIELDS) for row in rain.values()):
        raise ValueError("Reused benchmark coverage differs from the previously verified annual records.")
    return rain, provenance


def validate_coordinates(raw, inventory, metadata, decode_chunk):
    coordinates = {}
    for item in inventory["verified_cached_coordinate_objects"]:
        data = read_verified(raw / item["local_path"], item["sha256"])
        expected = range(item["first_minute"], item["last_minute"] + CADENCE_MINUTES, CADENCE_MINUTES)
        actual = decode_chunk(data, metadata).tolist()
        coordinates[item["key"]] = cadence_diagnostics(actual, expected)
        if actual != list(expected):
            raise ValueError(f"The cached coordinate sequence is incomplete or out of order: {item['key']}.")
    first_utc = {item["key"]: item["nominal_first_utc"] for item in inventory["verified_cached_coordinate_objects"]}
    last_utc = {item["key"]: item["nominal_last_utc"] for item in inventory["verified_cached_coordinate_objects"]}
    keys = inventory["required_coordinate_keys"]
    seams = []
    for left, right in zip(keys, keys[1:]):
        verified = left in coordinates and right in coordinates
        seams.append({"left": left, "right": right, "status": "verified" if verified else "blocked_by_missing_coordinate_object",
                      "last_left_utc": last_utc.get(left), "first_right_utc": first_utc.get(right),
                      "interval_minutes": CADENCE_MINUTES if verified else None})
    return {"cached_chunks": coordinates, "chunk_boundaries": seams}


def series_windows(windows):
    """Use absolute archive indices after validating the actual coordinate arrays."""
    return [(first, range(start, stop + CADENCE_MINUTES, CADENCE_MINUTES),
             slice(start // CADENCE_MINUTES, stop // CADENCE_MINUTES + 1))
            for first, _, start, stop in windows]


def extract_new(raw, tables, plan, extraction, windows, directory, digest, report, *, resume_only=False):
    new_rain = {}
    pending = []
    reused = 0
    specs = {}
    started = perf_counter()
    for window in windows:
        first, end = window[:2]
        for basin in plan["basins"]:
            gauge = basin["gauge_id"]
            path = directory / f"{first}_{end}" / f"{gauge}.json"
            specs[first, gauge] = (path, end)
            if path.is_file():
                payload = checkpoint_payload(path, digest, gauge)
                if [row["date_label"] for row in payload["rows"]] != [label.isoformat() for label in calendar_labels(first, end)]:
                    raise ValueError(f"Checkpoint dates differ from the extraction plan: {path}.")
                new_rain[first, gauge] = payload
                reused += 1
            else:
                pending.append((window, basin))
    if pending:
        if resume_only:
            raise ValueError("Restart could not find all committed extraction checkpoints.")
        active = sorted({window for window, _ in pending})

        def window_loader(_raw_path, store, layout, *_unused):
            if (store, layout) != (STORE, LAYOUT):
                raise ValueError("Cached rainfall layout differs from the inventory.")
            return series_windows(active)

        report["tiles"] = []
        decode_start = perf_counter()
        window_data, cell_series = cached_pardig(raw, tables, plan, extraction, report, window_loader=window_loader)
        report["decode_wall_seconds"] = round(perf_counter() - decode_start, 3)
        slots = {first: slot for slot, (first, _, _) in enumerate(window_data)}
        for window, basin in pending:
            first, end = window[:2]
            gauge = basin["gauge_id"]
            weights = [cell["weight"] for cell in basin["cell_weights"]]
            verify_cell_weights(basin)
            slot = slots[first]
            cells = [cell_series[cell["latitude_index"], cell["longitude_index"]][slot] for cell in basin["cell_weights"]]
            rows = integrate_basin_dates(first, end, window_data[slot][1], cells, weights, STANDARD_UTC_OFFSETS_H[gauge])
            new_rain[first, gauge] = {"gauge_id": gauge, "rows": rows}
            save_checkpoint(specs[first, gauge][0], digest, new_rain[first, gauge])
    report.update(reused_shards=reused, built_shards=len(pending),
                  checkpoint_bytes=sum(path.stat().st_size for path, _ in specs.values()),
                  wall_seconds=round(perf_counter() - started, 3))
    report["payload_sha256"] = {f"{first}/{gauge}": sha256(json_bytes(payload))
                                for (first, gauge), payload in sorted(new_rain.items())}
    return new_rain


def daymet_weather(raw_path, receipt, dates):
    lines = read_verified(raw_path / receipt["member"], receipt["sha256"]).decode("ascii").splitlines()[4:]
    weather = {}
    for line in lines:
        if not line.strip():
            continue
        year, month, day, _, *values = line.split()
        label = date(int(year), int(month), int(day))
        if label not in dates:
            continue
        if label in weather:
            raise ValueError(f"Duplicate Daymet meteorology key: {receipt['member']} {label}.")
        observations = {}
        for field, value in zip(DAYMET_FIELDS, map(float, values), strict=True):
            allows_negative = field in ("daymet_tmin_c", "daymet_tmax_c")
            valid = isfinite(value) and value not in (-999, -9999) and (allows_negative or value >= 0)
            observations[field] = value if valid else None
        weather[label] = observations
    return weather


def build_table(rain, camels, weather):
    rows = []
    for gauge in GAUGES:
        area, daymet, flow = camels[gauge]
        gauge_rows = []
        for label in DATES:
            successor = label + DAY
            hour, precipitation = daymet.get(label, (None, None))
            observed, flag = flow.get(label, (None, None))
            target, target_flag = flow.get(successor, (None, None))
            met = weather[gauge].get(label, dict.fromkeys(DAYMET_FIELDS))
            if (label in daymet) != (label in weather[gauge]) or met["daymet_precip_mm"] != precipitation:
                raise ValueError(f"Daymet rainfall and meteorology disagree at {gauge} {label}.")
            pardig = rain.get((gauge, label), {})
            within = successor < END
            common = precipitation is not None and pardig.get("pardig_right_mm") is not None
            paired = common and target is not None
            gauge_rows.append({
                "gauge_id": gauge, "date_label": label, "daymet_row_present": label in daymet,
                "daymet_source_hour": hour, "daymet_area_m2": area, **met,
                "daymet_weather_complete": all(met[field] is not None for field in COMMON_DAYMET),
                **{field: pardig.get(field) for field in PARDIG_FIELDS},
                "pardig_provenance": pardig.get("pardig_provenance", "missing_coordinate_coverage"),
                "discharge_row_present": label in flow, "discharge_ft3_s": observed, "discharge_qc": flag,
                "flow_depth_mm_day_using_daymet_area": None if observed is None else discharge_depth(observed, area),
                "target_date_label": successor, "target_within_block": within,
                "target_discharge_present": successor in flow, "target_discharge_ft3_s": target,
                "target_discharge_qc": target_flag,
                "target_flow_depth_mm_day": None if target is None else discharge_depth(target, area),
                "common_rain_available": common, "eligible_within_block": within and paired,
                "eligible_within_block_all_windows": within and paired and all(pardig.get(field) is not None for field in RAIN_FIELDS),
            })
        add_history_availability(gauge_rows)
        rows.extend(gauge_rows)
    return rows


def coverage(rows):
    flags = Counter(row["discharge_qc"] or "missing_row" for row in rows)
    target_flags = Counter(row["target_discharge_qc"] for row in rows if row["eligible_within_block"])
    return {
        "basin_days": len(rows), "daymet_rows_present": sum(row["daymet_row_present"] for row in rows),
        "daymet_weather_complete_basin_days": sum(row["daymet_weather_complete"] for row in rows),
        "discharge_rows_present": sum(row["discharge_row_present"] for row in rows),
        "discharge_available_basin_days": sum(row["discharge_ft3_s"] is not None for row in rows),
        "discharge_quality_flags": dict(flags), "eligible_target_quality_flags": dict(target_flags),
        "depths_available_basin_days": {field: sum(row[field] is not None for row in rows)
                                       for field in ("daymet_precip_mm", *RAIN_FIELDS)},
        "common_rain_basin_days": sum(row["common_rain_available"] for row in rows),
        "within_block_pair_candidates": sum(row["target_within_block"] for row in rows),
        "eligible_within_block_pairs": sum(row["eligible_within_block"] for row in rows),
        "eligible_within_block_pairs_all_windows": sum(row["eligible_within_block_all_windows"] for row in rows),
        "history_counts": {
            field: {str(length): {
                "basin_days": sum(row[field] >= length for row in rows),
                "eligible_within_block_pairs": sum(row[field] >= length and row["eligible_within_block"] for row in rows),
            } for length in HISTORY_LENGTHS} for field in HISTORY_FIELDS
        },
    }


def sensitivity(rows):
    deltas = [{"gauge_id": row["gauge_id"], "date_label": row["date_label"].isoformat(),
               "utc_right_mm": row["pardig_right_mm"], "local_standard_right_mm": row["pardig_local_standard_mm"],
               "local_minus_utc_mm": row["pardig_local_standard_mm"] - row["pardig_right_mm"]}
              for row in rows if row["pardig_right_mm"] is not None and row["pardig_local_standard_mm"] is not None]
    integration_differences = [abs(row["pardig_right_mm"] - row["pardig_trapezoid_mm"]) for row in rows
                               if row["pardig_right_mm"] is not None and row["pardig_trapezoid_mm"] is not None]
    result = window_statistics(deltas)
    result.update(utc_integration_common_days=len(integration_differences),
                  utc_integration_changed_days=sum(delta > TOLERANCE_MM for delta in integration_differences),
                  utc_integration_max_difference_mm=max(integration_differences, default=None))
    return result


def summarize(rows, inventory):
    key_rows = index_basin_dates([{**row, "date_label": row["date_label"].isoformat()} for row in rows], "date_label", PILOT_GAUGES)
    expected = {(gauge, label) for gauge in GAUGES for label in DATES}
    if key_rows.keys() != expected:
        raise ValueError("Consolidated merge cardinality differs from the approved basin-date grid.")
    transitions = defaultdict(list)
    targets_without_next_rain = []
    seasons = ("DJF", "MAM", "JJA", "SON")
    by_year = defaultdict(list)
    by_basin_year_season = defaultdict(list)
    for row in rows:
        gauge, label, next_label = row["gauge_id"], row["date_label"], row["target_date_label"]
        if next_label != label + DAY:
            raise ValueError(f"Non-successor target date: {gauge} {label}.")
        successor = key_rows.get((gauge, next_label))
        if successor and (row["target_discharge_ft3_s"], row["target_discharge_qc"], row["target_discharge_present"]) != (
            successor["discharge_ft3_s"], successor["discharge_qc"], successor["discharge_row_present"]
        ):
            raise ValueError(f"Target discharge differs from the exact next basin-date: {gauge} {label}.")
        event = {"gauge_id": gauge, "date_label": label.isoformat(), "target_date_label": next_label.isoformat(),
                 "eligible_within_block": row["eligible_within_block"], "common_rain_available": row["common_rain_available"],
                 "target_discharge_qc": row["target_discharge_qc"], "target_discharge_available": row["target_discharge_ft3_s"] is not None}
        if label.year != next_label.year or (label.month, label.day) == (2, 29) or (next_label.month, next_label.day) == (2, 29):
            transitions[f"{label.isoformat()}_to_{next_label.isoformat()}"].append(event)
        if row["eligible_within_block"] and successor and not successor["common_rain_available"]:
            targets_without_next_rain.append(event)
        by_year[label.year].append(row)
        by_basin_year_season[gauge, label.year, seasons[(label.month % 12) // 3]].append(row)
    total = coverage(rows)
    return {
        "coverage": total,
        "calendar": {"expected_calendar_days": len(DATES), "expected_basin_days": len(expected),
                     "unique_basin_days": len(key_rows), "duplicate_basin_days": 0,
                     "expected_within_block_pairs": (len(DATES) - 1) * len(GAUGES)},
        "annual": {str(year): coverage(by_year[year]) for year in YEARS},
        "missing_days_by_gauge": {gauge: [row["date_label"].isoformat() for row in rows
                                         if row["gauge_id"] == gauge and not row["common_rain_available"]] for gauge in GAUGES},
        "transitions": dict(transitions),
        "exact_next_day_pairs_with_rain_unavailable_on_target_label": targets_without_next_rain,
        "window_sensitivity": sensitivity(rows),
        "window_sensitivity_by_basin_year_season": [
            {"gauge_id": gauge, "year": year, "season": season, **sensitivity(by_basin_year_season[gauge, year, season])}
            for gauge in GAUGES for year in YEARS for season in seasons
        ],
        "window_sensitivity_by_year": {str(year): sensitivity(by_year[year]) for year in YEARS},
        "window_sensitivity_by_basin": {gauge: sensitivity([row for row in rows if row["gauge_id"] == gauge]) for gauge in GAUGES},
        "window_sensitivity_by_season": {
            season: sensitivity([row for key, group in by_basin_year_season.items() if key[2] == season for row in group])
            for season in seasons
        },
        "history_contract": "Consecutive calendar days within the block ending on t. Candidate shared Daymet fields are rain, radiation, minimum and maximum temperature, and vapor pressure. A common history also requires the indicated PARDIG variants. Gaps reset the count. No lagged values or model features are built.",
        "coordinate_objects_missing": [record["key"] for record in inventory["missing_coordinate_objects"]],
    }


def csv_bytes(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode()


def verify_restart(paths, digest):
    started = perf_counter()
    directory = ROOT / paths["interim"] / STEM / digest
    manifest = json.loads(read_verified(directory / "manifest.json", digest))
    sources, plan, extraction, _, _ = load_inputs(paths)
    if sha256(json_bytes(sources)) != manifest["sources_sha256"]:
        raise ValueError("Source receipts changed before restart verification.")
    windows = [(date.fromisoformat(first), date.fromisoformat(end), start, stop)
               for first, end, start, stop in manifest["extraction_windows"]]
    result = {}
    extract_new(None, None, plan, extraction, windows, directory, digest, result, resume_only=True)
    result["process_wall_seconds"] = round(perf_counter() - started, 3)
    result["peak_rss_bytes"] = process_peak_rss_bytes()
    return result


def run(paths, report):
    from colab_pardig_sample import decode_chunk

    raw, tables, provider, inventory, sources, plan, extraction, metadata = preflight(paths)
    write_report(tables / f"{STEM}_inventory.json", inventory)
    report["coordinate_validation"] = validate_coordinates(raw, inventory, metadata, decode_chunk)
    rain, reused = read_benchmarks(tables)
    report["reused_benchmarks"] = reused
    report["reused_benchmark_basin_days"] = len(rain)
    runs = continuous_intervals((item["first_minute"], item["last_minute"]) for item in inventory["verified_cached_coordinate_objects"])
    windows = extraction_windows(runs, FIRST, END, {label for _, label in rain}, PAD)
    manifest = {
        "operation": STEM, "scope": [FIRST.isoformat(), END.isoformat()], "gauges": GAUGES,
        "archive_budget_bytes": 0, "sources_sha256": sha256(json_bytes(sources)),
        "coordinate_sha256": {obj["key"]: obj["sha256"] for obj in inventory["verified_cached_coordinate_objects"]},
        "benchmark_receipts": reused, "extraction_windows": [[str(first), str(end), start, stop] for first, end, start, stop in windows],
        "processing_code_sha256": {
            str(path.relative_to(ROOT)): sha256(path.read_bytes()) for path in
            (Path(__file__).resolve(), ROOT / "src/data/multiyear_coverage.py",
             ROOT / "notebooks/colab_stage_03_pilot_raw_audit.py", ROOT / "notebooks/colab_stage_03_test_batch_2000.py")
        },
    }
    manifest_data = json_bytes(manifest)
    digest = sha256(manifest_data)
    directory = ROOT / paths["interim"] / STEM / digest
    write_atomic(directory / "manifest.json", manifest_data)
    report["manifest_sha256"] = digest
    _, _, _, camels = load_cached_inputs(paths, provider, report)
    weather = {receipt["gauge_id"]: daymet_weather(ROOT / paths["camels_raw"], receipt, set(DATES))
               for receipt in sources["camels_sources"] if receipt["kind"] == "daymet"}
    report["extraction"] = {}
    resumed = extract_new(raw, tables, plan, extraction, windows, directory, digest, report["extraction"])
    process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--verify-restart", digest],
                             capture_output=True, text=True)
    if process.returncode:
        report["restart_failure"] = {"returncode": process.returncode, "stderr": process.stderr}
        raise RuntimeError("The fresh restart verification process stopped.")
    report["restart"] = json.loads(process.stdout)
    if report["extraction"]["payload_sha256"] != report["restart"]["payload_sha256"]:
        raise ValueError("Checkpoint payloads changed during re-open.")
    report["restart"]["status"] = "passed"
    for (_, gauge), payload in resumed.items():
        for row in payload["rows"]:
            label = date.fromisoformat(row["date_label"])
            if (gauge, label) in rain:
                raise ValueError(f"New extraction would overwrite a verified checkpoint at {gauge} {label}.")
            rain[gauge, label] = {**row, "pardig_provenance": "multiyear_cache_extraction"}
    report["new_cache_extraction_basin_days"] = len(rain) - report["reused_benchmark_basin_days"]
    rows = build_table(rain, camels, weather)
    report.update(summarize(rows, inventory))
    table = ROOT / paths["processed"] / f"{STEM}.csv"
    annual = tables / f"{STEM}_annual_coverage.csv"
    annual_rows = [{"year": year, "basin_days": info["basin_days"], "common_rain_basin_days": info["common_rain_basin_days"],
                    **info["depths_available_basin_days"], "discharge_available_basin_days": info["discharge_available_basin_days"],
                    "eligible_within_block_pairs": info["eligible_within_block_pairs"],
                    "eligible_within_block_pairs_all_windows": info["eligible_within_block_pairs_all_windows"]}
                   for year, info in report["annual"].items()]
    seasonal = tables / f"{STEM}_sensitivity.csv"
    sensitivity_rows = []
    for row in report["window_sensitivity_by_basin_year_season"]:
        flat = row.copy()
        peak = flat.pop("largest_absolute_daily_change") or {}
        sensitivity_rows.append({**flat, "peak_change_date": peak.get("date_label"), "peak_signed_change_mm": peak.get("local_minus_utc_mm")})
    report["storage"] = {"checkpoint_directory": str(directory.relative_to(ROOT)), "manifest_bytes": len(manifest_data),
                         "checkpoint_bytes": report["restart"]["checkpoint_bytes"], "outputs": {}}
    for path, data in ((table, csv_bytes(rows)), (annual, csv_bytes(annual_rows)), (seasonal, csv_bytes(sensitivity_rows))):
        write_atomic(path, data)
        read_verified(path, sha256(data))
        report["storage"]["outputs"][str(path.relative_to(ROOT))] = {"bytes": len(data), "sha256": sha256(data)}
    report["status"] = ("passed_with_coverage_gaps" if report["coverage"]["eligible_within_block_pairs_all_windows"]
                        < report["calendar"]["expected_within_block_pairs"] else "passed")


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory-only", action="store_true")
    parser.add_argument("--verify-restart", help=argparse.SUPPRESS)
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    paths, forecast = config["paths"], config["forecast"]
    if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
            or forecast["lead_days"] != 1 or forecast["last_weather_day_relative_to_issue"] != 0
            or forecast["issue_time_verified"]):
        raise ValueError("The extension requires the approved retrospective nominal alignment.")
    if args.inventory_only:
        _, tables, _, inventory, *_ = preflight(paths)
        write_report(tables / f"{STEM}_inventory.json", inventory)
        return
    if args.verify_restart:
        print(json.dumps(verify_restart(paths, args.verify_restart)))
        return
    report = {"operation": STEM, "schema_version": 1, "status": "running", "archive_download_bytes": 0,
              "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
              "units": {"pardig_rate_source": "m/h instantaneous", "rainfall": "mm per defined daily window",
                        "discharge": "ft3/s", "discharge_depth": "mm/day using Daymet header area"},
              "study_frame": "Retrospective nominal next-day calendar labels. Historical observation windows and reconstruction dependencies remain unresolved."}
    start = perf_counter()
    try:
        run(paths, report)
    except Exception as error:
        report.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - start, 3)
        report["peak_rss_bytes"] = process_peak_rss_bytes()
        name = f"{STEM}_failure.json" if report["status"] == "stopped" else f"{STEM}.json"
        output = ROOT / paths["outputs"] / "tables" / name
        write_report(output, report)
        print("Saved", output, flush=True)
    summary = {key: report[key] for key in ("status", "calendar", "coordinate_objects_missing", "reused_benchmark_basin_days",
               "new_cache_extraction_basin_days", "window_sensitivity", "archive_download_bytes", "wall_seconds", "peak_rss_bytes")}
    summary["coverage"] = report["coverage"]
    summary["checkpoint_shards_reopened"] = report["restart"]["reused_shards"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
