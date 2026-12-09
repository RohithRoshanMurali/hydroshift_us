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

from colab_stage_04_baseline_fit import PREDICTION_COLUMNS, fit_fold, verify_saved_predictions, write_fold
from src.data import development_profile as eda
from src.models import development_baselines as baseline

HAS_NUMPY = importlib.util.find_spec("numpy") is not None


class BaselineFitTests(unittest.TestCase):
    def test_training_observation_access_uses_exact_fold_keys(self):
        labels = [
            {"gauge_id": "00111111", "date_label": "2007-01-01", eda.FLOW: "0",
             "discharge_qc": "A:e", "discharge_row_present": "True"},
            {"gauge_id": "00111111", "date_label": "2007-01-02"},
            {"gauge_id": "00222222", "date_label": "2007-01-01"},
        ]
        training_key = ("00111111", "2007-01-01")
        self.assertEqual(baseline.training_observations(labels, {training_key}, ("A", "A:e")),
                         {training_key: (0, "A:e")})

    def test_equal_mass_by_gauge_and_exact_lower_weighted_median(self):
        gauges = ["short"] + ["long"] * 3
        targets = [1.0, 3.0, 4.0, 5.0]
        weights, counts = baseline.basin_weights(gauges)
        self.assertEqual(counts, {"short": 1, "long": 3})
        self.assertAlmostEqual(sum(weights[1:]), weights[0])
        self.assertEqual(baseline.lower_basin_median(targets, gauges, counts), 1.0)

    @unittest.skipUnless(HAS_NUMPY, "NumPy required for numerical Ridge tests")
    def test_closed_form_ridge_and_constant_scaling(self):
        import numpy as np

        model = baseline.fit_ridge(np.array([[0, 10], [2, 10]], dtype=float), np.array([0, 4], dtype=float),
                                   np.array([0.5, 0.5]), 0.01, 1.0)
        np.testing.assert_allclose(model.mean, [1, 10])
        np.testing.assert_allclose(model.scale, [1, 1])
        np.testing.assert_allclose(model.coefficients, [2 / 1.01, 0])
        self.assertEqual(model.intercept, 2.0)
        self.assertAlmostEqual(model.predict(np.array([[-1, 10]]))[0], 2 - 4 / 1.01)

    @unittest.skipUnless(HAS_NUMPY, "NumPy required for numerical Ridge tests")
    def test_fold_fit_and_prediction_roundtrip_before_scoring(self):
        import numpy as np

        d1, d2 = "2000-04-01", "2000-04-02"
        gauge, held = "00111111", "00222222"

        def role(g):
            return {"gauge_id": g, "target_first": d1, "target_last": d2,
                    "predictor_target_first": d1, "predictor_target_last": d2, "predictor_keys": "2"}

        roles = {"train": [role(gauge)], "validation": [role(held)]}
        features = {
            gauge: baseline.BasinFeatures(date.fromisoformat(d1), {"B1": np.array([[0, 5], [2, 5]]),
                                                                   "B2": np.array([[0, 5], [3, 5]])}),
            held: baseline.BasinFeatures(date.fromisoformat(d1), {"B1": np.array([[-1, 5], [3, 5]]),
                                                                  "B2": np.array([[-2, 5], [4, 5]])}),
        }
        training = {"target_quality": ["A", "A:e"], "ridge_penalty": 0.01, "constant_feature_scale": 1.0}
        columns = [{"feature": "rain", "B1_source": "D", "B2_source": "P"},
                   {"feature": "terrain", "B1_source": "slope", "B2_source": "slope"}]
        tables = {name: [] for name in ("fit_folds", "training_gauges", "preprocessing", "negative_predictions")}
        with TemporaryDirectory() as temp:
            source, predictions = Path(temp) / "case.csv", Path(temp) / "predictions.csv.gz"
            source.write_text(f"gauge_id,date_label,{eda.FLOW},discharge_qc,discharge_row_present\n"
                              f"{gauge},{d1},0,A,True\n{gauge},{d2},4,A:e,True\n")
            fit = fit_fold(source, roles, features, training, columns)
            with gzip.open(predictions, "wt", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(PREDICTION_COLUMNS)
                write_fold(writer, ("spatial", "S1"), roles, fit, columns, 0.0, tables)
            self.assertEqual(verify_saved_predictions(predictions, {("spatial", "S1"): roles}, tables["fit_folds"], 0), 2)
            self.assertEqual(tables["fit_folds"][0]["reference_mm_day"], 0.0)
            self.assertEqual(tables["training_gauges"][0]["training_A_estimated"], 1)
            self.assertEqual([row["negative_count"] for row in tables["negative_predictions"]], [1, 1])
