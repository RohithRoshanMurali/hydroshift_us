import io
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

import catchment_screen_metadata as metadata  # noqa: E402
from src.data.catchment_screen import (  # noqa: E402
    STRATA, choose_development, choose_trial, classify, components, edges_at,
)


def descriptor(**overrides):
    return {"gauge_lat": 38.0, "gauge_lon": -85.0, "elev_mean": 400.0, "slope_mean": 19.0,
            "area_geospa_fabric": 200.0, "area_gages2": 200.0, "p_mean": 3.0, "p_seasonality": 0.1,
            "frac_snow": 0.15, "low_prec_freq": 245.0, **overrides}


class CatchmentScreenTests(unittest.TestCase):
    def test_climate_classes_ignore_discharge_calibrated_aridity(self):
        cases = [
            ("snow_dominated_mountain", descriptor(elev_mean=1700, frac_snow=.55)),
            ("wet_maritime", descriptor(gauge_lat=45, gauge_lon=-123, p_mean=5, p_seasonality=-.45)),
            ("semi_arid", descriptor(p_mean=1.7, low_prec_freq=278)),
            ("humid_lowland", descriptor(elev_mean=80, p_mean=4.3, frac_snow=.01)),
            ("continental_or_mixed", descriptor()),
        ]
        for label, row in cases:
            self.assertEqual(classify(row), label)
            self.assertEqual(classify({**row, "aridity": 500, "q_mean": float("nan")}), label)

    def test_transitive_connected_groups_keep_subthreshold_outlet_and_network_edges(self):
        pairs = [
            {"gauges": ["a","b"], "smaller_overlap_fraction": .05, "outlet_overlap_link": False, "network_directions": []},
            {"gauges": ["b","c"], "smaller_overlap_fraction": .001, "outlet_overlap_link": True, "network_directions": []},
            {"gauges": ["c","d"], "smaller_overlap_fraction": .0, "outlet_overlap_link": False, "network_directions": ["verified"]},
            {"gauges": ["d","e"], "smaller_overlap_fraction": .049, "outlet_overlap_link": False, "network_directions": []},
        ]
        self.assertEqual(components("abcde", edges_at(pairs)), {"camels_a": ["a","b","c","d"], "camels_e": ["e"]})

    def test_selection_is_deterministic_and_reserves_groups_for_each_stratum(self):
        rows, groups = {}, {}
        for i, label in enumerate(STRATA):
            for j in range(5):
                gauge = f"{i}{j}"
                rows[gauge] = descriptor(stratum=label, gauge_lat=30+i, p_mean=1.5+j,
                                         area_geospa_fabric=200+10*j)
                groups[f"g{gauge}"] = [gauge]
        existing = {f"{i}0" for i in range(len(STRATA))}
        selected, used, reserved = choose_development(rows, groups, rows.keys(), existing, goal=15, per_stratum=2)
        repeat = choose_development(dict(reversed(list(rows.items()))), groups, rows.keys(), existing, goal=15, per_stratum=2)
        self.assertEqual((selected, used, reserved), repeat)
        self.assertEqual(len(selected), 15)
        self.assertEqual(len(choose_trial(selected, existing)), 5)
        for label in STRATA:
            count = sum(key not in used and rows[ids[0]]["stratum"] == label for key, ids in groups.items())
            self.assertGreaterEqual(count, reserved[label])

    def test_cached_zip_index_reports_storage_and_range_without_extracting_members(self):
        path = "basin_dataset_public_v1p2/usgs_streamflow/05/03049800_streamflow_qc.txt"
        tail = io.BytesIO()
        with zipfile.ZipFile(tail, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(path, b"synthetic entry")
        data = tail.getvalue()
        with patch.object(metadata, "ARCHIVE_MEMBERS", 1), patch.object(metadata, "ARCHIVE_SIZE", len(data)):
            rows = metadata.zip_members(data, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["member_bytes"], 15)
        self.assertGreater(rows[0]["compressed_bytes"], 0)
        self.assertEqual(rows[0]["expected_range_start"], 0)
        self.assertIsNone(metadata.camels_pair({}, "03049800"))

    def test_missing_provider_metadata_prevents_exact_cap(self):
        objects = [
            {"key": "cached", "status": "verified_cached", "compressed_bytes": 11},
            {"key": "verified", "status": "verified_metadata", "compressed_bytes": 13},
            {"key": "unknown", "status": "metadata_unresolved", "compressed_bytes": None},
        ]
        rainfall = metadata.rainfall_budget(objects)
        self.assertEqual(rainfall["provider_reported_additional_bytes_known"], 13)
        self.assertIsNone(rainfall["proposed_rainfall_archive_body_cap_bytes"])
        camels = metadata.camels_budget(["01234567"], {}, [{"transfer_bytes": 20}, {"transfer_bytes": 30}], "unavailable")
        self.assertEqual(camels["estimate_from_prior_mean_range_bytes"], 50)
        self.assertIsNone(camels["exact_planned_range_bytes"])
