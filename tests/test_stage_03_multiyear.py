import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_03_benchmark_2004 import save_checkpoint  # noqa: E402
from colab_stage_03_multiyear_2000_2004 import (  # noqa: E402
    DAYMET_FIELDS, DATES, END, FIRST, GAUGES, build_table, extract_new, summarize,
)
from src.data.multiyear_coverage import (  # noqa: E402
    DAY, RAIN_FIELDS, add_history_availability, continuous_intervals, extraction_windows, integrate_basin_dates, minute,
)


class MultiYearTests(unittest.TestCase):
    def test_full_and_shift_only_edges_keep_distinct_variant_availability(self):
        label = date(2003, 9, 9)
        start = minute(label)
        minutes = range(start + 90, start + 1440 + 480 + 15, 15)
        rows = integrate_basin_dates(label, label + DAY, minutes, [[2.0] * len(minutes)], [1.0], -8)
        self.assertIsNone(rows[0]["pardig_right_mm"])
        self.assertIsNone(rows[0]["pardig_trapezoid_mm"])
        self.assertEqual(rows[0]["pardig_local_standard_mm"], 48.0)
        self.assertEqual(rows[0]["local_minimum_valid_area_fraction"], 1.0)

        minutes = range(start + 15, start + 1440 + 480 + 15, 15)
        rows = integrate_basin_dates(label, label + DAY, minutes, [[2.0] * len(minutes)], [1.0], -8)
        self.assertEqual(rows[0]["pardig_right_mm"], 48.0)
        self.assertEqual(rows[0]["pardig_valid_right_frames_of_96"], 96)
        self.assertIsNone(rows[0]["pardig_trapezoid_mm"])

    def test_intervals_only_join_verified_adjacent_frames_and_skip_reused_dates(self):
        start = minute(FIRST)
        bounds = [(start, start + 1425), (start + 1440, start + 2880 + 480),
                  (start + 4320 + 90, start + 5760 + 480)]
        runs = continuous_intervals(bounds)
        self.assertEqual(len(runs), 2)
        windows = extraction_windows(runs, FIRST, FIRST + 4 * DAY, {FIRST}, 480)
        self.assertEqual([(first, end) for first, end, _, _ in windows],
                         [(FIRST + DAY, FIRST + 2 * DAY), (FIRST + 3 * DAY, FIRST + 4 * DAY)])
        self.assertEqual(windows[1][2], start + 4320 + 90)
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            continuous_intervals([(0, 45), (45, 90)])

    def test_history_resets_after_missing_precipitation_and_missing_dates(self):
        rows = []
        for offset in (0, 1, 2, 4, 5):
            row = {"date_label": FIRST + offset * DAY, "daymet_weather_complete": True}
            row.update({field: None if offset == 1 else 0.0 for field in RAIN_FIELDS})
            rows.append(row)
        add_history_availability(rows)
        self.assertEqual([r["daymet_history_days"] for r in rows], [1, 2, 3, 1, 2])
        self.assertEqual([r["common_utc_history_days"] for r in rows], [1, 0, 1, 1, 2])

    def test_merge_preserves_missing_weather_exact_targets_and_year_scope(self):
        daymet = {label: (12, 0.0) for label in DATES}
        weather = {gauge: {label: dict.fromkeys(DAYMET_FIELDS, 0.0) for label in DATES} for gauge in GAUGES}
        flows = {label: (1.0, "A") for label in [*DATES, END]}
        del flows[FIRST + DAY]
        camels = {gauge: (1e6, daymet, flows) for gauge in GAUGES}
        rain = {(gauge, label): dict.fromkeys(RAIN_FIELDS, 0.0)
                for gauge in GAUGES for label in (FIRST, FIRST + DAY, END - DAY)}
        rows = build_table(rain, camels, weather)
        report = summarize(rows, {"missing_coordinate_objects": [{"key": "time/c/2"}]})
        self.assertEqual(len(rows), 9135)
        self.assertEqual(report["calendar"]["expected_within_block_pairs"], 9130)
        self.assertEqual(report["coverage"]["eligible_within_block_pairs"], 5)
        self.assertEqual(len(report["exact_next_day_pairs_with_rain_unavailable_on_target_label"]), 5)
        self.assertEqual(rows[0]["target_date_label"], FIRST + DAY)
        self.assertFalse(rows[0]["target_discharge_present"])
        self.assertFalse(rows[0]["eligible_within_block"])
        self.assertFalse(rows[len(DATES) - 1]["eligible_within_block"])
        self.assertEqual(rows[len(DATES) - 1]["target_date_label"], END)
        self.assertTrue(rows[len(DATES) - 1]["target_discharge_present"])
        with self.assertRaisesRegex(ValueError, "duplicate basin key"):
            summarize([*rows, rows[0]], {"missing_coordinate_objects": []})

    def test_restart_reopens_committed_shard_without_reading_tiles(self):
        gauge = GAUGES[0]
        first, end = FIRST, FIRST + DAY
        window = (first, end, minute(first), minute(end))
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            digest = "a" * 64
            with self.assertRaisesRegex(ValueError, "could not find"):
                extract_new(None, None, {"basins": [{"gauge_id": gauge}]}, None,
                            [window], directory, digest, {}, resume_only=True)
            path = directory / f"{first}_{end}" / f"{gauge}.json"
            save_checkpoint(path, digest, {"gauge_id": gauge, "rows": [{"date_label": first.isoformat()}]})
            result = {}
            extract_new(None, None, {"basins": [{"gauge_id": gauge}]}, None,
                        [window], directory, digest, result, resume_only=True)
            self.assertEqual(result["reused_shards"], 1)
            self.assertEqual(result["built_shards"], 0)
            self.assertEqual(result["checkpoint_bytes"], path.stat().st_size)
