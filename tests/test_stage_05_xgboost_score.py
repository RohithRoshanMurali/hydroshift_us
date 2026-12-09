import csv
import io
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_05_xgboost_score import CASE_COLUMNS, COMPARISONS, join_predictions, score_rows, summarize_negatives
from src.evaluation import development_scoring as rules


def candidate_rows(day, observed=1.0, quality="A", raw=-0.5):
    key = {"design": "spatial", "fold": "S1", "gauge_id": "00000001",
           "issue_date_label": (day - timedelta(days=1)).isoformat(), "target_date_label": day.isoformat()}
    ridge = {**key, "regional_reference_mm_day": "1", "B1_mm_day": "1", "B2_mm_day": "2",
             "B1_raw_mm_day": "1", "B2_raw_mm_day": "2"}
    xgboost = {**key, "E1_mm_day": str(max(0.0, raw)), "E1_raw_mm_day": str(raw),
               "E2_mm_day": "3", "E2_raw_mm_day": "3"}
    fixed = {**ridge, "observed_mm_day": str(observed), "discharge_qc": quality, "above_Q95": "False"}
    return xgboost, ridge, fixed


class MatchedScoringTests(unittest.TestCase):
    def test_join_preserves_predictor_keys_missing_observations_and_comparator_values(self):
        first = date(2010, 1, 1)
        xgb, ridge, fixed = candidate_rows(first)
        xgb2, ridge2, fixed2 = candidate_rows(first + timedelta(days=1))
        rows = list(join_predictions([xgb, xgb2], [ridge, ridge2], [fixed2], 0.0))
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0][-1])
        self.assertEqual(rows[1][-1], fixed2)
        self.assertEqual(rows[1][2], {"reference": 1.0, "B1": 1.0, "B2": 2.0, "E1": 0.0, "E2": 3.0})
        with self.assertRaisesRegex(ValueError, "keys or issue dates differ"):
            list(join_predictions([xgb2], [ridge], [], 0.0))
        with self.assertRaisesRegex(ValueError, "invalid clipping"):
            list(join_predictions([{**xgb, "E1_mm_day": "1"}], [ridge], [], 0.0))
        with self.assertRaisesRegex(ValueError, "verified observation has no matched"):
            list(join_predictions([xgb2], [ridge2], [fixed], 0.0))

    def test_common_events_quality_masks_and_raw_negative_magnitudes(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("NumPy unavailable")
        first = date(2010, 1, 1)
        days = [first + timedelta(days=i) for i in range(400)]
        observations = {day: rules.Observation(float(10 + i) if i % 15 == 4 else 1.0, "A:e" if i == 49 else "A")
                        for i, day in enumerate(days)}
        coverage = rules.scoring_support(observations)
        threshold = coverage["observed_Q95_mm_day"]
        self.assertEqual(coverage["primary_high_flow_support"], "supported")
        source = [candidate_rows(day, obs.depth, obs.quality, raw=-0.5 if i in (0, 49) else 2)
                  for i, (day, obs) in enumerate(observations.items())]
        xgb, ridge, fixed = zip(*source, strict=True)
        for row, obs in zip(fixed, observations.values(), strict=True):
            row["above_Q95"] = str(obs.depth > threshold)
        role = {"design": "spatial", "fold": "S1", "gauge_id": "00000001", "stratum": "semi_arid", "group_id": "g1",
                "population_B_scoring_member": "True", "target_first": first.isoformat(), "target_last": days[-1].isoformat(),
                "predictor_target_first": first.isoformat(), "predictor_target_last": days[-1].isoformat(), "predictor_keys": "400"}
        key = ("spatial", "S1", "00000001")
        audit = {key: {name: "" if value is None else str(value) for name, value in coverage.items()}}
        output = io.StringIO()
        parts, events, _, negatives = score_rows(join_predictions(xgb, ridge, fixed, 0.0), {key: role}, audit, csv.writer(output))
        self.assertEqual(tuple(parts), COMPARISONS)
        self.assertTrue(all(len(value) == 4 for value in parts.values()))
        reference_windows = {(e["quality"], e["event_first"], e["event_last"]) for e in events["E2", "E1"]}
        self.assertTrue(reference_windows)
        self.assertTrue(all({(e["quality"], e["event_first"], e["event_last"]) for e in value} == reference_windows
                            for value in events.values()))
        written = list(csv.reader(io.StringIO(output.getvalue())))
        self.assertEqual((len(written), len(written[0])), (400, len(CASE_COLUMNS)))
        summaries = summarize_negatives(negatives)
        for quality, count in (("predictor", 2), ("primary", 2), ("A_only", 1)):
            row = next(item for item in summaries if item["arm"] == "E1" and item["quality"] == quality
                       and item["population"] == "B_subset")
            self.assertEqual(row["raw_negative_count"], count)
            self.assertEqual(row["raw_negative_magnitude_sum_mm_day"], 0.5 * count)


if __name__ == "__main__":
    unittest.main()
