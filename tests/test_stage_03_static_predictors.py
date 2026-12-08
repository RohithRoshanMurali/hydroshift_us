import unittest

from src.data.static_predictors import assert_same_static, attach_static


class StaticJoinContractTests(unittest.TestCase):
    def setUp(self):
        self.gauges = ("00123456", "00987654")
        self.features = ("elev_mean",)
        self.static = [
            {"gauge_id": "00123456", "elev_mean": 500.0},
            {"gauge_id": "00987654", "elev_mean": None},
        ]
        self.daily = [
            {"gauge_id": "00123456", "date_label": "2000-01-01", "target_flow_depth_mm_day": 4.0,
             "target_discharge_qc": "A", "eligible_within_block_all_windows": True, "precip_mm": 8.0},
            {"gauge_id": "00123456", "date_label": "2000-01-02", "target_flow_depth_mm_day": None,
             "target_discharge_qc": "M", "eligible_within_block_all_windows": False, "precip_mm": 1.0},
            {"gauge_id": "00987654", "date_label": "2000-01-01", "target_flow_depth_mm_day": 0.0,
             "target_discharge_qc": "A:e", "eligible_within_block_all_windows": True, "precip_mm": 0.0},
        ]

    def attach(self, daily=None, static=None):
        return attach_static(self.daily if daily is None else daily, self.static if static is None else static,
                             self.features, self.gauges)

    def test_duplicate_static_ids_rejected_before_any_merge(self):
        with self.assertRaisesRegex(ValueError, "Duplicate static"):
            self.attach(static=[*self.static, {**self.static[0], "elev_mean": 501.0}])

    def test_static_ids_must_match_exact_authorized_set(self):
        for rows in (self.static[:1], [*self.static, {"gauge_id": "00000000", "elev_mean": 34.0}]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "Unmatched static"):
                self.attach(static=rows)

    def test_daily_ids_must_match_exact_authorized_set(self):
        for daily in (self.daily[:2], [{**self.daily[0], "gauge_id": "00000000"}, *self.daily[1:]]):
            with self.subTest(daily=daily), self.assertRaisesRegex(ValueError, "unmatched|omit"):
                self.attach(daily=daily)

    def test_short_and_numeric_ids_are_rejected(self):
        for bad in ("123456", 123456):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "eight-character"):
                self.attach(static=[{**self.static[0], "gauge_id": bad}, self.static[1]])

    def test_daily_duplicates_reject_fanout(self):
        with self.assertRaisesRegex(ValueError, "Duplicate or"):
            self.attach(daily=[*self.daily, self.daily[0]])
        with self.assertRaisesRegex(ValueError, "Duplicate static"):
            self.attach(daily=[*self.daily, self.daily[0]], static=[*self.static, self.static[0]])

    def test_valid_merge_preserves_order_count_targets_flags_and_nulls(self):
        derived = self.attach(static=self.static[::-1])
        self.assertEqual(len(derived), len(self.daily))
        self.assertEqual([{k: row[k] for k in original} for row, original in zip(derived, self.daily)], self.daily)
        self.assertEqual([row["elev_mean"] for row in derived], [500.0, 500.0, None])
        self.assertTrue(all("elev_mean" not in row for row in self.daily))

    def test_precipitation_swap_uses_same_static_inputs_and_ordered_keys(self):
        left = self.attach()
        right = self.attach([{**row, "precip_mm": row["precip_mm"] + 1.0} for row in self.daily])
        assert_same_static(left, right, self.features)
        wrong_value = [{**right[0], "elev_mean": 34.0}, *right[1:]]
        missing_feature = [right[0], right[1], {k: v for k, v in right[2].items() if k != "elev_mean"}]
        for changed in (wrong_value, missing_feature, right[::-1], right[:-1]):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "arms differ"):
                assert_same_static(left, changed, self.features)

    def test_colliding_static_field_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "collides"):
            self.attach(daily=[{**self.daily[0], "elev_mean": 700.0}, *self.daily[1:]])


if __name__ == "__main__":
    unittest.main()
