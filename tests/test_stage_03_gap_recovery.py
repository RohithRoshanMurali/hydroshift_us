import base64
import hashlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import colab_stage_03_gap_recovery as recovery  # noqa: E402


class RawBody(io.BytesIO):
    def read(self, size, *, decode_content):
        if decode_content:
            raise AssertionError("Expected the unmodified response body.")
        return super().read(size)


def session_for(payload, *, head_size=None, truncate=False):
    session = MagicMock()
    head = session.head.return_value.__enter__.return_value
    head.status_code = 200
    head.headers = {"Content-Length": str(head_size if head_size is not None else len(payload)),
                    "x-goog-generation": recovery.GENERATION}

    def get(url, **kwargs):
        assert url == recovery.URL
        assert kwargs["params"] == {"generation": recovery.GENERATION}
        assert not kwargs["allow_redirects"]
        start, end = map(int, kwargs["headers"]["Range"].removeprefix("bytes=").split("-"))
        response = MagicMock()
        body = payload[start:end + 1]
        response.__enter__.return_value = response
        response.status_code = 206
        response.headers = {"Content-Length": str(len(body)), "x-goog-generation": recovery.GENERATION,
                            "Content-Range": f"bytes {start}-{end}/{len(payload)}"}
        response.raw = RawBody(body[:3] if truncate else body)
        return response

    session.get.side_effect = get
    return session


class CoordinateRecoveryTests(unittest.TestCase):
    def test_crc32c_known_vector(self):
        self.assertEqual(recovery.crc32c_base64(b"123456789"), "4waSgw==")

    def test_bounded_transfer_and_restart_from_verified_cache(self):
        data = b"a" * recovery.CAP
        md5 = base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode()
        crc = recovery.crc32c_base64(data)
        record = {**recovery.SCOPE, "md5_base64": md5, "crc32c_base64": crc}
        with TemporaryDirectory() as root, patch.multiple(recovery, SCOPE=record, MD5=md5, CRC32C=crc):
            root = Path(root)
            session = session_for(data)
            report = {}
            digest = recovery.fetch_approved(root / "raw", root / "staging", record, report, session)
            self.assertEqual(digest, recovery.sha256(data))
            self.assertEqual(report["archive_bytes_observed_this_run"], 62612)
            self.assertEqual(report["archive_bytes_charged_cumulative"], 62612)
            self.assertEqual(report["archive_bytes_charged_but_unconfirmed"], 0)
            self.assertEqual(report["verified_provider_metadata"]["size_bytes"], 62612)
            self.assertEqual(session.get.call_count, 4)
            resumed = {}
            idle_session = MagicMock()
            recovery.fetch_approved(root / "raw", root / "staging", record, resumed, idle_session)
            self.assertTrue(resumed["verified_object"]["cached_at_start"])
            self.assertEqual(resumed["archive_bytes_observed_this_run"], 0)
            self.assertEqual(resumed["archive_bytes_charged_cumulative"], 62612)
            self.assertEqual(resumed["verified_provider_metadata"], report["verified_provider_metadata"])
            idle_session.head.assert_not_called()
            idle_session.get.assert_not_called()

    def test_changed_head_size_stops_before_body_request(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            session = session_for(b"a" * recovery.CAP, head_size=recovery.CAP + 1)
            result = {}
            with self.assertRaisesRegex(ValueError, "Content-Length"):
                recovery.fetch_approved(root / "raw", root / "staging", recovery.SCOPE, result, session)
            self.assertEqual(result["archive_bytes_charged_cumulative"], 0)
            session.get.assert_not_called()

    def test_partial_transfer_charged_and_cannot_be_reissued(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            result = {}
            session = session_for(b"a" * recovery.CAP, truncate=True)
            with self.assertRaisesRegex(OSError, "Incomplete body"):
                recovery.fetch_approved(root / "raw", root / "staging", recovery.SCOPE, result, session)
            self.assertEqual(result["archive_bytes_observed_cumulative"], 3)
            self.assertEqual(result["archive_bytes_charged_cumulative"], 16384)
            self.assertEqual(result["archive_bytes_charged_but_unconfirmed"], 16381)
            self.assertEqual(session.get.call_count, 1)
            idle_session = MagicMock()
            with self.assertRaisesRegex(RuntimeError, "remaining hard byte budget"):
                recovery.fetch_approved(root / "raw", root / "staging", recovery.SCOPE, {}, idle_session)
            idle_session.head.assert_not_called()
            idle_session.get.assert_not_called()

    def test_recovery_retains_previously_verified_shifted_value(self):
        key = ("02481510", recovery.GAP_FIRST)
        prior = {key: {"pardig_local_standard_mm": 12.0, "local_minimum_valid_area_fraction": 1.0}}
        recovered = {key: {"pardig_right_mm": 7.5, "pardig_trapezoid_mm": 7.6, "pardig_local_standard_mm": 12.0 + 1e-10,
                           "pardig_valid_right_frames_of_96": 96, "pardig_minimum_valid_area_fraction": 1.0,
                           "local_minimum_valid_area_fraction": 1.0}}
        merged, report = recovery.overlay_recovery(prior, recovered)
        self.assertEqual(merged[key]["pardig_local_standard_mm"], 12.0)
        self.assertEqual(merged[key]["pardig_right_mm"], 7.5)
        self.assertEqual(report["newly_available_fields"]["pardig_right_mm"], 1)
        recovered[key]["pardig_local_standard_mm"] = 13.0
        with self.assertRaisesRegex(ValueError, "Previously available value changed"):
            recovery.overlay_recovery(prior, recovered)

    def test_unaffected_source_values_are_checked_even_when_history_changes(self):
        before = {"date_label": recovery.GAP_END, "gauge_id": "02481510", "pardig_right_mm": 4.0,
                  "common_all_windows_history_days": 1, "common_utc_history_days": 1}
        after = {**before, "common_all_windows_history_days": 600, "common_utc_history_days": 600}
        result = recovery.compare_tables([before], [after])
        self.assertEqual(result["rows_changed_only_by_derived_history"], 1)
        self.assertEqual(result["unchanged_source_and_target_rows_outside_gap"], 1)
        with self.assertRaisesRegex(ValueError, "Unexpected change"):
            recovery.compare_tables([before], [{**after, "pardig_right_mm": 5.0}])
