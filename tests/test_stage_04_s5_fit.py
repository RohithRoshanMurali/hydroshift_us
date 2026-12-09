import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s5_fit import fit_fold, keys_digest, training_quality_support
from src.models.development_baselines import BasinFeatures, role_keys


class S5FitTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S5 fitting")
    def test_estimated_labels_are_excluded_and_regional_median_is_frozen(self):
        import numpy as np

        first, last = "2001-04-02", "2001-04-04"
        gauges = ("00000001", "00000002", "00000003")

        def role(gauge):
            return {"gauge_id": gauge, "target_first": first, "target_last": last,
                    "predictor_target_first": first, "predictor_target_last": last, "predictor_keys": "3"}

        roles = {"train": [role(g) for g in gauges[:2]], "validation": [role(gauges[-1])]}
        train, held = role_keys(roles["train"]), role_keys(roles["validation"])
        selected = [train[0], train[2]]
        audits = {
            "train": {
                "predictor_key_sha256": keys_digest(train), "predictor_keys": "6",
                "available_key_sha256": keys_digest(train[:5]), "A_only_key_sha256": keys_digest(selected),
                "A_days": "2", "estimated_A_e_days": "3", "gauges_with_A_labels": "1",
            },
            "validation": {"predictor_key_sha256": keys_digest(held), "predictor_keys": "3"},
        }
        control = {"prediction_key_sha256": keys_digest(held), "training_key_sha256": keys_digest(train[:5]),
                   "prediction_keys": "3", "training_predictor_keys": "6", "training_scored_keys": "5",
                   "reference_mm_day": 8.0}
        features = {g: BasinFeatures(date.fromisoformat(first), {
            "B1": np.array([[1.0, 4.0], [2.0, 5.0], [3.0, 6.0]]),
            "B2": np.array([[3.0, 4.0], [6.0, 5.0], [9.0, 6.0]]),
        }) for g in gauges}
        inventory = [{"B1_source": "daymet", "B2_source": "pardig"}, {"B1_source": "weather", "B2_source": "weather"}]
        options = {"target_quality": ["A"], "ridge_penalty": 0.01, "constant_feature_scale": 1.0}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "labels.csv"
            from src.data.development_profile import FLOW

            path.write_text(f"gauge_id,date_label,{FLOW},discharge_qc,discharge_row_present\n"
                            "00000001,2001-04-02,1,A,True\n00000001,2001-04-03,100,A:e,True\n"
                            "00000001,2001-04-04,3,A,True\n00000002,2001-04-02,90,A:e,True\n"
                            "00000002,2001-04-03,110,A:e,True\n00000002,2001-04-04,,M,True\n"
                            "00000003,2001-04-02,held-out-row-not-opened\n")
            models, raw, predicted, fitted_keys, counts, _, _ = fit_fold(path, roles, features, inventory, options, audits, control)
            self.assertEqual(fitted_keys, selected)
            self.assertEqual(predicted, held)
            self.assertEqual(counts, {"00000001": 2})
            self.assertEqual({m.intercept for m in models.values()}, {2.0})
            self.assertEqual(raw["regional_reference"].tolist(), [8.0] * len(held))
            audits["train"]["A_only_key_sha256"] = keys_digest(train[:2])
            with self.assertRaisesRegex(ValueError, "frozen A-only training keys"):
                fit_fold(path, roles, features, inventory, options, audits, control)

    def test_gauge_inventory_counts_only_removal_of_estimated_labels(self):
        key = {"design": "spatial", "fold": "S1", "gauge_id": "00000001"}
        old = {**key, "training_A": "20", "training_A_estimated": "10", "training_predictor_keys": "36",
               "weight_per_training_day": "0.03333333333333333"}
        new = {**key, "training_A": 20, "training_A_estimated": 0, "training_predictor_keys": 36,
               "weight_per_training_day": 0.05}
        record, = training_quality_support([new], [old])
        self.assertEqual((record["baseline_training_labels"], record["A_only_training_labels"], record["removed_A_estimated"]),
                         (30, 20, 10))
        with self.assertRaisesRegex(ValueError, "lost A labels"):
            list(training_quality_support([{**new, "training_A": 19}], [old]))
