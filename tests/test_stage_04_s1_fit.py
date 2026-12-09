import csv
import gzip
import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_baseline_fit import keys_digest
from colab_stage_04_s1_fit import ARMS, PREDICTION_COLUMNS, fit_fold, verify_joint_predictions
from src.data import development_profile as eda
from src.features import baseline_weather
from src.models.development_baselines import BasinFeatures
from src.models.sensitivity_ridge import feature_matrices

HAS_NUMPY = importlib.util.find_spec("numpy") is not None


class S1FitTests(unittest.TestCase):
    @unittest.skipUnless(HAS_NUMPY, "NumPy required for S1 feature tests")
    def test_s1_matrix_uses_frozen_issue_relative_formulas(self):
        import numpy as np

        gauge = "00123456"
        weights = [float(i) for i in range(94)]
        fields = {name: weights for name in (*eda.WEATHER, *eda.RAIN)}
        fields["pardig_trapezoid_mm"] = [2 * x for x in weights]
        fields["pardig_local_standard_mm"] = [3 * x for x in weights]
        statics = {gauge: {"elev_mean": "200", "slope_mean": "17"}}
        built = feature_matrices({gauge: fields}, statics, date(1999, 1, 1),
                                 {"right": eda.RAIN[1], "trap": "pardig_trapezoid_mm",
                                  "local": "pardig_local_standard_mm"}, 90)[gauge]
        rows = [{name: values[i] for name, values in fields.items()} for i in range(94)]
        original = [baseline_weather.feature_vector(rows[end-90:end], statics[gauge], eda.RAIN[1])
                    for end in range(90, 94)]
        np.testing.assert_array_equal(built.matrices["right"], original)
        for arm, change in [("trap", 2), ("local", 3)]:
            for i, feature in enumerate(baseline_weather.FEATURES):
                np.testing.assert_array_equal(built.matrices[arm][:, i], built.matrices["right"][:, i]
                                              * (change if feature.field == "precipitation" else 1))
        self.assertEqual(built.first_target, date(1999, 4, 1))

    @unittest.skipUnless(HAS_NUMPY, "NumPy required for S1 Ridge tests")
    def test_fit_admits_only_checked_training_keys(self):
        import numpy as np

        gauge, held_gauge = "00123456", "00654321"
        d1, d2 = "2001-01-01", "2001-01-02"

        def role(name):
            return {"gauge_id": name, "target_first": d1, "target_last": d2,
                    "predictor_target_first": d1, "predictor_target_last": d2, "predictor_keys": "2"}

        train, held = [(gauge, d1), (gauge, d2)], [(held_gauge, d1), (held_gauge, d2)]
        matrix = np.array([[0., 1.], [2., 1.]])
        features = {name: BasinFeatures(date.fromisoformat(d1), dict.fromkeys(ARMS, matrix))
                    for name in (gauge, held_gauge)}
        training = {"target_quality": ["A", "A:e"], "ridge_penalty": 0.01, "constant_feature_scale": 1.0}
        before = {"training_key_sha256": keys_digest(train), "prediction_key_sha256": keys_digest(held),
                  "training_scored_keys": "2", "prediction_keys": "2"}
        roles = {"train": [role(gauge)], "validation": [role(held_gauge)]}
        with TemporaryDirectory() as folder:
            source = Path(folder) / "tiny.csv"
            source.write_text(f"gauge_id,date_label,{eda.FLOW},discharge_qc,discharge_row_present\n"
                              f"{gauge},{d1},0,A,True\n{gauge},{d2},4,A:e,True\n{held_gauge},{d1},ignored\n")
            trained, raw, keys, hashes, counts = fit_fold(
                source, roles, features, training, {"available_key_sha256": keys_digest(train)},
                {"predictor_key_sha256": keys_digest(held)}, before)
            self.assertEqual(keys, held)
            self.assertEqual(counts[gauge], 2)
            self.assertAlmostEqual(trained["local_standard"].intercept, 2.0)
            np.testing.assert_array_equal(raw["utc_trapezoid"], raw["local_standard"])
            with self.assertRaisesRegex(ValueError, "training keys differ"):
                fit_fold(source, roles, features, training, {"available_key_sha256": "stale"},
                         {"predictor_key_sha256": keys_digest(held)}, before)

    def test_prediction_join_detects_changed_key_or_wrong_clipping(self):
        identity = ("spatial", "S1", "00123456", "2001-01-02", "2001-01-01")
        with TemporaryDirectory() as folder:
            path = Path(folder)
            alternative, fixed = path / "new.csv.gz", path / "fixed.csv.gz"

            def write(file, header, row):
                with gzip.open(file, "wt", newline="") as stream:
                    csv.writer(stream).writerows([header, row])

            write(fixed, PREDICTION_COLUMNS[:5], identity)
            write(alternative, PREDICTION_COLUMNS, (*identity, -1, 0, 2, 2))
            self.assertEqual(verify_joint_predictions(alternative, fixed, 0), 1)
            write(alternative, PREDICTION_COLUMNS, (*identity, -1, -1, 2, 2))
            with self.assertRaisesRegex(ValueError, "Invalid held-out S1 output"):
                verify_joint_predictions(alternative, fixed, 0)
