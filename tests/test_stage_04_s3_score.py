import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s3_score import join_predictions, score_keys, source_interaction
from src.data import development_profile as eda
from src.evaluation import development_scoring as rules


@unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S3 scoring")
class S3ScoreTests(unittest.TestCase):
    def test_terrain_comparison_reuses_strict_high_flow_and_observation_masks(self):
        first = date(2001, 1, 2)
        dates = [first + i * eda.DAY for i in range(390)]
        key = ("spatial", "S1", "00000001")
        identity = dict(zip(("design", "fold", "gauge_id"), key, strict=True))
        role = {**identity, "group_id": "g1", "stratum": "humid", "population_B_scoring_member": "True",
                "target_first": first.isoformat(), "target_last": dates[-1].isoformat(),
                "predictor_target_first": first.isoformat(), "predictor_target_last": dates[-1].isoformat(),
                "predictor_keys": str(len(dates))}
        depths = {day: float(10 + i) if i % 12 == 6 else 1.0 for i, day in enumerate(dates)}
        missing = dates[5]
        observations = {day: rules.Observation(depth, "A") for day, depth in depths.items() if day != missing}
        audited = rules.scoring_support(observations)
        expected = {k: "" if value is None else str(value) for k, value in audited.items()}
        expected["predictor_keys"] = role["predictor_keys"]

        def prediction(day, a, b):
            return {
                **identity, "target_date_label": day.isoformat(), "issue_date_label": (day - eda.DAY).isoformat(),
                "regional_reference_mm_day": "2", "B1_raw_mm_day": str(a), "B2_raw_mm_day": str(b),
                "B1_mm_day": str(max(a, 0)), "B2_mm_day": str(max(b, 0)),
            }

        baseline = [prediction(day, depth + 1, depth + 2) for day, depth in depths.items()]
        candidate = [prediction(day, depth + 3, depth + 7 if day != missing else -2) for day, depth in depths.items()]
        scored = [{**row, "observed_mm_day": depths[day], "discharge_qc": "A",
                   "above_Q95": str(depths[day] > audited["observed_Q95_mm_day"])}
                  for row, day in zip(baseline, dates, strict=True) if day != missing]

        def run():
            joined = join_predictions(candidate, baseline, iter(scored), 0)
            return score_keys(joined, {key: role}, {key: expected})

        parts, events, coverage, negatives = run()
        self.assertEqual(coverage[0]["reference_days"], len(dates) - 1)
        self.assertGreater(len(events["terrain_removal_B1"]), 0)
        self.assertEqual(len(events["terrain_removal_B1"]), len(events["terrain_removal_B2"]))
        self.assertEqual(negatives[-1]["predictor_raw_negatives"], 1)
        self.assertEqual(negatives[-1]["scored_raw_negatives"], 0)
        intervals = list(source_interaction(parts["terrain_removal_B1"], parts["terrain_removal_B2"], {
            "bootstrap_calendar_block_days": [30, 60], "bootstrap_draws": 2000, "bootstrap_seed": 20261209,
        }))
        self.assertTrue(intervals)
        self.assertEqual({row["point"] for row in intervals}, {3.0})
        scored[0]["above_Q95"] = "True"
        with self.assertRaisesRegex(ValueError, "Q95 mask changed"):
            run()

    def test_join_rejects_a_changed_regional_median(self):
        row = {"design": "spatial", "fold": "S1", "gauge_id": "00000001",
               "target_date_label": "2001-01-02", "issue_date_label": "2001-01-01", "regional_reference_mm_day": "1"}
        with self.assertRaisesRegex(ValueError, "regional median differs"):
            list(join_predictions([{**row, "regional_reference_mm_day": "2"}], [row], iter(()), 0))
