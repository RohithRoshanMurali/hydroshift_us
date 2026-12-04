import sys
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_03_monthly_2000 import DAYS, FIRST, month_grid, summarize, window_statistics  # noqa: E402
from colab_pardig_pilot_extract import PILOT_GAUGES
from src.data.pilot_processing import ORIGIN_UTC


class MonthlyJuly2000Tests(unittest.TestCase):
    def test_month_and_shift_padding_fit_the_two_existing_coordinate_objects(self):
        grid = month_grid()
        self.assertEqual(len(grid), 3009)
        self.assertEqual((ORIGIN_UTC + timedelta(minutes=grid[0])).isoformat(), "2000-07-01T00:00:00+00:00")
        self.assertEqual((ORIGIN_UTC + timedelta(minutes=grid[-1])).isoformat(), "2000-08-01T08:00:00+00:00")
        self.assertEqual((grid[0] // (54_786 * 15), grid[-1] // (54_786 * 15)), (0, 1))

    def test_monthly_pair_accounting_retains_august_targets_separately(self):
        gauges = []
        previous = {"gauges": []}
        for gauge in sorted(PILOT_GAUGES):
            rows = []
            for offset in range(DAYS):
                label = FIRST + timedelta(days=offset)
                rows.append({"gauge_id": gauge, "date_label": label.isoformat(),
                             "target_date_label": (label + timedelta(days=1)).isoformat(),
                             "window_start": FIRST.isoformat(), "daymet_precip_mm": 1.0, "pardig_right_mm": 1.0,
                             "pardig_local_standard_mm": 1.0, "discharge_ft3_s": 2.0, "discharge_qc": "A",
                             "target_discharge_ft3_s": 3.0, "target_discharge_qc": "A", "eligible_common_next_day_pair": True})
            gauges.append({"gauge_id": gauge, "rows": rows, "counts": {"actual_basin_days": len(rows)},
                           "source_rate_diagnostics_utc": {}, "polygon_coverage": 1.0, "native_cells": 1})
            previous["gauges"].append({"rows": [{**row, "window_start": "2000-07-23"} for row in rows[22:25]]})
        report = {}
        rows = summarize(gauges, previous, report)
        self.assertEqual(len(rows), 155)
        self.assertEqual(report["counts"]["eligible_within_july_pairs"], 150)
        self.assertEqual(report["counts"]["eligible_july_to_august_pairs"], 5)
        self.assertEqual(report["short_batch_reproduction"]["both_labels_in_july_23_to_25"], 10)
        self.assertEqual(report["short_batch_reproduction"]["pairs_targeting_july_26"], 5)
        self.assertEqual(report["window_sensitivity"]["common_pardig_basin_days"], 155)
        self.assertTrue(all(row["target_date_label"] == "2000-08-01" for row in report["july_to_august_pairs"]))
        gauges[0]["rows"][0]["date_label"] = gauges[0]["rows"][1]["date_label"]
        with self.assertRaisesRegex(ValueError, "Missing or duplicated July daily keys"):
            summarize(gauges, previous, {})

    def test_window_sensitivity_measures_depth_changes_without_target_selection(self):
        data = [{"utc_right_mm": 1.0, "local_standard_right_mm": 4.0, "local_minus_utc_mm": 3.0},
                {"utc_right_mm": 5.0, "local_standard_right_mm": 4.0, "local_minus_utc_mm": -1.0}]
        stats = window_statistics(data)
        self.assertEqual(stats["common_pardig_basin_days"], 2)
        self.assertEqual(stats["changed_basin_days"], 2)
        self.assertEqual(stats["mean_absolute_change_mm"], 2.0)
        self.assertEqual(stats["mean_signed_change_mm"], 1.0)
        self.assertEqual(stats["largest_absolute_daily_change"], data[0])
