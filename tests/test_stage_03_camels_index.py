import io
import json
import struct
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import camels_zip_recovery as recovery  # noqa: E402
import colab_stage_03_camels_index as runner  # noqa: E402


def sample_archive():
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as writer:
        writer.writestr("example/", b"")
        member = zipfile.ZipInfo("example/flow.txt")
        member.compress_type = zipfile.ZIP_DEFLATED
        member.extra = b"\xfa\xfb\x04\x00test"
        writer.writestr(member, b"fixture")
        writer.writestr("example/rain.txt", b"another fixture")
    return archive.getvalue()


class CamelsDirectoryTests(unittest.TestCase):
    def test_directory_only_reproduces_absolute_offsets_and_range_allowance(self):
        data = sample_archive()
        with patch.multiple(recovery, ARCHIVE_SIZE=len(data), ARCHIVE_MEMBERS=2):
            with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("Unexpected ZIP member read")):
                entries, saved, start = recovery.parse_directory(data[-len(data) + 32:])
                self.assertEqual(recovery.parse_directory(saved, require_directory_only=True), (entries, saved, start))
                flow = recovery.planned_range(entries[1])
                self.assertEqual(flow["http_range_start"], data.index(b"PK\x03\x04", 1))
                self.assertEqual(flow["http_range_end_inclusive"], entries[2]["local_header_offset"] - 1)
                self.assertEqual(flow["overhead_budget_bytes"], 30 + len(b"example/flow.txt") + 8)
                self.assertIsNone(flow["local_header_extra_field_bytes"])

    def test_eocd_count_mismatch_is_rejected(self):
        data = bytearray(sample_archive())
        eocd = data.rindex(b"PK\x05\x06")
        struct.pack_into("<HH", data, eocd + 8, 2, 2)
        with patch.multiple(recovery, ARCHIVE_SIZE=len(data), ARCHIVE_MEMBERS=2):
            with self.assertRaisesRegex(ValueError, "does not match the end record"):
                recovery.parse_directory(bytes(data))

    def test_verified_retained_tail_takes_no_archive_request_and_reuses_directory(self):
        data = sample_archive()
        with TemporaryDirectory() as directory:
            project = Path(directory)
            cache = project / "data/interim" / runner.STEM
            with patch.object(runner, "CAP", len(data)), patch.multiple(
                recovery, ARCHIVE_SIZE=len(data), ARCHIVE_MEMBERS=2
            ), patch.object(runner, "verify_prior_entries"), patch.object(runner, "download_tail") as download:
                first = runner.recover(project, cache, data, [], {})
                second = runner.recover(project, cache, None, [], {})
        download.assert_not_called()
        self.assertEqual(first[:4], second[:4])
        self.assertEqual(first[4], "colab_memory_tail")
        self.assertEqual(second[4], "verified_index_reuse")

    def test_accepted_manifests_and_all_thirteen_receipts_load(self):
        _, additions, trial, candidates, receipts = runner.approved_inputs(ROOT)
        self.assertEqual((len(additions), len(candidates), len(receipts)), (25, 671, 13))
        self.assertEqual(tuple(trial["gauges"]), runner.TRIAL_GAUGES)
        self.assertEqual(sum(row["compressed_bytes"] for row in trial["rainfall_objects"]), 46_472_968)

    def test_trial_sums_charged_ranges_separately_from_compressed_data(self):
        gauges = {gauge: [
            {"http_range_start": n * 1000 + offset, "http_range_end_inclusive": n * 1000 + offset + 99,
             "planned_transfer_bytes": 100, "member_bytes": 120, "compressed_bytes": 50}
            for offset in (0, 100)
        ] for n, gauge in enumerate(runner.TRIAL_GAUGES)}
        _, _, trial, _, _ = runner.approved_inputs(ROOT)
        proposal = runner.trial_plan(trial, gauges)
        self.assertEqual(proposal["camels_compressed_member_bytes_known"], 500)
        self.assertEqual(proposal["proposed_camels_archive_body_cap_bytes"], 1000)
        self.assertEqual(proposal["proposed_combined_archive_body_cap_bytes"], 46_473_968)
        gauges[runner.TRIAL_GAUGES[0]] = None
        self.assertIsNone(runner.trial_plan(trial, gauges)["proposed_combined_archive_body_cap_bytes"])


class ArchiveTransferTests(unittest.TestCase):
    def response(self, status, headers, chunks=()):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.headers = headers
        response.raw.read.side_effect = chunks
        return response

    def test_live_catalog_and_prior_exact_range_cover_zenodo_head_without_accept_ranges(self):
        prior = runner.verified_prior_range(ROOT)
        headers = {"Content-Length": str(recovery.ARCHIVE_SIZE), "Last-Modified": "Mon, 30 Nov 2026 22:46:25 GMT"}
        response = self.response(200, headers)
        response.is_redirect = False
        session = MagicMock()
        session.head.return_value = response
        report = {}
        with patch.object(recovery, "read_catalog", return_value={"size_bytes": recovery.ARCHIVE_SIZE}):
            self.assertEqual(recovery.preflight(session, report, prior), (recovery.ARCHIVE_URL, headers))
        self.assertEqual(report["range_support_evidence"]["method"], "verified_stage_02_exact_get")
        session.head.assert_called_once()
        session.get.assert_not_called()
        response.raw.read.assert_not_called()

    def test_head_fallback_stops_on_missing_evidence_explicit_refusal_or_changed_size(self):
        prior = runner.verified_prior_range(ROOT)
        size = str(recovery.ARCHIVE_SIZE)
        base = {"Content-Length": size, "Last-Modified": "Mon, 30 Nov 2026 22:46:25 GMT"}
        for headers, receipt in ((base, None), (base, {**prior, "content_range": "bytes 0-3/4"}),
                                 ({"Content-Length": size}, prior),
                                 ({**base, "Accept-Ranges": "none"}, prior),
                                 ({**base, "Content-Length": "4"}, prior)):
            with self.subTest(headers=headers, receipt=receipt):
                response = self.response(200, headers)
                response.is_redirect = False
                session = MagicMock()
                session.head.return_value = response
                with patch.object(recovery, "read_catalog", return_value={"size_bytes": recovery.ARCHIVE_SIZE}):
                    with self.assertRaises((RuntimeError, ValueError)):
                        recovery.preflight(session, {}, receipt)
                session.get.assert_not_called()
                response.raw.read.assert_not_called()

    def test_rejects_full_body_wrong_range_and_moved_validator_before_read(self):
        correct = {"Content-Range": recovery.CONTENT_RANGE, "Content-Length": str(recovery.CAP), "ETag": '"v1"'}
        for status, headers in ((200, correct), (206, dict(correct, **{"Content-Range": "bytes 0-1/2"})),
                                (206, dict(correct, ETag='"v2"'))):
            with self.subTest(status=status, headers=headers), TemporaryDirectory() as directory:
                ledger = Path(directory) / "ledger.json"
                response = self.response(status, headers)
                with patch.object(recovery, "preflight", return_value=(recovery.ARCHIVE_URL, {"ETag": '"v1"'})), patch.object(
                    recovery, "archive_response", return_value=response
                ):
                    with self.assertRaises(ValueError):
                        recovery.download_tail(None, ledger, {})
                response.raw.read.assert_not_called()
                self.assertEqual(json.loads(ledger.read_bytes())["archive_bytes_charged"], recovery.CAP)

    def test_short_transfer_counts_confirmed_bytes_and_cannot_retry(self):
        headers = {"Content-Range": recovery.CONTENT_RANGE, "Content-Length": str(recovery.CAP)}
        response = self.response(206, headers, [b"partial", b""])
        with TemporaryDirectory() as directory, patch.object(
            recovery, "preflight", return_value=(recovery.ARCHIVE_URL, {})
        ) as preflight, patch.object(recovery, "archive_response", return_value=response) as request:
            ledger = Path(directory) / "ledger.json"
            with self.assertRaisesRegex(OSError, "truncated"):
                recovery.download_tail(None, ledger, {})
            record = json.loads(ledger.read_bytes())
            self.assertEqual((record["archive_bytes_observed"], record["archive_bytes_charged"]), (7, recovery.CAP))
            with self.assertRaisesRegex(RuntimeError, "already been reserved"):
                recovery.download_tail(None, ledger, {})
            preflight.assert_called_once()
            request.assert_called_once()

    def test_exact_transfer_never_reads_past_the_cap(self):
        body = b"a" * 9
        headers = {"Content-Range": recovery.CONTENT_RANGE, "Content-Length": "9", "ETag": '"v1"'}
        response = self.response(206, headers, [body])
        with TemporaryDirectory() as directory, patch.object(recovery, "CAP", 9), patch.object(
            recovery, "preflight", return_value=(recovery.ARCHIVE_URL, {"ETag": '"v1"'})
        ), patch.object(recovery, "archive_response", return_value=response) as request:
            ledger = Path(directory) / "ledger.json"
            self.assertEqual(recovery.download_tail(None, ledger, {}), body)
            response.raw.read.assert_called_once_with(9, decode_content=False)
            self.assertEqual(request.call_args.args[2]["If-Match"], '"v1"')
            self.assertEqual(json.loads(ledger.read_bytes())["archive_bytes_observed"], 9)


if __name__ == "__main__":
    unittest.main()
