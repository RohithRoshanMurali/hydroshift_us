"""Materialize the pinned Task 04.6 development protocol, without fitting."""

import argparse
import json
import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, verify_inputs
from colab_stage_04_validation import checked_receipt
from src.data import development_profile as eda
from src.evaluation import baseline_splits as split
from src.evaluation import development_scoring as scoring
from src.evaluation import development_validation as validation
from src.features import baseline_weather as weather

BASELINE_CONFIG = "configs/stage_04_baseline_v1.json"
BASELINE_PROTOCOL = "docs/stage_04_baseline_protocol.md"


def validate_spec(spec):
    rule = spec["scoring"]
    eda.require(spec["task"] == "04.6" and spec["history_days"] == weather.HISTORY_DAYS
                == validation.REFERENCE_HISTORY and spec["fit_population"] == "population_A"
                and spec["sensitivity_population"] == "population_B"
                and spec["sensitivity_design"] == "subset_of_population_A_predictions",
                "The development baseline population or history differs from the approval.")
    eda.require((rule["minimum_error_days"], rule["minimum_efficiency_days"], rule["high_flow_quantile"],
                 rule["high_flow_minimum_reference_days"], rule["high_flow_minimum_days"],
                 rule["high_flow_minimum_complete_events"]) ==
                (scoring.MIN_ERROR_DAYS, scoring.MIN_EFFICIENCY_DAYS, scoring.HIGH_QUANTILE,
                 scoring.MIN_REFERENCE_DAYS, scoring.MIN_HIGH_FLOW_DAYS, scoring.MIN_COMPLETE_EVENTS),
                "Baseline scoring support settings differ from Task 04.5.")
    features = weather.feature_inventory(spec["arms"])
    bounds = [(row["first_day_relative_to_issue"], row["last_day_relative_to_issue"])
              for row in features if row["aggregation"] != "static"]
    eda.require(len({row["feature"] for row in features}) == len(features) == 28
                and all(1 - spec["history_days"] <= first <= last <= 0 for first, last in bounds),
                "The feature inventory has duplicate names, future inputs or insufficient history.")
    return features


def verify_previous(root, outputs, spec, pins):
    folders = {}
    count = 0
    for task, (folder, digest) in spec["prior_receipts"].items():
        directory = outputs / folder
        report = checked_receipt(directory / "report.json", digest, task, pins)
        for file, expected in report["provenance"].items():
            eda.require(file_digest(root / file) == expected, f"Task {task} provenance changed: {file}.")
        for name, expected in report["tables"].items():
            path = directory / name
            eda.require(file_digest(path) == expected["sha256"]
                        and sum(1 for _ in eda.read_csv(path)) == expected["rows"],
                        f"Task {task} table differs from its receipt: {name}.")
            count += 1
        folders[task] = directory
    score = spec["prior_scoring_protocol"]
    eda.require(file_digest(root / score["path"]) == score["sha256"],
                "The Master Chat scoring proposal changed before freeze.")
    return folders, count


def audit_masks(days, history, fold_rows, saved_scoring):
    """Reconcile the common dates and QC flags before any fitting workflow starts."""
    validation_rows = split.index_unique((row for row in fold_rows if row["role"] == "validation"), split.MASK_KEY)
    audited = split.index_unique(saved_scoring, split.MASK_KEY)
    eda.require(validation_rows.keys() == audited.keys(), "The saved basin-fold masks are incomplete.")
    coverage_cache = {}
    mask_hash = sha256()
    for key, mask in sorted(audited.items()):
        prior = validation_rows[key]
        eda.require(all(mask[field] == prior[field] for field in split.ROLE_FIELDS),
                    f"Saved scoring group or target boundaries changed for {key}.")
        window = split.target_window(prior)
        gauge = prior["gauge_id"]
        cache_key = gauge, window
        if cache_key not in coverage_cache:
            observations = scoring.evaluation_observations(days[gauge], window, history)
            digest = sha256()
            for target, observation in observations.items():
                digest.update(f"{gauge},{target.isoformat()},{observation.quality}\n".encode())
            coverage_cache[cache_key] = (len(observations),
                                         sum(val.quality == "A" for val in observations.values()),
                                         digest.hexdigest())
        count, a_only, digest = coverage_cache[cache_key]
        eda.require((count, a_only) == (int(prior["eligible_90d"]), int(prior["eligible_A_only_90d"]))
                    == (int(mask["reference_days"]), int(mask["A_only_days"])),
                    f"Reconstructed common case counts differ for {key}.")
        mask_hash.update(("\t".join((*key, digest)) + "\n").encode())
    return {"verified_basin_fold_masks": len(audited), "mask_audit_sha256": mask_hash.hexdigest()}


def run(root, project):
    spec = json.loads((root / BASELINE_CONFIG).read_bytes())
    features = validate_spec(spec)
    eda.require(project["forecast"]["mode"] == "retrospective"
                and project["forecast"]["time_basis"] == "nominal_calendar_labels"
                and project["forecast"]["lead_days"] == 1, "Expected the approved retrospective day labels.")
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    paths, pins = verify_inputs(root, contract)
    outputs = root / project["paths"]["outputs"] / "tables"
    folders, artifact_count = verify_previous(root, outputs, spec, pins)
    meta, _, static, scopes = eda.load_cohort(paths, contract)
    first, last = map(date.fromisoformat, contract["period"])
    population_a, population_b = scopes["population_A"], scopes["population_B"]
    spatial = validation.group_folds(meta, population_a, population_b)
    folds = list(validation.candidate_folds((first + eda.DAY, last), spatial))
    roles = split.freeze_roles(folds, meta, population_a, population_b)
    previous = list(eda.read_csv(folders["04.4"] / "fold_gauge_support.csv"))
    split.verify_prior_roles(roles, previous)
    days = eda.load_days(paths["derived_daily"], meta, static, first, last)
    mask_audit = audit_masks(days, spec["history_days"], previous,
                             eda.read_csv(folders["04.5"] / "scoring_support_by_gauge.csv"))
    for row in roles:
        row.update(split.predictor_range(days[row["gauge_id"]], split.target_window(row), spec["history_days"]))
    tables = {"fold_roles": roles, "feature_inventory": features}
    destination = root / project["paths"]["splits"] / spec["version"]
    report = {
        "task": "04.6", "stage": "protocol_freeze", "status": "passed", "version": spec["version"],
        "fit_population": spec["fit_population"], "sensitivity_design": spec["sensitivity_design"],
        "period": contract["period"], "history_days": spec["history_days"],
        "input_pins": pins, "prior_receipts": spec["prior_receipts"],
        "verified_prior_csv_tables": artifact_count, "scoring_mask_audit": mask_audit,
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in (
            root / PROJECT_CONFIG, root / CONTRACT_PATH, root / BASELINE_CONFIG, root / BASELINE_PROTOCOL,
            root / spec["prior_scoring_protocol"]["path"], Path(__file__).resolve(),
            *(Path(module.__file__).resolve() for module in (eda, split, validation, weather, scoring)),
        )},
        "outer_folds": {design: sum(fold.design == design for fold in folds)
                        for design in ("spatial", "temporal", "combined")},
        "role_rows": len(roles), "feature_count": len(features),
        "scope": {"model_fits": 0, "protected_outcome_files_opened": 0, "external_data_downloads": 0,
                  "protected_evaluation_splits_written": 0, "evaluation_thresholds_computed": 0},
    }
    save_bundle(destination, tables, report)
    return {"status": report["status"], "report": str((destination / "report.json").relative_to(root)),
            "outer_folds": report["outer_folds"], "role_rows": len(roles), "feature_count": len(features),
            "scoring_mask_audit": mask_audit, "scope": report["scope"]}


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
