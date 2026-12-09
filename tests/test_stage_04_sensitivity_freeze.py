import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_baseline_fit import keys_digest
from colab_stage_04_sensitivity_freeze import SENSITIVITY_CONFIG, verify_plan
from src.evaluation import sensitivity_masks as masks
from src.features import baseline_weather as frozen
from src.features import sensitivity_weather as sensitivity


class SensitivityFreezeTests(unittest.TestCase):
    def test_feature_definitions_keep_frozen_90_and_avoid_redundant_columns(self):
        verify_plan(json.loads((ROOT / SENSITIVITY_CONFIG).read_bytes()))
        self.assertEqual(sensitivity.feature_recipe(90), frozen.FEATURES)
        self.assertEqual(len(sensitivity.feature_recipe(30)), 23)
        self.assertEqual(len(sensitivity.feature_recipe(180)), 28)
        self.assertEqual(len(sensitivity.feature_recipe(365)), 28)
        self.assertFalse(any(f.statistic == "static" for f in sensitivity.feature_recipe(90, False)))
        overwritten = [f for f in sensitivity.feature_recipe(365) if f.days == 365]
        self.assertEqual(len(overwritten), 5)
        self.assertEqual({f.end_lag for f in overwritten}, {0})

    def test_preflight_uses_availability_flags_and_detects_missing_alternate_weather(self):
        gauge = "00123456"
        first = date(1999, 1, 1)
        precips = ("daymet_precip_mm", *masks.PARDIG_VARIANTS)
        rows = [{f: "0" for f in precips} | {
            "gauge_id": gauge, "date_label": (first + timedelta(days=i)).isoformat(),
            "target_date_label": (first + timedelta(days=i + 1)).isoformat(),
            "daymet_weather_complete": "True", "common_all_windows_history_days": str(i + 1),
            "discharge_qc": flag, "discharge_row_present": present,
        } for i, (flag, present) in enumerate([("A", "True"), ("A:e", "True"), ("", "False")])]
        end = first + timedelta(days=2)
        self.assertEqual(masks.read_calendar(rows, {gauge}, first, end, precips)[gauge], ["A", "A:e", ""])
        rows[1]["pardig_trapezoid_mm"] = ""
        with self.assertRaisesRegex(ValueError, "Invalid cached rainfall support"):
            masks.read_calendar(rows, {gauge}, first, end, precips)

    def test_mask_freeze_verifies_exact_baseline_keys_and_quality_counts(self):
        first = date(2000, 1, 1)
        split = first + timedelta(days=93)
        last = first + timedelta(days=98)
        gauge = "00123456"
        shared = {"design": "temporal", "fold": "T1", "gauge_id": gauge, "group_id": gauge,
                  "stratum": "semi_arid", "population_B_scoring_member": "True"}
        rows = [
            dict(shared, role="train", target_first="2000-01-02", target_last=split.isoformat()),
            dict(shared, role="validation", target_first=(split + timedelta(days=1)).isoformat(),
                 target_last=last.isoformat()),
        ]
        a90 = [masks.role_at_history(r, first, 90) for r in rows]
        specs = {"A90": {"population": "A", "history_days": 90}, "A30": {"population": "A", "history_days": 30}}
        roles = masks.mask_roles(a90, specs, first)
        self.assertEqual(roles["A90"], a90)
        self.assertEqual(masks.role_keys([roles["A30"][1]]), masks.role_keys([a90[1]]))
        self.assertNotEqual(roles["A30"][1]["earliest_weather_date"], a90[1]["earliest_weather_date"])
        self.assertEqual(roles["A90"][1]["latest_weather_date"], (last - timedelta(days=1)).isoformat())
        flags = ["A"] * 99
        flags[91], flags[92], flags[96] = "A:e", "M", ""
        _, audits = masks.audit_masks(roles, {gauge: flags}, first)
        train = next(row for row in audits if row["mask"] == "A90" and row["role"] == "train")
        self.assertEqual((train["A_days"], train["estimated_A_e_days"], train["unavailable_days"]), (2, 1, 1))
        fitted = {
            "design": "temporal", "fold": "T1", "training_scored_keys": "3", "prediction_keys": "5",
            "training_key_sha256": keys_digest([(gauge, (first + timedelta(days=d)).isoformat())
                                                for d in (90, 91, 93)]),
            "prediction_key_sha256": keys_digest([(gauge, (first + timedelta(days=d)).isoformat())
                                                  for d in range(94, 99)]),
        }
        masks.verify_baseline_masks(audits, [fitted], {"temporal": 4})
        fitted["prediction_key_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "evaluation predictor mask differs"):
            masks.verify_baseline_masks(audits, [fitted], {"temporal": 4})
