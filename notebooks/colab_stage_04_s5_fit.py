"""Refit both Ridge arms with A-only training labels on the frozen A90 roles."""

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
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import (
    FIT_TABLES, PREDICTION_COLUMNS, frozen_inputs, keys_digest, write_fold,
)
from colab_stage_04_baseline_score import FIT_SHA, verified_fit
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s2_fit import RIDGE_ARMS, TABLE_NAMES, matched_folds
from colab_stage_04_s3_fit import verify_matched_predictions
from src.data import development_profile as eda
from src.evaluation.baseline_splits import index_unique
from src.models import development_baselines as model
from src.models import sensitivity_ridge

VERSION = "stage_04_s5_v1"
TABLES = "stage_04_s5_fit_v1"


def quality_labels(source, roles, audits, control, accepted):
    """Validate the frozen A90 keys, then admit only the prespecified training labels."""
    train = model.role_keys(roles["train"])
    held = model.role_keys(roles["validation"])
    eligible = set(train)
    eda.require(eligible.isdisjoint(held), "S5 training and held-out target keys overlap.")
    train_audit, held_audit = audits["train"], audits["validation"]
    held_digest = keys_digest(held)
    available = int(train_audit["A_days"]) + int(train_audit["estimated_A_e_days"])
    eda.require(keys_digest(train) == train_audit["predictor_key_sha256"]
                and len(train) == int(train_audit["predictor_keys"]) == int(control["training_predictor_keys"])
                and held_digest == held_audit["predictor_key_sha256"] == control["prediction_key_sha256"]
                and len(held) == int(held_audit["predictor_keys"]) == int(control["prediction_keys"])
                and train_audit["available_key_sha256"] == control["training_key_sha256"]
                and available == int(control["training_scored_keys"]),
                "An S5 training or held-out predictor mask differs from the freeze.")
    observations = model.training_observations(eda.read_csv(source), eligible, accepted)
    selected = [key for key in train if key in observations]
    eda.require(keys_digest(selected) == train_audit["A_only_key_sha256"]
                and len(selected) == int(train_audit["A_days"])
                and all(flag == "A" for _, flag in observations.values()),
                "S5 labels differ from the frozen A-only training keys.")
    return train, held, selected, observations


def fit_fold(source, roles, features, inventory, training, audits, control):
    import numpy as np

    train, held, selected, observations = quality_labels(source, roles, audits, control, training["target_quality"])
    included = np.array([key in observations for key in train], dtype=bool)
    targets = np.array([observations[key][0] for key in selected], dtype=np.float64)
    weights, counts = model.basin_weights([gauge for gauge, _ in selected])
    weights = np.asarray(weights)
    eda.require(len(counts) == int(audits["train"]["gauges_with_A_labels"]),
                "S5 fitted gauge support differs from the frozen A-only audit.")
    fitted = {}
    raw = {"regional_reference": np.full(len(held), float(control["reference_mm_day"]))}
    for arm in RIDGE_ARMS:
        train_matrix = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in roles["train"]])
        fitted[arm] = model.fit_ridge(train_matrix[included], targets, weights,
                                      training["ridge_penalty"], training["constant_feature_scale"])
        del train_matrix
        held_matrix = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in roles["validation"]])
        raw[arm] = fitted[arm].predict(held_matrix)
    shared = [i for i, row in enumerate(inventory) if row["B1_source"] == row["B2_source"]]
    a, b = (fitted[arm] for arm in RIDGE_ARMS)
    eda.require(np.array_equal(a.mean[shared], b.mean[shared]) and np.array_equal(a.scale[shared], b.scale[shared])
                and a.intercept == b.intercept, "S5 precipitation arms do not share training labels and weather scaling.")
    return fitted, raw, held, selected, counts, counts, len(train)


def training_quality_support(actual, fixed):
    keys = ("design", "fold", "gauge_id")
    original = index_unique(fixed, keys)
    candidate = index_unique(actual, keys)
    eda.require(candidate.keys() == original.keys(), "S5 training gauge roles differ from the frozen baseline.")
    for key, row in candidate.items():
        old = original[key]
        a, estimated = int(old["training_A"]), int(old["training_A_estimated"])
        eda.require(row["training_A"] == a and row["training_A_estimated"] == 0
                    and row["training_predictor_keys"] == int(old["training_predictor_keys"]),
                    f"S5 lost A labels or changed predictors for {key}.")
        yield {
            **{k: row[k] for k in keys}, "training_predictor_keys": row["training_predictor_keys"],
            "baseline_training_labels": a + estimated, "A_only_training_labels": a,
            "removed_A_estimated": estimated, "baseline_weight_per_day": old["weight_per_training_day"],
            "A_only_weight_per_day": row["weight_per_training_day"],
        }


def preview(report):
    return {k: report[k] for k in ("status", "report_file", "prediction_file", "training_quality",
                                   "prediction_keys", "fit_counts", "training_label_totals",
                                   "training_gauges_lost_by_fold", "raw_negative_counts", "runtime", "scope")}


def run(root, project):
    import numpy as np

    start = perf_counter()
    baseline_spec, source, pins, approved, inventory, statics = frozen_inputs(root, project)
    spec, frozen = verified_sensitivity_freeze(root, project, pins)
    outputs = root / project["paths"]["outputs"]
    baseline, fixed, fixed_folds = verified_fit(root, outputs)
    eda.require(baseline["input_pins"] == pins, "The S5 and baseline inputs differ.")
    contrast = spec["S5"]
    width, mask = baseline_spec["history_days"], contrast["mask"]
    eda.require(baseline_spec["training"]["target_quality"] == contrast["reference_training_quality"]
                and contrast["alternative_training_quality"] == ["A"], "The S5 quality treatment differs from the freeze.")
    training = {**baseline_spec["training"], "target_quality": contrast["alternative_training_quality"]}
    table_dir = outputs / "tables" / TABLES
    path = table_dir / "report.json"
    destination = outputs / "predictions" / VERSION / "held_out_predictions.csv.gz"
    provenance = {name: file_digest(root / name) for name in (
        "notebooks/colab_stage_04_s5_fit.py", "notebooks/colab_stage_04_s2_fit.py",
        "notebooks/colab_stage_04_s3_fit.py", "src/models/sensitivity_ridge.py",
    )}
    signature = {
        "task": "04.7", "experiment": "S5", "stage": "fit", "sensitivity_freeze_sha256": SENSITIVITY_FREEZE_SHA,
        "baseline_fit_sha256": FIT_SHA, "baseline_prediction_sha256": baseline["prediction_sha256"],
        "fit_population": "A", "mask": mask, "training_quality": training["target_quality"],
        "reference_training_quality": contrast["reference_training_quality"], "provenance": provenance,
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items())
                    and report["prediction_sha256"] == file_digest(destination), "S5 fit receipt differs from this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(table_dir / name) == info["sha256"], f"S5 fit table changed: {name}.")
        return preview(report)

    first, last = map(date.fromisoformat, json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    folds = matched_folds(approved, eda.read_csv(frozen / "role_windows.csv"), mask, first, width)
    fixed_support = index_unique(fixed_folds, ("design", "fold"))
    eda.require(folds.keys() == fixed_support.keys(), "S5 folds differ from the baseline.")
    audits = index_unique((row for row in eda.read_csv(frozen / "fold_mask_audit.csv") if row["mask"] == mask),
                          ("design", "fold", "role"))
    sources = {name: baseline_spec["arms"][name] for name in RIDGE_ARMS}
    floor = training["prediction_floor_mm_day"]
    tables = {name: [] for name in TABLE_NAMES}
    with TemporaryDirectory(prefix="hydroshift_s5_") as tmp:
        data = Path(tmp) / source.name
        shutil.copyfile(source, data)
        eda.require(file_digest(data) == pins[str(source.relative_to(root))]["sha256"],
                    "The temporary S5 development table failed its checksum.")
        weather = sensitivity_ridge.select_weather(eda.read_csv(data), statics, first, last, sources.values())
        matrices = sensitivity_ridge.feature_matrices(weather, statics, first, sources, width)
        del weather
        through_features = perf_counter() - start
        staged = Path(tmp) / destination.name
        with staged.open("wb") as target, gzip.GzipFile(filename="", fileobj=target, mode="wb", mtime=0) as packed, (
            io.TextIOWrapper(packed, encoding="utf-8", newline="")
        ) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(PREDICTION_COLUMNS)
            for key, roles in folds.items():
                audit = {name: audits[*key, name] for name in ("train", "validation")}
                fit = fit_fold(data, roles, matrices, inventory, training, audit, fixed_support[key])
                write_fold(writer, key, roles, fit, inventory, floor, tables)
        quality_support = list(training_quality_support(tables["training_gauges"],
                               eda.read_csv(outputs / "tables" / FIT_TABLES / "training_gauges.csv")))
        count = verify_matched_predictions(staged, fixed, floor)
        eda.require(count == baseline["prediction_keys"], "S5 prediction rows differ from the frozen baseline.")
        digest = file_digest(staged)
        if not destination.exists():
            write_atomic(destination, staged.read_bytes())
        eda.require(file_digest(destination) == digest, "Saved S5 prediction bytes differ from the verified fit.")

    support = []
    totals = {design: Counter() for design, _ in folds}
    for row in tables["fit_folds"]:
        design, fold = row["design"], row["fold"]
        a, fixed_row = audits[design, fold, "train"], fixed_support[design, fold]
        support.append({
            "design": design, "fold": fold,
            "baseline_training_gauges": int(a["gauges_with_available_labels"]), "A_only_training_gauges": row["training_gauges"],
            "baseline_training_key_sha256": fixed_row["training_key_sha256"],
            "A_only_training_key_sha256": row["training_key_sha256"],
            "baseline_training_labels": int(fixed_row["training_scored_keys"]), "A_only_training_labels": row["training_scored_keys"],
            "removed_A_estimated": int(a["estimated_A_e_days"]), "held_out_predictor_keys": row["prediction_keys"],
        })
    for row in support:
        totals[row["design"]].update({name: row[name] for name in ("baseline_training_labels", "A_only_training_labels", "removed_A_estimated")})
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)),
        "prediction_file": str(destination.relative_to(root)), "prediction_sha256": digest, "prediction_keys": count,
        "fit_counts": {"Ridge": len(folds) * len(RIDGE_ARMS), "weighted_regional_medians": 0},
        "history_days": width, "feature_count": len(inventory), "precipitation_columns": sources,
        "training_label_totals": {design: dict(counts) for design, counts in totals.items()},
        "training_gauges_lost_by_fold": {f"{r['design']}/{r['fold']}": r["baseline_training_gauges"] - r["A_only_training_gauges"]
                                        for r in support},
        "raw_negative_counts": {arm: sum(r["negative_count"] for r in tables["negative_predictions"] if r["arm"] == arm)
                                for arm in RIDGE_ARMS},
        "runtime": {"total_seconds": round(perf_counter() - start, 3), "through_feature_seconds": round(through_features, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                    "python": platform.python_version(), "numpy": np.__version__},
        "scope": {"validation_target_values_joined": 0, "protected_outcome_files_opened": 0,
                  "external_data_downloads": 0, "evaluation_thresholds_computed": 0, "evaluation_scoring_runs": 0},
    }
    save_bundle(table_dir, {**tables, "fold_quality_support": support, "gauge_quality_support": quality_support}, report)
    return preview(report)


def main():
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
