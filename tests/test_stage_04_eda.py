import csv
import sys
import unittest
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_04_eda import save_bundle, verify_inputs
from src.data import development_profile as eda


class DevelopmentProfileTests(unittest.TestCase):
    def test_zero_and_missing_flow_are_distinct(self):
        self.assertEqual(eda.flow_value("0.0", "A", "True"), (0.0, "A"))
        self.assertEqual(eda.flow_value("", "M", "True"), (None, "M"))
        self.assertEqual(eda.flow_value("", "", "False"), (None, "absent_source_row"))
        with self.assertRaises(ValueError):
            eda.flow_value("0.0", "M", "True")

    def test_exact_successor_masks_and_year_boundary(self):
        gauge = "00123456"
        weather = dict.fromkeys((*eda.RAIN, *eda.WEATHER), "1")
        static = {"elev_mean": "10", "slope_mean": "5"}
        rows = [
            {
                "gauge_id": gauge, "date_label": "2000-12-31", "target_date_label": "2001-01-01",
                "daymet_weather_complete": "True", "common_rain_available": "True",
                "target_within_block": "True", "target_flow_depth_mm_day": "0.0",
                "target_discharge_qc": "A:e", "target_discharge_present": "True",
                eda.FLOW: "", "discharge_qc": "M", "discharge_row_present": "True",
                "eligible_daymet": "True", "eligible_pardig_right_mm": "True", "eligible_within_block": "True",
                "common_utc_history_days": "1", **weather, **static,
            },
            {
                "gauge_id": gauge, "date_label": "2001-01-01", "target_date_label": "2001-01-02",
                "daymet_weather_complete": "True", "common_rain_available": "True",
                "target_within_block": "False", "target_flow_depth_mm_day": "",
                "target_discharge_qc": "", "target_discharge_present": "False",
                eda.FLOW: "0.0", "discharge_qc": "A:e", "discharge_row_present": "True",
                "eligible_daymet": "False", "eligible_pardig_right_mm": "False", "eligible_within_block": "False",
                "common_utc_history_days": "2", **weather, **static,
            },
        ]
        first, last = date(2000, 12, 31), date(2001, 1, 1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "daily.csv"

            def write():
                with path.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=rows[0])
                    writer.writeheader()
                    writer.writerows(rows)

            write()
            loaded = eda.load_days(path, {gauge: {}}, {gauge: static}, first, last)[gauge]
            cover = eda.coverage(loaded)
            self.assertEqual(cover["source_eligible_pairs"], 1)
            self.assertEqual(cover["observed_zero_flow_days"], 1)
            self.assertEqual(cover["target_A:e_days"], 1)
            self.assertEqual(cover["target_outside_study_period"], 1)
            self.assertEqual([r["target_year"] for r in eda.target_year_rows(gauge, loaded)], [2001])
            rows[0]["target_flow_depth_mm_day"] = "2"
            write()
            with self.assertRaisesRegex(ValueError, "observed successor"):
                eda.load_days(path, {gauge: {}}, {gauge: static}, first, last)

    def test_quantiles_keep_tied_extremes(self):
        self.assertEqual(eda.linear_quantile([0, 10], 0.95), 9.5)
        rows = [eda.BasinDay(date(2000, 1, i), {}, value, "A", "A", i)
                for i, value in enumerate((None, 0.0, 10.0, 10.0), 1)]
        stats = eda.extremes(rows, eda.FLOW)
        self.assertEqual((stats["valid_days"], stats["above_p95_days"], stats["tied_at_p95_days"]), (3, 0, 2))
        self.assertEqual(stats["first_maximum_label"], "2000-01-03")

    def test_hash_mismatch_stops_and_verified_bundle_is_restart_safe(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.csv"
            source.write_bytes(b"original")
            contract = {"inputs": {"fixture": [source.name, sha256(b"original").hexdigest()]}}
            self.assertEqual(verify_inputs(root, contract)[0], {"fixture": source})
            source.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify_inputs(root, contract)
            bundle = root / "output"
            tables = {"summary": [{"n": 1}]}
            save_bundle(bundle, tables, {"status": "passed"})
            save_bundle(bundle, tables, {"status": "passed"})
            with self.assertRaisesRegex(ValueError, "Existing Stage 04 output differs"):
                save_bundle(bundle, {"summary": [{"n": 2}]}, {"status": "passed"})
            self.assertEqual((bundle / "summary.csv").read_text(), "n\n1\n")
