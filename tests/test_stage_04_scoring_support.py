import unittest
from datetime import date

from src.data import development_profile as eda
from src.evaluation import development_scoring as scoring


class DevelopmentScoringTests(unittest.TestCase):
    def test_scoring_mask_follows_target_date_and_past_weather(self):
        start = date(2008, 12, 31)
        states = ("A", "A:e", "M", "A", "A")
        flows = (10, 0, None, 3, 6)
        days = [eda.BasinDay(start + i * eda.DAY, {}, flows[i], state, states[i + 1] if i + 1 < len(states) else "",
                             90 if i != 2 else 89) for i, state in enumerate(states)]
        result = scoring.evaluation_observations(days, (date(2009, 1, 1), date(2009, 1, 3)), 90)
        self.assertEqual(result, {date(2009, 1, 1): scoring.Observation(0, "A:e")})

    def test_prediction_coverage_requires_every_arm_and_exact_finite_keys(self):
        keys = {("00000001", date(2000, 1, 2))}
        key = next(iter(keys))
        arms = ("Daymet", "PARDIG-LR")
        result = scoring.verify_prediction_coverage(keys, arms, {"Daymet": [(key, 0)], "PARDIG-LR": [(key, -1)]})
        self.assertEqual(result["PARDIG-LR"][key], -1)
        for name, predictions in (
            ("duplicate", [(key, 0), (key, 1)]), ("absent", []),
            ("nonfinite", [(key, float("nan"))]), ("unexpected", [(("00000002", key[1]), 1)]),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                scoring.verify_prediction_coverage(keys, arms, {"Daymet": [(key, 0)], "PARDIG-LR": predictions})
        with self.assertRaisesRegex(ValueError, "arms differ"):
            scoring.verify_prediction_coverage(keys, arms, {"Daymet": [(key, 0)]})

    def test_event_windows_bridge_one_observed_low_day_and_censor_missing_shoulders(self):
        first = date(2000, 1, 1)
        labels = [first + i * eda.DAY for i in range(11)]
        flow = dict.fromkeys(labels, scoring.Observation(1, "A"))
        del flow[labels[8]]
        events, censored = scoring.event_windows(flow, {labels[i] for i in (1, 3, 6, 9)})
        expected = [scoring.EventWindow(labels[0], labels[4]), scoring.EventWindow(labels[5], labels[7])]
        self.assertEqual(events, expected)
        self.assertEqual(censored, 1)
        self.assertTrue(set(events[0].labels()).isdisjoint(events[1].labels()))

    def test_strict_quantile_excludes_ties_and_gates_small_reference(self):
        first = date(2000, 1, 1)
        values = [0] * 361 + [10] * 20 + [20] * 19
        observations = {first + i * eda.DAY: scoring.Observation(v, "A") for i, v in enumerate(values)}
        support = scoring.scoring_support(observations)
        self.assertEqual(support["observed_Q95_mm_day"], 10)
        self.assertEqual(support["observations_tied_at_Q95"], 20)
        self.assertEqual(support["primary_high_flow_days"], 19)
        self.assertEqual(support["primary_high_flow_support"], "too_few_high_flow_days")
        self.assertEqual(scoring.scoring_support({})["primary_high_flow_support"], "short_reference")

    def test_a_only_uses_same_threshold_and_requires_all_a_event_window(self):
        first = date(2000, 1, 1)
        days = {first + i * eda.DAY: scoring.Observation(20 if i in range(10, 251, 10) else 1,
                                                        "A:e" if i in (10, 19) else "A") for i in range(500)}
        support = scoring.scoring_support(days)
        self.assertEqual(support["primary_high_flow_days"], 25)
        self.assertEqual(support["primary_complete_events"], 25)
        self.assertEqual(support["A_only_high_flow_days"], 24)
        self.assertEqual(support["A_only_complete_events"], 23)
        self.assertEqual(support["A_only_high_flow_support"], "supported")
