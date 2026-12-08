import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import colab_stage_03_nldi_geometry_comparison as nldi


class NLDIComparisonTests(unittest.TestCase):
    def test_deduplicated_manifest_matches_approved_cohorts(self):
        _, _, manifest, _ = nldi.verified_manifest(ROOT)
        self.assertEqual(len({row["url"] for row in manifest}), 186)
        self.assertEqual(Counter(row["cohort"] for row in manifest), nldi.EXPECTED_COHORTS)
        self.assertEqual(nldi.MAX_REQUESTS * nldi.MAX_BODY, nldi.TOTAL_CAP)

    def test_oversize_content_length_is_rejected_before_reading(self):
        response = MagicMock(headers={"Content-Length": "9"})
        with patch.object(nldi, "MAX_BODY", 8), self.assertRaisesRegex(ValueError, "exceeds"):
            nldi.read_bounded_body(response, {})
        response.raw.read.assert_not_called()

    def test_exact_declared_size_uses_only_the_authorized_bytes(self):
        response = MagicMock(headers={"Content-Length": "8"})
        response.raw.read.return_value = b"12345678"
        receipt = {}
        with patch.object(nldi, "MAX_BODY", 8):
            self.assertEqual(nldi.read_bounded_body(response, receipt), b"12345678")
        self.assertEqual(receipt["observed_body_bytes"], 8)
        response.raw.read.assert_called_once_with(8, decode_content=False)

    def test_unknown_size_at_the_cap_stops_without_reading_an_extra_byte(self):
        response = MagicMock(headers={})
        response.raw.read.return_value = b"12345678"
        receipt = {}
        with patch.object(nldi, "MAX_BODY", 8), self.assertRaisesRegex(ValueError, "reached_cap"):
            nldi.read_bounded_body(response, receipt)
        self.assertEqual(receipt["observed_body_bytes"], 8)
        response.raw.read.assert_called_once_with(8, decode_content=False)

    def test_gauge_identity_cannot_stand_in_for_independently_verified_reach(self):
        expected = nldi.basin_identity("03049800", {"identifier": "USGS-03049800", "comid": 431})
        self.assertEqual(expected["gauge_identity"], "matching_response_gauge_field_and_official_url")
        self.assertFalse(expected["outlet_reach_independently_verified"])
        self.assertEqual(nldi.basin_identity("03049800", {"identifier": "USGS-03049801"})["gauge_identity"],
                         "response_gauge_conflicts_with_request")


if __name__ == "__main__":
    unittest.main()
