import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_baseline_fit import keys_digest
from colab_stage_04_s2_score import PREDICTORS, score_match
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules


@unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S2 scoring")
class S2ScoreTests(unittest.TestCase):
    def test_restricted_dates_rebuild_one_q95_and_match_all_contrasts(self):
        first = date(1999, 1, 2)
        dates = [first + i * eda.DAY for i in range(425)]
        retained = dates[15:]
        identifier = {"design": "spatial", "fold": "S1", "gauge_id": "00000001"}
        key = tuple(identifier.values())
        role = {
            **identifier, "group_id": "g1", "stratum": "humid", "population_B_scoring_member": "True",
            "target_first": first.isoformat(), "target_last": dates[-1].isoformat(),
            "predictor_target_first": retained[0].isoformat(), "predictor_target_last": retained[-1].isoformat(),
            "predictor_keys": str(len(retained)),
        }

        def predictions(day, median, a, b):
            return {
                **identifier, "target_date_label": day.isoformat(), "issue_date_label": (day - eda.DAY).isoformat(),
                "regional_reference_mm_day": str(median),
                "B1_raw_mm_day": str(a), "B2_raw_mm_day": str(b), "B1_mm_day": str(max(0, a)),
                "B2_mm_day": str(max(0, b)),
            }

        full = {
            day: rules.Observation(100 if i < 15 else (10 + i / 10 if i % 14 == 7 else 1), "A")
            for i, day in enumerate(dates)
        }
        original = {key: {**rules.scoring_support(full), "predictor_keys": str(len(dates))}}
        expected = rules.scoring_support({day: full[day] for day in retained})
        scored = [{**predictions(day, 4, 3, 5), "discharge_qc": value.quality,
                   "observed_mm_day": value.depth if day in retained else "excluded"}
                  for day, value in full.items()]
        gauge_audit = {key: {"predictor_keys": str(len(retained)), "A_days": str(len(retained)), "estimated_A_e_days": "0"}}
        digest = keys_digest((key[-1], day.isoformat()) for day in retained)
        fold_audit = {key[:2]: {"available_key_sha256": digest, "A_only_key_sha256": digest}}

        def score():
            rows = {"matched_90": iter([predictions(day, 2, 2, 3) for day in retained]),
                    "alternative": iter([predictions(day, 2, -1, 7) for day in retained])}
            return score_match([role], rows, scored, gauge_audit, fold_audit, original, 0)

        parts, events, coverage, negatives = score()
        self.assertEqual(set(parts), PREDICTORS.keys())
        self.assertEqual(coverage[0]["observed_Q95_mm_day"], expected["observed_Q95_mm_day"])
        self.assertNotEqual(coverage[0]["observed_Q95_mm_day"], original[key]["observed_Q95_mm_day"])
        self.assertGreater(len(events["history_B1"]), 0)
        for slices in parts.values():
            self.assertEqual([part.dates for part in slices], [part.dates for part in parts["history_B1"]])
            self.assertEqual([part.peak_dates for part in slices], [part.peak_dates for part in parts["history_B1"]])
        fixed = results.basin_result(parts["source_fixed_90"][:1], "S1")
        history = results.basin_result(parts["history_B1"][:1], "S1")
        self.assertEqual(fixed["B1_MAE"], results.basin_result(parts["training_support_B1"][:1], "S1")["B1_MAE"])
        self.assertAlmostEqual(history["B2_MAE"], sum(full[d].depth for d in retained) / len(retained))
        self.assertEqual(next(row for row in negatives if row["arm"] == "alternative_B1")["scored_raw_negatives"],
                         len(retained))
        fold_audit[key[:2]]["A_only_key_sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "A_only observed keys"):
            score()
