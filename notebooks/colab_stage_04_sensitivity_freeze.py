"""Verify and materialize the authorized one-factor development contrasts."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import FIT_TABLES, frozen_inputs
from colab_stage_04_baseline_score import SCORE_TABLES, verified_fit
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle
from src.data import development_profile as eda
from src.evaluation import sensitivity_masks as masks
from src.features import sensitivity_weather as features

SENSITIVITY_CONFIG = "configs/stage_04_sensitivity_v1.json"
PROTOCOL = "docs/stage_04_7_sensitivity_protocol.md"
RISKS = "docs/stage_04_7_scientific_risk_register.md"


def verify_score_and_figures(root, outputs, spec, fit):
    directory = outputs / "tables" / SCORE_TABLES
    path = directory / "report.json"
    eda.require(file_digest(path) == spec["baseline_score_sha256"], "Task 04.6 scoring receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require(report["status"] == "passed" and report["prediction_sha256"] == fit["prediction_sha256"],
                "Baseline predictions and score receipt differ.")
    for relative, digest in report["provenance"].items():
        eda.require(file_digest(root / relative) == digest, f"Baseline scoring code changed: {relative}.")
    for name, info in report["tables"].items():
        eda.require(file_digest(directory / name) == info["sha256"], f"Baseline score table changed: {name}.")
    eda.require(file_digest(root / report["scored_case_file"]) == report["scored_case_sha256"],
                "Baseline scored-case bytes changed.")
    figure_dir = outputs / "figures/stage_04_baseline_v1"
    figure_report = figure_dir / "report.json"
    eda.require(file_digest(figure_report) == spec["baseline_figure_sha256"], "Baseline figure receipt changed.")
    figures = json.loads(figure_report.read_bytes())
    eda.require(figures["score_sha256"] == spec["baseline_score_sha256"], "Figures and scores have different receipts.")
    for name, digest in figures["files"].items():
        eda.require(file_digest(figure_dir / name) == digest, f"A verified baseline figure artifact changed: {name}.")
    eda.require(file_digest(root / "docs/stage_04_6_baseline_handoff.md") == spec["baseline_handoff_sha256"],
                "The accepted baseline handoff changed.")
    return report


def verify_plan(spec):
    eda.require(spec["task"] == "04.7" and spec["S6"]["refit"] is False, "Unexpected sensitivity scope.")
    step = spec["S1"]
    eda.require(step["daymet"] == eda.RAIN[0] and (step["reference"], *step["alternatives"]) == masks.PARDIG_VARIANTS,
                "S1 precipitation columns differ from the authorized variants.")
    eda.require(spec["S3"]["remove_together"] == list(eda.STATICS)
                and spec["S5"]["reference_training_quality"] == list(masks.QUALITY)
                and spec["S5"]["alternative_training_quality"] == ["A"],
                "Static or discharge quality treatments changed.")
    eda.require(tuple(c["alternative_history_days"] for c in spec["S2"]) == (30, 180, 365),
                "S2 must retain all three prespecified alternative histories.")
    for contrast in spec["S2"]:
        effective = max(contrast["reference_history_days"], contrast["alternative_history_days"])
        mask = spec["calendar_masks"][contrast["mask"]]
        eda.require(contrast["reference_history_days"] == 90 and mask["history_days"] == effective,
                    "S2 no longer matches both histories on a common calendar.")


def run(root, project):
    spec = json.loads((root / SENSITIVITY_CONFIG).read_bytes())
    verify_plan(spec)
    _, source, pins, approved_roles, _, statics = frozen_inputs(root, project)
    outputs = root / project["paths"]["outputs"]
    fit, _, fit_rows = verified_fit(root, outputs)
    eda.require(fit["input_pins"] == pins, "Baseline fit input pins differ.")
    score = verify_score_and_figures(root, outputs, spec, fit)
    first, last = map(date.fromisoformat, json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    calendar = masks.read_calendar(eda.read_csv(source), statics, first, last,
                                   (eda.RAIN[0], *masks.PARDIG_VARIANTS))
    roles = masks.mask_roles(approved_roles, spec["calendar_masks"], first)
    for name, rows in roles.items():
        population = spec["calendar_masks"][name]["population"]
        eda.require(len({row["gauge_id"] for row in rows}) == spec["populations"][population]["gauges"],
                    f"The approved population size changed for {name}.")
    gauge_audit, fold_audit = masks.audit_masks(roles, calendar, first)
    masks.verify_baseline_masks(fold_audit, fit_rows, score["scorable_cases"])
    for row in fold_audit:
        eda.require(row["gauges_with_available_labels"] > 0,
                    f"A freeze role has no available targets: {row['mask']} {row['fold']} {row['role']}.")
        if row["mask"] == spec["S5"]["mask"] and row["role"] == "train":
            eda.require(row["gauges_with_A_labels"] > 0, f"No A-only training support for {row['fold']}.")
    tables = {
        "role_windows": [{"mask": name, **row} for name, rows in roles.items() for row in rows],
        "gauge_support": gauge_audit, "fold_mask_audit": fold_audit,
        "feature_inventory": list(features.inventory_rows()),
    }
    destination = root / project["paths"]["splits"] / spec["version"]
    report = {
        "task": spec["task"], "status": "passed", "stage": "sensitivity_freeze", "version": spec["version"],
        "baseline_score_sha256": spec["baseline_score_sha256"], "input_pins": pins,
        "calendar_masks": {name: len(rows) for name, rows in roles.items()},
        "cached_s1_weather_gauges": len(calendar), "matched_baseline_case_counts": score["scorable_cases"],
        "spatial_B_support": [row for row in fold_audit if row["mask"] == "B90" and row["design"] == "spatial"],
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in (
            root / PROJECT_CONFIG, root / SENSITIVITY_CONFIG, root / PROTOCOL, root / RISKS,
            Path(__file__).resolve(), Path(masks.__file__).resolve(), Path(features.__file__).resolve(),
        )},
        "scope": {"model_fits": 0, "protected_outcome_files_opened": 0, "external_data_downloads": 0,
                  "discharge_values_read": 0, "high_flow_thresholds_computed": 0},
    }
    save_bundle(destination, tables, report)
    return {
        "status": report["status"], "report_file": str((destination / "report.json").relative_to(root)),
        "calendar_masks": report["calendar_masks"], "cached_s1_weather_gauges": len(calendar),
        "matched_baseline_case_counts": score["scorable_cases"],
        "B_spatial_training_gauges": {row["fold"]: row["gauges_with_available_labels"]
                                      for row in report["spatial_B_support"] if row["role"] == "train"},
        "B_spatial_semi_arid_training_gauges": {row["fold"]: row["semi_arid_gauges_with_available_labels"]
                                                for row in report["spatial_B_support"] if row["role"] == "train"},
        "scope": report["scope"],
    }


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
