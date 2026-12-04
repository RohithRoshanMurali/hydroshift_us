import base64
import hashlib
import io
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_03_test_batch_2000 import (  # noqa: E402
    APPROVED, CAP, FIRST, assess_basin, assert_payload, charged_bytes, load_ledger, receive_range, verified_prefix,
)
from src.data.pilot_processing import MINUTES_PER_DAY, ORIGIN_DATE


class RawFixture(io.BytesIO):
    def read(self, size, *, decode_content):
        if decode_content:
            raise AssertionError("The bounded reader must preserve the identity-encoded body.")
        return super().read(size)


def range_response(body, length=4, status=206):
    response = Mock(status_code=status, raw=RawFixture(body))
    response.headers = {"x-goog-generation": APPROVED["time/c/0"][1], "Content-Length": str(length),
                        "Content-Range": "bytes 0-3/66724"}
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    return response


class July2000BatchTests(unittest.TestCase):
    def test_full_object_size_and_provider_checksum(self):
        data = b"four"
        digest = base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode()
        record = {"key": "fixture", "size_bytes": 4, "md5_base64": digest}
        assert_payload(data, record)
        with self.assertRaisesRegex(ValueError, "MD5 mismatch"):
            assert_payload(b"fail", record)

    def test_range_is_charged_before_get_and_commits_verified_prefix(self):
        with TemporaryDirectory(dir=ROOT / "data/interim") as directory:
            root = Path(directory)
            path, part = root / "ledger.json", root / "part"
            ledger = load_ledger(path, "fixture")
            record = {"key": "time/c/0", "url": "fixture", "size_bytes": 66_724, "generation": APPROVED["time/c/0"][1]}

            def respond(url, **kwargs):
                reserved = load_ledger(path, "fixture")["attempts"][0]
                self.assertEqual(reserved["status"], "reserved")
                self.assertEqual(kwargs["headers"]["Range"], "bytes=0-3")
                self.assertEqual(kwargs["params"]["generation"], record["generation"])
                self.assertFalse(kwargs["allow_redirects"])
                return range_response(b"data")

            session = Mock()
            session.get.side_effect = respond
            with patch("colab_stage_03_test_batch_2000.RANGE_BYTES", 4):
                self.assertEqual(receive_range(session, record, b"", part, ledger, path), b"data")
            saved = load_ledger(path, "fixture")
            self.assertEqual(charged_bytes(saved), 4)
            self.assertEqual(saved["attempts"][0]["observed_bytes"], 4)
            self.assertEqual(verified_prefix(part, "time/c/0", saved), b"data")
            part.write_bytes(b"oops")
            with self.assertRaisesRegex(ValueError, "last committed prefix"):
                verified_prefix(part, "time/c/0", saved)

    def test_truncated_response_counts_observed_bytes_without_reissuing_range(self):
        with TemporaryDirectory(dir=ROOT / "data/interim") as directory:
            root = Path(directory)
            path, part = root / "ledger.json", root / "part"
            ledger = load_ledger(path, "fixture")
            record = {"key": "time/c/0", "url": "fixture", "size_bytes": 66_724, "generation": APPROVED["time/c/0"][1]}
            session = Mock()
            session.get.return_value = range_response(b"ab")
            with patch("colab_stage_03_test_batch_2000.RANGE_BYTES", 4):
                with self.assertRaisesRegex(OSError, "after 2 range bytes"):
                    receive_range(session, record, b"", part, ledger, path)
            self.assertEqual(session.get.call_count, 1)
            saved = load_ledger(path, "fixture")
            self.assertEqual(charged_bytes(saved), 4)
            self.assertEqual(saved["attempts"][0]["observed_bytes"], 2)
            self.assertEqual(verified_prefix(part, "time/c/0", saved), b"")

    def test_budget_exhaustion_stops_before_opening_a_response(self):
        ledger = {"attempts": [{"key": key, "start": 0, "end": spec[0] - 1} for key, spec in APPROVED.items()]}
        session = Mock()
        self.assertEqual(charged_bytes(ledger), CAP)
        with self.assertRaisesRegex(RuntimeError, "budget is insufficient"):
            receive_range(session, {"size_bytes": 1}, b"", None, ledger, None)
        session.get.assert_not_called()

    def test_target_join_counts_exact_successor_and_retains_july_26_target(self):
        start = (FIRST - ORIGIN_DATE).days * MINUTES_PER_DAY
        minutes = list(range(start, start + 3 * MINUTES_PER_DAY + 8 * 60 + 15, 15))
        basin = {"gauge_id": "03049800", "polygon_area_km2": 1.0, "intersected_grid_cells": 1,
                 "grid_coverage_fraction": 1.0, "cell_weights": [{"latitude_index": 0, "longitude_index": 0,
                                                                  "area_m2": 1_000_000, "weight": 1.0}]}
        daymet = {FIRST + timedelta(days=i): (12, 0.0) for i in range(3)}
        discharge = {FIRST + timedelta(days=1): (1.0, "A"), FIRST + timedelta(days=3): (3.0, "A:e")}
        result = assess_basin(basin, (1_000_000, daymet, discharge), minutes, {(0, 0): [[2.0] * len(minutes)]})
        self.assertEqual(result["counts"]["common_next_day_pairs"], 2)
        self.assertIsNone(result["rows"][1]["target_discharge_ft3_s"])
        self.assertEqual(result["rows"][2]["target_date_label"], "2000-07-26")
        self.assertEqual(result["rows"][2]["target_discharge_qc"], "A:e")
        self.assertTrue(all(row["pardig_right_mm"] == row["pardig_local_standard_mm"] == 48.0 for row in result["rows"]))
