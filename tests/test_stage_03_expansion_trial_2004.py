import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import colab_stage_03_expansion_trial_2004 as trial
from colab_stage_03_expansion_trial_2004 import DATES, FRAMES, GAUGES, daily_rows, preflight
from pardig_trial_transfer import CAP, pinned_url, receive
from src.data.multiyear_coverage import DAY


class ExpansionTrialTests(unittest.TestCase):
    def test_passed_report_summary_uses_the_coverage_aggregate(self):
        report = {"status": "passed", "coverage": trial.describe_coverage([]), "remaining_expansion": {
            "remaining_basin_days_to_build": 0, "remaining_external_rainfall_bytes": 0,
            "remaining_local_camels_members": 0, "remaining_decoded_rainfall_bytes_year_batched": 0,
        }}
        summary = trial.summarize_report(report, "report.json")
        self.assertEqual(summary["coverage"]["eligible_within_block_pairs_all_windows"], 0)
        self.assertEqual(summary["report"], "report.json")

    def test_preflight_uses_the_exact_verified_trial_inventory(self):
        _, _, trial, _, _, objects = preflight(ROOT)
        self.assertEqual(len(trial["local_camels_members"]), 10)
        self.assertEqual(len(objects), 11)
        self.assertEqual(sum(row["size_bytes"] for row in objects.values()), CAP)
        self.assertEqual(len(FRAMES), 35169)
        self.assertEqual(len(DATES), 366)

    def test_transfer_body_reader_stops_at_the_reserved_size(self):
        record = {"key": "precipitation/c/0/0/0", "url": "https://storage.googleapis.com/example",
                  "generation": "1", "size_bytes": 3, "md5_base64": "md5", "crc32c_base64": "crc32c"}
        stream = io.BytesIO(b"abcdef")

        def read(size, *, decode_content):
            self.assertFalse(decode_content)
            return stream.read(size)

        response = SimpleNamespace(url=pinned_url(record), status_code=200,
                                   headers={"Content-Length": "3", "x-goog-generation": "1"},
                                   raw=SimpleNamespace(read=read))
        attempt = {}
        self.assertEqual(receive(response, record, attempt), b"abc")
        self.assertEqual(attempt["observed_bytes"], 3)
        self.assertEqual(stream.tell(), 3)
        response.headers["Content-Encoding"] = "gzip"
        with self.assertRaises(ValueError):
            receive(response, record, {})
        self.assertEqual(stream.tell(), 3)

    @staticmethod
    def example_checkpoints():
        checkpoints = {}
        for gauge in GAUGES:
            rows = []
            for index, label in enumerate(DATES):
                missing = index == 59
                has_target = index + 1 < len(DATES)
                target_missing = index + 1 == 59
                rows.append({"gauge_id": gauge, "date_label": label.isoformat(),
                             "target_date_label": (label + DAY).isoformat(), "discharge_row_present": True,
                             "discharge_ft3_s": None if missing else 1.0, "discharge_qc": "M" if missing else "A",
                             "target_discharge_ft3_s": None if target_missing or not has_target else 1.0,
                             "target_discharge_qc": None if not has_target else "M" if target_missing else "A",
                             "target_discharge_present": has_target})
            checkpoints[gauge] = {"rows": rows}
        return checkpoints

    def test_join_keeps_leap_day_missing_and_rejects_bridging(self):
        checkpoints = self.example_checkpoints()
        output = daily_rows(checkpoints)
        self.assertEqual(sum(row["date_label"].isoformat() == "2004-02-29" for row in output), 5)
        self.assertIsNone(output[58]["target_discharge_ft3_s"])
        self.assertEqual(output[58]["target_discharge_qc"], "M")
        self.assertFalse(output[365]["target_discharge_present"])
        checkpoints[GAUGES[0]]["rows"][58]["target_discharge_ft3_s"] = 1.0
        with self.assertRaisesRegex(ValueError, "exact calendar successor"):
            daily_rows(checkpoints)

    def test_restart_and_clean_rebuild_match_exactly_on_synthetic_calendar(self):
        checkpoints = self.example_checkpoints()
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            definition = work / "inputs.json"
            definition.write_text('{"pardig_raw":"cache"}')
            with patch.object(trial, "decode_rain", return_value=({}, [])), patch.object(
                trial, "build_basin", side_effect=lambda _, __, gauge, ___: {"gauge_id": gauge, **checkpoints[gauge]}
            ):
                self.assertEqual(trial.worker(ROOT, definition, "interrupt", work), trial.INTERRUPTED)
                self.assertEqual(trial.worker(ROOT, definition, "resume", work), 0)
                self.assertEqual(trial.worker(ROOT, definition, "warm", work), 0)
            resume = json.loads((work / "resume.json").read_bytes())
            warm = json.loads((work / "warm.json").read_bytes())
            self.assertEqual(resume["reused_checkpoints"], [GAUGES[0]])
            self.assertEqual(warm["reused_checkpoints"], [])
            self.assertEqual(resume["dataset_sha256"], warm["dataset_sha256"])
            self.assertEqual(resume["checkpoint_sha256"], warm["checkpoint_sha256"])
