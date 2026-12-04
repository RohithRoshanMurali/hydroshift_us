"""Deterministic hydrological processing for the retrospective pilot."""

from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from math import fsum, isclose, isfinite


ORIGIN_DATE = date(1999, 1, 1)
ORIGIN_UTC = datetime(1999, 1, 1, tzinfo=timezone.utc)
WINDOW_STARTS = (date(2004, 7, 1), date(2010, 7, 1))
WINDOW_DAYS = 14
MINUTES_PER_DAY = 1440
CADENCE_MINUTES = 15
RATE_CAP_MM_H = 75.0
CAP_TOLERANCE_MM_H = 0.00001
TOLERANCE_MM = 1e-9
METRES_PER_FOOT = 0.3048
SECONDS_PER_DAY = 86_400


def validate_timestamps(minutes, start_minute, end_minute):
    """Require both endpoints and one frame for each 15-minute slot."""
    if len(minutes) == 0 or minutes[0] != start_minute or minutes[-1] != end_minute:
        raise ValueError("Source times do not include the exact expected start and end.")
    for previous, current in pairwise(minutes):
        if current - previous != CADENCE_MINUTES:
            raise ValueError(f"Expected 15 minutes between source times {previous} and {current}.")
    if end_minute <= start_minute or start_minute % CADENCE_MINUTES:
        raise ValueError("Integration requires a positive window on the 15-minute grid.")


def weighted_basin_rate(cell_rates_mm_h, weights):
    """Return a rate and valid-area fraction for one timestamp."""
    if len(cell_rates_mm_h) != len(weights) or not weights:
        raise ValueError("Cell rates and basin weights must match and be nonempty.")
    if any(not isfinite(weight) or weight <= 0 for weight in weights) or not isclose(fsum(weights), 1):
        raise ValueError("Basin weights must be positive and sum to one.")
    valid = [rate is not None and isfinite(rate) and rate >= 0 for rate in cell_rates_mm_h]
    if not all(valid):
        return None, fsum(weight for weight, usable in zip(weights, valid) if usable)
    return fsum(rate * weight for rate, weight in zip(cell_rates_mm_h, weights)), 1.0


def integrate_rates(minutes, rates_mm_h, start_minute, end_minute):
    """Return depths in mm using right endpoints and a trapezoidal sensitivity."""
    validate_timestamps(minutes, start_minute, end_minute)
    if len(rates_mm_h) != len(minutes):
        raise ValueError("Expected one basin rate per source timestamp.")
    usable = [rate is not None and isfinite(rate) and rate >= 0 for rate in rates_mm_h]
    intervals_h = [(current - previous) / 60 for previous, current in pairwise(minutes)]
    right = None
    trapezoid = None
    if all(usable[1:]):
        right = fsum(rate * hours for rate, hours in zip(rates_mm_h[1:], intervals_h))
    if all(usable):
        trapezoid = fsum(
            (rate_before + rate_after) / 2 * hours
            for (rate_before, rate_after), hours in zip(pairwise(rates_mm_h), intervals_h)
        )
    return right, trapezoid


def inspect_days(start_day, minutes, cell_series, weights, *, window_days=WINDOW_DAYS):
    """Check a run of UTC days and return depths, coverage and source-rate diagnostics."""
    start_minute = (start_day - ORIGIN_DATE).days * MINUTES_PER_DAY
    validate_timestamps(minutes, start_minute, start_minute + window_days * MINUTES_PER_DAY)
    if not cell_series or any(len(series) != len(minutes) for series in cell_series):
        raise ValueError("Each basin cell must supply one rate per source timestamp.")
    frame_rates = list(zip(*cell_series, strict=True))
    basin_rates, coverage = zip(*(weighted_basin_rate(rates, weights) for rates in frame_rates))
    days, wet_examples = [], []
    for day_index in range(window_days):
        day = start_day + timedelta(days=day_index)
        start = (day - ORIGIN_DATE).days * MINUTES_PER_DAY
        offset = day_index * (MINUTES_PER_DAY // CADENCE_MINUTES)
        slots = slice(offset, offset + 97)
        day_minutes, day_rates = minutes[slots], basin_rates[slots]
        right, trapezoid = integrate_rates(day_minutes, day_rates, start, start + MINUTES_PER_DAY)
        days.append({
            "date_utc": day.isoformat(),
            "pardig_right_mm": right,
            "pardig_trapezoid_mm": trapezoid,
            "valid_right_frames_of_96": sum(rate is not None for rate in day_rates[1:]),
            "minimum_valid_area_fraction_at_right_endpoints": min(coverage[slots][1:]),
            "start_endpoint_rate_mm_h": day_rates[0],
            "end_endpoint_rate_mm_h": day_rates[-1],
        })
        for frame in range(offset + 1, offset + 97):
            if basin_rates[frame] is not None and basin_rates[frame] > 0 and basin_rates[frame - 1] is not None:
                wet_examples.append((basin_rates[frame], frame))
    sample = None
    if wet_examples:
        _, frame = max(wet_examples)
        previous, current = minutes[frame - 1:frame + 1]
        right, trapezoid = integrate_rates([previous, current], basin_rates[frame - 1:frame + 1], previous, current)
        sample = {
            "start_utc": (ORIGIN_UTC + timedelta(minutes=previous)).isoformat(),
            "end_utc": (ORIGIN_UTC + timedelta(minutes=current)).isoformat(),
            "interval_minutes": int(current - previous),
            "cell_weights": weights,
            "cell_rates_mm_h_at_start": frame_rates[frame - 1],
            "cell_rates_mm_h_at_end": frame_rates[frame],
            "basin_rates_mm_h_at_endpoints": basin_rates[frame - 1:frame + 1],
            "right_mm": right,
            "trapezoid_mm": trapezoid,
        }
    finite_rates = [rate for series in cell_series for rate in series if rate is not None and isfinite(rate)]
    limits = {
        "max_cell_rate_mm_h": max(finite_rates, default=None),
        "negative_cell_samples": sum(rate < 0 for rate in finite_rates),
        "nonfinite_cell_samples": sum(len(series) for series in cell_series) - len(finite_rates),
        "cell_samples_at_reported_cap": sum(abs(rate - RATE_CAP_MM_H) <= CAP_TOLERANCE_MM_H for rate in finite_rates),
        "cell_samples_above_reported_cap": sum(rate > RATE_CAP_MM_H + CAP_TOLERANCE_MM_H for rate in finite_rates),
    }
    return {"days": days, "positive_interval_example": sample, "rate_limits": limits}


def integrate_window(minutes, rates, coverage, start):
    """Integrate a 24-hour UTC interval on verified quarter-hour coordinates."""
    end = start + MINUTES_PER_DAY
    if start < minutes[0] or end > minutes[-1]:
        return None, None
    first = bisect_left(minutes, start)
    last = bisect_left(minutes, end)
    slots = slice(first, last + 1)
    right, _ = integrate_rates(minutes[slots], rates[slots], start, end)
    return right, min(coverage[first + 1:last + 1])


def index_basin_dates(rows, label_field, allowed_gauges):
    """Index source rows by the canonical string gauge ID and Gregorian date."""
    index = {}
    for row in rows:
        gauge, raw_label = row["gauge_id"], row[label_field]
        label = date.fromisoformat(raw_label)
        key = gauge, label
        if gauge not in allowed_gauges or label.isoformat() != raw_label or key in index:
            raise ValueError(f"Invalid or duplicate basin key {gauge!r}, {raw_label!r}.")
        index[key] = row
    return index


def next_pilot_target(index, gauge, predictor_date, label_offset):
    """Look up the exact successor only within the same verified window."""
    predictor = index[gauge, predictor_date]
    target = index.get((gauge, predictor_date + label_offset))
    if target is None or target["window_start"] != predictor["window_start"]:
        return None
    return target


def discharge_depth(flow_ft3_s, area_m2):
    return flow_ft3_s * METRES_PER_FOOT**3 * SECONDS_PER_DAY * 1000 / area_m2


def merge_basin(gauge, windows, daymet, discharge, area_m2, *,
                window_starts=WINDOW_STARTS, window_days=WINDOW_DAYS):
    """Join daily inputs by source date and retain flags and missing rows."""
    if [window["start_date_utc"] for window in windows] != [start.isoformat() for start in window_starts]:
        raise ValueError(f"Unexpected PARDIG window labels for {gauge}.")
    rows = []
    for window, window_start in zip(windows, window_starts):
        labels = [date.fromisoformat(pardig["date_utc"]) for pardig in window["days"]]
        if labels != [window_start + timedelta(days=offset) for offset in range(window_days)]:
            raise ValueError(f"Duplicate, missing, or out-of-order PARDIG dates for {gauge} in {window_start}.")
        for label, pardig in zip(labels, window["days"]):
            hour, rain = daymet.get(label, (None, None))
            flow, flag = discharge.get(label, (None, None))
            rows.append({
                "gauge_id": gauge,
                "date_label": label.isoformat(),
                "window_start": window_start.isoformat(),
                "pardig_right_mm": pardig["pardig_right_mm"],
                "pardig_trapezoid_mm": pardig["pardig_trapezoid_mm"],
                "pardig_valid_right_frames_of_96": pardig["valid_right_frames_of_96"],
                "pardig_minimum_valid_area_fraction": pardig["minimum_valid_area_fraction_at_right_endpoints"],
                "daymet_precip_mm": rain,
                "daymet_source_hour": hour,
                "daymet_row_present": label in daymet,
                "discharge_ft3_s": flow,
                "discharge_qc": flag,
                "discharge_row_present": label in discharge,
                "flow_depth_mm_day_using_daymet_area": None if flow is None else discharge_depth(flow, area_m2),
                "daymet_area_m2": area_m2,
            })
    return rows


def verify_cell_weights(basin):
    """Check the saved overlap areas and return the basin coverage fraction."""
    cells = basin["cell_weights"]
    areas = [cell["area_m2"] for cell in cells]
    polygon_area = basin["polygon_area_km2"] * 1_000_000
    if not all(isfinite(area) and area > 0 for area in [polygon_area, *areas]):
        raise ValueError(f"Invalid grid or polygon area for {basin['gauge_id']}.")
    total_overlap = fsum(areas)
    coverage = total_overlap / polygon_area
    if (
        len(cells) != basin["intersected_grid_cells"]
        or not isclose(coverage, 1, rel_tol=0, abs_tol=0.001)
        or not isclose(coverage, basin["grid_coverage_fraction"], rel_tol=0, abs_tol=1e-9)
        or any(not isclose(cell["weight"], area / total_overlap, rel_tol=0, abs_tol=1e-12)
               for cell, area in zip(cells, areas, strict=True))
    ):
        raise ValueError(f"Saved grid overlaps and weights disagree for {basin['gauge_id']}.")
    return coverage


def compare_rows(rebuilt, saved):
    calculated_depth_fields = {"pardig_right_mm", "pardig_trapezoid_mm", "flow_depth_mm_day_using_daymet_area"}
    if rebuilt.keys() != saved.keys():
        raise ValueError("Rebuilt pilot keys differ from the saved published-date table.")
    for key, row in rebuilt.items():
        if row.keys() != saved[key].keys():
            raise ValueError("Rebuilt pilot columns differ from the saved published-date table.")
        for field, value in row.items():
            reference = saved[key][field]
            if isinstance(value, float) and reference and field in calculated_depth_fields:
                matches = isclose(value, float(reference), rel_tol=0.0, abs_tol=TOLERANCE_MM)
            else:
                matches = ("" if value is None else str(value)) == reference
            if not matches:
                raise ValueError(f"Rebuilt pilot value differs for {key} in {field}.")
    return {"matched_basin_dates": len(rebuilt)}
