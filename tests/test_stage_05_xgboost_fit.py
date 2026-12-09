import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_05_xgboost_fit import fit_attempt, prediction_receipt, read_attempt, slot_layout
from src.models import development_xgboost as model

SPEC = json.loads((ROOT / "configs/stage_05_xgboost_v1.json").read_bytes())


class SelectionTests(unittest.TestCase):
    def test_shared_score_and_exact_tie_break(self):
        receipts = [
            {"inner": inner, "arm": arm, "max_depth": depth,
             "mae_mm_day": {str(rounds): depth + offset if rounds == 512 else 10 + offset
                            for rounds in SPEC["round_checkpoints"]}}
            for inner, offset in (("I1", 0), ("I2", 1))
            for arm in SPEC["arms"] for depth in SPEC["depths"]
        ]
        winner = model.select_configuration(receipts, SPEC)
        self.assertEqual((winner["max_depth"], winner["rounds"], winner["mean_mae_mm_day"]), (2, 512, 2.5))
        for row in receipts:
            row["mae_mm_day"] = dict.fromkeys(row["mae_mm_day"], 1.0)
        winner = model.select_configuration(receipts, SPEC)
        self.assertEqual((winner["max_depth"], winner["rounds"]), (2, 128))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            model.select_configuration(receipts[:-1], SPEC)

    def test_fallback_has_two_outer_slots_and_zero_inner_fits(self):
        schedule = {"configuration_method": "fallback", "scheduled_inner_fits": "0", "scheduled_outer_fits": "2"}
        self.assertEqual(set(slot_layout(SPEC, schedule)), {"outer-E1", "outer-E2"})
        self.assertEqual(model.select_configuration([], SPEC, True),
                         {"method": "fallback", "max_depth": 4, "rounds": 256, "candidates": []})

    def test_equal_basin_mae_clips_and_does_not_pool_days(self):
        cases = [("001", "2000-01-01"), ("002", "2000-01-01"), ("002", "2000-01-02")]
        observations = dict(zip(cases, [(2, "A"), (0, "A:e"), (2, "A")], strict=True))
        self.assertEqual(model.equal_basin_mae(cases, observations, [-1, 0, 2], 1), 1.0)
        with self.assertRaisesRegex(ValueError, "support minimum"):
            model.equal_basin_mae(cases, observations, [-1, 0, 2], 2)


class FakeXGBoost:
    def __init__(self):
        self.trained = []
        self.predicted = []

    class DMatrix:
        def __init__(self, data, label=None, weight=None, feature_names=None, nthread=None):
            import numpy as np

            self.data = data
            self.label = np.array([] if label is None else label, dtype=np.float32)
            self.weight = np.array([] if weight is None else weight, dtype=np.float32)
            self.feature_names = feature_names

        def get_label(self):
            return self.label

        def get_weight(self):
            return self.weight

    def train(self, params, training, num_boost_round):
        self.trained.append((training.get_label().tolist(), training.get_weight().tolist(), num_boost_round))
        predicted = self.predicted

        class Booster:
            feature_names = training.feature_names

            def save_config(self):
                return json.dumps({"learner": {
                    "generic_param": {"device": params["device"], "nthread": params["nthread"]},
                    "gradient_booster": {"name": params["booster"], "gbtree_train_param": {"tree_method": "hist"}},
                    "objective": {"name": params["objective"]},
                    "learner_model_param": {"base_score": json.dumps([params["base_score"]])},
                }})

            def num_boosted_rounds(self):
                return num_boost_round

            def predict(self, data, iteration_range):
                if data.get_label().size:
                    raise AssertionError("Prediction matrix carried observations.")
                predicted.append(iteration_range)
                return [-1.25] * len(data.data)

        return Booster()


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("NumPy unavailable")
        from datetime import date
        from src.models.development_baselines import BasinFeatures

        def role(gauge, last, count):
            return {"gauge_id": gauge, "target_first": "2000-01-01", "target_last": last,
                    "predictor_target_first": "2000-01-01", "predictor_target_last": last, "predictor_keys": count}

        first = date(2000, 1, 1)
        arm_matrices = {arm: np.array([[0.5], [1.0]]) for arm in ("B1", "B2")}
        self.features = {gauge: BasinFeatures(first, arm_matrices) for gauge in ("001", "002", "003")}
        self.train = [("001", "2000-01-01"), ("002", "2000-01-01"), ("002", "2000-01-02")]
        self.holdout = [("003", "2000-01-01")]
        self.plan = {"outer": ([role("001", "2000-01-01", 1), role("002", "2000-01-02", 2)],
                               [role("003", "2000-01-01", 1)], self.train, self.holdout)}
        self.observations = dict(zip(self.train, [(2, "A"), (0, "A:e"), (2, "A")], strict=True))

    def test_predictor_only_checkpoint_reuses_fit_and_verifies_clipping(self):
        backend = FakeXGBoost()
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            for arm in SPEC["arms"]:
                args = (path / f"outer-{arm}", {}, "outer", arm, 4, [256], SPEC, self.plan,
                        self.observations, self.features, ["rain"], backend)
                first = fit_attempt(*args)
                self.assertEqual(first, fit_attempt(*args))
                self.assertEqual(first["weighted_base_prediction_mm_day"], 1.5)
            self.assertEqual(backend.trained, [([2, 0, 2], [1.5, 0.75, 0.75], 256)] * 2)
            self.assertEqual(backend.predicted, [(0, 256)] * 2)
            target = path / "predictions.csv.gz"
            receipt = prediction_receipt(("spatial", "S1"), self.holdout, path, target, save=True)
            self.assertEqual(receipt, prediction_receipt(("spatial", "S1"), self.holdout, path, target))
            self.assertEqual(receipt["raw_negative"]["E1"]["sum_mm_day"], 1.25)

    def test_existing_inner_checkpoint_uses_one_fit_for_three_rounds(self):
        backend = FakeXGBoost()
        spec = {**SPEC, "inner": {**SPEC["inner"], "minimum_validation_days_per_basin": 1}}
        labels = {**self.observations, self.holdout[0]: (2, "A")}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "I1-E1-depth2"
            args = (path, {}, "I1", "E1", 2, [128, 256, 512], spec, {"I1": self.plan["outer"]},
                    labels, self.features, ["rain"], backend)
            receipt = fit_attempt(*args)
            self.assertEqual(receipt["mae_mm_day"], {"128": 2.0, "256": 2.0, "512": 2.0})
            self.assertEqual(fit_attempt(*args), receipt)
            self.assertEqual(len(backend.trained), 1)
            self.assertEqual(backend.predicted, [(0, 128), (0, 256), (0, 512)])

    def test_reserved_unfinished_attempt_is_not_retried(self):
        with TemporaryDirectory() as tmp:
            backend = FakeXGBoost()
            with self.assertRaisesRegex(RuntimeError, "reserved without a completed receipt"):
                fit_attempt(Path(tmp), {}, "outer", "E1", 4, [256], SPEC, self.plan,
                            self.observations, self.features, ["rain"], backend)
            self.assertEqual(backend.trained, [])
            with self.assertRaises(RuntimeError):
                read_attempt(Path(tmp), {})


if __name__ == "__main__":
    unittest.main()
