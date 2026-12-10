"""Fit or replay one authorized Stage 06 continuation fold on the pinned CUDA backend."""

import argparse
import fcntl
import gzip
import json
import resource
from datetime import date, datetime, timezone
from hashlib import sha256
from math import fsum, isfinite
from pathlib import Path
from tempfile import gettempdir
from time import perf_counter

from colab_stage_06_lstm_gpu import ROOT

import numpy as np
import torch

from colab_stage_04_baseline_fit import keys_digest
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, csv_payload, file_digest
from colab_stage_05_xgboost_fit import fold_inputs, load_frozen, read_json, write_json
from colab_stage_06_lstm_s1 import Fit, Role, predict, save_once
from colab_stage_06_lstm_validate import verify_cuda
from src.data import development_profile as eda
from src.evaluation.lstm_selection import epoch_selection
from src.features import regional_lstm_weather as weather
from src.models.development_xgboost import weighted_training
from stage_06_lstm_continuation import ARMS, PARTITIONS, schedule, started_attempts, verify_fold, verify_s1
from stage_06_lstm_startup import CONFIG, FOLD, PREDICTION_FIELDS, TABLES, VERSION, verify

TEST_RECEIPT = "colab_20261209T214603925220Z.json"
TEST_SHA256 = "2349fa99a841a42208c0b458b94f58e1b5adb5f80b58a164260d13e96454f286"


def json_bytes(record):
    return (json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def check_runtime(root, fold, mode):
    test_path = root / TABLES / "validation" / TEST_RECEIPT
    eda.require(file_digest(test_path) == TEST_SHA256, "The accepted Colab test receipt changed.")
    test = read_json(test_path)
    eda.require(test["status"] == "passed" and test["cuda"]["status"] == "passed"
                and test["test_summary"] == {"run": 167, "passed": 167, "failures": 0,
                                             "expected_failures": 0, "skips": []}
                and file_digest(root / test["log"]["path"]) == test["log"]["sha256"],
                "The Colab validation log or test result changed.")
    current = verify_cuda(root)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    receipt = root / TABLES / "validation" / f"{fold}_{mode}_{stamp}.json"
    write_json(receipt, {"fold": fold, "mode": mode, "cuda": current,
                         "colab_test_receipt_sha256": TEST_SHA256})
    if current["status"] != "passed":
        raise RuntimeError(f"{current['reason']} See {receipt.relative_to(root)}.")
    return receipt


def prepare(root, project, spec, key, item):
    stage05, directory, freeze, baseline, source, outer, _, statics, _ = load_frozen(root, project)
    eda.require(tuple(spec["arms"].values()) == eda.RAIN and tuple(spec["shared_weather"]) == eda.WEATHER
                and tuple(spec["static_columns"]) == eda.STATICS
                and spec["training_flags"] == baseline["training"]["target_quality"]
                and spec["history_days"] == stage05["history_days"] == weather.HISTORY,
                "Stage 06 feature or training roles differ from the frozen protocol.")
    plan, labels = fold_inputs(key, outer[key], directory, source, spec["training_flags"], stage05)
    first, last = map(date.fromisoformat, read_json(root / CONTRACT_PATH)["period"])
    daily = weather.read_weather(eda.read_csv(source), statics, first, last)
    roles, role_inventory = {}, {}
    phases = ("outer",) if item["unsupported"] else (*PARTITIONS, "outer")
    for phase in phases:
        _, _, train, validation = plan[phase]
        train_index = daily.index(train)
        targets, weights, _, counts = weighted_training(train, labels)
        norm = weather.training_normalizer(daily, train_index)
        roles[phase] = Role(train, validation, train_index, daily.index(validation),
                            targets.astype(np.float32)[:, None], weights.astype(np.float32)[:, None], norm, counts)
        role_inventory[phase] = {"train_keys": len(train), "train_key_sha256": keys_digest(train),
                                 "validation_keys": len(validation), "validation_key_sha256": keys_digest(validation),
                                 "training_gauge_counts": counts,
                                 "normalization": {name: values.tolist() for name, values in norm.items()}}
    outer_role = roles["outer"]
    size = spec["batch_size"]
    left, right = [daily.batches(outer_role.train[:size], arm, outer_role.normalization) for arm in ARMS]
    eda.require(left[0].shape == right[0].shape == (size, 90, 5)
                and left[1].shape == right[1].shape == (size, 2) and outer_role.targets[:size].shape == (size, 1)
                and all(x.dtype == np.float32 and np.isfinite(x).all() for batch in (left, right) for x in batch)
                and np.array_equal(left[0][:, :, 1:], right[0][:, :, 1:]) and np.array_equal(left[1], right[1]),
                "Paired weather, terrain or target tensor verification failed.")
    digests = {name: sha256(values.astype("<f4", copy=False).tobytes()).hexdigest() for name, values in (
        ("shared_weather", daily.weather[:, :, 2:]), ("shared_terrain", daily.terrain),
        ("E3_rain", daily.weather[:, :, 0]), ("E4_rain", daily.weather[:, :, 1]))}
    inventory = {"design": key[0], "fold": key[1], "roles": role_inventory, "unsupported_inner": item["unsupported"],
                 "gauges": list(daily.gauges), "days_per_gauge": daily.weather.shape[1],
                 "weather_storage_bytes": daily.weather.nbytes, "terrain_storage_bytes": daily.terrain.nbytes,
                 "physical_float32_sha256": digests, "paired_common_channels_and_statics_identical": True,
                 "weather_columns": spec["shared_weather"], "weather_units_including_arm_rain": spec["weather_units"],
                 "rain_by_arm": spec["arms"], "static_columns": spec["static_columns"], "static_units": spec["static_units"],
                 "source_discharge_depth_units": spec["target_units"], "history_days": spec["history_days"],
                 "tensor_shapes": {"weather": [size, 90, 5], "static": [size, 2], "target": [size, 1]},
                 "frozen_unique_predictor_keys": freeze["features"]["predictor_keys"]}
    return daily, roles, labels, inventory, stage05["inner"]["minimum_validation_days_per_basin"]


def prediction_payload(key, keys, values):
    rows = []
    for (gauge, target), left, right in zip(keys, *values, strict=True):
        raw = float(left), float(right)
        issue = (date.fromisoformat(target) - eda.DAY).isoformat()
        row = (*key, gauge, issue, target, *raw, *(max(0.0, x) for x in raw))
        rows.append(dict(zip(PREDICTION_FIELDS, row, strict=True)))
    return gzip.compress(csv_payload(rows), mtime=0)


def verify_paired_history(fits, roles, selection):
    rows = []
    for phase in roles:
        left, right = (fits[f"{phase}-{arm}"].history for arm in ARMS)
        epochs = selection["epoch"] if phase == "outer" else selection["epochs_evaluated"]
        eda.require(len(left) == len(right) == epochs + 1
                    and left[0]["initial_parameter_sha256"] == right[0]["initial_parameter_sha256"]
                    and all(a["order_sha256"] == b["order_sha256"] for a, b in zip(left[1:], right[1:], strict=True)),
                    "Paired arms differ in initialization, batch order, or epoch count.")
        for arm, history in zip(ARMS, (left, right), strict=True):
            rows.extend({"phase": phase, "arm": arm, **row} for row in history[1:])
    return rows


def benchmark(start, preparation, elapsed_prediction, training, fits, existing, prediction):
    batches = sum(row["batches"] for row in training)
    seconds = fsum(row["training_seconds"] for row in training)
    return {"sequence_preparation_seconds": preparation, "training_seconds": seconds,
            "epoch_training_mean_seconds": seconds / len(training), "training_batches": batches,
            "training_batches_per_second": batches / seconds,
            "validation_seconds": fsum(row["validation_seconds"] for row in training),
            "prediction_seconds": elapsed_prediction,
            "completed_epoch_compute_seconds": fsum(row["epoch_compute_seconds"] for row in training),
            "previously_committed_epochs": sum(existing.values()), "reopened_slots": existing,
            "fit_process_wall_seconds": perf_counter() - start,
            "host_peak_RSS_bytes": max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                                      *(row["host_peak_RSS_bytes"] for row in training)),
            "gpu_peak_allocated_bytes": max(torch.cuda.max_memory_allocated(),
                                           *(row["gpu_peak_allocated_bytes"] for row in training)),
            "gpu_peak_reserved_bytes": max(torch.cuda.max_memory_reserved(),
                                          *(row["gpu_peak_reserved_bytes"] for row in training)),
            "checkpoint_bytes": sum(row["checkpoint_bytes"] for fit in fits.values() for row in fit.history),
            "prediction_bytes": prediction.stat().st_size}


def run(root, fold, replay):
    import yaml

    start = perf_counter()
    accepted, _ = verify_s1(root)
    eda.require(verify(root) == read_json(root / TABLES / "startup.json"), "The frozen startup evidence changed.")
    scheduled = schedule(root)
    keys = [key for key in scheduled if key[1] == fold and key != FOLD]
    eda.require(len(keys) == 1, f"Only the 18 continuation folds are authorized here: {fold}.")
    key = keys[0]
    item = scheduled[key]
    project = yaml.safe_load((root / PROJECT_CONFIG).read_bytes())
    spec = read_json(root / CONFIG)
    outputs = root / project["paths"]["outputs"]
    destination = outputs / "tables" / VERSION / fold
    storage = outputs / "logs" / VERSION / fold
    prediction = outputs / "predictions" / VERSION / fold / "held_out_predictions.csv.gz"
    report_path = destination / "fit_report.json"
    replay_path = destination / "replay.json"
    runtime = check_runtime(root, fold, "replay" if replay else "fit")
    started, counts = started_attempts(outputs, scheduled)
    failures = [str(path.relative_to(root)) for path in started.values() if path.exists()]
    eda.require(not failures, f"Recorded scientific fit failures require review: {failures}.")
    if report_path.exists() and (not replay or replay_path.exists()):
        result = verify_fold(root, outputs, key, item, require_replay=replay_path.exists() or replay)
        return {"status": "verified_existing", "fold": fold, "fold_audit": result, "remaining_attempts_started": counts}
    eda.require(not replay or report_path.exists(), f"Complete and verify the {fold} fit receipt before replay.")
    torch.cuda.reset_peak_memory_stats()
    identity = {**accepted["identity"], "continuation_runner_sha256": file_digest(Path(__file__).resolve()),
                "colab_test_receipt_sha256": TEST_SHA256}
    prepare_start = perf_counter()
    daily, roles, labels, inventory, minimum = prepare(root, project, spec, key, item)
    preparation = perf_counter() - prepare_start
    expected = set(item["slots"])
    eda.require(expected == {f"{phase}-{arm}" for phase in roles for arm in ARMS}, "Prepared fit slots changed.")
    existing = {}

    def open_fit(phase, arm, refit_epochs=None):
        slot = f"{phase}-{arm}"
        binding = {"phase": phase, "arm": arm, "fold": fold, "refit_epochs": refit_epochs,
                   "identity": identity, "role": inventory["roles"][phase]}
        fit = Fit(storage / slot, roles[phase], arm, spec, binding, replay)
        if (fold, slot) in started:
            existing[slot] = fit.history[-1]["epoch"]
        return fit

    fits = {f"{phase}-{arm}": open_fit(phase, arm) for phase in PARTITIONS if phase in roles for arm in ARMS}
    curve = []
    selection = epoch_selection(curve, spec, item["unsupported"])
    while selection is None:
        epoch = len(curve) + 1
        scores = {name: fit.advance(epoch, daily, labels, minimum)["validation_MAE_mm_day"] for name, fit in fits.items()}
        eda.require(len(scores) == 4 and all(isfinite(value) and value >= 0 for value in scores.values()),
                    "The shared epoch requires four finite paired inner MAEs.")
        mean = fsum(scores.values()) / 4
        curve.append({"epoch": epoch, **scores, "shared_MAE_mm_day": mean})
        selection = epoch_selection(curve, spec, item["unsupported"])
        if not replay:
            print(f"{fold} epoch {epoch:02} shared inner MAE {mean:.6f} mm/day", flush=True)
    if replay:
        eda.require(read_json(destination / "selection.json") == selection, "Replay epoch selection changed.")
    else:
        save_once(destination / "selection.json", json_bytes(selection))
    for arm in ARMS:
        fit = fits[f"outer-{arm}"] = open_fit("outer", arm, selection["epoch"])
        for epoch in range(1, selection["epoch"] + 1):
            fit.advance(epoch, daily)
    training = verify_paired_history(fits, roles, selection)
    outer = roles["outer"]
    prediction_start = perf_counter()
    raw = [predict(fits[f"outer-{arm}"].model, daily, outer.validation, arm, outer.normalization, spec["batch_size"])
           for arm in ARMS]
    elapsed_prediction = perf_counter() - prediction_start
    payload = prediction_payload(key, outer.validation_keys, raw)
    prediction_sha = sha256(payload).hexdigest()
    if replay:
        original = verify_fold(root, outputs, key, item, require_replay=False)
        eda.require(original["selection"] == selection and read_json(report_path)["identity"] == identity
                    and original["prediction"]["sha256"] == prediction_sha,
                    f"Fresh-process predictions differ on fold {fold}.")
        checks = {name: {"reopened_epoch": fit.history[-1]["epoch"],
                        "checkpoint_sha256": fit.history[-1]["checkpoint_sha256"]} for name, fit in fits.items()}
        receipt = {"status": "passed", "new_fit_attempts": 0, "verified_fit_slots": checks,
                   "prediction_sha256": prediction_sha, "fit_report_sha256": file_digest(report_path),
                   "cuda_receipt": str(runtime.relative_to(root)), "cuda_receipt_sha256": file_digest(runtime)}
        save_once(replay_path, json_bytes(receipt))
        return {"fold": fold, **receipt}
    save_once(prediction, payload)
    eda.require(file_digest(prediction) == prediction_sha, f"Saved predictions differ on {fold}.")
    tables = {"epoch_curves.csv": csv_payload(training), "selection.json": json_bytes(selection),
              "sequence_inventory.json": json_bytes(inventory)}
    if curve:
        tables["shared_validation_curve.csv"] = csv_payload(curve)
    for name, payload in tables.items():
        save_once(destination / name, payload)
    ledger = {name: {"attempts_started": 1, "status": "completed", "epochs": fit.history[-1]["epoch"],
                     "started_sha256": file_digest(fit.directory / "started.json"), "checkpoints": fit.history}
              for name, fit in fits.items()}
    started_after, counts_after = started_attempts(outputs, scheduled)
    eda.require(set(started_after) == set(started) | {(fold, slot) for slot in expected},
                "Fit attempt ledger changed outside the authorized fold.")
    report = {"status": "passed", "design": key[0], "fold": fold, "identity": identity, "selection": selection,
              "parameter_count": spec["parameters"], "fit_attempts_started": len(ledger), "ledger": ledger,
              "cumulative_continuation_attempts": counts_after,
              "cuda_receipt": str(runtime.relative_to(root)), "cuda_receipt_sha256": file_digest(runtime),
              "predictions": {"path": str(prediction.relative_to(root)), "sha256": prediction_sha,
                              "keys": len(outer.validation_keys), "key_sha256": keys_digest(outer.validation_keys)},
              "benchmarks": benchmark(start, preparation, elapsed_prediction, training, fits, existing, prediction),
              "tables": {name: file_digest(destination / name) for name in tables},
              "scope": {"protected_outcome_files_opened": 0, "outer_validation_outcomes_joined": 0,
                        "external_data_downloads": 0}}
    save_once(report_path, json_bytes(report))
    result = verify_fold(root, outputs, key, item, require_replay=False)
    return {"status": "passed", "fold": fold, "fold_audit": result, "remaining_attempts_started": counts_after}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fold", required=True)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    lock = Path(gettempdir()) / f"hydroshift_stage06_{sha256(str(ROOT).encode()).hexdigest()[:12]}.lock"
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(run(ROOT, args.fold, args.replay), indent=2), flush=True)
