import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s6_era import distribution_tables, frozen_cases, period_slice
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules


class S6EraTests(unittest.TestCase):
    def test_march_target_uses_issue_and_history_labels_separately(self):
        marker = date(2014, 3, 1)
        end = date(2014, 12, 31)
        periods = {"2014_Mar_Dec": (marker, end)}
        key = ("2014_Mar_Dec", "spatial", "A", "primary")
        targets = [marker, marker + eda.DAY, marker + 90 * eda.DAY]
        samples = {key: [(day, float(i), float(i + 1)) for i, day in enumerate(targets)]}
        rain, timing = distribution_tables(samples, periods, marker, 90)
        found = next(r for r in timing if (r["design"], r["population"], r["quality"]) == key[1:])
        self.assertEqual(found["histories_starting_before_target_period"], 2)
        for field in ("histories_wholly_before_vintage_marker", "histories_crossing_vintage_marker",
                      "histories_on_or_after_vintage_marker"):
            self.assertEqual(found[field], 1)
        self.assertEqual(found["first_target"], "2014-03-01")
        self.assertEqual(found["earliest_weather"], (marker - 90 * eda.DAY).isoformat())
        self.assertEqual(found["latest_issue"], (targets[-1] - eda.DAY).isoformat())
        self.assertEqual(next(r for r in rain if r["source"] == "PARDIG-LR minus Daymet"
                              and (r["design"], r["population"], r["quality"]) == key[1:])["mean"], 1)
        self.assertTrue(all(r["matched_cases"] == 0 for r in timing if r["design"] == "temporal"))

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S6 scoring")
    def test_era_scoring_keeps_original_q95_reference_and_excludes_crossing_event(self):
        first = date(2008, 1, 1)
        last = first + 90 * eda.DAY
        peaks = [first + 4 * i * eda.DAY for i in range(21)]
        observations = {
            first + i * eda.DAY: rules.Observation(10 if first + i * eda.DAY in peaks else 1, "A")
            for i in range(-1, 91)
        }
        values = {day: (o.depth, 2, 3, 4) for day, o in observations.items()}
        raw = dict.fromkeys(observations, (False, False))
        events, _ = rules.event_windows(observations, set(peaks))
        meta = {"design": "spatial", "fold": "S1", "gauge_id": "00000001"}
        records = {("primary", r["event_first"], r["event_last"]): r for r, _, _ in results.peak_records(meta, events, values)}
        _, detail, slices, retained = period_slice(
            (observations, values, set(peaks), raw), events, records, (first, last), (first, last), "primary", meta, 600)
        self.assertEqual(detail["Q95_exceedances_in_era"], 21)
        self.assertEqual(detail["complete_events_crossing_era_boundary"], 1)
        self.assertEqual(detail["complete_events_scored"], 20)
        self.assertEqual(slices[1].support, "supported")
        self.assertEqual(retained[0]["event_first"], (peaks[1] - eda.DAY).isoformat())
        _, shorter, _, _ = period_slice(
            (observations, values, set(peaks), raw), events, records, (first, last), (first, last), "primary", meta, 350)
        self.assertEqual(shorter["high_flow_support"], "short_reference")
        self.assertEqual(shorter["complete_events_scored"], 0)

    def test_rejects_changed_frozen_high_flow_flag(self):
        day = date(2008, 4, 1)
        row = {"target_date_label": day.isoformat(), "issue_date_label": (day - eda.DAY).isoformat(),
               "observed_mm_day": "8", "discharge_qc": "A", "above_Q95": "False"}
        with self.assertRaisesRegex(ValueError, "Invalid frozen case"):
            frozen_cases([row], {day}, {"observed_Q95_mm_day": "7.5"}, ("spatial", "S1", "00000001"))
