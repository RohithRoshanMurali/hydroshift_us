import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s4_score import join_predictions, only_population_b, score_keys
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules


class S4ScoreTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S4 scoring")
    def test_a_baseline_and_b_refit_use_only_common_b_observations(self):
        first = date(2001, 1, 2)
        dates = [first + i * eda.DAY for i in range(35)]
        key = ("spatial", "S4", "00000001")
        identity = dict(zip(("design", "fold", "gauge_id"), key, strict=True))
        role = {**identity, "stratum": "semi_arid", "group_id": "g1",
                "target_first": first.isoformat(), "target_last": dates[-1].isoformat(),
                "predictor_target_first": first.isoformat(), "predictor_target_last": dates[-1].isoformat(),
                "predictor_keys": str(len(dates))}
        outside_b = {**identity, "gauge_id": "00000003"}
        observations = {day: rules.Observation(1, "A") for day in dates[:-1]}
        coverage = rules.scoring_support(observations)
        audit = {k: str(v) if v is not None else "" for k, v in coverage.items()}
        audit["predictor_keys"] = role["predictor_keys"]

        def row(day, median, daymet, pardig):
            return {**identity, "issue_date_label": (day - eda.DAY).isoformat(), "target_date_label": day.isoformat(),
                    "regional_reference_mm_day": str(median), "B1_raw_mm_day": str(daymet), "B1_mm_day": str(daymet),
                    "B2_raw_mm_day": str(pardig), "B2_mm_day": str(pardig)}

        baseline = [row(day, 1, 2, 3) for day in dates]
        refitted = [row(day, 7, 4, 6) for day in dates]
        scored = [{**r, "observed_mm_day": "1", "discharge_qc": "A", "above_Q95": "False"} for r in baseline[:-1]]

        def score():
            joined = join_predictions(refitted, [outside_b, *baseline], [outside_b, *scored], {key[-1]}, 0)
            return score_keys(joined, {key: role}, {key: audit})

        parts, _, covered, negatives = score()
        self.assertEqual(covered[0]["reference_days"], 34)
        self.assertTrue(all(r["predictor_keys"] == 35 and r["scored_cases"] == 34 for r in negatives))
        expected = {
            "refit_median": (0, 0, 6),
            "refit_Daymet": (0, 1, 3),
            "refit_PARDIG": (0, 2, 5),
            "source_A_fit_on_B": (0, 1, 2),
            "source_B_refit_on_B": (6, 3, 5),
        }
        for name, values in expected.items():
            summary = results.basin_result(parts[name][:1], "S4")
            self.assertEqual(tuple(summary[k] for k in ("reference_MAE", "B1_MAE", "B2_MAE")), values)
        scored[0]["B1_mm_day"] = "20"
        with self.assertRaisesRegex(ValueError, "scored A predictions differ"):
            score()

    def test_scoring_summary_has_one_population_label(self):
        rows = [{"population": "A"}, {"population": "B_subset"}, {"gauge_id": "00000001"}]
        self.assertEqual(list(only_population_b(rows)), [{"population": "B"}, {"gauge_id": "00000001"}])
