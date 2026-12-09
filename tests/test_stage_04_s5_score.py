import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s5_score import compare_evaluation_masks, join_predictions, quality_inventory, score_keys
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules


class S5ScoreTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S5 scoring")
    def test_a_only_evaluation_keeps_primary_threshold_and_removes_estimated_days(self):
        first = date(2001, 1, 2)
        dates = [first + i * eda.DAY for i in range(400)]
        key = ("spatial", "S1", "00000001")
        identity = dict(zip(("design", "fold", "gauge_id"), key, strict=True))
        role = {**identity, "stratum": "humid", "group_id": "g1", "population_B_scoring_member": "True",
                "target_first": first.isoformat(), "target_last": dates[-1].isoformat(),
                "predictor_target_first": first.isoformat(), "predictor_target_last": dates[-1].isoformat(),
                "predictor_keys": str(len(dates))}
        observations = {
            day: rules.Observation(10.0 + i, "A:e") if i % 11 == 6 else rules.Observation(1.0, "A")
            for i, day in enumerate(dates)
        }
        expected = rules.scoring_support(observations)
        audit = {k: str(v) if v is not None else "" for k, v in expected.items()}
        audit["predictor_keys"] = role["predictor_keys"]

        def row(day, daymet, pardig):
            return {**identity, "issue_date_label": (day - eda.DAY).isoformat(), "target_date_label": day.isoformat(),
                    "regional_reference_mm_day": "2", "B1_raw_mm_day": str(daymet), "B1_mm_day": str(daymet),
                    "B2_raw_mm_day": str(pardig), "B2_mm_day": str(pardig)}

        fixed = [row(day, o.depth + 1, o.depth + 2) for day, o in observations.items()]
        refit = [row(day, o.depth + (4 if o.quality == "A:e" else 1), o.depth + 2) for day, o in observations.items()]
        scored = [{**r, "observed_mm_day": o.depth, "discharge_qc": o.quality,
                   "above_Q95": str(o.depth > expected["observed_Q95_mm_day"])}
                  for r, o in zip(fixed, observations.values(), strict=True)]
        parts, events, covered, _ = score_keys(join_predictions(refit, fixed, scored, {key[-1]}, 0), {key: role}, {key: audit})
        self.assertEqual(covered[0]["observed_Q95_mm_day"], expected["observed_Q95_mm_day"])
        self.assertGreater(covered[0]["primary_high_flow_days"], 0)
        self.assertEqual(covered[0]["A_only_high_flow_days"], 0)
        self.assertEqual({row["quality"] for row in events["training_quality_Daymet"]}, {"primary"})
        all_flow_parts = {p.meta["quality"]: p for p in parts["training_quality_Daymet"] if p.meta["flow"] == "all_flow"}
        self.assertEqual(results.basin_result([all_flow_parts["A_only"]], "S1")["delta_MAE_B2_minus_B1"], 0)
        self.assertGreater(results.basin_result([all_flow_parts["primary"]], "S1")["delta_MAE_B2_minus_B1"], 0)
        inventory = quality_inventory(covered)[0]
        self.assertEqual(inventory["observed_A_days"] + inventory["observed_A_estimated_days"], len(dates))

    def test_evaluation_mask_comparison_uses_fixed_configuration(self):
        key = {"design": "spatial", "population": "A", "flow": "all_flow", "scored_basins": 1, "complete_events_scored": 0}
        prior, summary = [], []
        for quality, days in (("primary", 50), ("A_only", 40)):
            group = {**key, "quality": quality, "scored_days": days}
            prior.append({**group, "reference_MAE_mean": "4", "B1_MAE_mean": "2", "B2_MAE_mean": "3"})
            summary.append({**group, "comparison": "source_baseline_training", "reference_MAE_mean": 4.0,
                            "comparator_MAE_mean": 2.0, "candidate_MAE_mean": 3.0})
            summary.append({**group, "comparison": "source_A_only_training", "reference_MAE_mean": 4.0,
                            "comparator_MAE_mean": 1.0 if quality == "A_only" else 2.0, "candidate_MAE_mean": 3.5})
        rows = list(compare_evaluation_masks(summary, prior))
        refit_daymet, = [r for r in rows if r["training_configuration"] == "source_A_only_training" and r["arm"] == "Daymet"]
        self.assertEqual((refit_daymet["primary_scored_days"], refit_daymet["A_only_scored_days"]), (50, 40))
        self.assertEqual(refit_daymet["A_only_minus_primary_MAE"], -1.0)
        summary[0]["comparator_MAE_mean"] = 2.1
        with self.assertRaisesRegex(ValueError, "fixed baseline MAE changed"):
            list(compare_evaluation_masks(summary, prior))
