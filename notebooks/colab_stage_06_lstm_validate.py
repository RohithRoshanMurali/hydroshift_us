"""Record separate local and Colab test receipts and check the pinned CUDA runtime."""

import argparse
import json
import sys
import unittest
from datetime import datetime, timezone

from colab_stage_06_lstm_gpu import ROOT, environment_identity, run as cuda_preflight
from colab_stage_04_eda import file_digest, write_atomic
from colab_stage_05_xgboost_fit import read_json, write_json
from stage_06_lstm_continuation import verify_s1
from stage_06_lstm_startup import TABLES


def verify_cuda(root):
    receipt = cuda_preflight()
    pinned = read_json(root / TABLES / "gpu_preflight.json")
    if receipt["status"] == "passed":
        expected, actual = environment_identity(pinned), environment_identity(receipt)
        mismatches = {key: {"expected": expected[key], "current": actual[key]}
                      for key in expected.keys() - {"runtime"} if expected[key] != actual[key]}
        runtime_differences = {key: {"expected": expected["runtime"][key], "current": actual["runtime"][key]}
                               for key in expected["runtime"] if expected["runtime"][key] != actual["runtime"][key]}
        if mismatches or runtime_differences:
            receipt.update(status="blocked", reason="Current runtime differs from the accepted S1 configuration.",
                           identity_differences={**mismatches, "runtime": runtime_differences})
    return receipt


def record(root, local):
    verify_s1(root)
    name = "local" if local else "colab"
    root_receipts = root / TABLES / "validation"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stem = root_receipts / f"{name}_{stamp}"
    runtime = None if local else verify_cuda(root)
    report = {"environment": name, "cuda": runtime, "scientific_fits": 0,
              "protected_outcome_files_opened": 0, "test_summary": None}
    if local or runtime["status"] == "passed":
        from io import StringIO

        transcript = StringIO()
        suite = unittest.defaultTestLoader.discover(str(root / "tests"))
        result = unittest.TextTestRunner(stream=transcript, verbosity=2).run(suite)
        bad = len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses)
        report["test_summary"] = {"run": result.testsRun, "passed": result.testsRun - len(result.skipped)
                                 - len(result.expectedFailures) - bad, "failures": bad,
                                 "expected_failures": len(result.expectedFailures),
                                 "skips": [{"test": test.id(), "reason": reason} for test, reason in result.skipped]}
        path = stem.with_suffix(".log")
        write_atomic(path, transcript.getvalue().encode())
        report["log"] = {"path": str(path.relative_to(root)), "sha256": file_digest(path)}
        report["status"] = "passed" if result.wasSuccessful() and (local or not result.skipped) else "blocked"
    else:
        report["status"] = "blocked"
    target = stem.with_suffix(".json")
    write_json(target, report)
    compact_runtime = None if local else {key: runtime.get(key) for key in
        ("status", "gpu", "reason", "identity_differences", "synthetic_verification")}
    print(json.dumps({"status": report["status"], "receipt": str(target.relative_to(root)),
                      "receipt_sha256": file_digest(target), "test_summary": report["test_summary"],
                      "cuda": compact_runtime}, indent=2))
    return report["status"] == "passed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Record the local CPU test suite and its skips.")
    sys.exit(0 if record(ROOT, parser.parse_args().local) else 1)
