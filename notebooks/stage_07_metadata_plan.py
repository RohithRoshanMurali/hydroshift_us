"""Prepare private Stage 07 cohort and source manifests using metadata only."""

import argparse
import base64
import binascii
import json
import re
import struct
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from hashlib import sha256
from math import floor, fsum, isfinite
from statistics import median
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from stage_07_evidence_audit import (
    DEV_CACHE, DEV_CACHE_SHA, ROOT, SCREEN, TABLES, WORK, check_population, checked, digest, local_path,
    read_json, require, write_json,
)
from src.data.catchment_screen import FIELDS, RANK_FIELDS, STRATA

SEED = 20261210
SIZES = (15, 25, 35)
PROPOSED = 25
TARGET_FIRST = date(1999, 4, 1)
TARGET_LAST = date(2014, 12, 31)
TARGET_DAYS = (TARGET_LAST - TARGET_FIRST).days + 1
WEATHER_DAYS = TARGET_DAYS + 89
SHAPE = "HCDN_nhru_final_671"
STORE = "https://storage.googleapis.com/pardig_1/LR/zarr_rechunked_as_timeseries/1999_to_2023/predictions.zarr"
INDEX_DIR = "data/interim/stage_03_camels_full_archive_attempt_2"
COORDS = f"{TABLES}/stage_03_full_period_1999_2014_coordinate_inventory.json"
COORDINATE_REPORT = f"{TABLES}/stage_03_full_period_1999_2014.json"
COORDINATE_REPORT_SHA = "9d6f4be63767b80e15305325bc12aac41c0e8f0243725d1a25d1a919e266abb7"
FORCING = re.compile(r"basin_dataset_public_v1p2/basin_mean_forcing/daymet/(\d{2})/(\d{8})_lump_cida_forcing_leap\.txt")
OUTCOME = re.compile(r"basin_dataset_public_v1p2/usgs_streamflow/(\d{2})/(\d{8})_streamflow_qc\.txt")
GEOMETRY_METADATA = ("camels_attributes_v2.0/camels_topo.txt", "camels_attributes_v2.0/camels_clim.txt",
                     "basin_set_full_res.zip")


def select(catalog, eligible):
    labels = (*RANK_FIELDS, "slope_mean")
    records = {gauge: dict(catalog[gauge]) for gauge in sorted(eligible)}
    rank = defaultdict(dict)
    for field in labels:
        ordered = sorted((float(records[g][field]), g) for g in records)
        positions = defaultdict(list)
        for i, (value, _) in enumerate(ordered):
            positions[value].append(i)
        for value, gauge in ordered:
            rank[gauge][field] = fsum(positions[value]) / len(positions[value]) / (len(ordered) - 1)
    chosen, used = [], set()
    across_zones, stratum_zones = Counter(), Counter()
    for _ in range(max(SIZES) // len(STRATA)):
        for label in STRATA:
            options = [g for g, row in records.items() if row["stratum"] == label and row["group_id"] not in used]
            require(options, "A planned hydroclimatic quota is unsupported.")
            others = [g for g in chosen if records[g]["stratum"] == label]

            def score(gauge):
                zone = records[gauge]["geographic_zone"]
                distance = min((fsum((rank[gauge][f] - rank[h][f]) ** 2 for f in labels) for h in others), default=0)
                tie = sha256(f"{SEED}:{gauge}".encode()).hexdigest()
                return stratum_zones[label, zone], across_zones[zone], -round(distance, 12), tie, gauge

            gauge = min(options, key=score)
            row = records[gauge]
            row["selection_order"] = len(chosen) + 1
            chosen.append(gauge)
            used.add(row["group_id"])
            across_zones[row["geographic_zone"]] += 1
            stratum_zones[label, row["geographic_zone"]] += 1
    return [records[gauge] for gauge in chosen]


def bounds_for_members(archive_path, selected):
    """Read only native geometry index and bounds from the standalone shapefile ZIP."""
    with zipfile.ZipFile(local_path(archive_path)) as archive:
        dbf = archive.read(f"{SHAPE}.dbf")
        shx = archive.read(f"{SHAPE}.shx")
        shp = archive.read(f"{SHAPE}.shp")
    count, start, width = struct.unpack_from("<IHH", dbf, 4)
    require(count == 671 and dbf[32:43].rstrip(b"\0") == b"hru_id"
            and len(shx) == 100 + 8 * count, "Native geometry index schema differs.")
    results = {}
    for i in range(count):
        record = start + width * i
        gauge = dbf[record + 1:record + 1 + dbf[48]].decode("ascii").strip().zfill(8)
        if gauge not in selected:
            continue
        offset, length = struct.unpack_from(">ii", shx, 100 + 8 * i)
        ordinal, record_length, shape_type = struct.unpack_from(">ii", shp, offset * 2) + (
            struct.unpack_from("<i", shp, offset * 2 + 8)[0],)
        require(ordinal == i + 1 and record_length == length and shape_type in (5, 15, 25),
                "Native polygon metadata does not match the frozen index.")
        results[gauge] = struct.unpack_from("<4d", shp, offset * 2 + 12)
    require(results.keys() == selected, "Native polygon bounds are incomplete.")
    return results


def planning_envelope(bounds):
    """Estimate chunks using a padded bounding box. Exact weights require grid intersection."""
    west, south, east, north = bounds
    lat = range(floor((south + 90 + .05 - .01) * 2), floor((north + 90 + .05 + .01) * 2) + 1)
    lon = range(floor((west + 360 + .05 - .01) * 2), floor((east + 360 + .05 + .01) * 2) + 1)
    return sorted(f"precipitation/c/0/{y}/{x}" for y in lat for x in lon)


def camels_plan(camels, chosen, pins):
    verification = read_json(f"{INDEX_DIR}/verification.json")
    expected_index = "466f8aa84863a785984b78dd4e6a3e27f95bfc59c754b86fc705b17c82386869"
    expected_archive = "bb90fca29a5bab8f0b300787a5ab5a669a366f40ba95b6877b631a81133f7e5d"
    require(verification["index_artifacts"]["complete_index.json"]["sha256"] == expected_index
            and verification["archive_hashes"]["sha256"] == expected_archive
            and verification["archive_member_contents_opened"] == 0, "CAMELS source identity differs.")
    checked(pins, f"{INDEX_DIR}/complete_index.json", expected_index)
    archive = f"{camels}/basin_timeseries_v1p2_metForcing_obsFlow.zip"
    require(archive == verification["archive_path"]
            and local_path(archive).stat().st_size == verification["archive_hashes"]["bytes"],
            "Local CAMELS archive size differs from the verified receipt.")
    members = defaultdict(list)
    for entry in read_json(f"{INDEX_DIR}/complete_index.json"):
        path = entry["member"]
        for role, pattern in (("predictor", FORCING), ("outcome", OUTCOME)):
            if (match := pattern.fullmatch(path)) and match[2] in chosen:
                require(not entry["is_directory"] and entry["compression_method"] == 8
                        and entry["compressed_data_end_exclusive"] <= verification["central_directory_start"]
                        and entry["compressed_data_end_exclusive"] - entry["compressed_data_offset"]
                        == entry["compressed_bytes"], "Unexpected local archive member declarations.")
                members[match[2], role].append({"huc02": match[1], **entry})
    results = {}
    for gauge in sorted(chosen):
        predictor, outcome = members[gauge, "predictor"], members[gauge, "outcome"]
        require(len(predictor) == len(outcome) == 1 and predictor[0]["huc02"] == outcome[0]["huc02"],
                "A selected gauge has unresolved archive routing. No substitution was made.")
        results[gauge] = {"daymet": predictor[0], "discharge_sealed": outcome[0]}
    return {"archive": archive, "archive_identity_from_verified_receipt": verification["archive_hashes"],
            "archive_member_payloads_opened": 0, "members": results, "additional_external_camels_bytes": 0}


def cache_inventory(pardig, pins):
    checked(pins, COORDINATE_REPORT, COORDINATE_REPORT_SHA)
    previous = read_json(COORDINATE_REPORT)
    checked(pins, COORDS, previous["storage"]["outputs"][COORDS]["sha256"])
    coordinates = read_json(COORDS)["coordinate_objects"]
    require([r["key"] for r in coordinates] == [f"time/c/{i}" for i in range(11)]
            and previous["coordinate_validation"]["verified_frames"] == 561057, "Coordinate inventory differs.")
    for row in coordinates:
        checked(pins, f"{pardig}/{row['local_path']}", row["sha256"])
        require(local_path(f"{pardig}/{row['local_path']}").stat().st_size == row["size_bytes"],
                "Cached coordinate object size differs.")
    checked(pins, DEV_CACHE, DEV_CACHE_SHA)
    archived_tiles = read_json(DEV_CACHE)["tiles"]
    checks = ("key", "url", "generation", "size_bytes", "local_path", "sha256", "md5_base64", "crc32c_base64")
    require(len(archived_tiles) == 82, "Unexpected verified development rainfall cache inventory size.")
    tiles = {}
    for key, row in archived_tiles.items():
        require(re.fullmatch(r"precipitation/c/0/\d+/\d+", key) and row["key"] == key
                and row["url"] == f"{STORE}/{key}" and row["generation"].isdigit(), "Cached tile identity differs.")
        record = {field: row.get(field) for field in checks}
        if local_path(f"{pardig}/{row['local_path']}").is_file():
            checked(pins, f"{pardig}/{row['local_path']}", row["sha256"])
            require(local_path(f"{pardig}/{row['local_path']}").stat().st_size == row["size_bytes"],
                    "Cached rainfall object size differs.")
            tiles[key] = record
    return coordinates, tiles


def representation(records):
    return {"strata": dict(Counter(r["stratum"] for r in records)),
            "zones": dict(Counter(r["geographic_zone"] for r in records)),
            "area_elevation_slope_ranges": {
                key: [min(values), round(median(values), 3), max(values)]
                for key in ("area_geospa_fabric", "elev_mean", "slope_mean")
                if (values := [float(r[key]) for r in records])},
            "fabric_vs_gages2_over_10pct": sum(abs(float(r["area_geospa_fabric"]) - float(r["area_gages2"]))
                                             > .10 * float(r["area_gages2"]) for r in records)}


def resources(selected, tile_sets, cache, camels):
    keys = set().union(*(set(tile_sets[r["gauge_id"]]) for r in selected))
    weather_days = WEATHER_DAYS * len(selected)
    target_days = TARGET_DAYS * len(selected)
    sizes = [cache[k]["size_bytes"] for k in keys & cache.keys()]
    camels_bytes = {role: sum(camels[r["gauge_id"]][role]["member_bytes"] for r in selected)
                    for role in ("daymet", "discharge_sealed")}
    return {"groups": len(selected), "maximum_nominal_prediction_keys": target_days,
            "weather_basin_days": weather_days, "unique_tiles": len(keys), "cached_tiles": len(sizes),
            "cached_bytes": sum(sizes), "uncached_tiles": len(keys) - len(sizes),
            "uncached_compressed_bytes_at_development_cache_median_estimate":
                round((len(keys) - len(sizes)) * median([r["size_bytes"] for r in cache.values()])),
            "incremental_local_camels_full_member_bytes": camels_bytes,
            "decode_passes_if_annual_by_tile": len(keys) * 16,
            "decode_traffic_if_annual_by_tile_bytes": len(keys) * 16 * 87_657_600,
            "estimated_warm_rain_processing_seconds": round(len(keys) * 16 * 81.761 / 154, 1),
            "proposed_working_disk_reserve_bytes": 8_000_000_000}


def build_local():
    # Path values are scalar workspace-relative entries in the existing project YAML.
    paths = dict(re.findall(r"^  (camels_raw|pardig_raw): (\S+)$", (ROOT / "configs/project.yaml").read_text(), re.M))
    require(paths.keys() == {"camels_raw", "pardig_raw"}, "Project source paths are unresolved.")
    camels, pardig = paths["camels_raw"], paths["pardig_raw"]
    audit = read_json(f"{WORK}/evidence_audit.json")
    require(audit["status"] == "passed" and not any(audit["scope"].values()), "Local evidence audit is required.")
    metadata_pins = {}
    for name, expected in read_json(f"{SCREEN}.json")["outputs"].items():
        checked(metadata_pins, name, expected)
        require(audit["development"]["files"][name] == expected, "The Stage 07 metadata evidence linkage differs.")
    pins = read_json(f"{SCREEN}.json")["metadata_sha256"]
    for relative in GEOMETRY_METADATA:
        checked(metadata_pins, f"{camels}/{relative}", pins[relative])
    catalog, eligible, _ = check_population()
    selected = select(catalog, eligible)
    topo_path = local_path(f"{camels}/camels_attributes_v2.0/camels_topo.txt")
    from csv import DictReader
    with topo_path.open() as stream:
        topo = {row["gauge_id"]: row for row in DictReader(stream, delimiter=";")}
    chosen = {row["gauge_id"] for row in selected}
    bounds = bounds_for_members(f"{camels}/basin_set_full_res.zip", chosen)
    members = camels_plan(camels, chosen, metadata_pins)
    coords, cache = cache_inventory(pardig, metadata_pins)
    candidates = {}
    for row in selected:
        gauge = row["gauge_id"]
        require(all(isfinite(float(row[k])) for k in FIELDS) and
                all(float(row[k]) == float(topo[gauge][k]) for k in ("elev_mean", "slope_mean")),
                "Selected gauge has invalid or mismatched source statics.")
        candidates[gauge] = planning_envelope(bounds[gauge])
    alternatives = [{"size": n, **representation(selected[:n]),
                     "bounding_box_planning": resources(selected[:n], candidates, cache, members["members"])} for n in SIZES]
    public_summary = {"status": "proposed_metadata_quotas_pending_exact_grid_and_provider_metadata",
                      "seed": SEED, "size_proposed": PROPOSED, "pool": representation([catalog[g] for g in sorted(eligible)]),
                      "alternatives": alternatives, "cached_verified_rainfall_objects": len(cache),
                      "cached_time_objects": len(coords), "new_time_objects_required": 0,
                      "target_label_bounds": [TARGET_FIRST.isoformat(), TARGET_LAST.isoformat()],
                      "weather_label_bounds": ["1999-01-01", "2014-12-30"],
                      "authorized_new_archive_body_bytes": 0, "protected_time_series_members_opened": 0}
    manifest = {"proposed": selected[:PROPOSED], "larger_alternative": selected[PROPOSED:],
                "smaller_alternative_is_first_n": min(SIZES), "cohort_is_frozen": False,
                "native_bounds_wsen": bounds, "bounding_box_candidate_tile_keys": candidates,
                "files_sha256": metadata_pins, "summary": public_summary}
    sources = {"status": "proposal_only", "camels": members, "pardig_store": STORE,
               "primary_member_gauges": [row["gauge_id"] for row in selected[:PROPOSED]],
               "verified_cache_reference": DEV_CACHE, "cached_time_objects": coords,
               "new_rainfall_catalog": None, "proposed_future_hard_byte_cap": None,
               "authorized_current_archive_body_bytes": 0}
    return manifest, sources, cache, camels, pardig


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def provider_checksums(headers):
    """Read both GCS checksums, including when they arrive as separate headers."""
    candidates = defaultdict(set)
    for line in headers.get_all("x-goog-hash", []):
        for field in line.split(","):
            name, separator, value = field.strip().partition("=")
            if separator and name in ("md5", "crc32c"):
                candidates[name].add(value)
    checksums = {}
    for name, length in (("md5", 16), ("crc32c", 4)):
        if len(candidates[name]) == 1:
            value = next(iter(candidates[name]))
            try:
                if len(base64.b64decode(value, validate=True)) == length:
                    checksums[name] = value
            except binascii.Error:
                continue
    return checksums


def head_tile(key):
    """Request object headers only. Never open a GET or read an object body."""
    require(re.fullmatch(r"precipitation/c/0/\d+/\d+", key), "Invalid rainfall metadata key.")
    url = f"{STORE}/{key}"
    requested_utc = datetime.now(timezone.utc).isoformat()
    try:
        request = Request(url, method="HEAD", headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"})
        with build_opener(RejectRedirect).open(request, timeout=15) as response:
            headers = response.headers
            length = headers.get("Content-Length", "")
            generation = headers.get("x-goog-generation", "")
            checksums = provider_checksums(headers)
            validations = {
                "http_status": response.status == 200,
                "object_url": response.geturl() == url,
                "compressed_length": length.isdecimal() and int(length) > 0,
                "generation": generation.isdecimal() and int(generation) > 0,
                "content_encoding": headers.get("Content-Encoding", "identity").lower() == "identity",
                "md5": "md5" in checksums,
                "crc32c": "crc32c" in checksums,
            }
            failed = [field for field, ok in validations.items() if not ok]
            if not failed:
                return {"key": key, "status": "provider_verified_head", "url": url, "requested_utc": requested_utc,
                        "generation": generation, "size_bytes": int(length), "md5_base64": checksums["md5"],
                        "crc32c_base64": checksums["crc32c"]}
            reason = "incomplete_provider_identity_or_framing"
            return {"key": key, "status": "unresolved", "url": url, "requested_utc": requested_utc,
                    "reason": reason, "failed_checks": failed}
    except (URLError, OSError, ValueError) as error:
        reason = getattr(error, "code", type(error).__name__)
    return {"key": key, "status": "unresolved", "url": url, "requested_utc": requested_utc, "reason": reason}


def exact_geometry(camels, manifest):
    import geopandas as gpd
    from shapely.geometry import Point
    from colab_stage_03_catchment_screen import spatial_record

    selection = {row["gauge_id"]: row for row in manifest["proposed"] + manifest["larger_alternative"]}
    archive = local_path(f"{camels}/basin_set_full_res.zip")
    frame = gpd.read_file(f"zip://{archive}!{SHAPE}.shp", columns=["hru_id"])
    require(frame.crs.to_epsg() == 4269 and len(frame) == 671, "Native geometry source schema differs.")
    frame.index = [str(int(gauge)).zfill(8) for gauge in frame.hru_id]
    native = frame.loc[list(selection)].geometry
    require(frame.index.is_unique and native.notna().all() and (~native.is_empty).all() and native.is_valid.all()
            and native.geom_type.isin(["Polygon", "MultiPolygon"]).all(), "A proposed native polygon failed validation.")
    projected = native.to_crs("EPSG:5070")
    outlets = gpd.GeoSeries({g: Point(float(r["gauge_lon"]), float(r["gauge_lat"])) for g, r in selection.items()},
                           crs="EPSG:4326").to_crs("EPSG:5070")
    result = {}
    for gauge, row in selection.items():
        polygon = projected[gauge]
        require(polygon.is_valid and not polygon.is_empty and polygon.area > 0,
                "A proposed projected polygon failed validation.")
        try:
            record = spatial_record({"gauge_id": gauge, **{key: float(row[key]) for key in FIELDS}}, polygon, {})
        except ValueError:
            raise ValueError("Exact grid coverage failed for a proposed polygon. No substitution was made.") from None
        require(abs(record["polygon_area_km2"] - float(row["fullres_polygon_area_km2"]))
                <= max(.000001, 0.000001 * record["polygon_area_km2"]), "Frozen area could not be reproduced.")
        record["outlet_distance_to_polygon_m"] = polygon.distance(outlets[gauge])
        record["outlet_outside_native_polygon"] = not polygon.covers(outlets[gauge])
        record["fabric_vs_gages2_over_10pct"] = (abs(float(row["area_geospa_fabric"]) - float(row["area_gages2"]))
                                                 > .10 * float(row["area_gages2"]))
        result[gauge] = record
    return result


def build_exact(manifest, sources, cache, camels, *, recheck_provider=False):
    geometry = exact_geometry(camels, manifest)
    require(geometry == exact_geometry(camels, manifest), "Exact geometry metadata replay differed.")
    tile_sets = {g: row["rainfall_tile_keys"] for g, row in geometry.items()}
    listed = set().union(*(set(keys) for keys in tile_sets.values()))
    uncached = sorted(listed - cache.keys())
    initial_head = f"{WORK}/provider_head_receipt.json"
    initial_proposal = f"{WORK}/exact_acquisition_proposal.json"
    if recheck_provider:
        original_proposal = read_json(initial_proposal)
        require(original_proposal["geometry"] == geometry
                and original_proposal["cohort_sha256"] == digest(f"{WORK}/protected_cohort_proposal.json")
                and original_proposal["provider_head_receipt_sha256"] == digest(initial_head),
                "The HEAD recheck must reproduce the initial geometry and receipt links.")
    head_path = f"{WORK}/provider_head_recheck.json" if recheck_provider else initial_head
    if local_path(head_path).exists():
        head = read_json(head_path)
        require(set(head["objects"]) == set(uncached), "Existing HEAD receipt differs from the exact tile plan.")
    else:
        prior = {}
        if recheck_provider:
            original = read_json(initial_head)
            require(set(original["objects"]) == set(uncached) and original["object_body_bytes_retrieved"] == 0,
                    "The initial HEAD receipt differs from the exact tile plan.")
            prior = {key: row for key, row in original["objects"].items() if row["status"] == "provider_verified_head"}
        with ThreadPoolExecutor(max_workers=4) as pool:
            objects = {**prior, **{row["key"]: row for row in pool.map(head_tile, sorted(set(uncached) - prior.keys()))}}
        head = {"objects": objects, "object_body_bytes_retrieved": 0}
        if recheck_provider:
            head["initial_provider_head_receipt_sha256"] = digest(initial_head)
        write_json(head_path, head)
    if recheck_provider:
        require(head["initial_provider_head_receipt_sha256"] == digest(initial_head),
                "The HEAD recheck references a different initial receipt.")
    selected = manifest["proposed"]
    selected_keys = set().union(*(set(tile_sets[r["gauge_id"]]) for r in selected))
    objects = {key: {"status": "sha256_verified_cached", **cache[key]} if key in cache else head["objects"][key]
               for key in sorted(listed)}
    size_comparison = {}
    for n in SIZES:
        alternative = (selected + manifest["larger_alternative"])[:n]
        keys = set().union(*(set(tile_sets[r["gauge_id"]]) for r in alternative))
        pending = [objects[key] for key in keys if objects[key]["status"] == "unresolved"]
        size_comparison[n] = {**resources(alternative, tile_sets, cache, sources["camels"]["members"]),
                              "unresolved_provider_objects": len(pending),
                              "proposed_future_hard_byte_cap":
                                  None if pending else sum(objects[k]["size_bytes"] for k in keys - cache.keys())}
    cap = size_comparison[PROPOSED]["proposed_future_hard_byte_cap"]
    final = {**sources, "status": "metadata_verified" if cap is not None else "blocked_provider_metadata",
             "proposed_future_hard_byte_cap": cap, "new_rainfall_catalog": objects, "geometry": geometry,
             "primary_cohort_object_keys": sorted(selected_keys), "size_comparison": size_comparison,
             "cohort_sha256": digest(f"{WORK}/protected_cohort_proposal.json"),
             "provider_head_receipt_sha256": digest(head_path), "new_archive_body_bytes_retrieved": 0}
    receipt = f"{WORK}/exact_acquisition_recheck.json" if recheck_provider else initial_proposal
    unresolved_checks = Counter(str(row.get("failed_checks", row.get("reason")))
                                for row in head["objects"].values() if row["status"] == "unresolved")
    return {"status": final["status"], "receipt": receipt, "sha256": write_json(receipt, final),
            "size_comparison": size_comparison, "unresolved_head_checks": dict(unresolved_checks),
            "authorized_archive_body_bytes": 0,
            "protected_time_series_members_opened": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exact-colab", action="store_true", help="Check exact geometry and provider HEAD metadata only")
    parser.add_argument("--recheck-provider-head", action="store_true", help="Recheck unresolved HEAD metadata in a separate receipt")
    args = parser.parse_args()
    if args.recheck_provider_head and not args.exact_colab:
        parser.error("--recheck-provider-head requires --exact-colab")
    cohort, source, cache, camels, _ = build_local()
    cohort_path = f"{WORK}/protected_cohort_proposal.json"
    source_path = f"{WORK}/acquisition_planning.json"
    outputs = {cohort_path: write_json(cohort_path, cohort), source_path: write_json(source_path, source)}
    if args.exact_colab:
        result = build_exact(cohort, source, cache, camels, recheck_provider=args.recheck_provider_head)
    else:
        result = cohort["summary"]
    print(json.dumps({**result, "local_receipts": outputs}, indent=2))
