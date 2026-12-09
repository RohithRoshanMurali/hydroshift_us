import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_05_xgboost_freeze import CONFIG, audit_inner, audit_outer_keys, freeze_roles, keys_digest
from src.evaluation import xgboost_splits as splits
from src.models.development_baselines import role_keys

SPEC = json.loads((ROOT / CONFIG).read_bytes())
RULE = SPEC["inner"]


def role(gauge, group, stratum="a", design="combined", first="2000-01-01", last="2004-12-31", kind="train"):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    return {
        "design": design, "fold": "test", "role": kind, "gauge_id": gauge, "group_id": group,
        "stratum": stratum, "target_first": first, "target_last": last, "predictor_target_first": first,
        "predictor_target_last": last, "predictor_keys": (end - start).days + 1,
        "earliest_weather_date": (start - timedelta(days=90)).isoformat(),
        "latest_weather_date": (end - timedelta(days=1)).isoformat(), "population_B_scoring_member": "True",
    }


class XGBoostSplitTests(unittest.TestCase):
    def test_group_bucket_balance_uses_lexical_gauge_strata_and_group_sizes(self):
        rows = [role("001", "g1", "a"), role("009", "g1", "b"), role("002", "g2", "a"),
                role("003", "g3", "a"), role("004", "g4", "b"), role("005", "g5", "b")]
        expected = {"g1": 0, "g2": 1, "g3": 2, "g4": 3, "g5": 1}
        self.assertEqual(splits.spatial_buckets(rows, 4), expected)
        self.assertEqual(splits.spatial_buckets(reversed(rows), 4), expected)

    def test_spatial_roles_keep_dates_and_hold_out_whole_groups(self):
        train = [role(str(i), f"g{i}", design="spatial") for i in range(4)]
        train += [role("6", "g0", design="spatial")]
        parts = splits.inner_partitions(train, {row["gauge_id"] for row in train}, RULE, 90)
        self.assertEqual([row["gauge_id"] for row in parts["I1"]["validation"]], ["0", "6"])
        self.assertTrue(all(row["target_first"] == "2000-01-01" and row["target_last"] == "2004-12-31"
                            for part in parts.values() for rows in part.values() for row in rows))
        for roles in parts.values():
            splits.verify_partition(roles, train, [], set(), 90)

    def test_temporal_uses_last_two_training_years_and_allows_cross_partition_overlap(self):
        train = [role("001", "g1", design="temporal")]
        holdout = [role("001", "g1", design="temporal", first="2005-01-01", last="2006-12-31",
                        kind="validation")]
        parts = splits.inner_partitions(train, {"001"}, RULE, 90)
        first_train, first_val = splits.verify_partition(parts["I1"], train, holdout, set(), 90)
        last_train, last_val = splits.verify_partition(parts["I2"], train, holdout, set(), 90)
        self.assertEqual(first_val[0], ("001", "2003-01-01"))
        self.assertEqual(last_val[0], ("001", "2004-01-01"))
        self.assertTrue(set(first_train) < set(last_train))
        self.assertTrue(set(first_val) <= set(last_train))

    def test_combined_roles_hold_out_group_across_all_training_years(self):
        train = [role(str(i), f"g{i}") for i in range(4)]
        parts = splits.inner_partitions(train, {"0", "1", "2", "3"}, RULE, 90)
        first = parts["I1"]
        self.assertEqual([row["group_id"] for row in first["validation"]], ["g0"])
        self.assertEqual({row["target_last"] for row in first["train"]}, {"2002-12-31"})
        self.assertEqual({row["target_first"] for row in first["validation"]}, {"2003-01-01"})
        splits.verify_partition(first, train, [], {"other"}, 90)
        with self.assertRaisesRegex(ValueError, "leaves the outer training role"):
            splits.verify_partition(first, train, [], {"g0"}, 90)
        with self.assertRaisesRegex(ValueError, "escape the outer-training mask"):
            splits.verify_partition(first, train, [role("0", "g0", first="2003-01-01", last="2003-12-31")],
                                    set(), 90)

    def test_inner_support_counts_only_basins_with_thirty_dates(self):
        train = role("001", "g1", last="2000-01-02")
        adequate = role("002", "g2", last="2000-01-30", kind="validation")
        short = role("003", "g3", last="2000-01-29", kind="validation")
        no_observations = role("004", "g4", last="2000-01-30", kind="validation")
        roles = {"train": [train], "validation": [adequate, short, no_observations]}
        keys = role_keys(roles["train"]), role_keys(roles["validation"])
        observed = {*role_keys([train, adequate, short])}
        summary, basins = audit_inner(("combined", "test"), "I1", roles, keys, observed, 30)
        self.assertEqual((summary["status"], summary["validation_scored_keys"]), ("supported", 30))
        self.assertEqual([row["included_in_selection"] for row in basins], [True, False, False])
        self.assertEqual([row["observed_dates"] for row in basins], [30, 29, 0])

    def test_fallback_skips_both_inner_runs_and_preserves_outer_refits(self):
        train = [role(str(i), f"g{i}", design="spatial", last="2000-01-29" if i else "2000-01-30")
                 for i in range(4)]
        val = [role("5", "g5", design="spatial", kind="validation", last="2000-01-15")]
        train_keys, val_keys = role_keys(train), role_keys(val)
        key = ("spatial", "test")
        accepted = {"fold": "test", "training_predictor_keys": str(len(train_keys)),
                    "training_scored_keys": str(len(train_keys)), "training_key_sha256": keys_digest(train_keys),
                    "prediction_keys": str(len(val_keys)), "prediction_key_sha256": keys_digest(val_keys)}
        tables = freeze_roles({key: {"train": train, "validation": val}}, {key: accepted}, set(train_keys),
                              set(), SPEC)
        schedule = tables["fit_schedule"][0]
        self.assertEqual((schedule["configuration_method"], schedule["unsupported_inner_partitions"]),
                         ("fallback", "I2"))
        self.assertEqual((schedule["scheduled_inner_fits"], schedule["scheduled_outer_fits"]), (0, 2))
        with self.assertRaisesRegex(ValueError, "differ from the baseline"):
            audit_outer_keys(train_keys, train_keys[:-1], val_keys, accepted)


if __name__ == "__main__":
    unittest.main()
