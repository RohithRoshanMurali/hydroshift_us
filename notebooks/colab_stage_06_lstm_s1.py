"""Execute or replay the six authorized regional LSTM fits for S1 only."""

import argparse
import fcntl
import gzip
import io
import json
import random
import resource
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from math import ceil, fsum, isfinite
from pathlib import Path
from tempfile import gettempdir
from time import perf_counter

from colab_stage_06_lstm_gpu import ROOT, environment_identity, pin_runtime

import numpy as np
import torch

from colab_stage_04_baseline_fit import keys_digest
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, csv_payload, file_digest, write_atomic
from colab_stage_05_xgboost_fit import fold_inputs, load_frozen, read_json, write_json
from src.data import development_profile as eda
from src.evaluation import lstm_selection
from src.features import regional_lstm_weather as weather
from src.models.development_lstm import RegionalLSTM, optimizer_for, training_step
from src.models.development_xgboost import equal_basin_mae, weighted_training
from stage_06_lstm_startup import CONFIG, FOLD, PREDICTION_FIELDS, TABLES, VERSION, verify

ARMS = ("E3", "E4")
PARTITIONS = ("I1", "I2")


@dataclass(frozen=True)
class Role:
    train_keys: list
    validation_keys: list
    train: np.ndarray
    validation: np.ndarray
    targets: np.ndarray
    weights: np.ndarray
    normalization: dict
    counts: dict


def prepare(root, project, spec):
    stage05, directory, freeze, baseline, source, outer, _, statics, _ = load_frozen(root, project)
    contract = read_json(root / CONTRACT_PATH)
    manifest = read_json(root / "outputs/tables/stage_03_static_integration_manifest_v1.json")
    approved = manifest["comparison_input_schema"]
    eda.require(tuple(spec["arms"].values()) == eda.RAIN and tuple(spec["shared_weather"]) == eda.WEATHER
                and tuple(spec["static_columns"]) == eda.STATICS and manifest["period"] == contract["period"]
                and approved["target"] == "target_flow_depth_mm_day"
                and all(set(approved["by_precipitation_source"][name]) == {rain, *eda.WEATHER, *eda.STATICS}
                        for name, rain in zip(("Daymet", "PARDIG-LR"), eda.RAIN, strict=True))
                and spec["training_flags"] == baseline["training"]["target_quality"]
                and spec["history_days"] == stage05["history_days"] == weather.HISTORY,
                "The Stage 06 input schema differs from the approved source or frozen mask.")
    plan, labels = fold_inputs(FOLD, outer[FOLD], directory, source, spec["training_flags"], stage05)
    first, last = map(date.fromisoformat, contract["period"])
    daily = weather.read_weather(eda.read_csv(source), statics, first, last)
    rows = list(eda.read_csv(directory / "inner_partition_support.csv"))
    unsupported = {row["inner"]: row["reason"] for row in rows if (row["design"], row["fold"]) == FOLD
                   and row["status"] != "supported"}
    phases = ("outer",) if unsupported else (*PARTITIONS, "outer")
    roles = {}
    for phase in phases:
        _, _, train, validation = plan[phase]
        train_index = daily.index(train)
        target, weights, _, counts = weighted_training(train, labels)
        norm = weather.training_normalizer(daily, train_index)
        roles[phase] = Role(train, validation, train_index, daily.index(validation),
                            target.astype(np.float32)[:, None], weights.astype(np.float32)[:, None], norm, counts)
    role_inventory = {phase: {"train_keys": len(role.train), "train_key_sha256": keys_digest(role.train_keys),
                              "validation_keys": len(role.validation), "validation_key_sha256": keys_digest(role.validation_keys),
                              "training_gauge_counts": role.counts,
                              "normalization": {key: values.tolist() for key, values in role.normalization.items()}}
                      for phase, role in roles.items()}
    batch_index = roles["outer"].train[:spec["batch_size"]]
    normalized = [daily.batches(batch_index, arm, roles["outer"].normalization) for arm in ARMS]
    left, right = normalized
    b = spec["batch_size"]
    eda.require(left[0].shape == right[0].shape == (b, 90, 5)
                and left[1].shape == right[1].shape == (b, 2) and roles["outer"].targets[:b].shape == (b, 1)
                and all(value.dtype == np.float32 and np.isfinite(value).all() for batch in normalized for value in batch)
                and np.array_equal(left[0][:, :, 1:], right[0][:, :, 1:]) and np.array_equal(left[1], right[1]),
                "Paired model batches differ in shared inputs, shapes or numeric validity.")
    digests = {name: sha256(values.astype("<f4", copy=False).tobytes()).hexdigest() for name, values in (
        ("shared_weather", daily.weather[:, :, 2:]), ("shared_terrain", daily.terrain),
        ("E3_rain", daily.weather[:, :, 0]), ("E4_rain", daily.weather[:, :, 1]))}
    inventory = {"days_per_gauge": daily.weather.shape[1], "gauges": list(daily.gauges),
                 "weather_storage_bytes": daily.weather.nbytes, "terrain_storage_bytes": daily.terrain.nbytes,
                 "physical_float32_sha256": digests, "paired_common_channels_and_statics_identical": True,
                 "roles": role_inventory, "unsupported_inner": unsupported, "weather_columns": spec["shared_weather"],
                 "weather_units_including_arm_rain": spec["weather_units"], "rain_by_arm": spec["arms"],
                 "static_columns": spec["static_columns"], "static_units": spec["static_units"],
                 "source_discharge_depth_units": spec["target_units"], "history_days": spec["history_days"],
                 "tensor_shapes": {"weather": [b, 90, 5], "static": [b, 2], "target": [b, 1]},
                 "frozen_unique_predictor_keys": freeze["features"]["predictor_keys"]}
    return daily, roles, labels, unsupported, inventory


def save_once(path, data):
    if path.exists():
        eda.require(path.read_bytes() == data, f"Previously written artifact differs: {path}.")
    else:
        write_atomic(path, data)


def predict(model, daily, index, arm, normalization, batch_size):
    model.eval()
    raw = []
    with torch.inference_mode():
        for start in range(0, len(index), batch_size):
            arrays = daily.batches(index[start:start + batch_size], arm, normalization)
            prediction = model(*(torch.from_numpy(array).to("cuda") for array in arrays))
            raw.append(prediction.cpu().numpy()[:, 0])
    values = np.concatenate(raw)
    eda.require(values.shape == (len(index),) and values.dtype == np.float32 and np.isfinite(values).all(),
                "Held-out or inner raw prediction is nonfinite or malformed.")
    return values


class Fit:
    def __init__(self, directory, role, arm, spec, binding, replay):
        self.directory = directory
        self.role = role
        self.arm = arm
        self.spec = spec
        self.binding = binding
        self.replay = replay
        self.history = []
        marker = directory / "started.json"
        if not replay:
            directory.mkdir(parents=True, exist_ok=True)
        eda.require(not (directory / "failed.json").exists(), f"Inspect the recorded failed attempt at {directory.name}.")
        if marker.exists():
            eda.require(read_json(marker) == binding, f"Fit inputs changed for {directory.name}.")
            for epoch_file in sorted(directory.glob("epoch-*.json")):
                record = read_json(epoch_file)
                eda.require(record["epoch"] == len(self.history) and epoch_file == self.receipt_path(record["epoch"])
                            and record["checkpoint_sha256"] == file_digest(self.checkpoint_path(record["epoch"])),
                            f"Missing or invalid committed checkpoint for {directory.name}.")
                self.history.append(record)
            eda.require(bool(self.history), f"Fit ledger exists without its initial checkpoint: {directory.name}.")
            self.open(len(self.history) - 1)
        else:
            eda.require(not replay and all(path.stem == "epoch-00" for path in directory.glob("epoch-*.json")),
                        "Missing scientific fit ledger.")
            random.seed(spec["seed"])
            np.random.seed(spec["seed"])
            torch.manual_seed(spec["seed"])
            self.generator = np.random.default_rng(spec["seed"])
            self.model = RegionalLSTM().to("cuda")
            self.optimizer = optimizer_for(self.model)
            initial = b"".join(parameter.detach().cpu().numpy().tobytes() for parameter in self.model.parameters())
            eda.require(sum(parameter.numel() for parameter in self.model.parameters()) == spec["parameters"],
                        "LSTM parameter count changed.")
            self.commit(0, {"initial_parameter_sha256": sha256(initial).hexdigest()})
            with marker.open("x", encoding="utf-8") as stream:
                json.dump(binding, stream, sort_keys=True)

    def checkpoint_path(self, epoch):
        return self.directory / f"epoch-{epoch:02}.pt"

    def receipt_path(self, epoch):
        return self.directory / f"epoch-{epoch:02}.json"

    def open(self, epoch):
        checkpoint = torch.load(self.checkpoint_path(epoch), map_location="cpu", weights_only=True)
        eda.require(checkpoint["epoch"] == epoch and checkpoint["binding"] == self.binding,
                    "Checkpoint progress or input binding differs from the authorized fit.")
        self.model = RegionalLSTM().to("cuda")
        self.model.load_state_dict(checkpoint["model"])
        self.optimizer = optimizer_for(self.model)
        self.optimizer.load_state_dict(checkpoint["optimizer"])
        self.generator = np.random.default_rng()
        self.generator.bit_generator.state = checkpoint["batch_rng"]
        random.setstate(checkpoint["python_rng"])
        name, state, position, flag, cached = checkpoint["np_rng"]
        np.random.set_state((name, np.asarray(state, dtype=np.uint32), position, flag, cached))
        torch.set_rng_state(checkpoint["torch_rng"])
        torch.cuda.set_rng_state(checkpoint["cuda_rng"])

    def commit(self, epoch, metrics):
        eda.require(not self.replay and epoch == len(self.history), "Invalid write to the epoch ledger.")
        stream = io.BytesIO()
        name, state, position, flag, cached = np.random.get_state()
        torch.save({"binding": self.binding, "epoch": epoch, "model": self.model.state_dict(),
                    "optimizer": self.optimizer.state_dict(), "batch_rng": self.generator.bit_generator.state,
                    "python_rng": random.getstate(), "np_rng": (name, state.tolist(), position, flag, cached),
                    "torch_rng": torch.get_rng_state(), "cuda_rng": torch.cuda.get_rng_state()}, stream)
        path = self.checkpoint_path(epoch)
        write_atomic(path, stream.getbuffer())
        record = {"epoch": epoch, "checkpoint_sha256": file_digest(path), "checkpoint_bytes": path.stat().st_size, **metrics}
        write_json(self.receipt_path(epoch), record)
        self.history.append(record)

    def advance(self, epoch, daily, labels=None, minimum=30):
        if epoch < len(self.history):
            return self.history[epoch]
        eda.require(not self.replay and epoch == len(self.history), "Replay requires committed epoch evidence.")
        try:
            return self.train_epoch(epoch, daily, labels, minimum)
        except Exception as error:
            write_json(self.directory / "failed.json", {"epoch": epoch, "attempts_started": 1,
                       "error": f"{type(error).__name__}: {error}"})
            raise

    def train_epoch(self, epoch, daily, labels, minimum):
        epoch_started = perf_counter()
        role = self.role
        size = self.spec["batch_size"]
        start = perf_counter()
        self.model.train()
        order = self.generator.permutation(len(role.train))
        total = torch.zeros((), device="cuda", dtype=torch.float32)
        for offset in range(0, len(order), size):
            idx = order[offset:offset + size]
            forecast, terrain = daily.batches(role.train[idx], self.arm, role.normalization)
            arrays = forecast, terrain, role.targets[idx], role.weights[idx]
            loss = training_step(self.model, self.optimizer, *(torch.from_numpy(array).to("cuda") for array in arrays))
            total += loss * len(idx)
        weighted_mse = total.item() / len(order)
        training_seconds = perf_counter() - start
        eda.require(isfinite(weighted_mse), "A scientific epoch produced nonfinite weighted MSE.")
        metrics = {"weighted_MSE": weighted_mse, "batches": ceil(len(order) / size),
                   "training_seconds": training_seconds, "order_sha256": sha256(order.astype("<i8").tobytes()).hexdigest(),
                   "validation_seconds": 0.0, "validation_MAE_mm_day": None}
        if labels is not None:
            start = perf_counter()
            raw = predict(self.model, daily, role.validation, self.arm, role.normalization, size)
            metrics.update(validation_MAE_mm_day=equal_basin_mae(role.validation_keys, labels, raw, minimum),
                           validation_seconds=perf_counter() - start)
        metrics.update(epoch_compute_seconds=perf_counter() - epoch_started,
                       host_peak_RSS_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                       gpu_peak_allocated_bytes=torch.cuda.max_memory_allocated(),
                       gpu_peak_reserved_bytes=torch.cuda.max_memory_reserved())
        self.commit(epoch, metrics)
        return metrics


def predictions_payload(keys, values):
    rows = []
    for (gauge, target), left, right in zip(keys, *values, strict=True):
        issue = (date.fromisoformat(target) - eda.DAY).isoformat()
        raw = float(left), float(right)
        rows.append(dict(zip(PREDICTION_FIELDS, (*FOLD, gauge, issue, target, *raw,
                                                  *(max(0.0, number) for number in raw)), strict=True)))
    return gzip.compress(csv_payload(rows), mtime=0)


def project_workload(root, spec, benchmark, selection):
    split = root / "data/splits/stage_05_xgboost_v1"
    batch = spec["batch_size"]
    inner_epochs = selection.get("epochs_evaluated", spec["maximum_epochs"])
    inner = [row for row in eda.read_csv(split / "inner_partition_support.csv") if row["status"] == "supported"]
    outer = list(eda.read_csv(split / "outer_key_audit.csv"))
    inner_batches = 2 * sum(ceil(int(row["training_observed_keys"]) / batch) for row in inner)
    validation_batches = 2 * sum(ceil(int(row["validation_scored_keys"]) / batch) for row in inner)
    outer_batches = 2 * sum(ceil(int(row["training_scored_keys"]) / batch) for row in outer)
    prediction_batches = 2 * sum(ceil(int(row["prediction_keys"]) / batch) for row in outer)
    speed = benchmark["training_batches_per_second"]
    def estimate(inside, outside):
        training = inner_batches * inside + outer_batches * outside
        return {"inner_epochs_assumed": inside, "refit_epochs_assumed": outside, "training_batches": training,
                "validation_batches": validation_batches * inside, "prediction_batches": prediction_batches,
                "training_seconds_estimated": training / speed,
                "validation_seconds_estimated": validation_batches * inside * benchmark["validation_seconds_per_batch"],
                "prediction_seconds_estimated": prediction_batches * benchmark["prediction_seconds_per_batch"],
                "epoch_checkpoints": 2 * (len(inner) * (inside + 1) + len(outer) * (outside + 1))}
    return {"basis": "actual frozen role sizes and measured S1 throughput", "fits_including_S1": 114,
            "fit_attempts_requiring_approval": 108, "excludes_other_fold_setup_checkpoints_replay_and_scoring_seconds": True,
            "S1_epoch_scenario": estimate(inner_epochs, selection["epoch"]),
            "epoch_ceiling_scenario": estimate(spec["maximum_epochs"], spec["maximum_epochs"])}


def run(root, replay=False):
    import yaml

    start = perf_counter()
    preflight_path = root / TABLES / "gpu_preflight.json"
    eda.require(preflight_path.is_file(), "Run the Stage 06 CUDA preflight on this Drive project before starting S1.")
    preflight = read_json(preflight_path)
    eda.require(preflight["status"] == "passed", "A passed CUDA preflight receipt is required before any fits.")
    current = pin_runtime()
    eda.require(current["gpu"] is not None and current["gpu"]["free_vram_bytes"] >= 8 * 1024**3
                and environment_identity(current) == environment_identity(preflight), "CUDA runtime differs from the pinned preflight.")
    torch.cuda.reset_peak_memory_stats()
    spec = read_json(root / CONFIG)
    project = yaml.safe_load((root / PROJECT_CONFIG).read_bytes())
    startup = verify(root)
    eda.require(startup == read_json(root / TABLES / "startup.json"), "The verified Stage 06 startup receipt changed.")
    eda.require(spec["benchmark_fold"] == FOLD[1] and spec["fit_ceiling"]["benchmark"] == 6,
                "Only the six S1 slots are authorized.")
    data_start = perf_counter()
    daily, roles, labels, unsupported, inventory = prepare(root, project, spec)
    setup_seconds = perf_counter() - data_start
    outputs = root / project["paths"]["outputs"]
    destination = outputs / "tables" / VERSION / FOLD[1]
    storage = outputs / "logs" / VERSION / FOLD[1]
    prediction_path = outputs / "predictions" / VERSION / FOLD[1] / "held_out_predictions.csv.gz"
    report_path = destination / "fit_report.json"
    replay = replay or report_path.exists()
    code_files = (Path(__file__).resolve(), Path(weather.__file__), Path(lstm_selection.__file__),
                  ROOT / "src/models/development_lstm.py", ROOT / "notebooks/colab_stage_06_lstm_gpu.py")
    identity = {"startup_sha256": file_digest(root / TABLES / "startup.json"),
                "gpu_preflight_sha256": file_digest(preflight_path),
                "code": {str(path.relative_to(ROOT)): file_digest(path) for path in code_files}}
    selection_rows = []
    minimum = read_json(root / "configs/stage_05_xgboost_v1.json")["inner"]["minimum_validation_days_per_basin"]
    slots = {f"{phase}-{arm}" for phase in roles for arm in ARMS}
    eda.require(len(slots) <= 6 and {p.parent.name for p in storage.glob("*/started.json")} <= slots,
                "Existing Stage 06 fit ledger contains an unauthorized slot.")
    reopened = {}

    def open_slot(phase, arm, refit_epochs=None):
        slot = f"{phase}-{arm}"
        binding = {"phase": phase, "arm": arm, "fold": FOLD[1], "refit_epochs": refit_epochs,
                   "identity": identity, "role": inventory["roles"][phase]}
        fit = Fit(storage / slot, roles[phase], arm, spec, binding, replay)
        reopened[slot] = fit.history[-1]["epoch"]
        return fit

    fits = {f"{phase}-{arm}": open_slot(phase, arm) for phase in PARTITIONS if phase in roles for arm in ARMS}
    selection = lstm_selection.epoch_selection(selection_rows, spec, unsupported)
    while selection is None:
        epoch = len(selection_rows) + 1
        scores = {name: fit.advance(epoch, daily, labels, minimum)["validation_MAE_mm_day"] for name, fit in fits.items()}
        eda.require(len(scores) == 4 and all(isfinite(score) and score >= 0 for score in scores.values()), "Invalid shared epoch score.")
        selection_rows.append({"epoch": epoch, **scores, "shared_MAE_mm_day": fsum(scores.values()) / 4})
        selection = lstm_selection.epoch_selection(selection_rows, spec, unsupported)
        if not replay:
            print(f"S1 epoch {epoch:02} shared inner MAE {selection_rows[-1]['shared_MAE_mm_day']:.6f} mm/day", flush=True)
    selection_path = destination / "selection.json"
    encoded = (json.dumps(selection, sort_keys=True, indent=2) + "\n").encode()
    if replay:
        eda.require(selection_path.is_file(), "Missing committed fold selection.")
    save_once(selection_path, encoded)
    for arm in ARMS:
        fit = fits[f"outer-{arm}"] = open_slot("outer", arm, selection["epoch"])
        for epoch in range(1, selection["epoch"] + 1):
            fit.advance(epoch, daily)
    training_rows = []
    for phase in roles:
        left, right = (fits[f"{phase}-{arm}"].history for arm in ARMS)
        eda.require(len(left) == len(right) and left[0]["initial_parameter_sha256"] == right[0]["initial_parameter_sha256"]
                    and all(a["order_sha256"] == b["order_sha256"] for a, b in zip(left[1:], right[1:], strict=True)),
                    "Paired arms used different initial parameters or batch orders.")
        expected = selection["epoch"] if phase == "outer" else len(selection_rows)
        eda.require(len(left) == expected + 1, "A fit exceeded its frozen epoch authorization.")
        for arm, history in zip(ARMS, (left, right), strict=True):
            training_rows.extend({"phase": phase, "arm": arm, **row} for row in history[1:])
    outer = roles["outer"]
    prediction_start = perf_counter()
    raw = [predict(fits[f"outer-{arm}"].model, daily, outer.validation, arm, outer.normalization, spec["batch_size"])
           for arm in ARMS]
    prediction_seconds = perf_counter() - prediction_start
    payload = predictions_payload(outer.validation_keys, raw)
    prediction_sha = sha256(payload).hexdigest()
    if replay:
        original = read_json(report_path)
        eda.require(original["identity"] == identity and original["selection"] == selection
                    and original["predictions"]["sha256"] == file_digest(prediction_path) == prediction_sha,
                    "Fresh process did not reproduce the S1 prediction bytes.")
        checks = {name: {"reopened_epoch": fit.history[-1]["epoch"],
                         "checkpoint_sha256": fit.history[-1]["checkpoint_sha256"]} for name, fit in fits.items()}
        receipt = {"status": "passed", "new_fit_attempts": 0, "verified_fit_slots": checks,
                   "prediction_sha256": prediction_sha, "fit_report_sha256": file_digest(report_path)}
        save_once(destination / "replay.json", (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode())
        return receipt
    save_once(prediction_path, payload)
    eda.require(file_digest(prediction_path) == prediction_sha, "S1 saved prediction checksum mismatch.")
    epoch_curves = destination / "epoch_curves.csv"
    save_once(epoch_curves, csv_payload(training_rows))
    if selection_rows:
        save_once(destination / "shared_validation_curve.csv", csv_payload(selection_rows))
    write_json(destination / "sequence_inventory.json", inventory)
    train_batches = sum(row["batches"] for row in training_rows)
    training_seconds = fsum(row["training_seconds"] for row in training_rows)
    validation_batches = sum(ceil(len(roles[row["phase"]].validation) / spec["batch_size"])
                             for row in training_rows if row["phase"] in PARTITIONS)
    validation_seconds = fsum(row["validation_seconds"] for row in training_rows)
    ledger = {name: {"attempts_started": 1, "status": "completed", "epochs": fit.history[-1]["epoch"],
                     "started_sha256": file_digest(fit.directory / "started.json"), "checkpoints": fit.history}
              for name, fit in fits.items()}
    benchmarks = {"sequence_preparation_seconds": setup_seconds, "training_seconds": training_seconds,
                  "epoch_training_mean_seconds": training_seconds / len(training_rows),
                  "training_batches": train_batches, "training_batches_per_second": train_batches / training_seconds,
                  "validation_seconds": validation_seconds, "validation_seconds_per_batch": validation_seconds / max(1, validation_batches),
                  "prediction_seconds": prediction_seconds,
                  "prediction_seconds_per_batch": prediction_seconds / (2 * ceil(len(outer.validation) / spec["batch_size"])),
                  "completed_epoch_compute_seconds": fsum(row["epoch_compute_seconds"] for row in training_rows),
                  "previously_committed_epochs": sum(reopened.values()),
                  "fit_process_wall_seconds": perf_counter() - start,
                  "host_peak_RSS_bytes": max(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                                             *(row["host_peak_RSS_bytes"] for row in training_rows)),
                  "gpu_peak_allocated_bytes": max(torch.cuda.max_memory_allocated(),
                                                  *(row["gpu_peak_allocated_bytes"] for row in training_rows)),
                  "gpu_peak_reserved_bytes": max(torch.cuda.max_memory_reserved(),
                                                 *(row["gpu_peak_reserved_bytes"] for row in training_rows)),
                  "checkpoint_bytes": sum(row["checkpoint_bytes"] for fit in fits.values() for row in fit.history),
                  "prediction_bytes": prediction_path.stat().st_size}
    report = {"status": "passed", "fold": FOLD[1], "identity": identity, "selection": selection,
              "parameter_count": spec["parameters"], "fit_attempts_started": len(ledger), "ledger": ledger,
              "predictions": {"path": str(prediction_path.relative_to(root)), "sha256": prediction_sha,
                              "keys": len(outer.validation), "key_sha256": keys_digest(outer.validation_keys)},
              "benchmarks": benchmarks, "workload_estimate": project_workload(root, spec, benchmarks, selection),
              "tables": {path.name: file_digest(path) for path in destination.iterdir() if path.is_file()},
              "scope": {"protected_outcome_files_opened": 0, "outer_validation_outcomes_joined": 0,
                        "external_data_downloads": 0}}
    write_json(report_path, report)
    return {key: report[key] for key in ("status", "selection", "fit_attempts_started", "predictions", "benchmarks", "workload_estimate")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    lock_path = Path(gettempdir()) / f"hydroshift_stage06_s1_{sha256(str(ROOT).encode()).hexdigest()[:12]}.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(run(ROOT, replay=args.replay), indent=2), flush=True)
