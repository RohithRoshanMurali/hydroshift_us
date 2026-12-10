"""Predictor-only checks for calendar, weighted rainfall and cohort disposition."""

import sys
from datetime import date
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))
sys.path.insert(0, str(ROOT))

from stage_07_prepare_predictors import write_population
from stage_07_protected_weather import (
    DAYMET_FIELDS, DAYS, basin_calendar, daymet_from_payload, rainfall_products, spatial_disposition, target_windows,
)
from src.data import development_profile as eda
from src.data.pilot_processing import integrate_rates, weighted_basin_rate
from src.features import baseline_weather


def metadata():
    return {
        "polygon_km2": 101.0, "gages2_km2": 100.0, "fabric_km2": 110.0, "archive_station_area_km2": 100.0,
        "archive_physical_area_km2": 111.0, "outlet_outside_native_polygon": False,
        "archived_huc_matches_daymet_entry": True, "outlet_coordinates_match_topography": True,
        "native_geometry_valid": True,
    }, {"largest_cell_weight": 0.49, "steep_mean_slope": False, "potential_coastal_region_geographic_proxy": False}


class ProtectedPredictorTests(TestCase):
    def test_daymet_preserves_zero_negative_temperature_and_missing_marker(self):
        text = "\n".join(("40.0", "1200.0", "101000000", " ".join(DAYMET_FIELDS),
                          "1999 1 1 12 40000 0 200 0 -3 -8 415",
                          "1999 1 2 12 40000 -999 200 0 -3 -8 415"))
        header, rows = daymet_from_payload(text.encode(), DAYS[:2])
        self.assertEqual(header["daymet_header_area_km2"], 101)
        self.assertEqual(rows[DAYS[0]][1]["daymet_precip_mm"], 0)
        self.assertEqual(rows[DAYS[0]][1]["daymet_tmin_c"], -8)
        self.assertIsNone(rows[DAYS[1]][1]["daymet_precip_mm"])
        self.assertNotIn("daymet_swe_mm", rows[DAYS[0]][1])
        with self.assertRaises(ValueError):
            daymet_from_payload((text + "\n" + text.splitlines()[-1]).encode(), DAYS[:2])

    def test_weighted_right_endpoints_and_missing_cell(self):
        import numpy as np

        keys = ("precipitation/c/0/0/0", "precipitation/c/0/1/0")
        first = np.zeros((193, 5, 5), dtype=np.float32)
        second = np.zeros_like(first)
        first[0, 0, 0] = second[0, 0, 0] = 100
        first[96, 0, 0] = second[96, 0, 0] = 0.01
        second[97, 0, 0] = np.nan
        geometry = {"gauge": {"coverage_fraction": 1.0, "cell_weights": [
            {"latitude_index": 0, "longitude_index": 0, "weight": .6},
            {"latitude_index": 5, "longitude_index": 0, "weight": .4},
        ]}}
        result, usage = rainfall_products(geometry, keys, dict(zip(keys, (first, second), strict=True)).__getitem__, DAYS[:2])
        expected_rate, _ = weighted_basin_rate([float(first[96, 0, 0]) * 1000, float(second[96, 0, 0]) * 1000], [.6, .4])
        expected, _ = integrate_rates(range(0, 1441, 15), [999] + [0] * 95 + [expected_rate], 0, 1440)
        self.assertTrue(isclose(result["gauge"][0][0], expected, abs_tol=1e-12))
        self.assertEqual(result["gauge"][0][1:], (96, 1))
        self.assertEqual(result["gauge"][1], (None, 95, .6))
        self.assertEqual(usage["tile_decodes"], 2)

    def test_exact_target_window_bounds_and_attrs(self):
        days = DAYS[:91]
        weather = {name: 1.0 for name in (eda.RAIN[0], *eda.WEATHER)}
        observations = {day: (12, {**weather, eda.RAIN[0]: None if i == 0 else 0.0}) for i, day in enumerate(days)}
        rows, _, blockers = basin_calendar("00000001", observations, [(0.0, 96, 1.0)] * len(days),
                                           dict(zip(eda.STATICS, (101.0, 4.0), strict=True)), days)
        kept, dropped, _ = target_windows("00000001", rows, blockers, days, "primary_proposal", 91)
        self.assertEqual([item[0]["target_date_label"] for item in kept], ["1999-04-02"])
        self.assertEqual(kept[0][0]["weather_row_start"], 92)
        self.assertEqual(kept[0][0]["last_weather_date_label"], "1999-04-01")
        self.assertEqual(dropped[0]["target_date_label"], "1999-04-01")
        self.assertEqual(dropped[0]["first_affected_weather_label"], "1999-01-01")
        self.assertEqual(dropped[0]["reason"], "missing_or_invalid_daymet_precip_mm")

    def test_hold_and_stricter_subset_use_different_evidence(self):
        archived, geometry = metadata()
        normal = spatial_disposition(archived, {"daymet_header_area_km2": 101}, geometry, None)
        self.assertTrue(normal["primary_proposed"])
        self.assertTrue(normal["stricter_spatial_subset"])
        flagged = spatial_disposition(archived, {"daymet_header_area_km2": 101},
                                      {**geometry, "largest_cell_weight": .5}, None)
        self.assertTrue(flagged["primary_proposed"])
        self.assertFalse(flagged["stricter_spatial_subset"])
        material = spatial_disposition(archived, {"daymet_header_area_km2": 75}, geometry, None)
        self.assertFalse(material["primary_proposed"])
        anchored = spatial_disposition(archived, {"daymet_header_area_km2": 101}, geometry, "outlet_outside_unresolved")
        self.assertIn("outlet_outside_unresolved", anchored["primary_hold_reasons"])

    def test_written_features_and_sequence_key_reuse_same_calendar(self):
        import numpy as np

        days = DAYS[:91]
        observations = {day: (12, dict.fromkeys((eda.RAIN[0], *eda.WEATHER), 3.0)) for day in days}
        calendar = basin_calendar("00000001", observations, [(0.0, 96, 1.0)] * len(days),
                                  dict(zip(eda.STATICS, (101.0, 4.0), strict=True)), days)
        inventory = baseline_weather.feature_inventory(dict(zip(("B1", "B2"), eda.RAIN, strict=True)))
        with TemporaryDirectory() as scratch, patch("stage_07_prepare_predictors.DAYS", days):
            destination = Path(scratch) / "primary_proposal"
            counts = write_population(destination, ["00000001"], {"00000001": calendar}, inventory)
            daymet = np.load(destination / "tabular_daymet.npy")
            pardig = np.load(destination / "tabular_pardig.npy")
            common = [i for i, row in enumerate(inventory) if row["B1_source"] == row["B2_source"]]
            self.assertEqual(counts, {"00000001": 2})
            self.assertEqual(daymet.shape, (2, 28))
            self.assertEqual((daymet[0, 0], pardig[0, 0]), (3, 0))
            self.assertTrue(np.array_equal(daymet[:, common], pardig[:, common]))
