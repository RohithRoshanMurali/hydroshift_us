"""Build the authorized 30-gauge retrospective dataset in restart-safe year blocks."""

import argparse
import csv
import fcntl
import io
import json
import os
import shutil
import subprocess
import sys
import zlib
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from math import fsum, isclose, isfinite
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import checkpoint_payload, json_bytes, save_checkpoint
from colab_stage_03_camels_full_archive import archive_hashes, check_preserved_attempts
from colab_stage_03_camels_geometry_validation import area_band
from colab_stage_03_camels_index import SCREEN, approved_inputs
from colab_stage_03_expansion_trial_2004 import (
    AUTHORIZATION, COORDINATE_RECEIPT, COORDINATE_RECEIPT_SHA, GAUGES as TRIAL_GAUGES,
    RAIN_METADATA_SHA, TIME_METADATA_SHA, ZONES as TRIAL_ZONES, extract_members, preflight as trial_inputs,
)
from colab_stage_03_full_period_1999_2014 import (
    DATES, END, FIRST, SEASONS, coverage_csv, new_row, rainfall_magnitude, sensitivity_csv, validate_full_coordinates,
)
from colab_stage_03_multiyear_2000_2004 import COMMON_DAYMET, HISTORY_FIELDS, PARDIG_FIELDS, coverage, daymet_weather, sensitivity
from colab_stage_03_test_batch_2000 import LAYOUT, sha256
from colab_stage_03_window_sensitivity import STANDARD_UTC_OFFSETS_H
from pardig_trial_transfer import fetch, normalized_tiles
from src.data.multiyear_coverage import DAY, HISTORY_LENGTHS, RAIN_FIELDS, add_history_availability, calendar_labels, integrate_basin_dates, minute
from src.data.pilot_processing import CADENCE_MINUTES, verify_cell_weights

STEM = "stage_03_development_1999_2014"
CAP = 272_930_886
EXPECTED_DAYS = 175_320
EXPECTED_PAIRS = 175_290
YEARS = range(1999, 2015)
DATE_SET = frozenset(DATES)
REFERENCE_FILES = {
    "data/processed/stage_03_full_period_1999_2014.csv": "a980dffa2930cbf48c10e411109c2aceeba75f3ce3e9297b3414a2f14af2c2f3",
    "data/processed/stage_03_expansion_trial_2004.csv": "1a3871fc6219848ed493861d615f29a36ce27bfc530c251dfa94d47b48151b21",
}
TRIAL_REPORT = "outputs/tables/stage_03_expansion_trial_2004.json"
TRIAL_REPORT_SHA = "8cdf38e27d0b04e86b50a7bdbc090efe9e08816444c9dfd167b7dcdb5e4bf876"
TRIAL_LEDGER_SHA = "f29cb0ea8cfc2e18c52e4fa56bd9212c869dfc03876e2cd899d39d071335a45e"
BUDGET_MEMORY = 3 * 1024**3
BUDGET_STORAGE = 2 * 1024**3
# Fixed standard-time research windows at the CAMELS metadata outlet coordinates.
# UTC offsets exclude DST and do not characterize historical CAMELS observation windows.
ADDITIONAL_OFFSETS = {
    "02108000": -5, "02300700": -5, "02465493": -6, "05057200": -6, "06154410": -7,
    "06191500": -7, "07346045": -6, "08198500": -6, "09306242": -7, "10166430": -7,
    "10258000": -8, "11237500": -8, "11299600": -8, "11476600": -8, "12073500": -8,
    "12114500": -8, "12147600": -8, "12178100": -8, "12189500": -8, "14137000": -8,
}
OFFSETS = {**STANDARD_UTC_OFFSETS_H, **{g: zone[1] for g, zone in TRIAL_ZONES.items()}, **ADDITIONAL_OFFSETS}
TARGET_FIELDS = ("target_discharge_present", "target_discharge_ft3_s", "target_discharge_qc", "target_flow_depth_mm_day")


def read_json(path, digest):
    return json.loads(read_verified(path, digest))


def csv_payload(rows, fields=None):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields if fields is not None else list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def keys_for(weights):
    return {f"precipitation/c/0/{item['latitude_index']//5}/{item['longitude_index']//5}" for item in weights}


def inventory_inputs(project):
    screen, archive, trial, catalog, grids, trial_tiles = trial_inputs(project)
    _, additions, _, _, old_receipts = approved_inputs(project)
    report = read_json(project / TRIAL_REPORT, TRIAL_REPORT_SHA)
    read_verified(project / "data/interim/stage_03_expansion_trial_2004/transfer_ledger.json", TRIAL_LEDGER_SHA)
    if report["status"] != "passed" or not report["restart_verified"]:
        raise ValueError("The accepted 2004 trial receipt must record a pass and restart verification.")
    development_path = f"{SCREEN}_development_manifest.json"
    manifest = read_json(project / development_path, screen["outputs"][development_path])["proposed"]
    gauges = sorted(item["gauge_id"] for item in manifest)
    strata = Counter(item["stratum"] for item in manifest)
    if len(set(gauges)) != 30 or set(gauges) != set(grids) or set(OFFSETS) != set(gauges) or len(strata) != 5 or set(strata.values()) != {6}:
        raise ValueError("The approved thirty gauges, geometries, strata or fixed standard offsets differ.")
    coordinate = read_json(project / COORDINATE_RECEIPT, COORDINATE_RECEIPT_SHA)
    path = f"{SCREEN}_acquisition.json"
    screen_inventory = read_json(project / path, screen["outputs"][path])
    all_tiles = {row["key"]: row for row in screen_inventory["rainfall_objects"]}
    remaining = normalized_tiles(report["remaining_expansion"]["remaining_rainfall_objects"], expected_count=57, cap=CAP)
    prior_tiles = {row["key"]: row for row in coordinate["rainfall_tiles"]}
    trial_hashes = {**report["acquisition"]["acquired_tiles"], **report["acquisition"]["reused_tiles"]}
    sets = (prior_tiles.keys(), trial_tiles.keys(), remaining.keys())
    if (len(prior_tiles) != 14 or set(trial_hashes) != set(trial_tiles)
            or len(all_tiles) != 82 or set().union(*sets) != all_tiles.keys()
            or any(set(keys_for(g["cell_weights"])) != set(g["rainfall_tile_keys"]) for g in grids.values())
            or set().union(*(keys_for(g["cell_weights"]) for g in grids.values())) != all_tiles.keys()):
        raise ValueError("The approved 14 + 11 + 57 tile partition differs from the frozen basin weights.")
    normalized_cache = {}
    for key, prior in prior_tiles.items():
        listed = all_tiles[key]
        if (prior["compressed_bytes"], prior["generation"], prior["sha256"], prior["url"]) != (
            listed["compressed_bytes"], listed["provider_generation"], listed["sha256"], listed["url"]
        ):
            raise ValueError(f"The original rainfall receipt differs from the screen: {key}.")
        normalized_cache[key] = {**listed, **prior, "size_bytes": prior["compressed_bytes"], "origin": "accepted_original"}
    for key, tile in {**trial_tiles, **remaining}.items():
        if any(tile[field] != all_tiles[key][field] for field in all_tiles[key]):
            raise ValueError(f"Acquisition metadata differs from the screen: {key}.")
        if key in trial_tiles:
            normalized_cache[key] = {**tile, "sha256": trial_hashes[key], "origin": "accepted_trial"}
    for key, tile in all_tiles.items():
        implied = {g for g in gauges if key in grids[g]["rainfall_tile_keys"]}
        if implied != set(tile["gauge_ids"]):
            raise ValueError(f"Tile-to-catchment linkage differs: {key}.")

    index_path = project / AUTHORIZATION / "complete_index.json"
    index = {row["member"]: row for row in read_json(index_path, archive["index_artifacts"][index_path.name]["sha256"])}
    members = [row for gauge in additions for row in trial["all_25_member_pairs"][gauge]]
    expected = {(g, k) for g in additions for k in ("daymet", "discharge")}
    if (len(members) != len(expected)
            or {(row["gauge_id"], row["kind"]) for row in members} != expected
            or len({row["member"] for row in members}) != len(members)
            or any({k: v for k, v in row.items() if k not in ("gauge_id", "kind", "huc02")} != index[row["member"]]
                   for row in members)):
        raise ValueError("An approved CAMELS member differs from the verified ZIP index.")
    existing = {}
    for receipt in old_receipts:
        if receipt["kind"] == "documentation":
            continue
        member = receipt["archive_member"]
        existing[f"{receipt['gauge_id']}/{receipt['kind']}"] = {
            "path": f"data/raw/camels/{member}", "member": member,
            "bytes": receipt["member_bytes"], "crc32": receipt["member_crc32"], "sha256": receipt["member_sha256"],
        }
    trial_members = {f"{row['gauge_id']}/{row['kind']}": row for row in members if row["gauge_id"] in TRIAL_GAUGES}
    if report["camels"].keys() != trial_members.keys():
        raise ValueError("The accepted trial CAMELS source membership changed.")
    for key, receipt in report["camels"].items():
        entry = trial_members[key]
        if (receipt["member"], receipt["bytes"], receipt["crc32"], receipt["archive_sha256"]) != (
            entry["member"], entry["member_bytes"], entry["member_crc32"], archive["archive_hashes"]["sha256"]
        ):
            raise ValueError(f"Trial CAMELS receipt changed: {key}.")
        existing[key] = receipt
    for receipt in existing.values():
        row = index[receipt["member"]]
        if (receipt["bytes"], receipt["crc32"]) != (row["member_bytes"], row["member_crc32"]):
            raise ValueError(f"Accepted CAMELS receipt differs from the complete index: {receipt['member']}.")
    new_members = [row for row in members if row["gauge_id"] not in TRIAL_GAUGES]
    if len(existing) != 20 or len(new_members) != 40:
        raise ValueError("Expected twenty reusable and forty remaining authorized CAMELS members.")
    return {
        "gauges": gauges, "catalog": {g: catalog[g] for g in gauges},
        "strata": {row["gauge_id"]: row["stratum"] for row in manifest}, "grids": grids,
        "screen": screen, "archive": archive, "coordinate": coordinate, "cache": normalized_cache,
        "remaining": remaining, "camels_reuse": existing, "camels_needed": new_members,
    }


def verified_geometry(project, inputs):
    import geopandas as gpd
    from shapely.geometry import Point
    from shapely.ops import unary_union

    from colab_pardig_pilot_plan import ANCHOR, SIMPLIFIED_MEMBER, check_polygon_features, grid_cells

    raw = project / "data/raw/camels"
    footprints = raw / "basin_set_full_res.zip"
    read_verified(footprints, inputs["screen"]["metadata_sha256"][footprints.name])
    query = ", ".join(str(int(gauge)) for gauge in inputs["gauges"])
    frame = gpd.read_file(f"zip://{footprints}!HCDN_nhru_final_671.shp", columns=["hru_id"], where=f"hru_id IN ({query})")
    frame.index = frame["hru_id"].map(lambda value: f"{int(value):08d}")
    if len(frame) != len(inputs["gauges"]) or set(frame.index) != set(inputs["gauges"]) or frame.crs.to_epsg() != 4269:
        raise ValueError("The approved CAMELS gauge identities or CRS changed.")
    check_polygon_features(frame.geometry, "Native")
    shapes = frame.geometry.to_crs("EPSG:5070")
    for suffix in (".shp", ".shx", ".dbf", ".prj"):
        component = (raw / SIMPLIFIED_MEMBER).with_suffix(suffix)
        receipt = json.loads(component.with_name(f"{component.name}.provenance.json").read_bytes())
        read_verified(component, receipt["member_sha256"])
    anchor = gpd.read_file(raw / SIMPLIFIED_MEMBER, columns=["GAGEID"], where=f"GAGEID = '{ANCHOR}'")
    if anchor.empty or anchor.crs.to_epsg() != 5070 or set(anchor["GAGEID"].astype(str)) != {ANCHOR}:
        raise ValueError("The original simplified anchor geometry changed.")
    check_polygon_features(anchor.geometry, "Accepted anchor")
    shapes.loc[ANCHOR] = unary_union(anchor.geometry.tolist())
    result = {}
    for gauge in inputs["gauges"]:
        saved, shape, candidate = inputs["grids"][gauge], shapes.loc[gauge], inputs["catalog"][gauge]
        weights = saved["cell_weights"]
        fraction, cells = grid_cells(shape)
        if (not isclose(shape.area / 1e6, saved["polygon_area_km2"], rel_tol=1e-8)
                or not isclose(fraction, saved["coverage_fraction"], abs_tol=1e-9)
                or len(cells) != len(weights)
                or any((a["latitude_index"], a["longitude_index"]) != (b["latitude_index"], b["longitude_index"])
                       or not isclose(a["weight"], b["weight"], abs_tol=1e-9, rel_tol=0)
                       for a, b in zip(cells, weights, strict=True))):
            raise ValueError(f"Reopened geometry or recomputed grid weights differ: {gauge}.")
        verify_cell_weights({**saved, "grid_coverage_fraction": saved["coverage_fraction"]})
        lon, lat = float(candidate["gauge_lon"]), float(candidate["gauge_lat"])
        outlet = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs("EPSG:5070").iloc[0]
        result[gauge] = {**saved, "fixed_utc_offset_hours": OFFSETS[gauge],
                         "outlet_lon": lon, "outlet_lat": lat, "outlet_covered_by_polygon": bool(shape.covers(outlet)),
                         "outlet_distance_to_polygon_m": float(shape.distance(outlet)),
                         "effective_cell_count": 1 / fsum(c["weight"] ** 2 for c in weights),
                         "stratum": inputs["strata"][gauge], "drainage_area_band": area_band(saved["gages2_area_km2"])}
    return result


def read_member(project, receipt):
    data = read_verified(project / receipt["path"], receipt["sha256"])
    if len(data) != receipt["bytes"] or f"{zlib.crc32(data):08x}" != receipt["crc32"]:
        raise ValueError(f"Local CAMELS member failed size or CRC verification: {receipt['member']}.")
    return data.decode("ascii")


def verify_cache(raw, records):
    for key, record in records.items():
        data = read_verified(raw / record["local_path"], record["sha256"])
        if len(data) != record["size_bytes"]:
            raise ValueError(f"Verified rainfall cache size changed: {key}.")


def coordinate_check(raw, inventory):
    from colab_pardig_sample import decode_chunk

    metadata = read_json(raw / "zarr_metadata/zarr/time/zarr.json", TIME_METADATA_SHA)
    if (metadata["attributes"]["units"], metadata["attributes"]["calendar"]) != (
        "minutes since 1999-01-01 00:00:00", "proleptic_gregorian"
    ):
        raise ValueError("PARDIG coordinate conventions differ from the accepted source contract.")
    ordered = inventory["verified_cached_coordinate_objects"]
    if ([row["key"] for row in ordered] != [f"time/c/{i}" for i in range(11)]
            or any(b["first_minute"] - a["last_minute"] != CADENCE_MINUTES for a, b in zip(ordered, ordered[1:]))):
        raise ValueError("A time-coordinate chunk seam is missing, duplicated or out of order.")
    return validate_full_coordinates(raw, inventory, metadata, decode_chunk)


def preflight_resources(project, raw, spatial):
    import psutil

    tmp = Path(os.environ.get("TMPDIR", "/tmp"))
    available = {"memory": psutil.virtual_memory().available, "temporary": shutil.disk_usage(tmp).free,
                 "persistent": shutil.disk_usage(project).free}
    if (available["memory"] < BUDGET_MEMORY or min(available["temporary"], available["persistent"]) < BUDGET_STORAGE
            or shutil.disk_usage(raw).free < BUDGET_STORAGE):
        raise RuntimeError(f"Insufficient memory or storage for bounded processing: {available}.")
    return {"available_bytes": available, "minimum_available_memory_bytes": BUDGET_MEMORY,
            "minimum_free_bytes_per_filesystem": BUDGET_STORAGE, "largest_checkpoint_block_calendar_days": 366,
            "gauge_cell_references": sum(len(row["cell_weights"]) for row in spatial.values())}


def checkpoint_specs(gauges):
    return [(year, gauge) for year in YEARS for gauge in gauges if gauge not in PILOT_GAUGES
            and (year != 2004 or gauge not in TRIAL_GAUGES)]


def checkpoint_path(folder, year, gauge):
    return folder / "checkpoints" / str(year) / f"{gauge}.json"


def reopen_shard(path, scope, gauge, labels):
    payload = checkpoint_payload(path, scope, gauge)
    if [row["date_label"] for row in payload["rows"]] != labels:
        raise ValueError(f"A committed checkpoint differs from its exact calendar: {path}.")
    return payload


def load_year_cells(raw, metadata, sources, gauges, frames, usage):
    import numpy as np

    from colab_pardig_sample import decode_chunk

    requested = defaultdict(set)
    for gauge in gauges:
        for cell in sources["spatial"][gauge]["cell_weights"]:
            lat, lon = cell["latitude_index"], cell["longitude_index"]
            requested[f"precipitation/c/0/{lat//5}/{lon//5}"].add((lat, lon))
    selection = slice(frames[0] // CADENCE_MINUTES, frames[-1] // CADENCE_MINUTES + 1)
    result = {}
    for key, indices in sorted(requested.items()):
        record = sources["tiles"][key]
        compressed = read_verified(raw / record["local_path"], record["sha256"])
        tile = decode_chunk(compressed, metadata)
        if tile.nbytes != record["decoded_bytes_per_read"]:
            raise ValueError(f"Unexpected decoded rainfall bytes: {key}.")
        usage["tile_reads"] += 1
        usage["compressed_bytes_read"] += len(compressed)
        usage["decoded_bytes"] += tile.nbytes
        for lat, lon in sorted(indices):
            array = tile[selection, lat % 5, lon % 5].astype(np.float64) * 1000
            if len(array) != len(frames):
                raise ValueError(f"Incomplete rainfall coordinates for {key}.")
            result[lat, lon] = array
        del compressed, tile
    return result


def build_shards(raw, work, sources, scope, usage):
    import numpy as np

    metadata = read_json(raw / f"zarr_metadata/{LAYOUT}/precipitation/zarr.json", RAIN_METADATA_SHA)
    if (metadata["attributes"].get("units"), metadata["attributes"].get("step_type")) != ("m h**-1", "instant"):
        raise ValueError("Unexpected PARDIG rate units or temporal support.")
    specs_by_year = defaultdict(list)
    for year, gauge in checkpoint_specs(sources["gauges"]):
        specs_by_year[year].append(gauge)
    for year, gauges in specs_by_year.items():
        first, end = date(year, 1, 1), date(year + 1, 1, 1)
        labels = [d.isoformat() for d in calendar_labels(first, end)]
        pending = []
        for gauge in gauges:
            path = checkpoint_path(work, year, gauge)
            if path.exists():
                reopen_shard(path, scope, gauge, labels)
                usage["shards_reused"] += 1
            else:
                pending.append(gauge)
        if not pending:
            continue
        frames = range(minute(first), minute(end) + 8 * 60 + CADENCE_MINUTES, CADENCE_MINUTES)
        cells = load_year_cells(raw, metadata, sources, pending, frames, usage)
        for gauge in pending:
            geometry = sources["spatial"][gauge]
            weights = geometry["cell_weights"]
            series = [cells[c["latitude_index"], c["longitude_index"]] for c in weights]
            rows = integrate_basin_dates(first, end, frames, series, [c["weight"] for c in weights], OFFSETS[gauge])
            invalid = sum(int((~np.isfinite(array) | (array < 0)).sum()) for array in series)
            save_checkpoint(checkpoint_path(work, year, gauge), scope, {
                "gauge_id": gauge, "rows": rows, "invalid_cell_frames": invalid,
                "cell_frames": len(series) * len(frames),
            })
            usage["shards_built"] += 1
        print(f"{year}: committed {len(pending)} rainfall checkpoints", flush=True)
        del cells, series


def accepted_rows(project):
    result = {}
    for index, (name, digest) in enumerate(REFERENCE_FILES.items()):
        rows = list(csv.DictReader(io.StringIO(read_verified(project / name, digest).decode())))
        gauges = PILOT_GAUGES if index == 0 else TRIAL_GAUGES
        dates = DATES if index == 0 else calendar_labels(date(2004, 1, 1), date(2005, 1, 1))
        expected = {(g, d) for g in gauges for d in dates}
        keyed = {(r["gauge_id"], date.fromisoformat(r["date_label"])): r for r in rows}
        if len(keyed) != len(rows) or keyed.keys() != expected or result.keys() & keyed.keys():
            raise ValueError(f"An accepted reference calendar differs: {name}.")
        result.update(keyed)
    return result


def deserialize_rain(reference):
    result = {}
    for field in PARDIG_FIELDS:
        value = reference[field]
        result[field] = None if value == "" else int(value) if field.endswith("_of_96") else float(value)
    return result


def apply_eligibility(row):
    within = FIRST <= row["target_date_label"] < END
    has_target = row["target_discharge_present"] and row["target_discharge_ft3_s"] is not None
    base = within and has_target and row["daymet_weather_complete"]
    has_daymet = row["daymet_precip_mm"] is not None
    row.update(target_within_block=within, eligible_daymet=base and has_daymet,
               common_rain_available=has_daymet and row["pardig_right_mm"] is not None)
    for field in RAIN_FIELDS:
        row[f"eligible_{field}"] = base and has_daymet and row[field] is not None
    row["eligible_within_block"] = row["eligible_pardig_right_mm"]
    row["eligible_within_block_all_windows"] = row["eligible_daymet"] and all(row[f"eligible_{f}"] for f in RAIN_FIELDS)


def compare_reference(row, reference, preserved):
    gauge, label = row["gauge_id"], row["date_label"]
    trial_edge = gauge in TRIAL_GAUGES and label == date(2004, 12, 31)
    for field in row.keys() & reference.keys():
        if field == "pardig_provenance" or field in HISTORY_FIELDS or field.startswith("eligible_") or field == "target_within_block":
            continue
        observed = "" if row[field] is None else str(row[field])
        if observed != reference[field]:
            if trial_edge and field in TARGET_FIELDS:
                preserved["trial_boundary_target_field_changes"][field] += 1
            else:
                raise ValueError(f"Accepted source, target or rainfall field changed: {gauge} {label} {field}.")
    for field in HISTORY_FIELDS:
        if str(row[field]) != reference[field]:
            preserved["derived_history_field_changes"][field] += 1
    for field in ("target_within_block", "eligible_within_block", "eligible_within_block_all_windows"):
        if str(row[field]) != reference[field]:
            preserved["derived_eligibility_field_changes"][field] += 1
    key = "trial_2004" if gauge in TRIAL_GAUGES else "original_five"
    preserved["compared_basin_days"][key] += 1


def verify_basin(rows):
    events = Counter()
    for i, row in enumerate(rows):
        label = row["date_label"]
        target = row["target_date_label"]
        if target != label + DAY:
            raise ValueError(f"Incorrect nominal target label for {row['gauge_id']} {label}.")
        if i + 1 < len(rows):
            after = rows[i + 1]
            if (target, row["target_discharge_present"], row["target_discharge_ft3_s"], row["target_discharge_qc"]) != (
                after["date_label"], after["discharge_row_present"], after["discharge_ft3_s"], after["discharge_qc"]
            ):
                raise ValueError(f"Exact within-gauge successor join failed for {row['gauge_id']} {label}.")
        elif row["eligible_within_block_all_windows"]:
            raise ValueError("A terminal date cannot have an eligible within-period successor.")
        for field in ("daymet_precip_mm", *RAIN_FIELDS):
            depth = row[field]
            if depth is not None and (not isfinite(depth) or depth < 0):
                raise ValueError(f"Unexpected rainfall depth: {row['gauge_id']} {label} {field}.")
        if row["pardig_right_mm"] is not None and (
            row["pardig_valid_right_frames_of_96"] != 96 or row["pardig_minimum_valid_area_fraction"] != 1
        ):
            raise ValueError(f"An available UTC depth lacks full support: {row['gauge_id']} {label}.")
        if (row["pardig_trapezoid_mm"] is not None and row["pardig_right_mm"] is None
                or row["pardig_local_standard_mm"] is not None and row["local_minimum_valid_area_fraction"] != 1):
            raise ValueError(f"A retained rainfall convention lacks full support: {row['gauge_id']} {label}.")
        leap = (label.month, label.day) == (2, 29)
        if leap:
            events["leap_days"] += 1
        for name, boundary in (
            ("leap_transitions", leap or (target.month, target.day) == (2, 29)),
            ("within_period_year_transitions", label.year != target.year and row["target_within_block"]),
        ):
            if boundary:
                events[name] += 1
                events[f"eligible_{name}"] += row["eligible_within_block_all_windows"]
    return events


def assemble(project, work, source, scope):
    from colab_stage_02_pilot_compare import indexed_camels

    reference = accepted_rows(project)
    rows = []
    preservation = {field: Counter() for field in (
        "compared_basin_days", "derived_history_field_changes", "derived_eligibility_field_changes",
        "trial_boundary_target_field_changes",
    )}
    digests = {}
    frames = defaultdict(Counter)
    calendar_events = Counter()
    for gauge in source["gauges"]:
        receipts = {kind: source["camels"][f"{gauge}/{kind}"] for kind in ("daymet", "discharge")}
        camels = indexed_camels(*(read_member(project, receipts[k]) for k in ("daymet", "discharge")), gauge)
        forcing = daymet_weather(project, {**receipts["daymet"], "member": receipts["daymet"]["path"]}, DATE_SET)
        gauge_rows = []
        for year in YEARS:
            first, end = date(year, 1, 1), date(year + 1, 1, 1)
            dates = calendar_labels(first, end)
            use_ref = gauge in PILOT_GAUGES or year == 2004 and gauge in TRIAL_GAUGES
            if use_ref:
                rain = [deserialize_rain(reference[gauge, label]) for label in dates]
            else:
                path = checkpoint_path(work, year, gauge)
                shard = reopen_shard(path, scope, gauge, [x.isoformat() for x in dates])
                rain = shard["rows"]
                digests[f"{year}/{gauge}"] = sha256(path.read_bytes())
                frames[gauge].update({field: shard[field] for field in ("invalid_cell_frames", "cell_frames")})
            for label, depth in zip(dates, rain, strict=True):
                row = new_row(gauge, label, depth, camels, forcing)
                row["pardig_provenance"] = (
                    reference[gauge, label]["pardig_provenance"] if use_ref else "development_cache_extraction"
                )
                apply_eligibility(row)
                gauge_rows.append(row)
        add_history_availability(gauge_rows)
        if [r["date_label"] for r in gauge_rows] != DATES:
            raise ValueError(f"Duplicate or missing Gregorian labels for {gauge}.")
        for row in gauge_rows:
            key = gauge, row["date_label"]
            if key in reference:
                compare_reference(row, reference[key], preservation)
        calendar_events.update(verify_basin(gauge_rows))
        rows.extend(gauge_rows)
    if (len(rows) != EXPECTED_DAYS or len(digests) != len(checkpoint_specs(source["gauges"]))
            or calendar_events["leap_days"] != 120 or calendar_events["leap_transitions"] != 240
            or calendar_events["within_period_year_transitions"] != 450):
        raise ValueError("The consolidated calendar differs from the approved dimensions.")
    return rows, preservation, digests, frames, calendar_events


def exclusion_reasons(row):
    reasons = []
    if row["target_within_block"]:
        if row["target_discharge_ft3_s"] is None:
            reasons.append("target_discharge_unavailable")
        if not row["daymet_weather_complete"]:
            reasons.append("daymet_common_weather_unavailable")
        reasons.extend(f"{field}_unavailable" for field in RAIN_FIELDS if row[field] is None)
    return reasons


def coverage_summary(rows):
    result = coverage(rows)
    result["common_all_precipitation_basin_days"] = sum(
        row["daymet_precip_mm"] is not None and all(row[field] is not None for field in RAIN_FIELDS) for row in rows
    )
    result["eligible_by_precipitation_variant_before_matching"] = {
        field: sum(row[key] for row in rows)
        for field, key in [("daymet_precip_mm", "eligible_daymet"), *((f, f"eligible_{f}") for f in RAIN_FIELDS)]
    }
    eligible = result["eligible_within_block_pairs_all_windows"]
    result["eligible_by_precipitation_variant_after_matching"] = {
        f: eligible for f in ("daymet_precip_mm", *RAIN_FIELDS)
    }
    result["matched_target_quality_flags"] = dict(Counter(
        row["target_discharge_qc"] for row in rows if row["eligible_within_block_all_windows"]
    ))
    result["excluded_within_period_pair_candidates"] = result["within_block_pair_candidates"] - eligible
    result["pair_exclusion_reasons_nonexclusive"] = dict(Counter(
        reason for row in rows for reason in exclusion_reasons(row)
    ))
    for field in HISTORY_FIELDS:
        for length in HISTORY_LENGTHS:
            result["history_counts"][field][str(length)]["eligible_matched_pairs"] = sum(
                row[field] >= length and row["eligible_within_block_all_windows"] for row in rows
            )
    return result


def subgroup_diagnostics(rows, spatial):
    groups = defaultdict(list)
    for row in rows:
        date_label, gauge = row["date_label"], row["gauge_id"]
        for key in (
            ("catchment", gauge), ("stratum", spatial[gauge]["stratum"]),
            ("drainage_area_band", spatial[gauge]["drainage_area_band"]), ("year", str(date_label.year)),
            ("season", SEASONS[(date_label.month % 12) // 3]),
            ("archive_era", "1999_2007" if date_label.year < 2008 else "2008_2014"),
            ("utc_depth_class_mm", rainfall_magnitude(row["pardig_right_mm"])),
        ):
            groups[key].append(row)
    reports = []
    for (kind, group), subset in sorted(groups.items()):
        c = coverage_summary(subset)
        gauges = {row["gauge_id"] for row in subset}
        limited = {gauge for gauge in gauges if spatial[gauge]["small_basin_or_dominant_cell"]}
        reports.append({"group_type": kind, "group": group, "coverage": c, "sensitivity": sensitivity(subset),
                        "all_rainfall_variants_basin_days": c["common_all_precipitation_basin_days"],
                        "spatial_resolution": {"gauges_represented": len(gauges), "small_or_dominant_cell_gauges": sorted(limited),
                                               "basin_days_at_small_or_dominant_cell_gauges": sum(
                                                   row["gauge_id"] in limited for row in subset)}})
    return reports


def write_outputs(project, rows, source, frames, paths):
    processed, tables = paths["processed"], paths["outputs"] / "tables"
    dataset = processed / f"{STEM}.csv"
    groups = subgroup_diagnostics(rows, source["spatial"])
    gauge_rows = defaultdict(list)
    for row in rows:
        gauge_rows[row["gauge_id"]].append(row)
    grid = {}
    for gauge, subset in gauge_rows.items():
        grid[gauge] = {
            **source["spatial"][gauge], "new_extraction_frame_checks": dict(frames[gauge]),
            "days_with_96_valid_utc_right_endpoints": sum(r["pardig_valid_right_frames_of_96"] == 96 for r in subset),
            "valid_utc_right_endpoint_frame_count": sum(r["pardig_valid_right_frames_of_96"] or 0 for r in subset),
            "minimum_observed_daily_utc_valid_area_fraction": min(
                (r["pardig_minimum_valid_area_fraction"] for r in subset if r["pardig_minimum_valid_area_fraction"] is not None),
                default=None),
            "minimum_observed_daily_local_valid_area_fraction": min(
                (r["local_minimum_valid_area_fraction"] for r in subset if r["local_minimum_valid_area_fraction"] is not None),
                default=None),
            "rainfall_frame_validity": "validated_at_daily_support_level",
        }
    eligible = [{
        "gauge_id": r["gauge_id"], "predictor_date_label": r["date_label"], "target_date_label": r["target_date_label"],
        "target_discharge_qc": r["target_discharge_qc"], **{f: r[f] for f in HISTORY_FIELDS},
    } for r in rows if r["eligible_within_block_all_windows"]]
    pair_fields = ["gauge_id", "predictor_date_label", "target_date_label", "target_discharge_qc", *HISTORY_FIELDS]
    disqualified = [{
        "gauge_id": r["gauge_id"], "date_label": r["date_label"], "discharge_row_present": r["discharge_row_present"],
        "discharge_qc": r["discharge_qc"], "target_date_label": r["target_date_label"],
        "target_qc": r["target_discharge_qc"], "pair_exclusion_reasons": "|".join(exclusion_reasons(r)),
    } for r in rows if r["discharge_ft3_s"] is None or exclusion_reasons(r)]
    missing_fields = ["gauge_id", "date_label", "discharge_row_present", "discharge_qc",
                      "target_date_label", "target_qc", "pair_exclusion_reasons"]
    total = coverage_summary(rows)
    if total["within_block_pair_candidates"] != EXPECTED_PAIRS or len(eligible) != total["eligible_within_block_pairs_all_windows"]:
        raise ValueError("The common sample failed pair cardinality verification.")
    files = {
        dataset: csv_payload(rows),
        tables / f"{STEM}_catchment_coverage.csv": coverage_csv(groups, "catchment"),
        tables / f"{STEM}_annual_coverage.csv": coverage_csv(groups, "year"),
        tables / f"{STEM}_eligible_pairs.csv": csv_payload(eligible, pair_fields),
        tables / f"{STEM}_missing_and_excluded.csv": csv_payload(disqualified, missing_fields),
        tables / f"{STEM}_rainfall_sensitivity.csv": sensitivity_csv(groups),
        tables / f"{STEM}_group_diagnostics.json": json_bytes(groups),
        tables / f"{STEM}_spatial.json": json_bytes(grid),
    }
    outputs = {}
    for path, payload in files.items():
        write_atomic(path, payload)
        digest = sha256(payload)
        read_verified(path, digest)
        outputs[str(path.relative_to(project))] = {"sha256": digest, "bytes": len(payload)}
    return {
        "artifacts": outputs, "coverage": total, "sensitivity": sensitivity(rows),
        "spatial_summary": {"small_or_dominant_cell_gauges": [g for g, r in grid.items() if r["small_basin_or_dominant_cell"]],
                            "gauges_with_outlet_outside_polygon": [g for g, r in grid.items() if not r["outlet_covered_by_polygon"]]},
    }


def settings(project):
    import yaml

    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    return {key: project / config["paths"][key] for key in ("pardig_raw", "interim", "processed", "outputs")}


def verification_worker(project, definition, expected_sha):
    started = perf_counter()
    sources = read_json(definition, expected_sha)
    paths = settings(project)
    work = definition.parent
    rows, preservation, digests, frames, events = assemble(project, work, sources, expected_sha)
    result = write_outputs(project, rows, sources, frames, paths)
    write_report(work / "fresh_verification.json", {
        **result, "verified_from_source_bundle_sha256": expected_sha,
        "worker_pid": os.getpid(), "calendar_transitions": dict(events), "preservation": preservation,
        "checkpoint_sha256": digests, "checkpoint_shards_reopened": len(digests),
        "archive_body_bytes": 0, "wall_seconds": perf_counter() - started,
        "peak_rss_bytes": process_peak_rss_bytes(),
    })


def summarize_report(report):
    keys = ("status", "calendar", "archive_body_bytes", "wall_seconds", "peak_rss_bytes", "report")
    summary = {key: report[key] for key in keys if key in report}
    if not report["status"].startswith("passed"):
        return {**summary, "issue": report["issue"], "acquisition": report.get("acquisition", {})}
    counts = report["coverage"]
    canonical = ("basin_days", "common_all_precipitation_basin_days", "discharge_available_basin_days",
                 "eligible_within_block_pairs_all_windows", "excluded_within_period_pair_candidates")
    return {**summary, "coverage": {key: counts[key] for key in canonical},
            "checkpoint_shards_reopened": report["restart_verification"]["checkpoint_shards_reopened"]}


def run(project, *, preflight_only=False):
    project = project.resolve()
    paths = settings(project)
    raw = paths["pardig_raw"]
    work = paths["interim"] / STEM
    work.mkdir(parents=True, exist_ok=True)
    with (work / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("An expansion process is already active in this runtime.") from error
        return run_locked(project, paths, raw, work, preflight_only=preflight_only)


def run_locked(project, paths, raw, work, *, preflight_only):
    started = perf_counter()
    report = {"status": "started", "archive_body_bytes": 0, "acquisition": {"archive_body_cap_bytes": CAP}}
    usage = Counter(tile_reads=0, compressed_bytes_read=0, decoded_bytes=0, shards_reused=0, shards_built=0)
    target = paths["outputs"] / "tables" / f"{STEM}.json"
    if target.is_file() and not preflight_only:
        saved = json.loads(target.read_bytes())
        if saved["status"].startswith("passed"):
            for relative, receipt in saved["artifacts"].items():
                read_verified(project / relative, receipt["sha256"])
            return summarize_report(saved)
    try:
        inputs = inventory_inputs(project)
        spatial = verified_geometry(project, inputs)
        report["resource_preflight"] = preflight_resources(project, raw, spatial)
        report["time_coordinates"] = coordinate_check(raw, inputs["coordinate"])
        verify_cache(raw, inputs["cache"])
        for receipt in inputs["camels_reuse"].values():
            read_member(project, receipt)
        accepted_rows(project)
        preserved = check_preserved_attempts(project, fresh=True)
        archive = inputs["archive"]
        archive_path = project / archive["archive_path"]
        print("Verifying the complete local CAMELS archive", flush=True)
        verified = archive_hashes(archive_path)
        if verified != archive["archive_hashes"]:
            raise ValueError("The local CAMELS archive does not match the accepted full-file checksum.")
        archive_stat = archive_path.stat()
        report["archive_sha256"] = verified["sha256"]
        report["authorized_camels_member_counts"] = {"accepted_local_members": 20, "new_local_members": 40}
        report["authorized_rainfall_objects"] = {"accepted_cached": 25, "additional": 57, "external_cap_bytes": CAP}
        report["external_camels_or_coordinate_bytes"] = 0
        auth = {"gauge_ids": inputs["gauges"], "objects": inputs["remaining"], "archive_body_cap_bytes": CAP}
        auth_digest = sha256(json_bytes(auth))
        if preflight_only:
            return {"status": "preflight_passed", "gauges": len(inputs["gauges"]),
                    "cached_tiles": len(inputs["cache"]), "authorized_objects": len(inputs["remaining"]),
                    "archive_body_cap_bytes": CAP, "verified_chunk_boundaries": len(report["time_coordinates"]["chunk_boundaries"]),
                    "local_camels_members_remaining": len(inputs["camels_needed"]), "archive_body_bytes": 0}

        print("Checking generation, framing and checksums for the 57 approved rainfall tiles", flush=True)
        hashes = fetch(raw, inputs["remaining"], work / "transfer", auth_digest, report["acquisition"], cap=CAP)
        tiles = {**inputs["cache"], **{key: {**item, "sha256": hashes[key], "origin": "approved_expansion"}
                                    for key, item in inputs["remaining"].items()}}
        camels = {**inputs["camels_reuse"], **extract_members(
            project, work, archive, {"local_camels_members": inputs["camels_needed"]},
        )}
        if (archive_path.stat().st_mtime_ns, archive_path.stat().st_size) != (archive_stat.st_mtime_ns, archive_stat.st_size):
            raise ValueError("The verified local CAMELS archive changed during extraction.")
        for path, digest in preserved.items():
            read_verified(project / path, digest)
        write_report(work / "acquisition_inventory.json", {
            "authorization_sha256": auth_digest, "archive_body_cap_bytes": CAP,
            "rainfall": tiles, "camels": camels, "time_coordinates": inputs["coordinate"]["coordinate_objects"],
        })
        source_members = {key: {k: v for k, v in receipt.items() if k != "reused"} for key, receipt in camels.items()}
        sources = {"schema": 1, "gauges": inputs["gauges"], "spatial": spatial, "tiles": tiles, "camels": source_members,
                   "accepted_reference_sha256": REFERENCE_FILES,
                   "processing_algorithm_sha256": {
                       name: sha256((project / name).read_bytes()) for name in
                       ("src/data/multiyear_coverage.py", "src/data/pilot_processing.py")
                   }}
        definition = work / "verified_inputs.json"
        data = json_bytes(sources)
        digest = sha256(data)
        if definition.exists():
            read_verified(definition, digest)
        else:
            write_atomic(definition, data)
        print("Building missing annual checkpoints", flush=True)
        extraction_start = perf_counter()
        build_shards(raw, work, sources, digest, usage)
        report["extraction_wall_seconds"] = perf_counter() - extraction_start

        print("Reopening all committed checkpoints in a fresh process", flush=True)
        command = [sys.executable, str(Path(__file__).resolve()), "--verify", str(definition), digest, "--project", str(project)]
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(project), str(project / "notebooks")])}
        subprocess.run(command, env=env, check=True)
        verification = json.loads((work / "fresh_verification.json").read_bytes())
        if verification["verified_from_source_bundle_sha256"] != digest or verification["worker_pid"] == os.getpid():
            raise ValueError("The fresh verification receipt does not match this invocation.")
        for path, artifact in verification["artifacts"].items():
            read_verified(project / path, artifact["sha256"])
        for path, expected in REFERENCE_FILES.items():
            read_verified(project / path, expected)
        report.update({key: verification[key] for key in ("coverage", "sensitivity", "artifacts", "spatial_summary", "preservation")})
        report["restart_verification"] = {
            key: verification[key] for key in ("worker_pid", "archive_body_bytes", "checkpoint_shards_reopened",
                                               "checkpoint_sha256", "wall_seconds", "peak_rss_bytes")
        }
        cp_bytes = sum(checkpoint_path(work, year, gauge).stat().st_size for year, gauge in checkpoint_specs(inputs["gauges"]))
        report["calendar"] = {
            "days_per_gauge": len(DATES), "gauges": 30, "expected_basin_days": EXPECTED_DAYS,
            "unique_basin_days": report["coverage"]["basin_days"], "duplicate_basin_days": 0,
            "expected_within_period_pairs": EXPECTED_PAIRS, "leap_years": [2000, 2004, 2008, 2012],
            **verification["calendar_transitions"],
        }
        report["storage"] = {
            "checkpoint_bytes": cp_bytes, "output_bytes": sum(a["bytes"] for a in verification["artifacts"].values()),
            "rainfall_cache_total_bytes": sum(a["size_bytes"] for a in tiles.values()),
            "new_local_camels_member_bytes": sum(camels[f"{r['gauge_id']}/{r['kind']}"]["bytes"]
                                             for r in inputs["camels_needed"]),
            "largest_staged_file_bytes": max(max(a["bytes"] for a in verification["artifacts"].values()),
                                             report["acquisition"]["max_object_staging_bytes"]),
            "extra_runtime_disk_staging_bytes": 0,
        }
        for relative in ("verified_inputs.json", "fresh_verification.json", "acquisition_inventory.json",
                         "transfer/transfer_ledger.json"):
            path = work / relative
            report["artifacts"][str(path.relative_to(project))] = {"sha256": sha256(path.read_bytes()), "bytes": path.stat().st_size}
        report["status"] = "passed_with_source_gaps" if report["coverage"]["excluded_within_period_pair_candidates"] else "passed"
        report["scientific_scope"] = {
            "framing": "retrospective calendar-label t to t+1", "matched_comparison": "same eligible keys for all variants",
            "unresolved": ["historical source observation windows", "PARDIG-LR reconstruction dependencies"],
            "gates": {"A": "CONDITIONAL PASS", "B": "PENDING"},
        }
    except (Exception, KeyboardInterrupt) as error:
        report.update(status="stopped", issue=f"{type(error).__name__}: {error}")
        print(report["issue"], file=sys.stderr, flush=True)
    acquisition = report["acquisition"]
    if "archive_bytes_charged_cumulative" in acquisition:
        acquisition["archive_bytes_charged_but_unconfirmed"] = (
            acquisition["archive_bytes_charged_cumulative"] - acquisition["archive_bytes_observed_cumulative"]
        )
    report.update(wall_seconds=perf_counter() - started,
                  peak_rss_bytes=max(process_peak_rss_bytes(), report.get("restart_verification", {}).get("peak_rss_bytes", 0)),
                  archive_body_bytes=report["acquisition"].get("archive_bytes_observed_this_run", 0), processing_io=dict(usage))
    if report["status"] == "stopped":
        moment = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = work / f"stopped_{moment}.json"
    report["report"] = str(target.relative_to(project))
    write_report(target, report)
    return summarize_report(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--verify", nargs=2, metavar=("BUNDLE", "SHA256"))
    args = parser.parse_args()
    if args.verify:
        verification_worker(args.project, Path(args.verify[0]), args.verify[1])
        return 0
    report = run(args.project, preflight_only=args.preflight_only)
    print(json.dumps(report, indent=2))
    return int(report["status"] == "stopped")


if __name__ == "__main__":
    raise SystemExit(main())
