import importlib.util
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_s1_score import event_index, join_rows, label_contrast, score_keys, summarize_negatives
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules

HAS_NUMPY = importlib.util.find_spec("numpy") is not None


class S1ScoreTests(unittest.TestCase):
    def test_join_preserves_unscored_keys_and_flags_changed_comparator(self):
        fixed, alt = [], []
        for day in ("2000-04-01", "2000-04-02"):
            key = {"design": "spatial", "fold": "S1", "gauge_id": "00123456",
                   "target_date_label": day, "issue_date_label": (date.fromisoformat(day) - timedelta(days=1)).isoformat()}
            fixed.append({**key, "regional_reference_mm_day": "1", "B1_mm_day": "0", "B1_raw_mm_day": "-2",
                          "B2_mm_day": "2", "B2_raw_mm_day": "2"})
            alt.append({**key, "utc_trapezoid": "3", "utc_trapezoid_raw": "3",
                        "local_standard": "0", "local_standard_raw": "-1"})
        scored = [{**fixed[1], "observed_mm_day": "5", "discharge_qc": "A:e", "above_Q95": "False"}]
        joined = list(join_rows(alt, fixed, scored, 0.0))
        self.assertIsNone(joined[0][-1])
        self.assertEqual(joined[1][-1], scored[0])
        self.assertEqual(joined[1][2]["utc_right"], 2.0)
        scored[0]["B2_mm_day"] = "3"
        with self.assertRaisesRegex(ValueError, "fixed scored predictions differ"):
            list(join_rows(alt, fixed, scored, 0.0))

    @unittest.skipUnless(HAS_NUMPY, "NumPy required for paired scoring")
    def test_shared_q95_events_and_both_score_masks(self):
        first = date(2000, 1, 1)
        dates = [first + timedelta(days=i) for i in range(500)]
        key = ("spatial", "S1", "00123456")
        role = dict(zip(("design", "fold", "gauge_id"), key, strict=True))
        role.update(group_id="g", stratum="test", population_B_scoring_member="True",
                    target_first=first.isoformat(), target_last=dates[-1].isoformat(), predictor_keys="500")
        observed = {
            day: rules.Observation(20.0 if i in range(10, 251, 10) else 1.0, "A:e" if i == 10 else "A")
            for i, day in enumerate(dates)
        }
        support = rules.scoring_support(observed)
        expected = {k: "" if v is None else str(v) for k, v in support.items()} | {"predictor_keys": "500"}
        rows = [
            ((*key, day.isoformat()), dict(daymet=0, utc_right=2, utc_trapezoid=3, local_standard=-1),
             dict(median=1, daymet=0, utc_right=2, utc_trapezoid=3, local_standard=0),
             dict(observed_mm_day=obs.depth, discharge_qc=obs.quality,
                  above_Q95=str(obs.depth > support["observed_Q95_mm_day"]))) for day, obs in observed.items()
        ]
        parts, events, coverage, negative = score_keys(rows, {key: role}, {key: expected})
        self.assertEqual(coverage[0]["primary_complete_events"], 25)
        self.assertEqual(coverage[0]["A_only_complete_events"], 24)
        utc = ("utc_trapezoid", "utc_right")
        daymet = ("utc_trapezoid", "daymet")
        self.assertEqual(len(events[utc]), 49)
        self.assertEqual(event_index(events[utc]), event_index(events[daymet]))
        pooled = results.basin_tables(parts[utc])[1]
        primary = next(row for row in pooled if row["quality"] == "primary" and row["flow"] == "high_flow")
        labelled = label_contrast(primary, *utc)
        self.assertEqual(labelled["delta_MAE_candidate_minus_comparator"], -1.0)
        self.assertEqual(labelled["comparator_MAE"], 18.0)
        self.assertEqual(labelled["candidate_MAE"], 17.0)
        local = next(row for row in summarize_negatives(negative)
                     if row["population"] == "A" and row["arm"] == "local_standard")
        self.assertEqual(local["predictor_negative_fraction"], 1.0)
