"""Exercise durable final-slot accounting with synthetic worker outputs."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notebooks"))

import stage_07_final_development as guardian
from stage_07_training_isolation import RUNTIME_TREES, prove_denial, runtime_submounts


class TrainingBoundaryTest(TestCase):
    def test_runtime_mount_filter_excludes_workspace_sysfs_submounts_and_lookalike_prefixes(self):
        mountpoints = ("/usr", "/usr/local/cuda", r"/usr/lib/approved\040library", "/usr-external",
                       "/usr-external/library", "/content/drive", "/proc/1/root",
                       "/sys/firmware", "/sys/fs/cgroup", "/proc/driver/nvidia/params")
        text = "\n".join(f"1 2 0:1 / {path} ro - tmpfs none ro" for path in mountpoints)
        self.assertEqual(runtime_submounts(text, tuple(map(Path, RUNTIME_TREES))),
                         [Path("/usr/lib/approved library"), Path("/usr/local/cuda")])

    def test_denial_distinguishes_missing_from_an_accessible_descriptor(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture"
            self.assertEqual(prove_denial(path, os.O_RDONLY), "ENOENT")
            path.write_text("harmless test bytes")
            with self.assertRaisesRegex(RuntimeError, "unexpectedly acquired"):
                prove_denial(path, os.O_RDONLY)


class CPUFeasibilityTest(TestCase):
    def test_projection_reserves_time_and_skips_completed_cpu_slots(self):
        config = {"training": {"rows": 152431}, "lstm": {"batch_size": 256, "epochs": 5}}
        benchmark = {"status": "passed", "scientific_slots_started": 0, "conservative_batches_per_second": 4,
                     "checkpoint_save_seconds": 1, "checkpoint_load_and_replay_seconds": 1}
        blocked = guardian.project_runtime(config, benchmark, set(), 2000, 0)
        self.assertEqual(blocked["batches_per_epoch"], 596)
        self.assertEqual(blocked["total_lstm_batches"], 5960)
        self.assertEqual(blocked["projected_full_lstm_seconds"], 1490)
        self.assertFalse(blocked["within_requested_budget"])
        partial = guardian.project_runtime(config, benchmark, {"E3"}, 2000, 0)
        self.assertEqual(partial["remaining_lstm_batches"], 2980)
        self.assertTrue(partial["within_requested_budget"])


class FinalSlotLedgerTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.root = Path(folder)
        self.slots = self.root / "slots"
        self.slots.mkdir()
        self.stage = self.root / "stage"
        (self.stage / "output").mkdir(parents=True)
        self.binding = {"slot": "B1", "configuration_sha256": "fixture"}

    def test_completed_slot_is_verified_without_fit_and_detects_changed_payload(self):
        def fake_launch(stage, slot, _):
            self.assertEqual(json.loads((self.slots / slot / "started.json").read_bytes()), self.binding)
            payload = stage / "output" / slot
            payload.mkdir()
            for name in ("model.npz", "normalization.npz", "fit.json", "replay_reference.npz"):
                (payload / name).write_bytes(b"fixture")
            return {"wall_seconds": 0}

        with patch.object(guardian, "launch", side_effect=fake_launch) as launch:
            first = guardian.run_slot(self.stage, self.slots, self.root, "B1", self.binding)
            reused = guardian.run_slot(self.stage, self.slots, self.root, "B1", self.binding)
        self.assertEqual(first, reused)
        launch.assert_called_once()
        (self.slots / "B1/payload/model.npz").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "artifact receipt differs"):
            guardian.slot_state(self.slots, "B1", self.binding)

    def test_failed_start_consumes_slot_and_prevents_retry(self):
        with patch.object(guardian, "launch", side_effect=RuntimeError("interrupted")) as launch:
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                guardian.run_slot(self.stage, self.slots, self.root, "B1", self.binding)
            with self.assertRaisesRegex(ValueError, "incomplete reservation"):
                guardian.run_slot(self.stage, self.slots, self.root, "B1", self.binding)
        launch.assert_called_once()
        failed = json.loads((self.slots / "B1/failed.json").read_bytes())
        self.assertEqual(failed["started_slots_consumed"], 1)
