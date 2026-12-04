"""Retrieve and audit CAMELS source series for the five development gauges."""

import csv
import hashlib
import json
import re
import zlib
from datetime import date
from math import isfinite
from pathlib import Path
from time import perf_counter

import yaml

from colab_camels_audit import audit_daymet, audit_discharge
from colab_camels_readme import (
    ARCHIVE_ROOT, ARCHIVE_SIZE, ARCHIVE_URL, fetch_archive_range, fetch_camels_member, save_source,
)
from colab_pardig_pilot_extract import PILOT_GAUGES, write_report


INDEX_BYTES = 4 * 1024 * 1024


def verified_series(raw, member, size, archive_tail):
    path = raw / member
    sidecar = path.with_name(path.name + ".provenance.json")
    cached = path.is_file() and sidecar.is_file()
    if cached:
        contents = path.read_bytes()
        receipt = json.loads(sidecar.read_text())
    else:
        if archive_tail is None:
            raise FileNotFoundError(f"Missing cached CAMELS source or receipt for {member}.")
        contents, receipt = fetch_camels_member(archive_tail, member, size)
        save_source(member, contents, receipt)
    if (
        receipt["archive_member"] != member or receipt["source_url"] != ARCHIVE_URL
        or len(contents) != size or receipt["member_bytes"] != size
        or f"{zlib.crc32(contents):08x}" != receipt["member_crc32"]
        or hashlib.sha256(contents).hexdigest() != receipt["member_sha256"]
    ):
        raise ValueError(f"Source or receipt failed verification for {member}.")
    return contents.decode("ascii"), {
        "member": member, "cached": cached, "sha256": receipt["member_sha256"],
        "transfer_bytes_this_run": 0 if cached else receipt["transfer_bytes"],
    }


def pilot_audit(raw, tables, report):
    plan_path = tables / "stage_02_pardig_pilot_plan.json"
    plan_bytes = plan_path.read_bytes()
    plan = json.loads(plan_bytes)
    pardig = json.loads((tables / "stage_02_pardig_pilot_extract.json").read_text())
    if pardig["plan_sha256"] != hashlib.sha256(plan_bytes).hexdigest():
        raise ValueError("The pilot plan differs from the one used for PARDIG extraction.")
    if len(plan["basins"]) != 5 or {basin["gauge_id"] for basin in plan["basins"]} != PILOT_GAUGES:
        raise ValueError("Expected all five and only the five development gauges.")
    pilot_dates = {}
    for basin in pardig["basins"]:
        dates = [date.fromisoformat(day["date_utc"]) for window in basin["windows"] for day in window["days"]]
        if len(dates) != 28 or len(set(dates)) != len(dates):
            raise ValueError(f"Unexpected pilot dates for {basin['gauge_id']}.")
        pilot_dates[basin["gauge_id"]] = set(dates)
    if len(pardig["basins"]) != len(PILOT_GAUGES) or set(pilot_dates) != PILOT_GAUGES:
        raise ValueError("PARDIG pilot gauge IDs differ from the CAMELS pilot plan.")
    topography = raw / "camels_attributes_v2.0/camels_topo.txt"
    with topography.open(encoding="ascii", newline="") as source:
        area_records = {row["gauge_id"]: row for row in csv.DictReader(source, delimiter=";")}

    archive_tail = None
    for basin in plan["basins"]:
        gauge = basin["gauge_id"]
        sources = basin["source_members"]
        huc = sources["huc02"]
        if basin["population"] != "development only" or re.fullmatch(r"0[1-9]|1[0-8]", huc) is None:
            raise ValueError(f"Unexpected scope or HUC for {gauge}.")
        expected = {
            "daymet": f"{ARCHIVE_ROOT}/basin_mean_forcing/daymet/{huc}/{gauge}_lump_cida_forcing_leap.txt",
            "discharge": f"{ARCHIVE_ROOT}/usgs_streamflow/{huc}/{gauge}_streamflow_qc.txt",
        }
        series = {}
        for kind, required_path in expected.items():
            member, size = sources[kind]
            if member != required_path or not 0 < size <= 1024 * 1024:
                raise ValueError(f"Unexpected CAMELS member path or size for {gauge} {kind}.")
            path = raw / member
            if archive_tail is None and not (path.is_file() and path.with_name(path.name + ".provenance.json").is_file()):
                archive_tail, index_receipt = fetch_archive_range(ARCHIVE_SIZE - INDEX_BYTES, ARCHIVE_SIZE - 1)
                report["archive_index"] = index_receipt
            series[kind], receipt = verified_series(raw, member, size, archive_tail)
            report["series_sources"].append({"gauge_id": gauge, "kind": kind, **receipt})

        daymet, daymet_dates = audit_daymet(series["daymet"])
        flow, flow_dates, usable_flow = audit_discharge(series["discharge"], gauge)
        nominal_overlap = {day for day in daymet_dates & flow_dates if 1999 <= day.year <= 2014}
        sample = pilot_dates[gauge]
        areas = {
            "daymet_header": daymet["basin_area_m2"] / 1_000_000,
            "PARDIG_polygon": basin["polygon_area_km2"],
            "GAGES_II": float(area_records[gauge]["area_gages2"]),
            "geospatial_fabric": float(area_records[gauge]["area_geospa_fabric"]),
        }
        if any(not isfinite(area) or area <= 0 for area in areas.values()):
            raise ValueError(f"Missing or invalid reference area for {gauge}.")
        report["basins"].append({
            "gauge_id": gauge, "footprint": basin["footprint"], "areas_km2": areas,
            "polygon_minus_daymet_area_percent": 100 * (areas["PARDIG_polygon"] / areas["daymet_header"] - 1),
            "daymet": daymet, "observed_discharge": flow,
            "published_date_overlap_1999_2014": {
                "common_source_dates": len(nominal_overlap),
                "common_dates_with_usable_discharge": len(nominal_overlap & usable_flow),
            },
            "pilot_source_labels": {
                "expected": len(sample), "daymet_dates_present": len(sample & daymet_dates),
                "discharge_dates_present": len(sample & flow_dates), "dates_with_usable_discharge": len(sample & usable_flow),
                "dates_with_both_records_and_usable_discharge": len(sample & daymet_dates & usable_flow),
            },
        })


def main():
    root = Path(__file__).resolve().parents[1]
    paths = yaml.safe_load((root / "configs/project.yaml").read_text())["paths"]
    raw = root / paths["camels_raw"]
    tables = root / paths["outputs"] / "tables"
    report = {
        "purpose": "Development-only source audit. Matching labels do not establish daily temporal alignment.",
        "basins": [], "series_sources": [],
    }
    started = perf_counter()
    try:
        pilot_audit(raw, tables, report)
    except Exception as error:
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        report["completed_transfer_bytes"] = (
            report.get("archive_index", {}).get("transfer_bytes", 0)
            + sum(source["transfer_bytes_this_run"] for source in report["series_sources"])
        )
        suffix = "_failure" if "error" in report else ""
        path = tables / f"stage_02_camels_pilot_audit{suffix}.json"
        write_report(path, report)
        print("Saved CAMELS pilot audit", path)
    for basin in report["basins"]:
        sample = basin["pilot_source_labels"]
        print("Pilot", basin["gauge_id"], "Daymet dates", sample["daymet_dates_present"],
              "usable Q", sample["dates_with_usable_discharge"], "of", sample["expected"],
              "Daymet Hr", basin["daymet"]["source_hour_counts"],
              "polygon minus Daymet area (%)", round(basin["polygon_minus_daymet_area_percent"], 2))
    print("Completed transfer bytes", report["completed_transfer_bytes"])


if __name__ == "__main__":
    main()
