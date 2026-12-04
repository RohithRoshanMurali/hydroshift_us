"""Compare PARDIG-LR UTC days with fixed local-standard-time days in the pilot."""

import csv
import hashlib
import io
import json
from datetime import timedelta
from math import fsum, isclose
from pathlib import Path
from time import perf_counter

from colab_pardig_integration import (
    CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, ORIGIN_UTC, WINDOW_DAYS, weighted_basin_rate,
)
from colab_pardig_pilot_extract import PILOT_GAUGES, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_pilot_raw_audit import cached_pardig
from src.data.pilot_processing import (
    TOLERANCE_MM, index_basin_dates, integrate_window, next_pilot_target, verify_cell_weights,
)


# USGS station metadata and the US Naval Observatory offset table are linked in the alignment contract.
STANDARD_UTC_OFFSETS_H = {"02481510": -6, "03049800": -5, "06623800": -7, "09447800": -7, "12043000": -8}


def check_synthetic_windows():
    minutes = list(range(0, 2 * MINUTES_PER_DAY + 1, CADENCE_MINUTES))
    rates = [0.0] * len(minutes)
    coverage = [1.0] * len(minutes)
    rates[360 // CADENCE_MINUTES] = 8.0
    rates[1800 // CADENCE_MINUTES] = 12.0
    if integrate_window(minutes, rates, coverage, 0) != (2.0, 1.0):
        raise ValueError("Synthetic UTC day should include the first pulse only.")
    if integrate_window(minutes, rates, coverage, 360) != (3.0, 1.0):
        raise ValueError("Synthetic shifted day should exclude its start and include the ending pulse.")
    if integrate_window(minutes, rates, coverage, 1800) != (None, None):
        raise ValueError("Synthetic shifted archive edge should be missing.")
    rates[1800 // CADENCE_MINUTES] = None
    coverage[1800 // CADENCE_MINUTES] = 0.25
    if integrate_window(minutes, rates, coverage, 360) != (None, 0.25):
        raise ValueError("A missing required endpoint must leave a null shifted depth with recorded coverage.")


def compare_window(gauge, first_day, minutes, rates, coverage, saved):
    offset = STANDARD_UTC_OFFSETS_H[gauge]
    rows = []
    for day_index in range(WINDOW_DAYS):
        label = first_day + timedelta(days=day_index)
        utc_start = (label - ORIGIN_DATE).days * MINUTES_PER_DAY
        local_start = utc_start - offset * 60
        local_end = local_start + MINUTES_PER_DAY
        utc, _ = integrate_window(minutes, rates, coverage, utc_start)
        expected_utc = float(saved[gauge, label]["pardig_right_mm"])
        if utc is None or not isclose(utc, expected_utc, rel_tol=0, abs_tol=TOLERANCE_MM):
            raise ValueError(f"Recomputed UTC baseline differs for {gauge} {label}.")
        local, local_coverage = integrate_window(minutes, rates, coverage, local_start)
        next_day = timedelta(days=1)
        target = next_pilot_target(saved, gauge, label, next_day)
        if local_end > minutes[-1]:
            reason = "shifted_end_outside_verified_utc_window"
        elif local is None:
            reason = "incomplete_shifted_endpoint_coverage"
        elif target is None:
            reason = "nominal_target_outside_verified_pilot_window"
        else:
            reason = None
        rows.append({
            "date_label": label.isoformat(),
            "target_date_label": (label + next_day).isoformat(),
            "target_within_pilot": target is not None,
            "local_standard_window_start_utc": (ORIGIN_UTC + timedelta(minutes=local_start)).isoformat(),
            "local_standard_window_end_utc": (ORIGIN_UTC + timedelta(minutes=local_end)).isoformat(),
            "utc_right_mm": utc,
            "local_standard_right_mm": local,
            "local_minimum_valid_area_fraction": local_coverage,
            "local_minus_utc_mm": None if local is None else local - utc,
            "exclusion_reason": reason,
        })
    return rows


def peak(rows, field):
    depth = max((row[field] for row in rows), default=None)
    return {"depth_mm": depth, "dates": sorted(row["date_label"] for row in rows if depth > 0 and row[field] == depth)}


def summarize_window(rows):
    eligible = [row for row in rows if row["exclusion_reason"] is None]
    differences = [abs(row["local_minus_utc_mm"]) for row in eligible]
    return {
        "common_basin_dates": len(eligible),
        "excluded_dates": {row["date_label"]: row["exclusion_reason"] for row in rows if row["exclusion_reason"]},
        "changed_depth_dates": sum(delta > TOLERANCE_MM for delta in differences),
        "utc_total_mm": fsum(row["utc_right_mm"] for row in eligible) if eligible else None,
        "local_standard_total_mm": fsum(row["local_standard_right_mm"] for row in eligible) if eligible else None,
        "mean_absolute_change_mm": fsum(differences) / len(differences) if differences else None,
        "max_absolute_change_mm": max(differences, default=None),
        "utc_peak": peak(eligible, "utc_right_mm"),
        "local_standard_peak": peak(eligible, "local_standard_right_mm"),
    }


def run_sensitivity(root, paths, report):
    tables = root / paths["outputs"] / "tables"
    raw_audit = json.loads((tables / "stage_03_pilot_raw_audit.json").read_bytes())
    if raw_audit["status"] != "passed" or set(STANDARD_UTC_OFFSETS_H) != PILOT_GAUGES:
        raise ValueError("A passed raw audit and five approved station offsets are required.")
    alignment = json.loads(read_verified(tables / "stage_03_alignment_check.json", raw_audit["alignment_report_sha256"]))
    comparison_path = tables / "stage_02_pilot_comparison.json"
    comparison_sha = alignment["inputs_sha256"][str(comparison_path.relative_to(root))]
    comparison = json.loads(read_verified(comparison_path, comparison_sha))
    hashes = comparison["source_reports_sha256"]
    plan = json.loads(read_verified(tables / "stage_02_pardig_pilot_plan.json", hashes["pardig_pilot_plan"]))
    extraction = json.loads(read_verified(tables / "stage_02_pardig_pilot_extract.json", hashes["pardig_pilot_extract"]))
    table = read_verified(root / comparison["table"], comparison["table_sha256"])
    saved = index_basin_dates(
        csv.DictReader(io.StringIO(table.decode("utf-8"), newline="")), "date_label", PILOT_GAUGES,
    )
    report["input_sha256"] = {"alignment_report": raw_audit["alignment_report_sha256"], "comparison_report": comparison_sha,
                              "published_dates": comparison["table_sha256"], **hashes}
    report["station_utc_offset_hours"] = STANDARD_UTC_OFFSETS_H
    check_synthetic_windows()
    report["synthetic_checks"] = "passed"

    windows, cell_series = cached_pardig(root / paths["pardig_raw"], tables, plan, extraction, report)
    for basin in plan["basins"]:
        gauge = basin["gauge_id"]
        verify_cell_weights(basin)
        indices = [(cell["latitude_index"], cell["longitude_index"]) for cell in basin["cell_weights"]]
        weights = [cell["weight"] for cell in basin["cell_weights"]]
        for slot, (first_day, minutes, _) in enumerate(windows):
            frames = zip(*(cell_series[key][slot] for key in indices), strict=True)
            rates, coverage = zip(*(weighted_basin_rate(frame, weights) for frame in frames), strict=True)
            rows = compare_window(gauge, first_day, minutes, rates, coverage, saved)
            report["windows"].append({"gauge_id": gauge, "window_start_label": first_day.isoformat(),
                                      "summary": summarize_window(rows), "daily": rows})

    summaries = [window["summary"] for window in report["windows"]]
    compared = sum(len(window["daily"]) for window in report["windows"])
    if compared != len(saved):
        raise ValueError("Sensitivity did not reconstruct all saved UTC pilot days.")
    report["counts"] = {
        "verified_utc_basin_dates": compared,
        "common_basin_dates": sum(item["common_basin_dates"] for item in summaries),
        "excluded_basin_dates": sum(len(item["excluded_dates"]) for item in summaries),
        "changed_depth_dates": sum(item["changed_depth_dates"] for item in summaries),
        "max_absolute_change_mm": max((item["max_absolute_change_mm"] for item in summaries
                                       if item["max_absolute_change_mm"] is not None), default=None),
        "archive_download_bytes": 0,
    }


def main():
    import yaml

    root = Path(__file__).resolve().parents[1]
    paths = yaml.safe_load((root / "configs/project.yaml").read_text())["paths"]
    report = {"operation": "stage_03_window_sensitivity", "schema_version": 1, "status": "passed",
              "interpretation": "Sensitivity to a fixed standard-time convention. Historical observation windows unverified.",
              "tiles": [], "windows": []}
    started = perf_counter()
    try:
        run_sensitivity(root, paths, report)
    except Exception as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        suffix = "_failure" if report["status"] == "failed" else ""
        output = root / paths["outputs"] / "tables" / f"stage_03_window_sensitivity{suffix}.json"
        write_report(output, report)
        print("Saved", output)
    print(json.dumps({"status": report["status"], **report["counts"], "wall_seconds": report["wall_seconds"]}, indent=2))


if __name__ == "__main__":
    main()
