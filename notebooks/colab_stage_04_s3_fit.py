"""Fit the 90-day weather-only Ridge arms on the frozen Task 04.6 keys."""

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
from math import isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import FIT_TABLES, PREDICTION_COLUMNS, frozen_inputs, write_fold
from colab_stage_04_baseline_score import FIT_SHA, verified_fit
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s2_fit import FIXED_KEYS, RIDGE_ARMS, TABLE_NAMES, fit_matched, matched_folds
from src.data import development_profile as eda
from src.evaluation.baseline_splits import index_unique
from src.features.sensitivity_weather import feature_recipe
from src.models import sensitivity_ridge

VERSION = "stage_04_s3_v1"
TABLES = "stage_04_s3_fit_v1"


def weather_inventory(inventory, removed, width):
    recipe = feature_recipe(width, include_statics=False)
    eda.require(tuple(removed) == eda.STATICS
                and tuple(row["feature"] for row in inventory if row["aggregation"] == "static") == tuple(removed),
                "S3 must drop exactly the two frozen terrain columns.")
    kept = [row for row in inventory if row["feature"] not in removed]
    eda.require([row["feature"] for row in kept] == [f.name for f in recipe] and len(kept) == 26,
                "S3 changed the frozen weather columns or their order.")
    return kept, recipe


def verify_matched_predictions(candidate, fixed, floor):
    count = 0
    with gzip.open(candidate, "rt", encoding="utf-8", newline="") as a, (
        gzip.open(fixed, "rt", encoding="utf-8", newline="")
    ) as b:
        actual, reference = csv.DictReader(a), csv.DictReader(b)
        eda.require(tuple(actual.fieldnames) == tuple(reference.fieldnames) == PREDICTION_COLUMNS,
                    "S3 and the baseline must use the same predictor-only prediction columns.")
        for new, old in zip(actual, reference, strict=True):
            eda.require(all(new[k] == old[k] for k in FIXED_KEYS)
                        and float(new["regional_reference_mm_day"]) == float(old["regional_reference_mm_day"]),
                        "An S3 prediction differs in key, issue label or frozen regional median.")
            for arm in RIDGE_ARMS:
                raw = float(new[arm + "_raw_mm_day"])
                eda.require(isfinite(raw) and float(new[arm + "_mm_day"]) == max(floor, raw),
                            f"Invalid S3 prediction clipping: {arm} {new['gauge_id']} {new['target_date_label']}.")
            count += 1
    return count


def audit_fitting(tables, fixed_folds, fixed_preprocessing, removed):
    keys = ("design", "fold")
    prior = index_unique(fixed_folds, keys)
    new = index_unique(tables["fit_folds"], keys)
    eda.require(new.keys() == prior.keys(), "S3 folds differ from the Task 04.6 fit.")
    for key, row in new.items():
        old = prior[key]
        eda.require(all(str(row[k]) == str(old[k]) for k in (
            "training_predictor_keys", "training_scored_keys", "training_gauges", "training_key_sha256",
            "prediction_keys", "prediction_key_sha256", "reference_mm_day"))
            and isclose(row["ridge_intercept_mm_day"], float(old["ridge_intercept_mm_day"]), rel_tol=1e-12, abs_tol=1e-12),
            f"S3 changed the baseline training labels, weights, or predictor keys for {key}.")
    keys = ("design", "fold", "arm", "feature")
    expected = index_unique((row for row in fixed_preprocessing if row["feature"] not in removed), keys)
    actual = index_unique(tables["preprocessing"], keys)
    eda.require(actual.keys() == expected.keys(), "S3 retained features differ from the frozen weather columns.")
    for key, row in actual.items():
        old = expected[key]
        eda.require(all(isclose(row[k], float(old[k]), rel_tol=1e-12, abs_tol=1e-12)
                        for k in ("training_weighted_mean", "training_scale_used")),
                    f"S3 changed weather preprocessing for {key}.")


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "prediction_file", "removed_features",
                                        "feature_count", "prediction_keys", "fit_counts", "raw_negative_counts",
                                        "runtime", "scope")}


def run(root, project):
    import numpy as np

    start = perf_counter()
    baseline_spec, source, pins, approved, inventory, statics = frozen_inputs(root, project)
    spec, frozen = verified_sensitivity_freeze(root, project, pins)
    outputs = root / project["paths"]["outputs"]
    baseline, fixed, fixed_folds = verified_fit(root, outputs)
    eda.require(baseline["input_pins"] == pins, "The S3 and baseline inputs differ.")
    spec_s3 = spec["S3"]
    width, mask = baseline_spec["history_days"], spec_s3["mask"]
    removed = spec_s3["remove_together"]
    inventory, recipe = weather_inventory(inventory, removed, width)
    table_dir = outputs / "tables" / TABLES
    path = table_dir / "report.json"
    destination = outputs / "predictions" / VERSION / "held_out_predictions.csv.gz"
    provenance = {name: file_digest(root / name) for name in (
        "notebooks/colab_stage_04_s3_fit.py", "notebooks/colab_stage_04_s2_fit.py",
        "src/models/sensitivity_ridge.py",
    )}
    signature = {
        "task": "04.7", "experiment": "S3", "stage": "fit", "sensitivity_freeze_sha256": SENSITIVITY_FREEZE_SHA,
        "baseline_fit_sha256": FIT_SHA, "baseline_prediction_sha256": baseline["prediction_sha256"],
        "mask": mask, "removed_features": removed, "provenance": provenance,
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items())
                    and report["prediction_sha256"] == file_digest(destination), "S3 fit receipt differs from this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(table_dir / name) == info["sha256"], f"S3 fit table changed: {name}.")
        return preview(report)

    first, last = map(date.fromisoformat, json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    folds = matched_folds(approved, eda.read_csv(frozen / "role_windows.csv"), mask, first, width)
    audits = index_unique((r for r in eda.read_csv(frozen / "fold_mask_audit.csv") if r["mask"] == mask),
                          ("design", "fold", "role"))
    arms = {arm: baseline_spec["arms"][arm] for arm in RIDGE_ARMS}
    training = baseline_spec["training"]
    floor = training["prediction_floor_mm_day"]
    tables = {name: [] for name in TABLE_NAMES}
    with TemporaryDirectory(prefix="hydroshift_s3_") as tmp:
        data = Path(tmp) / source.name
        shutil.copyfile(source, data)
        eda.require(file_digest(data) == pins[str(source.relative_to(root))]["sha256"],
                    "The temporary S3 development table failed its checksum.")
        weather = sensitivity_ridge.select_weather(eda.read_csv(data), statics, first, last, arms.values())
        matrices = sensitivity_ridge.feature_matrices(weather, statics, first, arms, width, include_statics=False)
        del weather
        through_features = perf_counter() - start
        staged = Path(tmp) / destination.name
        with staged.open("wb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as packed, (
            io.TextIOWrapper(packed, encoding="utf-8", newline="")
        ) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(PREDICTION_COLUMNS)
            for key, roles in folds.items():
                audit = {name: audits[*key, name] for name in ("train", "validation")}
                for _, fit in fit_matched(data, roles, {width: matrices}, {width: recipe}, training, audit):
                    write_fold(writer, key, roles, fit, inventory, floor, tables)
        fixed_preprocessing = eda.read_csv(outputs / "tables" / FIT_TABLES / "preprocessing.csv")
        audit_fitting(tables, fixed_folds, fixed_preprocessing, removed)
        count = verify_matched_predictions(staged, fixed, floor)
        eda.require(count == baseline["prediction_keys"], "S3 predictor count differs from the baseline.")
        digest = file_digest(staged)
        if not destination.exists():
            write_atomic(destination, staged.read_bytes())
        eda.require(file_digest(destination) == digest, "Saved S3 prediction bytes differ from the verified fit.")

    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)),
        "prediction_file": str(destination.relative_to(root)), "prediction_sha256": digest, "prediction_keys": count,
        "fit_counts": {"Ridge": len(folds) * len(RIDGE_ARMS)}, "history_days": width,
        "feature_count": len(recipe), "precipitation_columns": arms,
        "raw_negative_counts": {arm: sum(r["negative_count"] for r in tables["negative_predictions"] if r["arm"] == arm)
                                for arm in RIDGE_ARMS},
        "runtime": {"total_seconds": round(perf_counter() - start, 3), "through_feature_seconds": round(through_features, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                    "python": platform.python_version(), "numpy": np.__version__},
        "scope": {"validation_target_values_joined": 0, "protected_outcome_files_opened": 0,
                  "external_data_downloads": 0, "evaluation_thresholds_computed": 0, "evaluation_scoring_runs": 0},
    }
    save_bundle(table_dir, {**tables, "feature_inventory": inventory}, report)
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
