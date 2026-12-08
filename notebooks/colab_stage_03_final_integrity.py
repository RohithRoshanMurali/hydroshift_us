"""Integrate the approved static fields and audit the frozen development inputs locally."""

import argparse
import csv
import json
import zipfile
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from itertools import groupby, zip_longest
from math import fsum, isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from zlib import crc32

from colab_pardig_pilot_extract import write_atomic
from colab_stage_03_benchmark_2004 import json_bytes
from colab_stage_03_development_1999_2014 import accepted_rows, checkpoint_specs, reopen_shard
from colab_stage_03_static_predictor_audit import (
    EXPANSION_SHA, MANIFEST_SHA, checked_json, csv_payload, file_digest, load_attributes,
)
from src.data.camels_spatial_support import read_archived_spatial_evidence
from src.data.multiyear_coverage import HISTORY_LENGTHS, QUALITY_FIELDS, RAIN_FIELDS
from src.data.pilot_processing import discharge_depth
from src.data.static_predictors import gauge_key, index_static

BASE = "stage_03_development_1999_2014"
STEM = "stage_03_final_integrity"
DAILY = f"data/processed/{BASE}.csv"
DERIVED = f"data/processed/{BASE}_static_v1.csv"
STATIC = "data/processed/stage_03_development_static_v1.csv"
WORK = f"data/interim/{BASE}"
TABLES = "outputs/tables/"
TOPO = "data/raw/camels/camels_attributes_v2.0/camels_topo.txt"
CAMELS_RECEIPT = "data/interim/stage_03_camels_full_archive_attempt_2/verification.json"
CAMELS_DIGEST = "ee529027226547e1ec491eeb767b221b20a73db953024470efb10c8044456786"
SCREEN_SHA = "30daa38e3d21745da3f72733c74c2f637e22f0ed4b5e081e212b4747625d10e8"
STATIC_AUDIT_SHA = "2fc65a896d29cb12d008e2a0f6626d2224420721d618194793b5fe1ee6ea789f"
NLDI_SHA = "a821ce75dd018de49c87b7043763e7b08f9d2fc6abac124e80dd10636fde43c3"
FEATURES = ("elev_mean", "slope_mean")
SHARED_WEATHER = ("daymet_srad_w_m2", "daymet_tmax_c", "daymet_tmin_c", "daymet_vp_pa")
ALL_WEATHER = ("daymet_day_length_s", "daymet_precip_mm", "daymet_srad_w_m2", "daymet_swe_mm",
               "daymet_tmax_c", "daymet_tmin_c", "daymet_vp_pa")
ARM_FIELDS = {
    "Daymet": ("daymet_precip_mm", *SHARED_WEATHER, *FEATURES),
    "PARDIG-LR": ("pardig_right_mm", *SHARED_WEATHER, *FEATURES),
}
HOLDS = {
    "10166430": "Large difference between the archived Fabric footprint and the station area and Daymet header.",
    "05057200": "Archived footprint and station area agree closely, while the Daymet header is much smaller.",
    "14137000": "The published outlet is 331 m outside the accepted PARDIG polygon.",
}
FIRST, LAST, DAY = date(1999, 1, 1), date(2014, 12, 31), timedelta(days=1)
HISTORY_FIELDS = ("daymet_history_days", "common_utc_history_days", "common_all_windows_history_days")
EXCLUDED_FLAGS = ("discharge_ft3_s", "target_discharge_ft3_s", "flow_depth_mm_day_using_daymet_area",
                  "target_flow_depth_mm_day", "discharge_qc", "target_discharge_qc", "daymet_area_m2")
WEATHER_HEADER = ("Year", "Mnth", "Day", "Hr", "dayl(s)", "prcp(mm/day)", "srad(W/m2)", "swe(mm)",
                  "tmax(C)", "tmin(C)", "vp(Pa)")


def require(predicate, description):
    if not predicate:
        raise ValueError(description)


def verified(root, relative, receipt):
    path = root / relative
    require(path.stat().st_size == receipt["bytes"] and file_digest(path) == receipt["sha256"],
            f"Verified artifact changed: {relative}.")
    return path


def output_json(path, obj):
    write_atomic(path, (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode())


def pinned_inputs(root):
    expansion = checked_json(root / f"{TABLES}{BASE}.json", EXPANSION_SHA)
    audit = checked_json(root / f"{TABLES}stage_03_static_predictors.json", STATIC_AUDIT_SHA)
    manifest = checked_json(root / f"{TABLES}stage_03_catchment_screen_development_manifest.json", MANIFEST_SHA)
    screen = checked_json(root / f"{TABLES}stage_03_catchment_screen.json", SCREEN_SHA)
    baseline = {}
    for suffix in ("connectivity", "protected_groups"):
        path = f"{TABLES}stage_03_catchment_screen_{suffix}.json"
        digest = screen["outputs"][path]
        require(file_digest(root / path) == digest, f"Frozen {suffix} manifest changed.")
        baseline[path] = digest
    group_path = f"{TABLES}stage_03_catchment_screen_connectivity.json"
    groups = checked_json(root / group_path, baseline[group_path])["groups"]
    population = {gauge_key(row["gauge_id"]): row for row in manifest["proposed"]}
    require(len(groups) == 624 and len(population) == len(manifest["proposed"]) == 30
            and set(audit["authorized_gauges"]) == population.keys() and not manifest["stage04_split_frozen"],
            "The frozen population, group count or split status differs from the accepted state.")
    require(all(g in groups[r["group_id"]]["members"] for g, r in population.items()),
            "One or more gauges differ from their frozen group membership.")
    for name, receipt in {**expansion["artifacts"], **audit["outputs"]}.items():
        verified(root, name, receipt)
    return expansion, audit, population, baseline


def archive_evidence(root, gauges):
    receipt = checked_json(root / CAMELS_RECEIPT, CAMELS_DIGEST)
    archive = root / receipt["archive_path"]
    require(receipt["status"] == "passed" and archive.stat().st_size == receipt["archive_hashes"]["bytes"],
            "The previously verified CAMELS archive has a different size or status.")
    historical = Path(CAMELS_RECEIPT).parent
    proof = {CAMELS_RECEIPT: CAMELS_DIGEST}
    for name, record in receipt["index_artifacts"].items():
        relative = str(historical / name)
        verified(root, relative, record)
        proof[relative] = record["sha256"]
    for relative, digest in receipt["preserved_transfer_receipts"].items():
        require(file_digest(root / relative) == digest, f"Prior acquisition receipt changed: {relative}.")
        proof[relative] = digest
    ledger_path = str(historical / "transfer_ledger.json")
    ledger = json.loads((root / ledger_path).read_bytes())
    proof[ledger_path] = file_digest(root / ledger_path)
    known = root / ("data/raw/camels/basin_dataset_public_v1p2/shapefiles/merge/"
                    "Region_05_nhru_simplify_100.prj")
    known_receipt = json.loads(known.with_name(known.name + ".provenance.json").read_bytes())
    require(file_digest(known) == known_receipt["member_sha256"], "Verified Region 05 projection changed.")
    names = json.loads((root / historical / "complete_index.json").read_bytes())
    with zipfile.ZipFile(archive) as bundle:
        rows, sources = read_archived_spatial_evidence(bundle, gauges, known.read_bytes())
    indexed = {row["member"]: row for row in names if row["member"] in sources}
    require(indexed.keys() == sources.keys() and all(
        (record["zip_crc32"], record["bytes"]) == (indexed[name]["member_crc32"], indexed[name]["member_bytes"])
        for name, record in sources.items()
    ), "Archived static metadata members differ from the previously verified ZIP index.")
    return rows, sources, proof, receipt["archive_hashes"], ledger


def acquisition_evidence(root, expansion):
    inventory = json.loads((root / WORK / "acquisition_inventory.json").read_bytes())
    ledger = json.loads((root / WORK / "transfer/transfer_ledger.json").read_bytes())
    sources = json.loads((root / WORK / "verified_inputs.json").read_bytes())
    tile_records = inventory["rainfall"]
    new = {key for key, rec in tile_records.items() if rec["origin"] == "approved_expansion"}
    require(new == ledger["attempts"].keys() == ledger["provider_heads"].keys() and len(new) == 57
            and ledger["scope_sha256"] == inventory["authorization_sha256"]
            and sum(a["observed_bytes"] for a in ledger["attempts"].values()) == 272_930_886
            and sum(a["reserved_bytes"] for a in ledger["attempts"].values()) == ledger["archive_body_cap_bytes"]
            == inventory["archive_body_cap_bytes"] == expansion["archive_body_bytes"] == 272_930_886,
            "Expansion transfer byte accounting or object scope differs from the accepted ledger.")
    for key in new:
        attempt, head, record = ledger["attempts"][key], ledger["provider_heads"][key], tile_records[key]
        require(attempt["status"] == "complete" and attempt["http_status"] == 200
                and attempt["requested_url"] == head["url"] == f"{record['url']}?generation={record['generation']}"
                and str(head["generation"]) == str(record["generation"])
                and attempt["sha256"] == record["sha256"]
                and attempt["reserved_bytes"] == attempt["observed_bytes"] == head["size_bytes"] == record["size_bytes"]
                and attempt["provider_response_checksums"] == head["provider_checksums"]
                == {"md5": record["md5_base64"], "crc32c": record["crc32c_base64"]},
                f"Completed PARDIG transfer provenance differs for {key}.")
    raw = root / "data/raw/pardig"
    coordinates = inventory["time_coordinates"]
    require(len(tile_records) == 82 and len(coordinates) == 11 and tile_records == sources["tiles"],
            "Cached rainfall manifest or coordinate inventory differs from accepted inputs.")
    require(all(b["first_minute"] - a["last_minute"] == 15 for a, b in zip(coordinates, coordinates[1:])),
            "Verified coordinate time bounds have a gap or overlapping frame.")
    for row in (*tile_records.values(), *coordinates):
        verified(raw, row["local_path"], {"bytes": row["size_bytes"], "sha256": row["sha256"]})
    require(len(expansion["time_coordinates"]["chunk_boundaries"]) == 10
            and expansion["time_coordinates"]["verified_frames"] == 561_057,
            "Retained quarter-hour coordinate verification differs from accepted scope.")
    require(set(sources["camels"]) == set(inventory["camels"])
            and all(all(inventory["camels"][key][k] == v for k, v in record.items())
                    for key, record in sources["camels"].items()),
            "The verified 60-member CAMELS reference bundle changed.")
    return sources


def gauge_sources(root, records, gauge):
    def source(kind):
        rec = records[f"{gauge}/{kind}"]
        expected_name = f"{gauge}_lump_cida_forcing_leap.txt" if kind == "daymet" else f"{gauge}_streamflow_qc.txt"
        require(Path(rec["path"]).name == Path(rec["member"]).name == expected_name,
                f"CAMELS member differs from the authorized gauge and product: {gauge}.")
        data = (root / rec["path"]).read_bytes()
        require((len(data), sha256(data).hexdigest(), f"{crc32(data):08x}") ==
                (rec["bytes"], rec["sha256"], rec["crc32"]), f"Local CAMELS source integrity differs: {gauge}/{kind}.")
        return data.decode("ascii").splitlines(), str(Path(rec["member"]).parent.name)

    forcing, forcing_huc = source("daymet")
    observed, discharge_huc = source("discharge")
    require(tuple(forcing[3].split()) == WEATHER_HEADER and forcing_huc == discharge_huc,
            f"Unrecognized forcing units or conflicting CAMELS source HUCs for {gauge}.")
    lat, elevation, area = map(float, forcing[:3])
    require(all(map(isfinite, (lat, elevation, area))) and area > 0, f"Invalid CAMELS header for {gauge}.")
    weather, flow = {}, {}
    for line in forcing[4:]:
        if not line.strip():
            continue
        y, m, d, hour, *values = line.split()
        label = date(int(y), int(m), int(d))
        if FIRST <= label <= LAST:
            require(label not in weather and len(values) == len(ALL_WEATHER),
                    f"Duplicate or malformed Daymet record: {gauge} {label}.")
            weather[label] = (int(hour), *map(float, values))
    for line in observed:
        if not line.strip():
            continue
        member_gauge, y, m, d, value, flag = line.split()
        require(member_gauge == gauge, f"Unexpected gauge inside authorized USGS member: {gauge}.")
        label = date(int(y), int(m), int(d))
        if FIRST <= label <= LAST + DAY:
            flow_value = float(value)
            require(label not in flow and flag in {"A", "A:e", "M"} and isfinite(flow_value)
                    and (flow_value == -999 if flag == "M" else flow_value >= 0),
                    f"Unexpected USGS quality flag or value: {gauge} {label}.")
            flow[label] = (None if flag == "M" else flow_value, flag)
    return {"forcing_header_lat": lat, "forcing_header_elevation_m": elevation,
            "forcing_header_area_m2": area, "member_huc": forcing_huc}, weather, flow


def write_derived(source, destination, static_index):
    """Append two ASCII CSV fields while preserving the original bytes on each line."""
    with source.open("rb") as existing, destination.open("wb") as derived:
        header = existing.readline()
        require(header.startswith(b"gauge_id,date_label,") and header.endswith(b"\n")
                and not set(FEATURES) & set(header.decode().rstrip().split(",")), "Unexpected daily CSV header.")
        suffix = ("," + ",".join(FEATURES)).encode()
        derived.write(header[:-1] + suffix + b"\n")
        for line in existing:
            require(line.endswith(b"\n"), "Owner daily CSV unexpectedly lacks a terminal newline.")
            gauge = gauge_key(line.partition(b",")[0].decode("ascii"))
            require(gauge in static_index, f"Daily row has an unmatched static gauge: {gauge}.")
            tail = ",".join(static_index[gauge][field] for field in FEATURES).encode("ascii")
            derived.write(line[:-1] + b"," + tail + b"\n")


def ensure_discharge(row, day, area, flow):
    for label, value_col, flag_col, presence_col, depth_col in (
        (day, "discharge_ft3_s", "discharge_qc", "discharge_row_present", "flow_depth_mm_day_using_daymet_area"),
        (day + DAY, "target_discharge_ft3_s", "target_discharge_qc", "target_discharge_present", "target_flow_depth_mm_day"),
    ):
        value, flag = flow.get(label, (None, ""))
        require(row[presence_col] == str(label in flow) and row[flag_col] == flag,
                f"Discharge source presence or QC differs for {row['gauge_id']} on {label}.")
        if value is None:
            require(row[value_col] == row[depth_col] == "", f"Missing flow was filled at {row['gauge_id']} {label}.")
        else:
            require(float(row[value_col]) == value and float(row[depth_col]) == discharge_depth(value, area),
                    f"Discharge value or original forcing-header depth conversion differs at {row['gauge_id']} {label}.")


def rainfall_for_year(root, gauge, year, references, expected_shards, fresh, cp):
    first, end = date(year, 1, 1), date(year + 1, 1, 1)
    labels = [first + i * DAY for i in range((end - first).days)]
    key = f"{year}/{gauge}"
    if key in expected_shards:
        shard = root / WORK / "checkpoints" / f"{key}.json"
        require(file_digest(shard) == fresh["checkpoint_sha256"][key], f"Rainfall checkpoint hash differs: {key}.")
        payload = reopen_shard(shard, fresh["verified_from_source_bundle_sha256"], gauge,
                               [label.isoformat() for label in labels])
        cp.add(key)
        return {row["date_label"]: row for row in payload["rows"]}
    return {label.isoformat(): references[gauge, label] for label in labels}


def verify_daily(root, source, derived, static_index, population, records, fresh, expansion):
    dates_per_gauge = (LAST - FIRST).days + 1
    refs = accepted_rows(root)
    expected_shards = {f"{y}/{g}" for y, g in checkpoint_specs(sorted(population))}
    require(len(expected_shards) == 395 and fresh["checkpoint_sha256"] == expansion["restart_verification"]["checkpoint_sha256"]
            and fresh["checkpoint_sha256"].keys() == expected_shards
            and fresh["verified_from_source_bundle_sha256"] == expansion["artifacts"][f"{WORK}/verified_inputs.json"]["sha256"],
            "Expected, accepted, and independently reopened PARDIG checkpoint inventories disagree.")
    per_gauge = {}
    headers = {}
    areas_verified = Counter()
    case_hashes = {arm: sha256() for arm in ARM_FIELDS}
    source_flags = Counter()
    checkpoint_files = set()
    eligible_before_hold = 0
    refs_checked = 0
    histories = {str(n): Counter() for n in HISTORY_LENGTHS}
    with source.open(newline="") as a, derived.open(newline="") as b, (
        root / TABLES / f"{BASE}_eligible_pairs.csv"
    ).open(newline="") as e:
        left, right, eligible_inventory = csv.DictReader(a), csv.DictReader(b), csv.DictReader(e)
        require(right.fieldnames == [*left.fieldnames, *FEATURES], "The derived schema differs beyond the two static fields.")

        def exact_rows():
            for old, row in zip_longest(left, right):
                require(old is not None and row is not None and all(row[k] == v for k, v in old.items()),
                        "A retained daily value changed or a derived record was expanded or lost.")
                yield row

        for gauge, daily in groupby(exact_rows(), key=lambda row: gauge_key(row["gauge_id"])):
            require(gauge in population and gauge not in per_gauge, "Duplicate or unexpected daily gauge block.")
            header, weather, flow = gauge_sources(root, records, gauge)
            headers[gauge] = header
            area = header["forcing_header_area_m2"]
            counts = Counter()
            year_rain = {}
            for i, row in enumerate(daily):
                day = FIRST + i * DAY
                target = day + DAY
                key = day.isoformat()
                require(i < dates_per_gauge and row["date_label"] == key and row["target_date_label"] == target.isoformat(),
                        f"Daily or exact successor calendar disagrees: {gauge} {key}.")
                if day.month == day.day == 1:
                    year_rain = rainfall_for_year(root, gauge, day.year, refs, expected_shards, fresh, checkpoint_files)
                require(all(row[field] == str(year_rain[key][field]) for field in (*RAIN_FIELDS, *QUALITY_FIELDS)),
                        f"Precipitation differs from checkpoint or accepted reference: {gauge} {key}.")
                refs_checked += (gauge, day) in refs
                require(all(isfinite(float(row[field])) and float(row[field]) >= 0
                            for field in (*RAIN_FIELDS, "daymet_precip_mm"))
                        and row["pardig_valid_right_frames_of_96"] == "96"
                        and float(row["pardig_minimum_valid_area_fraction"]) == 1
                        and float(row["local_minimum_valid_area_fraction"]) == 1,
                        f"Incomplete rainfall or valid-area support: {gauge} {key}.")
                met = (int(row["daymet_source_hour"]), *(float(row[field]) for field in ALL_WEATHER))
                require(met == weather.get(day) and all(isfinite(x) for x in met)
                        and row["daymet_row_present"] == row["daymet_weather_complete"] == "True"
                        and float(row["daymet_area_m2"]) == area and row["common_rain_available"] == "True",
                        f"Daymet values, completeness, or original header area disagree: {gauge} {key}.")
                ensure_discharge(row, day, area, flow)
                areas_verified["source_depth_rows_checked"] += bool(row["discharge_ft3_s"])
                areas_verified["raw_target_depth_rows_checked"] += bool(row["target_discharge_ft3_s"])
                within = day < LAST
                eligible = within and flow.get(target, (None, ""))[0] is not None
                masks = ("eligible_daymet", "eligible_within_block_all_windows", "eligible_within_block",
                         *(f"eligible_{f}" for f in RAIN_FIELDS))
                require(all(row[f] == str(eligible) for f in masks) and row["target_within_block"] == str(within),
                        f"A common eligibility mask differs from the exact target: {gauge} {key}.")
                if eligible:
                    entry = next(eligible_inventory, None)
                    expected = {"gauge_id": gauge, "predictor_date_label": key, "target_date_label": target.isoformat(),
                                "target_discharge_qc": row["target_discharge_qc"],
                                **{field: row[field] for field in HISTORY_FIELDS}}
                    require(entry == expected, f"Eligible case order or values differ from the accepted inventory: {gauge} {key}.")
                    source_flags[row["target_discharge_qc"]] += 1
                require(all(row[f] == static_index[gauge][f] for f in FEATURES),
                        f"Static values vary or differ from verified attributes: {gauge}.")
                require(all(int(row[f]) == i + 1 for f in HISTORY_FIELDS), f"Weather history lengths differ: {gauge} {key}.")
                if eligible:
                    for arm, columns in ARM_FIELDS.items():
                        shared = (gauge, key, *(row[field] for field in columns[1:]))
                        case_hashes[arm].update(json_bytes(shared) + b"\n")
                counts["daily_records"] += 1
                counts["same_label_available_discharge"] += bool(row["discharge_ft3_s"])
                counts["source_eligible_pairs"] += eligible
                counts["missing_targets_within_period"] += within and not eligible
                counts["leap_days"] += (day.month, day.day) == (2, 29)
                counts["in_period_new_year_transitions"] += within and day.year != target.year
                for n, summary in histories.items():
                    if i + 1 >= int(n):
                        summary["weather_available_basin_days"] += 1
                        summary["source_eligible_pairs"] += eligible
                        summary["pairs_after_provisional_spatial_holds"] += eligible and gauge not in HOLDS
            require(counts["daily_records"] == dates_per_gauge, f"Incomplete development daily block: {gauge}.")
            eligible_before_hold += counts["source_eligible_pairs"]
            per_gauge[gauge] = dict(counts)
        require(next(eligible_inventory, None) is None, "Accepted pair inventory contains unused records.")
    hashes = {arm: digest.hexdigest() for arm, digest in case_hashes.items()}
    require(per_gauge.keys() == population.keys() and len(set(hashes.values())) == 1
            and eligible_before_hold == 172_289 and refs_checked == 31_050 and checkpoint_files == expected_shards,
            "Final case, common-input or checkpoint reconciliation differs from verified development data.")
    return per_gauge, headers, {
        "daily_rows": sum(row["daily_records"] for row in per_gauge.values()), "source_eligible_pairs": eligible_before_hold,
        "target_quality_flags_on_source_eligible_pairs": dict(source_flags),
        "missing_targets_within_period": sum(row["missing_targets_within_period"] for row in per_gauge.values()),
        "complete_weather_and_rainfall_basin_days": sum(row["daily_records"] for row in per_gauge.values()),
        "leap_days": sum(row["leap_days"] for row in per_gauge.values()),
        "in_period_new_year_transitions": sum(row["in_period_new_year_transitions"] for row in per_gauge.values()),
        "depth_conversion_checks": dict(areas_verified),
        "matched_shared_static_and_weather_sha256_by_arm": hashes, "history_support": histories,
        "checkpoint_file_and_payload_reopen_count": len(checkpoint_files), "accepted_reference_rows_reconciled": refs_checked,
    }


def review_spatial(root, topo, headers, archive_rows, accepted, previous):
    nldi = checked_json(root / f"{TABLES}stage_03_nldi_geometry_comparison/comparison.json", NLDI_SHA)["summary"]
    require(nldi["independently_corroborated"] == nldi["outlet_reaches_verified"] == 0
            and nldi["authoritative_population_changes"] == 0, "The independent geometry disposition has changed.")
    rows = {}
    area_disagreement = []
    for gauge, archived in archive_rows.items():
        row, attrs, header = accepted[gauge], topo[gauge], headers[gauge]
        gages2, fabric = float(attrs["area_gages2"]), float(attrs["area_geospa_fabric"])
        lat, lon = float(attrs["gauge_lat"]), float(attrs["gauge_lon"])
        same_coordinates = (lat, lon) == (archived["archive_lat"], archived["archive_lon"]) == (
            row["outlet_lat"], row["outlet_lon"])
        header_area = header["forcing_header_area_m2"] / 1e6
        polygon = row["polygon_area_km2"]
        support_area = archived["regional_hru_component_area_sum_km2"]
        require(header["member_huc"] == archived["huc"], f"Archived station HUC and authorized source HUC differ: {gauge}.")
        require([gages2, fabric, header_area, polygon] == [
            previous[gauge][key] for key in ("area_gages2", "area_geospa_fabric", "forcing_header_area_km2",
                                            "verified_polygon_area_km2")
        ], f"The four Stage 03 area definitions changed: {gauge}.")
        require(row["geometric_coverage_verified"] and isclose(fsum(c["weight"] for c in row["cell_weights"]), 1,
                                                                 abs_tol=1e-10), f"PARDIG weights differ for {gauge}.")
        percent = 100 * (fabric - gages2) / gages2
        if abs(percent) > 10:
            area_disagreement.append(gauge)
        rows[gauge] = {
            "gauge_id": gauge, **archived, **header, "verified_outlet_lat": lat, "verified_outlet_lon": lon,
            "station_and_topography_outlet_coordinates_agree": same_coordinates,
            "forcing_header_lat_minus_station_deg": header["forcing_header_lat"] - lat,
            "forcing_header_within_0_005_deg_of_station": abs(header["forcing_header_lat"] - lat) <= 0.0050001,
            "area_gages2_km2": gages2, "area_geospa_fabric_km2": fabric,
            "forcing_header_area_km2": header_area, "pardig_polygon_area_km2": polygon,
            "pardig_polygon_over_forcing_header_area_ratio": polygon / header_area,
            "regional_component_sum_minus_pardig_selected_polygon_percent": 100 * (support_area / polygon - 1),
            "fabric_minus_gages2_percent_of_gages2": percent,
            "fabric_vs_gages2_over_10_percent": abs(percent) > 10,
            "archived_station_area_matches_gages2_to_published_precision": abs(gages2 - archived["archive_station_area_km2"]) <= 0.0100001,
            "archived_physical_area_matches_fabric_to_published_precision": abs(fabric - archived["archive_physical_area_km2"]) <= 0.0100001,
            "pardig_geometry_version": row["geometry_version"], "pardig_geometry_projection": row["projection"],
            "pardig_outlet_covered": row["outlet_covered_by_polygon"],
            "pardig_outlet_distance_m": row["outlet_distance_to_polygon_m"],
            "pardig_intersected_cells": row["intersected_grid_cells"],
            "pardig_geometry_grid_coverage_fraction": row["coverage_fraction"],
            "pardig_maximum_cell_weight": row["largest_cell_weight"],
            "small_basin_or_dominant_cell_diagnostic": row["small_basin_or_dominant_cell"],
            "independent_daymet_aggregation_footprint_and_weights_verified": False,
            "independent_usgs_outlet_reach_and_contributing_boundary_verified": False,
            "provisional_primary_model_hold": gauge in HOLDS,
            "hold_reason": HOLDS.get(gauge, ""),
        }
    require(len(area_disagreement) == 7 and all(r["station_and_topography_outlet_coordinates_agree"] for r in rows.values()),
            "The accepted seven-area discrepancy cases or station identity status have changed.")
    return rows, area_disagreement


def audit(root):
    expansion, prior_audit, population, baseline = pinned_inputs(root)
    gauges = set(population)
    topo, ids, topo_receipt = load_attributes(root / TOPO, prior_audit["tables"]["topo"]["header"],
                                            prior_audit["tables"]["topo"]["md5"], gauges)
    require(len(ids) == 671 and topo_receipt["sha256"] == prior_audit["tables"]["topo"]["sha256"]
            and topo_receipt["receipt_sha256"] == prior_audit["tables"]["topo"]["receipt_sha256"],
            "The approved static source differs from the audited bytes.")
    approved = [{"gauge_id": gauge, **{field: topo[gauge][field] for field in FEATURES}} for gauge in sorted(gauges)]
    require(all(isfinite(float(row["elev_mean"])) and isfinite(float(row["slope_mean"])) and float(row["slope_mean"]) >= 0
                for row in approved), "An approved terrain field is missing, non-finite or outside its expected physical range.")
    static_index = index_static(approved, FEATURES, gauges)
    other_static = {row["source_column"] for row in prior_audit["eligibility_matrix"]} - set(FEATURES)
    require(all(tuple(names[1:]) == (*SHARED_WEATHER, *FEATURES)
                and len(names) == len(set(names)) and set(names).isdisjoint(other_static | set(EXCLUDED_FLAGS))
                for names in ARM_FIELDS.values()), "A model input schema includes an excluded attribute or target field.")
    sources = acquisition_evidence(root, expansion)
    archive_rows, archive_members, historical, archive_hashes, archive_ledger = archive_evidence(root, gauges)
    require(archive_ledger["status"] == "verified_and_promoted"
            and archive_ledger["archive_bytes_observed"] == archive_ledger["archive_bytes_charged"]
            == archive_hashes["bytes"], "Verified CAMELS full-archive ledger differs from its receipt.")
    fresh = json.loads((root / WORK / "fresh_verification.json").read_bytes())
    geometry_input = "data/raw/camels/basin_set_full_res.zip"
    geometry_receipt = json.loads((root / (geometry_input + ".provenance.json")).read_bytes())
    require(file_digest(root / geometry_input) == geometry_receipt["member_sha256"]
            == "768681294a0bef9be5a8a79e45d4c50bea9d2d25825b30c9e143b069bc02ee53",
            "Verified native PARDIG geometry cache input differs.")
    source = root / DAILY
    with TemporaryDirectory(prefix="hydroshift-integrity-", dir=root / "data/processed") as staging:
        staged = Path(staging) / "derived.csv"
        write_derived(source, staged, static_index)
        per_gauge, headers, daily_qc = verify_daily(
            root, source, staged, static_index, population, sources["camels"], fresh, expansion
        )
        accepted_spatial = json.loads((root / TABLES / f"{BASE}_spatial.json").read_bytes())
        review, disagreement = review_spatial(root, topo, headers, archive_rows, accepted_spatial,
                                             prior_audit["drainage_area"]["values_by_gauge"])
        modelling_rows = []
        for gauge in sorted(gauges):
            counts = per_gauge[gauge]
            area_review = review[gauge]
            modelling_rows.append({
                "gauge_id": gauge, "group_id": population[gauge]["group_id"], "stratum": population[gauge]["stratum"],
                "dataset_membership": "retained_development", "spatial_support_status":
                "provisional_primary_hold" if gauge in HOLDS else "candidate_pending_stage04_review",
                "spatial_support_hold_reason": HOLDS.get(gauge, ""),
                "area_definition_disagreement_over_10_percent": area_review["fabric_vs_gages2_over_10_percent"],
                "archived_station_area_differs_from_gages2": not area_review["archived_station_area_matches_gages2_to_published_precision"],
                "source_eligible_pairs": counts["source_eligible_pairs"],
                "source_missing_targets": counts["missing_targets_within_period"],
                "pairs_after_provisional_hold_only": 0 if gauge in HOLDS else counts["source_eligible_pairs"],
            })
        candidate_pairs = sum(row["pairs_after_provisional_hold_only"] for row in modelling_rows)
        require(daily_qc["daily_rows"] == 175_320 and daily_qc["missing_targets_within_period"] == 3001
                and daily_qc["target_quality_flags_on_source_eligible_pairs"] == {"A": 158_872, "A:e": 13_417}
                and daily_qc["leap_days"] == 120 and daily_qc["in_period_new_year_transitions"] == 450
                and per_gauge["06154410"]["source_eligible_pairs"] == 3925
                and per_gauge["06154410"]["missing_targets_within_period"] == 1918,
                "Coverage, quality flags or calendar transitions differ from the accepted dataset.")
        require(file_digest(source) == expansion["artifacts"][DAILY]["sha256"]
                and all(file_digest(root / path) == digest for path, digest in baseline.items()),
                "The authoritative daily dataset or frozen cohort records changed during the audit.")
        for length, count in daily_qc["history_support"].items():
            prior = expansion["coverage"]["history_counts"]["common_all_windows_history_days"][length]
            require(prior["eligible_matched_pairs"] == count["source_eligible_pairs"]
                    and prior["basin_days"] == count["weather_available_basin_days"],
                    f"Full weather-history availability differs for length {length}.")
        derived_digest = file_digest(staged)
        staged.replace(root / DERIVED)

    model_manifest = f"{TABLES}stage_03_modelling_eligibility_v1.csv"
    spatial_file = f"{TABLES}stage_03_final_spatial_support.csv"
    for path, data in ((STATIC, approved), (model_manifest, modelling_rows), (spatial_file, list(review.values()))):
        write_atomic(root / path, csv_payload(data))
    manifest = {
        "version": "v1", "stage_status": "closure_evidence_ready_pending_master_chat",
        "gate_A": "CONDITIONAL PASS", "gate_B": "PENDING",
        "scope": {"development_gauges": len(gauges), "period": [FIRST.isoformat(), LAST.isoformat()],
                  "frozen_connectivity_group_count": 624, "development_cohort_frozen": True,
                  "evaluation_splits_frozen": False,
                  "protected_outcome_members_opened": 0, "new_external_body_bytes": 0},
        "static_schema": {"gauge_id": "eight-character USGS text key", "elev_mean": "m above sea level",
                          "slope_mean": "m/km"},
        "static_source": {"path": TOPO, **topo_receipt},
        "static_provenance_limits": ["Original terrain DEM acquisition dates and resolution unresolved",
                                     "Upstream vertical datum and slope operator unresolved",
                                     "Verified distributed values and units, with footprint support limits"],
        "authoritative_daily": {"path": DAILY, **expansion["artifacts"][DAILY]},
        "derived_daily": {"path": DERIVED, "sha256": derived_digest, "bytes": (root / DERIVED).stat().st_size,
                          "join": "many daily rows to exactly one static row per gauge",
                          "added_fields_in_order": FEATURES, "preserved_daily_field_values": True},
        "comparison_input_schema": {"by_precipitation_source": ARM_FIELDS,
                                    "approved_for_model_families": ["XGBoost", "regional PyTorch LSTM"],
                                    "metadata_only": ["gauge_id", "date_label", "group_id", "geometry", "stratum"],
                                    "target": "target_flow_depth_mm_day",
                                    "preprocessing_fitted": False},
        "daily_integrity": daily_qc,
        "modelling_eligibility": {"manifest_path": model_manifest, "provisional_primary_hold_gauges": list(HOLDS),
                                  "held_source_eligible_pairs": 172_289 - candidate_pairs,
                                  "pairs_after_provisional_holds_before_folds_or_history_filters": candidate_pairs,
                                  "candidate_gauges": 27, "holds_applied_to_daily_eligibility_fields": False},
        "spatial_support": {"audit_table_path": spatial_file, "all_gauges_audited": len(review),
                            "fabric_vs_gages2_over_10_percent_gauges": disagreement,
                            "archive_regional_layers_used": len({r["regional_hru_member"] for r in review.values()}),
                            "matching_published_outlet_coordinate_pairs": sum(r["station_and_topography_outlet_coordinates_agree"]
                                                                             for r in review.values()),
                            "daymet_header_latitude_outside_station_rounding_gauges": [
                                g for g, r in review.items() if not r["forcing_header_within_0_005_deg_of_station"]],
                            "maximum_absolute_regional_component_sum_difference_pct_vs_pardig_polygon": max(
                                abs(r["regional_component_sum_minus_pardig_selected_polygon_percent"]) for r in review.values()),
                            "independent_geometry_corroboration": 0,
                            "priority_details": {key: review[key] for key in HOLDS}},
        "baseline_sha256": {**baseline, geometry_input: geometry_receipt["member_sha256"]},
        "historical_acquisition": {"expansion_rainfall_tiles": 57, "expansion_rainfall_external_bytes": 272_930_886,
                                   "cached_rainfall_files_rehashed": 82, "cached_coordinate_files_rehashed": 11,
                                   "prior_decoded_required_frames": 561_057, "prior_verified_time_chunk_boundaries": 10,
                                   "authorized_camels_source_members_rehashed": 60,
                                   "camels_full_archive_prior_hashes": archive_hashes,
                                   "camels_archive_check_this_stage": "accepted archive size, pinned index and used ZIP member CRCs",
                                   "prior_receipt_hashes": historical, "archived_metadata_members_checked": archive_members},
        "risk_register": "configs/stage_03_scientific_risks.json",
    }
    require(file_digest(root / DERIVED) == derived_digest, "Promoted derived dataset did not survive read-back.")
    integration_file = f"{TABLES}stage_03_static_integration_manifest_v1.json"
    output_json(root / integration_file, {
        "version": "v1", "period": [FIRST.isoformat(), LAST.isoformat()],
        "static_table": {"path": STATIC, "rows": len(approved), "sha256": file_digest(root / STATIC),
                         "columns_in_order": ["gauge_id", *FEATURES], "schema": manifest["static_schema"]},
        "static_source": manifest["static_source"],
        "static_provenance_limits": manifest["static_provenance_limits"],
        "authoritative_daily": manifest["authoritative_daily"],
        "derived_daily": {**manifest["derived_daily"], "rows": daily_qc["daily_rows"],
                          "key": ["gauge_id", "date_label"]},
        "comparison_input_schema": manifest["comparison_input_schema"],
        "source_eligible_pairs": daily_qc["source_eligible_pairs"],
        "shared_input_sha256_by_arm": daily_qc["matched_shared_static_and_weather_sha256_by_arm"],
        "modelling_eligibility": manifest["modelling_eligibility"],
        "final_qc_path": f"{TABLES}{STEM}.json",
    })
    output_paths = (STATIC, DERIVED, integration_file, model_manifest, spatial_file, manifest["risk_register"])
    manifest["outputs"] = {path: {"sha256": file_digest(root / path), "bytes": (root / path).stat().st_size}
                           for path in output_paths}
    output_json(root / TABLES / f"{STEM}.json", manifest)
    return {key: manifest[key] for key in ("stage_status", "derived_daily", "daily_integrity", "modelling_eligibility")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    arguments = parser.parse_args()
    print(json.dumps(audit(arguments.project.resolve()), indent=2))
