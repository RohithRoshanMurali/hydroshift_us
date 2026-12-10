"""Exercise the outcome policy and scientific calculations on synthetic inputs."""

import csv
import json
import unittest
from hashlib import md5, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

from stage_07_outcome_broker import (OutcomeBroker, approved_ranges, verify_archive,
                                     verified_index, window_records)
from src.evaluation import baseline_results as baseline
from src.evaluation.baseline_uncertainty import paired_interval
from src.evaluation import independent_scoring as independent
from src.evaluation.development_scoring import Observation


class OutcomeArchiveTests(unittest.TestCase):
    def test_exact_broker_integrity_and_synthetic_denials(self):
        allowed = "basin_dataset_public_v1p2/usgs_streamflow/01/00000001_streamflow_qc.txt"
        denied = allowed.replace("00000001", "00000002")
        data = b"00000001 1999 04 01 0.0 A\r\n00000001 2015 01 01 -999 M\r\n"
        forcing = "basin_dataset_public_v1p2/basin_mean_forcing/daymet/01/00000001_lump_cida_forcing_leap.txt"
        with TemporaryDirectory() as directory:
            zip_path = Path(directory) / "mixed.zip"
            index = Path(directory) / "index.json"
            with ZipFile(zip_path, "x", compression=ZIP_DEFLATED) as archive:
                for name, payload in ((allowed, data), (denied, b"denied"), (forcing, b"weather")):
                    archive.writestr(name, payload)
                names = archive.infolist()
            packed = zip_path.read_bytes()
            entries = []
            for info in names:
                offset = info.header_offset + 30 + len(info.filename)
                end = offset + info.compress_size
                entries.append({"member": info.filename, "local_header_offset": info.header_offset,
                                "compressed_data_offset": offset, "compressed_data_end_exclusive": end,
                                "compressed_bytes": info.compress_size, "local_extra_field_bytes": 0,
                                "next_local_header_or_directory_offset": end, "zip_flags": 0,
                                "member_crc32": f"{info.CRC:08x}", "member_bytes": info.file_size,
                                "is_directory": False, "compression_method": ZIP_DEFLATED})
            identity = {"bytes": len(packed), "sha256": sha256(packed).hexdigest(),
                        "md5": md5(packed, usedforsecurity=False).hexdigest()}
            index.write_text(json.dumps(entries))
            with self.assertRaises(ValueError):
                verified_index(index, "wrong")
            indexed = verified_index(index, sha256(index.read_bytes()).hexdigest())
            selected = {**entries[0], "gauge_id": "00000001", "huc02": "01"}
            with self.assertRaises(ValueError):
                approved_ranges(indexed, [{**selected, "member_crc32": "00000000"}], len(packed))
            with self.assertRaises(ValueError):
                approved_ranges(indexed, [selected, selected], len(packed))
            approved = approved_ranges(indexed, [selected], len(packed))
            with zip_path.open("rb") as raw:
                with self.assertRaises(ValueError):
                    verify_archive(raw, {**identity, "md5": "invalid"})
                raw.seek(0)
                verify_archive(raw, identity)
                broker = OutcomeBroker(raw.fileno(), approved)
                offset, size = selected["compressed_data_offset"], selected["compressed_bytes"]
                audit = []
                for name in (denied, forcing, "../" + allowed, "*", "archive", "/"+allowed):
                    with self.assertRaises(PermissionError):
                        broker.read(name, offset, size, audit.append)
                with self.assertRaises(PermissionError):
                    broker.read(allowed, offset - 1, size, audit.append)
                with self.assertRaises(PermissionError):
                    broker.read(allowed, 0, len(packed), audit.append)
                self.assertFalse(audit)
                contents, checked = broker.read(allowed, offset, size, audit.append)
                self.assertEqual(contents, data)
                self.assertEqual(checked["raw_sha256"], sha256(data).hexdigest())
                self.assertEqual(len(audit), 1)
                with self.assertRaises(PermissionError):
                    broker.read(allowed, offset, size, audit.append)
            mutated = bytearray(packed)
            mutated[offset] ^= 0xFF
            zip_path.write_bytes(mutated)
            with zip_path.open("rb") as raw:
                broker = OutcomeBroker(raw.fileno(), approved)
                with self.assertRaises((ValueError, RuntimeError)):
                    broker.read(allowed, offset, size, lambda _: None)
        self.assertEqual(window_records(data, "00000001"), [("00000001", "1999-04-01", "0.0", "A")])
        with self.assertRaises(ValueError):
            window_records(data + data, "00000001")
        with self.assertRaises(ValueError):
            window_records(data, "00000009")


class IndependentScoringTests(unittest.TestCase):
    def test_primary_quality_and_depth(self):
        f = independent.observation
        self.assertEqual(f(None, 1e9), ("unmatched_observation_date", None))
        self.assertEqual(f(("-999", "M"), 1e9), ("missing_discharge", None))
        self.assertEqual(f(("-999", "A"), 1e9), ("invalid_discharge", None))
        self.assertEqual(f(("NaN", "A"), 1e9), ("invalid_discharge", None))
        self.assertEqual(f(("42", "P"), 1e9), ("unsupported_quality_flag", None))
        self.assertEqual(f(("0", "A:e"), 1e9), ("eligible_observed_discharge", 0.0))
        self.assertAlmostEqual(f(("1", "A"), 1e6)[1], .3048**3 * 86.4)

    def test_prediction_order_digest_and_clipping(self):
        n = len(independent.SLOTS)
        gauges, dates = ["00000001"], independent.DAYS[:2]
        sha = sha256(("gauge_id,target_date_label\n" + "".join(f"{gauges[0]},{d}\n" for d in dates)).encode()).hexdigest()
        records = [[gauges[0], str(d), *([-1, 0] * n)] for d in dates]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "predict.csv"
            def run(rows):
                with path.open("w", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(independent.PRED_COLUMNS)
                    writer.writerows(rows)
                return independent.load_predictions(path, gauges, gauges, dates=dates, expected_sha=sha)
            self.assertEqual(run(records)[gauges[0]].shape, (2, n, 2))
            for corrupt in (records[::-1], records[:1], [records[0]] * 2, [*records, records[0]]):
                with self.assertRaises(ValueError):
                    run(corrupt)
            records[0][3] = 1
            with self.assertRaises(ValueError):
                run(records)

    def test_earliest_event_tie_and_primary_q95_reused(self):
        dates = independent.DAYS[:420]
        observed = {day: Observation(30.0 if i in range(0, 420, 20) else 0.0,
                                    "A:e" if i == 19 else "A") for i, day in enumerate(dates)}
        support, high, windows = independent.selections(observed)
        self.assertEqual(support["observed_Q95_mm_day"], 1.4999999999986358)
        self.assertEqual(len(high), 21)
        self.assertEqual(support["primary_censored_events"], 1)
        self.assertEqual(support["primary_complete_events"] - support["A_only_complete_events"], 1)
        event = windows[1][0]
        pred = np.ones((len(dates), 7, 2))
        peak, metrics, _ = independent.event_scores(event, observed, pred, {d: i for i, d in enumerate(dates)}, {})
        self.assertEqual(peak, dates[20])
        np.testing.assert_array_equal(metrics[:, 3], np.full(7, -1))

    def test_direct_interaction_and_frozen_synchronized_draws(self):
        dates = independent.DAYS
        parts, original = [], []
        for gauge in range(10):
            obs = np.ones(len(dates))
            pred = np.column_stack([np.arange(len(dates)) % (i + gauge + 2) for i in range(7)])
            errors = np.abs(pred - obs[:, None])
            metadata = {"gauge_id": str(gauge), "group_id": str(gauge)}
            diff = independent.contrasts(errors)
            np.testing.assert_array_equal(diff[:, -1], diff[:, 1] - diff[:, 0])
            parts.append((metadata, dates, diff))
            original.append(baseline.ScoreSlice(metadata, independent.WINDOW, dates,
                            np.column_stack((obs, obs, pred[:, 3], pred[:, 4])), (), None, "supported"))
        for width in (30, 60):
            got = independent.paired_intervals(parts, width)
            old = paired_interval(original, "delta_MAE", width, 2000, 20261209)
            for key in ("point", "ci_2_5", "ci_97_5", "valid_draws", "supported_blocks"):
                self.assertAlmostEqual(got[0][key], old[key], places=14)
        self.assertEqual(independent.paired_intervals(parts[:9], 30)[0]["status"], "too_few_connectivity_groups")

    def test_end_to_end_scoring_with_only_synthetic_records(self):
        dates = independent.DAYS[:420]
        g = "00000001"
        pred = np.broadcast_to(np.arange(7)[:, None], (len(dates), 7, 2)).copy()
        obs = {day: (str(1 + i % 20), "A:e" if i == 0 else "A") for i, day in enumerate(dates) if i != 1}
        meta = {"group_id": "synthetic", "gauge_id": g, "stratum": "semi_arid", "daymet_header_area_m2": 1e6}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            out = independent.score({g: pred}, {g: obs}, {g: meta}, {g}, root, dates=dates)
            self.assertEqual((out["locked_keys"], out["matched_observations"]), (420, 419))
            self.assertEqual(len(out["primary_contrasts"]), 4)
            self.assertEqual(out["observation_flow"]["unmatched_observation_date"], 1)
            with (root / "seven_configuration_comparison.csv").open() as stream:
                self.assertEqual({row["slot"] for row in csv.DictReader(stream)}, set(independent.SLOTS))
