"""Check the Stage 03 baseline against saved Stage 02 pilot artifacts."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from datetime import date, timedelta
from math import isclose, isfinite
from pathlib import Path

from colab_pardig_integration import (
    CADENCE_MINUTES, MINUTES_PER_DAY, WINDOW_DAYS, WINDOW_STARTS, check_synthetic,
)
from colab_pardig_pilot_extract import PILOT_GAUGES, write_report
from src.data.pilot_processing import TOLERANCE_MM, index_basin_dates, next_pilot_target


def check_synthetic_alignment():
    check_synthetic()
    start = "2004-02-28"
    gauge, other_gauge = "03049800", "02481510"
    rows = [
        {"gauge_id": row_gauge, "date_label": label, "window_start": window}
        for row_gauge, label, window in (
            (gauge, start, start), (gauge, "2004-02-29", start),
            (other_gauge, "2004-03-01", start), (gauge, "2004-03-02", start),
            (gauge, "2004-03-03", "2004-03-03"),
        )
    ]
    index = index_basin_dates(rows, "date_label", PILOT_GAUGES)
    offset = timedelta(days=1)
    if next_pilot_target(index, gauge, date(2004, 2, 28), offset) != rows[1]:
        raise ValueError("Synthetic leap year should pair February 28 with February 29.")
    if next_pilot_target(index, gauge, date(2004, 2, 29), offset) is not None:
        raise ValueError("Synthetic target lookup crossed a date gap or gauge.")
    if next_pilot_target(index, gauge, date(2004, 3, 2), offset) is not None:
        raise ValueError("Synthetic target lookup crossed a pilot window boundary.")
    try:
        index_basin_dates([rows[0], rows[0]], "date_label", PILOT_GAUGES)
    except ValueError:
        return
    raise ValueError("Synthetic duplicate key passed validation.")


def read_verified(path, expected_sha256):
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_sha256:
        raise ValueError(f"Saved Stage 02 input failed SHA-256 verification: {path.name}.")
    return payload


def check_pilot(root, paths, label_offset, diagnostics):
    tables = root / paths["outputs"] / "tables"
    comparison_path = tables / "stage_02_pilot_comparison.json"
    comparison_bytes = comparison_path.read_bytes()
    comparison = json.loads(comparison_bytes)
    table_path = root / paths["processed"] / "stage_02_pilot_published_dates.csv"
    extraction_path = tables / "stage_02_pardig_pilot_extract.json"
    if comparison["population"] != "development only" or comparison["table"] != str(table_path.relative_to(root)):
        raise ValueError("The comparison receipt does not identify the approved development pilot table.")
    table_bytes = read_verified(table_path, comparison["table_sha256"])
    extraction_sha = comparison["source_reports_sha256"]["pardig_pilot_extract"]
    extraction = json.loads(read_verified(extraction_path, extraction_sha))
    diagnostics["inputs_sha256"] = {
        str(comparison_path.relative_to(root)): hashlib.sha256(comparison_bytes).hexdigest(),
        str(table_path.relative_to(root)): comparison["table_sha256"],
        str(extraction_path.relative_to(root)): extraction_sha,
    }

    rows = index_basin_dates(
        csv.DictReader(io.StringIO(table_bytes.decode("utf-8"), newline="")), "date_label", PILOT_GAUGES,
    )
    pardig_rows = index_basin_dates((
        {**day, "gauge_id": basin["gauge_id"], "window_start": window["start_date_utc"]}
        for basin in extraction["basins"] for window in basin["windows"] for day in window["days"]
    ), "date_utc", PILOT_GAUGES)
    expected_windows = {
        (gauge, start + timedelta(days=day_index)): start.isoformat()
        for gauge in PILOT_GAUGES for start in WINDOW_STARTS for day_index in range(WINDOW_DAYS)
    }
    if rows.keys() != expected_windows.keys() or pardig_rows.keys() != expected_windows.keys():
        raise ValueError("Saved sources do not have the expected one-to-one pilot basin-date keys.")

    differences = []
    target_flags = Counter()
    excluded_targets = []
    frames_per_day = MINUTES_PER_DAY // CADENCE_MINUTES
    for key in sorted(expected_windows):
        gauge, predictor_date = key
        row, pardig = rows[key], pardig_rows[key]
        rain = float(row["daymet_precip_mm"] or "nan")
        right, trapezoid = (pardig[field] for field in ("pardig_right_mm", "pardig_trapezoid_mm"))
        if (
            row["window_start"] != expected_windows[key] or pardig["window_start"] != expected_windows[key]
            or row["daymet_row_present"] != "True" or row["discharge_row_present"] != "True"
            or not isfinite(rain) or rain < 0 or float(row["pardig_right_mm"]) != right
            or float(row["pardig_trapezoid_mm"]) != trapezoid
            or int(row["pardig_valid_right_frames_of_96"]) != frames_per_day
            or pardig["valid_right_frames_of_96"] != frames_per_day
            or float(row["pardig_minimum_valid_area_fraction"]) != 1.0
            or pardig["minimum_valid_area_fraction_at_right_endpoints"] != 1.0
        ):
            raise ValueError(f"Pilot window, join or endpoint coverage disagrees for {gauge} {predictor_date}.")
        difference = right - trapezoid
        edge_difference = CADENCE_MINUTES / 120 * (
            pardig["end_endpoint_rate_mm_h"] - pardig["start_endpoint_rate_mm_h"]
        )
        if not isclose(difference, edge_difference, rel_tol=0.0, abs_tol=TOLERANCE_MM):
            raise ValueError(f"Right-minus-trapezoid endpoint identity failed for {gauge} {predictor_date}.")
        differences.append(abs(difference))

        target = next_pilot_target(rows, gauge, predictor_date, label_offset)
        if target is None:
            excluded_targets.append({
                "gauge_id": gauge,
                "predictor_date_label": predictor_date.isoformat(),
                "target_date_label": (predictor_date + label_offset).isoformat(),
                "reason": "outside_verified_pilot_window",
            })
        else:
            flag = target["discharge_qc"]
            flow = float(target["discharge_ft3_s"] or "nan")
            if flag not in ("A", "A:e") or not isfinite(flow) or flow < 0:
                raise ValueError(f"Unusable saved target for {gauge} after predictor label {predictor_date}.")
            target_flags[flag] += 1

    diagnostics["baseline"] = {
        "distinct_development_gauges": len(PILOT_GAUGES),
        "matched_published_basin_dates": len(rows),
        "complete_saved_utc_endpoint_checks": len(differences),
        "max_absolute_right_minus_trapezoid_mm": max(differences),
        "dates_with_integration_difference_above_tolerance": sum(delta > TOLERANCE_MM for delta in differences),
        "integration_tolerance_mm": TOLERANCE_MM,
        "usable_nominal_next_day_pairs": sum(target_flags.values()),
        "target_discharge_flags": dict(target_flags),
        "predictor_dates_with_target_outside_pilot": excluded_targets,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-only", action="store_true", help="Skip pilot inputs and report writes.")
    args = parser.parse_args()
    if args.synthetic_only:
        check_synthetic_alignment()
        print("Synthetic alignment checks passed.")
        return

    import yaml

    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / "configs/project.yaml").read_text())
    paths = config["paths"]
    diagnostics = {
        "operation": "stage_03_pilot_alignment_check",
        "schema_version": 1,
        "alignment": "retrospective nominal calendar labels",
        "status": "passed",
    }
    try:
        timing = config["forecast"]
        if (
            timing["mode"] != "retrospective" or timing["time_basis"] != "nominal_calendar_labels"
            or timing["lead_days"] != 1 or timing["last_weather_day_relative_to_issue"] != 0
            or timing["issue_time_verified"] is not False
        ):
            raise ValueError("The project configuration does not match the approved nominal day design.")
        check_synthetic_alignment()
        diagnostics["synthetic_checks"] = "passed"
        check_pilot(root, paths, timedelta(days=timing["lead_days"]), diagnostics)
    except Exception as error:
        diagnostics["status"] = "failed"
        diagnostics["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        suffix = "_failure" if diagnostics["status"] == "failed" else ""
        output = root / paths["outputs"] / "tables" / f"stage_03_alignment_check{suffix}.json"
        write_report(output, diagnostics)
        print("Saved", output)
    print(json.dumps(diagnostics["baseline"], indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
