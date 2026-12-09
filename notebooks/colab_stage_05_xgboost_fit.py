"""Train the approved development XGBoost arms and benchmark S1 before continuing."""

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
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import frozen_inputs, group_roles, keys_digest
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, write_atomic
from colab_stage_05_xgboost_freeze import CONFIG, audit_inner, audit_outer_keys, checked_file
from src.data import development_profile as eda
from src.evaluation import baseline_splits, xgboost_splits
from src.models import development_baselines as baseline
from src.models import development_xgboost as model

FREEZE_SHA = "fd088783c800a0a7cc4e43b46a57dd7bcf962e2c3510396a7cc7c6f70b63a2ff"
ARMS = {"E1": "B1", "E2": "B2"}
COLS = ("design", "fold", "gauge_id", "issue_date_label", "target_date_label",
        "E1_raw_mm_day", "E2_raw_mm_day", "E1_mm_day", "E2_mm_day")
GIB = 1024 ** 3


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, payload):
    write_atomic(path, (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n").encode())


def load_frozen(root, project):
    spec = read_json(root / CONFIG)
    directory = root / project["paths"]["splits"] / spec["version"]
    checked_file(root, str((directory / "report.json").relative_to(root)), FREEZE_SHA)
    freeze = read_json(directory / "report.json")
    eda.require(freeze["status"] == "passed" and not any(freeze["scope"].values()),
                "The Stage 05 freeze must pass in the approval scope.")
    for relative, digest in freeze["provenance"].items():
        checked_file(root, relative, digest)
    for name, info in freeze["tables"].items():
        checked_file(root, str((directory / name).relative_to(root)), info["sha256"])
    baseline_spec, source, pins, roles, inventory, statics = frozen_inputs(root, project)
    eda.require(pins == freeze["input_pins"], "Stage 05 source pins differ from the baseline.")
    outer = group_roles(roles)
    schedule = baseline_splits.index_unique(eda.read_csv(directory / "fit_schedule.csv"), ("design", "fold"))
    counts = {name: sum(int(row[f"scheduled_{name}_fits"]) for row in schedule.values()) for name in ("inner", "outer")}
    counts["total"] = sum(counts.values())
    eda.require(outer.keys() == schedule.keys() and counts == freeze["scheduled_fits"]
                and all(count <= spec["fit_ceiling"][name] for name, count in counts.items()),
                "Unexpected entries or counts in the frozen fit schedule.")
    return spec, directory, freeze, baseline_spec, source, outer, inventory, statics, schedule


def build_features(source, statics, period, arms, inventory, expected):
    first, last = map(date.fromisoformat, period)
    histories = baseline.weather_histories(eda.read_csv(source), statics, first, last)
    features = baseline.construct_features(histories, statics, first, arms, inventory)
    shared = [i for i, col in enumerate(inventory) if col["B1_source"] == col["B2_source"]]
    digests = {label: sha256() for label in ("E1", "E2", "shared_columns")}
    for gauge, features_at_gauge in sorted(features.items()):
        matrices = features_at_gauge.matrices
        for label, matrix in (("E1", matrices["B1"]), ("E2", matrices["B2"]),
                              ("shared_columns", matrices["B1"][:, shared])):
            digests[label].update(gauge.encode("ascii"))
            digests[label].update(matrix.astype("<f8", copy=False).tobytes(order="C"))
    eda.require({name: digest.hexdigest() for name, digest in digests.items()} == expected["matrix_sha256"],
                "Physical predictor matrices differ from the split audit.")
    return features


def feature_rows(features, roles, eligible, arm, count, width):
    import numpy as np

    allowed = set(eligible)
    data = np.empty((count, width), dtype=np.float32)
    order = []
    for role in roles:
        keys = baseline.role_keys([role])
        if not keys:
            continue
        mask = [key in allowed for key in keys]
        start = len(order)
        order.extend(key for key, keep in zip(keys, mask, strict=True) if keep)
        data[start:len(order)] = features[role["gauge_id"]].interval(role, ARMS[arm])[mask]
    eda.require(order == sorted(eligible) == eligible and len(order) == count and np.isfinite(data).all(),
                "Feature row order, counts or finiteness differ from the frozen keys.")
    return data


def fold_inputs(key, outer, directory, source, flags, spec):
    outer_train, outer_holdout = (baseline.role_keys(outer[name]) for name in ("train", "validation"))
    train_set, holdout_set = set(outer_train), set(outer_holdout)
    eda.require(train_set.isdisjoint(holdout_set), "Outer held-out predictors overlap the training role.")
    observations = baseline.training_observations(eda.read_csv(source), train_set, flags)
    eda.require(observations.keys().isdisjoint(holdout_set), "Outer holdout target exposure detected.")
    fitted = [case for case in outer_train if case in observations]
    outer_audit = baseline_splits.index_unique(eda.read_csv(directory / "outer_key_audit.csv"), ("design", "fold"))
    audit_outer_keys(outer_train, fitted, outer_holdout, outer_audit[key])
    parts = {(inner, role): [] for inner in ("I1", "I2") for role in ("train", "validation")}
    for row in eda.read_csv(directory / "inner_roles.csv"):
        if (row["design"], row["fold"]) == key:
            parts[row["inner"], row["role"]].append(row)
    checks = baseline_splits.index_unique(eda.read_csv(directory / "inner_partition_support.csv"),
                                          ("design", "fold", "inner"))
    plan = {"outer": (outer["train"], outer["validation"], fitted, outer_holdout)}
    minimum = spec["inner"]["minimum_validation_days_per_basin"]
    for inner in ("I1", "I2"):
        roles = {role: parts[inner, role] for role in ("train", "validation")}
        keys = xgboost_splits.verify_partition(roles, outer["train"], outer["validation"], set(), spec["history_days"])
        audit, _ = audit_inner(key, inner, roles, keys, observations, minimum)
        eda.require(all(str(value) == checks[*key, inner][name] for name, value in audit.items()),
                    f"Frozen inner support differs for {key[1]} {inner}.")
        plan[inner] = (*roles.values(), *xgboost_splits.partition_support(keys, observations, minimum)[:2])
    return plan, observations


def slot_layout(spec, schedule):
    slots = {}
    if schedule["configuration_method"] == "nested_mae":
        for inner in ("I1", "I2"):
            for arm in spec["arms"]:
                for depth in spec["depths"]:
                    slots[f"{inner}-{arm}-depth{depth}"] = (inner, arm, depth)
    else:
        eda.require(schedule["configuration_method"] == "fallback", "Unknown fit selection method.")
    eda.require(len(slots) == int(schedule["scheduled_inner_fits"]), "Inner fit ceiling mismatch.")
    slots.update({f"outer-{arm}": ("outer", arm, None) for arm in spec["arms"]})
    eda.require(len(spec["arms"]) == int(schedule["scheduled_outer_fits"]), "Outer fit ceiling mismatch.")
    return slots


def read_attempt(path, inputs):
    receipt = path / "report.json"
    if not receipt.is_file():
        raise RuntimeError(f"Fit attempt {path.name} is reserved without a completed receipt. Review is required.")
    attempt = read_json(receipt)
    eda.require(attempt["inputs"] == inputs, f"Attempt provenance differs for {path.name}.")
    if attempt["status"] != "passed":
        raise RuntimeError(f"Fit attempt {path.name} failed and consumed its slot: {attempt['error']}.")
    if attempt["inner"] == "outer":
        eda.require(file_digest(path / "raw.npy") == attempt["raw_sha256"], f"Corrupt outer prediction at {path.name}.")
    return attempt


def fit_attempt(path, inputs, inner, arm, depth, rounds, spec, plan, observations, features, names, xgb):
    import numpy as np

    if path.exists():
        attempt = read_attempt(path, inputs)
        eda.require((attempt["inner"], attempt["arm"], attempt["max_depth"], attempt["rounds"]) ==
                    (inner, arm, depth, max(rounds)), f"Configuration differs on resume: {path.name}.")
        return attempt

    train_roles, prediction_roles, train_keys, prediction_keys = plan[inner]
    targets, weights, base, counts = model.weighted_training(train_keys, observations)
    params = {**spec["booster"], "max_depth": depth, "base_score": base, "validate_parameters": True}
    threads = params["nthread"]
    train_array = feature_rows(features, train_roles, train_keys, arm, len(train_keys), len(names))
    prediction_array = feature_rows(features, prediction_roles, prediction_keys, arm, len(prediction_keys), len(names))
    training = xgb.DMatrix(train_array, label=targets, weight=weights, feature_names=names, nthread=threads)
    holdout = xgb.DMatrix(prediction_array, feature_names=names, nthread=threads)
    eda.require(np.array_equal(training.get_weight(), weights.astype(np.float32))
                and np.array_equal(training.get_label(), targets.astype(np.float32))
                and holdout.get_label().size == 0 and training.feature_names == holdout.feature_names == names,
                "XGBoost training weights, labels or prediction-only matrix failed verification.")
    path.mkdir(parents=False, exist_ok=False)
    details = {
        "inputs": inputs, "inner": inner, "arm": arm, "max_depth": depth, "rounds": max(rounds),
        "training_key_sha256": keys_digest(train_keys), "training_rows": len(train_keys),
        "prediction_key_sha256": keys_digest(prediction_keys), "prediction_rows": len(prediction_keys),
        "training_gauge_counts": counts, "weight_sha256_float32": sha256(training.get_weight().astype("<f4").tobytes()).hexdigest(),
        "training_target_sha256_float32": sha256(training.get_label().astype("<f4").tobytes()).hexdigest(),
        "weight_mean": float(weights.mean()), "weighted_base_prediction_mm_day": base,
        "array_bytes": train_array.nbytes + prediction_array.nbytes, "requested_parameters": params,
    }
    write_json(path / "started.json", details)
    try:
        started = perf_counter()
        booster = xgb.train(params, training, num_boost_round=max(rounds))
        details["fit_seconds"] = perf_counter() - started
        details["actual_booster_config"] = model.verify_booster(booster, names, params, max(rounds))
        details["prediction_seconds"] = {}
        if inner != "outer":
            details["mae_mm_day"] = {}
        for checkpoint in rounds:
            started = perf_counter()
            raw = model.prediction_array(booster.predict(holdout, iteration_range=(0, checkpoint)), len(prediction_keys))
            details["prediction_seconds"][str(checkpoint)] = perf_counter() - started
            if inner != "outer":
                details["mae_mm_day"][str(checkpoint)] = model.equal_basin_mae(
                    prediction_keys, observations, raw, spec["inner"]["minimum_validation_days_per_basin"],
                )
        if inner == "outer":
            payload = io.BytesIO()
            np.save(payload, raw, allow_pickle=False)
            write_atomic(path / "raw.npy", payload.getvalue())
            details["raw_sha256"] = file_digest(path / "raw.npy")
        write_json(path / "report.json", {**details, "status": "passed"})
    except BaseException as error:
        write_json(path / "report.json", {**details, "status": "failed", "error": f"{type(error).__name__}: {error}"})
        raise
    return read_attempt(path, inputs)


def raw_predictions(attempts, count):
    import numpy as np

    return {arm: model.prediction_array(np.load(attempts / f"outer-{arm}" / "raw.npy", allow_pickle=False), count)
            for arm in ARMS}


def prediction_row(key, pair, left, right):
    gauge, target = pair
    issue = (date.fromisoformat(target) - eda.DAY).isoformat()
    return (*key, gauge, issue, target, float(left), float(right), max(0.0, float(left)), max(0.0, float(right)))


def prediction_receipt(key, keys, attempts, path, save=False):
    eda.require(keys and keys == sorted(keys) and len(keys) == len(set(keys)),
                "Expected unique held-out predictor keys in canonical order.")
    raw = raw_predictions(attempts, len(keys))
    if save and not path.exists():
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(COLS)
        for values in zip(keys, raw["E1"], raw["E2"], strict=True):
            writer.writerow(prediction_row(key, *values))
        write_atomic(path, gzip.compress(stream.getvalue().encode(), mtime=0))
    with gzip.open(path, "rt", newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        eda.require(tuple(next(reader)) == COLS, "Prediction artifact schema differs from the frozen arms.")
        for row, pair, a, b in zip(reader, keys, raw["E1"], raw["E2"], strict=True):
            expected = prediction_row(key, pair, a, b)
            eda.require(tuple(row[:5]) == expected[:5] and tuple(map(float, row[5:])) == expected[5:],
                        f"Held-out receipt values or key differ for {pair}.")
    negative = {}
    for arm, array in raw.items():
        magnitudes = -array[array < 0.0]
        negative[arm] = {"count": len(magnitudes), "sum_mm_day": float(magnitudes.sum()),
                         "max_mm_day": float(magnitudes.max(initial=0.0))}
    return {"sha256": file_digest(path), "rows": len(keys), "key_sha256": keys_digest(keys),
            "bytes": path.stat().st_size, "raw_negative": negative}


def attempt_reports(attempts, slots, inputs):
    eda.require({path.name for path in attempts.iterdir()} == slots.keys(), "Fit attempts differ from the frozen slots.")
    receipts = {slot: read_attempt(attempts / slot, inputs) for slot in slots}
    for slot, attempt in receipts.items():
        inner, arm, depth = slots[slot]
        eda.require(attempt["inner"] == inner and attempt["arm"] == arm
                    and (depth is None or attempt["max_depth"] == depth), f"Incorrect fit receipt for {slot}.")
    return receipts


def resources(destination):
    meminfo = Path("/proc/meminfo")
    mem = {row.split(":", 1)[0]: int(row.split()[1]) * 1024 for row in meminfo.read_text().splitlines()
           if row.startswith(("MemTotal:", "MemAvailable:"))} if meminfo.is_file() else {}
    return {"logical_cpus": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
            "memory_total_bytes": mem.get("MemTotal"), "memory_available_bytes": mem.get("MemAvailable"),
            "working_disk_free_bytes": shutil.disk_usage(gettempdir()).free,
            "drive_free_bytes": shutil.disk_usage(destination).free}


def fit_environment(xgb, np, yaml, spec, destination):
    minimum = resources(destination)
    eda.require(platform.system() == "Linux" and minimum["logical_cpus"] >= spec["booster"]["nthread"]
                and minimum["memory_available_bytes"] is not None and minimum["memory_available_bytes"] >= 2 * GIB
                and minimum["working_disk_free_bytes"] >= GIB,
                "The Colab runtime is below the approved CPU, memory or working disk envelope.")
    eda.require(int(xgb.__version__.split(".", 1)[0]) >= 2, "XGBoost 2.0 or newer is required for explicit CPU control.")
    cpuinfo = Path("/proc/cpuinfo").read_text()
    cpu_model = next((line.split(":", 1)[1].strip() for line in cpuinfo.splitlines() if line.startswith("model name")), None)
    environment = {"platform": platform.platform(), "architecture": platform.machine(), "cpu_model": cpu_model,
                   "python": platform.python_version(), "numpy": np.__version__, "yaml": yaml.__version__,
                   "xgboost": xgb.__version__, "device": "cpu", "threads": spec["booster"]["nthread"]}
    return environment, minimum


def paths_for_fold(root, project, version, fold):
    out = root / project["paths"]["outputs"]
    return (out / "logs" / version / fold, out / "predictions" / version / fold / "held_out_predictions.csv.gz",
            out / "tables" / version / fold / "report.json")


def verify_fold(root, key, holdout_keys, slots, locations, inputs, spec):
    attempts, prediction_path, report_path = locations
    report = read_json(report_path)
    eda.require(report["design"] == key[0] and report["fold"] == key[1] and report["inputs"] == inputs,
                "Completed fold provenance differs from the active run.")
    receipts = attempt_reports(attempts, slots, inputs)
    hashes = {slot: file_digest(attempts / slot / "report.json") for slot in receipts}
    eda.require(report["fit_receipt_sha256"] == hashes, "Completed fit receipt hashes differ.")
    inner = [attempt for attempt in receipts.values() if attempt["inner"] != "outer"]
    selection = model.select_configuration(inner, spec, not inner)
    eda.require(selection == report["selection"], "Saved checkpoint scores produce a different selection.")
    summaries = [receipts[f"outer-{arm}"] for arm in ARMS]
    freeze_prediction = report["predictions"]
    eda.require(all(row["max_depth"] == selection["max_depth"] and row["rounds"] == selection["rounds"]
                    and row["prediction_key_sha256"] == freeze_prediction["key_sha256"] for row in summaries)
                and len({row["training_key_sha256"] for row in summaries}) == 1
                and len({row["training_target_sha256_float32"] for row in summaries}) == 1
                and len({row["weight_sha256_float32"] for row in summaries}) == 1,
                "Outer refits do not have matched targets, weights or keys.")
    artifact = prediction_receipt(key, holdout_keys, attempts, prediction_path)
    eda.require({"file": str(prediction_path.relative_to(root)), **artifact} == freeze_prediction,
                "Saved paired predictions differ from their fold receipt.")
    return report


def run_fold(root, key, slots, locations, inputs, spec, plan, observations, features, names, xgb, start, available):
    attempts, prediction_path, report_path = locations
    attempts.mkdir(parents=True, exist_ok=True)
    prior = {path.name for path in attempts.iterdir()}
    eda.require(prior <= slots.keys(), "Unrecognized attempted fit outside the frozen ceiling.")
    for slot in prior:
        read_attempt(attempts / slot, inputs)
    inner_receipts = []
    for slot, (inner, arm, depth) in slots.items():
        if inner != "outer":
            inner_receipts.append(fit_attempt(attempts / slot, inputs, inner, arm, depth, spec["round_checkpoints"],
                                              spec, plan, observations, features, names, xgb))
    selection = model.select_configuration(inner_receipts, spec, not inner_receipts)
    for arm in ARMS:
        fit_attempt(attempts / f"outer-{arm}", inputs, "outer", arm, selection["max_depth"], [selection["rounds"]],
                    spec, plan, observations, features, names, xgb)
    receipts = attempt_reports(attempts, slots, inputs)
    holdout_keys = plan["outer"][3]
    predictions = prediction_receipt(key, holdout_keys, attempts, prediction_path, save=True)
    hardware_after = resources(root)
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    attempt_files = [file for file in attempts.glob("*/*") if file.is_file()]
    persistent = predictions["bytes"] + sum(file.stat().st_size for file in attempt_files)
    fit_seconds = sum(row["fit_seconds"] for row in receipts.values())
    predict_seconds = sum(sum(row["prediction_seconds"].values()) for row in receipts.values())
    benchmark = key[1] == spec["benchmark_outer_fold"]
    # Size from the first fold using the approved slot count and the observed peak RSS.
    projected_storage = persistent * 19
    runtime = {"fit_seconds": fit_seconds, "prediction_seconds": predict_seconds,
               "elapsed_this_process_seconds": perf_counter() - start, "peak_rss_bytes": peak_rss,
               "peak_fit_input_array_bytes": max(row["array_bytes"] for row in receipts.values()),
               "temporary_disk_artifact_bytes": 0, "checkpoint_and_prediction_bytes": persistent}
    resource_check = {"before": available, "after": hardware_after}
    if benchmark:
        projected = {"full_fit_and_prediction_seconds_at_s1_rate": (fit_seconds + predict_seconds) * 266 / len(slots),
                     "full_persistent_bytes_at_s1_rate": projected_storage,
                     "measured_s1_peak_rss_bytes": peak_rss}
        adequate = (hardware_after["memory_available_bytes"] >= 2 * GIB
                    and hardware_after["working_disk_free_bytes"] >= GIB
                    and hardware_after["drive_free_bytes"] >= projected_storage)
        resource_check.update(projected=projected, adequate_for_continuation=adequate)
    report = {"status": "passed", "design": key[0], "fold": key[1], "inputs": inputs, "selection": selection,
              "features": names, "fit_attempts": {"inner": len(inner_receipts), "outer": len(ARMS), "total": len(slots),
                                                   "started_in_this_run": len(slots) - len(prior), "resumed_slots": len(prior),
                                                   "failed": 0, "repeated": 0},
              "fit_receipt_sha256": {slot: file_digest(attempts / slot / "report.json") for slot in slots},
              "predictions": {"file": str(prediction_path.relative_to(root)), **predictions}, "resources": resource_check,
              "runtime": runtime, "scope": {"outer_validation_targets_admitted": 0, "protected_outcome_files_opened": 0,
                                             "external_data_downloads": 0}}
    write_json(report_path, report)
    return verify_fold(root, key, holdout_keys, slots, locations, inputs, spec)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--remaining", action="store_true", help="Continue the frozen schedule after S1 passes.")
    mode.add_argument("--verify-only", action="store_true", help="Replay the S1 receipts without starting any fit.")
    args = parser.parse_args()
    start = perf_counter()
    root = args.project_root.resolve()
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text())
    spec, directory, freeze, baseline_spec, source, outer, inventory, statics, schedule = load_frozen(root, project)
    benchmark = ("spatial", spec["benchmark_outer_fold"])
    todo = (benchmark, *(key for key in outer if key != benchmark)) if args.remaining else (benchmark,)
    provenance = {str(path.relative_to(root)): file_digest(path) for path in (Path(__file__), Path(model.__file__))}
    features = None
    for key in todo:
        locations = paths_for_fold(root, project, spec["version"], key[1])
        report_path = locations[2]
        slots = slot_layout(spec, schedule[key])
        if report_path.exists():
            inputs = read_json(report_path)["inputs"]
            eda.require(inputs["freeze_sha256"] == FREEZE_SHA and inputs["provenance"] == provenance,
                        "Completed fold belongs to different frozen inputs or runner code.")
            report = verify_fold(root, key, baseline.role_keys(outer[key]["validation"]), slots, locations, inputs, spec)
            status = "verified_checkpoint_reused"
        else:
            eda.require(not args.verify_only, "S1 requires a completed checkpoint to replay its receipts.")
            eda.require(not args.remaining or key != benchmark, "Run the S1 benchmark first without --remaining.")
            if features is None:
                import numpy as np
                import xgboost as xgb

                environment, available = fit_environment(xgb, np, yaml, spec, root)
                if args.remaining:
                    benchmark_environment = benchmark_report["inputs"]["environment"]
                    eda.require(all(environment[key] == benchmark_environment[key] for key in ("python", "xgboost", "numpy")),
                                "Colab software differs from the verified S1 benchmark.")
                contract = read_json(root / CONTRACT_PATH)
                features = build_features(source, statics, contract["period"], baseline_spec["arms"], inventory, freeze["features"])
            inputs = {"freeze_sha256": FREEZE_SHA, "provenance": provenance, "environment": environment}
            plan, labels = fold_inputs(key, outer[key], directory, source, baseline_spec["training"]["target_quality"], spec)
            report = run_fold(root, key, slots, locations, inputs, spec, plan, labels, features,
                              [item["feature"] for item in inventory], xgb, start, available)
            status = "fit_and_verified"
        preview = {field: report[field] for field in ("design", "fold", "selection", "fit_attempts", "predictions", "runtime", "resources")}
        print(json.dumps({**preview, "status": status, "environment": report["inputs"]["environment"],
                          "new_fit_attempts": report["fit_attempts"]["started_in_this_run"]
                          if status == "fit_and_verified" else 0, "report": str(report_path.relative_to(root)),
                          "report_sha256": file_digest(report_path)}, indent=2), flush=True)
        if key == benchmark:
            benchmark_report = report
            eda.require(report["resources"]["adequate_for_continuation"], "S1 passed the fit audit but resources are inadequate.")


if __name__ == "__main__":
    main()
