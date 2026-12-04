"""Run known-result tests and reproduce the verified pilot reports in Colab."""

import hashlib
import io
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from time import perf_counter

# Import directly from the project even if notebook dependencies are already loaded.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from colab_pardig_pilot_extract import write_report
from colab_stage_03_alignment_check import check_pilot
from colab_stage_03_pilot_raw_audit import audit_pilot
from colab_stage_03_window_sensitivity import run_sensitivity


def verify_report(tables, report_name, current, fields, results):
    path = tables / f"{report_name}.json"
    payload = path.read_bytes()
    reference = json.loads(payload)
    if reference["status"] != "passed":
        raise ValueError(f"Reference report did not pass: {path.name}.")
    for field in fields:
        if current[field] != reference[field]:
            raise ValueError(f"Rebuilt field {field!r} differs from {path.name}.")
    results[report_name] = {
        "status": "matched",
        "reference_sha256": hashlib.sha256(payload).hexdigest(),
        "matched_fields": list(fields),
    }


def check_processing(root, paths, lead_days, report):
    tests = unittest.defaultTestLoader.discover(str(root / "tests"), pattern="test_pilot_processing.py")
    output = io.StringIO()
    result = unittest.TextTestRunner(stream=output, verbosity=2).run(tests)
    report["synthetic"] = {"tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors)}
    if not result.testsRun or not result.wasSuccessful():
        report["synthetic"]["details"] = output.getvalue()
        raise ValueError("Known-result processing tests did not pass.")

    tables = root / paths["outputs"] / "tables"
    matches = report["reproduced_reports"]
    alignment = {}
    check_pilot(root, paths, timedelta(days=lead_days), alignment)
    verify_report(tables, "stage_03_alignment_check", alignment, ("inputs_sha256", "baseline"), matches)

    raw_audit = {"tiles": [], "camels_series": [], "basins": []}
    audit_pilot(root, paths, raw_audit)
    verify_report(tables, "stage_03_pilot_raw_audit", raw_audit,
                  ("alignment_report_sha256", "time_windows", "tiles", "camels_series", "basins", "counts"), matches)

    sensitivity = {"tiles": [], "windows": []}
    run_sensitivity(root, paths, sensitivity)
    verify_report(tables, "stage_03_window_sensitivity", sensitivity,
                  ("input_sha256", "station_utc_offset_hours", "time_windows", "tiles", "windows", "counts"), matches)
    report["archive_download_bytes"] = raw_audit["counts"]["archive_download_bytes"] + sensitivity["counts"]["archive_download_bytes"]


def main():
    import yaml

    root = PROJECT_ROOT
    config = yaml.safe_load((root / "configs/project.yaml").read_text())
    paths = config["paths"]
    report = {"operation": "stage_03_processing_check", "schema_version": 1, "status": "passed",
              "reproduced_reports": {}}
    started = perf_counter()
    try:
        check_processing(root, paths, config["forecast"]["lead_days"], report)
    except Exception as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        suffix = "_failure" if report["status"] == "failed" else ""
        path = root / paths["outputs"] / "tables" / f"stage_03_processing_check{suffix}.json"
        write_report(path, report)
        print("Saved", path)
    print(json.dumps({"status": report["status"], **report["synthetic"],
                      "verified_pilot_reports": len(report["reproduced_reports"]),
                      "archive_download_bytes": report["archive_download_bytes"],
                      "wall_seconds": report["wall_seconds"]}, indent=2))


if __name__ == "__main__":
    main()
