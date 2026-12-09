"""Fit only the two approved S1 PARDIG-LR precipitation variants."""

import argparse
import csv
import gzip
import io
import json
import os
import platform
import resource
import shutil
import sys
from datetime import date
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import FIT_TABLES, frozen_inputs, group_roles, keys_digest
from colab_stage_04_baseline_score import FIT_SHA, verified_fit
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_sensitivity_freeze import SENSITIVITY_CONFIG, verify_plan
from src.data import development_profile as eda
from src.evaluation import baseline_splits
from src.evaluation.development_scoring import verify_prediction_coverage
from src.features.sensitivity_weather import feature_recipe
from src.models import development_baselines as baseline
from src.models import sensitivity_ridge

SENSITIVITY_FREEZE_SHA = "02fb7f13680c9537ecfa113a79ff93505117955c6f633478430a847950d0cf7d"
S1_FIT_TABLES = "stage_04_s1_fit_v1"
ARMS = ("utc_trapezoid", "local_standard")
KEYS = ("design", "fold", "gauge_id", "target_date_label")
PREDICTION_COLUMNS = (*KEYS, "issue_date_label", *(name for arm in ARMS for name in (arm + "_raw", arm)))


def verified_sensitivity_freeze(root, project, pins):
    spec = json.loads((root / SENSITIVITY_CONFIG).read_bytes())
    verify_plan(spec)
    directory = root / project["paths"]["splits"] / spec["version"]
    path = directory / "report.json"
    eda.require(file_digest(path) == SENSITIVITY_FREEZE_SHA, "The verified Task 04.7 freeze receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require(report["status"] == "passed" and report["input_pins"] == pins
                and report["baseline_score_sha256"] == spec["baseline_score_sha256"]
                and all(value == 0 for value in report["scope"].values()),
                "Task 04.7 freeze pins or scope changed.")
    for relative, digest in report["provenance"].items():
        eda.require(file_digest(root / relative) == digest, f"Frozen protocol or code changed: {relative}.")
    for name, detail in report["tables"].items():
        eda.require(file_digest(directory / name) == detail["sha256"], f"Frozen sensitivity table changed: {name}.")
    return spec, directory


def primary_b2_scaling(path):
    selected = (r for r in eda.read_csv(path) if r["arm"] == "B2")
    return baseline_splits.index_unique(selected, ("design", "fold", "feature"))


def check_keys(train_keys, holdout, train_audit, holdout_audit, previous):
    train_digest = keys_digest(train_keys)
    validation_digest = keys_digest(holdout)
    eda.require(train_digest == train_audit["available_key_sha256"] == previous["training_key_sha256"]
                and len(train_keys) == int(previous["training_scored_keys"]),
                "The S1 available training keys differ from the fixed comparator.")
    eda.require(validation_digest == holdout_audit["predictor_key_sha256"] == previous["prediction_key_sha256"]
                and len(holdout) == int(previous["prediction_keys"]),
                "The S1 validation predictor keys differ from the fixed comparator.")
    return train_digest, validation_digest


def fit_fold(source, roles, features, training, frozen_train, frozen_holdout, previous):
    import numpy as np

    candidates = baseline.role_keys(roles["train"])
    held = baseline.role_keys(roles["validation"])
    available = set(candidates)
    eda.require(available.isdisjoint(held), "An S1 validation key is in the training role.")
    labels = baseline.training_observations(eda.read_csv(source), available, training["target_quality"])
    include = np.array([key in labels for key in candidates], dtype=bool)
    keys = [key for key in candidates if key in labels]
    hashes = check_keys(keys, held, frozen_train, frozen_holdout, previous)
    targets = np.array([labels[key][0] for key in keys], dtype=np.float64)
    day_weights, counts = baseline.basin_weights([key[0] for key in keys])
    weights = np.asarray(day_weights)
    fitted, predictions = {}, {}
    for arm in ARMS:
        train = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in roles["train"]])
        fitted[arm] = baseline.fit_ridge(train[include], targets, weights, training["ridge_penalty"],
                                         training["constant_feature_scale"])
        holdout = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in roles["validation"]])
        predictions[arm] = fitted[arm].predict(holdout)
    verify_prediction_coverage(set(held), ARMS,
                               {arm: zip(held, predictions[arm], strict=True) for arm in ARMS})
    return fitted, predictions, held, hashes, counts


def write_fold(writer, key, roles, fits, recipe, training, baseline_scaling, previous, tables):
    import numpy as np

    models, raw, held, hashes, counts = fits
    design, fold = key
    meta = {"design": design, "fold": fold}
    floor = training["prediction_floor_mm_day"]
    tables["fit_folds"].append({
        **meta, "training_gauges": len(counts), "training_scored_keys": sum(counts.values()),
        "training_key_sha256": hashes[0], "prediction_keys": len(held), "prediction_key_sha256": hashes[1],
    })
    for arm, model in models.items():
        eda.require(np.isclose(model.intercept, float(previous["ridge_intercept_mm_day"]), rtol=1e-13, atol=1e-13),
                    f"The common fitted intercept changed at {key} {arm}.")
        for i, feature in enumerate(recipe):
            if feature.field != "precipitation":
                base = baseline_scaling[(*key, feature.name)]
                eda.require(np.isclose(model.mean[i], float(base["training_weighted_mean"]), rtol=1e-13, atol=1e-13)
                            and np.isclose(model.scale[i], float(base["training_scale_used"]), rtol=1e-13, atol=1e-13),
                            f"A non-precipitation feature changed at {key} {arm}: {feature.name}.")
            tables["preprocessing"].append({
                **meta, "arm": arm, "feature": feature.name, "training_weighted_mean": model.mean[i],
                "training_scale_used": model.scale[i], "coefficient_standardized": model.coefficients[i],
                "intercept_mm_day": model.intercept,
            })
        offset = 0
        for role in roles["validation"]:
            count = int(role["predictor_keys"])
            values = raw[arm][offset:offset + count]
            negatives = -values[values < 0]
            tables["negative_predictions"].append({
                **meta, "arm": arm, "gauge_id": role["gauge_id"], "prediction_keys": count,
                "negative_count": len(negatives), "negative_magnitude_sum_mm_day": float(np.sum(negatives)),
                "largest_negative_magnitude_mm_day": float(np.max(negatives)) if len(negatives) else 0.0,
            })
            offset += count
    for (gauge, target), trap, local in zip(held, *(raw[arm] for arm in ARMS), strict=True):
        issue = (date.fromisoformat(target) - eda.DAY).isoformat()
        writer.writerow((design, fold, gauge, target, issue, trap, max(floor, trap), local, max(floor, local)))


def verify_joint_predictions(staged, fixed, floor):
    """Check an ordered one-to-one join against the untouched Daymet and UTC pairs."""
    count = 0
    with gzip.open(staged, "rt", encoding="utf-8", newline="") as a, (
        gzip.open(fixed, "rt", encoding="utf-8", newline="")
    ) as b:
        new, base = csv.DictReader(a), csv.DictReader(b)
        eda.require(tuple(new.fieldnames) == PREDICTION_COLUMNS, "Unexpected S1 prediction schema.")
        for alternate, original in zip(new, base, strict=True):
            key = tuple(original[field] for field in KEYS)
            eda.require(all(alternate[field] == original[field] for field in (*KEYS, "issue_date_label")),
                        f"S1 held-out key differs from the fixed predictions: {key}.")
            for arm in ARMS:
                x, y = float(alternate[arm + "_raw"]), float(alternate[arm])
                eda.require(isfinite(x) and isfinite(y) and y == max(floor, x),
                            f"Invalid held-out S1 output for {key} {arm}.")
            count += 1
    return count


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "prediction_file", "prediction_keys",
                                        "fit_counts", "raw_negative_counts", "runtime", "scope")}


def run(root, project):
    import numpy as np

    start = perf_counter()
    baseline_spec, source, pins, approved_roles, _, statics = frozen_inputs(root, project)
    spec, directory = verified_sensitivity_freeze(root, project, pins)
    outputs = root / project["paths"]["outputs"]
    frozen_fit, fixed, previous = verified_fit(root, outputs)
    eda.require(frozen_fit["input_pins"] == pins, "S1 and the fixed reference use different input pins.")
    previous = baseline_splits.index_unique(previous, ("design", "fold"))
    scaling = primary_b2_scaling(outputs / "tables" / FIT_TABLES / "preprocessing.csv")
    mask = spec["S1"]["mask"]
    roles = [{k: v for k, v in row.items() if k != "mask"}
             for row in eda.read_csv(directory / "role_windows.csv") if row["mask"] == mask]
    eda.require(roles == approved_roles, "S1 role windows must equal all frozen A90 roles.")
    folds = group_roles(roles)
    audits = baseline_splits.index_unique((r for r in eda.read_csv(directory / "fold_mask_audit.csv")
                                           if r["mask"] == mask), ("design", "fold", "role"))
    recipe = feature_recipe(baseline_spec["history_days"])
    sources = dict(zip(ARMS, spec["S1"]["alternatives"], strict=True))
    training = baseline_spec["training"]
    table_dir = outputs / "tables" / S1_FIT_TABLES
    prediction_file = outputs / "predictions/stage_04_s1_v1/held_out_predictions.csv.gz"
    report_file = table_dir / "report.json"
    provenance = {str(p.relative_to(root)): file_digest(p)
                  for p in (Path(__file__).resolve(), Path(sensitivity_ridge.__file__).resolve())}
    if report_file.exists():
        report = json.loads(report_file.read_bytes())
        eda.require(report["status"] == "passed" and report["sensitivity_freeze_sha256"] == SENSITIVITY_FREEZE_SHA
                    and report["provenance"] == provenance and report["prediction_sha256"] == file_digest(prediction_file),
                    "The existing S1 fit receipt differs from this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(table_dir / name) == info["sha256"], f"Verified S1 table changed: {name}.")
        return preview(report)

    tables = {name: [] for name in ("fit_folds", "preprocessing", "negative_predictions")}
    first, last = map(date.fromisoformat, json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    with TemporaryDirectory(prefix="hydroshift_s1_") as tmp:
        scratch = Path(tmp) / source.name
        shutil.copyfile(source, scratch)
        eda.require(file_digest(scratch) == pins[str(source.relative_to(root))]["sha256"],
                    "The temporary development table failed its checksum.")
        histories = sensitivity_ridge.select_weather(eda.read_csv(scratch), statics, first, last, sources.values())
        matrices = sensitivity_ridge.feature_matrices(histories, statics, first, sources, baseline_spec["history_days"])
        del histories
        feature_elapsed = perf_counter() - start
        staged = Path(tmp) / prediction_file.name
        with staged.open("wb") as target, gzip.GzipFile(filename="", fileobj=target, mode="wb", mtime=0) as zipped, (
            io.TextIOWrapper(zipped, encoding="utf-8", newline="")
        ) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(PREDICTION_COLUMNS)
            for key, fold_roles in folds.items():
                fitted = fit_fold(scratch, fold_roles, matrices, training,
                                  audits[(*key, "train")], audits[(*key, "validation")], previous[key])
                write_fold(writer, key, fold_roles, fitted, recipe, training, scaling, previous[key], tables)
        fit_elapsed = perf_counter() - start - feature_elapsed
        count = verify_joint_predictions(staged, fixed, training["prediction_floor_mm_day"])
        eda.require(count == frozen_fit["prediction_keys"], "S1 and the fixed fit have different prediction counts.")
        digest = file_digest(staged)
        if prediction_file.exists():
            eda.require(file_digest(prediction_file) == digest, "Existing S1 prediction bytes differ.")
        else:
            write_atomic(prediction_file, staged.read_bytes())
        eda.require(file_digest(prediction_file) == digest, "Committed S1 predictions failed their checksum.")

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    report = {
        "status": "passed", "task": "04.7", "experiment": "S1", "stage": "fit",
        "report_file": str(report_file.relative_to(root)), "sensitivity_freeze_sha256": SENSITIVITY_FREEZE_SHA,
        "baseline_fit_sha256": FIT_SHA, "baseline_prediction_sha256": frozen_fit["prediction_sha256"],
        "prediction_file": str(prediction_file.relative_to(root)), "prediction_sha256": digest, "prediction_keys": count,
        "fit_counts": {arm: len(folds) for arm in ARMS}, "precipitation_columns": sources, "provenance": provenance,
        "raw_negative_counts": {arm: sum(r["negative_count"] for r in tables["negative_predictions"] if r["arm"] == arm)
                                for arm in ARMS},
        "runtime": {"total_seconds": round(perf_counter() - start, 3), "through_feature_seconds": round(feature_elapsed, 3),
                    "fit_and_prediction_seconds": round(fit_elapsed, 3), "peak_rss_bytes": peak,
                    "python": platform.python_version(), "numpy": np.__version__},
        "scope": {"validation_target_values_joined": 0, "protected_outcome_files_opened": 0,
                  "external_data_downloads": 0, "evaluation_thresholds_computed": 0, "reference_model_refits": 0},
    }
    save_bundle(table_dir, tables, report)
    return preview(report)


def main():
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = "1"
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
