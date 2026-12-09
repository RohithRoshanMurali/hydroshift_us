"""Verify matched scoring masks and proposed high-flow support on development data."""

import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, verify_inputs
from colab_stage_04_validation import checked_receipt
from src.data import development_profile as eda
from src.evaluation import development_scoring as scoring
from src.evaluation.development_validation import REFERENCE_HISTORY

VALIDATION_RECEIPT_SHA = "d5899e312446d2ca523451de65db900df5dcb8ae32bedbe9f9b74c392381951a"


def support_rows(days, fold_rows, eligibility, scopes):
    profiles = {}
    for row in fold_rows:
        if row["role"] != "validation":
            continue
        gauge, population = row["gauge_id"], row["population"]
        eda.require(population in ("population_A", "population_B") and gauge in scopes[population]
                    and row["group_id"] == eligibility[gauge]["group_id"],
                    f"Unexpected or protected development gauge in proposed scoring assignment: {gauge}.")
        window = tuple(map(date.fromisoformat, (row["target_first"], row["target_last"])))
        key = gauge, window
        if key not in profiles:
            observations = scoring.evaluation_observations(days[gauge], window, REFERENCE_HISTORY)
            profiles[key] = scoring.scoring_support(observations)
        support = profiles[key]
        eda.require(support["reference_days"] == int(row["eligible_90d"])
                    and support["A_only_days"] == int(row["eligible_A_only_90d"]),
                    f"The proposed scoring mask changed from Task 04.4 at {gauge} in {row['fold']}.")
        yield {**{name: row[name] for name in ("design", "fold", "population", "gauge_id", "group_id",
                                               "stratum", "target_first", "target_last")}, **support}


def aggregate(rows):
    return {
        "basin_folds": len(rows),
        "reference_days": sum(row["reference_days"] for row in rows),
        "A_only_days": sum(row["A_only_days"] for row in rows),
        "basin_folds_with_Q95": sum(row["observed_Q95_mm_day"] is not None for row in rows),
        "primary_high_flow_basin_folds_supported": sum(row["primary_high_flow_support"] == "supported" for row in rows),
        "A_only_high_flow_basin_folds_supported": sum(row["A_only_high_flow_support"] == "supported" for row in rows),
        "primary_high_flow_days_with_Q95": sum(row["primary_high_flow_days"] or 0 for row in rows),
        "primary_complete_events_with_Q95": sum(row["primary_complete_events"] or 0 for row in rows),
        "primary_censored_events_with_Q95": sum(row["primary_censored_events"] or 0 for row in rows),
    }


def run(root, project):
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    paths, verified = verify_inputs(root, contract)
    eligibility, _, static, scopes = eda.load_cohort(paths, contract)
    outputs = root / project["paths"]["outputs"] / "tables"
    validation = outputs / "stage_04_validation_proposal_v1"
    receipt = checked_receipt(validation / "report.json", VALIDATION_RECEIPT_SHA, "04.4", verified)
    fold_table = validation / "fold_gauge_support.csv"
    fold_digest = receipt["tables"][fold_table.name]["sha256"]
    eda.require(file_digest(fold_table) == fold_digest, "The verified development support table changed.")
    first, last = map(date.fromisoformat, contract["period"])
    days = eda.load_days(paths["derived_daily"], eligibility, static, first, last)
    support = list(support_rows(days, eda.read_csv(fold_table), eligibility, scopes))
    keys = {(row["design"], row["fold"], row["population"], row["gauge_id"]) for row in support}
    eda.require(len(keys) == len(support), "Duplicate proposed validation basin-fold.")
    by_fold, by_design = defaultdict(list), defaultdict(list)
    for row in support:
        by_fold[row["design"], row["population"], row["fold"]].append(row)
        by_design[row["design"], row["population"]].append(row)
    tables = {
        "scoring_support_by_gauge": support,
        "scoring_support_by_fold": [
            {"design": design, "population": population, "fold": fold, **aggregate(rows)}
            for (design, population, fold), rows in sorted(by_fold.items())
        ],
    }
    summary = {design: {} for design in ("spatial", "temporal", "combined")}
    for (design, population), rows in sorted(by_design.items()):
        summary[design][population] = aggregate(rows)
    report = {
        "task": "04.5", "status": "passed", "design_status": "provisional_scoring_support_audit",
        "purpose": "Development-only observed scoring support. Numeric thresholds are scoring diagnostics.",
        "pinned_inputs": verified,
        "dependency_receipts": {**receipt["dependency_receipts"], "04.4": VALIDATION_RECEIPT_SHA},
        "validation_support_sha256": fold_digest,
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in
                       (root / PROJECT_CONFIG, root / CONTRACT_PATH, Path(__file__).resolve(),
                        Path(eda.__file__).resolve(), Path(scoring.__file__).resolve())},
        "methods": {
            "history_days": REFERENCE_HISTORY,
            "high_flow_quantile": scoring.HIGH_QUANTILE,
            "high_flow_estimator": "Type 7 linear interpolation, strict exceedance on matched evaluation observations.",
            "minimum_reference_days": scoring.MIN_REFERENCE_DAYS, "minimum_high_days": scoring.MIN_HIGH_FLOW_DAYS,
            "minimum_complete_events": scoring.MIN_COMPLETE_EVENTS,
            "minimum_MAE_RMSE_PBIAS_days": scoring.MIN_ERROR_DAYS,
            "minimum_NSE_KGE_days": scoring.MIN_EFFICIENCY_DAYS,
            "events": "Bridge one observed low day, with one observed shoulder on each side.",
            "A_only": "Keep primary Q95 and event windows; keep only A observations and entirely A event windows.",
        },
        "scoring_support": summary,
        "scope": receipt["scope"],
        "risks_carried_forward": receipt["risks_carried_forward"],
    }
    directory = outputs / "stage_04_scoring_proposal_v1"
    save_bundle(directory, tables, report)
    preview = {design: {population: {
        key: stats[key] for key in ("basin_folds", "primary_high_flow_basin_folds_supported",
                                    "A_only_high_flow_basin_folds_supported")
    } for population, stats in populations.items()} for design, populations in summary.items()}
    return {"status": report["status"], "report": str((directory / "report.json").relative_to(root)),
            "high_flow_support": preview, "scope": report["scope"]}


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    eda.require(project["forecast"]["mode"] == "retrospective"
                and project["forecast"]["time_basis"] == "nominal_calendar_labels"
                and project["forecast"]["lead_days"] == 1,
                "Task 04.5 expects the approved retrospective calendar-label convention.")
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
