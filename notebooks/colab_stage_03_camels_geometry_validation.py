"""Outcome-free CAMELS repair diagnostics on copies. No external geometry retrieval."""

import hashlib
import json
import math
import platform
from collections import Counter
from pathlib import Path
from statistics import median

from colab_pardig_pilot_extract import PILOT_GAUGES, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_camels_index import SCREEN, approved_inputs
from src.data.catchment_screen import MATERIAL_OVERLAP, NESTING_OVERLAP, components, edges_at

STEM = "stage_03_camels_geometry_validation"
CONFIG = "configs/stage_03_geometry_validation.json"
NATIVE_AUDIT = "outputs/tables/stage_03_camels_index_native_geometry.json"
NATIVE_AUDIT_SHA = "5fed62685ead0f993cb1c7b16dd4ac81fe994446e5ebe129017510c318c068cf"
PILOT_PLAN = "outputs/tables/stage_02_pardig_pilot_plan.json"
PILOT_PLAN_SHA = "b089944b31183c7d772b71f68af55c8e790b747cb3c6f00aba9c1bc6ffecec3e"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def output_parts(geometry):
    if geometry.is_empty:
        return [], []
    if geometry.geom_type == "Polygon":
        return [geometry], []
    if hasattr(geometry, "geoms"):
        polygonal, other = [], []
        for part in geometry.geoms:
            polygons, leftovers = output_parts(part)
            polygonal.extend(polygons)
            other.extend(leftovers)
        return polygonal, other
    return [], [geometry]


def repair(native, method):
    import shapely

    result = native.buffer(0) if method == "buffer_zero" else shapely.make_valid(
        native, method=method, keep_collapsed=True
    )
    polygons, leftovers = output_parts(result)
    selected = shapely.union_all(sorted(polygons, key=lambda part: shapely.normalize(part).wkb))
    return selected, {
        "raw_repair_type": result.geom_type, "polygon_parts_before_union": len(polygons),
        "raw_polygon_parts_area_native": math.fsum(p.area for p in polygons),
        "lower_dimensional_parts": [{"type": item.geom_type, "wkb_sha256": sha(item.wkb),
                                     "length_native": item.length} for item in leftovers],
    }


def iou(left, right):
    overlap = left.intersection(right).area
    total = left.area + right.area - overlap
    return min(1.0, overlap / total) if total > 0 else None


def weights_dict(records):
    return {(c["latitude_index"], c["longitude_index"]): c["weight"] for c in records}


def weight_delta(left, right):
    first, second = weights_dict(left), weights_dict(right)
    keys = sorted(first.keys() | second.keys())
    differences = [abs(first.get(k, 0.0) - second.get(k, 0.0)) for k in keys]
    return {"weight_tv": math.fsum(differences) / 2, "max_abs_weight_change": max(differences, default=0.0),
            "gained_cells": sorted(second.keys() - first.keys()), "lost_cells": sorted(first.keys() - second.keys())}


def valid_polygon(geometry):
    return (geometry.geom_type in ("Polygon", "MultiPolygon") and not geometry.is_empty
            and geometry.is_valid and math.isfinite(geometry.area) and geometry.area > 0)


def synthetic_fixtures(config):
    from shapely.geometry import MultiPolygon, Point, Polygon, box
    from colab_pardig_pilot_plan import area_weights
    from colab_stage_03_catchment_screen import overlap_pairs

    hole = list(box(1, 1, 3, 3).exterior.coords)
    shell = list(box(0, 0, 4, 4).exterior.coords)
    figures = {
        "bow_tie": (Polygon([(0, 0), (2, 2), (0, 2), (2, 0), (0, 0)]), 2, 2, 0),
        "overlapping_shells": (MultiPolygon([box(0, 0, 2, 2), box(1, 0, 3, 2)]), 6, 1, 0),
        "valid_hole": (Polygon(shell, [hole]), 12, 1, 1),
        "duplicate_reversed_ring": (Polygon(list(reversed([shell[0], *shell])), [hole]), 12, 1, 1),
        "collapsed_spike": (Polygon([(0, 0), (4, 0), (4, 2), (5, 2), (4, 2), (4, 4), (0, 4)]), 16, 1, 0),
        "disconnected_squares": (MultiPolygon([box(0, 0, 1, 1), box(2, 0, 3, 1)]), 2, 2, 0),
    }
    methods = {}
    for method in (*config["stable_method_order"], config["diagnostic_method"]):
        tests = {}
        for name, (native, area, parts, holes) in figures.items():
            candidate, details = repair(native, method)
            polygonal, _ = output_parts(candidate)
            num_holes = sum(len(part.interiors) for part in polygonal)
            observed_outside = None
            if name == "disconnected_squares":
                observed_outside = sum(part.area for part in polygonal if not part.covers(Point(0.5, 0.5))) / area
            tests[name] = {"expected_area": area, "area": candidate.area, "expected_parts": parts,
                           "parts": len(polygonal), "holes": num_holes, "outside_outlet_component_fraction": observed_outside,
                           "collapsed_parts": len(details["lower_dimensional_parts"]),
                           "passed": valid_polygon(candidate) and math.isclose(candidate.area, area)
                           and len(polygonal) == parts and num_holes == holes
                           and (observed_outside is None or math.isclose(observed_outside, 0.5))
                           and (name != "collapsed_spike" or bool(details["lower_dimensional_parts"]))}
        methods[method] = tests
    outside_hole = box(5, 5, 6, 6)
    outside = Polygon(shell, [list(outside_hole.exterior.coords)])
    coverage, weights = area_weights(box(0, 0, 4, 1),
                                     [box(0, 0, 1, 1), box(1, 0, 4, 1), box(4, 0, 5, 1)],
                                     [(0, 0), (0, 1), (0, 2)])
    variant = [{**weight, "weight": val} for weight, val in zip(weights, (0.30, 0.70), strict=True)]
    geometry = {"left": box(0, 0, 10, 10), "five": box(9.5, 0, 19.5, 10), "ninefive": box(0.5, 0, 10.5, 10)}
    pairs, _ = overlap_pairs(geometry, {})
    flags = {
        "ambiguous_exterior_hole_held": not outside.is_valid and not Polygon(shell).covers(outside_hole),
        "grid_coverage_and_tv": coverage == 1 and [item["weight"] for item in weights] == [0.25, 0.75]
        and math.isclose(weight_delta(weights, variant)["weight_tv"], 0.05),
        "overlap_and_nesting_inclusive": ("five", "left") in edges_at(pairs.values())
        and pairs[("left", "ninefive")]["geometric_nesting"],
        "development_protected_graph_hold": any(
            {"left", "five"} <= set(members)
            for members in components(geometry, edges_at(pairs.values())).values()
        ),
    }
    if not all(flags.values()):
        raise ValueError(f"Shared synthetic validation failed: {flags}")
    return {"shared_checks": flags, "methods": methods}


def grid(geometry, config):
    from colab_pardig_pilot_plan import grid_cells

    coverage, weights = grid_cells(geometry)
    weight_sum = math.fsum(row["weight"] for row in weights)
    if abs(coverage - 1) > config["grid_coverage_absolute_error_max"] or abs(
        weight_sum - 1
    ) > config["grid_weight_sum_absolute_error_max"]:
        raise ValueError("Grid coverage or weight closure failed.")
    return {"coverage": coverage, "weight_sum": weight_sum, "positive_cells": len(weights),
            "max_weight": max(row["weight"] for row in weights),
            "tile_indices": sorted({(row["latitude_index"] // 5, row["longitude_index"] // 5) for row in weights}),
            "weights": weights}


def relative_area(new, old):
    return new / old - 1 if old > 0 else None


def proxy_rank(method, stats, config):
    fields = ("one_minus_iou_to_proxy", "grid_weight_tv_to_proxy",
              "one_minus_iou_to_reference", "grid_weight_tv_to_reference")
    return tuple(round(stats[key], config["rank_decimals"]) if stats.get(key) is not None else math.inf
                 for key in fields) + (config["stable_method_order"].index(method),)


def evaluated_candidate(native, projected_native_area, proxy, proxy_grid, outlet, row, method, config):
    from geopandas import GeoSeries
    from shapely import normalize
    from shapely.errors import GEOSException

    candidate, details = repair(native, method)
    if not valid_polygon(candidate):
        return None, {**details, "technical_pass": False, "reason": "native_repair_not_valid_polygon"}
    projected = GeoSeries([candidate], crs=config["source_crs"]).to_crs(config["area_crs"]).iloc[0]
    if not valid_polygon(projected):
        return None, {**details, "technical_pass": False, "reason": "projected_repair_not_valid_polygon"}
    polygonal, _ = output_parts(projected)
    indices = [index for index, part in enumerate(polygonal) if part.covers(outlet)]
    distance = projected.distance(outlet)
    details.update(geometry_crs=config["area_crs"], canonical_sha256=sha(normalize(projected).wkb),
                   geometry_type=projected.geom_type, area_m2=projected.area,
                   signed_change_from_invalid_algebraic_area_m2=projected.area - projected_native_area,
                   absolute_change_from_invalid_algebraic_area_m2=abs(projected.area - projected_native_area),
                   relative_change_from_invalid_algebraic_area=relative_area(projected.area, projected_native_area),
                   signed_change_from_proxy_m2=projected.area - proxy.area,
                   absolute_change_from_proxy_m2=abs(projected.area - proxy.area),
                   relative_change_from_proxy=relative_area(projected.area, proxy.area),
                   relative_change_from_gages2_reported_area=relative_area(projected.area, float(row["area_gages2"]) * 1e6),
                   relative_change_from_fabric_reported_area=relative_area(projected.area, float(row["area_geospa_fabric"]) * 1e6),
                   one_minus_iou_to_proxy=1 - iou(projected, proxy),
                   outlet_polygon_distance_m=distance, outlet_component_indices=indices,
                   source_compatible_reference_available=False, same_reach_verified=False,
                   component_areas_m2=[p.area for p in polygonal],
                   component_outlet_distances_m=[p.distance(outlet) for p in polygonal],
                   hole_count=sum(len(p.interiors) for p in polygonal),
                   outside_outlet_components_area_fraction=(
                       math.fsum(p.area for index, p in enumerate(polygonal) if index not in indices) / projected.area
                   ) if indices else None)
    try:
        candidate_grid = grid(projected, config)
        delta = weight_delta(proxy_grid["weights"], candidate_grid["weights"])
        details.update(technical_pass=True, eligibility="reference_and_topology_review_required",
                       grid=candidate_grid, grid_weight_tv_to_proxy=delta["weight_tv"], **delta)
    except (GEOSException, ValueError) as error:
        details.update(technical_pass=False, reason=str(error))
    return projected, details


def graph(shapes, outlets, frozen):
    from colab_stage_03_catchment_screen import add_network_pairs, overlap_pairs

    pairs, _ = overlap_pairs(shapes, outlets)
    add_network_pairs(pairs, frozen["network"])
    edges = set(edges_at(pairs.values()))
    nesting = {key for key, row in pairs.items() if row["geometric_nesting"]}
    return edges, nesting, components(outlets, edges)


def graph_changes(base, alt, development, protected):
    base_edges, base_nesting, base_groups = base
    new_edges, new_nesting, new_groups = alt
    base_owner = {gage: group for group, members in base_groups.items() for gage in members}
    new_owner = {gage: group for group, members in new_groups.items() for gage in members}
    splits = {group: sorted({new_owner[gage] for gage in members}) for group, members in base_groups.items()}
    merges = {group: sorted({base_owner[gage] for gage in members}) for group, members in new_groups.items()}
    return {
        "group_count": len(new_groups), "added_edges": sorted(new_edges - base_edges),
        "removed_edges": sorted(base_edges - new_edges), "added_nesting_flags": sorted(new_nesting - base_nesting),
        "removed_nesting_flags": sorted(base_nesting - new_nesting),
        "splits": {k: v for k, v in splits.items() if len(v) > 1},
        "merges": {k: v for k, v in merges.items() if len(v) > 1},
        "potential_development_protected_conflicts": [
            {"temporary_group": key, "development_gauges": sorted(development.intersection(members)),
             "protected_gauges": sorted(protected.intersection(members))}
            for key, members in new_groups.items() if development.intersection(members) and protected.intersection(members)
        ],
        "changed_group_memberships": sorted(gage for gage in base_owner
                                            if base_groups[base_owner[gage]] != new_groups[new_owner[gage]]),
    }


def category_summary(catalog, rows, config):
    methods = config["stable_method_order"]
    fields = ("stratum", "geographic_zone", "drainage_area_band")
    return {
        field: {
            value: {
                "catalog_gauges": sum(r[field] == value for r in catalog.values()),
                "native_valid": sum(r[field] == value and r["native_geometry_valid"] == "True" for r in catalog.values()),
                "invalid_evaluated": sum(r[field] == value and not r["native_valid"] for r in rows.values()),
                "held_valid": sum(r[field] == value and r["native_valid"] for r in rows.values()),
                "technical_pass_by_method": {method: sum(
                    r[field] == value and r["methods"].get(method, {}).get("technical_pass", False) for r in rows.values()
                ) for method in methods},
                "independently_corroborated": 0,
            }
            for value in sorted({row[field] for row in catalog.values()})
        }
        for field in fields
    }


def area_band(area):
    return "under_100" if area < 100 else "100_to_499" if area < 500 else "500_to_999" if area < 1000 else "1000_and_over"


def evaluate(config, frame, proxy, outlets, catalog, invalid, held, frozen, development, protected):
    from shapely import normalize
    from shapely.errors import GEOSException
    from shapely.geometry import LinearRing
    from shapely.validation import explain_validity

    methods = (*config["stable_method_order"], config["diagnostic_method"])
    pre = graph(proxy, outlets, frozen)
    controlled = {k: record["members"] for k, record in frozen["groups"].items()}
    if pre[2] != controlled:
        raise ValueError("Recreated proxy connectivity differs from the approved baseline.")
    alternative = {method: dict(proxy) for method in methods}
    ranked = dict(proxy)
    review = {}
    for gauge in sorted(invalid | held):
        native = frame.geometry.loc[gauge]
        row = catalog[gauge]
        proxy_grid = grid(proxy[gauge], config)
        original_polygons, _ = output_parts(native)
        rings = [ring for poly in original_polygons for ring in (poly.exterior, *poly.interiors)]
        result = {key: row[key] for key in ("stratum", "geographic_zone", "drainage_area_band", "group_id")}
        result.update(native_valid=gauge in held, native_raw_sha256=sha(native.wkb), raw_validity=explain_validity(native),
                      native_geom_type=native.geom_type, native_components=len(original_polygons),
                      native_holes=sum(len(poly.interiors) for poly in original_polygons),
                      native_nonsimple_ring_indices=[i for i, ring in enumerate(rings) if not LinearRing(ring.coords).is_simple],
                      native_duplicate_vertex_count=sum(len(ring.coords) - 1 - len(set(list(ring.coords)[:-1])) for ring in rings),
                      native_projected_algebraic_area_m2=frame["algebraic_area_m2"].loc[gauge],
                      proxy_geometry_sha256=sha(normalize(proxy[gauge]).wkb), proxy_area_m2=proxy[gauge].area,
                      proxy_grid=proxy_grid, methods={}, independent_reference_available=False,
                      disposition="held_valid_group_pass_through" if gauge in held else "held_pending_independent_reference")
        review[gauge] = result
        if gauge in held:
            continue
        for method in methods:
            try:
                candidate, details = evaluated_candidate(
                    native, result["native_projected_algebraic_area_m2"], proxy[gauge], proxy_grid,
                    outlets[gauge], row, method, config
                )
            except (GEOSException, ValueError) as error:
                candidate, details = None, {"technical_pass": False, "reason": f"{type(error).__name__}: {error}"}
            result["methods"][method] = details
            if candidate is not None and details["technical_pass"]:
                alternative[method][gauge] = candidate
        primary = [method for method in config["stable_method_order"] if result["methods"][method]["technical_pass"]]
        if len(primary) == 2:
            first, second = primary
            disagreement = iou(alternative[first][gauge], alternative[second][gauge])
            tv = weight_delta(result["methods"][first]["grid"]["weights"], result["methods"][second]["grid"]["weights"])["weight_tv"]
            result["between_primary_methods"] = {"iou": disagreement, "weight_tv": tv, "requires_review": (
                disagreement < config["between_method_iou_min"] or tv > config["between_method_weight_tv_max"]
            )}
        if primary:
            method = min(primary, key=lambda key: proxy_rank(key, result["methods"][key], config))
            result["diagnostic_proxy_ranked_method"] = method
            ranked[gauge] = alternative[method][gauge]
    alternative["diagnostic_proxy_ranked"] = ranked
    reports = {method: graph_changes(pre, graph(shapes, outlets, frozen), development, protected)
               for method, shapes in alternative.items()}
    for gage, record in review.items():
        record["temporary_group_changes"] = [
            method for method, changes in reports.items() if gage in changes["changed_group_memberships"]
        ]
        record["topology_hold"] = bool(record["temporary_group_changes"] or any(
            gage in edge for changes in reports.values()
            for field in ("added_edges", "removed_edges", "added_nesting_flags", "removed_nesting_flags")
            for edge in changes[field]
        ))
    return {"catchments": review, "temporary_grouping": reports, "representation": category_summary(catalog, review, config)}


def run(project):
    import geopandas as gpd
    import pyproj
    import shapely
    from colab_stage_03_catchment_screen import geometries

    project = Path(project).resolve()
    output = project / "outputs/tables" / STEM
    output.mkdir(parents=True, exist_ok=True)
    config_bytes = (project / CONFIG).read_bytes()
    config = json.loads(config_bytes)
    if (config["material_overlap_min"], config["geometric_nesting_min"]) != (MATERIAL_OVERLAP, NESTING_OVERLAP):
        raise ValueError("The proposed grouping differs from the approved rule.")
    screen, _, _, catalog, _ = approved_inputs(project)

    def verified_screen(suffix):
        name = f"{SCREEN}_{suffix}.json"
        return json.loads(read_verified(project / name, screen["outputs"][name]))

    frozen = verified_screen("connectivity")
    development = {r["gauge_id"] for r in verified_screen("development_manifest")["proposed"]}
    protected_groups = verified_screen("protected_groups")["groups"]
    protected = {g for group in protected_groups for g in frozen["groups"][group]["members"]}
    audit = json.loads(read_verified(project / NATIVE_AUDIT, NATIVE_AUDIT_SHA))
    invalid = {r["gauge_id"] for r in audit["failures"]}
    held = {g for g, row in catalog.items() if row["group_status"] == "uninspected_metadata_review" and g not in invalid}
    if (len(invalid), len(held)) != (config["native_failure_count"], config["valid_held_count"]):
        raise ValueError("The frozen set of invalid and held-valid gauges changed.")
    for gauge, row in catalog.items():
        row["drainage_area_band"] = area_band(float(row["area_geospa_fabric"]))
    pilot = json.loads(read_verified(project / PILOT_PLAN, PILOT_PLAN_SHA))
    if {row["gauge_id"] for row in pilot["basins"]} != PILOT_GAUGES:
        raise ValueError("The five accepted pilot footprints are not present.")
    raw = project / "data/raw/camels"
    shape_hash = screen["metadata_sha256"]["basin_set_full_res.zip"]
    read_verified(raw / "basin_set_full_res.zip", shape_hash)
    frozen_inputs = {
        "geometry_config_sha256": sha(config_bytes), "protocol_sha256": sha(
            (project / "docs/stage_03_camels_geometry_repair_protocol.md").read_bytes()
        ), "original_geometries_sha256": shape_hash, "five_pilot_footprints_sha256": PILOT_PLAN_SHA,
        "native_audit_sha256": NATIVE_AUDIT_SHA, "screen_manifest_checksums": screen["outputs"],
        "environment": {"python": platform.python_version(), "shapely": shapely.__version__,
                        "geos": shapely.geos_version_string, "geopandas": gpd.__version__,
                        "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str},
        "numerical_thresholds": config,
    }
    freeze = output / "frozen_inputs.json"
    if freeze.exists() and json.loads(freeze.read_bytes()) != frozen_inputs:
        raise ValueError("Geometry validation inputs or environment differ from the frozen run.")
    write_report(freeze, frozen_inputs)
    tests = synthetic_fixtures(config)
    tests["excluded_from_repair_recommendation_until_review"] = [
        method for method, cases in tests["methods"].items() if not all(case["passed"] for case in cases.values())
    ]
    write_report(output / "synthetic_tests.json", tests)
    frame = gpd.read_file(f"zip://{raw / 'basin_set_full_res.zip'}!HCDN_nhru_final_671.shp", columns=["hru_id"])
    frame.index = frame["hru_id"].map(lambda value: f"{int(value):08d}")
    if (set(frame.index) != catalog.keys() or not frame.index.is_unique or frame.crs.to_epsg() != 4269
            or set(frame.index[~frame.geometry.is_valid]) != invalid):
        raise ValueError("Native geometry does not reproduce the approved validity inventory.")
    frame["algebraic_area_m2"] = frame.geometry.to_crs(config["area_crs"]).area
    control_digests = {gage: sha(frame.geometry.loc[gage].wkb) for gage in sorted(catalog.keys() - invalid)}
    proxy_rows = {gage: {**row, "gauge_lat": float(row["gauge_lat"]), "gauge_lon": float(row["gauge_lon"]),
                         "area_gages2": float(row["area_gages2"]), "eligibility_exclusions": []}
                  for gage, row in catalog.items()}
    proxy, outlets = geometries(raw, proxy_rows)
    args = config, frame, proxy, outlets, catalog, invalid, held, frozen, development, protected
    result = evaluate(*args)
    repeated = evaluate(*args)
    canonical = lambda value: json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()
    first_hash, second_hash = sha(canonical(result)), sha(canonical(repeated))
    if first_hash != second_hash:
        raise ValueError("Repeated geometry validation did not match exactly.")
    result["native_valid_pass_through_sha256"] = control_digests
    result["five_pilot_preservation_controls"] = {
        row["gauge_id"]: {"pilot_plan_entry_sha256": sha(canonical(row)), "approved_footprint": row["footprint"]}
        for row in pilot["basins"]
    }
    for rel, digest in screen["accepted_dataset_digests"].items():
        read_verified(project / rel, digest)
    read_verified(project / PILOT_PLAN, PILOT_PLAN_SHA)
    read_verified(raw / "basin_set_full_res.zip", shape_hash)
    for rel, digest in screen["outputs"].items():
        read_verified(project / rel, digest)
    stats = {}
    for method in (*config["stable_method_order"], config["diagnostic_method"]):
        records = [row["methods"][method] for row in result["catchments"].values() if not row["native_valid"]]
        passing = [row for row in records if row["technical_pass"]]
        tv = [row["grid_weight_tv_to_proxy"] for row in passing]
        change = [abs(row["relative_change_from_proxy"]) for row in passing]
        stats[method] = {
            "technical_pass": len(passing), "technical_failure": len(records) - len(passing),
            "synthetic_successes": sum(case["passed"] for case in tests["methods"][method].values()),
            "synthetic_total": len(tests["methods"][method]),
            "median_abs_relative_area_change_from_proxy": median(change) if change else None,
            "maximum_abs_relative_area_change_from_proxy": max(change, default=None),
            "median_grid_weight_tv_from_proxy": median(tv) if tv else None,
            "maximum_grid_weight_tv_from_proxy": max(tv, default=None),
        }
    result["summary"] = {
        "status": "geometry_diagnostics_complete_reference_approval_pending",
        "invalid_evaluated": len(invalid), "valid_held_evaluated": len(held), "valid_pass_through": len(control_digests),
        "independently_corroborated_repair_candidates": 0, "authorized_population_changes": 0,
        "adjudication_counts": dict(Counter(row["disposition"] for row in result["catchments"].values())),
        "topology_holds": sum(row["topology_hold"] for row in result["catchments"].values()),
        "primary_method_disagreement_holds": sum(row.get("between_primary_methods", {}).get("requires_review", False)
                                                 for row in result["catchments"].values()),
        "methods": stats, "repeatable_result_sha256": first_hash,
        "temporary_development_protected_conflicts_by_method": {
            key: len(value["potential_development_protected_conflicts"]) for key, value in result["temporary_grouping"].items()
        }, "external_geometry_or_rainfall_acquired": False,
    }
    write_report(output / "validation.json", result)
    return result["summary"]
