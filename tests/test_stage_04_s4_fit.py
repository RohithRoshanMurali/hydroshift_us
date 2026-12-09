import csv
import gzip
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s4_fit import PREDICTION_COLUMNS, population_folds, verify_baseline_subset
from src.evaluation.sensitivity_masks import role_at_history


class S4FitTests(unittest.TestCase):
    def test_roles_are_an_exact_b_subset_with_no_group_reassignment(self):
        first = date(2001, 1, 1)
        base = {"design": "spatial", "fold": "S1", "target_first": "2001-01-02", "target_last": "2002-01-01"}
        approved = [
            role_at_history({**base, "role": role, "group_id": gauge, "gauge_id": gauge,
                             "population_B_scoring_member": member}, first, 90)
            for role, gauge, member in (("train", "00000001", "True"), ("train", "00000002", "False"),
                                        ("validation", "00000003", "True"))
        ]
        frozen = [{"mask": "B90", **row} for row in approved if row["population_B_scoring_member"] == "True"]
        folds, gauges = population_folds(approved, frozen, "B90", first, 90, 2)
        self.assertEqual(gauges, {"00000001", "00000003"})
        self.assertEqual(folds["spatial", "S1"]["train"], [approved[0]])
        self.assertEqual(folds["spatial", "S1"]["validation"], [approved[-1]])
        changed = [frozen[0], {**frozen[1], "role": "train"}]
        with self.assertRaisesRegex(ValueError, "does not preserve"):
            population_folds(approved, changed, "B90", first, 90, 2)

    def test_refitted_values_may_differ_but_prediction_keys_must_match_a_on_b(self):
        def prediction(gauge, median, target="2001-04-02"):
            return ("spatial", "S1", gauge, "2001-04-01", target, median, 2, 3, 2, 3)

        with TemporaryDirectory() as directory:
            candidate, fixed = (Path(directory) / n for n in ("candidate.csv.gz", "fixed.csv.gz"))

            def write(file, rows):
                with gzip.open(file, "wt", newline="") as stream:
                    csv.writer(stream).writerows((PREDICTION_COLUMNS, *rows))

            write(fixed, [prediction("00000001", 1), prediction("00000002", 1), prediction("00000003", 1)])
            write(candidate, [prediction("00000002", 8), prediction("00000003", 8)])
            gauges = {"00000002", "00000003"}
            self.assertEqual(verify_baseline_subset(candidate, fixed, gauges), 2)
            write(candidate, [prediction("00000002", 8), prediction("00000003", 8, target="2001-04-03")])
            with self.assertRaisesRegex(ValueError, "key differs"):
                verify_baseline_subset(candidate, fixed, gauges)
