import csv
import io
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_03_annual_2000 import (  # noqa: E402
    BLOCKS, DAY, END, FIRST_BOUNDARY, GAUGES, padded_grid, summarize, utc_string,
)


def source_fixture():
    rows = []
    for gauge in GAUGES:
        missing = date(2000, 2, 29) if gauge == GAUGES[0] else None
        for block, end in BLOCKS.items():
            for offset in range((end - block).days):
                label = block + timedelta(days=offset)
                successor = label + DAY
                rows.append({
                    "gauge_id": gauge, "date_label": label.isoformat(), "window_start": block.isoformat(),
                    "daymet_precip_mm": 0.0, "daymet_row_present": True,
                    "pardig_right_mm": 1.0, "pardig_trapezoid_mm": 1.0, "pardig_local_standard_mm": 1.0,
                    "discharge_ft3_s": None if label == missing else 2.0,
                    "discharge_qc": "M" if label == missing else "A", "discharge_row_present": True,
                    "target_date_label": successor.isoformat(), "target_discharge_present": True,
                    "target_discharge_ft3_s": None if successor == missing else 2.0,
                    "target_discharge_qc": "M" if successor == missing else "A",
                    "eligible_common_next_day_pair": successor != missing, "eligible_with_local_standard": successor != missing,
                })
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=[*rows[0], "pair_scope"])
    writer.writeheader()
    for row in rows:
        if row["date_label"].startswith("2000-07-"):
            writer.writerow({**row, "pair_scope": "july_to_august" if row["date_label"] == "2000-07-31" else "within_july"})
    return rows, stream.getvalue().encode()


class Annual2000Tests(unittest.TestCase):
    def test_padded_annual_grid_includes_both_year_edges_and_the_july_seam(self):
        grid = padded_grid(FIRST_BOUNDARY, END)
        self.assertEqual(len(grid), 35_265)
        self.assertEqual(utc_string(grid[0]), "1999-12-31T00:00:00+00:00")
        self.assertEqual(utc_string(grid[-1]), "2001-01-01T08:00:00+00:00")
        self.assertEqual((grid[0] // (54_786 * 15), grid[-1] // (54_786 * 15)), (0, 1))
        self.assertIn(54_786 * 15, grid)
        for start, end in BLOCKS.items():
            block_grid = padded_grid(start, end)
            self.assertIn(block_grid[0], grid)
            self.assertEqual(utc_string(block_grid[-1]), f"{end}T08:00:00+00:00")

    def test_annual_table_reports_leap_gap_and_boundary_pairs_separately(self):
        rows, july = source_fixture()
        report = {}
        annual = summarize(rows, july, report)
        self.assertEqual(len(annual), 1830)
        self.assertEqual(report["counts"]["leap_day_basin_days"], 5)
        self.assertEqual(report["counts"]["eligible_within_year_pairs"], 1824)
        self.assertEqual(report["counts"]["eligible_prior_year_to_2000_pairs"], 5)
        self.assertEqual(report["counts"]["eligible_2000_to_next_year_pairs"], 5)
        into_leap = report["leap_day_pairs"]["2000-02-28"][0]
        self.assertEqual(into_leap["target_date_label"], "2000-02-29")
        self.assertFalse(into_leap["eligible"])
        self.assertEqual(into_leap["target_discharge_qc"], "M")
        self.assertTrue(report["leap_day_pairs"]["2000-02-29"][0]["eligible"])
        self.assertEqual(report["july_reproduction"]["matched_basin_days"], 155)

    def test_annual_check_rejects_non_successors_duplicate_keys_and_changed_july_depth(self):
        rows, july = source_fixture()
        with self.assertRaisesRegex(ValueError, "duplicate basin key"):
            summarize(rows + rows[:1], july, {})
        rows[0]["target_date_label"] = "2000-01-02"
        with self.assertRaisesRegex(ValueError, "Non-successor"):
            summarize(rows, july, {})
        rows[0]["target_date_label"] = "2000-01-01"
        first_july = next(row for row in rows if row["date_label"] == "2000-07-01")
        first_july["pardig_right_mm"] = 2.0
        with self.assertRaisesRegex(ValueError, "Rebuilt pilot value differs"):
            summarize(rows, july, {})
