import json
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks"))

from colab_stage_03_benchmark_2004 import (  # noqa: E402
    CADENCE_MINUTES, EXTENDED_DAYS, FIRST_LABEL, MINUTES_PER_DAY, ONE_DAY, ORIGIN_DATE, benchmark_time_window,
    add_targets, cadence_diagnostics, checkpoint_payload, integrate_basin, save_checkpoint, summarize_basin,
)
from src.data.pilot_processing import merge_basin


GAUGE = "03049800"


class BenchmarkChecks(unittest.TestCase):
    def test_coordinate_diagnostics_track_missing_duplicate_and_reverse_order(self):
        diagnostics = cadence_diagnostics([0, 30, 30, 15, 61], range(0, 76, 15))
        self.assertEqual(diagnostics["missing_timestamps"], 3)
        self.assertEqual(diagnostics["duplicate_timestamps"], 1)
        self.assertEqual(diagnostics["out_of_order_steps"], 1)
        self.assertEqual(diagnostics["off_grid_or_unexpected_timestamps"], 1)

    def test_time_object_uses_absolute_tile_indices_and_rejects_gaps(self):
        size, chunk_index = 54_786, 3
        absolute_index = size * chunk_index
        values = [index * CADENCE_MINUTES for index in range(absolute_index, absolute_index + size)]
        metadata = {"attributes": {"units": "minutes since 1999-01-01 00:00:00", "calendar": "proleptic_gregorian"},
                    "data_type": "int64"}
        archive = {"time_sources": [{"url": "fixture/time/c/3", "local_path": "zarr_chunks/layout/time/c/3",
                                    "sha256": "fixture"}]}
        result = {}

        class CoordinateArray:
            def tolist(self):
                return values

        with patch.object(Path, "read_bytes", return_value=json.dumps(metadata).encode()), \
             patch("colab_stage_03_benchmark_2004.read_verified", return_value=b"fixture"):
            decoder = lambda payload, spec: CoordinateArray()
            (start, minutes, slots), = benchmark_time_window(Path("fixture"), "fixture", "layout", archive,
                                                              lambda spec: (size,), decoder, report=result)
            self.assertEqual(start, FIRST_LABEL)
            self.assertEqual(minutes[0], slots.start * CADENCE_MINUTES)
            self.assertEqual(len(minutes), slots.stop - slots.start)
            self.assertEqual(result["coordinates"]["required_window"]["missing_timestamps"], 0)
            values.remove(minutes[1])
            with self.assertRaisesRegex(ValueError, "incomplete or off-grid"):
                benchmark_time_window(Path("fixture"), "fixture", "layout", archive,
                                      lambda spec: (size,), decoder, report=result)
            self.assertEqual(result["coordinates"]["required_window"]["missing_timestamps"], 1)

    def test_target_does_not_bridge_missing_leap_day_record(self):
        rows = [
            {"gauge_id": GAUGE, "date_label": day, "daymet_precip_mm": 0.0, "pardig_right_mm": 0.0,
             "pardig_local_standard_mm": 0.0, "discharge_row_present": True, "discharge_qc": "A", "discharge_ft3_s": 1.0}
            for day in ("2004-02-28", "2004-03-01")
        ]
        add_targets(rows, GAUGE)
        self.assertEqual(rows[0]["target_date_label"], "2004-02-29")
        self.assertFalse(rows[0]["target_discharge_row_present"])
        self.assertFalse(rows[0]["eligible_common_2004"])
        self.assertIsNone(rows[0]["target_discharge_ft3_s"])

    def test_annual_counts_and_boundary_pairs_on_constant_rainfall(self):
        first_minute = (FIRST_LABEL - ORIGIN_DATE).days * MINUTES_PER_DAY
        final_minute = first_minute + EXTENDED_DAYS * MINUTES_PER_DAY + 8 * 60
        minutes = list(range(first_minute, final_minute + CADENCE_MINUTES, CADENCE_MINUTES))
        cells = [[1.0] * len(minutes), [3.0] * len(minutes)]
        days, shifted, limits = integrate_basin(minutes, cells, [0.5, 0.5], -5)
        labels = [date.fromisoformat(day["date_utc"]) for day in days]
        daymet = {label: (12, 0.0) for label in labels}
        discharge = {label: (1.0, "A") for label in labels}
        rows = merge_basin(GAUGE, [{"start_date_utc": FIRST_LABEL.isoformat(), "days": days}], daymet, discharge, 1_000_000,
                           window_starts=(FIRST_LABEL,), window_days=EXTENDED_DAYS)
        for row in rows:
            row.update(shifted[row["date_label"]])
        add_targets(rows, GAUGE)
        annual, summary, _ = summarize_basin({"gauge_id": GAUGE, "footprint": "synthetic", "cells": 2,
                                              "weight_sum": 1.0, "spatial_overlap_fraction": 1.0,
                                              "rate_quality": limits, "rows": rows})
        self.assertEqual(len(annual), 366)
        self.assertTrue(all(row["pardig_right_mm"] == row["pardig_local_standard_mm"] == 48.0 for row in annual))
        self.assertEqual(summary["counts"]["eligible_common_2004"], 365)
        self.assertEqual(summary["counts"]["eligible_with_shift_2004"], 365)
        self.assertEqual(summary["shifted_window_sensitivity"]["changed_depth_dates"], 0)
        self.assertTrue(summary["boundary_and_leap_checks"]["feb28_to_feb29"]["eligible_in_annual_pairs"])
        boundary = summary["boundary_and_leap_checks"]["2004_to_2005"]
        self.assertTrue(boundary["eligible_across_boundary"])
        self.assertFalse(boundary["eligible_in_annual_pairs"])
        self.assertEqual(boundary["target_date_label"], "2005-01-01")
        self.assertEqual(annual[0]["date_label"], (FIRST_LABEL + ONE_DAY).isoformat())

    def test_checkpoint_rejects_incomplete_changed_and_stale_payloads(self):
        with TemporaryDirectory(dir=ROOT / "data/interim") as temp:
            path = Path(temp) / "checkpoint.json"
            payload = {"gauge_id": GAUGE, "rows": [{"date_label": "2004-02-29", "pardig_right_mm": 48.0}]}
            save_checkpoint(path, "manifest", payload)
            self.assertEqual(checkpoint_payload(path, "manifest", GAUGE), payload)
            with self.assertRaisesRegex(ValueError, "Checkpoint integrity failure"):
                checkpoint_payload(path, "different_manifest", GAUGE)
            envelope = json.loads(path.read_bytes())
            envelope["payload"]["rows"][0]["pardig_right_mm"] = 1.0
            path.write_text(json.dumps(envelope))
            with self.assertRaisesRegex(ValueError, "Checkpoint integrity failure"):
                checkpoint_payload(path, "manifest", GAUGE)
            path.write_text("{")
            with self.assertRaises(json.JSONDecodeError):
                checkpoint_payload(path, "manifest", GAUGE)
