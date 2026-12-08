import base64
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import colab_stage_03_development_1999_2014 as development
from colab_stage_03_benchmark_2004 import save_checkpoint
from colab_stage_03_expansion_trial_2004 import DAYMET_FIELDS, describe_coverage, summarize_report as summarize_trial
from colab_stage_03_gap_recovery import crc32c_base64
from src.data.multiyear_coverage import DAY, add_history_availability


def row(label, *, target=10.0, local=2.0):
    return {
        "gauge_id": "00000001", "date_label": label, "target_date_label": label + DAY,
        "daymet_precip_mm": 2.0, "daymet_row_present": True, "daymet_weather_complete": True, "daymet_source_hour": 12,
        "pardig_right_mm": 2.0, "pardig_trapezoid_mm": 2.0, "pardig_local_standard_mm": local,
        "pardig_valid_right_frames_of_96": 96, "pardig_minimum_valid_area_fraction": 1.0,
        "local_minimum_valid_area_fraction": 1.0, "discharge_row_present": True, "discharge_ft3_s": 10.0,
        "discharge_qc": "A", "target_discharge_present": target is not None,
        "target_discharge_ft3_s": target, "target_discharge_qc": "A" if target is not None else None,
    }


class DevelopmentExpansionTests(unittest.TestCase):
    def test_verified_manifest_and_reference_counts(self):
        sources = development.inventory_inputs(ROOT)
        self.assertEqual(len(sources["gauges"]), 30)
        self.assertEqual(len(sources["cache"]), 25)
        self.assertEqual(len(sources["remaining"]), 57)
        self.assertEqual(sum(row["size_bytes"] for row in sources["remaining"].values()), development.CAP)
        self.assertEqual(len(sources["camels_reuse"]), 20)
        self.assertEqual(len(sources["camels_needed"]), 40)
        self.assertEqual(len(development.checkpoint_specs(sources["gauges"])), 395)
        self.assertEqual(len(development.accepted_rows(ROOT)), 31_050)

    def test_formatter_uses_actual_aggregate_schema_for_both_stages(self):
        rows = [row(date(2004, 2, 29))]
        for item in rows:
            development.apply_eligibility(item)
        add_history_availability(rows)
        trial_rows = [{**dict.fromkeys(DAYMET_FIELDS, 2.0), **rows[0],
                       **{f"rain_and_target_pair_{field}": True for field in development.RAIN_FIELDS}}]
        saved_trial = {"status": "passed", "coverage": describe_coverage(trial_rows), "remaining_expansion": dict.fromkeys(
            ("remaining_basin_days_to_build", "remaining_external_rainfall_bytes",
             "remaining_local_camels_members", "remaining_decoded_rainfall_bytes_year_batched"), 0)}
        self.assertEqual(summarize_trial(saved_trial, "trial.json")["coverage"]["eligible_within_block_pairs_all_windows"], 1)
        saved = {"status": "passed_with_source_gaps", "coverage": development.coverage_summary(rows),
                 "restart_verification": {"checkpoint_shards_reopened": 3}, "report": "verified.json"}
        result = development.summarize_report(saved)
        self.assertEqual(result["coverage"]["eligible_within_block_pairs_all_windows"], 1)
        self.assertEqual(result["checkpoint_shards_reopened"], 3)

    def test_exact_next_days_and_matched_sample_exclusions(self):
        rows = [row(date(2004, 2, 28), local=None), row(date(2004, 2, 29)), row(date(2004, 3, 1), target=None)]
        for item in rows:
            development.apply_eligibility(item)
        add_history_availability(rows)
        self.assertEqual(development.verify_basin(rows)["leap_transitions"], 2)
        totals = development.coverage_summary(rows)
        self.assertEqual(totals["eligible_by_precipitation_variant_before_matching"]["daymet_precip_mm"], 2)
        self.assertEqual(set(totals["eligible_by_precipitation_variant_after_matching"].values()), {1})
        self.assertEqual(totals["excluded_within_period_pair_candidates"], 2)
        self.assertEqual(rows[-1]["common_all_windows_history_days"], 2)
        with self.assertRaisesRegex(ValueError, "successor"):
            development.verify_basin([rows[0], rows[2]])
        end = row(date(2014, 12, 31))
        development.apply_eligibility(end)
        self.assertFalse(end["eligible_within_block_all_windows"])

    def test_committed_shard_reopens_and_corruption_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shard.json"
            payload = {"gauge_id": "00000001", "rows": [{"date_label": "2000-02-29", "pardig_right_mm": 1.0}]}
            save_checkpoint(path, "scope", payload)
            self.assertEqual(development.reopen_shard(path, "scope", "00000001", ["2000-02-29"]), payload)
            with self.assertRaisesRegex(ValueError, "calendar"):
                development.reopen_shard(path, "scope", "00000001", ["2000-03-01"])
            path.write_bytes(path.read_bytes().replace(b"1.0", b"2.0"))
            with self.assertRaisesRegex(ValueError, "integrity"):
                development.reopen_shard(path, "scope", "00000001", ["2000-02-29"])

    def test_crc32c_known_check_value(self):
        self.assertEqual(base64.b64decode(crc32c_base64(b"123456789")).hex(), "e3069283")


if __name__ == "__main__":
    unittest.main()
