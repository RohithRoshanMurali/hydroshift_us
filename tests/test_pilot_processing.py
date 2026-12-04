import json
import unittest
from datetime import date, timedelta

from src.data.pilot_processing import (
    CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, compare_rows, discharge_depth, index_basin_dates, inspect_days,
    integrate_rates, integrate_window, merge_basin, next_pilot_target, validate_timestamps, verify_cell_weights,
    weighted_basin_rate,
)


class SpatialChecks(unittest.TestCase):
    def test_weighted_rates_distinguish_dry_and_missing_area(self):
        weights = [0.25, 0.75]
        self.assertEqual(weighted_basin_rate([0, 8], weights), (6.0, 1.0))
        self.assertEqual(weighted_basin_rate([0, 0], weights), (0.0, 1.0))
        for invalid_rate in (None, float("nan"), -1):
            with self.subTest(invalid_rate=invalid_rate):
                self.assertEqual(weighted_basin_rate([0, invalid_rate], weights), (None, 0.25))

    def test_saved_overlap_areas_reject_wrong_weights(self):
        basin = {
            "gauge_id": "00000001", "polygon_area_km2": 1, "intersected_grid_cells": 2,
            "grid_coverage_fraction": 1,
            "cell_weights": [{"area_m2": 250_000, "weight": 0.25}, {"area_m2": 750_000, "weight": 0.75}],
        }
        self.assertEqual(verify_cell_weights(basin), 1.0)
        basin["cell_weights"][0]["weight"] = 0.3
        with self.assertRaisesRegex(ValueError, "overlaps and weights disagree"):
            verify_cell_weights(basin)


class TimeChecks(unittest.TestCase):
    def test_endpoint_rule_and_missing_depth(self):
        minutes = [0, 15, 30, 45, 60]
        self.assertEqual(integrate_rates(minutes, [0, 0, 0, 0, 8], 0, 60), (2.0, 1.0))
        self.assertEqual(integrate_rates(minutes, [None, 2, 2, 2, 2], 0, 60), (2.0, None))
        self.assertEqual(integrate_rates(minutes, [0, 0, None, 0, 0], 0, 60), (None, None))

    def test_cadence_check_rejects_duplicate_or_missing_times(self):
        for invalid_minutes in ([0, 15, 15, 30, 45, 60], [0, 15, 45, 60], [1, 16, 31, 46, 61]):
            with self.subTest(minutes=invalid_minutes), self.assertRaises(ValueError):
                validate_timestamps(invalid_minutes, invalid_minutes[0], invalid_minutes[-1])

    def test_shifted_day_stays_in_verified_range(self):
        minutes = list(range(0, 2 * MINUTES_PER_DAY + 1, CADENCE_MINUTES))
        rates = [0.0] * len(minutes)
        coverage = [1.0] * len(minutes)
        rates[360 // CADENCE_MINUTES] = 8.0
        rates[1800 // CADENCE_MINUTES] = 12.0
        self.assertEqual(integrate_window(minutes, rates, coverage, 0), (2.0, 1.0))
        self.assertEqual(integrate_window(minutes, rates, coverage, 360), (3.0, 1.0))
        self.assertEqual(integrate_window(minutes, rates, coverage, 1800), (None, None))

    def test_utc_diagnostics_are_serializable_and_track_incomplete_area(self):
        day = date(2004, 2, 29)
        start = (day - ORIGIN_DATE).days * MINUTES_PER_DAY
        minutes = range(start, start + MINUTES_PER_DAY + 1, CADENCE_MINUTES)
        cell_series = [[1.0] * len(minutes), [1.0] * len(minutes)]
        result = inspect_days(day, minutes, cell_series, [0.25, 0.75], window_days=1)
        self.assertEqual(result["days"][0]["pardig_right_mm"], 24.0)

        cell_series[1][1] = None
        result = inspect_days(day, minutes, cell_series, [0.25, 0.75], window_days=1)
        row = result["days"][0]
        self.assertIsNone(row["pardig_right_mm"])
        self.assertIsNone(row["pardig_trapezoid_mm"])
        self.assertEqual(row["valid_right_frames_of_96"], 95)
        self.assertEqual(row["minimum_valid_area_fraction_at_right_endpoints"], 0.25)
        self.assertEqual(result["rate_limits"]["nonfinite_cell_samples"], 1)
        self.assertEqual(json.loads(json.dumps(row, allow_nan=False)), row)


class JoinChecks(unittest.TestCase):
    def test_index_rejects_invalid_scope_and_duplicate_keys(self):
        row = {"gauge_id": "00000001", "date_label": "2004-02-29"}
        with self.assertRaisesRegex(ValueError, "duplicate basin key"):
            index_basin_dates([row, row], "date_label", {"00000001"})
        with self.assertRaisesRegex(ValueError, "Invalid"):
            index_basin_dates([row], "date_label", {"00000002"})

    def test_target_join_preserves_gauge_window_and_leap_day(self):
        gauge, other = "00000001", "00000002"
        label = date(2004, 2, 28)
        offset = timedelta(days=1)
        rows = [
            {"gauge_id": gauge, "date_label": "2004-02-28", "window_start": "2004-02-28"},
            {"gauge_id": gauge, "date_label": "2004-02-29", "window_start": "2004-02-28"},
            {"gauge_id": other, "date_label": "2004-03-01", "window_start": "2004-02-28"},
            {"gauge_id": gauge, "date_label": "2004-03-02", "window_start": "2004-02-28"},
            {"gauge_id": gauge, "date_label": "2004-03-03", "window_start": "2004-03-03"},
        ]
        index = index_basin_dates(rows, "date_label", {gauge, other})
        self.assertEqual(next_pilot_target(index, gauge, label, offset), rows[1])
        self.assertIsNone(next_pilot_target(index, gauge, label + offset, offset))
        self.assertIsNone(next_pilot_target(index, gauge, date(2004, 3, 2), offset))

    def test_merge_preserves_valid_zeros_and_missing_source_rows(self):
        first, second = date(2004, 2, 28), date(2004, 2, 29)
        windows = [{"start_date_utc": first.isoformat(), "days": [
            {"date_utc": first.isoformat(), "pardig_right_mm": 0.0, "pardig_trapezoid_mm": 0.0,
             "valid_right_frames_of_96": 96, "minimum_valid_area_fraction_at_right_endpoints": 1.0},
            {"date_utc": second.isoformat(), "pardig_right_mm": None, "pardig_trapezoid_mm": None,
             "valid_right_frames_of_96": 95, "minimum_valid_area_fraction_at_right_endpoints": 0.25},
        ]}]
        rows = merge_basin("00000001", windows, {first: (12, 0.0)}, {first: (0.0, "A"), second: (None, "M")},
                           1_000_000, window_starts=(first,), window_days=2)
        self.assertEqual(rows[0]["daymet_precip_mm"], 0.0)
        self.assertEqual(rows[0]["flow_depth_mm_day_using_daymet_area"], 0.0)
        self.assertFalse(rows[1]["daymet_row_present"])
        self.assertTrue(rows[1]["discharge_row_present"])
        self.assertEqual(rows[1]["discharge_qc"], "M")
        self.assertIsNone(rows[1]["flow_depth_mm_day_using_daymet_area"])
        self.assertAlmostEqual(discharge_depth(1, 1_000_000), 2.4465755455488, places=12)

    def test_quality_check_returns_counts_and_rejects_zero_for_missing(self):
        key = "00000001", date(2004, 2, 28)
        rebuilt = {key: {"pardig_right_mm": 2.0, "discharge_ft3_s": None}}
        self.assertEqual(compare_rows(rebuilt, {key: {"pardig_right_mm": "2.0", "discharge_ft3_s": ""}}),
                         {"matched_basin_dates": 1})
        with self.assertRaisesRegex(ValueError, "discharge_ft3_s"):
            compare_rows(rebuilt, {key: {"pardig_right_mm": "2.0", "discharge_ft3_s": "0"}})
