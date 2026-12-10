"""Verify immutable development evidence before proceeding with Stage 06."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_05_xgboost_fit import read_json, write_json
from src.data.development_profile import require
from colab_stage_04_eda import file_digest

CONFIG = "configs/stage_06_lstm_v1.json"
PROTOCOL = "docs/stage_06_lstm_protocol.md"
VERSION = "stage_06_lstm_v1"
TABLES = f"outputs/tables/{VERSION}"
SPLIT = "data/splits/stage_05_xgboost_v1"
INTEGRITY = "outputs/tables/stage_04_8_integrity_v1.json"
FIT = "outputs/tables/stage_05_xgboost_fit_audit_v1"
SCORE = "outputs/tables/stage_05_xgboost_scores_v1"
DIAGNOSTICS = "outputs/tables/stage_05_xgboost_diagnostics_v1"
BASE_SCORE = "outputs/tables/stage_04_baseline_scores_v1"
FOLD = ("spatial", "S1")
PREDICTION_FIELDS = ("design", "fold", "gauge_id", "issue_date_label", "target_date_label",
                     "E3_raw_mm_day", "E4_raw_mm_day", "E3_mm_day", "E4_mm_day")


def verify(root):
    spec = read_json(root / CONFIG)
    pinned = {}

    def checked(relative, expected):
        if relative not in pinned:
            path = root / relative
            require(path.is_file() and path.resolve().is_relative_to(root.resolve()),
                    f"Pinned evidence is unavailable inside the workspace: {relative}.")
            pinned[relative] = file_digest(path)
        require(pinned[relative] == expected, f"Pinned Stage 06 evidence changed: {relative}.")

    for relative, digest in spec["evidence"].items():
        checked(relative, digest)
    integrity = read_json(root / INTEGRITY)
    require(integrity["status"] == "passed" and not any(integrity["scope"].values()),
            "Task 04.8 receipt is outside its authorized scope.")
    for relative, digest in integrity["sha256"].items():
        checked(relative, digest)
    split, fit, score, diagnostics = (read_json(root / directory / "report.json")
                                      for directory in (SPLIT, FIT, SCORE, DIAGNOSTICS))
    for directory, report in ((SPLIT, split), (FIT, fit), (SCORE, score), (DIAGNOSTICS, diagnostics)):
        require(report["status"] == "passed" and not any(report["scope"].values()), f"Unexpected scope in {directory}.")
        for name, info in report["tables"].items():
            checked(f"{directory}/{name}", info["sha256"])
        for relative, digest in report.get("provenance", report.get("fit_runner_provenance", {})).items():
            checked(relative, digest)
    for relative, digest in split["evidence_pins"].items():
        checked(relative, digest)
    for relative, info in split["input_pins"].items():
        checked(relative, info["sha256"])
        require((root / relative).stat().st_size == info["bytes"], f"Pinned file size changed: {relative}.")
    for info in fit["folds"].values():
        checked(info["receipt_file"], info["receipt_sha256"])
        checked(info["prediction_file"], info["prediction_sha256"])
    for path, digest in diagnostics["figures"].items():
        checked(path, digest)
    checked(score["scored_case_file"], score["scored_case_sha256"])
    require(pinned[f"{BASE_SCORE}/report.json"] == score["baseline_score_sha256"]
            and pinned[f"{BASE_SCORE}/high_flow_coverage.csv"] == pinned[f"{SCORE}/high_flow_coverage.csv"]
            and fit["freeze_sha256"] == pinned[f"{SPLIT}/report.json"]
            and score["fit_manifest_sha256"] == diagnostics["fit_audit_sha256"] == pinned[f"{FIT}/report.json"]
            and diagnostics["score_sha256"] == pinned[f"{SCORE}/report.json"]
            and fit["fit_totals"] == {"fit_attempts": 266, "inner_fits": 228, "outer_fits": 38, "prediction_rows": 313146}
            and split["outer_folds"] == {"spatial": 4, "temporal": 3, "combined": 12}
            and len(fit["folds"]) == 19 and split["inner_partitions"] == 38
            and split["population_A_gauges"] == 27 and split["population_B_gauges"] == 21
            and split["protected_candidate_groups"] == integrity["protected_candidate_groups"] == 443,
            "Prior fit, split, score or frozen support records disagree.")
    spatial = {row["flow"]: row for row in score["primary_scores"] if row["design"] == "spatial"}
    fields = ("reference", "B1", "B2", "E1", "E2")
    accepted = {flow: [round(spatial[flow][f"{name}_MAE_mm_day"], 3) for name in fields]
                for flow in ("all_flow", "high_flow")}
    require(accepted == {"all_flow": [2.042, 1.696, 1.964, 1.289, 1.392],
                         "high_flow": [12.590, 8.469, 9.298, 7.722, 8.130]},
            "Stage 05 scoring receipt does not match the accepted spatial values.")
    return {"status": "passed", "stage_05": "CLOSED CONDITIONAL",
            "gates": {"A": "CONDITIONAL PASS", "B": "CONDITIONAL PASS", "C": "PENDING", "D": "PENDING"},
            "verified_files": len(pinned), "evidence_pins": pinned, "arms_in_score_order": list(fields),
            "stage_05_spatial_mae_mm_day": accepted,
            "stage_06_config_sha256": file_digest(root / CONFIG), "stage_06_protocol_sha256": file_digest(root / PROTOCOL),
            "authorized_fold": "S1", "fit_attempts_started": 0, "protected_outcome_files_opened": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", default=ROOT, type=Path)
    args = parser.parse_args()
    receipt = verify(args.project_root)
    path = args.project_root / TABLES / "startup.json"
    write_json(path, receipt)
    print(json.dumps({**{key: value for key, value in receipt.items() if key != "evidence_pins"},
                      "receipt": str(path), "sha256": file_digest(path)}, indent=2))
