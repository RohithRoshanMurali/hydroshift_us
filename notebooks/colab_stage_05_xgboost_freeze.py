"""Verify Stage 05 inputs and freeze nested development roles before any XGBoost fitting."""

import argparse
import json
import sys
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import FIT_TABLES, frozen_inputs, group_roles, keys_digest
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_03_static_predictor_audit import csv_payload
from src.data import development_profile as eda
from src.evaluation import baseline_splits as splits
from src.evaluation import xgboost_splits as nested
from src.models import development_baselines as baseline

CONFIG = "configs/stage_05_xgboost_v1.json"
PROTOCOL = "docs/stage_05_xgboost_protocol.md"
INTEGRITY = "outputs/tables/stage_04_8_integrity_v1.json"
FOLD_COUNTS = {"spatial": 4, "temporal": 3, "combined": 12}


def checked_file(root, relative, expected):
    path = root / relative
    eda.require(path.is_file() and path.resolve().is_relative_to(root),
                f"Pinned evidence is unavailable inside the workspace: {relative}.")
    eda.require(file_digest(path) == expected, f"SHA-256 mismatch for {relative}.")


def verify_evidence(root):
    spec = json.loads((root / CONFIG).read_bytes())
    for relative, digest in spec["evidence"].items():
        checked_file(root, relative, digest)
    manifest = json.loads((root / INTEGRITY).read_bytes())
    eda.require(len(manifest["sha256"]) == 221 and manifest["fold_counts"] == FOLD_COUNTS,
                "The Task 04.8 integrity manifest differs from the accepted evidence inventory.")
    for relative, digest in manifest["sha256"].items():
        checked_file(root, relative, digest)
    return spec, manifest


def feature_digests(source, statics, period, arms, inventory):
    """Audit the original physical features with the frozen arithmetic and order."""
    first, last = map(date.fromisoformat, period)
    histories = baseline.weather_histories(eda.read_csv(source), statics, first, last)
    features = baseline.construct_features(histories, statics, first, arms, inventory)
    shared = [i for i, column in enumerate(inventory) if column["B1_source"] == column["B2_source"]]
    digests = {name: sha256() for name in ("E1", "E2", "shared_columns")}
    for gauge in sorted(features):
        matrices = features[gauge].matrices
        for name, matrix in (("E1", matrices["B1"]), ("E2", matrices["B2"]),
                             ("shared_columns", matrices["B1"][:, shared])):
            digests[name].update(gauge.encode("ascii"))
            digests[name].update(matrix.astype("<f8", copy=False).tobytes(order="C"))
    return {"feature_count": len(inventory), "shared_feature_count": len(shared),
            "predictor_keys": sum(len(item.matrices["B1"]) for item in features.values()),
            "matrix_sha256": {name: digest.hexdigest() for name, digest in digests.items()}}


def audit_outer_keys(training_keys, fitted_keys, validation_keys, accepted):
    eda.require(set(training_keys).isdisjoint(validation_keys), "Outer predictor keys are not isolated.")
    current = {
        "training_predictor_keys": len(training_keys), "training_scored_keys": len(fitted_keys),
        "training_key_sha256": keys_digest(fitted_keys), "prediction_keys": len(validation_keys),
        "prediction_key_sha256": keys_digest(validation_keys),
    }
    eda.require(all(str(value) == accepted[field] for field, value in current.items()),
                f"Outer support or key digests differ from the baseline for {accepted['fold']}.")
    return {**current, "training_predictor_sha256": keys_digest(training_keys)}


def audit_inner(key, inner, roles, keys, observations, minimum):
    train, validation = keys
    fitted, scored, support = nested.partition_support(keys, observations, minimum)
    val_gauges = {row["gauge_id"] for row in roles["validation"]}
    excluded = sorted(gauge for gauge in val_gauges if support[gauge] < minimum)
    missing = []
    if not fitted:
        missing.append("no_eligible_training_targets")
    if not scored:
        missing.append("no_validation_basin_with_30_observed_dates")
    partition = {
        "design": key[0], "fold": key[1], "inner": inner,
        "training_predictor_keys": len(train), "training_predictor_sha256": keys_digest(train),
        "training_observed_keys": len(fitted), "training_observed_sha256": keys_digest(fitted),
        "validation_predictor_keys": len(validation), "validation_predictor_sha256": keys_digest(validation),
        "validation_observed_keys": sum(support.values()), "validation_scored_keys": len(scored),
        "validation_scored_sha256": keys_digest(scored),
        "validation_scored_basins": len(val_gauges) - len(excluded),
        "validation_basins_below_minimum": len(excluded),
        "status": "unsupported" if missing else "supported", "reason": "|".join(missing),
    }
    basin_support = [{"design": key[0], "fold": key[1], "inner": inner, "gauge_id": gauge,
                      "observed_dates": support[gauge], "included_in_selection": support[gauge] >= minimum}
                     for gauge in sorted(val_gauges)]
    return partition, basin_support


def freeze_roles(folds, accepted, observations, protected, spec):
    tables = {name: [] for name in ("outer_key_audit", "inner_roles", "inner_partition_support",
                                    "inner_validation_basin_support", "fit_schedule")}
    for key, outer in folds.items():
        outer_train = baseline.role_keys(outer["train"])
        outer_observed = [case for case in outer_train if case in observations]
        outer_validation = baseline.role_keys(outer["validation"])
        outer_audit = audit_outer_keys(outer_train, outer_observed, outer_validation, accepted[key])
        tables["outer_key_audit"].append({"design": key[0], "fold": key[1], **outer_audit})
        eligible = {gauge for gauge, _ in outer_observed}
        partitions = nested.inner_partitions(outer["train"], eligible, spec["inner"], spec["history_days"])
        unsupported = []
        for inner, roles in partitions.items():
            keys = nested.verify_partition(roles, outer["train"], outer["validation"], protected, spec["history_days"])
            summary, basin_support = audit_inner(key, inner, roles, keys, observations,
                                                  spec["inner"]["minimum_validation_days_per_basin"])
            if summary["status"] == "unsupported":
                unsupported.append(inner)
            tables["inner_roles"].extend((*roles["train"], *roles["validation"]))
            tables["inner_partition_support"].append(summary)
            tables["inner_validation_basin_support"].extend(basin_support)
        inner_fits = 0 if unsupported else len(partitions) * len(spec["arms"]) * len(spec["depths"])
        tables["fit_schedule"].append({
            "design": key[0], "fold": key[1], "configuration_method": "fallback" if unsupported else "nested_mae",
            "unsupported_inner_partitions": "|".join(unsupported), "scheduled_inner_fits": inner_fits,
            "scheduled_outer_fits": len(spec["arms"]),
        })
    return tables


def run(root, project, spec, manifest):
    baseline_spec, source, pins, roles, inventory, statics = frozen_inputs(root, project)
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    forecast = project["forecast"]
    arms = dict(zip(("B1", "B2"), spec["arms"].values(), strict=True))
    eda.require(tuple(spec["arms"]) == ("E1", "E2") and all(baseline_spec["arms"][k] == v for k, v in arms.items())
                and spec["history_days"] == baseline_spec["history_days"] == 90
                and spec["inner"] == {"minimum_validation_days_per_basin": baseline_spec["scoring"]["minimum_error_days"],
                                     "spatial_buckets": 4, "held_buckets": [0, 1], "validation_year_offsets": [-1, 0]}
                and forecast["mode"] == "retrospective" and forecast["time_basis"] == "nominal_calendar_labels"
                and forecast["lead_days"] == 1 and forecast["last_weather_day_relative_to_issue"] == 0
                and forecast["units"] == "mm/day" and not forecast["issue_time_verified"],
                "Stage 05 predictors, timing or inner split rules differ from approval.")
    folders = project["paths"]
    outer_dir = root / folders["splits"] / baseline_spec["version"]
    saved_inventory = list(eda.read_csv(outer_dir / "feature_inventory.csv"))
    eda.require(saved_inventory == [{k: "" if v is None else str(v) for k, v in row.items()} for row in inventory],
                "Feature names, order, sources, units or offsets differ from the Stage 04 inventory.")
    folds = group_roles(roles)
    eda.require(Counter(design for design, _ in folds) == FOLD_COUNTS
                and len(roles) == manifest["fold_role_rows"] and len(statics) == 27
                and len({row["gauge_id"] for row in roles if row["population_B_scoring_member"] == "True"}) == 21,
                "The approved geometry holds, development cohort or outer folds changed.")
    tables_dir = root / folders["outputs"] / "tables"
    accepted = splits.index_unique(eda.read_csv(tables_dir / FIT_TABLES / "fit_folds.csv"), ("design", "fold"))
    protected_path = root / contract["inputs"]["protected_groups"][0]
    protected = set(json.loads(protected_path.read_bytes())["groups"])
    eda.require(accepted.keys() == folds.keys() and not protected.intersection(row["group_id"] for row in roles),
                "A baseline fold is missing or a protected group entered the development role manifest.")
    features = feature_digests(source, statics, contract["period"], arms, inventory)
    outer_train_union = {key for fold in folds.values() for key in baseline.role_keys(fold["train"])}
    observed = set(baseline.training_observations(eda.read_csv(source), outer_train_union,
                                                  baseline_spec["training"]["target_quality"]))
    tables = freeze_roles(folds, accepted, observed, protected, spec)
    tables.update(outer_roles=roles, feature_inventory=saved_inventory)
    for name, prior in (("outer_roles", "fold_roles.csv"), ("feature_inventory", "feature_inventory.csv")):
        eda.require(csv_payload(tables[name]) == (outer_dir / prior).read_bytes(),
                    f"The Stage 05 copy of the frozen {prior} differs.")
    partitions = tables["inner_partition_support"]
    eda.require(len(partitions) == 2 * len(folds) and
                sum(row["prediction_keys"] for row in tables["outer_key_audit"]) == manifest["baseline_prediction_keys"],
                "The exact outer prediction keys or total number of inner partitions changed.")
    schedule = tables["fit_schedule"]
    counts = {role: sum(row[f"scheduled_{role}_fits"] for row in schedule) for role in ("inner", "outer")}
    counts["total"] = sum(counts.values())
    eda.require(spec["fit_ceiling"] == {"inner": 228, "outer": 38, "total": 266}
                and spec["fallback"] == {"max_depth": 4, "rounds": 256}
                and all(counts[key] <= ceiling for key, ceiling in spec["fit_ceiling"].items()),
                "The fallback or fit schedule differs from the approved limits.")
    destination = root / folders["splits"] / spec["version"]
    report = {
        "task": "05.1–05.2", "stage": "protocol_freeze", "status": "passed", "version": spec["version"],
        "evidence_pins": spec["evidence"], "verified_stage_04_evidence_files": len(manifest["sha256"]),
        "input_pins": pins, "outer_folds": FOLD_COUNTS, "inner_partitions": len(partitions),
        "population_A_gauges": len(statics), "population_B_gauges": 21,
        "connectivity_groups": contract["connectivity_groups"], "protected_candidate_groups": len(protected),
        "primary_holds": contract["primary_holds"], "additional_area_flags": contract["additional_area_flags"],
        "features": features, "scheduled_fits": counts,
        "unsupported_partitions": [row for row in partitions if row["status"] == "unsupported"],
        "undersupported_basin_roles": [row for row in tables["inner_validation_basin_support"]
                                       if not row["included_in_selection"]],
        "fallback_configuration": spec["fallback"],
        "fallback_folds": [row["fold"] for row in schedule if row["configuration_method"] == "fallback"],
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in (
            root / CONFIG, root / PROTOCOL, Path(__file__).resolve(), Path(nested.__file__).resolve(),
        )},
        "scope": {"model_fits": 0, "protected_outcome_files_opened": 0, "external_data_downloads": 0,
                  "protected_evaluation_splits_written": 0, "outer_scoring_thresholds_computed": 0},
    }
    save_bundle(destination, tables, report)
    for name, info in report["tables"].items():
        checked_file(root, str((destination / name).relative_to(root)), info["sha256"])
    receipt = destination / "report.json"
    return {"report": str(receipt.relative_to(root)), "report_sha256": file_digest(receipt),
            **{key: report[key] for key in ("status", "verified_stage_04_evidence_files", "outer_folds",
                                          "inner_partitions", "scheduled_fits", "unsupported_partitions",
                                          "undersupported_basin_roles", "fallback_folds",
                                          "fallback_configuration", "scope")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    parser.add_argument("--verify-evidence-only", action="store_true")
    args = parser.parse_args()
    root = args.project_root.resolve()
    spec, manifest = verify_evidence(root)
    if args.verify_evidence_only:
        print(json.dumps({"status": "passed", "stage_04_files_verified": len(manifest["sha256"]),
                          "additional_evidence_pins_verified": len(spec["evidence"])}, indent=2))
        return
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project, spec, manifest), indent=2))


if __name__ == "__main__":
    main()
