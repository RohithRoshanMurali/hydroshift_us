"""Run the five-new-gauge 2004 trial from its exact archive and tile manifests."""

import json
import os
import subprocess
import sys
import zipfile
import zlib
from datetime import date, datetime, timezone
from math import fsum, isclose
from pathlib import Path
from time import perf_counter
from zoneinfo import ZoneInfo

from colab_pardig_pilot_extract import process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import checkpoint_payload, json_bytes, save_checkpoint, utc_string
from colab_stage_03_camels_full_archive import archive_hashes, check_preserved_attempts
from colab_stage_03_camels_index import approved_inputs
from colab_stage_03_full_period_1999_2014 import new_row
from colab_stage_03_multiyear_2000_2004 import (
    COMMON_DAYMET, DAYMET_FIELDS, RAIN_FIELDS, coverage, csv_bytes, daymet_weather, sensitivity,
)
from colab_stage_03_test_batch_2000 import LAYOUT, sha256
from pardig_trial_transfer import CAP, fetch, normalized_tiles
from src.data.multiyear_coverage import DAY, add_history_availability, calendar_labels, integrate_basin_dates, minute
from src.data.pilot_processing import CADENCE_MINUTES, verify_cell_weights

STEM = "stage_03_expansion_trial_2004"
AUTHORIZATION = "data/interim/stage_03_camels_full_archive_attempt_2"
ARCHIVE_RECEIPT_SHA = "ee529027226547e1ec491eeb767b221b20a73db953024470efb10c8044456786"
ARCHIVE_LEDGER_SHA = "0dec0970fb07c7ebd63a21f3d1790fa597404208cc5c5b3fc10c36166d9f6cc3"
TRIAL_SHA = "7d4e0cfd48d81981407496db17862954f870994cf0e944f6b4b01c4b4ef71f8e"
COORDINATE_RECEIPT = "outputs/tables/stage_03_full_period_1999_2014_coordinate_inventory.json"
COORDINATE_RECEIPT_SHA = "091c456a6c4cb469f59b0f7ed36a7d68294da86e4a7feedba4efd5a6ed3eb53d"
TIME_METADATA_SHA = "1c2187b4e9533c1f10e69fe2694c08463ac91c622080613b3e97c0382aa27586"
RAIN_METADATA_SHA = "e8a4129455b5840d99ffcccb559f63251d63bbd1f3b84baab06cf469f0c264cf"
GAUGES = ("11528700", "08271000", "11180500", "03237280", "11473900")
ZONES = {"11528700": ("America/Los_Angeles", -8), "08271000": ("America/Denver", -7),
         "11180500": ("America/Los_Angeles", -8), "03237280": ("America/New_York", -5),
         "11473900": ("America/Los_Angeles", -8)}
FIRST, END = date(2004, 1, 1), date(2005, 1, 1)
DATES = calendar_labels(FIRST, END)
DATE_SET = frozenset(DATES)
FIRST_MINUTE, LAST_MINUTE = minute(FIRST), minute(END) + 8 * 60
FRAMES = range(FIRST_MINUTE, LAST_MINUTE + CADENCE_MINUTES, CADENCE_MINUTES)
INTERRUPTED = 75


def preflight(project):
    screen, additions, approved, catalog, _ = approved_inputs(project)
    archive = json.loads(read_verified(project / AUTHORIZATION / "verification.json", ARCHIVE_RECEIPT_SHA))
    ledger = json.loads(read_verified(project / AUTHORIZATION / "transfer_ledger.json", ARCHIVE_LEDGER_SHA))
    trial = json.loads(read_verified(project / AUTHORIZATION / "trial_proposal.json", TRIAL_SHA))
    if (archive["status"] != "passed" or ledger["status"] != "verified_and_promoted"
            or archive["archive_hashes"] != ledger["verified_archive_hashes"]
            or archive["index_artifacts"]["trial_proposal.json"]["sha256"] != TRIAL_SHA
            or set(trial["all_25_member_pairs"]) != set(additions)
            or tuple(trial["trial_gauges"]) != GAUGES or trial["trial_missing_pairs"]
            or trial["first_predictor_label"] != FIRST.isoformat() or trial["last_predictor_label"] != "2004-12-31"
            or trial["expected_basin_days"] != 1830 or trial["theoretical_within_trial_pairs"] != 1825
            or trial["pardig_objects"] != approved["rainfall_objects"] or trial["trial_executed"]):
        raise ValueError("Verified CAMELS and PARDIG trial receipts differ from the approved scope.")
    expected_members = [member for gauge in GAUGES for member in trial["all_25_member_pairs"][gauge]]
    if (trial["local_camels_members"] != expected_members
            or {(row["gauge_id"], row["kind"]) for row in expected_members} !=
            {(gauge, kind) for gauge in GAUGES for kind in ("daymet", "discharge")}
            or len(expected_members) != 10 or len({row["member"] for row in expected_members}) != 10):
        raise ValueError("Expected exactly ten distinct approved CAMELS members.")
    index_path = project / AUTHORIZATION / "complete_index.json"
    index = json.loads(read_verified(index_path, archive["index_artifacts"][index_path.name]["sha256"]))
    by_name = {row["member"]: row for row in index}
    if any({k: v for k, v in row.items() if k not in ("gauge_id", "kind", "huc02")} != by_name[row["member"]]
           for row in expected_members):
        raise ValueError("An approved CAMELS member differs from the ZIP index.")
    grid_path = "outputs/tables/stage_03_catchment_screen_grid_coverage.json"
    grids = json.loads(read_verified(project / grid_path, screen["outputs"][grid_path]))
    records = normalized_tiles(trial["pardig_objects"])
    if set(records) != {key for gauge in GAUGES for key in grids[gauge]["rainfall_tile_keys"]}:
        raise ValueError("The approved basin intersections require a different tile inventory.")
    for key, record in records.items():
        if set(record["gauge_ids"]) != {g for g in GAUGES if key in grids[g]["rainfall_tile_keys"]}:
            raise ValueError(f"Tile gauge subset changed: {key}.")
    return screen, archive, trial, catalog, grids, records


def verified_geometry(project, screen, catalog, grids):
    import geopandas as gpd
    from shapely.geometry import Point
    from colab_pardig_pilot_plan import grid_cells

    path = project / "data/raw/camels/basin_set_full_res.zip"
    read_verified(path, screen["metadata_sha256"][path.name])
    query = ", ".join(str(int(gauge)) for gauge in GAUGES)
    frame = gpd.read_file(f"zip://{path}!HCDN_nhru_final_671.shp", columns=["hru_id"], where=f"hru_id IN ({query})")
    frame.index = frame["hru_id"].map(lambda value: f"{int(value):08d}")
    if (len(frame) != len(GAUGES) or set(frame.index) != set(GAUGES) or frame.crs.to_epsg() != 4269
            or not frame.geometry.is_valid.all() or frame.geometry.is_empty.any()):
        raise ValueError("The five authorized native CAMELS footprints did not match the frozen geometry.")
    areas = frame.geometry.to_crs("EPSG:5070")
    result = {}
    for gauge in GAUGES:
        row, saved, shape = catalog[gauge], grids[gauge], areas.loc[gauge]
        expected = saved["cell_weights"]
        fraction, cells = grid_cells(shape)
        if (not isclose(shape.area / 1e6, saved["polygon_area_km2"], rel_tol=1e-8)
                or not isclose(fraction, saved["coverage_fraction"], abs_tol=1e-9)
                or len(cells) != len(expected)):
            raise ValueError(f"Area or grid coverage changed for {gauge}.")
        for current, prior in zip(cells, expected, strict=True):
            if ((current["latitude_index"], current["longitude_index"]) !=
                (prior["latitude_index"], prior["longitude_index"]) or
                    not isclose(current["weight"], prior["weight"], abs_tol=1e-9, rel_tol=0)):
                raise ValueError(f"Recomputed weights changed for {gauge}.")
        verify_cell_weights({**saved, "grid_coverage_fraction": saved["coverage_fraction"]})
        lon, lat = float(row["gauge_lon"]), float(row["gauge_lat"])
        outlet = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs("EPSG:5070").iloc[0]
        zone_name, expected_offset = ZONES[gauge]
        zone = ZoneInfo(zone_name)
        offsets = [(datetime(2004, month, 1, tzinfo=zone).utcoffset() -
                    datetime(2004, month, 1, tzinfo=zone).dst()).total_seconds() / 3600 for month in (1, 7)]
        if offsets != [expected_offset, expected_offset]:
            raise ValueError(f"Standard time offset differs from the pinned station zone: {gauge}.")
        result[gauge] = {**saved, "outlet_lon": lon, "outlet_lat": lat,
                         "outlet_covered_by_polygon": bool(shape.covers(outlet)),
                         "outlet_distance_to_polygon_m": float(shape.distance(outlet)), "fixed_standard_zone": zone_name,
                         "fixed_utc_offset_hours": expected_offset, "weight_sum": fsum(c["weight"] for c in expected),
                         "effective_cell_count": 1 / fsum(c["weight"] ** 2 for c in expected),
                         "station_metadata_url": f"https://waterdata.usgs.gov/monitoring-location/USGS-{gauge}/"}
    return result


def extract_members(project, work, archive, trial):
    archive_path = project / archive["archive_path"]
    with zipfile.ZipFile(archive_path) as bundle:
        result = {}
        for row in trial["local_camels_members"]:
            key = row["member"]
            info = bundle.getinfo(key)
            if (info.filename, info.file_size, info.compress_size, info.header_offset, info.compress_type,
                info.flag_bits, f"{info.CRC:08x}") != (
                key, row["member_bytes"], row["compressed_bytes"], row["local_header_offset"],
                row["compression_method"], row["zip_flags"], row["member_crc32"],
            ):
                raise ValueError(f"Authorized CAMELS member metadata changed: {key}.")
            local = work / "camels" / key
            reused = local.is_file()
            if reused:
                saved = json.loads(local.with_name(local.name + ".provenance.json").read_bytes())
                source = read_verified(local, saved["sha256"])
                if (saved["archive_sha256"], saved["member"], saved["crc32"]) != (
                    archive["archive_hashes"]["sha256"], key, row["member_crc32"]
                ):
                    raise ValueError(f"Trial source receipt mismatch: {key}.")
            else:
                with bundle.open(info) as stream:
                    source = stream.read(row["member_bytes"] + 1)
            if len(source) != row["member_bytes"] or f"{zlib.crc32(source):08x}" != row["member_crc32"]:
                raise ValueError(f"Decoded CAMELS length or CRC mismatch: {key}.")
            receipt = {"gauge_id": row["gauge_id"], "kind": row["kind"], "member": key,
                       "path": str(local.relative_to(project)), "archive_sha256": archive["archive_hashes"]["sha256"],
                       "bytes": len(source), "compressed_bytes": row["compressed_bytes"],
                       "crc32": row["member_crc32"], "sha256": sha256(source)}
            if not reused:
                write_atomic(local, source)
                write_report(local.with_name(local.name + ".provenance.json"), receipt)
            read_verified(local, receipt["sha256"])
            result[f"{row['gauge_id']}/{row['kind']}"] = {**receipt, "reused": reused}
    return result


def coordinates(project, raw):
    from colab_pardig_sample import decode_chunk

    inventory = json.loads(read_verified(project / COORDINATE_RECEIPT, COORDINATE_RECEIPT_SHA))
    meta = json.loads(read_verified(raw / "zarr_metadata/zarr/time/zarr.json", TIME_METADATA_SHA))
    if (meta["attributes"]["units"] != "minutes since 1999-01-01 00:00:00"
            or meta["attributes"]["calendar"] != "proleptic_gregorian"):
        raise ValueError("Unexpected PARDIG coordinate convention.")
    selected = []
    receipts = []
    for item in inventory["coordinate_objects"]:
        left, right = item["first_minute"], item["last_minute"]
        if left > LAST_MINUTE or right < FIRST_MINUTE:
            continue
        data = read_verified(raw / item["local_path"], item["sha256"])
        observed = decode_chunk(data, meta).tolist()
        if observed != list(range(left, right + CADENCE_MINUTES, CADENCE_MINUTES)):
            raise ValueError(f"Unexpected time-coordinate array for {item['key']}.")
        selected.extend(value for value in observed if FIRST_MINUTE <= value <= LAST_MINUTE)
        receipts.append({"key": item["key"], "sha256": item["sha256"], "compressed_bytes": len(data),
                         "decoded_bytes": len(observed) * 8})
    if selected != list(FRAMES):
        raise ValueError("The cached quarter-hour grid is incomplete for the UTC and padded local windows.")
    return receipts


def decode_rain(raw, sources, gauges):
    import numpy as np
    from colab_pardig_sample import decode_chunk

    meta = json.loads(read_verified(raw / f"zarr_metadata/{LAYOUT}/precipitation/zarr.json", RAIN_METADATA_SHA))
    if meta["attributes"].get("units") != "m h**-1" or meta["attributes"].get("step_type") != "instant":
        raise ValueError("Unexpected PARDIG precipitation rate units or time support.")
    cells = {}
    for gauge in gauges:
        for row in sources["spatial"][gauge]["cell_weights"]:
            lat, lon = row["latitude_index"], row["longitude_index"]
            cells.setdefault(f"precipitation/c/0/{lat // 5}/{lon // 5}", set()).add((lat, lon))
    selection = slice(FIRST_MINUTE // CADENCE_MINUTES, LAST_MINUTE // CADENCE_MINUTES + 1)
    decoded, audit = {}, []
    for key, indices in sorted(cells.items()):
        record = sources["tiles"][key]
        data = read_verified(raw / record["local_path"], record["sha256"])
        tile = decode_chunk(data, meta)
        if tile.nbytes != record["decoded_bytes_per_read"]:
            raise ValueError(f"Unexpected decoded rainfall tile size: {key}.")
        audit.append({"key": key, "compressed_bytes": len(data), "decoded_bytes": tile.nbytes})
        for lat, lon in sorted(indices):
            array = tile[selection, lat % 5, lon % 5].astype(np.float64) * 1000
            if len(array) != len(FRAMES):
                raise ValueError(f"Truncated rainfall frame slice: {key}.")
            decoded[lat, lon] = array
        del data, tile
    return decoded, audit


def build_basin(project, sources, gauge, cells):
    import numpy as np
    from colab_stage_02_pilot_compare import indexed_camels

    def member(kind):
        receipt = sources["camels"][f"{gauge}/{kind}"]
        return read_verified(project / receipt["path"], receipt["sha256"]).decode("ascii")

    area, forcing, discharge = indexed_camels(member("daymet"), member("discharge"), gauge)
    discharge = {label: value for label, value in discharge.items() if label in DATE_SET}
    receipt = sources["camels"][f"{gauge}/daymet"]
    weather = daymet_weather(project, {**receipt, "member": receipt["path"]}, DATE_SET)
    spatial = sources["spatial"][gauge]
    offsets = spatial["fixed_utc_offset_hours"]
    weights = [item["weight"] for item in spatial["cell_weights"]]
    series = [cells[item["latitude_index"], item["longitude_index"]] for item in spatial["cell_weights"]]
    rainfall = integrate_basin_dates(FIRST, END, FRAMES, series, weights, offsets)
    rows = []
    for label, rain in zip(DATES, rainfall, strict=True):
        if rain["date_label"] != label.isoformat():
            raise ValueError(f"Unexpected PARDIG date label for {gauge}.")
        row = new_row(gauge, label, rain, (area, forcing, discharge), weather)
        row["pardig_provenance"] = "expansion_trial_2004"
        within = row["target_date_label"] < END
        has_target = row["target_discharge_ft3_s"] is not None
        common_rain = row["daymet_precip_mm"] is not None
        row.update(target_within_block=within, common_rain_available=common_rain and rain[RAIN_FIELDS[0]] is not None)
        for field in RAIN_FIELDS:
            paired = within and has_target and common_rain and rain[field] is not None
            row[f"rain_and_target_pair_{field}"] = paired
            row[f"eligible_{field}"] = paired and row["daymet_weather_complete"]
        row["eligible_within_block"] = row[f"eligible_{RAIN_FIELDS[0]}"]
        row["eligible_within_block_all_windows"] = all(row[f"eligible_{field}"] for field in RAIN_FIELDS)
        rows.append(row)
    add_history_availability(rows)
    dominant = max(range(len(weights)), key=weights.__getitem__)
    dominant_depths = integrate_basin_dates(FIRST, END, FRAMES, [series[dominant]], [1.0], offsets)
    comparisons = [abs(r["pardig_right_mm"] - d["pardig_right_mm"])
                   for r, d in zip(rows, dominant_depths, strict=True)
                   if r["pardig_right_mm"] is not None and d["pardig_right_mm"] is not None]
    diagnostics = {
        "source_frames_per_cell": len(FRAMES), "source_cell_frame_observations": len(FRAMES) * len(series),
        "invalid_source_cell_frames": sum(int((~np.isfinite(array) | (array < 0)).sum()) for array in series),
        "utc_valid_right_endpoint_frames": sum(row["pardig_valid_right_frames_of_96"] for row in rows),
        "daily_minimum_valid_utc_area_fraction": min(row["pardig_minimum_valid_area_fraction"] for row in rows),
        "daily_minimum_valid_local_area_fraction": min(row["local_minimum_valid_area_fraction"] for row in rows),
        "dominant_cell_vs_area_weighted_utc_comparable_days": len(comparisons),
        "dominant_cell_utc_mean_absolute_change_mm": fsum(comparisons) / len(comparisons) if comparisons else None,
        "dominant_cell_utc_max_absolute_change_mm": max(comparisons, default=None),
    }
    return {"gauge_id": gauge, "frame_diagnostics": diagnostics, "rows": [
        {**row, "date_label": row["date_label"].isoformat(), "target_date_label": row["target_date_label"].isoformat()}
        for row in rows
    ]}


def daily_rows(checkpoints):
    rows = []
    for gauge in GAUGES:
        selected = checkpoints[gauge]["rows"]
        if [row["date_label"] for row in selected] != [label.isoformat() for label in DATES]:
            raise ValueError(f"Checkpoint calendar coverage changed for {gauge}.")
        for row in selected:
            current = {**row, "date_label": date.fromisoformat(row["date_label"]),
                       "target_date_label": date.fromisoformat(row["target_date_label"])}
            if current["gauge_id"] != gauge or current["target_date_label"] != current["date_label"] + DAY:
                raise ValueError(f"Unexpected basin or nominal successor for {gauge}.")
            rows.append(current)
    index = {(row["gauge_id"], row["date_label"]): row for row in rows}
    for row in rows:
        successor = index.get((row["gauge_id"], row["target_date_label"]))
        expected = ((successor["discharge_ft3_s"], successor["discharge_qc"], successor["discharge_row_present"]) if successor
                    else (None, None, False))
        if (row["target_discharge_ft3_s"], row["target_discharge_qc"], row["target_discharge_present"]) != expected:
            raise ValueError("A nominal next-day target differs from the exact calendar successor.")
    return rows


def worker(project, definition, phase, work):
    started = perf_counter()
    data = definition.read_bytes()
    digest = sha256(data)
    sources = json.loads(data)
    directory = work / ("warm" if phase == "warm" else "restart")
    target = GAUGES[:1] if phase == "interrupt" else GAUGES
    payloads, missing = {}, []
    for gauge in target:
        path = directory / f"{gauge}.json"
        if path.is_file():
            if phase != "resume":
                raise ValueError("Expected empty checkpoints for the interruption or independent rebuild.")
            payloads[gauge] = checkpoint_payload(path, digest, gauge)
        else:
            missing.append(gauge)
    reused = sorted(payloads)
    if phase == "resume" and reused != list(GAUGES[:1]):
        raise ValueError("The interrupted worker must leave exactly its first committed gauge.")
    raw = project / sources["pardig_raw"]
    cells, tiles = decode_rain(raw, sources, missing)
    for gauge in missing:
        payload = build_basin(project, sources, gauge, cells)
        path = directory / f"{gauge}.json"
        save_checkpoint(path, digest, payload)
        payloads[gauge] = checkpoint_payload(path, digest, gauge)
    report = {
        "phase": phase, "built_checkpoints": missing, "reused_checkpoints": reused,
        "checkpoint_sha256": {key: sha256((directory / f"{key}.json").read_bytes()) for key in payloads},
        "checkpoint_bytes": sum((directory / f"{key}.json").stat().st_size for key in payloads),
        "archive_body_bytes": 0, "tiles_decoded": len(tiles),
        "compressed_rainfall_bytes_read": sum(row["compressed_bytes"] for row in tiles),
        "decoded_rainfall_bytes": sum(row["decoded_bytes"] for row in tiles),
    }
    if phase != "interrupt":
        table = csv_bytes(daily_rows(payloads))
        write_atomic(directory / "trial.csv", table)
        report["dataset_sha256"] = sha256(table)
        report["dataset_bytes"] = len(table)
    report.update(wall_seconds=perf_counter() - started, peak_rss_bytes=process_peak_rss_bytes())
    write_report(work / f"{phase}.json", report)
    return INTERRUPTED if phase == "interrupt" else 0


def run_phase(project, definition, phase, work):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(project / "notebooks"), str(project))),
           "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", str(project),
                             str(definition), phase, str(work)], cwd=project, env=env, capture_output=True, text=True)
    if result.returncode != (INTERRUPTED if phase == "interrupt" else 0):
        raise RuntimeError(f"{phase} worker stopped (exit {result.returncode}): {result.stderr.strip()[-3200:]}")
    return {"exit_code": result.returncode, **json.loads((work / f"{phase}.json").read_bytes())}


def describe_coverage(rows):
    def summary(subset):
        return {**coverage(subset), "eligible_pairs_by_variant": {
            field: sum(row[f"eligible_{field}"] for row in subset) for field in RAIN_FIELDS
        }, "rain_and_target_pairs_by_variant": {
            field: sum(row[f"rain_and_target_pair_{field}"] for row in subset) for field in RAIN_FIELDS
        }, "daymet_field_availability_basin_days": {
            field: sum(row[field] is not None for row in subset) for field in DAYMET_FIELDS
        }, "leap_days": sum(row["date_label"] == date(2004, 2, 29) for row in subset),
            "source_hours": sorted({row["daymet_source_hour"] for row in subset if row["daymet_source_hour"] is not None})}

    return {"common_daymet_input_fields": list(COMMON_DAYMET),
            "all": summary(rows), "by_gauge": {gauge: summary([row for row in rows if row["gauge_id"] == gauge])
                                               for gauge in GAUGES}}


def expansion_plan(project, screen, grids, trial, tiles, warm, acquisition, sources):
    path = "outputs/tables/stage_03_catchment_screen_acquisition.json"
    scope = json.loads(read_verified(project / path, screen["outputs"][path]))
    old_tiles = {row["key"] for row in scope["rainfall_objects"] if row["status"] == "verified_cached"}
    expected_old = scope["resource_estimates"]["rainfall"]["verified_cached_tiles"]
    if len(old_tiles) != expected_old:
        raise ValueError("The approved prior rainfall cache inventory changed.")
    approved_gauges = set(scope["development_gauges"])
    additions = set(trial["all_25_member_pairs"])
    if len(approved_gauges) != 30 or not set(GAUGES) <= additions <= approved_gauges:
        raise ValueError("The verified expansion population changed.")
    remaining = [row for row in scope["rainfall_objects"] if row["key"] not in old_tiles | tiles.keys()]
    camels = [member for gauge in sorted(additions - set(GAUGES)) for member in trial["all_25_member_pairs"][gauge]]
    candidate_keys = {key for gauge in additions for key in grids[gauge]["rainfall_tile_keys"]}
    other_2004_keys = {key for gauge in additions - set(GAUGES) for key in grids[gauge]["rainfall_tile_keys"]}
    passes = len(candidate_keys) * 15 + len(other_2004_keys)
    per_pass = trial["pardig_objects"][0]["decoded_bytes_per_read"]
    external = sum(row["compressed_bytes"] for row in remaining)
    trial_table_bytes = warm["dataset_bytes"]
    remaining_basin_days = 175320 - 29220 - len(DATES) * len(GAUGES)
    observed = acquisition["archive_bytes_observed_this_run"]
    return {
        "status": "proposal_pending_approval", "full_development_gauges": len(approved_gauges),
        "target_calendar": "1999–2014", "full_basin_days": 175320, "already_accepted_basin_days": 29220,
        "reusable_trial_basin_days": 1830, "remaining_basin_days_to_build": remaining_basin_days,
        "reusable_rainfall_tiles": len(old_tiles | tiles.keys()), "remaining_rainfall_objects": remaining,
        "remaining_external_rainfall_bytes": external, "remaining_external_camels_or_coordinate_bytes": 0,
        "remaining_local_camels_members": len(camels), "remaining_camels_decoded_bytes": sum(row["member_bytes"] for row in camels),
        "reusable_trial_camels_members": len(sources["camels"]), "remaining_tile_decode_passes_year_batched": passes,
        "remaining_decoded_rainfall_bytes_year_batched": passes * per_pass,
        "remaining_estimated_daily_table_bytes": round(trial_table_bytes * remaining_basin_days / 1830),
        "remaining_estimated_checkpoint_bytes": round(warm["checkpoint_bytes"] * remaining_basin_days / 1830),
        "estimated_warm_seconds_scaled_by_decode_volume": round(warm["wall_seconds"] * passes * per_pass / warm["decoded_rainfall_bytes"], 1),
        "estimated_cold_acquisition_seconds_scaled_by_body_volume": round(acquisition["wall_seconds"] * external / observed, 1)
        if observed == CAP else None,
        "estimation_limits": "Volume-scaled estimates omit runtime variation and differences in cells per year.",
        "processing_plan": ["Reuse accepted five-gauge daily outputs, trial gauge-year rows and raw source receipts.",
                            "Verify existing caches and pin remaining rainfall generations and provider checksums.",
                            "Extract only remaining approved local CAMELS members with CRC and SHA-256 checks.",
                            "Batch missing years with verified UTC and local-standard endpoint padding.",
                            "Checkpoint by gauge-year and verify dataset and checkpoint hashes on an independent rebuild.",
                            "Rebuild only exact successor pairs across validated adjacent date labels and recompute eligibility on the full calendar."],
    }


def summarize_report(report, report_path):
    """Format the saved trial result without opening the archive or acquiring data."""
    summary = {key: report[key] for key in ("status", "issue", "dataset", "artifacts", "coordinates",
                                            "restart_verified", "acquisition", "benchmarks", "cold_pipeline_wall_seconds",
                                            "cold_pipeline_was_uncached", "wall_seconds", "peak_rss_bytes") if key in report}
    summary["report"] = str(report_path)
    if report["status"] == "passed":
        summary["coverage"] = {key: report["coverage"]["all"][key] for key in (
            "basin_days", "leap_days", "daymet_weather_complete_basin_days", "discharge_available_basin_days",
            "eligible_pairs_by_variant", "eligible_within_block_pairs_all_windows",
        )}
        summary["remaining_expansion"] = {key: report["remaining_expansion"][key] for key in (
            "remaining_basin_days_to_build", "remaining_external_rainfall_bytes", "remaining_local_camels_members",
            "remaining_decoded_rainfall_bytes_year_batched",
        )}
    return summary


def run(project):
    project = Path(project).resolve()
    work = project / "data/interim" / STEM
    work.mkdir(parents=True, exist_ok=True)
    lock = work / "execution.lock"
    lock.mkdir()
    report = {"status": "stopped", "scope": list(GAUGES), "year": 2004,
              "acquisition": {"archive_body_cap_bytes": CAP}, "benchmarks": {}}
    started = perf_counter()
    try:
        screen, archive, trial, catalog, grids, records = preflight(project)
        raw = project / "data/raw/pardig"
        geometry_started = perf_counter()
        footprint = verified_geometry(project, screen, catalog, grids)
        report["geometry_verification_wall_seconds"] = perf_counter() - geometry_started
        coordinate_started = perf_counter()
        coord = coordinates(project, raw)
        report["coordinate_verification_wall_seconds"] = perf_counter() - coordinate_started
        archive_path = project / archive["archive_path"]
        before = archive_path.stat()
        local_start = perf_counter()
        print("2004 trial: verifying the existing CAMELS archive checksum", flush=True)
        if archive_hashes(archive_path) != archive["archive_hashes"]:
            raise ValueError("The complete CAMELS archive differs from its promoted archive receipt.")
        report["archive_verification_wall_seconds"] = perf_counter() - local_start
        local_start = perf_counter()
        camels = extract_members(project, work, archive, trial)
        report["local_camels_extraction_and_integrity_wall_seconds"] = perf_counter() - local_start
        print("2004 trial: verifying or acquiring the eleven approved rainfall tiles", flush=True)
        tiles = fetch(raw, records, work, TRIAL_SHA, report["acquisition"])
        sources = {"scope_sha256": TRIAL_SHA, "pardig_raw": str(raw.relative_to(project)), "spatial": footprint,
                   "coordinates": coord, "camels": {key: {k: v for k, v in value.items() if k != "reused"}
                                                     for key, value in camels.items()},
                   "tiles": {key: {**records[key], "sha256": digest} for key, digest in tiles.items()},
                   "processing_sha256": sha256(Path(__file__).read_bytes())}
        execution = work / "benchmarks" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        definition = execution / "inputs.json"
        write_atomic(definition, json_bytes(sources))
        phases = report["benchmarks"]
        for phase in ("interrupt", "resume", "warm"):
            print(f"2004 trial: {phase} checkpoint phase", flush=True)
            phases[phase] = run_phase(project, definition, phase, execution)
        interrupted, resumed, warm = (phases[key] for key in ("interrupt", "resume", "warm"))
        if (interrupted["built_checkpoints"] != list(GAUGES[:1]) or resumed["reused_checkpoints"] != list(GAUGES[:1])
                or interrupted["checkpoint_sha256"][GAUGES[0]] != resumed["checkpoint_sha256"][GAUGES[0]]
                or warm["reused_checkpoints"] or warm["archive_body_bytes"]
                or warm["checkpoint_sha256"] != resumed["checkpoint_sha256"]
                or warm["dataset_sha256"] != resumed["dataset_sha256"]):
            raise ValueError("Warm rebuild and resumed dataset or checkpoints differed.")
        hashes = {"input_sha256": sha256(definition.read_bytes()), "dataset_sha256": resumed["dataset_sha256"],
                  "checkpoint_sha256": resumed["checkpoint_sha256"]}
        table = read_verified(execution / "restart/trial.csv", hashes["dataset_sha256"])
        read_verified(execution / "warm/trial.csv", hashes["dataset_sha256"])
        checkpoints = {gauge: checkpoint_payload(execution / "restart" / f"{gauge}.json", hashes["input_sha256"], gauge)
                       for gauge in GAUGES}
        rows = daily_rows(checkpoints)
        dataset = project / "data/processed" / f"{STEM}.csv"
        for relative, digest in {**screen["accepted_dataset_digests"], **screen["outputs"]}.items():
            read_verified(project / relative, digest)
        check_preserved_attempts(project, fresh=True)
        after = archive_path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            raise ValueError("The archived input changed during the trial.")
        write_atomic(dataset, table)
        read_verified(dataset, hashes["dataset_sha256"])
        report.update(status="passed", dataset=str(dataset.relative_to(project)), artifacts=hashes,
                      verified_archive_sha256=archive["archive_hashes"]["sha256"],
                      coverage=describe_coverage(rows), spatial=footprint, coordinates={
                          "first_utc": utc_string(FIRST_MINUTE), "last_utc": utc_string(LAST_MINUTE),
                          "verified_frames": len(FRAMES), "cadence_minutes": CADENCE_MINUTES, "objects": coord},
                      rainfall_frame_diagnostics={key: item["frame_diagnostics"] for key, item in checkpoints.items()},
                      sensitivity={"all": sensitivity(rows), **{
                          gauge: sensitivity([row for row in rows if row["gauge_id"] == gauge]) for gauge in GAUGES}},
                      camels=camels, checkpoint_folder=str(execution.relative_to(project)),
                      restart_verified=True, source_bundle=str(definition.relative_to(project)),
                      cold_pipeline_wall_seconds=sum(phases[p]["wall_seconds"] for p in ("interrupt", "resume"))
                      + report["acquisition"]["wall_seconds"] + report["local_camels_extraction_and_integrity_wall_seconds"]
                      + report["geometry_verification_wall_seconds"] + report["coordinate_verification_wall_seconds"],
                      cold_pipeline_was_uncached=report["acquisition"]["archive_bytes_observed_this_run"] == CAP
                      and not any(item["reused"] for item in camels.values()),
                      persistent_storage_bytes={"dataset": len(table), "camels_members": sum(r["bytes"] for r in camels.values()),
                                                "verified_rainfall_tiles": sum(r["size_bytes"] for r in records.values()),
                                                "resumed_and_warm_checkpoints": resumed["checkpoint_bytes"] + warm["checkpoint_bytes"]},
                      max_staged_file_bytes=max(report["acquisition"]["max_object_staging_bytes"], len(table),
                                               max(f.stat().st_size for f in (execution / "restart").glob("*.json"))),
                      benchmark_working_storage_bytes=sum(f.stat().st_size for f in execution.rglob("*") if f.is_file()),
                      remaining_expansion=expansion_plan(project, screen, grids, trial, tiles, warm, report["acquisition"], sources))
    except Exception as error:
        report.update(status="stopped", issue=f"{type(error).__name__}: {error}")
    finally:
        report["wall_seconds"] = perf_counter() - started
        report["peak_rss_bytes"] = max([process_peak_rss_bytes(),
                                        *(phase["peak_rss_bytes"] for phase in report["benchmarks"].values())])
        target = project / "outputs/tables" / (f"{STEM}.json" if report["status"] == "passed" else f"{STEM}_stopped.json")
        write_report(target, report)
        lock.rmdir()
    return summarize_report(report, target.relative_to(project))


if __name__ == "__main__" and len(sys.argv) == 6 and sys.argv[1] == "--worker":
    raise SystemExit(worker(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], Path(sys.argv[5])))
