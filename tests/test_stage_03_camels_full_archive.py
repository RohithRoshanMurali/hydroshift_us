import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import camels_zip_recovery as tail
import colab_stage_03_camels_full_archive as full
from colab_stage_03_camels_geometry_validation import proxy_rank


class FullArchiveTests(unittest.TestCase):
    def response(self, status, headers, blocks=()):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.headers = headers
        response.raw.read.side_effect = blocks
        return response

    def test_one_exact_full_transfer_accepts_missing_get_validator(self):
        data = b"test archive bytes"
        headers = {"Content-Length": str(len(data)), "Content-Type": "application/zip"}
        response = self.response(200, headers, [data])
        with tempfile.TemporaryDirectory() as root, patch.multiple(
            full, ARCHIVE_SIZE=len(data), ARCHIVE_MD5=hashlib.md5(data).hexdigest()
        ), patch.object(full, "archive_response", return_value=response) as request:
            ledger, part = Path(root) / "ledger.json", Path(root) / "staged.zip"
            hashes = full.download_once(part, ledger, None, {"head_headers": {"Last-Modified": "captured"}})
            self.assertEqual(hashes, full.archive_hashes(part))
            self.assertEqual(json.loads(ledger.read_bytes())["archive_budget_remaining_bytes"], 0)
            response.raw.read.assert_called_once_with(len(data), decode_content=False)
            with self.assertRaises(FileExistsError):
                full.download_once(part, ledger, None, {"head_headers": {}})
            request.assert_called_once()

    def test_partial_response_is_rejected_before_any_body_read(self):
        response = self.response(206, {"Content-Length": "10", "Content-Type": "application/zip"})
        with tempfile.TemporaryDirectory() as root, patch.object(full, "ARCHIVE_SIZE", 10), patch.object(
            full, "archive_response", return_value=response
        ):
            ledger = Path(root) / "ledger.json"
            with self.assertRaises(ValueError):
                full.download_once(Path(root) / "staged.zip", ledger, None, {"head_headers": {}})
            receipt = json.loads(ledger.read_bytes())
            self.assertEqual((receipt["archive_bytes_observed"], receipt["archive_bytes_charged"]), (0, 10))
            response.raw.read.assert_not_called()

    def test_exact_full_headers_accept_identical_media_type_repetitions(self):
        saved_headers = {"Content-Length": str(full.ARCHIVE_SIZE), "Accept-Ranges": "bytes",
                         "Content-Type": "application/octet-stream, application/octet-stream"}
        full.check_content_headers(200, saved_headers)
        for changed in ({"Content-Type": "application/octet-stream, text/html"},
                        {"Content-Type": "application/octet-stream, application/zip"},
                        {"Content-Type": "application/octet-stream, "},
                        {"Content-Encoding": "gzip"}, {"Content-Length": "1"}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                full.check_content_headers(200, {**saved_headers, **changed})

    def test_redirect_cannot_be_followed_or_read(self):
        headers = {"Content-Length": str(full.ARCHIVE_SIZE), "Content-Type": "application/zip",
                   "Location": "https://unexpected.example/redirect"}
        response = self.response(302, headers)
        with tempfile.TemporaryDirectory() as root, patch.object(full, "archive_response", return_value=response) as get:
            with self.assertRaises(ValueError):
                full.download_once(Path(root) / "staged.zip", Path(root) / "ledger.json", None, {"head_headers": {}})
        response.raw.read.assert_not_called()
        get.assert_called_once()

    def test_wrong_final_checksum_stops_after_exact_observed_bytes(self):
        response = self.response(200, {"Content-Length": "3", "Content-Type": "application/zip"}, [b"bad"])
        with tempfile.TemporaryDirectory() as root, patch.object(full, "ARCHIVE_SIZE", 3), patch.object(
            full, "archive_response", return_value=response
        ):
            ledger, part = Path(root) / "ledger.json", Path(root) / "staged.zip"
            with self.assertRaisesRegex(ValueError, "MD5"):
                full.download_once(part, ledger, None, {"head_headers": {}})
            receipt = json.loads(ledger.read_bytes())
            self.assertEqual((receipt["status"], receipt["archive_bytes_observed"]), ("stopped", 3))
            self.assertEqual(receipt["computed_hashes"]["sha256"], hashlib.sha256(b"bad").hexdigest())
            self.assertEqual(part.read_bytes(), b"bad")

    def test_fresh_attempt_preflight_verifies_preserved_receipts(self):
        self.assertEqual(len(full.check_preserved_attempts(ROOT, fresh=True)), 3)

    def test_interruption_preserves_staging_and_zero_available_reservation(self):
        response = self.response(200, {"Content-Length": "10", "Content-Type": "application/zip"}, [b"abc", b""])
        with tempfile.TemporaryDirectory() as root, patch.object(full, "ARCHIVE_SIZE", 10), patch.object(
            full, "archive_response", return_value=response
        ):
            ledger, part = Path(root) / "ledger.json", Path(root) / "staged.zip"
            with self.assertRaises(OSError):
                full.download_once(part, ledger, None, {"head_headers": {}})
            receipt = json.loads(ledger.read_bytes())
            self.assertEqual((receipt["status"], receipt["archive_bytes_observed"], receipt["archive_budget_remaining_bytes"]),
                             ("stopped", 3, 0))
            self.assertEqual(part.read_bytes(), b"abc")

    def test_local_payload_offsets_checked_without_opening_members(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("basin/example.txt", b"synthetic example")
        payload = stream.getvalue()
        with patch.multiple(tail, ARCHIVE_SIZE=len(payload), ARCHIVE_MEMBERS=1):
            entries, _, _ = tail.parse_directory(payload)
        with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("Member data must remain unopened.")):
            full.local_member_offsets(io.BytesIO(payload), entries)
        self.assertEqual(entries[0]["compressed_data_offset"], 30 + len("basin/example.txt"))
        damaged = bytearray(payload)
        damaged[14] ^= 1
        with self.assertRaisesRegex(ValueError, "CRC"):
            full.local_member_offsets(io.BytesIO(damaged), entries)

    def test_proxy_ranking_reaches_stable_tiebreak_without_reference(self):
        config = {"rank_decimals": 12, "stable_method_order": ["linework", "structure"]}
        raw = {"one_minus_iou_to_proxy": 0.0001, "grid_weight_tv_to_proxy": 0.02}
        self.assertLess(proxy_rank("linework", raw, config), proxy_rank("structure", raw, config))
        closer = {**raw, "one_minus_iou_to_proxy": 0.00001}
        self.assertLess(proxy_rank("structure", closer, config), proxy_rank("linework", raw, config))


if __name__ == "__main__":
    unittest.main()
