"""Verify the 19 frozen predictor-only XGBoost folds and pin the completed fit run."""

import argparse
import sys
from collections import Counter
from hashlib import sha256
from math import fsum, isclose
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_05_xgboost_fit import FREEZE_SHA, load_frozen, paths_for_fold, read_json, slot_layout, verify_fold
from src.data import development_profile as eda
from src.evaluation.baseline_splits import index_unique
from src.models import development_xgboost as model
from src.models.development_baselines import role_keys

MANIFEST = "stage_05_xgboost_fit_audit_v1"
VERSION = "stage_05_xgboost_v1"
BENCHMARK_SHA = "ab92811c8d9f6cc792da52bf90b02fee2d4e25f6810d814f34b1b30f692cfe30"
FOLD_SET_SHA = "a79578ec18b8aef4add80d3f883e54dabe3d6c91ac2d829cfbfa299cbcf74e0b"


def audit_fit_slot(attempt, frozen, inner, parameters):
    key_names = ("training_observed", "validation_scored") if inner else ("training", "prediction")
    training_rows = "training_observed_keys" if inner else "training_scored_keys"
    prediction_rows = "validation_scored_keys" if inner else "prediction_keys"
    key_suffix = "_sha256" if inner else "_key_sha256"
    eda.require(attempt["training_key_sha256"] == frozen[key_names[0] + key_suffix]
                and attempt["prediction_key_sha256"] == frozen[key_names[1] + key_suffix]
                and attempt["training_rows"] == int(frozen[training_rows])
                and attempt["prediction_rows"] == int(frozen[prediction_rows]),
                f"Changed role keys for {attempt['inner']} {attempt['arm']} depth {attempt['max_depth']}.")
    learner = attempt["actual_booster_config"]["learner"]
    generic = learner["generic_param"]
    booster = learner["gradient_booster"]
    tree = booster["tree_train_param"]
    requested = attempt["requested_parameters"]
    eda.require(all(requested[name] == value for name, value in parameters.items())
                and generic["device"] == parameters["device"] and int(generic["nthread"]) == parameters["nthread"]
                and int(generic["seed"]) == parameters["seed"] and booster["name"] == parameters["booster"]
                and booster["gbtree_train_param"]["tree_method"] == parameters["tree_method"]
                and learner["objective"]["name"] == parameters["objective"] and int(tree["max_depth"]) == attempt["max_depth"]
                and all(isclose(float(tree[name]), value, rel_tol=2e-7) for name, value in parameters.items()
                        if name in tree), "Fitted XGBoost parameters differ from the frozen settings.")


def run(root, project):
    spec, directory, freeze, _, _, outer, inventory, _, schedule = load_frozen(root, project)
    fit_audit = index_unique(eda.read_csv(directory / "outer_key_audit.csv"), ("design", "fold"))
    inner_audit = index_unique(eda.read_csv(directory / "inner_partition_support.csv"), ("design", "fold", "inner"))
    base = root / project["paths"]["outputs"]
    for home in ("logs", "predictions", "tables"):
        folder = base / home / VERSION
        eda.require({p.name for p in folder.iterdir() if p.is_dir()} == {fold for _, fold in outer},
                    f"Expected exactly the frozen 19 fold directories under {folder}.")
    receipt_hashes = {fold: file_digest(paths_for_fold(root, project, VERSION, fold)[2]) for _, fold in outer}
    digest_input = "".join(f"{fold},{digest}\n" for fold, digest in sorted(receipt_hashes.items()))
    eda.require(sha256(digest_input.encode()).hexdigest() == FOLD_SET_SHA, "The Mac-verified set of fold receipts changed.")
    fit_rows, fold_pins, software = [], {}, set()
    provenance = {str(path.relative_to(root)): file_digest(path)
                  for path in (ROOT / "notebooks" / "colab_stage_05_xgboost_fit.py", Path(model.__file__))}
    for key, roles in outer.items():
        design, fold = key
        locations = paths_for_fold(root, project, VERSION, fold)
        attempts, _, report_path = locations
        report_sha = receipt_hashes[fold]
        eda.require(fold != spec["benchmark_outer_fold"] or report_sha == BENCHMARK_SHA,
                    "The independently verified S1 receipt changed.")
        inputs = read_json(report_path)["inputs"]
        eda.require(inputs["freeze_sha256"] == FREEZE_SHA and inputs["provenance"] == provenance,
                    f"Unexpected fit provenance for {fold}.")
        slots = slot_layout(spec, schedule[key])
        report = verify_fold(root, key, role_keys(roles["validation"]), slots, locations, inputs, spec)
        inner_count = int(schedule[key]["scheduled_inner_fits"])
        outer_count = int(schedule[key]["scheduled_outer_fits"])
        checks = {"failed": 0, "repeated": 0, "inner": inner_count, "outer": outer_count, "total": inner_count + outer_count}
        eda.require(report["status"] == "passed" and not any(report["scope"].values())
                    and all(report["fit_attempts"][name] == count for name, count in checks.items())
                    and report["features"] == [row["feature"] for row in inventory],
                    f"Unexpected scope, feature order or fit count for {fold}.")
        fingerprints = {}
        for slot, (inner, arm, depth) in slots.items():
            attempt = read_json(attempts / slot / "report.json")
            audit = fit_audit[key] if inner == "outer" else inner_audit[(*key, inner)]
            audit_fit_slot(attempt, audit, inner != "outer", spec["booster"])
            checkpoints = [report["selection"]["rounds"]] if inner == "outer" else spec["round_checkpoints"]
            eda.require(set(attempt["prediction_seconds"]) == {str(value) for value in checkpoints}
                        and attempt["rounds"] == max(checkpoints), f"Unexpected boosting checkpoints for {fold}/{slot}.")
            fingerprint = tuple(attempt[name] for name in ("training_target_sha256_float32", "weight_sha256_float32",
                                                           "weighted_base_prediction_mm_day", "training_gauge_counts"))
            part_key = inner
            eda.require(fingerprints.setdefault(part_key, fingerprint) == fingerprint,
                        f"Unmatched training targets or weights for {fold}/{part_key}.")
        selected = report["selection"]
        runtime = report["runtime"]
        prediction = report["predictions"]
        environment = inputs["environment"]
        eda.require(file_digest(report_path) == report_sha, f"Fit receipt changed during verification for {fold}.")
        software.add((environment["python"], environment["numpy"], environment["xgboost"]))
        fit_rows.append({"design": design, "fold": fold, "method": selected["method"], "max_depth": selected["max_depth"],
                         "rounds": selected["rounds"], "inner_mae_mm_day": selected.get("mean_mae_mm_day"),
                         "fit_attempts": len(slots), "inner_fits": inner_count, "outer_fits": outer_count,
                         "training_rows": int(fit_audit[key]["training_scored_keys"]), "prediction_rows": prediction["rows"],
                         "E1_raw_negative_count": prediction["raw_negative"]["E1"]["count"],
                         "E2_raw_negative_count": prediction["raw_negative"]["E2"]["count"],
                         **{name: runtime[name] for name in ("fit_seconds", "prediction_seconds", "peak_rss_bytes",
                                                             "checkpoint_and_prediction_bytes")}})
        fold_pins[fold] = {"design": design, "receipt_file": str(report_path.relative_to(root)), "receipt_sha256": report_sha,
                           "prediction_file": prediction["file"], "prediction_sha256": prediction["sha256"],
                           "prediction_key_sha256": prediction["key_sha256"], "prediction_rows": prediction["rows"]}
    counts = {name: sum(row[name] for row in fit_rows) for name in ("inner_fits", "outer_fits", "fit_attempts", "prediction_rows")}
    eda.require(counts == {"inner_fits": 228, "outer_fits": 38, "fit_attempts": 266, "prediction_rows": 313146}
                and len(software) == 1, "Fit count, software or held-out coverage differs across the completed run.")
    python, numpy, xgboost = software.pop()
    output = base / "tables" / MANIFEST
    report = {"status": "passed", "version": VERSION, "freeze_sha256": FREEZE_SHA, "folds": fold_pins,
              "fold_receipt_set_sha256": FOLD_SET_SHA,
              "fit_runner_provenance": provenance, "fit_totals": counts,
              "environment": {"python": python, "numpy": numpy, "xgboost": xgboost},
              "configuration_counts": dict(sorted(Counter(f"{r['max_depth']}x{r['rounds']}" for r in fit_rows).items())),
              "resources": {"fit_seconds": fsum(r["fit_seconds"] for r in fit_rows),
                            "prediction_seconds": fsum(r["prediction_seconds"] for r in fit_rows),
                            "peak_rss_bytes": max(r["peak_rss_bytes"] for r in fit_rows),
                            "checkpoint_and_prediction_bytes": sum(r["checkpoint_and_prediction_bytes"] for r in fit_rows)},
              "scope": {"failed_fits": 0, "repeated_fits": 0, "new_fits": 0, "observed_outcomes_joined": 0}}
    save_bundle(output, {"fold_fits": fit_rows}, report)
    return {"report": str((output / "report.json").relative_to(root)), "sha256": file_digest(output / "report.json"), **counts,
            "resources": report["resources"], "configuration_counts": report["configuration_counts"]}


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))
