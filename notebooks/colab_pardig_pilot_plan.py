"""Plan five development basins and native PARDIG grid intersections."""

import io
import json
import re
import zipfile
from itertools import combinations
from math import ceil, floor
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
import yaml
from shapely import segmentize
from shapely.geometry import box
from shapely.ops import unary_union
from shapely.validation import explain_validity

from colab_pardig_sample import STORE, TILE_LIMIT, inspect_tile_size


ANCHOR = "03049800"
AREA_CRS = "EPSG:5070"
GEOGRAPHIC_CRS = "EPSG:4326"
FULLRES_MEMBER = "HCDN_nhru_final_671.shp"
SIMPLIFIED_MEMBER = "basin_dataset_public_v1p2/shapefiles/merge/Region_05_nhru_simplify_100.shp"
FORCING = re.compile(r"/basin_mean_forcing/daymet/([0-9]{2})/([0-9]{8})_lump_cida_forcing_leap\.txt$")
DISCHARGE = re.compile(r"/usgs_streamflow/([0-9]{2})/([0-9]{8})_streamflow_qc\.txt$")


def index_camels_sources(archive_tail):
    indexed = {}
    with zipfile.ZipFile(io.BytesIO(archive_tail)) as archive:
        for entry in archive.infolist():
            for source, pattern in (("daymet", FORCING), ("discharge", DISCHARGE)):
                match = pattern.search(entry.filename)
                if match:
                    huc, gauge = match.groups()
                    members = indexed.setdefault(gauge, {})
                    members.setdefault(source, []).append((huc, entry.filename, entry.file_size))
    return {
        gauge: {"huc02": sources["daymet"][0][0], **{key: value[0][1:] for key, value in sources.items()}}
        for gauge, sources in indexed.items()
        if set(sources) == {"daymet", "discharge"}
        and all(len(value) == 1 for value in sources.values())
        and sources["daymet"][0][0] == sources["discharge"][0][0]
    }


def rank_candidates(raw, sources):
    attributes = raw / "camels_attributes_v2.0"
    topo = pd.read_csv(attributes / "camels_topo.txt", sep=";", dtype={"gauge_id": "string"})
    climate = pd.read_csv(attributes / "camels_clim.txt", sep=";", dtype={"gauge_id": "string"})
    frame = topo.merge(climate, on="gauge_id", validate="one_to_one").set_index("gauge_id")
    frame = frame.loc[frame.index.isin(sources)].dropna(
        subset=["gauge_lat", "gauge_lon", "area_geospa_fabric", "elev_mean", "p_mean", "aridity", "frac_snow"],
    )
    lat, lon, area = frame.gauge_lat, frame.gauge_lon, frame.area_geospa_fabric
    strata = (
        ("Wet Pacific Northwest", lat.between(42, 49.2) & (lon < -121) & (frame.frac_snow <= .25) & area.between(50, 1000), "p_mean"),
        ("Snow-influenced Rocky Mountains", lat.between(37, 49) & lon.between(-115, -103) & (frame.elev_mean >= 1500) & area.between(75, 1500), "frac_snow"),
        ("Dry Southwest", lat.between(26, 38) & lon.between(-115, -101) & (frame.frac_snow <= .2) & area.between(250, 2500), "aridity"),
        ("Humid Southeast lowland", lat.between(27, 35) & lon.between(-90, -75) & (frame.elev_mean < 300) & (frame.aridity < 1.1) & area.between(500, 2500), "p_mean"),
    )
    ranked = {"Small eastern schema-check basin": [ANCHOR]}
    for description, eligible, rank_field in strata:
        ranking = frame.loc[eligible & (frame.index != ANCHOR)].reset_index().sort_values(
            [rank_field, "gauge_id"], ascending=[False, True],
        )
        if ranking.empty:
            raise ValueError(f"No eligible CAMELS record for pilot stratum {description}.")
        ranked[description] = ranking["gauge_id"].tolist()
    return ranked, frame


def check_polygon_features(features, stage):
    if features.empty or features.isna().any() or features.is_empty.any():
        raise ValueError(f"{stage} geometry is missing or empty.")
    if not features.geom_type.isin(("Polygon", "MultiPolygon")).all():
        raise ValueError(f"{stage} geometry has non-polygon features.")
    invalid = features.loc[~features.is_valid]
    if not invalid.empty:
        raise ValueError(f"{stage} geometry is invalid: {explain_validity(invalid.iloc[0])}")


def choose_valid_outlines(ranked, simplified, fullres):
    selected, rejections = {}, []
    for description, gauges in ranked.items():
        for gauge in gauges:
            if gauge in selected:
                continue
            try:
                if gauge == ANCHOR:
                    features = simplified.geometry
                    footprint = "CAMELS simplified"
                else:
                    features = fullres.loc[fullres["hru_id"] == int(gauge)].geometry
                    footprint = "CAMELS full resolution, provisional"
                    if len(features) != 1:
                        raise ValueError(f"Expected one full-resolution feature. Found {len(features)}.")
                check_polygon_features(features, "Native")
                projected = features.to_crs(AREA_CRS)
                check_polygon_features(projected, "Projected")
                basin = unary_union(projected.tolist())
                if basin.is_empty or not basin.is_valid or basin.area <= 0:
                    raise ValueError(f"Polygon union failed: {explain_validity(basin)}")
            except ValueError as error:
                rejections.append({"gauge_id": gauge, "stratum": description, "reason": str(error)})
                print("Rejected geometry", gauge, description, str(error))
                continue
            selected[gauge] = (description, footprint, basin)
            break
        else:
            raise ValueError(f"No valid geometry remains in the ranked stratum {description}.")
    return selected, rejections


def area_weights(basin, cells, indices):
    overlap = [(index, basin.intersection(cell).area) for index, cell in zip(indices, cells)]
    overlap = [(index, area) for index, area in overlap if area > 0]
    covered_area = sum(area for _, area in overlap)
    coverage = covered_area / basin.area
    if abs(coverage - 1) > .001:
        raise ValueError(f"Grid footprints cover {coverage:.3%} of the basin geometry.")
    return coverage, [
        {"latitude_index": j, "longitude_index": i, "area_m2": area, "weight": area / covered_area}
        for (j, i), area in overlap
    ]


def grid_cells(basin):
    west, south, east, north = gpd.GeoSeries([basin], crs=AREA_CRS).to_crs(GEOGRAPHIC_CRS).total_bounds
    if not -180 < west < east < 0 or not -89.9 < south < north < 89.9:
        raise ValueError("Pilot bounds fall outside the expected continental-US grid domain.")
    latitude = range(floor((south + 90) * 10) - 1, ceil((north + 90) * 10) + 2)
    longitude = range(floor((west + 360) * 10) - 1, ceil((east + 360) * 10) + 2)
    indices = [(j, i) for j in latitude for i in longitude]
    cells = []
    for j, i in indices:
        y, x = j / 10 - 90, i / 10 - 360
        cells.append(box(x - .05, y - .05, x + .05, y + .05))
    projected = gpd.GeoSeries(segmentize(cells, .01), crs=GEOGRAPHIC_CRS).to_crs(AREA_CRS)
    return area_weights(basin, projected, indices)


def main(archive_tail):
    project = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    raw = project / config["paths"]["camels_raw"]
    pardig_raw = project / config["paths"]["pardig_raw"]
    tables = project / config["paths"]["outputs"] / "tables"
    sources = index_camels_sources(archive_tail)
    ranked, metadata = rank_candidates(raw, sources)
    coverage, weights = area_weights(box(0, 0, 4, 1), [box(0, 0, 1, 1), box(1, 0, 4, 1)], [(0, 0), (0, 1)])
    if coverage != 1 or [record["weight"] for record in weights] != [.25, .75]:
        raise ValueError("Synthetic cell overlap failed the expected 25% and 75% test.")

    candidates = {int(gauge) for gauges in ranked.values() for gauge in gauges if gauge != ANCHOR}
    ids = ",".join(map(str, sorted(candidates)))
    archive = raw / "basin_set_full_res.zip"
    fullres = gpd.read_file(f"zip://{archive}!{FULLRES_MEMBER}", columns=["hru_id"], where=f"hru_id IN ({ids})")
    if fullres.crs is None or fullres.crs.to_epsg() != 4269:
        raise ValueError("Full-resolution source CRS differs from the verified geographic NAD83 CRS.")
    simplified = gpd.read_file(raw / SIMPLIFIED_MEMBER, columns=["GAGEID"], where=f"GAGEID = '{ANCHOR}'")
    if simplified.crs is None or simplified.crs.to_epsg() != 5070:
        raise ValueError("Simplified source CRS differs from the verified Albers CRS.")
    selected, rejections = choose_valid_outlines(ranked, simplified, fullres)

    outlines, basins, tiles = {}, [], set()
    for gauge, (description, footprint, basin) in selected.items():
        outlines[gauge] = basin
        coverage, cells = grid_cells(basin)
        tiles.update((cell["latitude_index"] // 5, cell["longitude_index"] // 5) for cell in cells)
        row = metadata.loc[gauge]
        basins.append({
            "gauge_id": gauge, "population": "development only", "rationale": description,
            "footprint": footprint, "polygon_area_km2": basin.area / 1_000_000,
            "precipitation_mm_per_day": float(row.p_mean), "aridity": float(row.aridity),
            "snow_fraction_proxy": float(row.frac_snow),
            "grid_coverage_fraction": coverage, "intersected_grid_cells": len(cells),
            "maximum_cell_weight": max(cell["weight"] for cell in cells),
            "source_members": sources[gauge], "cell_weights": cells,
        })

    overlaps = [
        {"gauges": [a, b], "intersection_km2": outlines[a].intersection(outlines[b]).area / 1_000_000}
        for a, b in combinations(outlines, 2)
    ]
    tile_records = []
    with requests.Session() as session:
        session.trust_env = False
        for j, i in sorted(tiles):
            key = f"precipitation/c/0/{j}/{i}"
            record = inspect_tile_size(session, f"{STORE}/{key}")
            record["cached"] = (pardig_raw / f"zarr_chunks/zarr_rechunked_as_timeseries/{key}").is_file()
            record["within_probe_cap"] = (
                record["http_status"] == 200 and record["generation"] is not None
                and record["compressed_bytes"] is not None and 0 < record["compressed_bytes"] <= TILE_LIMIT
            )
            tile_records.append(record)

    analysis = {
        "area_crs": AREA_CRS, "synthetic_overlap_weights": [.25, .75],
        "basins": basins, "rejected_candidate_geometries": rejections, "pairwise_overlaps": overlaps, "tiles": tile_records,
        "compressed_bytes_for_uncached_tiles": sum(
            record["compressed_bytes"] or 0 for record in tile_records if not record["cached"]
        ),
    }
    path = tables / "stage_02_pardig_pilot_plan.json"
    path.write_text(json.dumps(analysis, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print("Saved pilot plan", path)
    for basin in basins:
        print(basin["gauge_id"], basin["rationale"], round(basin["polygon_area_km2"], 2), "km²",
              basin["intersected_grid_cells"], "cells")
    print("Maximum basin-pair overlap (km²)", max(pair["intersection_km2"] for pair in overlaps))
    print("PARDIG tile count", len(tile_records))
    print("Uncached compressed tile bytes", analysis["compressed_bytes_for_uncached_tiles"])
    print("Tiles outside probe cap", [record["url"] for record in tile_records if not record["within_probe_cap"]])


if __name__ == "__main__":
    if "tail" not in globals():
        raise RuntimeError("Run the verified CAMELS ZIP index cell in this Colab runtime first.")
    main(tail)
