"""Audit archived spatial support with a metadata-only view of the CAMELS ZIP."""

import argparse
import json
import os
import re
from collections import Counter
from zipfile import ZipFile

from stage_07_evidence_audit import digest, local_path, read_json, require, write_json
from stage_07_metadata_plan import FORCING
from stage_07_predictor_access import verified_archive
from stage_07_predictor_freeze import WORK, frozen_scope
from src.data.camels_spatial_support import ARCHIVE_ROOT, read_archived_spatial_evidence

STATION_META = {
    f"{ARCHIVE_ROOT}basin_metadata/gauge_information.txt",
    f"{ARCHIVE_ROOT}basin_metadata/basin_physical_characteristics.txt",
}
REGIONAL = re.compile(r"basin_dataset_public_v1p2/shapefiles/merge/Region_[0-9]{2}[A-Z]?_nhru_[a-zA-Z0-9_]*\.(dbf|prj|shp)")
PROJECTION = ("data/raw/camels/basin_dataset_public_v1p2/shapefiles/merge/"
              "Region_05_nhru_simplify_100.prj")
RECEIPT = f"{WORK}/archived_spatial_metadata.json"


class SpatialZip:
    def __init__(self, archive, entries):
        self.archive = archive
        self.allowed = {row["member"]: row for row in entries
                        if row["member"] in STATION_META or REGIONAL.fullmatch(row["member"])}
        require(STATION_META <= self.allowed.keys(), "Expected station metadata are absent from the pinned index.")

    def namelist(self):
        return list(self.allowed)

    def getinfo(self, name):
        if name not in self.allowed:
            raise PermissionError("Member outside the archived spatial metadata role.")
        pinned = self.allowed[name]
        info = self.archive.getinfo(name)
        require((info.file_size, info.compress_size, info.header_offset, f"{info.CRC:08x}") ==
                (pinned["member_bytes"], pinned["compressed_bytes"], pinned["local_header_offset"],
                 pinned["member_crc32"]), "Archived spatial member differs from the pinned index.")
        return info

    def read(self, name):
        return self.archive.read(self.getinfo(name))


def archive_report(freeze_sha):
    scope = frozen_scope(freeze_sha)
    source = scope["predictor_archive_scope"]
    archive, index = (local_path(source[key]) for key in ("archive", "index"))
    projection = local_path(PROJECTION)
    require(digest(PROJECTION) == read_json(PROJECTION + ".provenance.json")["member_sha256"],
            "Regional native projection evidence differs.")
    ids = {row["gauge_id"] for row in scope["cohort"]}
    entries = read_json(source["index"])
    with verified_archive(archive, source["archive_identity"], index, source["index_sha256"], []) as raw:
        with os.fdopen(os.dup(raw.descriptor), "rb") as stream, ZipFile(stream) as zipped:
            spatial = SpatialZip(zipped, entries)
            archived, sources = read_archived_spatial_evidence(spatial, ids, projection.read_bytes())
    rows = {}
    members = {FORCING.fullmatch(rec["member"])[2]: rec for rec in source["daymet"]}
    for row in scope["cohort"]:
        gauge = row["gauge_id"]
        original = archived[gauge]
        geometry = scope["geometry"][gauge]
        polygon, gages2, fabric = (geometry["polygon_area_km2"], float(row["area_gages2"]),
                                   float(row["area_geospa_fabric"]))
        require(min(polygon, gages2, fabric, original["archive_station_area_km2"],
                    original["archive_physical_area_km2"]) > 0, "A published drainage area is nonpositive.")
        rows[gauge] = {
            **original, "gauge_group": row["group_id"], "stratum": row["stratum"],
            "topography_outlet_lat": float(row["gauge_lat"]), "topography_outlet_lon": float(row["gauge_lon"]),
            "archived_huc_matches_daymet_entry": original["huc"] == members[gauge]["huc02"],
            "outlet_coordinates_match_topography": (original["archive_lat"], original["archive_lon"]) ==
                                                   (float(row["gauge_lat"]), float(row["gauge_lon"])),
            "polygon_km2": polygon, "gages2_km2": gages2, "fabric_km2": fabric,
            "fabric_minus_gages2_fraction": (fabric - gages2) / gages2,
            "regional_minus_native_fraction": (original["regional_hru_component_area_sum_km2"] - polygon) / polygon,
            "outlet_outside_native_polygon": geometry["outlet_outside_native_polygon"],
            "outlet_distance_m": geometry["outlet_distance_to_polygon_m"],
            "small_or_dominant_cell": geometry["small_basin_or_dominant_cell"],
            "largest_cell_weight": geometry["largest_cell_weight"], "native_geometry_valid": True,
            "grid_coverage_fraction": geometry["coverage_fraction"],
        }
    receipt = {"status": "archived_metadata_verified", "freeze_sha256": freeze_sha, "sources": sources, "rows": rows,
               "raw_archive_sha256": source["archive_identity"]["sha256"],
               "native_projection_sha256": digest(PROJECTION), "protected_time_series_members_opened": 0,
               "daymet_header_audit": "pending_authorized_predictor_extraction"}
    rel = [abs(row["regional_minus_native_fraction"]) for row in rows.values()]
    checks = Counter()
    for row in rows.values():
        checks["matching_outlet_coordinates"] += row["outlet_coordinates_match_topography"]
        checks["matching_daymet_archive_huc"] += row["archived_huc_matches_daymet_entry"]
        checks["fabric_gages2_area_flags"] += abs(row["fabric_minus_gages2_fraction"]) > .10
        checks["outlet_outside_flags"] += row["outlet_outside_native_polygon"]
    return {"status": receipt["status"], "receipt": RECEIPT, "sha256": write_json(RECEIPT, receipt),
            "catchments": len(rows), "max_relative_component_sum_difference": max(rel), "checks": dict(checks),
            "protected_time_series_members_opened": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(archive_report(args.freeze_sha256), indent=2))
