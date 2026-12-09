"""Fit each S2 history pair on the same frozen Population A dates in Colab."""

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
from contextlib import ExitStack
from datetime import date
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import (
    PREDICTION_COLUMNS, frozen_inputs, group_roles, keys_digest, verify_saved_predictions, write_fold,
)
from colab_stage_04_baseline_score import FIT_SHA, verified_fit
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from src.data import development_profile as eda
from src.evaluation import baseline_splits
from src.evaluation.sensitivity_masks import role_at_history
from src.features.baseline_weather import PRECIPITATION
from src.features.sensitivity_weather import feature_recipe
from src.models import development_baselines as baseline
from src.models import sensitivity_ridge

VERSION = "stage_04_s2_v1"
TABLE_NAMES = ("fit_folds", "training_gauges", "preprocessing", "negative_predictions")
FIXED_KEYS = PREDICTION_COLUMNS[:5]
RIDGE_ARMS = ("B1", "B2")


def matched_folds(approved, all_roles, mask, first, history):
    """Check memberships and target windows before any target values are opened."""
    rows = [{k: v for k, v in row.items() if k != "mask"} for row in all_roles if row["mask"] == mask]
    eda.require(rows == [role_at_history(row, first, history) for row in approved],
                f"{mask} does not preserve the frozen memberships, target windows and past support.")
    baseline_splits.verify_isolation(rows)
    return group_roles(rows)


def fit_matched(source, roles, matrices, recipes, training, audits):
    """Read training values once, then fit both histories and both rain arms."""
    import numpy as np

    train, validation = roles["train"], roles["validation"]
    candidates, holdout = baseline.role_keys(train), baseline.role_keys(validation)
    candidate_set = set(candidates)
    eda.require(candidate_set.isdisjoint(holdout), "S2 fitting and validation keys overlap.")
    for role, keys in (("train", candidates), ("validation", holdout)):
        eda.require(len(keys) == int(audits[role]["predictor_keys"])
                    and keys_digest(keys) == audits[role]["predictor_key_sha256"],
                    f"S2 predictor keys differ from the frozen {role} mask.")
    labels = baseline.training_observations(eda.read_csv(source), candidate_set, training["target_quality"])
    fitted_keys = [key for key in candidates if key in labels]
    eda.require(keys_digest(fitted_keys) == audits["train"]["available_key_sha256"]
                and len(fitted_keys) == int(audits["train"]["A_days"]) + int(audits["train"]["estimated_A_e_days"]),
                "S2 fitted keys differ from the frozen available training targets.")
    included = np.array([key in labels for key in candidates], dtype=bool)
    targets = np.array([labels[key][0] for key in fitted_keys], dtype=np.float64)
    gauges = [gauge for gauge, _ in fitted_keys]
    day_weights, gauge_counts = baseline.basin_weights(gauges)
    weights = np.asarray(day_weights)
    gauged_a = Counter(key[0] for key, (_, flag) in labels.items() if flag == "A")
    reference = baseline.lower_basin_median(targets, gauges, gauge_counts)
    reference_predictions = np.full(len(holdout), reference)

    for width, features in matrices.items():
        models, raw = {}, {"regional_reference": reference_predictions}
        for arm in RIDGE_ARMS:
            train_matrix = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in train])
            models[arm] = baseline.fit_ridge(train_matrix[included], targets, weights,
                                             training["ridge_penalty"], training["constant_feature_scale"])
            del train_matrix
            held_matrix = np.concatenate([features[row["gauge_id"]].interval(row, arm) for row in validation])
            raw[arm] = models[arm].predict(held_matrix)
        shared = [i for i, f in enumerate(recipes[width]) if f.field != PRECIPITATION]
        daymet, pardig = models["B1"], models["B2"]
        eda.require(np.array_equal(daymet.mean[shared], pardig.mean[shared])
                    and np.array_equal(daymet.scale[shared], pardig.scale[shared])
                    and daymet.intercept == pardig.intercept, "An S2 rain arm changed the shared preprocessing.")
        yield width, (models, raw, holdout, fitted_keys, gauge_counts, gauged_a, len(candidates))


def verify_unrestricted_refit(refit, fixed):
    """An A90 refit must reproduce the saved 04.6 fit up to floating point precision."""
    worst = 0.0
    with gzip.open(refit, "rt", newline="") as new, gzip.open(fixed, "rt", newline="") as previous:
        for ours, theirs in zip(csv.DictReader(new), csv.DictReader(previous), strict=True):
            eda.require(all(ours[field] == theirs[field] for field in FIXED_KEYS)
                        and float(ours["regional_reference_mm_day"]) == float(theirs["regional_reference_mm_day"]),
                        "The unrestricted S2 refit changed baseline keys or the regional median.")
            for arm in RIDGE_ARMS:
                field = arm + "_raw_mm_day"
                left, right = float(ours[field]), float(theirs[field])
                eda.require(isclose(left, right, rel_tol=1e-10, abs_tol=1e-10),
                            f"The unrestricted S2 refit changed the 04.6 {arm} prediction.")
                worst = max(worst, abs(left - right))
    return worst


def fit_contrast(root, source, scratch, output, fixed, contrast, folds, audits, matrices, recipes, training):
    destination = output / "predictions" / VERSION
    tables = {name: [] for name in TABLE_NAMES}
    prediction_manifest = []
    alternative = contrast["alternative_history_days"]
    mask = contrast["mask"]
    floor = training["prediction_floor_mm_day"]
    widths = tuple(matrices)
    staged = {width: scratch / f"history_{alternative}_fit_{width}.csv.gz" for width in widths}
    records = {width: {name: [] for name in TABLE_NAMES} for width in widths}
    start = perf_counter()
    with ExitStack() as stack:
        writers = {}
        for width, path in staged.items():
            target = stack.enter_context(path.open("wb"))
            compressed = stack.enter_context(gzip.GzipFile(filename="", fileobj=target, mode="wb",
                                                          compresslevel=6, mtime=0))
            stream = stack.enter_context(io.TextIOWrapper(compressed, encoding="utf-8", newline=""))
            writers[width] = csv.writer(stream, lineterminator="\n")
            writers[width].writerow(PREDICTION_COLUMNS)
        inventory = {width: [{"feature": feature.name} for feature in recipes[width]] for width in widths}
        for key, roles in folds.items():
            frozen = {role: audits[mask, *key, role] for role in ("train", "validation")}
            for width, fit in fit_matched(source, roles, matrices, recipes, training, frozen):
                write_fold(writers[width], key, roles, fit, inventory[width], floor, records[width])

    worst = verify_unrestricted_refit(staged[90], fixed) if alternative == 30 else None
    for width, path in staged.items():
        n = verify_saved_predictions(path, folds, records[width]["fit_folds"], floor)
        eda.require(n == sum(int(audits[mask, *key, "validation"]["predictor_keys"]) for key in folds),
                    "S2 saved predictions differ from the frozen validation key count.")
        published = destination / path.name
        digest = file_digest(path)
        if not published.exists():
            write_atomic(published, path.read_bytes())
        eda.require(file_digest(published) == digest, f"S2 predictions failed their checksum: {published.name}.")
        meta = {"alternative_history_days": alternative, "fit_history_days": width, "mask": mask}
        prediction_manifest.append({
            **meta, "path": str(published.relative_to(root)), "sha256": digest,
            "prediction_keys": n, "features": len(recipes[width]), "Ridge_fits": 2 * len(folds),
            "B1_raw_negative": sum(r["negative_count"] for r in records[width]["negative_predictions"] if r["arm"] == "B1"),
            "B2_raw_negative": sum(r["negative_count"] for r in records[width]["negative_predictions"] if r["arm"] == "B2"),
        })
        for name in TABLE_NAMES:
            tables[name].extend({**meta, **row} for row in records[width][name])
    return prediction_manifest, tables, round(perf_counter() - start, 3), worst


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "fit_counts", "comparison_support",
                                        "unrestricted_90_day_refit_max_abs_difference", "runtime", "scope")}


def run(root, project):
    import numpy as np

    start = perf_counter()
    baseline_spec, source, pins, approved, _, statics = frozen_inputs(root, project)
    spec, frozen = verified_sensitivity_freeze(root, project, pins)
    output = root / project["paths"]["outputs"]
    baseline_fit, fixed, _ = verified_fit(root, output)
    eda.require(baseline_fit["input_pins"] == pins, "The baseline and S2 inputs differ.")
    report_path = output / "tables" / "stage_04_s2_fit_v1" / "report.json"
    provenance = {str(path.relative_to(root)): file_digest(path)
                  for path in (Path(__file__).resolve(), Path(sensitivity_ridge.__file__).resolve())}
    signature = {"task": "04.7", "experiment": "S2", "stage": "fit",
                 "sensitivity_freeze_sha256": SENSITIVITY_FREEZE_SHA, "baseline_fit_sha256": FIT_SHA,
                 "baseline_prediction_sha256": baseline_fit["prediction_sha256"], "provenance": provenance}
    if report_path.exists():
        report = json.loads(report_path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items()),
                    "Existing S2 fit receipt differs from the frozen setup.")
        for name, info in report["tables"].items():
            eda.require(file_digest(report_path.parent / name) == info["sha256"], f"S2 fit table changed: {name}.")
        for entry in report["predictions"]:
            eda.require(file_digest(root / entry["path"]) == entry["sha256"], f"S2 predictions changed: {entry['path']}.")
        return preview(report)

    first, last = map(date.fromisoformat, json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    all_roles = list(eda.read_csv(frozen / "role_windows.csv"))
    audits = baseline_splits.index_unique(eda.read_csv(frozen / "fold_mask_audit.csv"), ("mask", "design", "fold", "role"))
    comparisons = {c["alternative_history_days"]: matched_folds(
        approved, all_roles, c["mask"], first, max(c["reference_history_days"], c["alternative_history_days"]))
        for c in spec["S2"]}
    recipes = {days: feature_recipe(days) for days in (30, 90, 180, 365)}
    sources = {arm: baseline_spec["arms"][arm] for arm in RIDGE_ARMS}
    tables = {name: [] for name in TABLE_NAMES}
    manifest, support, elapsed = [], {}, {}
    with TemporaryDirectory(prefix="hydroshift_s2_") as tmp:
        scratch = Path(tmp)
        data = scratch / source.name
        shutil.copyfile(source, data)
        eda.require(file_digest(data) == pins[str(source.relative_to(root))]["sha256"],
                    "The temporary development table failed its checksum.")
        weather = sensitivity_ridge.select_weather(eda.read_csv(data), statics, first, last, sources.values())
        reference = sensitivity_ridge.feature_matrices(weather, statics, first, sources, 90)
        for contrast in spec["S2"]:
            alternative = contrast["alternative_history_days"]
            width = contrast["reference_history_days"]
            masks = {"matched": contrast["mask"], "native_alternative": contrast["native_support_mask"], "native_90": "A90"}
            folds = comparisons[alternative]
            support[str(alternative)] = {
                label: {design: sum(int(audits[mask, *key, "validation"]["A_days"])
                                    + int(audits[mask, *key, "validation"]["estimated_A_e_days"])
                                    for key in folds if key[0] == design)
                        for design in ("spatial", "temporal", "combined")}
                for label, mask in masks.items()
            }
            matrices = {width: reference, alternative: sensitivity_ridge.feature_matrices(
                weather, statics, first, sources, alternative)}
            entries, results, seconds, worst = fit_contrast(
                root, data, scratch, output, fixed, contrast, folds, audits, matrices, recipes, baseline_spec["training"])
            del matrices
            if alternative == 30:
                baseline_difference = worst
            elapsed[str(alternative)] = seconds
            manifest.extend(entries)
            for name, rows in results.items():
                tables[name].extend(rows)

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    report = {
        **signature, "status": "passed", "report_file": str(report_path.relative_to(root)),
        "fit_counts": {"Ridge": sum(entry["Ridge_fits"] for entry in manifest),
                       "weighted_regional_medians_shared_within_pairs": sum(map(len, comparisons.values()))},
        "predictions": manifest, "comparison_support": support, "precipitation_columns": sources,
        "unrestricted_90_day_refit_max_abs_difference": baseline_difference,
        "runtime": {"total_seconds": round(perf_counter() - start, 3), "fit_write_audit_seconds_by_contrast": elapsed,
                    "peak_rss_bytes": peak, "python": platform.python_version(), "numpy": np.__version__},
        "scope": {"validation_target_values_joined": 0, "protected_outcome_files_opened": 0,
                  "external_data_downloads": 0, "evaluation_thresholds_computed": 0, "evaluation_scoring_runs": 0},
    }
    save_bundle(report_path.parent, {**tables, "prediction_manifest": manifest}, report)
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
