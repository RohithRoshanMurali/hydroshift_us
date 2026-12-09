import unittest
from datetime import date, timedelta

from src.data import development_profile as eda
from src.evaluation import development_validation as validation


class DevelopmentValidationTests(unittest.TestCase):
    def test_spatial_folds_keep_whole_groups_and_shared_population_assignment(self):
        membership = {
            "1": ("g1", "humid"), "2": ("g1", "dry"), "3": ("g2", "humid"),
            "4": ("g3", "dry"), "5": ("g4", "humid"), "6": ("g5", "dry"),
        }
        eligibility = {g: {"group_id": group, "stratum": stratum} for g, (group, stratum) in membership.items()}
        a, b = set(eligibility), {"1", "2", "4", "5"}
        held = validation.group_folds(eligibility, a, b, n_folds=2)
        groups_b = {membership[g][0] for g in b}
        self.assertEqual(sum("g1" in fold for fold in held), 1)
        self.assertTrue(held[0].isdisjoint(held[1]))
        self.assertEqual(held, validation.group_folds(dict(reversed(list(eligibility.items()))), a, b, n_folds=2))
        windows = (date(2000, 1, 2), date(2002, 12, 31))
        for fold in validation.candidate_folds(windows, held, ((date(2002, 1, 1), windows[1]),)):
            if fold.design != "temporal":
                first = validation.role_groups(fold, {group for group, _ in membership.values()})
                second = validation.role_groups(fold, groups_b)
                self.assertTrue(first["train"].isdisjoint(first["validation"]))
                self.assertEqual(second["validation"], first["validation"] & groups_b)

    def test_target_boundary_accepts_past_weather_with_separate_quality_counts(self):
        first_issue = date(2008, 10, 1)
        validation_start = date(2009, 1, 1)
        coverage_end = date(2009, 1, 3)
        flags = {date(2009, 1, 1): "A:e", date(2009, 1, 2): "M", date(2009, 1, 3): "absent_source_row"}
        days = []
        for i in range((coverage_end - first_issue).days):
            label = first_issue + timedelta(days=i)
            days.append(eda.BasinDay(label, {}, None, "", flags.get(label + eda.DAY, "A"), i + 1))
        folds = validation.candidate_folds((first_issue + eda.DAY, coverage_end), (), ((validation_start, coverage_end),))
        fold = next(folds)
        self.assertEqual(fold.training[1], date(2008, 12, 31))
        counts, bounds = validation.window_support(days, fold.validation)
        self.assertEqual(counts["target_candidates"], 3)
        self.assertEqual(counts["target_A_estimated"], 1)
        self.assertEqual(counts["target_M"], 1)
        self.assertEqual(counts["target_absent_source_row"], 1)
        self.assertEqual(counts["eligible_90d"], 1)
        self.assertEqual(counts["eligible_A_only_90d"], 0)
        self.assertEqual(counts["eligible_90d_with_weather_before_role"], 1)
        self.assertEqual(bounds["first_eligible_target_90d"], "2009-01-01")
        self.assertIsNone(validation.window_support(days, (date(2009, 1, 2), coverage_end))[1]["last_eligible_target_90d"])

    def test_invalid_target_calendar_or_overlapping_validation_windows_rejected(self):
        first = date(2000, 1, 2)
        row = eda.BasinDay(first - eda.DAY, {}, None, "", "A", 365)
        with self.assertRaisesRegex(ValueError, "target calendar"):
            validation.window_support([row, row], (first, first + eda.DAY))
        end = date(2000, 2, 5)
        with self.assertRaisesRegex(ValueError, "chronological"):
            list(validation.candidate_folds((first, end), (), ((date(2000, 2, 1), end), (end, end))))
