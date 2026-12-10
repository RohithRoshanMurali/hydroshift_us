"""Synthetic checks for the protected inference worker, without outcome inputs."""

import csv
import importlib.util
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))
sys.path.insert(0, str(ROOT))

from stage_07_inference_worker import SLOTS, TABULAR_ARM, canonical_predictions, compare_fixture, independent_normalization


class PredictionLockTests(TestCase):
    def test_independent_weights_match_explicit_equal_basin_window_enumeration(self):
        weather = np.arange(2 * 100 * 6, dtype="<f4").reshape(2, 100, 6)
        weather[:, :, 5] = 7
        terrain = np.array([[1, 8], [5, 8]], dtype="<f4")
        ends = ([90, 95, 99], [91])
        norm = independent_normalization(weather, terrain, ends)
        values = np.concatenate([weather[i, end - 90:end] for i, group in enumerate(ends) for end in group])
        weights = np.concatenate([np.full(90 * len(group), 1 / (2 * 90 * len(group))) for group in ends])
        mean = np.average(values, weights=weights, axis=0)
        scale = np.sqrt(np.average((values - mean) ** 2, weights=weights, axis=0))
        scale[5] = 1
        np.testing.assert_array_equal(norm["weather_mean"], mean.astype("<f4"))
        np.testing.assert_array_equal(norm["weather_scale"], scale.astype("<f4"))
        np.testing.assert_array_equal(norm["terrain_mean"], [3, 8])
        np.testing.assert_array_equal(norm["terrain_scale"], [2, 1])

    def test_canonical_output_replays_and_keeps_raw_negative_values(self):
        keys = [("01234567", "1999-04-01"), ("01234567", "1999-04-02")]
        raw = np.ones((2, 7))
        raw[0, 1] = -1.25
        raw[1, 1] = -0.5
        with TemporaryDirectory() as folder:
            first, second = (Path(folder) / name for name in ("first.csv", "second.csv"))
            info = canonical_predictions(first, keys, raw)
            canonical_predictions(second, keys, raw)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            with first.open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows[0]), 16)
            self.assertEqual(rows[0]["B1_raw_mm_day"], "-1.25")
            self.assertEqual(rows[0]["B1_zero_floor_mm_day"], "0")
            self.assertEqual(info["diagnostics"]["B1"]["negative_count"], 2)
            self.assertEqual(info["diagnostics"]["B1"]["sum_negative_magnitudes_mm_day"], 1.75)
            self.assertEqual(info["prediction_key_sha256"], sha256(
                b"gauge_id,target_date_label\n01234567,1999-04-01\n01234567,1999-04-02\n").hexdigest())

    def test_rejects_duplicate_keys_nonfinite_and_missing_slots(self):
        keys = [("01234567", "1999-04-01"), ("01234567", "1999-04-02")]
        matrix = np.ones((2, 7))
        nonfinite = matrix.copy()
        nonfinite[1, 6] = np.nan
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rejected.csv"
            for bad_keys, bad_matrix in ((keys[::-1], matrix), (keys[:1] * 2, matrix), (keys, nonfinite), (keys, matrix[:, :6])):
                with self.assertRaisesRegex(ValueError, "sorted unique keys and seven finite"):
                    canonical_predictions(path, bad_keys, bad_matrix)
                self.assertFalse(path.exists())

    def test_development_replay_rejects_one_ulp_and_verifies_both_columns(self):
        frozen = np.ones(256, dtype="<f8")
        self.assertTrue(compare_fixture(frozen, frozen, frozen)["exact"])
        changed = frozen.copy()
        changed[1] = np.nextafter(1.0, 2.0)
        report = compare_fixture(changed, frozen, frozen)
        self.assertFalse(report["exact"])
        self.assertEqual(report["raw_different_rows"], 1)
        self.assertEqual(report["zero_floor_different_rows"], 1)
        raw = frozen.copy()
        raw[1] = -1
        changed = raw.copy()
        changed[1] = np.nextafter(-1.0, -2.0)
        report = compare_fixture(changed, raw, np.maximum(raw, 0))
        self.assertFalse(report["exact"])
        self.assertEqual(report["raw_different_rows"], 1)
        self.assertEqual(report["zero_floor_different_rows"], 0)

    def test_bounded_lstm_only_historical_cross_runtime_acceptance(self):
        frozen = np.zeros(256, dtype="<f8")
        observed = frozen.copy()
        observed[0] = 1e-5
        result = compare_fixture(observed, frozen, frozen, historical_slot="E3")
        self.assertTrue(result["accepted"])
        self.assertFalse(result["exact"])
        self.assertEqual(result["raw_exceeding_tolerance_rows"], 0)
        self.assertEqual(result["raw_sign_changes"], 1)
        self.assertEqual(result["clipping_status_changes"], 0)
        self.assertAlmostEqual(result["raw_mean_abs_difference_mm_day"], 1e-5 / 256)
        self.assertAlmostEqual(result["raw_rms_difference_mm_day"], 1e-5 / 16)
        self.assertFalse(compare_fixture(observed, frozen, frozen, historical_slot="E1")["accepted"])
        self.assertFalse(compare_fixture(observed, frozen, frozen)["accepted"])

    def test_tolerance_has_no_relative_component_and_applies_to_raw_then_floor(self):
        frozen = np.full(256, 1e6, dtype="<f8")
        changed = frozen.copy()
        changed[0] += 2e-5
        result = compare_fixture(changed, frozen, frozen, historical_slot="E4")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["relative_tolerance"], 0.0)
        self.assertEqual(result["raw_exceeding_tolerance_rows"], 1)
        self.assertEqual(result["zero_floor_exceeding_tolerance_rows"], 1)
        frozen[0], changed[0] = -1, -1.00002
        result = compare_fixture(changed, frozen, np.maximum(frozen, 0), historical_slot="E4")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["raw_exceeding_tolerance_rows"], 1)
        self.assertEqual(result["zero_floor_exceeding_tolerance_rows"], 0)
        frozen[0], changed[0] = -2e-6, 2e-6
        result = compare_fixture(changed, frozen, np.maximum(frozen, 0), historical_slot="E4")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["raw_sign_changes"], 1)
        self.assertEqual(result["clipping_status_changes"], 1)

    @skipUnless(importlib.util.find_spec("torch") is not None, "PyTorch is supplied by the pinned CPU runtime")
    def test_model_forward_uses_arm_specific_rain_and_final_available_weather(self):
        import torch

        from src.features.regional_lstm_weather import DailyWeather
        from src.models.development_lstm import RegionalLSTM
        from stage_07_final_training_worker import lstm_prediction

        self.assertEqual(SLOTS, ("regional_reference", "B1", "B2", "E1", "E2", "E3", "E4"))
        self.assertEqual(TABULAR_ARM, {"B1": "daymet", "E1": "daymet", "B2": "pardig", "E2": "pardig"})
        weather = np.zeros((1, 90, 6), dtype="<f4")
        weather[0, :, 0], weather[0, :, 1], weather[0, :, 2:] = 5, 20, 1
        daily = DailyWeather(np.datetime64("1999-01-01"), {"01234567": 0}, weather, np.ones((1, 2), dtype="<f4"))
        index = np.array([[0, 90]])
        stats = {"weather_mean": np.array([1, 4, 0, 0, 0, 0], dtype="<f4"),
                 "weather_scale": np.array([2, 4, 1, 1, 1, 1], dtype="<f4"),
                 "terrain_mean": np.zeros(2, dtype="<f4"), "terrain_scale": np.ones(2, dtype="<f4")}
        daymet, terrain = daily.batches(index, "E3", stats)
        pardig, terrain_b = daily.batches(index, "E4", stats)
        self.assertEqual(daymet.shape, (1, 90, 5))
        self.assertTrue(np.all(daymet[0, :, 0] == 2))
        self.assertTrue(np.all(pardig[0, :, 0] == 4))
        np.testing.assert_array_equal(daymet[:, :, 1:], pardig[:, :, 1:])
        np.testing.assert_array_equal(terrain, terrain_b)
        torch.manual_seed(20261209)
        model = RegionalLSTM()
        e3 = lstm_prediction(model, daily, index, "E3", stats)
        e4 = lstm_prediction(model, daily, index, "E4", stats)
        self.assertFalse(np.array_equal(e3, e4))
        np.testing.assert_array_equal(e3, lstm_prediction(model, daily, index, "E3", stats))
