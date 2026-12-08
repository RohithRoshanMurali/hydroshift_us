"""Compare frozen CAMELS footprints with one bounded NLDI basin request per gauge."""

import json
import math
import re
from collections import Counter
from pathlib import Path

from colab_pardig_pilot_extract import PILOT_GAUGES, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_camels_full_archive import archive_response, utc_now
from colab_stage_03_camels_geometry_validation import (
    CONFIG, NATIVE_AUDIT, NATIVE_AUDIT_SHA, PILOT_PLAN, PILOT_PLAN_SHA, area_band,
    graph, graph_changes, grid, iou, output_parts, relative_area, repair, sha, valid_polygon, weight_delta,
)
from colab_stage_03_camels_index import SCREEN, approved_inputs

STEM = "stage_03_nldi_geometry_comparison"
EXPECTED_COHORTS = {"invalid_native": 163, "held_valid": 18, "development_control": 5}
MAX_REQUESTS = 186
MAX_BODY = 2_097_152
TOTAL_CAP = 390_070_272
DIAGNOSTIC_SHA = "f1fcf8568c8bbf4c1b88b8aff75bea56a017c7071470480d81a341b883bbb9ad"
SYNTHETIC_SHA = "f8cb291a57c72dd210cbdc57006f0400e29456fb8debac5e7529b017b59ccb84"
FROZEN_SHA = "9fad926901f0f91b2d7c46732b2a5b252b54cef86d69199f6cb9d98dc0b262aa"
SOURCE = "https://api.water.usgs.gov/nldi/linked-data/nwissite/"
SOURCE_DOC = "https://api.water.usgs.gov/docs/nldi/basin/"
FABRIC_DOC = "https://water.usgs.gov/catalog/datasets/efb748cd-03fe-4f50-84e0-10824663d28d/"
ENDPOINT_PARAMETERS = "?f=json&simplified=false&splitCatchment=true"


def basin_url(gauge):
    if not isinstance(gauge, str) or not re.fullmatch(r"[0-9]{8}", gauge):
        raise ValueError("Expected an eight-digit USGS gauge ID.")
    return f"{SOURCE}USGS-{gauge}/basin{ENDPOINT_PARAMETERS}"


def verified_manifest(project):
    screen, _, _, catalog, _ = approved_inputs(project)
    digest_paths = {
        NATIVE_AUDIT: NATIVE_AUDIT_SHA, PILOT_PLAN: PILOT_PLAN_SHA,
        "outputs/tables/stage_03_camels_geometry_validation/validation.json": DIAGNOSTIC_SHA,
        "outputs/tables/stage_03_camels_geometry_validation/synthetic_tests.json": SYNTHETIC_SHA,
        "outputs/tables/stage_03_camels_geometry_validation/frozen_inputs.json": FROZEN_SHA,
    }
    data = {Path(name).stem: json.loads(read_verified(project / name, digest)) for name, digest in digest_paths.items()}
    invalid = {item["gauge_id"] for item in data[Path(NATIVE_AUDIT).stem]["failures"]}
    valid = {gauge for gauge, row in catalog.items() if row["native_geometry_valid"] == "True"}
    held = {gauge for gauge in valid if catalog[gauge]["group_status"] == "uninspected_metadata_review"}
    pilot = {row["gauge_id"] for row in data[Path(PILOT_PLAN).stem]["basins"]}
    cohorts = {"invalid_native": invalid, "held_valid": held, "development_control": pilot}
    audit = data["validation"]
    if ({name: len(ids) for name, ids in cohorts.items()} != EXPECTED_COHORTS
            or len(invalid | held | pilot) != MAX_REQUESTS or pilot != PILOT_GAUGES or not pilot <= valid
            or invalid != catalog.keys() - valid or set(audit["catchments"]) != invalid | held
            or set(audit["five_pilot_preservation_controls"]) != pilot or MAX_REQUESTS * MAX_BODY != TOTAL_CAP):
        raise ValueError("The deduplicated gauge manifest differs from the authorized cohorts.")
    protected = set(json.loads(read_verified(project / f"{SCREEN}_protected_groups.json",
                                             screen["outputs"][f"{SCREEN}_protected_groups.json"]))["groups"])
    for name, ids in cohorts.items():
        if any(catalog[gauge]["group_id"] in protected for gauge in ids):
            raise ValueError(f"The authorized {name} cohort overlaps protected groups.")
    manifest = sorted([
        {"gauge_id": gauge, "cohort": name, "url": basin_url(gauge), "stratum": catalog[gauge]["stratum"],
         "geographic_zone": catalog[gauge]["geographic_zone"], "group_id": catalog[gauge]["group_id"],
         "drainage_area_band": area_band(float(catalog[gauge]["area_geospa_fabric"]))}
        for name, ids in cohorts.items() for gauge in ids
    ], key=lambda item: item["gauge_id"])
    return screen, catalog, manifest, data


def read_bounded_body(response, receipt):
    """Enforce the body cap without an over-limit probe read."""
    raw_length = response.headers.get("Content-Length")
    if raw_length is not None and not re.fullmatch(r"[0-9]+", raw_length.strip()):
        raise ValueError("invalid_content_length")
    expected = int(raw_length) if raw_length is not None else None
    if expected is not None and expected > MAX_BODY:
        raise ValueError("declared_body_exceeds_per_request_cap")
    output = bytearray()
    while len(output) < MAX_BODY and (expected is None or len(output) < expected):
        remaining = (MAX_BODY if expected is None else expected) - len(output)
        block = response.raw.read(min(65536, remaining), decode_content=False)
        if not block:
            if expected is not None:
                raise ValueError("response_body_truncated")
            return bytes(output)
        if len(block) > remaining:
            raise ValueError("response_reader_exceeded_requested_bytes")
        output.extend(block)
        receipt["observed_body_bytes"] = len(output)
    if expected is None:
        raise ValueError("unknown_length_reached_cap_before_eof")
    return bytes(output)


def fetch_basin(session, item, receipt):
    with archive_response(session, basin_url(item["gauge_id"]),
                          {"Accept": "application/geo+json, application/json", "Accept-Encoding": "identity"}) as response:
        receipt.update(http_status=response.status_code, retrieved_at_utc=utc_now(),
                       response_headers={name: response.headers[name] for name in (
                           "Content-Type", "Content-Length", "Content-Encoding", "Content-Range", "Location",
                           "ETag", "Last-Modified", "Date", "Retry-After",
                       ) if name in response.headers})
        if getattr(response, "url", None) != item["url"] or "Location" in response.headers:
            raise ValueError("unexpected_serving_url_or_redirect")
        if response.status_code in (404, 410, 429, 500, 502, 503, 504):
            receipt.update(status="unavailable", reason=f"http_{response.status_code}")
            return None
        if response.status_code != 200 or "Content-Range" in response.headers:
            raise ValueError(f"unexpected_http_{response.status_code}")
        media = {part.split(";", 1)[0].strip().lower()
                 for part in response.headers.get("Content-Type", "").split(",")}
        if len(media) != 1 or not media <= {"application/json", "application/geo+json"}:
            raise ValueError("expected_geojson_media_type")
        if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
            raise ValueError("expected_identity_content_encoding")
        return read_bounded_body(response, receipt)


def collect(project, manifest, directory):
    import requests
    from urllib3.exceptions import HTTPError

    ledger_path = directory / "transfer_ledger.json"
    digest = sha(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    ledger = (json.loads(ledger_path.read_bytes()) if ledger_path.exists() else
              {"manifest_sha256": digest, "request_cap": MAX_REQUESTS, "response_cap": MAX_BODY,
               "cumulative_body_cap": TOTAL_CAP, "requests": {}})
    if (ledger["manifest_sha256"], ledger["request_cap"], ledger["response_cap"], ledger["cumulative_body_cap"]) != (
        digest, MAX_REQUESTS, MAX_BODY, TOTAL_CAP
    ):
        raise ValueError("NLDI transfer ledger differs from the approved manifest or caps.")
    requests_before = len(ledger["requests"])
    receipts, payloads = {}, {}
    attempts = ledger["requests"]
    if (not attempts.keys() <= {item["gauge_id"] for item in manifest}
            or any(record.get("reserved_body_bytes") != MAX_BODY or
                   not 0 <= record.get("observed_body_bytes", -1) <= MAX_BODY
                   for record in attempts.values())):
        raise ValueError("NLDI transfer ledger contains an unauthorized request or byte count.")
    with requests.Session() as session:
        for item in manifest:
            gauge = item["gauge_id"]
            if gauge in attempts:
                receipt = attempts[gauge]
                if receipt["url"] != item["url"] or receipt["gauge_id"] != gauge:
                    raise ValueError("An NLDI receipt is tied to a different gauge or endpoint.")
                if receipt["status"] == "downloaded":
                    expected_path = directory / "basins" / f"{gauge}.geojson"
                    try:
                        if receipt["cache_path"] != str(expected_path.relative_to(project)):
                            raise ValueError("The cached response path changed.")
                        payload = read_verified(expected_path, receipt["body_sha256"])
                        if len(payload) != receipt["observed_body_bytes"]:
                            raise ValueError("The cached NLDI response length changed.")
                        payloads[gauge] = payload
                    except (OSError, KeyError, ValueError) as error:
                        receipt = {**receipt, "status": "failed", "reason": f"cache_verification: {error}"}
                receipts[gauge] = {**receipt, "reused_cache": gauge in payloads}
                continue
            if len(attempts) >= MAX_REQUESTS or (len(attempts) + 1) * MAX_BODY > TOTAL_CAP:
                raise RuntimeError("NLDI request or conservative byte reservation cap is exhausted.")
            receipt = {"gauge_id": gauge, "url": item["url"], "status": "reserved", "reserved_at_utc": utc_now(),
                       "reserved_body_bytes": MAX_BODY, "observed_body_bytes": 0,
                       "delineation": "NHDPlusV2 upstream catchments with requested outlet split",
                       "delineation_documentation": SOURCE_DOC}
            attempts[gauge] = receipt
            write_report(ledger_path, ledger)
            try:
                body = fetch_basin(session, item, receipt)
                if body is not None:
                    cache = directory / "basins" / f"{gauge}.geojson"
                    write_atomic(cache, body)
                    receipt.update(status="downloaded", body_sha256=sha(body),
                                   cache_path=str(cache.relative_to(project)))
                    payloads[gauge] = body
            except (ValueError, OSError, HTTPError) as error:
                receipt.update(status="failed", reason=str(error))
            finally:
                write_report(ledger_path, ledger)
            receipts[gauge] = {**receipt, "reused_cache": False}
            if len(attempts) % 20 == 0:
                print(f"NLDI requests reserved: {len(attempts)} / {MAX_REQUESTS}", flush=True)
    return receipts, payloads, {
        "fresh_requests": len(attempts) - requests_before,
        "total_requests_reserved": len(attempts),
        "geometry_bodies_reused": sum(row["reused_cache"] for row in receipts.values()),
        "geometry_body_bytes_observed_total": sum(row["observed_body_bytes"] for row in attempts.values()),
        "geometry_byte_cap_reserved_total": len(attempts) * MAX_BODY,
    }


def basin_feature(data):
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise ValueError("expected_nldi_feature_collection")
    features = data.get("features")
    if not isinstance(features, list) or len(features) != 1:
        raise ValueError("expected_one_nldi_basin_feature")
    feature = features[0]
    if not isinstance(feature, dict) or feature.get("type") != "Feature" or not isinstance(feature.get("geometry"), dict):
        raise ValueError("missing_nldi_basin_feature")
    if (data.get("crs") is not None or feature.get("crs") is not None):
        raise ValueError("unexpected_explicit_nldi_geojson_crs")
    properties = feature.get("properties") or {}
    if not isinstance(properties, dict):
        raise ValueError("malformed_nldi_basin_properties")
    return feature["geometry"], properties


def basin_identity(gauge, properties):
    explicit = {}
    for key in ("identifier", "gage_id", "gauge_id", "site_no", "station_id"):
        value = properties.get(key)
        if value is not None:
            matched = re.fullmatch(r"(?:USGS[-:]?)?([0-9]{8})", str(value), flags=re.IGNORECASE)
            explicit[key] = matched.group(1) if matched else str(value)
    reach = {key: properties[key] for key in ("comid", "nhdplus_comid", "reachcode", "measure", "outletReach")
             if isinstance(properties.get(key), (int, float, str))}
    if any(value != gauge for value in explicit.values()):
        identity = "response_gauge_conflicts_with_request"
    elif explicit:
        identity = "matching_response_gauge_field_and_official_url"
    else:
        identity = "official_gauge_specific_url_only"
    return {"gauge_identity": identity, "explicit_gauge_fields": explicit, "reported_reach_fields": reach,
            "outlet_reach_independently_verified": False,
            "outlet_reach_reason": "No verified same-gauge crosswalk between the CAMELS outlet and NLDI flowline."}


def compare_one(item, payload, base, outlet, config, diagnostic, synthetic):
    from geopandas import GeoSeries
    from shapely.geometry import shape

    geometry, properties = basin_feature(json.loads(payload))
    identity = basin_identity(item["gauge_id"], properties)
    if identity["gauge_identity"] == "response_gauge_conflicts_with_request":
        return {**identity, "classification": "conflicting", "reason": "explicit_gauge_identifier_mismatch"}, None
    reference = shape(geometry)
    if not valid_polygon(reference):
        raise ValueError("NLDI polygon is empty, invalid, nonpolygonal or has nonpositive area")
    west, south, east, north = reference.bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("NLDI basin coordinates are outside GeoJSON geographic bounds")
    projected = GeoSeries([reference], crs="EPSG:4326").to_crs(config["area_crs"]).iloc[0]
    if not valid_polygon(projected):
        raise ValueError("Projected NLDI basin failed validity")
    reference_grid, candidate_grid = grid(projected, config), grid(base, config)
    parts, _ = output_parts(projected)
    candidate_parts, _ = output_parts(base)
    delta = weight_delta(candidate_grid["weights"], reference_grid["weights"])
    difference = relative_area(base.area, projected.area)
    overlap = iou(base, projected)
    candidate_distance, reference_distance = base.distance(outlet), projected.distance(outlet)
    invalid = item["cohort"] == "invalid_native"
    agreement = diagnostic.get("between_primary_methods", {})
    gates = {
        "area": abs(difference) <= config["relative_area_reference_max"],
        "iou": overlap >= config["reference_iou_min"],
        "outlet_distance": max(candidate_distance, reference_distance) <= config["same_reach_outlet_distance_m_max"],
        "weight_tv": delta["weight_tv"] <= config["grid_weight_reference_tv_max"],
        "existing_method_agreement": (not invalid or
                                      (bool(agreement) and not agreement["requires_review"])),
        "linework_synthetic": (not invalid or
                               "linework" not in synthetic["excluded_from_repair_recommendation_until_review"]),
    }
    category = "geometrically consistent but independence unresolved" if all(gates.values()) else "conflicting"
    return {
        **identity, "classification": category,
        "independence_verified": False,
        "independence_reason": "CAMELS Geospatial Fabric and NLDI have shared NHDPlus lineage. No site-specific independence established.",
        "reference_crs": "EPSG:4326", "area_crs": config["area_crs"], "reference_area_km2": projected.area / 1e6,
        "candidate_area_km2": base.area / 1e6, "candidate_area_relative_difference": difference, "iou": overlap,
        "reference_outlet_distance_m": reference_distance, "candidate_outlet_distance_m": candidate_distance,
        "reference_polygon_parts": len(parts), "candidate_polygon_parts": len(candidate_parts),
        "reference_parts_without_catalog_outlet": sum(not part.covers(outlet) for part in parts),
        "candidate_parts_without_catalog_outlet": sum(not part.covers(outlet) for part in candidate_parts),
        "reference_holes": sum(len(part.interiors) for part in parts),
        "candidate_holes": sum(len(part.interiors) for part in candidate_parts),
        "multipart_review_required": len(parts) > 1 or len(candidate_parts) > 1,
        "reference_grid_coverage": reference_grid["coverage"], "gates": gates, **delta,
    }, projected


def comparison_context(project, screen, catalog, data):
    import geopandas as gpd
    from shapely import normalize, union_all
    from colab_pardig_pilot_plan import ANCHOR, SIMPLIFIED_MEMBER
    from colab_stage_03_catchment_screen import geometries

    raw = project / "data/raw/camels"
    read_verified(raw / "basin_set_full_res.zip", screen["metadata_sha256"]["basin_set_full_res.zip"])
    rows = {gauge: {**row, "gauge_lat": float(row["gauge_lat"]), "gauge_lon": float(row["gauge_lon"]),
                    "area_gages2": float(row["area_gages2"]), "eligibility_exclusions": []}
            for gauge, row in catalog.items()}
    proxy, outlets = geometries(raw, rows)
    candidates = dict(proxy)
    native = gpd.read_file(f"zip://{raw / 'basin_set_full_res.zip'}!HCDN_nhru_final_671.shp", columns=["hru_id"])
    native.index = native["hru_id"].map(lambda value: f"{int(value):08d}")
    for gauge, row in data["validation"]["catchments"].items():
        if sha(normalize(proxy[gauge]).wkb) != row["proxy_geometry_sha256"]:
            raise ValueError(f"Reconstructed proxy differs from the accepted diagnostic: {gauge}")
        if row["native_valid"]:
            continue
        repaired, _ = repair(native.geometry.loc[gauge], "linework")
        candidates[gauge] = gpd.GeoSeries([repaired], crs=native.crs).to_crs("EPSG:5070").iloc[0]
        if sha(normalize(candidates[gauge]).wkb) != row["methods"]["linework"]["canonical_sha256"]:
            raise ValueError(f"Reconstructed footprint differs from the accepted diagnostic: {gauge}")
    for suffix in (".shp", ".shx", ".dbf", ".prj"):
        component = (raw / SIMPLIFIED_MEMBER).with_suffix(suffix)
        receipt = json.loads(component.with_name(f"{component.name}.provenance.json").read_bytes())
        read_verified(component, receipt["member_sha256"])
    simplified = gpd.read_file(raw / SIMPLIFIED_MEMBER, columns=["GAGEID"], where=f"GAGEID = '{ANCHOR}'")
    if simplified.empty or any(str(value) != ANCHOR for value in simplified["GAGEID"]):
        raise ValueError("Could not reconstruct the simplified pilot anchor geometry.")
    candidates[ANCHOR] = union_all(simplified.geometry.to_crs("EPSG:5070").tolist())
    config = data["frozen_inputs"]["numerical_thresholds"]
    for row in data[Path(PILOT_PLAN).stem]["basins"]:
        candidate = candidates[row["gauge_id"]]
        expected_area = row["polygon_area_km2"]
        candidate_grid = grid(candidate, config)
        if (not math.isclose(candidate.area / 1e6, expected_area, rel_tol=1e-8)
                or weight_delta(row["cell_weights"], candidate_grid["weights"])["weight_tv"] > 1e-8):
            raise ValueError(f"Pilot control differs from approved footprint weights: {row['gauge_id']}")
    return candidates, proxy, outlets


def run(project):
    from shapely.errors import GEOSException

    project = Path(project).resolve()
    screen, catalog, manifest, data = verified_manifest(project)
    config_bytes = read_verified(project / CONFIG, data["frozen_inputs"]["geometry_config_sha256"])
    config = json.loads(config_bytes)
    directory = project / "data/interim" / STEM
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "execution.lock"
    lock.mkdir()
    try:
        output = project / "outputs/tables" / STEM
        frozen_manifest = output / "manifest.json"
        if frozen_manifest.exists() and json.loads(frozen_manifest.read_bytes()) != manifest:
            raise ValueError("An existing NLDI manifest differs from the approved gauge list.")
        write_report(frozen_manifest, manifest)
        candidate, proxy, outlets = comparison_context(project, screen, catalog, data)

        def screen_data(suffix):
            relative = f"{SCREEN}_{suffix}.json"
            return json.loads(read_verified(project / relative, screen["outputs"][relative]))

        frozen_graph = screen_data("connectivity")
        development = {row["gauge_id"] for row in screen_data("development_manifest")["proposed"]}
        protected = {gauge for group in screen_data("protected_groups")["groups"]
                     for gauge in frozen_graph["groups"][group]["members"]}
        baseline = graph(proxy, outlets, frozen_graph)
        if baseline[2] != {key: row["members"] for key, row in frozen_graph["groups"].items()}:
            raise ValueError("Reconstructed baseline graph disagrees with the approved groups.")
        receipts, payloads, accounting = collect(project, manifest, directory)
        results, interpretable, consistent = {}, dict(proxy), dict(proxy)
        for item in manifest:
            gauge = item["gauge_id"]
            receipt = receipts[gauge]
            entry = {**item, "receipt": receipt}
            results[gauge] = entry
            if gauge not in payloads:
                entry.update(classification="failed" if receipt["status"] == "failed" else "unavailable",
                             reason=receipt.get("reason", receipt["status"]))
                continue
            try:
                result, reference = compare_one(item, payloads[gauge], candidate[gauge], outlets[gauge], config,
                                                data["validation"]["catchments"].get(gauge, {}), data["synthetic_tests"])
            except (ValueError, TypeError, KeyError, IndexError, GEOSException) as error:
                entry.update(classification="failed", reason=str(error))
                continue
            entry.update(result)
            if reference is not None:
                interpretable[gauge] = reference
                if entry["classification"] == "geometrically consistent but independence unresolved":
                    consistent[gauge] = reference
        graph_report = {
            name: graph_changes(baseline, graph(shapes, outlets, frozen_graph), development, protected)
            for name, shapes in (("all_interpretable_nldi_polygons", interpretable),
                                 ("numerically_consistent_polygons", consistent))
        }
        for name, delta in graph_report.items():
            delta["substituted_polygon_count"] = sum(
                shape is not proxy[gauge] for gauge, shape in
                (interpretable if name.startswith("all_") else consistent).items()
            )
        counts = dict(Counter(row["classification"] for row in results.values()))
        breakdown = {
            field: {value: dict(Counter(row["classification"] for row in results.values() if row[field] == value))
                    for value in sorted({row[field] for row in results.values()})}
            for field in ("cohort", "stratum", "drainage_area_band", "geographic_zone")
        }
        for relative, digest in {**screen["accepted_dataset_digests"], **screen["outputs"]}.items():
            read_verified(project / relative, digest)
        result = {"status": "comparison_complete" if all(r["classification"] != "unavailable" for r in results.values())
                  else "comparison_complete_with_unavailable_cases",
                  "manifest_counts": EXPECTED_COHORTS, "classifications": counts, **accounting,
                  "independently_corroborated": counts.get("independently corroborated", 0),
                  "outlet_reaches_verified": sum(row.get("outlet_reach_independently_verified", False)
                                                 for row in results.values()),
                  "temporary_graph_group_counts": {name: delta["group_count"] for name, delta in graph_report.items()},
                  "temporary_graph_development_protected_conflicts": {
                      name: len(delta["potential_development_protected_conflicts"]) for name, delta in graph_report.items()
                  }, "authoritative_population_changes": 0}
        write_report(output / "comparison.json", {"summary": result, "provenance": {
            "nldi_documentation": SOURCE_DOC, "camels_fabric_documentation": FABRIC_DOC,
            "method_agreement_source_sha256": DIAGNOSTIC_SHA, "synthetic_source_sha256": SYNTHETIC_SHA,
            "frozen_thresholds_sha256": data["frozen_inputs"]["geometry_config_sha256"],
            "synthetic_exclusions_retained": data["synthetic_tests"]["excluded_from_repair_recommendation_until_review"],
        }, "gauges": results, "representation": breakdown, "temporary_graph_changes": graph_report})
        return result
    finally:
        lock.rmdir()
