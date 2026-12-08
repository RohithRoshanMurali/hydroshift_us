"""Screen the CAMELS population using metadata, without archive-body retrieval."""

import csv
import io
import json
import math
from collections import Counter
from pathlib import Path
from time import perf_counter

from catchment_screen_metadata import cached_camels_index, camels_budget, camels_pair, network_evidence, rainfall_budget, rainfall_inventory
from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_test_batch_2000 import sha256
from src.data.catchment_screen import (
    FIELDS, MATERIAL_OVERLAP, NESTING_OVERLAP, RANK_FIELDS, SEED, STRATA,
    choose_development, choose_trial, classify, components, edges_at, metadata_errors, region,
)


STEM = "stage_03_catchment_screen"
FULL = "stage_03_full_period_1999_2014"
FULL_QC_SHA = "9d6f4be63767b80e15305325bc12aac41c0e8f0243725d1a25d1a919e266abb7"
CAMELS_INPUTS = {
    "camels_attributes_v2.0/camels_topo.txt": "0f6267838c40b1507b64582433bc0b8e",
    "camels_attributes_v2.0/camels_clim.txt": "67f22592f3fb72c57df81358ce68458b",
    "basin_set_full_res.zip": "958fe520f6c4062dbddbbb67cfc28985",
}
SIMPLIFIED = "basin_dataset_public_v1p2/shapefiles/merge/Region_05_nhru_simplify_100"
AREA_CRS = "EPSG:5070"
GEOGRAPHIC_CRS = "EPSG:4326"


def verified_metadata_file(raw, path, provider_md5):
    import hashlib

    local = raw / path
    receipt = json.loads(local.with_name(local.name + ".provenance.json").read_bytes())
    payload = read_verified(local, receipt["member_sha256"])
    if (len(payload) != receipt["member_bytes"] or receipt["provider_md5"] != provider_md5
            or hashlib.md5(payload, usedforsecurity=False).hexdigest() != provider_md5):
        raise ValueError(f"CAMELS metadata source identity changed: {path}.")
    return payload, receipt["member_sha256"]


def attribute_rows(data):
    result = {}
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"):
        gauge = row["gauge_id"]
        if len(gauge) != 8 or not gauge.isascii() or not gauge.isdigit() or gauge in result:
            raise ValueError(f"Unexpected CAMELS gauge identifier: {gauge}.")
        result[gauge] = {field: float(row[field]) if row[field] and row[field] not in ("NA", "NaN", "-999") else None
                         for field in FIELDS if field in row}
    return result


def source_inputs(project, paths):
    raw = project / paths["camels_raw"]
    pardig = project / paths["pardig_raw"]
    tables = project / paths["outputs"] / "tables"
    qc = json.loads(read_verified(tables / f"{FULL}.json", FULL_QC_SHA))
    inventory_path = tables / f"{FULL}_coordinate_inventory.json"
    receipt = qc["storage"]["outputs"][str(inventory_path.relative_to(project))]
    scope = json.loads(read_verified(inventory_path, receipt["sha256"]))
    frozen = {}
    for relative in (Path(paths["processed"]) / f"{FULL}.csv",
                     Path(paths["processed"]) / "stage_03_multiyear_2000_2004_recovered.csv"):
        expected = (qc["accepted_core"]["recovered_csv_sha256"] if relative.stem.endswith("_recovered")
                    else qc["storage"]["outputs"][str(relative)]["sha256"])
        read_verified(project / relative, expected)
        frozen[str(relative)] = expected
    digests = {}
    attributes = []
    for name, checksum in CAMELS_INPUTS.items():
        data, digests[name] = verified_metadata_file(raw, name, checksum)
        if name.endswith(".txt"):
            attributes.append(attribute_rows(data))
    a, b = attributes
    if len(a) != 671 or a.keys() != b.keys() or not PILOT_GAUGES.issubset(a):
        raise ValueError("Expected the same 671 CAMELS metadata IDs and five development anchors.")
    rows = {}
    for gauge in sorted(a):
        row = {**a[gauge], **b[gauge]}
        if row.keys() != set(FIELDS):
            raise ValueError("The metadata field allowlist is incomplete.")
        row = {field: value if value is None or math.isfinite(value) else None for field, value in row.items()}
        rows[gauge] = {"gauge_id": gauge, **row, "stratum": classify(row), "geographic_zone": region(row),
                       "eligibility_exclusions": metadata_errors(row)}
    time = qc["coordinate_validation"]
    checked = []
    for item in scope["coordinate_objects"]:
        data = read_verified(pardig / item["local_path"], item["sha256"])
        if len(data) != item["size_bytes"]:
            raise ValueError(f"Cached time object size changed: {item['key']}.")
        checked.append(item["key"])
    if (checked != [f"time/c/{i}" for i in range(11)] or time["verified_frames"] != 561057
            or time["required_last_utc"] != "2015-01-01T08:00:00+00:00"
            or len(time["chunk_boundaries"]) != 10
            or any(edge["interval_minutes"] != 15 or edge["status"] != "verified" for edge in time["chunk_boundaries"])):
        raise ValueError("The cached time inventory differs from the verified full-period timeline.")
    clock = {"verified_cached_objects": checked, "verified_frames": time["verified_frames"],
             "first_utc": time["required_first_utc"], "last_utc_inclusive": time["required_last_utc"],
             "new_time_objects_required": 0}
    return raw, pardig, tables, rows, scope, frozen, digests, clock


def geometries(raw, rows):
    import geopandas as gpd
    from shapely import make_valid, union_all

    archive = raw / "basin_set_full_res.zip"
    frame = gpd.read_file(f"zip://{archive}!HCDN_nhru_final_671.shp", columns=["hru_id"])
    if frame.crs is None or frame.crs.to_epsg() != 4269 or len(frame) != 671:
        raise ValueError("Unexpected CAMELS full-resolution geometry CRS or record count.")
    ids = [str(int(value)).zfill(8) for value in frame.hru_id]
    if len(set(ids)) != 671 or set(ids) != rows.keys():
        raise ValueError("Full-resolution geometry IDs differ from the linked metadata population.")
    shapes = {}
    for gauge, native in zip(ids, frame.geometry, strict=True):
        valid = native is not None and not native.is_empty and native.geom_type in ("Polygon", "MultiPolygon") and native.is_valid
        row = rows[gauge]
        row.update(native_geometry_valid=bool(valid), grouping_geometry_status="native" if valid else "missing")
        if not valid:
            row["eligibility_exclusions"].append("invalid_or_nonpolygon_native_geometry")
            if native is not None and not native.is_empty:
                repaired = make_valid(native)
                parts = [part for part in getattr(repaired, "geoms", (repaired,))
                         if part.geom_type in ("Polygon", "MultiPolygon")]
                native = union_all(parts)
                if native.is_empty:
                    continue
                row["grouping_geometry_status"] = "repaired_proxy_only"
            else:
                continue
        shapes[gauge] = native
    projected = gpd.GeoSeries(shapes, crs=frame.crs).to_crs(AREA_CRS)
    result = {}
    for gauge, shape in projected.items():
        row = rows[gauge]
        if not shape.is_valid or shape.is_empty or shape.area <= 0:
            row["eligibility_exclusions"].append("invalid_projected_geometry")
            row["grouping_geometry_status"] = "invalid_projected"
            continue
        area = shape.area / 1_000_000.0
        row["fullres_polygon_area_km2"] = area
        row["shape_to_gages2_area_ratio"] = area / row["area_gages2"] if (row["area_gages2"] or 0) > 0 else None
        result[gauge] = shape

    from shapely.geometry import Point
    points = {gauge: Point(row["gauge_lon"], row["gauge_lat"]) for gauge, row in rows.items()
              if row["gauge_lon"] is not None and row["gauge_lat"] is not None}
    outlets = gpd.GeoSeries(points, crs=GEOGRAPHIC_CRS).to_crs(AREA_CRS).to_dict()
    return result, outlets


def overlap_pairs(shapes, outlets):
    from shapely import STRtree

    ids = sorted(shapes)
    ordered = [shapes[gauge] for gauge in ids]
    index = STRtree(ordered)
    observed = {}
    upstream_candidates = set(PILOT_GAUGES)
    for i, a in enumerate(ids):
        for j in sorted(index.query(ordered[i], predicate="intersects")):
            if j <= i:
                continue
            b = ids[j]
            overlap = shapes[a].intersection(shapes[b]).area
            if overlap <= 0:
                continue
            small, large = sorted((a, b), key=lambda gauge: (shapes[gauge].area, gauge))
            fraction = min(1.0, overlap / shapes[small].area)
            outlet_inside = small in outlets and shapes[large].covers(outlets[small])
            if fraction >= 0.01 or outlet_inside:
                upstream_candidates.add(small)
            observed[(a, b)] = {"gauges": [a, b], "intersection_km2": overlap / 1_000_000,
                                "smaller_gauge": small, "smaller_overlap_fraction": fraction,
                                "geometric_nesting": fraction >= NESTING_OVERLAP,
                                "outlet_overlap_link": bool(outlet_inside), "network_directions": []}
    return observed, upstream_candidates


def add_network_pairs(pairs, network):
    for upstream, row in network["probed"].items():
        for downstream in row["downstream_gauges"]:
            key = tuple(sorted((upstream, downstream)))
            evidence = pairs.setdefault(key, {"gauges": list(key), "intersection_km2": 0,
                                              "smaller_gauge": None, "smaller_overlap_fraction": 0,
                                              "geometric_nesting": False, "outlet_overlap_link": False,
                                              "network_directions": []})
            evidence["network_directions"].append({"origin_gauge": upstream, "downstream_catalog_gauge": downstream})


def resolve_groups(rows, pairs):
    groups = components(rows, edges_at(pairs))
    summaries = {str(cut): Counter(len(members) for members in components(rows, edges_at(pairs, cut)).values())
                 for cut in (0.01, MATERIAL_OVERLAP, 0.10)}
    return groups, {key: {str(size): count for size, count in sorted(values.items())} for key, values in summaries.items()}


def spatial_record(row, shape, pilot):
    from colab_pardig_pilot_plan import grid_cells

    gauge = row["gauge_id"]
    if gauge in pilot:
        verified = pilot[gauge]
        coverage = verified["grid_coverage_fraction"]
        weights = verified["cell_weights"]
        area_km2 = verified["polygon_area_km2"]
        version = verified["footprint"]
        projection = "EPSG:5070 (accepted whole-basin weighting)"
    else:
        coverage, weights = grid_cells(shape)
        area_km2 = shape.area / 1_000_000
        version = "CAMELS full-resolution HCDN_nhru_final_671"
        projection = "EPSG:4269 source, EPSG:5070 area intersections"
    if not weights or abs(coverage - 1) > .001 or abs(math.fsum(cell["weight"] for cell in weights) - 1) > 1e-9:
        raise ValueError(f"Area coverage fails the saved 0.1% rule for {gauge}.")
    tile_keys = sorted({f"precipitation/c/0/{cell['latitude_index']//5}/{cell['longitude_index']//5}" for cell in weights})
    max_weight = max(cell["weight"] for cell in weights)
    lat, lon = row["gauge_lat"], row["gauge_lon"]
    coastal = lon <= -122 or (lat <= 31 and -98 <= lon <= -80) or (lon >= -76 and lat >= 33)
    reference = row["area_gages2"]
    return {"gauge_id": gauge, "geometry_version": version, "projection": projection, "polygon_area_km2": area_km2,
            "gages2_area_km2": reference, "relative_area_difference_from_gages2": area_km2 / reference - 1,
            "coverage_fraction": coverage, "intersected_grid_cells": len(weights), "largest_cell_weight": max_weight,
            "small_basin_or_dominant_cell": area_km2 < 75 or max_weight >= 0.5,
            "steep_mean_slope": row["slope_mean"] >= 75,
            "potential_coastal_region_geographic_proxy": coastal, "rainfall_tile_keys": tile_keys,
            "cell_weights": weights, "geometric_coverage_verified": True,
            "rainfall_frame_validity": ("verified_in_five_gauge_full_period" if gauge in pilot else "not_evaluated_metadata_only")}


def representation(rows, gauges):
    strata = {stratum: [rows[gauge] for gauge in gauges if rows[gauge]["stratum"] == stratum] for stratum in STRATA}
    result = {}
    for label, records in strata.items():
        result[label] = {"count": len(records), "geographic_zone_counts": dict(Counter(row["geographic_zone"] for row in records)),
                         "ranges": {field: [min(row[field] for row in records), max(row[field] for row in records)]
                                    for field in RANK_FIELDS if records}}
    return result


def estimates(objects, candidate_ids, spatial, camels_cost, years, *, tile_passes=None):
    rainfall = rainfall_budget(objects)
    new_bytes = rainfall["proposed_rainfall_archive_body_cap_bytes"]
    camels_bytes = camels_cost["exact_planned_range_bytes"]
    uncached = rainfall["additional_unique_tiles"]
    affected = [spatial[gauge] for gauge in candidate_ids]
    effective_tiles = rainfall["unique_tiles"]
    cell_references = sum(item["intersected_grid_cells"] for item in affected)
    maximum_candidate_cells = max((item["intersected_grid_cells"] for item in affected), default=0)
    year_days = years * 365 + (4 if years == 16 else 1)
    passes = tile_passes if tile_passes is not None else effective_tiles * years
    peak = round(301_064_192 + max(0, cell_references - 56) * 35_169 * 40)
    return {"rainfall": rainfall, "camels": camels_cost,
            "proposed_combined_archive_body_cap_bytes": new_bytes + camels_bytes if new_bytes is not None and camels_bytes is not None else None,
            "estimated_peak_bytes_if_candidate_cells_are_held_one_year": peak,
            "candidate_cell_references_before_deduplication": cell_references,
            "maximum_candidate_cells_per_gauge": maximum_candidate_cells,
            "estimated_daily_csv_bytes": round((7_743_211 / 29_220) * year_days * len(affected)),
            "estimated_checkpoint_bytes": round((4_896_836 / 20_085) * year_days * len(affected)),
            "estimated_total_rainfall_tile_reads": passes, "estimated_decoded_rainfall_bytes": passes * 87_657_600,
            "estimated_warm_processing_seconds": round(81.761 / 154 * passes, 1),
            "estimated_additional_cold_pardig_tile_seconds_from_pilot": round(.454 * uncached, 1),
            "persistent_rainfall_cache_bytes": rainfall["total_compressed_rainfall_storage_bytes"],
            "persistent_new_camels_bytes": camels_cost["exact_uncompressed_bytes"],
            "current_archive_body_budget_bytes": 0}


def csv_inventory(rows):
    names = list(dict.fromkeys(key for row in rows for key in row))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=names)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: json.dumps(value, allow_nan=False) if isinstance(value, (list, dict)) else value
                         for key, value in row.items()})
    return buffer.getvalue().encode()


def run(project, *, retained_zip_tail=None):
    import yaml

    started = perf_counter()
    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    paths = config["paths"]
    raw, pardig, tables, rows, prior, frozen, sources, clock = source_inputs(project, paths)
    interim = project / paths["interim"] / STEM
    index, index_proof, known_members = cached_camels_index(interim, raw, prior["camels_source_receipts"], retained_zip_tail)
    shapes, outlets = geometries(raw, rows)
    pairs, suspects = overlap_pairs(shapes, outlets)
    network = network_evidence(PILOT_GAUGES, suspects, set(rows), interim / "nldi_metadata.json")
    add_network_pairs(pairs, network)
    pair_rows = [pairs[key] for key in sorted(pairs)]
    groups, overlap_sensitivity = resolve_groups(rows, pair_rows)
    grouped = {gauge: group for group, gauges in groups.items() for gauge in gauges}
    known_shape_groups = {key for key, gauges in groups.items()
                          if all(rows[gauge]["grouping_geometry_status"] == "native" and gauge in shapes for gauge in gauges)}

    # Screen true geometry, ZIP availability when verifiable, and the frozen population constraints.
    eligible = set()
    for gauge, row in rows.items():
        row["group_id"] = grouped[gauge]
        pair = camels_pair(index, gauge)
        archive_status = "verified_existing_member_receipts" if gauge in PILOT_GAUGES else "pending_cached_zip_index"
        if pair:
            archive_status = "verified_unique_archive_pair"
        if index and not pair:
            row["eligibility_exclusions"].append("missing_or_ambiguous_Camels_archive_members")
            archive_status = "failed_unique_archive_pair"
        row["camels_archive_pair_status"] = archive_status
        row["huc02_if_known"] = pair[0]["huc02"] if pair else None
        if not row["eligibility_exclusions"] and gauge in shapes:
            eligible.add(gauge)

    # Preserve the exact footprint and weights used by the accepted five-gauge dataset.
    pilot_report = json.loads(read_verified(tables / "stage_02_pardig_pilot_plan.json",
                                           "b089944b31183c7d772b71f68af55c8e790b747cb3c6f00aba9c1bc6ffecec3e"))
    pilot = {row["gauge_id"]: row for row in pilot_report["basins"]}
    if pilot.keys() != PILOT_GAUGES:
        raise ValueError("The accepted development geometry receipts are incomplete.")
    spatial = {}
    while True:
        proposed, used, protected_minima = choose_development(rows, groups, eligible & {g for g in rows if grouped[g] in known_shape_groups},
                                                             PILOT_GAUGES)
        retry = False
        for item in proposed:
            gauge = item["gauge_id"]
            if gauge in spatial:
                continue
            try:
                spatial[gauge] = spatial_record(rows[gauge], shapes.get(gauge), pilot)
            except ValueError as error:
                if gauge in PILOT_GAUGES:
                    raise
                rows[gauge]["eligibility_exclusions"].append("failed_area_weighted_grid_coverage")
                rows[gauge]["grid_check_error"] = str(error)
                eligible.remove(gauge)
                retry = True
        if not retry:
            break
    selected = {item["gauge_id"] for item in proposed}
    additions = sorted(selected - PILOT_GAUGES)
    trial_gauges = choose_trial(proposed, PILOT_GAUGES)
    spatial = {gauge: spatial[gauge] for gauge in sorted(selected)}
    protected = {}
    group_report = {}
    for key, members in groups.items():
        if key in used:
            status = "development_linked_excluded_from_final_test"
        elif key in known_shape_groups and any(gauge in eligible for gauge in members):
            status = "protected_candidate_pool_pending_stage04"
        else:
            status = "uninspected_metadata_review"
        group_report[key] = {"group_id": key, "status": status, "size": len(members), "members": members,
                             "metadata_eligible_members": sorted(set(members) & eligible),
                             "strata": dict(Counter(rows[gauge]["stratum"] or "unclassified" for gauge in members)),
                             "zones": dict(Counter(rows[gauge]["geographic_zone"] for gauge in members)),
                             "contains_existing_development": bool(set(members) & PILOT_GAUGES),
                             "contains_geometry_review_member": key not in known_shape_groups}
        if status == "protected_candidate_pool_pending_stage04":
            protected[key] = group_report[key]
        for gauge in members:
            row = rows[gauge]
            row["group_status"] = status
            row["proposed_development"] = gauge in selected
            row["proposed_trial"] = gauge in trial_gauges
            row["selection_status"] = ("selected" if gauge in selected else
                                       "screen_exclusion" if row["eligibility_exclusions"] else
                                       "unselected_group_geometry_review" if key not in known_shape_groups else
                                       "unselected_metadata_eligible")
    if any(grouped[gauge] in protected for gauge in PILOT_GAUGES | selected):
        raise ValueError("An inspected or proposed development group entered the protected pool.")
    for label, minimum in protected_minima.items():
        count = sum(any(rows[g]["stratum"] == label for g in info["metadata_eligible_members"]) for info in protected.values())
        if count < minimum:
            raise ValueError(f"The protected pool fell below the predeclared representation safeguard: {label}.")
    rainfall, cache_count = rainfall_inventory(pardig, list(spatial.values()), prior)
    trial_set = set(trial_gauges)
    trial_tiles = [{**item, "gauge_ids": sorted(trial_set.intersection(item["gauge_ids"]))}
                   for item in rainfall if trial_set.intersection(item["gauge_ids"])]
    new_keys = {key for gauge in additions for key in spatial[gauge]["rainfall_tile_keys"]}
    acquisition = {
        "development_gauges": sorted(selected), "additions": additions, "rainfall_objects": rainfall,
        "verified_precipitation_cache_count": cache_count, "time_cache": clock,
        "resource_estimates": estimates(rainfall, selected, spatial, camels_budget(additions, index, known_members, index_proof["status"]),
                                        16, tile_passes=16 * len(new_keys)),
        "archive_body_bytes_authorized": 0, "archive_body_bytes_retrieved": 0,
    }
    trial = {
        "status": "proposal_only_awaiting_master_chat", "year_selection": "Leap day and a verified five-gauge coordinate reference exist in 2004.",
        "first_predictor_label": "2004-01-01", "last_predictor_label": "2004-12-31",
        "last_padded_coordinate_utc_inclusive": "2005-01-01T08:00:00+00:00",
        "last_within_trial_target_label": "2004-12-31", "gauges": trial_gauges,
        "strata_by_gauge": {gauge: rows[gauge]["stratum"] for gauge in trial_gauges},
        "expected_basin_days": 366 * len(trial_gauges), "theoretical_within_trial_pairs": 365 * len(trial_gauges),
        "rainfall_objects": trial_tiles,
        "resource_estimates": estimates(trial_tiles, trial_gauges, spatial,
                                        camels_budget(trial_gauges, index, known_members, index_proof["status"]), 1),
        "cold_benchmark": ["Verify HEAD and plan cap before transfer", "Measure archive range bytes, wall time, peak RSS, scratch and output bytes"],
        "warm_benchmark": ["Use verified cache with zero archive bytes", "Check exact CSV and shard digests", "Interrupt and resume after a completed shard"],
        "scientific_checks": ["Confirm per-site fixed standard offset from verified metadata", "Confirm geometry, rainfall units and exact 15-minute sequence",
                              "Check spatial support, leap day, retained variants, Daymet match and exact successor labels without bridging gaps"],
    }
    eligible_protected = {gauge for info in protected.values() for gauge in info["metadata_eligible_members"]}
    rep = {"all_671": representation(rows, sorted(rows)), "development": representation(rows, sorted(selected)),
           "protected_metadata_candidates": representation(rows, sorted(eligible_protected)),
           "trial": representation(rows, trial_gauges)}
    summary = {"operation": STEM, "schema_version": 1, "status": "computed_with_pending_metadata",
               "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING", "archive_body_bytes_authorized": 0,
               "archive_body_bytes_retrieved": 0, "catalog_gauges": len(rows), "proposed_development_gauges": len(selected),
               "proposed_additions": len(additions), "proposed_trial_gauges": trial_gauges, "group_count": len(groups),
               "protected_group_count": len(protected), "protected_candidate_gauges": len(eligible_protected),
               "largest_group_sizes": sorted((len(members) for members in groups.values()), reverse=True)[:10],
               "verified_positive_network_pairs": sum(bool(item["network_directions"]) for item in pair_rows),
               "geometry_pair_count": sum(item["intersection_km2"] > 0 for item in pair_rows),
               "geometrically_nested_pairs": sum(item["geometric_nesting"] for item in pair_rows),
               "network_query_statuses": dict(Counter(item["status"] for item in network["probed"].values())),
               "metadata_response_bytes_nldi": sum(item["metadata_response_bytes"] for item in network["probed"].values()),
               "camels_index": index_proof, "accepted_dataset_digests": frozen, "metadata_sha256": sources,
               "time_cache": clock, "representation_counts": {group: {key: val["count"] for key, val in values.items()}
                                                               for group, values in rep.items()},
               "screen_exclusion_counts": dict(Counter(reason for row in rows.values() for reason in row["eligibility_exclusions"])),
               "rainfall": acquisition["resource_estimates"]["rainfall"],
               "trial_rainfall": trial["resource_estimates"]["rainfall"],
               "trial_combined_proposed_cap_bytes": trial["resource_estimates"]["proposed_combined_archive_body_cap_bytes"]}
    if (index and not summary["rainfall"]["unresolved_provider_keys"] and len(selected) == 30
            and all(row["status"] == "queried" for row in network["probed"].values())
            and not network["unattempted_due_to_service_probe"]):
        summary["status"] = "completed_metadata_screen"
    files = {
        "development_manifest": {"seed": SEED, "rank_fields": list(RANK_FIELDS), "target_per_stratum": 6,
                                 "protected_group_minima": protected_minima, "proposed": proposed,
                                 "camels_index_status": index_proof["status"], "stage04_split_frozen": False},
        "connectivity": {"material_overlap_threshold": MATERIAL_OVERLAP, "geometric_nesting_threshold": NESTING_OVERLAP,
                         "groups": group_report, "edges_and_positive_intersections": pair_rows,
                         "group_size_counts_at_overlap_threshold": overlap_sensitivity, "network": network},
        "protected_groups": {"status": "protected_pool_proposal_stage04_pending", "groups": protected,
                             "grouping_excluded_from_test": sorted(used), "uninspected_groups_held_for_review":
                             [key for key, value in group_report.items() if value["status"] == "uninspected_metadata_review"]},
        "representation": rep, "grid_coverage": spatial, "acquisition": acquisition, "trial_proposal": trial,
    }
    summary["outputs"] = {}
    for suffix, obj in files.items():
        path = tables / f"{STEM}_{suffix}.json"
        write_report(path, obj)
        summary["outputs"][str(path.relative_to(project))] = sha256(path.read_bytes())
    path = tables / f"{STEM}_candidates.csv"
    data = csv_inventory([rows[gauge] for gauge in sorted(rows)])
    write_atomic(path, data)
    read_verified(path, sha256(data))
    summary["outputs"][str(path.relative_to(project))] = sha256(data)
    for name, digest in frozen.items():
        read_verified(project / name, digest)
    summary["wall_seconds"] = round(perf_counter() - started, 3)
    summary["peak_rss_bytes"] = process_peak_rss_bytes()
    output = tables / f"{STEM}.json"
    write_report(output, summary)
    print(f"Saved {output}", flush=True)
    fields = ("status", "catalog_gauges", "proposed_development_gauges", "proposed_additions", "proposed_trial_gauges",
              "group_count", "protected_group_count", "largest_group_sizes", "network_query_statuses", "camels_index",
              "representation_counts", "rainfall", "trial_rainfall", "trial_combined_proposed_cap_bytes",
              "archive_body_bytes_retrieved", "wall_seconds", "peak_rss_bytes")
    print(json.dumps({field: summary[field] for field in fields}, indent=2), flush=True)
    return summary


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained-zip-tail", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    run(root, retained_zip_tail=args.retained_zip_tail.read_bytes() if args.retained_zip_tail else None)
