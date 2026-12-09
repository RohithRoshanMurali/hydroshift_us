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
from colab_stage_04_s2_fit import fit_contrast, verify_unrestricted_refit
from src.data import development_profile as eda
from src.features.sensitivity_weather import feature_recipe
from src.models.development_baselines import role_keys
from src.models.sensitivity_ridge import feature_matrices


@unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for S2 fitting")
class S2FitTests(unittest.TestCase):
    def test_locked_training_and_holdout_keys_are_shared_by_all_four_fits(self):
        first = date(1999, 1, 1)
        dates = [(first + i * eda.DAY).isoformat() for i in range(365, 369)]
        train, held = "00000001", "00000002"
        statics = {g: {"elev_mean": "200", "slope_mean": "17"} for g in (train, held)}
        weather = {g: {field: [float(i % 17) for i in range(369)] for field in (*eda.RAIN, *eda.WEATHER)}
                   for g in statics}
        sources = dict(zip(("B1", "B2"), eda.RAIN, strict=True))
        widths = (90, 365)
        recipes = {width: feature_recipe(width) for width in widths}
        matrices = {width: feature_matrices(weather, statics, first, sources, width) for width in widths}

        def role(gauge):
            return {"gauge_id": gauge, "target_first": dates[0], "target_last": dates[-1],
                    "predictor_target_first": dates[0], "predictor_target_last": dates[-1], "predictor_keys": "4"}

        key = ("spatial", "S1")
        roles = {"train": [role(train)], "validation": [role(held)]}
        audit = {("A365", *key, name): {"predictor_keys": "4", "predictor_key_sha256": keys_digest(role_keys(rows))}
                 for name, rows in roles.items()}
        audit["A365", *key, "train"].update(
            {"available_key_sha256": keys_digest(role_keys(roles["train"])[:3]), "A_days": "2", "estimated_A_e_days": "1"})
        training = {"target_quality": ["A", "A:e"], "ridge_penalty": 0.01,
                    "constant_feature_scale": 1.0, "prediction_floor_mm_day": 0.0}
        contrast = {"mask": "A365", "alternative_history_days": 365}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "tiny.csv"
            source.write_text(f"gauge_id,date_label,{eda.FLOW},discharge_qc,discharge_row_present\n"
                              f"{train},{dates[0]},0,A,True\n{train},{dates[1]},3,A:e,True\n"
                              f"{train},{dates[2]},6,A,True\n{train},{dates[3]},,M,True\n"
                              f"{held},{dates[0]},deliberately_invalid\n")
            entries, tables, _, _ = fit_contrast(root, source, root, root / "out", None, contrast, {key: roles},
                                                  audit, matrices, recipes, training)
            self.assertEqual([(r["fit_history_days"], r["prediction_keys"], r["Ridge_fits"]) for r in entries],
                             [(90, 4, 2), (365, 4, 2)])
            self.assertEqual({row["training_scored_keys"] for row in tables["fit_folds"]}, {3})
            self.assertEqual({row["reference_mm_day"] for row in tables["fit_folds"]}, {3.0})
            predictions = []
            for entry in entries:
                with gzip.open(root / entry["path"], "rt", newline="") as stream:
                    rows = list(csv.DictReader(stream))
                    predictions.append(rows)
                self.assertEqual([(r["gauge_id"], r["target_date_label"]) for r in rows], [(held, d) for d in dates])
                self.assertTrue(all(r["B1_raw_mm_day"] == r["B2_raw_mm_day"] for r in rows))
            self.assertNotEqual([r["B1_raw_mm_day"] for r in predictions[0]],
                                [r["B1_raw_mm_day"] for r in predictions[1]])
            self.assertEqual(verify_unrestricted_refit(root / entries[0]["path"], root / entries[0]["path"]), 0)
            audit["A365", *key, "train"]["available_key_sha256"] = "changed"
            with self.assertRaisesRegex(ValueError, "frozen available training targets"):
                fit_contrast(root, source, root, root / "out", None, contrast, {key: roles},
                             audit, matrices, recipes, training)
