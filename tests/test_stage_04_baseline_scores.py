import importlib.util
import unittest
from datetime import date, timedelta

from src.evaluation import baseline_results as results
from src.evaluation import baseline_uncertainty as uncertainty
from src.evaluation import development_scoring as rules

HAS_NUMPY = importlib.util.find_spec("numpy") is not None


@unittest.skipUnless(HAS_NUMPY, "NumPy is required for scoring")
class BaselineScoreTests(unittest.TestCase):
    def test_metric_definitions_and_constant_reference(self):
        import numpy as np

        observed = np.arange(1, 101, dtype=float)
        values = np.column_stack((observed, np.full(100, observed.mean()), observed, 2 * observed))
        scores = results.model_metrics(values, "all_flow", "supported")
        self.assertEqual(scores["reference_NSE"], 0.0)
        self.assertIsNone(scores["reference_KGE2009"])
        self.assertEqual(scores["reference_KGE2009_status"], "constant_predictions")
        self.assertEqual(scores["B1_MAE"], 0)
        self.assertEqual(scores["B1_KGE2009"], 1)
        self.assertEqual(scores["B2_PBIAS"], 100.0)
        self.assertAlmostEqual(scores["B2_KGE2009"], 1 - 2**0.5)
        self.assertEqual(scores["B2_RMSE"], float(np.sqrt(np.mean(observed**2))))

    def test_a_only_event_and_earliest_maximum_on_common_window(self):
        start = date(2000, 1, 1)
        high = set(range(10, 251, 10))
        obs = {start + timedelta(days=i): rules.Observation(20 if i in high else 1,
                                                            "A:e" if i in (10, 19) else "A")
               for i in range(500)}
        estimates = {day: (1, 20 if i in high or i - 1 in high else 1,
                           30 if i - 1 in high else 1) for i, day in enumerate(obs)}
        meta = {"design": "spatial", "fold": "S1", "gauge_id": "00123456", "group_id": "g",
                "stratum": "dry", "population_B_scoring_member": True}
        slices, rows = results.score_basin_fold(meta, (start, max(obs)), obs, estimates, rules.scoring_support(obs))
        self.assertEqual([len(part.dates) for part in slices], [500, 25, 498, 24])
        self.assertEqual([len(part.peaks) for part in slices], [0, 25, 0, 23])
        self.assertEqual(rows[0]["B1_peak_timing_signed_days"], 0)
        self.assertEqual(rows[0]["B2_peak_timing_signed_days"], 1)
        self.assertEqual(rows[0]["B2_peak_signed_error_mm_day"], 10)

    def test_pooled_basin_uses_dates_once_before_equal_basin_summary(self):
        import numpy as np

        start = date(2000, 1, 1)
        def part(gauge, first, count, a, b):
            labels = tuple(first + timedelta(days=j) for j in range(count))
            meta = {"design": "temporal", "fold": "T1", "gauge_id": gauge, "group_id": gauge,
                    "stratum": "test", "quality": "primary", "flow": "all_flow",
                    "population_B_scoring_member": True}
            return results.ScoreSlice(meta, (labels[0], labels[-1]), labels,
                                      np.tile([1, 2, a, b], (count, 1)),
                                      (), np.empty((0, 3, 4)), "supported")

        a = part("a", start, 30, 1, 2)
        b = part("a", start + timedelta(days=32), 90, 1, 4)
        c = part("b", start, 30, 2, 1)
        pooled = results.basin_result([a, b], "pooled")
        self.assertEqual(pooled["delta_MAE_B2_minus_B1"], 2.5)
        result = results.equal_basin_summary([pooled, results.basin_result([c], "pooled")])
        self.assertEqual(result["delta_MAE_mean"], 0.75)
        with self.assertRaisesRegex(ValueError, "Duplicate within-basin"):
            results.basin_result([a, a], "pooled")

    def test_bootstrap_fixed_difference_and_synchronous_blocks(self):
        import numpy as np

        start = date(2000, 1, 1)
        dates = tuple(start + timedelta(days=j) for j in range(241))
        values = np.tile([10, 10, 10, 12], (len(dates), 1))
        slices = [
            results.ScoreSlice({"gauge_id": str(i), "group_id": str(i)}, (dates[0], dates[-1]), dates, values,
                               (), np.empty((0, 3, 4)), "supported")
            for i in range(10)
        ]
        frame = uncertainty.paired_interval(slices, "delta_MAE", 30, 2000, 20261209)
        self.assertEqual(frame["supported_blocks"], 9)
        self.assertEqual(frame["valid_draws"], 2000)
        self.assertEqual((frame["point"], frame["ci_2_5"], frame["ci_97_5"]), (2, 2, 2))
        self.assertEqual(uncertainty.paired_interval(slices[:-1], "delta_MAE", 30, 2000, 0)["status"],
                         "thin_support")
