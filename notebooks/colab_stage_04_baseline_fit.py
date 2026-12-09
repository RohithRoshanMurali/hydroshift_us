"""Fit frozen Population A baselines and commit predictor-only held-out predictions."""

import argparse
import csv
import gzip
import hashlib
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

from colab_stage_04_baseline_freeze import BASELINE_CONFIG, validate_spec
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, verify_inputs, write_atomic
from src.data import development_profile as eda
from src.evaluation import baseline_splits as split
from src.evaluation.development_scoring import verify_prediction_coverage
from src.models import development_baselines as baseline

FREEZE_SHA = "2ea30fad6d13e1f732ca175e616d28cbc2e91c0102c4d7d1d6bace7bfb96b997"
FIT_TABLES = "stage_04_baseline_fit_v1"
PREDICTION_COLUMNS = (
    "design", "fold", "gauge_id", "issue_date_label", "target_date_label",
    "regional_reference_mm_day", "B1_raw_mm_day", "B2_raw_mm_day", "B1_mm_day", "B2_mm_day",
)


def frozen_inputs(root, project):
    spec = json.loads((root / BASELINE_CONFIG).read_bytes())
    inventory = validate_spec(spec)
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    paths, pins = verify_inputs(root, contract)
    directory = root / project["paths"]["splits"] / spec["version"]
    receipt_path = directory / "report.json"
    eda.require(file_digest(receipt_path) == FREEZE_SHA, "The verified baseline freeze receipt changed.")
    freeze = json.loads(receipt_path.read_bytes())
    eda.require(freeze["stage"] == "protocol_freeze" and freeze["status"] == "passed"
                and freeze["input_pins"] == pins and freeze["fit_population"] == "population_A",
                "The baseline freeze receipt differs from the active inputs.")
    for relative, digest in freeze["provenance"].items():
        eda.require(file_digest(root / relative) == digest, f"Frozen protocol or code changed: {relative}.")
    for name, info in freeze["tables"].items():
        eda.require(file_digest(directory / name) == info["sha256"], f"Frozen {name} changed.")
    roles = list(eda.read_csv(directory / "fold_roles.csv"))
    split.verify_isolation(roles)
    meta, _, static, scopes = eda.load_cohort(paths, contract)
    population_a = scopes["population_A"]
    eda.require(len(roles) == freeze["role_rows"] and {row["gauge_id"] for row in roles} == population_a,
                "Frozen roles differ from the approved Population A.")
    for row in roles:
        gauge = row["gauge_id"]
        eda.require(row["group_id"] == meta[gauge]["group_id"] and row["stratum"] == meta[gauge]["stratum"]
                    and row["population_B_scoring_member"] == str(gauge in scopes["population_B"]),
                    f"Frozen development metadata changed for {gauge}.")
    return spec, paths["derived_daily"], pins, roles, inventory, {g: static[g] for g in sorted(population_a)}


def group_roles(roles):
    folds = {}
    for row in roles:
        folds.setdefault((row["design"], row["fold"]), {"train": [], "validation": []})[row["role"]].append(row)
    return folds


def keys_digest(keys):
    digest = hashlib.sha256()
    for gauge, label in keys:
        digest.update(f"{gauge},{label}\n".encode())
    return digest.hexdigest()


def fit_fold(source, roles, features, training, inventory):
    import numpy as np

    train_roles, validation_roles = roles["train"], roles["validation"]
    candidates = baseline.role_keys(train_roles)
    validation_keys = baseline.role_keys(validation_roles)
    candidate_set = set(candidates)
    expected_predictions = set(validation_keys)
    eda.require(candidate_set.isdisjoint(expected_predictions), "A validation key is in the fitted role.")
    labels = baseline.training_observations(eda.read_csv(source), candidate_set, training["target_quality"])
    included = np.array([key in labels for key in candidates], dtype=bool)
    fitted_keys = [key for key, keep in zip(candidates, included, strict=True) if keep]
    gauges = [key[0] for key in fitted_keys]
    targets = np.array([labels[key][0] for key in fitted_keys], dtype=np.float64)
    day_weights, gauge_counts = baseline.basin_weights(gauges)
    weights = np.asarray(day_weights, dtype=np.float64)
    reference = baseline.lower_basin_median(targets, gauges, gauge_counts)
    weights_a = Counter(key[0] for key, (_, flag) in labels.items() if flag == "A")
    fitted = {}
    raw = {"regional_reference": np.full(len(validation_keys), reference, dtype=np.float64)}
    for arm in ("B1", "B2"):
        train_features = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in train_roles])
        fitted[arm] = baseline.fit_ridge(train_features[included], targets, weights,
                                         training["ridge_penalty"], training["constant_feature_scale"])
        del train_features
        holdout_features = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in validation_roles])
        raw[arm] = fitted[arm].predict(holdout_features)
    shared = [i for i, column in enumerate(inventory) if column["B1_source"] == column["B2_source"]]
    eda.require(np.array_equal(fitted["B1"].mean[shared], fitted["B2"].mean[shared])
                and np.array_equal(fitted["B1"].scale[shared], fitted["B2"].scale[shared])
                and fitted["B1"].intercept == fitted["B2"].intercept,
                "Shared columns do not have identical training-only scaling.")
    verify_prediction_coverage(expected_predictions, baseline.ARMS,
                               {arm: zip(validation_keys, raw[arm], strict=True) for arm in baseline.ARMS})
    return fitted, raw, validation_keys, fitted_keys, gauge_counts, weights_a, len(candidates)


def write_fold(writer, key, roles, fit, inventory, floor, tables):
    import numpy as np

    fitted, raw, predicted, training_keys, train_counts, train_a, candidate_count = fit
    design, fold = key
    meta = {"design": design, "fold": fold}
    reference = float(raw["regional_reference"][0])
    tables["fit_folds"].append({
        **meta, "training_predictor_keys": candidate_count, "training_scored_keys": len(training_keys),
        "training_gauges": len(train_counts), "training_key_sha256": keys_digest(training_keys),
        "prediction_keys": len(predicted), "prediction_key_sha256": keys_digest(predicted),
        "reference_mm_day": reference, "ridge_intercept_mm_day": fitted["B1"].intercept,
    })
    for role in roles["train"]:
        gauge = role["gauge_id"]
        count = train_counts[gauge]
        tables["training_gauges"].append({
            **meta, "gauge_id": gauge, "training_predictor_keys": int(role["predictor_keys"]),
            "training_A": train_a[gauge], "training_A_estimated": count - train_a[gauge],
            "weight_per_training_day": 1 / (len(train_counts) * count) if count else None,
        })
    for arm, model in fitted.items():
        for i, column in enumerate(inventory):
            tables["preprocessing"].append({
                **meta, "arm": arm, "feature": column["feature"], "training_weighted_mean": model.mean[i],
                "training_scale_used": model.scale[i], "coefficient_standardized": model.coefficients[i],
            })
        offset = 0
        for role in roles["validation"]:
            end = offset + int(role["predictor_keys"])
            negatives = raw[arm][offset:end]
            magnitudes = -negatives[negatives < 0]
            tables["negative_predictions"].append({
                **meta, "arm": arm, "gauge_id": role["gauge_id"], "prediction_keys": end - offset,
                "negative_count": len(magnitudes), "negative_magnitude_sum_mm_day": float(np.sum(magnitudes)),
                "largest_negative_magnitude_mm_day": float(np.max(magnitudes)) if len(magnitudes) else 0.0,
            })
            offset = end
    for (gauge, date_label), a, b in zip(predicted, raw["B1"], raw["B2"], strict=True):
        issue = (date.fromisoformat(date_label) - eda.DAY).isoformat()
        writer.writerow((design, fold, gauge, issue, date_label, reference, a, b, max(floor, a), max(floor, b)))


def verify_saved_predictions(path, folds, fold_reports, floor):
    from math import isfinite

    expected = ((design, name, gauge, target)
                for (design, name), roles in folds.items() for gauge, target in baseline.role_keys(roles["validation"]))
    reference = {(row["design"], row["fold"]): row["reference_mm_day"] for row in fold_reports}
    count = 0
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream)
        eda.require(tuple(rows.fieldnames) == PREDICTION_COLUMNS, "Unexpected held-out prediction columns.")
        for row, key in zip(rows, expected, strict=True):
            design, fold, gauge, target = key
            eda.require(tuple(row[f] for f in ("design", "fold", "gauge_id", "target_date_label")) == key
                        and row["issue_date_label"] == (date.fromisoformat(target) - eda.DAY).isoformat(),
                        f"Saved prediction key or label mismatch: {key}.")
            constant, a, b, ap, bp = (float(row[field]) for field in PREDICTION_COLUMNS[5:])
            eda.require(all(isfinite(v) for v in (constant, a, b, ap, bp))
                        and constant == reference[design, fold] and (ap, bp) == (max(floor, a), max(floor, b)),
                        f"Saved prediction or clipping mismatch: {key}.")
            count += 1
    return count


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "prediction_file", "outer_folds", "fit_counts",
                                        "prediction_keys", "raw_negative_counts", "runtime", "scope")}


def run(root, project):
    import numpy as np

    start = perf_counter()
    spec, source, pins, roles, inventory, statics = frozen_inputs(root, project)
    folds = group_roles(roles)
    counts = dict(Counter(design for design, _ in folds))
    eda.require(counts == {"spatial": 4, "temporal": 3, "combined": 12}, "Unexpected baseline outer folds.")
    training = spec["training"]
    floor = training["prediction_floor_mm_day"]
    tables_path = root / project["paths"]["outputs"] / "tables" / FIT_TABLES
    predictions_path = root / project["paths"]["outputs"] / "predictions" / spec["version"] / "held_out_predictions.csv.gz"
    provenance = {str(path.relative_to(root)): file_digest(path)
                  for path in (Path(__file__).resolve(), Path(baseline.__file__).resolve())}
    report_path = tables_path / "report.json"
    if report_path.exists():
        report = json.loads(report_path.read_bytes())
        eda.require(report["status"] == "passed" and report["freeze_sha256"] == FREEZE_SHA
                    and report["provenance"] == provenance
                    and report["prediction_sha256"] == file_digest(predictions_path),
                    "Existing fit receipt is incompatible with this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(tables_path / name) == info["sha256"], f"Verified fit table changed: {name}.")
        return preview(report)

    tables = {name: [] for name in ("fit_folds", "training_gauges", "preprocessing", "negative_predictions")}
    first, last = (date.fromisoformat(v) for v in json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    with TemporaryDirectory(prefix="hydroshift_baseline_") as tmp:
        scratch_source = Path(tmp) / source.name
        shutil.copyfile(source, scratch_source)
        eda.require(file_digest(scratch_source) == pins[str(source.relative_to(root))]["sha256"],
                    "The temporary copy of the development data differs from its pin.")
        histories = baseline.weather_histories(eda.read_csv(scratch_source), statics, first, last)
        features = baseline.construct_features(histories, statics, first, spec["arms"], inventory)
        feature_elapsed = perf_counter() - start
        del histories
        staged = Path(tmp) / predictions_path.name
        with staged.open("wb") as target, gzip.GzipFile(filename="", fileobj=target, mode="wb", mtime=0) as zipped, (
            io.TextIOWrapper(zipped, encoding="utf-8", newline="")
        ) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(PREDICTION_COLUMNS)
            for key, roles in folds.items():
                fit = fit_fold(scratch_source, roles, features, training, inventory)
                write_fold(writer, key, roles, fit, inventory, floor, tables)
        fit_elapsed = perf_counter() - start - feature_elapsed
        audited_count = verify_saved_predictions(staged, folds, tables["fit_folds"], floor)
        digest = file_digest(staged)
        if predictions_path.exists():
            eda.require(file_digest(predictions_path) == digest, "Existing prediction file differs from this fit.")
        else:
            write_atomic(predictions_path, staged.read_bytes())
        eda.require(file_digest(predictions_path) == digest, "Committed predictions failed their checksum.")

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    report = {
        "status": "passed", "task": "04.6", "stage": "fit", "freeze_sha256": FREEZE_SHA,
        "report_file": str(report_path.relative_to(root)),
        "fit_population": spec["fit_population"], "sensitivity_design": spec["sensitivity_design"],
        "prediction_file": str(predictions_path.relative_to(root)), "prediction_sha256": digest,
        "outer_folds": counts, "fit_counts": {"weighted_regional_medians": len(folds), "Ridge": 2 * len(folds)},
        "prediction_keys": audited_count, "input_pins": pins, "provenance": provenance,
        "raw_negative_counts": {arm: sum(row["negative_count"] for row in tables["negative_predictions"]
                                         if row["arm"] == arm) for arm in ("B1", "B2")},
        "runtime": {"total_seconds": round(perf_counter() - start, 3), "through_feature_seconds": round(feature_elapsed, 3),
                    "fit_and_prediction_seconds": round(fit_elapsed, 3), "peak_rss_bytes": peak,
                    "python": platform.python_version(), "numpy": np.__version__},
        "scope": {"external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "evaluation_thresholds_computed": 0, "evaluation_scoring_runs": 0, "validation_target_values_joined": 0},
    }
    save_bundle(tables_path, tables, report)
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
