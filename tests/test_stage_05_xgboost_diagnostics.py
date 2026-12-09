import unittest
from importlib.util import find_spec

from src.evaluation import xgboost_diagnostics as diagnostics


@unittest.skipUnless(find_spec("numpy"), "NumPy unavailable")
class ResidualDiagnosticTests(unittest.TestCase):
    def test_cutpoints_come_from_training_and_equality_falls_in_lower_bin(self):
        cuts, train_bins, held_out_bins = diagnostics.training_bins([0, 0, 0, 0, 3], [0, 0.25, 20])
        self.assertEqual(cuts.tolist(), [0.0])
        self.assertEqual(train_bins.tolist(), [0, 0, 0, 0, 1])
        self.assertEqual(held_out_bins.tolist(), [0, 1, 1])

    def test_one_and_two_variable_tables_keep_empty_bins_and_signed_error(self):
        import numpy as np

        features = [{"feature": name, "unit": "mm"} for name in diagnostics.FEATURES]
        train = np.tile(np.array([[0.0], [0.0], [0.0], [0.0], [3.0]]), (1, len(features)))
        held_out = np.tile(np.array([[0.0], [0.25], [20.0]]), (1, len(features)))
        train_keys = [("a", str(i)) for i in range(4)] + [("b", "4")]
        held_out_keys = [("c", "0"), ("c", "1"), ("d", "2")]
        residual = np.array([2.0, -4.0, 1.0])
        single, paired = diagnostics.residual_tables("S1", "E1", features, train, held_out, train_keys, held_out_keys, residual)
        self.assertEqual(len(single), 10)
        self.assertEqual(len(paired), 4)
        self.assertEqual([row["held_out_cases"] for row in paired], [1, 0, 0, 2])
        self.assertIsNone(paired[1]["MAE_mm_day"])
        self.assertEqual(paired[-1]["held_out_basins"], 2)
        self.assertEqual(paired[-1]["mean_signed_error_mm_day"], -1.5)
        self.assertEqual(paired[-1]["MAE_mm_day"], 2.5)


if __name__ == "__main__":
    unittest.main()
