"""Regression checks for the Stage 06 forecast cutoff, weights and paired controls."""

import importlib.util
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from src.evaluation.lstm_selection import epoch_selection

SPEC = {"maximum_epochs": 30, "patience": 5, "fallback_epochs": 15}
ROOT = Path(__file__).resolve().parents[1]


class EpochSelectionTest(unittest.TestCase):
    def test_patience_ties_and_strict_improvement(self):
        scores = [4, 3, 3, 3.1, 2, 2, 2.1, 2, 2, 2]
        rows = [{"epoch": epoch, "shared_MAE_mm_day": value} for epoch, value in enumerate(scores, 1)]
        self.assertIsNone(epoch_selection(rows[:-1], SPEC, {}))
        self.assertEqual(epoch_selection(rows, SPEC, {}), {"epoch": 5, "method": "nested_MAE",
                                                           "MAE_mm_day": 2, "epochs_evaluated": 10})

    def test_ceiling_and_shared_fallback(self):
        rows = [{"epoch": i, "shared_MAE_mm_day": 31 - i} for i in range(1, 31)]
        self.assertEqual(epoch_selection(rows, SPEC, {})["epoch"], 30)
        self.assertEqual(epoch_selection([], SPEC, {"I2": "no_validation_basin"})["epoch"], 15)
        with self.assertRaises(ValueError):
            epoch_selection(rows, SPEC, {"I2": "no_validation_basin"})


class SpatialScoringExportTest(unittest.TestCase):
    def test_spatial_export_handles_absent_temporal_windows(self):
        with patch.object(sys, "path", [str(ROOT / "notebooks"), *sys.path]):
            import colab_stage_06_lstm_score as scorer

        day = "2020-01-01"
        key = ("spatial", "S1", "00000001")
        role = {**dict(zip(scorer.FOLD_GAUGE_FIELDS, key, strict=True)), "group_id": "g1",
                "stratum": "semi_arid", "population_B_scoring_member": "True",
                "target_first": day, "target_last": day}
        support = {field: "" if value is None else str(value)
                   for field, value in scorer.rules.scoring_support({}).items()}
        raw = dict.fromkeys(("B1", "B2", "E1", "E2", "E3", "E4"), 0.0)
        joined = [((*key, day), raw, {"reference": 0.0, **raw}, None)]

        def spatial_tables(*args):
            return {"fold_summary": [{"design": "spatial", "fold": "S1"}],
                    "window_summary": [], "high_flow_coverage": []}

        with patch.object(scorer.baseline_results, "score_basin_fold", return_value=([], [])), (
            patch.object(scorer, "build_tables", side_effect=spatial_tables)
        ):
            tables = scorer.score_matched(joined, [role], {key: support}, {}, {})

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            report = {}
            scorer.save_bundle(destination, tables, report)
            self.assertFalse((destination / "window_summary.csv").exists())
            self.assertEqual(report["tables"]["fold_summary.csv"]["rows"], len(scorer.CONTRASTS))
            self.assertEqual(report["tables"]["high_flow_coverage.csv"]["rows"], 1)


@unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for matched scoring across all three designs")
class FullDevelopmentScoringTest(unittest.TestCase):
    def test_three_designs_keep_common_windows_masks_and_basin_votes(self):
        with patch.object(sys, "path", [str(ROOT / "notebooks"), *sys.path]):
            import colab_stage_06_lstm_score as scorer

        first = date(2000, 1, 1)
        days = [first + timedelta(days=i) for i in range(450)]
        observations = {day: scorer.rules.Observation(20 + i / 100 if i % 17 == 8 else 1.0, "A:e" if i == 42 else "A")
                        for i, day in enumerate(days)}
        support = scorer.rules.scoring_support(observations)
        self.assertEqual(support["primary_high_flow_support"], "supported")
        template = {field: "" if value is None else str(value) for field, value in support.items()}
        raw = dict.fromkeys(("B1", "B2", "E1", "E2", "E3", "E4"), 2.0)
        roles, coverage, fixed_events, joined = [], {}, [], []
        for design, fold in (("spatial", "S1"), ("temporal", "T1"), ("combined", "S1_T1")):
            key = (design, fold, "00000001")
            meta = {**dict(zip(scorer.FOLD_GAUGE_FIELDS, key, strict=True)), "group_id": "g1",
                    "stratum": "semi_arid", "population_B_scoring_member": "True"}
            roles.append({**meta, "target_first": days[0].isoformat(), "target_last": days[-1].isoformat()})
            coverage[key] = template
            fixed = {day: (1.0, 2.0, 2.0) for day in days}
            _, events = scorer.baseline_results.score_basin_fold(meta, (days[0], days[-1]), observations, fixed, support)
            fixed_events.extend(events)
            for day, obs in observations.items():
                record = {"observed_mm_day": str(obs.depth), "discharge_qc": obs.quality,
                          "above_Q95": str(obs.depth > support["observed_Q95_mm_day"])}
                joined.append(((*key, day.isoformat()), raw, {"reference": 1.0, **raw}, record))
        spec = {"scoring": {"bootstrap_calendar_block_days": [30, 60], "bootstrap_draws": 2000,
                            "bootstrap_seed": 20261209}}
        tables = scorer.score_matched(iter(joined), roles, coverage, scorer.event_index(fixed_events), spec)
        self.assertEqual({row["design"] for row in tables["window_summary"]}, {"temporal", "combined"})
        self.assertEqual({row["design"] for row in tables["design_summary"]}, {"spatial", "temporal", "combined"})
        self.assertEqual(len(tables["peak_event_scores"]), len(fixed_events) * len(scorer.CONTRASTS))
        self.assertEqual({row["status"] for row in tables["paired_uncertainty"]}, {"thin_support"})
        self.assertTrue(all(row["basins"] == 1 for row in tables["window_summary"]))


@unittest.skipUnless(importlib.util.find_spec("numpy"), "NumPy required for sequence tests")
class SequenceTest(unittest.TestCase):
    def test_timing_pairing_and_window_normalization(self):
        import numpy as np
        from src.features.regional_lstm_weather import DailyWeather, training_normalizer

        days = np.arange(100, dtype=np.float32)
        weather = np.broadcast_to(days[None, :, None], (2, 100, 6)).copy()
        weather[:, :, 1] += 100
        weather[1] += 200
        weather[:, :, 5] = 13
        static = np.array([[100, 2], [400, 2]], dtype=np.float32)
        store = DailyWeather(np.datetime64("2000-01-01"), {"00000001": 0, "00000002": 1}, weather, static)
        keys = [("00000001", "2000-03-31"), ("00000001", "2000-04-01"), ("00000002", "2000-03-31")]
        index = store.index(keys)
        self.assertEqual(index.tolist(), [[0, 90], [0, 91], [1, 90]])
        with self.assertRaises(ValueError):
            store.index([("00000001", "2000-03-30")])
        stats = training_normalizer(store, index)
        self.assertAlmostEqual(float(stats["weather_mean"][0]), (44.5 + 45.5) / 4 + 244.5 / 2)
        self.assertEqual(float(stats["weather_scale"][5]), 1)
        self.assertEqual(stats["terrain_mean"].tolist(), [250, 2])
        self.assertEqual(stats["terrain_scale"].tolist(), [150, 1])
        left, terrain = store.batches(index, "E3", stats)
        right, alternative_terrain = store.batches(index, "E4", stats)
        self.assertEqual(left.shape, (3, 90, 5))
        self.assertEqual(left.dtype, np.float32)
        np.testing.assert_array_equal(left[:, :, 1:], right[:, :, 1:])
        np.testing.assert_array_equal(terrain, alternative_terrain)
        issue_value = left[0, -1, 0] * stats["weather_scale"][0] + stats["weather_mean"][0]
        self.assertAlmostEqual(float(issue_value), 89, places=4)


@unittest.skipUnless(importlib.util.find_spec("torch"), "PyTorch required for architecture tests")
class ArchitectureTest(unittest.TestCase):
    def test_parameter_count_tensor_contract_and_reset(self):
        import torch
        from src.models.development_lstm import RegionalLSTM

        model = RegionalLSTM().eval()
        self.assertEqual(sum(p.numel() for p in model.parameters()), 20569)
        weather, terrain = torch.ones((3, 90, 5)), torch.ones((3, 2))
        with torch.inference_mode():
            expected = model(weather, terrain)
            model(weather * 2, terrain * 3)
            result = model(weather, terrain)
        self.assertEqual(tuple(result.shape), (3, 1))
        self.assertEqual(result.dtype, torch.float32)
        self.assertTrue(torch.equal(expected, result))


if __name__ == "__main__":
    unittest.main()
