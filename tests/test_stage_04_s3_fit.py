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

from colab_stage_04_s3_fit import PREDICTION_COLUMNS, verify_matched_predictions, weather_inventory
from src.data import development_profile as eda
from src.features.baseline_weather import feature_inventory, feature_vector
from src.models.sensitivity_ridge import feature_matrices


class S3FitTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S3 feature checks")
    def test_retained_columns_equal_baseline_values_in_each_arm(self):
        import numpy as np

        gauge = "00000001"
        statics = {gauge: {"elev_mean": 200, "slope_mean": 19}}
        fields = (*eda.RAIN, *eda.WEATHER)
        history = [{field: float(i * j) for j, field in enumerate(fields, start=1)} for i in range(93)]
        series = {gauge: {field: [row[field] for row in history] for field in fields}}
        sources = dict(zip(("B1", "B2"), eda.RAIN, strict=True))
        inventory, recipe = weather_inventory(feature_inventory(sources), eda.STATICS, 90)
        self.assertEqual(len(inventory), len(recipe))
        self.assertEqual(len(recipe), 26)
        self.assertTrue(all(row["aggregation"] != "static" for row in inventory))
        matrices = feature_matrices(series, statics, date(1999, 1, 1), sources, 90, include_statics=False)[gauge]
        for arm, precip in sources.items():
            expected = [feature_vector(history[end - 90:end], statics[gauge], precip)[:-2] for end in range(90, len(history))]
            np.testing.assert_array_equal(matrices.matrices[arm], expected)
        with self.assertRaisesRegex(ValueError, "two frozen terrain columns"):
            weather_inventory(feature_inventory(sources), ["elev_mean"], 90)

    def test_prediction_audit_requires_original_median_and_clipping(self):
        key = ("spatial", "S1", "00000001", "2001-01-01", "2001-01-02")
        with TemporaryDirectory() as directory:
            candidate, fixed = (Path(directory) / n for n in ("candidate.csv.gz", "fixed.csv.gz"))

            def write(file, values):
                with gzip.open(file, "wt", newline="") as stream:
                    csv.writer(stream).writerows((PREDICTION_COLUMNS, (*key, *values)))

            write(fixed, (1, 2, 3, 2, 3))
            write(candidate, (1, -2, 2, 0, 2))
            self.assertEqual(verify_matched_predictions(candidate, fixed, 0), 1)
            write(candidate, (2, -2, 2, 0, 2))
            with self.assertRaisesRegex(ValueError, "frozen regional median"):
                verify_matched_predictions(candidate, fixed, 0)
            write(candidate, (1, -2, 2, -2, 2))
            with self.assertRaisesRegex(ValueError, "prediction clipping"):
                verify_matched_predictions(candidate, fixed, 0)
