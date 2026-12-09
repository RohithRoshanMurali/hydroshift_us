"""Refit the Task 04.6 regional median and Ridge baselines within Population B."""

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

from colab_stage_04_baseline_fit import PREDICTION_COLUMNS, frozen_inputs, verify_saved_predictions, write_fold
from colab_stage_04_baseline_score import FIT_SHA, verified_fit
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s2_fit import FIXED_KEYS, RIDGE_ARMS, TABLE_NAMES, fit_matched, matched_folds
from src.data import development_profile as eda
from src.evaluation.baseline_splits import index_unique
from src.features.sensitivity_weather import feature_recipe
from src.models import sensitivity_ridge

VERSION = "stage_04_s4_v1"
TABLES = "stage_04_s4_fit_v1"


def population_folds(approved, frozen, mask, first, width, expected_gauges):
    subset = [row for row in approved if row["population_B_scoring_member"] == "True"]
    gauges = {r["gauge_id"] for r in subset}
    eda.require(len(gauges) == expected_gauges, "Population B membership differs from the freeze.")
    return matched_folds(subset, frozen, mask, first, width), gauges


def fold_support(folds, audits, mask):
    """Summarize both frozen training supports and the fixed B evaluation support."""
    rows = []
    for key, roles in folds.items():
        for role, members in roles.items():
            a, b = audits["A90", *key, role], audits[mask, *key, role]
            a_available = int(a["A_days"]) + int(a["estimated_A_e_days"])
            b_available = int(b["A_days"]) + int(b["estimated_A_e_days"])
            b_gauges = int(b["gauges_with_available_labels"])
            eda.require(0 < b_gauges <= int(a["gauges_with_available_labels"])
                        and 0 < b_available <= a_available and len(members) == int(b["gauges_in_role"]),
                        f"Invalid Population B support for {key} {role}.")
            rows.append({
                "design": key[0], "fold": key[1], "role": role,
                "A_gauges_in_role": int(a["gauges_in_role"]), "B_gauges_in_role": len(members),
                "A_gauges_with_available_labels": int(a["gauges_with_available_labels"]), "B_gauges_with_available_labels": b_gauges,
                "A_predictor_keys": int(a["predictor_keys"]), "B_predictor_keys": int(b["predictor_keys"]),
                "A_available_labels": a_available, "B_available_labels": b_available,
                "A_semi_arid_gauges_with_available_labels": int(a["semi_arid_gauges_with_available_labels"]),
                "B_semi_arid_gauges_with_available_labels": int(b["semi_arid_gauges_with_available_labels"]),
                "B_predictor_key_sha256": b["predictor_key_sha256"], "B_available_key_sha256": b["available_key_sha256"],
            })
    return rows


def verify_baseline_subset(candidate, original, gauges):
    """Check one-to-one held-out key and issue-date agreement with frozen A predictions on B."""
    count = 0
    with gzip.open(candidate, "rt", encoding="utf-8", newline="") as a, (
        gzip.open(original, "rt", encoding="utf-8", newline="")
    ) as b:
        new, fixed = csv.DictReader(a), csv.DictReader(b)
        eda.require(tuple(new.fieldnames) == tuple(fixed.fieldnames) == PREDICTION_COLUMNS,
                    "S4 and the A baseline use different predictor columns.")
        subset = (row for row in fixed if row["gauge_id"] in gauges)
        for left, right in zip(new, subset, strict=True):
            eda.require(all(left[k] == right[k] for k in FIXED_KEYS),
                        "A Population B prediction key differs from the fixed A-fit subset.")
            count += 1
    return count


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "prediction_file", "population_gauges",
                                        "prediction_keys", "fit_counts", "matched_observed_counts",
                                        "spatial_training_gauges", "spatial_semi_arid_training_gauges",
                                        "zero_semi_arid_training_folds", "raw_negative_counts", "runtime", "scope")}


def run(root, project):
    import numpy as np

    start = perf_counter()
    baseline_spec, source, pins, approved, inventory, statics = frozen_inputs(root, project)
    spec, frozen = verified_sensitivity_freeze(root, project, pins)
    outputs = root / project["paths"]["outputs"]
    baseline, fixed, fixed_folds = verified_fit(root, outputs)
    eda.require(baseline["input_pins"] == pins, "The S4 and baseline inputs differ.")
    width, mask = baseline_spec["history_days"], spec["S4"]["mask"]
    table_dir = outputs / "tables" / TABLES
    path = table_dir / "report.json"
    destination = outputs / "predictions" / VERSION / "held_out_predictions.csv.gz"
    provenance = {name: file_digest(root / name) for name in (
        "notebooks/colab_stage_04_s4_fit.py", "notebooks/colab_stage_04_s2_fit.py", "src/models/sensitivity_ridge.py",
    )}
    signature = {
        "task": "04.7", "experiment": "S4", "stage": "fit", "sensitivity_freeze_sha256": SENSITIVITY_FREEZE_SHA,
        "baseline_fit_sha256": FIT_SHA, "baseline_prediction_sha256": baseline["prediction_sha256"],
        "fit_population": "B", "mask": mask, "provenance": provenance,
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items())
                    and report["prediction_sha256"] == file_digest(destination), "S4 fit receipt differs from this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(table_dir / name) == info["sha256"], f"S4 fit table changed: {name}.")
        return preview(report)

    first, last = map(date.fromisoformat, json.loads((root / CONTRACT_PATH).read_bytes())["period"])
    folds, gauges = population_folds(approved, eda.read_csv(frozen / "role_windows.csv"), mask, first, width,
                                     spec["populations"]["B"]["gauges"])
    eda.require(folds.keys() == index_unique(fixed_folds, ("design", "fold")).keys(),
                "Population B does not retain all frozen design and fold identifiers.")
    statics = {gauge: values for gauge, values in statics.items() if gauge in gauges}
    semi_arid = sorted({row["gauge_id"] for row in approved if row["gauge_id"] in gauges and row["stratum"] == "semi_arid"})
    eda.require(len(semi_arid) == 1, "The frozen Population B semi-arid inventory changed.")
    audits = index_unique(eda.read_csv(frozen / "fold_mask_audit.csv"), ("mask", "design", "fold", "role"))
    support = fold_support(folds, audits, mask)
    semi_arid_support = {(row["design"], row["fold"]): row["B_semi_arid_gauges_with_available_labels"]
                         for row in support if row["role"] == "train"}
    recipe = feature_recipe(width)
    eda.require([row["feature"] for row in inventory] == [f.name for f in recipe],
                "S4 feature order differs from the frozen 90-day inventory.")
    arms = {arm: baseline_spec["arms"][arm] for arm in RIDGE_ARMS}
    training = baseline_spec["training"]
    floor = training["prediction_floor_mm_day"]
    tables = {name: [] for name in TABLE_NAMES}
    with TemporaryDirectory(prefix="hydroshift_s4_") as tmp:
        data = Path(tmp) / source.name
        shutil.copyfile(source, data)
        eda.require(file_digest(data) == pins[str(source.relative_to(root))]["sha256"],
                    "The temporary S4 development table failed its checksum.")
        histories = sensitivity_ridge.select_weather(eda.read_csv(data), statics, first, last, arms.values())
        matrices = sensitivity_ridge.feature_matrices(histories, statics, first, arms, width)
        del histories
        through_features = perf_counter() - start
        staged = Path(tmp) / destination.name
        with staged.open("wb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as packed, (
            io.TextIOWrapper(packed, encoding="utf-8", newline="")
        ) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(PREDICTION_COLUMNS)
            for key, roles in folds.items():
                audit = {name: audits[mask, *key, name] for name in ("train", "validation")}
                for _, fitted in fit_matched(data, roles, {width: matrices}, {width: recipe}, training, audit):
                    write_fold(writer, key, roles, fitted, inventory, floor, tables)
                    eda.require(tables["fit_folds"][-1]["training_gauges"] == int(audit["train"]["gauges_with_available_labels"]),
                                f"S4 fitted gauge support differs from the frozen training audit for {key}.")
        count = verify_saved_predictions(staged, folds, tables["fit_folds"], floor)
        eda.require(verify_baseline_subset(staged, fixed, gauges) == count,
                    "The S4 and fixed Population A predictions on B have different row counts.")
        digest = file_digest(staged)
        if not destination.exists():
            write_atomic(destination, staged.read_bytes())
        eda.require(file_digest(destination) == digest, "Saved S4 prediction bytes differ from the verified fit.")

    observed_counts = Counter()
    for row in support:
        if row["role"] == "validation":
            observed_counts[row["design"]] += row["B_available_labels"]
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)),
        "prediction_file": str(destination.relative_to(root)), "prediction_sha256": digest, "prediction_keys": count,
        "fit_counts": {"Ridge": len(folds) * len(RIDGE_ARMS), "weighted_regional_medians": len(folds)},
        "history_days": width, "feature_count": len(recipe), "precipitation_columns": arms,
        "population_gauges": len(gauges), "population_gauge_ids": sorted(gauges), "semi_arid_gauge_ids": semi_arid,
        "matched_observed_counts": dict(observed_counts),
        "spatial_training_gauges": {r["fold"]: r["B_gauges_with_available_labels"]
                                    for r in support if (r["design"], r["role"]) == ("spatial", "train")},
        "spatial_semi_arid_training_gauges": {fold: n for (design, fold), n in semi_arid_support.items() if design == "spatial"},
        "zero_semi_arid_training_folds": [f"{design}/{fold}" for (design, fold), n in semi_arid_support.items() if n == 0],
        "raw_negative_counts": {arm: sum(r["negative_count"] for r in tables["negative_predictions"] if r["arm"] == arm)
                                for arm in RIDGE_ARMS},
        "runtime": {"total_seconds": round(perf_counter() - start, 3), "through_feature_seconds": round(through_features, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                    "python": platform.python_version(), "numpy": np.__version__},
        "scope": {"validation_target_values_joined": 0, "protected_outcome_files_opened": 0,
                  "external_data_downloads": 0, "evaluation_thresholds_computed": 0, "evaluation_scoring_runs": 0},
    }
    save_bundle(table_dir, {**tables, "fold_support": support}, report)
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
