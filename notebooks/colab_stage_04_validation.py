"""Audit development coverage under provisional spatial and chronological folds."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, verify_inputs
from colab_stage_04_hydrology import EDA_RECEIPT_SHA
from src.data import development_profile as eda
from src.evaluation import development_validation as validation

HYDROLOGY_RECEIPT_SHA = "b6ca1e133c57e87976a0aa57bdde196849f289204e8825541b4c876f5a7e3df1"


def checked_receipt(path, expected_digest, task, pinned_inputs):
    eda.require(file_digest(path) == expected_digest, f"Task {task} receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require(report["task"] == task and report["status"] == "passed" and report["pinned_inputs"] == pinned_inputs,
                f"Task {task} receipt does not match the current pinned inputs.")
    return report


def reconcile_validation(tables, eda_support, populations):
    for scope in populations:
        rows = [row for row in tables["fold_support"] if row["population"] == scope and row["role"] == "validation"]
        by_design = {name: [row for row in rows if row["design"] == name] for name in ("spatial", "temporal", "combined")}
        for n in validation.HISTORY_LENGTHS:
            metric = f"eligible_{n}d"
            spatial_expected = (eda_support[scope]["source_eligible_pairs"] if n == 1
                                else eda_support[scope][f"eligible_pairs_with_{n}d_history"])
            eda.require(sum(row[metric] for row in by_design["spatial"]) == spatial_expected,
                        f"Spatial validation support disagrees with Task 04.1 for {scope}, {n} days.")
            for temporal in by_design["temporal"]:
                pieces = [row for row in by_design["combined"] if row["fold"].endswith("_" + temporal["fold"])]
                eda.require(sum(row[metric] for row in pieces) == temporal[metric]
                            and sum(row[f"eligible_A_only_{n}d"] for row in pieces) == temporal[f"eligible_A_only_{n}d"],
                            f"Combined validation support does not reconstruct {scope}, {temporal['fold']}, {n} days.")


def summarize_validation(tables, populations):
    summary = {}
    for design in ("spatial", "temporal", "combined"):
        summary[design] = {}
        for scope in populations:
            rows = [row for row in tables["fold_support"] if row["design"] == design
                    and row["population"] == scope and row["role"] == "validation"]
            pairs = [row["eligible_90d"] for row in rows]
            gauges = [row["gauges_with_90d_support"] for row in rows]
            summary[design][scope] = {"folds": len(rows), "eligible_90d_range": [min(pairs), max(pairs)],
                                      "gauges_with_90d_range": [min(gauges), max(gauges)]}
    return summary


def run(root, project):
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    paths, verified = verify_inputs(root, contract)
    outputs = root / project["paths"]["outputs"] / "tables"
    eda_receipt = checked_receipt(outputs / "stage_04_eda_v1/report.json", EDA_RECEIPT_SHA, "04.1", verified)
    hydro_receipt = checked_receipt(outputs / "stage_04_hydrology_v1/report.json",
                                   HYDROLOGY_RECEIPT_SHA, "04.2", verified)
    eda.require(hydro_receipt["input_receipt_sha256"] == EDA_RECEIPT_SHA, "Hydrology and EDA receipts disagree.")
    eligibility, _, static, scopes = eda.load_cohort(paths, contract)
    first, last = map(date.fromisoformat, contract["period"])
    populations = {k: scopes[k] for k in ("population_A", "population_B")}
    spatial = validation.group_folds(eligibility, populations["population_A"], populations["population_B"])
    folds = list(validation.candidate_folds((first + eda.DAY, last), spatial))
    days = eda.load_days(paths["derived_daily"], eligibility, static, first, last)
    tables = validation.support_tables(folds, days, eligibility, populations)
    reconcile_validation(tables, eda_receipt["population_summary"], populations)
    support = summarize_validation(tables, populations)
    zero = [{"population": r["population"], "fold": r["fold"], "gauge_id": r["gauge_id"]}
            for r in tables["fold_gauge_support"] if r["role"] == "validation" and r["eligible_90d"] == 0]
    report = {
        "task": "04.4", "status": "passed", "design_status": "provisional_support_audit",
        "period": contract["period"], "pinned_inputs": verified,
        "dependency_receipts": {"04.1": EDA_RECEIPT_SHA, "04.2": HYDROLOGY_RECEIPT_SHA},
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in
                       (root / PROJECT_CONFIG, root / CONTRACT_PATH, Path(__file__).resolve(),
                        Path(eda.__file__).resolve(), Path(validation.__file__).resolve())},
        "methods": {
            "spatial_fold_count": validation.SPATIAL_FOLD_COUNT,
            "temporal_validation_target_windows": [list(map(date.isoformat, w)) for w in validation.TEMPORAL_VALIDATION],
            "history_lengths": validation.HISTORY_LENGTHS,
            "target_rule": "Assign by t+1; common weather history ends on t and may precede the role start.",
            "quality_rules": ["A_or_A_estimated", "A_only_support_sensitivity"],
            "group_rule": "Use whole connectivity groups and the same assignments in both populations.",
        },
        "validation_support": support,
        "zero_90d_validation_support": zero,
        "scope": eda_receipt["scope"],
        "risks_carried_forward": eda_receipt["risks_carried_forward"],
    }
    directory = outputs / "stage_04_validation_proposal_v1"
    save_bundle(directory, tables, report)
    return {"status": report["status"], "report": str((directory / "report.json").relative_to(root)),
            "validation_support": support, "zero_90d_validation_support": zero, "scope": report["scope"]}


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    eda.require(project["forecast"]["mode"] == "retrospective"
                and project["forecast"]["time_basis"] == "nominal_calendar_labels"
                and project["forecast"]["lead_days"] == 1,
                "Task 04.4 expects the approved retrospective calendar-label convention.")
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
