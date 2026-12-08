"""Calendar coverage and rainfall integration for the cache-only extension."""

from collections import Counter
from datetime import timedelta

from src.data.pilot_processing import (
    CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, integrate_rates, weighted_basin_rate,
)


DAY = timedelta(days=1)
RAIN_FIELDS = ("pardig_right_mm", "pardig_trapezoid_mm", "pardig_local_standard_mm")
QUALITY_FIELDS = ("pardig_valid_right_frames_of_96", "pardig_minimum_valid_area_fraction",
                  "local_minimum_valid_area_fraction")
HISTORY_LENGTHS = (30, 90, 180, 365)


def minute(label):
    return (label - ORIGIN_DATE).days * MINUTES_PER_DAY


def calendar_labels(first, end):
    return [first + i * DAY for i in range((end - first).days)]


def continuous_intervals(intervals):
    """Combine only adjacent inclusive coordinate ranges."""
    runs = []
    for first, last in sorted(intervals):
        if last < first or (runs and first <= runs[-1][1]):
            raise ValueError("Overlapping or reversed coordinate ranges.")
        if runs and first == runs[-1][1] + CADENCE_MINUTES:
            runs[-1] = (runs[-1][0], last)
        else:
            runs.append((first, last))
    return runs


def extraction_windows(runs, first, end, reused_labels, latest_shift_minutes):
    """Return only new dates with a potentially complete daily integration."""
    windows = []
    for run_first, run_last in runs:
        run_windows = []
        first_label = max(first, ORIGIN_DATE + (run_first // MINUTES_PER_DAY) * DAY)
        end_label = min(end, ORIGIN_DATE + (run_last // MINUTES_PER_DAY) * DAY)
        dates = [label for label in calendar_labels(first_label, end_label) if label not in reused_labels
                 and minute(label) + latest_shift_minutes + CADENCE_MINUTES >= run_first]
        for label in dates:
            if run_windows and label == run_windows[-1][1]:
                start_label, _, start_minute, _ = run_windows.pop()
            else:
                start_label, start_minute = label, max(minute(label), run_first)
            stop_minute = min(minute(label + DAY) + latest_shift_minutes, run_last)
            run_windows.append((start_label, label + DAY, start_minute, stop_minute))
        windows.extend(run_windows)
    return windows


def integrate_basin_dates(first, end, minutes, cell_series, weights, offset_hours):
    """Integrate each complete variant. Keep unavailable depths null."""
    rates, area = zip(*(weighted_basin_rate(frame, weights) for frame in zip(*cell_series, strict=True)), strict=True)
    if len(rates) != len(minutes) or any(b - a != CADENCE_MINUTES for a, b in zip(minutes, minutes[1:])):
        raise ValueError("Basin rates need matched, continuous quarter-hour coordinates.")

    def daily_depth(start):
        stop = start + MINUTES_PER_DAY
        if start + CADENCE_MINUTES < minutes[0] or stop > minutes[-1]:
            return None, None, None, None
        left = (start - minutes[0]) // CADENCE_MINUTES
        right = (stop - minutes[0]) // CADENCE_MINUTES + 1
        values = list(rates[max(0, left):right])
        if left < 0:
            values.insert(0, None)
        utc_right, trapezoid = integrate_rates(range(start, stop + CADENCE_MINUTES, CADENCE_MINUTES), values, start, stop)
        count = sum(value is not None for value in values[1:])
        return utc_right, trapezoid, count, min(area[max(0, left + 1):right])

    rows = []
    for label in calendar_labels(first, end):
        start = minute(label)
        utc_right, trapezoid, count, utc_area = daily_depth(start)
        shifted, _, _, shifted_area = daily_depth(start - offset_hours * 60)
        rows.append(dict(zip(("date_label", *RAIN_FIELDS, *QUALITY_FIELDS),
                             (label.isoformat(), utc_right, trapezoid, shifted, count, utc_area, shifted_area), strict=True)))
    return rows


def add_history_availability(rows):
    """Count calendar-contiguous days ending at each predictor label."""
    runs = Counter()
    previous = None
    for row in rows:
        label = row["date_label"]
        if previous is not None and label != previous + DAY:
            runs.clear()
        previous = label
        common_weather = row["daymet_weather_complete"]
        for name, available in {
            "daymet": common_weather,
            "common_utc": common_weather and row["pardig_right_mm"] is not None,
            "common_all_windows": common_weather and all(row[field] is not None for field in RAIN_FIELDS),
        }.items():
            runs[name] = runs[name] + 1 if available else 0
            row[f"{name}_history_days"] = runs[name]
