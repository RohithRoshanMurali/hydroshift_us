"""Audit the CAMELS geometry for development gauge 03049800."""

import argparse
import csv
import json
import zipfile
from math import isfinite
from pathlib import Path

import geopandas as gpd
import yaml
from pyproj import CRS
from shapely.ops import unary_union


GAUGE_ID = "03049800"
BOUNDARY_MEMBER = "basin_dataset_public_v1p2/shapefiles/merge/Region_05_nhru_simplify_100.shp"
FULLRES_LAYER = "HCDN_nhru_final_671"


def inspect_basin_geometry(region, source_crs, gauge_id, *, area_crs=None):
    if region.crs is None or not source_crs.equals(CRS.from_user_input(region.crs), ignore_axis_order=True):
        raise ValueError("The parsed layer CRS differs from its source projection file.")
    if area_crs is None:
        area_crs = source_crs
    if (
        not area_crs.is_projected
        or len(area_crs.axis_info) != 2
        or any(axis.unit_conversion_factor != 1.0 for axis in area_crs.axis_info)
        or "albers" not in area_crs.coordinate_operation.method_name.casefold()
    ):
        raise ValueError("Expected a projected Albers equal-area CRS with metre axes.")

    gauge_ids = region["GAGEID"].astype("string").str.strip()
    basin = region.loc[gauge_ids == gauge_id]
    if basin.empty:
        padded = gauge_ids[gauge_ids.str.fullmatch(r"[0-9]{1,8}", na=False)].str.zfill(8)
        candidates = gauge_ids.loc[padded[padded == gauge_id].index].unique().tolist()
        raise ValueError(f"No exact GAGEID match for {gauge_id}. Zero-padded candidates: {candidates}")

    polygons = basin.geometry
    bad = polygons.isna() | polygons.is_empty | ~polygons.is_valid | ~polygons.geom_type.isin(("Polygon", "MultiPolygon"))
    if bad.any():
        raise ValueError(f"Found {int(bad.sum())} invalid, empty or non-polygon features for {gauge_id}.")

    if not source_crs.equals(area_crs, ignore_axis_order=True):
        polygons = polygons.to_crs(area_crs)
        if not polygons.is_valid.all():
            raise ValueError(f"Reprojection produced invalid geometry for {gauge_id}.")
    basin_outline = unary_union(polygons.tolist())
    if not basin_outline.is_valid or basin_outline.is_empty or basin_outline.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"Source features failed the basin union check for {gauge_id}.")
    parts = [basin_outline] if basin_outline.geom_type == "Polygon" else list(basin_outline.geoms)
    component_area = float(polygons.area.sum()) / 1_000_000
    outline_area = float(basin_outline.area) / 1_000_000
    if not isfinite(outline_area) or outline_area <= 0:
        raise ValueError(f"Basin union returned an invalid area for {gauge_id}.")
    source_operation = source_crs.coordinate_operation
    return {
        "source_crs_name": source_crs.name,
        "source_crs_epsg": source_crs.to_epsg(),
        "source_projection_method": source_operation.method_name if source_operation else None,
        "source_axis_units": [axis.unit_name for axis in source_crs.axis_info],
        "area_crs_epsg": area_crs.to_epsg(),
        "region_feature_count": len(region),
        "matching_features": len(basin),
        "dissolved_geometry_type": basin_outline.geom_type,
        "polygon_parts": len(parts),
        "interior_rings": sum(len(part.interiors) for part in parts),
        "component_area_sum_km2": component_area,
        "dissolved_area_km2": outline_area,
        "component_sum_minus_dissolved_km2": component_area - outline_area,
    }, basin_outline


def compare_fullres_geometry(raw, tables, area_crs, simplified_outline):
    id_report = json.loads((tables / "stage_02_camels_fullres_id_audit.json").read_text())
    if (
        id_report["boundary_records"] != 671
        or id_report["unique_boundary_ids"] != 671
        or id_report["unique_topography_ids"] != 671
        or id_report["matching_ids"] != 671
        or id_report["records_for_03049800"] != 1
    ):
        raise ValueError("A verified one-to-one full-resolution gauge match is required.")

    archive = raw / "basin_set_full_res.zip"
    with zipfile.ZipFile(archive) as source:
        source_crs = CRS.from_wkt(source.read(f"{FULLRES_LAYER}.prj").decode("ascii"))
    source_id = int(GAUGE_ID)
    basin = gpd.read_file(
        f"zip://{archive}!{FULLRES_LAYER}.shp",
        columns=["hru_id"], where=f"hru_id = {source_id}",
    )
    if basin["hru_id"].tolist() != [source_id]:
        raise ValueError(f"Expected one full-resolution polygon record for {GAUGE_ID}.")
    fullres, outline = inspect_basin_geometry(
        basin.assign(GAGEID=GAUGE_ID), source_crs, GAUGE_ID, area_crs=area_crs,
    )
    fullres["source_member"] = f"{archive.name}!{FULLRES_LAYER}.shp"
    fullres["source_hru_id"] = source_id
    fullres["filtered_feature_count"] = fullres.pop("region_feature_count")
    difference = {
        "full_resolution_only_km2": outline.difference(simplified_outline).area / 1_000_000,
        "simplified_only_km2": simplified_outline.difference(outline).area / 1_000_000,
        "symmetric_difference_km2": outline.symmetric_difference(simplified_outline).area / 1_000_000,
    }
    difference["full_resolution_minus_simplified_percent"] = 100 * (outline.area / simplified_outline.area - 1)
    return fullres, difference


def main(compare_fullres=False):
    project = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    raw = project / config["paths"]["camels_raw"]
    tables = project / config["paths"]["outputs"] / "tables"
    shape = raw / BOUNDARY_MEMBER
    source_crs = CRS.from_wkt(shape.with_suffix(".prj").read_text(encoding="ascii"))
    geometry, outline = inspect_basin_geometry(gpd.read_file(shape), source_crs, GAUGE_ID)

    with (raw / "camels_attributes_v2.0/camels_topo.txt").open(encoding="ascii", newline="") as file:
        rows = [row for row in csv.DictReader(file, delimiter=";") if row["gauge_id"] == GAUGE_ID]
    forcing = json.loads((tables / f"stage_02_camels_{GAUGE_ID}_audit.json").read_text())
    if len(rows) != 1 or forcing["gauge_id"] != GAUGE_ID:
        raise ValueError("Area reference records do not match the requested gauge.")
    areas = {
        "GAGES-II": float(rows[0]["area_gages2"]),
        "Geospatial Fabric": float(rows[0]["area_geospa_fabric"]),
        "Daymet header": forcing["daymet"]["basin_area_m2"] / 1_000_000,
    }
    if any(not isfinite(area) or area <= 0 for area in areas.values()):
        raise ValueError("Expected positive, finite reference areas for the gauge.")
    report = {
        "gauge_id": GAUGE_ID,
        "source_member": BOUNDARY_MEMBER,
        "geopandas_version": gpd.__version__,
        **geometry,
        "reference_areas_km2": areas,
        "dissolved_area_difference_percent": {
            name: 100 * (geometry["dissolved_area_km2"] / area - 1) for name, area in areas.items()
        },
    }
    report_path = tables / f"stage_02_camels_{GAUGE_ID}_geometry.json"
    if compare_fullres:
        fullres, difference = compare_fullres_geometry(raw, tables, source_crs, outline)
        report["full_resolution"] = fullres
        report["full_resolution_area_difference_percent"] = {
            name: 100 * (fullres["dissolved_area_km2"] / area - 1) for name, area in areas.items()
        }
        report["footprint_comparison"] = difference
        report_path = tables / f"stage_02_camels_{GAUGE_ID}_geometry_comparison.json"
    text = json.dumps(report, indent=2, allow_nan=False)
    report_path.write_text(text + "\n", encoding="utf-8")
    print("Saved geometry audit", report_path)
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-fullres", action="store_true", help="Include the full-resolution footprint.")
    main(compare_fullres=parser.parse_args().compare_fullres)
