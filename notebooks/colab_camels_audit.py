"""Audit the two CAMELS-US source files for development gauge 03049800."""

import json
from calendar import isleap
from collections import Counter
from datetime import date, timedelta
from math import isfinite
from pathlib import Path

import yaml


GAUGE_ID = "03049800"
ARCHIVE_ROOT = Path("basin_dataset_public_v1p2")
DAYMET_FIELDS = (
    "Year", "Mnth", "Day", "Hr", "dayl(s)", "prcp(mm/day)",
    "srad(W/m2)", "swe(mm)", "tmax(C)", "tmin(C)", "vp(Pa)",
)
DISCHARGE_FIELDS = ("gauge_id", "year", "month", "day", "discharge_ft3_s", "qc_flag")
KNOWN_FLOW_FLAGS = {"A", "A:e", "M"}


def source_rows(lines, width, first_line):
    for number, line in enumerate(lines, start=first_line):
        fields = line.split()
        if len(fields) != width:
            raise ValueError(f"Source line {number} has {len(fields)} fields. Expected {width}.")
        yield fields


def audit_dates(dates):
    if not dates:
        raise ValueError("The source has no dated records.")
    counts = Counter(dates)
    first, last = min(counts), max(counts)
    expected = {first + timedelta(days=offset) for offset in range((last - first).days + 1)}
    missing = sorted(expected - counts.keys())
    duplicates = sorted(day for day, count in counts.items() if count > 1)
    return {
        "rows": len(dates),
        "first_date": first.isoformat(),
        "last_date": last.isoformat(),
        "duplicate_date_count": len(duplicates),
        "duplicate_date_examples": [day.isoformat() for day in duplicates[:5]],
        "missing_date_count": len(missing),
        "missing_date_examples": [day.isoformat() for day in missing[:5]],
        "out_of_order_pairs": sum(later < earlier for earlier, later in zip(dates, dates[1:])),
    }


def audit_daymet(source):
    lines = source.splitlines()
    if len(lines) < 5 or tuple(lines[3].split()) != DAYMET_FIELDS:
        raise ValueError("Unexpected Daymet header or empty Daymet records.")
    latitude, elevation, area = map(float, lines[:3])
    if not (isfinite(latitude) and -90 <= latitude <= 90 and isfinite(elevation) and isfinite(area) and area > 0):
        raise ValueError("Invalid Daymet metadata in the first three source lines.")

    dates, hours, weather = [], Counter(), []
    for fields in source_rows(lines[4:], len(DAYMET_FIELDS), first_line=5):
        year, month, day, hour = map(int, fields[:4])
        dates.append(date(year, month, day))
        hours[hour] += 1
        weather.append(tuple(map(float, fields[4:])))

    report = audit_dates(dates)
    source_dates = set(dates)
    leap_years = [year for year in range(min(dates).year, max(dates).year + 1) if isleap(year)]
    report.update({
        "source_columns": DAYMET_FIELDS,
        "gauge_latitude": latitude,
        "gauge_elevation_m": elevation,
        "basin_area_m2": area,
        "source_hour_counts": dict(sorted(hours.items())),
        "february_29_years_present": [year for year in leap_years if date(year, 2, 29) in source_dates],
        "leap_year_december_31_years_present": [year for year in leap_years if date(year, 12, 31) in source_dates],
        "nonfinite_values_by_field": {
            field: sum(not isfinite(row[index]) for row in weather)
            for index, field in enumerate(DAYMET_FIELDS[4:])
        },
        "suspect_sentinel_values_by_field": {
            field: sum(row[index] in (-999, -9999) for row in weather)
            for index, field in enumerate(DAYMET_FIELDS[4:])
        },
        "negative_precipitation_rows": sum(row[1] < 0 for row in weather),
        "zero_precipitation_rows": sum(row[1] == 0 for row in weather),
        "tmin_above_tmax_rows": sum(row[5] > row[4] for row in weather),
    })
    return report, source_dates


def audit_discharge(source, gauge_id):
    dates, flags, usable_dates = [], Counter(), set()
    qc_conflicts = nonfinite = other_negative = zero_observations = 0
    for source_id, year, month, day, raw_flow, flag in source_rows(
        source.splitlines(), len(DISCHARGE_FIELDS), first_line=1,
    ):
        if source_id != gauge_id:
            raise ValueError(f"Unexpected gauge ID {source_id!r}. Expected {gauge_id!r}.")
        flow_date = date(int(year), int(month), int(day))
        flow = float(raw_flow)
        dates.append(flow_date)
        flags[flag] += 1
        qc_conflicts += (flag == "M") != (flow == -999)
        nonfinite += not isfinite(flow)
        other_negative += flow < 0 and flow != -999
        if flag in ("A", "A:e") and isfinite(flow) and flow >= 0:
            usable_dates.add(flow_date)
            zero_observations += flow == 0

    report = audit_dates(dates)
    report.update({
        "source_columns": DISCHARGE_FIELDS,
        "gauge_id": gauge_id,
        "flag_counts": dict(sorted(flags.items())),
        "unexpected_flags": sorted(flags.keys() - KNOWN_FLOW_FLAGS),
        "missing_flag_sentinel_mismatches": qc_conflicts,
        "nonfinite_flow_rows": nonfinite,
        "negative_flow_rows_besides_sentinel": other_negative,
        "zero_flow_observations": zero_observations,
        "dates_with_measured_or_estimated_flow": len(usable_dates),
        "first_usable_date": min(usable_dates).isoformat() if usable_dates else None,
        "last_usable_date": max(usable_dates).isoformat() if usable_dates else None,
    })
    return report, set(dates), usable_dates


def main():
    project = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    raw = project / config["paths"]["camels_raw"] / ARCHIVE_ROOT
    daymet_file = raw / "basin_mean_forcing/daymet/05" / f"{GAUGE_ID}_lump_cida_forcing_leap.txt"
    discharge_file = raw / "usgs_streamflow/05" / f"{GAUGE_ID}_streamflow_qc.txt"
    daymet, daymet_dates = audit_daymet(daymet_file.read_text(encoding="ascii"))
    discharge, discharge_dates, usable_dates = audit_discharge(discharge_file.read_text(encoding="ascii"), GAUGE_ID)
    nominal_dates = {day for day in daymet_dates if 1999 <= day.year <= 2014}
    report = {
        "gauge_id": GAUGE_ID,
        "population": "development only",
        "daymet": daymet,
        "observed_discharge": discharge,
        "published_date_overlap_1999_2014": {
            "common_source_dates": len(nominal_dates & discharge_dates),
            "common_dates_with_measured_or_estimated_flow": len(nominal_dates & usable_dates),
            "purpose": "Source coverage check using dates as published. Daily accumulation window unresolved.",
        },
    }
    report_path = project / config["paths"]["outputs"] / "tables" / f"stage_02_camels_{GAUGE_ID}_audit.json"
    report_text = json.dumps(report, indent=2, allow_nan=False)
    report_path.write_text(report_text + "\n", encoding="utf-8")
    print("Saved audit", report_path)
    print(report_text)


if __name__ == "__main__":
    main()
