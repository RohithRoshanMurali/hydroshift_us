import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_baseline_freeze import BASELINE_CONFIG, audit_masks, validate_spec
from src.data import development_profile as eda
from src.evaluation import baseline_splits as split
from src.features import baseline_weather as weather


class BaselineFreezeTests(unittest.TestCase):
    def test_feature_offsets_and_only_selected_rain_changes(self):
        spec = json.loads((ROOT / BASELINE_CONFIG).read_bytes())
        inventory = validate_spec(spec)
        history = [{eda.RAIN[0]: float(i), eda.RAIN[1]: 2.0 * i,
                    **{field: 0.5 * i for field in eda.WEATHER}} for i in range(90)]
        static = {"elev_mean": 210.0, "slope_mean": 17.0}
        b1 = weather.feature_vector(history, static, eda.RAIN[0])
        b2 = weather.feature_vector(history, static, eda.RAIN[1])
        left = {row["feature"]: value for row, value in zip(inventory, b1, strict=True)}
        self.assertEqual(left["precipitation_t"], 89)
        self.assertEqual(left["precipitation_t_minus_6d"], 83)
        self.assertEqual(left["precipitation_prior_7d_excluding_t"], sum(range(82, 89)))
        self.assertEqual(left["precipitation_sum_90d"], sum(range(90)))
        self.assertEqual(left["daymet_tmin_c_mean_7d"], 43)
        self.assertEqual(left["elev_mean"], 210)
        for row, a, b in zip(inventory, b1, b2, strict=True):
            self.assertEqual(b, a if row["B1_source"] == row["B2_source"] else 2 * a)
        with self.assertRaisesRegex(ValueError, "full 90-day history"):
            weather.feature_vector(history[1:], static, eda.RAIN[0])

    def test_group_and_target_overlap_guards(self):
        train = {"design": "spatial", "fold": "S1", "role": "train", "gauge_id": "00123456",
                 "group_id": "example_group", "target_first": "2000-01-02", "target_last": "2001-12-31"}
        test = {**train, "role": "validation", "gauge_id": "00987654"}
        with self.assertRaisesRegex(ValueError, "Connectivity groups overlap"):
            split.verify_isolation([train, test])
        train["design"] = test["design"] = "temporal"
        test["gauge_id"] = train["gauge_id"]
        test["target_first"] = "2001-12-31"
        with self.assertRaisesRegex(ValueError, "Chronological target windows overlap"):
            split.verify_isolation([train, test])
        test["target_first"], test["target_last"] = "2002-01-01", "2002-12-31"
        split.verify_isolation([train, test])

    def test_prediction_manifest_includes_weather_supported_missing_targets(self):
        start = date(2008, 10, 2)
        dates = [start + i * eda.DAY for i in range(94)]
        bad_target = date(2009, 1, 1)
        basin = [
            eda.BasinDay(day, {}, None if day == bad_target else 2.0, "M" if day == bad_target else "A",
                         "M" if day + eda.DAY == bad_target else "A", i + 1)
            for i, day in enumerate(dates)
        ]
        window = bad_target, date(2009, 1, 3)
        predictors = split.predictor_range(basin, window, 90)
        self.assertEqual(predictors["predictor_keys"], 3)
        self.assertEqual(predictors["predictor_target_first"], "2009-01-01")
        self.assertEqual(predictors["earliest_weather_date"], "2008-10-03")
        self.assertEqual(predictors["latest_weather_date"], "2009-01-02")
        gauge = "00123456"
        record = {"gauge_id": gauge, "group_id": "group", "stratum": "dry", "design": "temporal",
                  "fold": "T1", "population": "population_A", "role": "validation",
                  "target_first": "2009-01-01", "target_last": "2009-01-03"}
        prior = {**record, "eligible_90d": 2, "eligible_A_only_90d": 2}
        mask = {**record, "reference_days": 2, "A_only_days": 2}
        self.assertEqual(audit_masks({gauge: basin}, 90, [prior], [mask])["verified_basin_fold_masks"], 1)
        mask["reference_days"] = 3
        with self.assertRaisesRegex(ValueError, "Reconstructed common case counts differ"):
            audit_masks({gauge: basin}, 90, [prior], [mask])
