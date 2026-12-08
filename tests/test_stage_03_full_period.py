import base64
import hashlib
import io
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import pardig_full_period_transfer as transfer  # noqa: E402
from colab_stage_03_full_period_1999_2014 import (  # noqa: E402
    CORE_END, CORE_FIRST, DATES, GAUGES, HISTORY_FIELDS, new_windows, rainfall_magnitude, verify_core_preservation,
)
from colab_stage_03_gap_recovery import crc32c_base64  # noqa: E402


class RawBody(io.BytesIO):
    def read(self, size, *, decode_content):
        if decode_content:
            raise AssertionError("Expected original archive bytes.")
        return super().read(size)


def fixture():
    bodies, records, spec = {}, [], {}
    for index, (key, (gen, size, _, _)) in enumerate(transfer.APPROVED.items()):
        body = bytes([index + 1]) * size
        md5 = base64.b64encode(hashlib.md5(body, usedforsecurity=False).digest()).decode()
        crc = crc32c_base64(body)
        spec[key] = (gen, size, md5, crc)
        records.append({"key": key, "generation": gen, "size_bytes": size, "md5_base64": md5,
                        "crc32c_base64": crc, "url": f"{transfer.STORE}/{key}",
                        "local_path": f"zarr_chunks/{transfer.LAYOUT}/{key}"})
        bodies[key] = body
    return bodies, records, spec


def session_for(bodies, by_key, *, changed_generation=None, truncated_key=None):
    session = MagicMock()

    def response(url, byte_range=None):
        key = url.removeprefix(f"{transfer.STORE}/")
        record = by_key[key]
        reply = MagicMock()
        reply.__enter__.return_value = reply
        body = bodies[key]
        headers = {"x-goog-generation": record["generation"], "Content-Length": str(len(body))}
        status = 200
        if byte_range is not None:
            start, stop = map(int, byte_range.removeprefix("bytes=").split("-"))
            headers["Content-Range"] = f"bytes {start}-{stop}/{len(body)}"
            body = body[start:stop + 1]
            headers["Content-Length"] = str(len(body))
            status = 206
            if key == truncated_key:
                body = body[:5]
        elif key == changed_generation:
            headers["x-goog-generation"] = "changed"
        reply.headers = headers
        reply.status_code = status
        reply.raw = RawBody(body)
        return reply

    session.head.side_effect = lambda url, **kw: response(url)
    session.get.side_effect = lambda url, **kw: response(url, kw["headers"]["Range"])
    return session


class FullPeriodChecks(unittest.TestCase):
    def test_exact_allowlist_all_heads_before_download_and_cached_resume(self):
        payloads, records, approved = fixture()
        with TemporaryDirectory() as tmp, patch.object(transfer, "APPROVED", approved):
            work = Path(tmp)
            session = session_for(payloads, {obj["key"]: obj for obj in records})
            report = {}
            transfer.fetch_coordinates(work / "raw", work / "staging", records, report, session)
            calls = [call[0] for call in session.method_calls]
            self.assertEqual(calls[:6], ["head"] * 6)
            self.assertEqual(calls[6:], ["get"] * 24)
            self.assertEqual(report["archive_bytes_observed_this_run"], 375672)
            self.assertEqual(report["archive_bytes_charged_cumulative"], 375672)
            self.assertEqual(report["archive_bytes_charged_but_unconfirmed"], 0)
            for call in session.get.call_args_list:
                key = call.args[0].removeprefix(f"{transfer.STORE}/")
                self.assertEqual(call.kwargs["params"]["generation"], approved[key][0])
                self.assertFalse(call.kwargs["allow_redirects"])
            ledger = transfer.read_ledger(work / "staging" / "transfer_ledger.json")
            self.assertEqual({key: value["bytes"] for key, value in ledger["prefixes"].items()},
                             {key: len(data) for key, data in payloads.items()})
            idle = MagicMock()
            resumed = {}
            transfer.fetch_coordinates(work / "raw", work / "staging", records, resumed, idle)
            self.assertEqual(resumed["archive_bytes_observed_this_run"], 0)
            self.assertEqual(resumed["archive_bytes_charged_cumulative"], 375672)
            self.assertTrue(all(item["reused"] for item in resumed["verified_objects"]))
            idle.get.assert_not_called()
            idle.head.assert_not_called()

    def test_changed_provider_metadata_blocks_all_archive_requests(self):
        payloads, records, approved = fixture()
        with TemporaryDirectory() as tmp, patch.object(transfer, "APPROVED", approved):
            work = Path(tmp)
            session = session_for(payloads, {obj["key"]: obj for obj in records}, changed_generation="time/c/9")
            with self.assertRaisesRegex(ValueError, "generation mismatch"):
                transfer.fetch_coordinates(work / "raw", work / "staging", records, {}, session)
            session.get.assert_not_called()

    def test_interrupted_range_after_first_object_cannot_restart_over_cap(self):
        payloads, records, approved = fixture()
        with TemporaryDirectory() as tmp, patch.object(transfer, "APPROVED", approved):
            work = Path(tmp)
            session = session_for(payloads, {obj["key"]: obj for obj in records}, truncated_key="time/c/5")
            report = {}
            with self.assertRaisesRegex(OSError, "Incomplete body"):
                transfer.fetch_coordinates(work / "raw", work / "staging", records, report, session)
            self.assertEqual(report["archive_bytes_observed_cumulative"], 62612 + 5)
            self.assertEqual(report["archive_bytes_charged_cumulative"], 62612 + 16384)
            self.assertTrue((work / "raw" / records[0]["local_path"]).is_file())
            idle = MagicMock()
            with self.assertRaisesRegex(RuntimeError, "remaining cap"):
                transfer.fetch_coordinates(work / "raw", work / "staging", records, {}, idle)
            idle.head.assert_not_called()
            idle.get.assert_not_called()

    def test_calendar_new_blocks_complement_core_without_overlap(self):
        self.assertEqual(len(DATES), 5844)
        self.assertEqual(len(DATES) * len(GAUGES), 29220)
        self.assertEqual((len(DATES) - 1) * len(GAUGES), 29215)
        self.assertEqual([first.year for first, _, _, _ in new_windows()], [1999, *range(2005, 2015)])
        self.assertEqual(sum((end - first).days for first, end, _, _ in new_windows()), len(DATES) - (CORE_END - CORE_FIRST).days)
        self.assertEqual([label.year for label in DATES if (label.month, label.day) == (2, 29)], [2000, 2004, 2008, 2012])

    def test_source_values_cannot_change_when_new_history_is_available(self):
        before = {"gauge_id": "02481510", "date_label": date(2004, 12, 31), "target_date_label": CORE_END,
                  "daymet_precip_mm": 3.0, "target_discharge_ft3_s": 100.0, "target_within_block": False,
                  **dict.fromkeys(HISTORY_FIELDS, 5)}
        after = {**before, "target_within_block": True, **dict.fromkeys(HISTORY_FIELDS, 370)}
        report = verify_core_preservation([before], [after])
        self.assertEqual(report["relative_period_edge_field_changes"], {"target_within_block": 1})
        self.assertEqual(report["derived_history_field_changes"], dict.fromkeys(HISTORY_FIELDS, 1))
        with self.assertRaisesRegex(ValueError, "accepted core value changed"):
            verify_core_preservation([before], [{**after, "target_discharge_ft3_s": 101.0}])

    def test_magnitude_classes_keep_missing_distinct_from_dry_and_extreme(self):
        self.assertEqual([rainfall_magnitude(value) for value in (None, 0, 0.9, 1, 10, 25, 50, 500)],
                         ["utc_missing", "dry_0", "positive_below_1", "1_to_below_10", "10_to_below_25",
                          "25_to_below_50", "50_or_more", "50_or_more"])
