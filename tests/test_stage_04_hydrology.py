import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_hydrology import summarize
from src.data import development_profile as eda
from src.data import hydrological_diagnostics as hydro


class HydrologicalDiagnosticsTests(unittest.TestCase):
    def test_exact_lag_and_accumulation_windows(self):
        rain = list(range(32))
        rain[30:] = [10_000, 20_000]
        descriptors = hydro.rain_descriptors(rain, 30)
        self.assertEqual(descriptors["daily_lag_1d"], 29)
        self.assertEqual(descriptors["daily_lag_14d"], 16)
        self.assertEqual(descriptors["prior_7d_excluding_issue"], sum(range(22, 29)))
        self.assertEqual(descriptors["sum_3d_through_issue"], sum(range(27, 30)))
        self.assertEqual(descriptors["sum_30d_through_issue"], sum(range(30)))

    def test_matched_mask_uses_issue_weather_and_preserves_valid_zero_flow(self):
        first = date(1999, 12, 1)
        rows = []
        for i in range(34):
            weather = {
                eda.RAIN[0]: float(i), eda.RAIN[1]: 2.0 * i,
                eda.WEATHER[0]: -2 if i == 29 else 1, eda.WEATHER[1]: 3,
            }
            flow, qc = {30: (2.0, "A"), 31: (None, "M"), 32: (0.0, "A:e"), 33: (3.0, "A")}.get(i, (1.0, "A"))
            rows.append(eda.BasinDay(first + timedelta(days=i), weather, flow, qc, "", i + 1))
        swe = [1.0] * len(rows)
        swe[29] = 0.0
        first_case, zero_case, high_case = list(hydro.matched_cases(rows, swe, high_threshold=2.0))
        self.assertEqual(first_case.target_label, date(1999, 12, 31))
        self.assertEqual(first_case.temperature_state, "spans_freezing")
        self.assertEqual(first_case.snow_state, "swe_declined")
        self.assertEqual(first_case.rain[eda.RAIN[0]]["daily_lag_1d"], 29.0)
        self.assertEqual(first_case.rain[eda.RAIN[1]]["daily_lag_1d"], 58.0)
        self.assertFalse(first_case.high_flow)
        self.assertTrue(high_case.high_flow)
        self.assertEqual((zero_case.flow, zero_case.quality), (0, "A:e"))
        self.assertEqual(zero_case.target_label, date(2000, 1, 2))

    def test_rank_ties_constant_and_short_subsets(self):
        self.assertEqual(hydro.midranks([0, 2, 0, 1]), [1.5, 4, 1.5, 3])
        values = [i // 2 for i in range(30)]
        ranks = hydro.midranks(values)
        self.assertAlmostEqual(hydro.rank_correlation(values, ranks), 1.0)
        self.assertIsNone(hydro.rank_correlation([0] * 30, ranks))
        self.assertIsNone(hydro.rank_correlation([0, 1], [1, 2]))

    def test_reversed_temperature_keeps_matched_flow_and_records_raw_values(self):
        gauge = "11237500"
        first = date(2011, 4, 20)
        rows = []
        for i in range(33):
            tmin, tmax = (1.10, -0.13) if i in (29, 30) else (0.0, 0.0)
            weather = {eda.RAIN[0]: 2.0, eda.RAIN[1]: 3.0, hydro.TMIN: tmin, hydro.TMAX: tmax}
            flow, flag = (None, "M") if i == 31 else (2.0, "A")
            rows.append(eda.BasinDay(first + timedelta(days=i), weather, flow, flag, "", i + 1))
        scopes = {"population_A": {gauge}, "population_B": {gauge}}
        tables, flags = hydro.diagnose({gauge: rows}, {gauge: [0.0] * len(rows)},
                                       {gauge: {"stratum": "continental_or_mixed"}}, scopes, {gauge: 1.0})
        self.assertEqual(len(flags), 2)
        self.assertEqual(flags[0], {"gauge_id": gauge, "issue_date_label": "2011-05-19",
                                    "next_date_label": "2011-05-20", "matched_target": True,
                                    hydro.TMIN: 1.10, hydro.TMAX: -0.13})
        self.assertFalse(flags[1]["matched_target"])
        overall = next(row for row in tables["high_flow_context"] if row["target_season"] == "all_seasons")
        self.assertEqual((overall["target_days"], overall["high_flow_days"],
                          overall["issue_temperature_order_flag_days"]), (2, 2, 1))
        temp_bins = [row for row in tables["temperature_response"] if row["target_season"] == "all_seasons"
                     and row["feature"] == "daily_lag_1d"]
        self.assertEqual(sum(row["target_days"] for row in temp_bins), 1)
        self.assertEqual(temp_bins[0]["target_days"], 1)
        snow = next(row for row in tables["snow_context"] if row["target_season"] == "all_seasons"
                    and row["swe_state_from_t_minus_1_to_t"] == "zero_swe_both_days")
        self.assertEqual((snow["target_days"], snow["issue_days_with_valid_temperature_order"]), (2, 1))

    def test_count_reconciliation_rejects_unmatched_support(self):
        table = {"high_flow_context": [{
            "gauge_id": "00000001", "target_season": "all_seasons", "target_days": 90, "high_flow_days": 4,
            "issue_temperature_order_flag_days": 2,
            "high_days_both_wet": 1, "high_days_daymet_only_wet": 1, "high_days_pardig_only_wet": 1,
            "high_days_neither_wet": 1,
        }]}
        scopes = {"population_A": {"00000001"}}
        receipt = {"population_A": {"eligible_pairs_with_30d_history": 90}}
        summary = summarize(table, scopes, receipt)["population_A"]
        self.assertEqual(summary["high_flow_days"], 4)
        self.assertEqual(summary["target_days_with_valid_issue_temperature_order"], 88)
        receipt["population_A"]["eligible_pairs_with_30d_history"] -= 1
        with self.assertRaisesRegex(ValueError, "counts disagree"):
            summarize(table, scopes, receipt)
