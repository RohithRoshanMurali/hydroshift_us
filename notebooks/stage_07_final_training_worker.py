"""Prepare or fit one final computation in the confined development role."""

import csv
import io
import json
import os
import random
import resource
import sys
import unittest
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from math import isfinite
from pathlib import Path
from time import perf_counter

from stage_07_cpu_benchmark import available_resources, benchmark, cpu_identity, parameter_digest
from stage_07_training_isolation import restrict, verify, verify_worker

CODE = Path(__file__).resolve().parents[1]
STAGE = CODE.parent
INPUT, OUTPUT = STAGE / "input", STAGE / "output"
PREPARED = INPUT / "prepared"
NAMES = ("regional_reference", "B1", "B2", "E1", "E2", "E3", "E4")
ARM = {"B1": "B1", "B2": "B2", "E1": "B1", "E2": "B2"}
TESTS = ("test_stage_03_static_predictors", "test_stage_04_baseline_fit", "test_stage_04_scoring_support",
         "test_stage_05_xgboost_fit", "test_stage_06_lstm", "test_stage_07_protected_predictors",
         "test_stage_07_final_development")


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def preflight(boundary):
    from src.data.development_profile import require

    expected_files = {"benchmark_configuration.json", "isolation_canary.txt", "permission_challenge.json",
                      "xgb_identity.json"}
    require({path.name for path in INPUT.iterdir()} == expected_files,
            "The synthetic worker input contains an unexpected file.")
    isolation = verify(STAGE, read_json(INPUT / "permission_challenge.json"))
    write_json(OUTPUT / "isolation.json", {**boundary, **isolation})
    runtime = cpu_identity()
    resources = available_resources()
    write_json(OUTPUT / "runtime_observed.json", {"runtime": runtime, "host": resources})
    config = read_json(INPUT / "benchmark_configuration.json")
    limits = config["resources"]
    require(resources["available_host_ram_bytes"] >= limits["minimum_available_ram_bytes"]
            and resources["free_temp_bytes"] >= limits["minimum_temp_free_bytes"],
            "Live CPU worker memory or temporary space is below the approved minimum.")
    reference = read_json(INPUT / "xgb_identity.json")
    require(all(runtime[name] == value for name, value in reference.items() if name != "cpu_model"),
            "Live XGBoost CPU, Linux or dependency identity differs from the frozen Stage 05 specification.")
    result = benchmark(config["lstm"])
    write_json(OUTPUT / "cpu_benchmark.json", {**result, "runtime": runtime, "host": resources,
              "readable_input_files": sorted(expected_files), "real_development_cases_loaded": 0,
              "protected_predictor_payload_reads": 0, "protected_outcome_payload_reads": 0})
    write_json(OUTPUT / "runtime.json", {"runtime": runtime, "host": resources,
              "xgboost_reference_cpu_model": reference["cpu_model"], "status": "passed"})
    sys.path.insert(0, str(CODE / "tests"))
    suite = unittest.defaultTestLoader.loadTestsFromNames(TESTS)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    write_json(OUTPUT / "tests.json", {"modules": TESTS, "total": result.testsRun, "failed": len(result.failures),
                                       "errors": len(result.errors), "skipped": len(result.skipped)})
    require(result.testsRun > 0 and result.wasSuccessful() and not result.skipped,
            "Relevant scientific tests did not all pass.")
    return {"status": "passed", "test_count": result.testsRun}


def array_hash(array, dtype):
    return sha256(array.astype(dtype, copy=False).tobytes(order="C")).hexdigest()


def prepare(config):
    import numpy as np

    from src.data import development_profile as eda
    from src.features import baseline_weather as tabular, regional_lstm_weather as sequence
    from src.models import development_baselines as baseline
    from src.models.development_xgboost import weighted_training

    statics = {row["gauge_id"]: {field: row[field] for field in eda.STATICS}
               for row in eda.read_csv(INPUT / "static.csv")}
    daily_file = INPUT / "daily.csv"
    first, last = map(date.fromisoformat, config["target_dates"])
    first_weather = first - timedelta(days=config["history_days"])
    keys = [(row["gauge_id"], row["target_date_label"]) for row in eda.read_csv(INPUT / "keys.csv")]
    expected = config["training"]
    accepted = config["baseline"]["target_quality"]
    eda.require(keys == sorted(set(keys)) and len(keys) == expected["rows"]
                and set(statics) == set(expected["gauge_case_counts"]) and len(statics) == 27,
                "The staged development key or terrain population differs.")
    calendar = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    candidates = {(gauge, day) for gauge in statics for day in calendar}
    observations = baseline.training_observations(eda.read_csv(daily_file), candidates, accepted)
    flags = Counter(flag for _, flag in observations.values())
    eda.require(set(keys) == observations.keys() and flags == expected["accepted_flag_counts"],
                "The regenerated training quality mask differs from the exact approved keys.")
    targets, weights, base_score, counts = weighted_training(keys, observations)
    eda.require(counts == expected["gauge_case_counts"], "Basin weights or target support differ.")
    daily = sequence.read_weather(eda.read_csv(daily_file), statics, first_weather, last)
    index = daily.index(keys)
    norm = sequence.training_normalizer(daily, index)
    spec = config["lstm"]
    eda.require(tuple(spec["shared_weather"]) == eda.WEATHER and tuple(spec["static_columns"]) == eda.STATICS
                and tuple(spec["arms"][arm] for arm in ("E3", "E4")) == eda.RAIN
                and spec["target_units"] == "mm/day", "The frozen LSTM feature schema differs.")
    raw_inventory = list(eda.read_csv(INPUT / "features.csv"))
    inventory = tabular.feature_inventory(config["ridge_arms"])
    eda.require(len(inventory) == 28 and [
        {field: "" if value is None else str(value) for field, value in row.items()} for row in inventory
    ] == raw_inventory, "The feature inventory differs from the frozen tabular representation.")
    histories = baseline.weather_histories(eda.read_csv(daily_file), statics, first_weather, last)
    built = baseline.construct_features(histories, statics, first_weather, config["ridge_arms"], inventory)
    (OUTPUT / "arrays").mkdir()
    (OUTPUT / "fixture").mkdir()
    tabular_digests = {}
    for arm in ("B1", "B2"):
        features = np.empty((len(keys), len(inventory)), dtype=np.float64)
        for g, i in daily.gauges.items():
            use = index[:, 0] == i
            features[use] = built[g].matrices[arm][index[use, 1] - config["history_days"]]
        tabular_digests[arm] = array_hash(features, "<f8")
        np.save(OUTPUT / f"arrays/{arm}.npy", features, allow_pickle=False)
        np.save(OUTPUT / f"fixture/{arm}.npy", features[:256], allow_pickle=False)
    np.savez(OUTPUT / "arrays/sequence.npz", weather=daily.weather, terrain=daily.terrain, index=index)
    fixture_basins, remapped = np.unique(index[:256, 0], return_inverse=True)
    fixture_index = np.column_stack((remapped, index[:256, 1]))
    np.savez(OUTPUT / "fixture/sequence.npz", weather=daily.weather[fixture_basins], terrain=daily.terrain[fixture_basins],
             index=fixture_index)
    np.savez(OUTPUT / "arrays/normalization.npz", **norm)
    ridge_weights, _ = baseline.basin_weights([g for g, _ in keys])
    np.savez(OUTPUT / "arrays/training.npz", targets=targets, weights=weights, ridge_weights=ridge_weights,
             gauges=np.asarray([g for g, _ in keys]))
    proof = {"training_keys": len(keys), "quality_flags": dict(flags), "gauge_case_counts": counts,
             "training_keys_sha256": sha256((INPUT / "keys.csv").read_bytes()).hexdigest(),
             "target_quality_sha256": sha256("".join(f"{observations[key][1]}\n" for key in keys).encode("ascii")).hexdigest(),
             "targets_float64_sha256": array_hash(targets, "<f8"), "targets_float32_sha256": array_hash(targets, "<f4"),
             "weights_float64_sha256": array_hash(weights, "<f8"), "weights_float32_sha256": array_hash(weights, "<f4"),
             "ridge_weights_float64_sha256": array_hash(np.asarray(ridge_weights), "<f8"),
             "tabular_float64_sha256": tabular_digests,
             "weather_and_terrain": {"tensors": {"weather": list(daily.weather.shape), "terrain": list(daily.terrain.shape)},
                                     "daymet_precipitation_float32_sha256": array_hash(daily.weather[:, :, 0], "<f4"),
                                     "pardig_precipitation_float32_sha256": array_hash(daily.weather[:, :, 1], "<f4"),
                                     "all_shared_weather_sha256": array_hash(daily.weather[:, :, 2:], "<f4"),
                                     "static_sha256": array_hash(daily.terrain, "<f4"), "gauges": sorted(statics)},
             "units": "mm/day", "target_normalization": "existing Daymet header area divisor, identity model scale",
             "target_dates": config["target_dates"], "history_days": config["history_days"],
             "weighted_base_score_mm_day": base_score, "feature_names": [r["feature"] for r in inventory],
             "case_and_shared_features_identical_between_arms": True}
    write_json(OUTPUT / "arrays/preparation.json", proof)
    write_json(OUTPUT / "preparation_resources.json",
               {"peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024})
    return proof


def sequence_arrays(config, directory):
    import numpy as np

    from src.features.regional_lstm_weather import DailyWeather

    arrays = np.load(directory / "sequence.npz", allow_pickle=False)
    first = np.datetime64(config["weather_labels_used"][0])
    return DailyWeather(first, {}, arrays["weather"], arrays["terrain"]), arrays["index"]


def lstm_prediction(model, daily, index, arm, normalize):
    import numpy as np
    import torch

    model.eval()
    with torch.inference_mode():
        arrays = daily.batches(index, arm, normalize)
        values = model(*(torch.from_numpy(a) for a in arrays)).numpy()[:, 0]
    if values.shape != (len(index),) or not np.isfinite(values).all():
        raise ValueError("The development replay fixture returned invalid predictions.")
    return values


def verify_cpu_identity():
    runtime = cpu_identity()
    if runtime != read_json(INPUT / "cpu_identity.json"):
        raise RuntimeError("The CPU backend or runtime changed after the synthetic benchmark.")
    return runtime


def fit_lstm(slot, config, path):
    import numpy as np
    import torch

    from src.models.development_lstm import RegionalLSTM, optimizer_for, training_step

    runtime = verify_cpu_identity()
    daily, index = sequence_arrays(config, PREPARED)
    norm = dict(np.load(PREPARED / "normalization.npz", allow_pickle=False))
    training = np.load(PREPARED / "training.npz", allow_pickle=False)
    targets, weights = (training[key].astype(np.float32)[:, None] for key in ("targets", "weights"))
    spec = config["lstm"]
    seed, batch = spec["seed"], spec["batch_size"]
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    generator = np.random.default_rng(seed)
    model = RegionalLSTM().to("cpu")
    initialization = parameter_digest(model)
    optimizer = optimizer_for(model)
    if sum(p.numel() for p in model.parameters()) != spec["parameters"]:
        raise ValueError("Final LSTM parameter count differs.")
    history = []
    for epoch in range(1, spec["epochs"] + 1):
        started = perf_counter()
        model.train()
        order = generator.permutation(len(index))
        total = torch.zeros((), device="cpu", dtype=torch.float32)
        for first in range(0, len(order), batch):
            idx = order[first:first + batch]
            inputs = (*daily.batches(index[idx], slot, norm), targets[idx], weights[idx])
            total += training_step(model, optimizer, *(torch.from_numpy(a) for a in inputs)) * len(idx)
        mse = total.item() / len(order)
        if not isfinite(mse):
            raise ValueError("LSTM produced a nonfinite development training loss.")
        history.append({"epoch": epoch, "batches": (len(index) + batch - 1) // batch, "weighted_MSE": mse,
                        "order_sha256": array_hash(order, "<i8"), "wall_seconds": perf_counter() - started})
        print(f"{slot} completed epoch {epoch}/{spec['epochs']}", flush=True)
    np.savez(path / "normalization.npz", **norm)
    state = {key: value.detach().cpu() for key, value in model.state_dict().items()}
    checkpoint_started = perf_counter()
    torch.save({"model": state, "epoch": spec["epochs"], "slot": slot, "optimizer": optimizer.state_dict(),
                "batch_rng": generator.bit_generator.state, "torch_rng": torch.get_rng_state(),
                "backend": "cpu"}, path / "model.pt")
    checkpoint_seconds = perf_counter() - checkpoint_started
    raw = lstm_prediction(model, daily, index[:256], slot, norm)
    return raw, {"parameters_sha256": parameter_digest(model), "initialization_sha256": initialization,
                 "epochs": history, "device": runtime["device"], "threads": runtime["threads"],
                 "checkpoint_seconds": checkpoint_seconds}


def xgboost_parameter_digest(booster):
    model = json.loads(booster.save_config())["learner"]["learner_model_param"]
    trees = booster.get_dump(dump_format="json", with_stats=True)
    parameters = {"base_score": model["base_score"], "trees": trees}
    return sha256(json.dumps(parameters, sort_keys=True).encode()).hexdigest()


def fit_tabular(slot, config, path):
    import numpy as np

    from src.models import development_baselines as baseline
    from src.models.development_xgboost import verify_booster

    data = np.load(PREPARED / "training.npz", allow_pickle=False)
    receipt = read_json(PREPARED / "preparation.json")
    targets = data["targets"]
    if slot == "regional_reference":
        result = baseline.lower_basin_median(targets, data["gauges"], receipt["gauge_case_counts"])
        write_json(path / "model.json", {"median_mm_day": result})
        return np.full(256, result), {"parameters_sha256": sha256(np.asarray([result], dtype="<f8").tobytes()).hexdigest()}
    features = np.load(PREPARED / f"{ARM[slot]}.npy", allow_pickle=False)
    if slot.startswith("B"):
        rule = config["baseline"]
        fitted = baseline.fit_ridge(features, targets, data["ridge_weights"], rule["ridge_penalty"], rule["constant_feature_scale"])
        np.savez(path / "model.npz", coefficients=fitted.coefficients, intercept=fitted.intercept)
        np.savez(path / "normalization.npz", mean=fitted.mean, scale=fitted.scale)
        params = np.append(fitted.coefficients, fitted.intercept)
        return fitted.predict(features[:256]), {"parameters_sha256": array_hash(params, "<f8")}

    import xgboost as xgb

    names = receipt["feature_names"]
    params = {**config["xgboost"]["parameters"], "validate_parameters": True,
              "base_score": receipt["weighted_base_score_mm_day"]}
    threads, rounds = params["nthread"], config["xgboost"]["rounds"]
    weights = data["weights"]
    matrix = xgb.DMatrix(features, label=targets, weight=weights, feature_names=names, nthread=threads)
    if not np.array_equal(matrix.get_weight(), weights.astype(np.float32)) or not np.array_equal(
            matrix.get_label(), targets.astype(np.float32)):
        raise ValueError("The XGBoost DMatrix targets or weights differ.")
    model = xgb.train(params, matrix, num_boost_round=rounds)
    actual = verify_booster(model, names, params, rounds)
    train_params = actual["learner"]["gradient_booster"]["tree_train_param"]
    if int(train_params["max_depth"]) != 4 or not np.isclose(float(train_params["eta"]), .05):
        raise ValueError("The XGBoost fitted depth or learning rate differs.")
    model.save_model(path / "model.ubj")
    return model.predict(xgb.DMatrix(features[:256], feature_names=names, nthread=threads)), {
        "parameters_sha256": xgboost_parameter_digest(model), "actual_config": actual}


def compute(slot, config):
    import numpy as np

    path = OUTPUT / slot
    path.mkdir()
    started = perf_counter()
    raw, details = (fit_lstm if slot in ("E3", "E4") else fit_tabular)(slot, config, path)
    if raw.shape != (256,) or not np.isfinite(raw).all():
        raise ValueError("Development fixture prediction output is invalid.")
    np.savez(path / "replay_reference.npz", raw=raw, scored=np.maximum(raw, 0))
    report = {"slot": slot, "status": "passed", "fixture_cases": len(raw),
              "wall_seconds": perf_counter() - started, "host_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
              "raw_fixture_sha256": array_hash(raw, "<f8"), "scored_fixture_sha256": array_hash(np.maximum(raw, 0), "<f8"),
              "protected_predictor_payload_reads": 0, "protected_outcome_payload_reads": 0, **details}
    write_json(path / "fit.json", report)
    return {"slot": slot, "status": "passed", "wall_seconds": report["wall_seconds"]}


def replay(config):
    import numpy as np
    import torch
    import xgboost as xgb

    from src.models.development_baselines import Ridge
    from src.models.development_lstm import RegionalLSTM

    runtime = verify_cpu_identity()
    names = [row["feature"] for row in csv.DictReader(io.StringIO((INPUT / "features.csv").read_text()))]
    slots = {}
    fixture = INPUT / "fixture"
    daily, index = sequence_arrays(config, fixture)
    for slot in NAMES:
        path = INPUT / "models" / slot
        report = read_json(path / "fit.json")
        if slot == "regional_reference":
            raw = np.full(256, read_json(path / "model.json")["median_mm_day"])
            params = array_hash(raw[:1], "<f8")
        elif slot.startswith("B"):
            model = np.load(path / "model.npz", allow_pickle=False)
            norm = np.load(path / "normalization.npz", allow_pickle=False)
            ridge = Ridge(norm["mean"], norm["scale"], model["coefficients"], float(model["intercept"]))
            raw = ridge.predict(np.load(fixture / f"{slot}.npy", allow_pickle=False))
            params = array_hash(np.append(ridge.coefficients, ridge.intercept), "<f8")
        elif slot in ("E1", "E2"):
            booster = xgb.Booster(params={"device": "cpu", "nthread": 2}, model_file=path / "model.ubj")
            if booster.feature_names != names or booster.num_boosted_rounds() != config["xgboost"]["rounds"]:
                raise ValueError("Reloaded XGBoost model schema or rounds differ.")
            features = np.load(fixture / f"{ARM[slot]}.npy", allow_pickle=False)
            raw = booster.predict(xgb.DMatrix(features, feature_names=names, nthread=2))
            params = xgboost_parameter_digest(booster)
        else:
            checkpoint = torch.load(path / "model.pt", map_location="cpu", weights_only=True)
            model = RegionalLSTM().to("cpu")
            model.load_state_dict(checkpoint["model"], strict=True)
            norm = dict(np.load(path / "normalization.npz", allow_pickle=False))
            if (checkpoint["slot"] != slot or checkpoint["epoch"] != config["lstm"]["epochs"]
                    or checkpoint["backend"] != runtime["device"]):
                raise ValueError("Reloaded LSTM checkpoint has a different slot or epoch.")
            raw = lstm_prediction(model, daily, index[:256], slot, norm)
            params = parameter_digest(model)
        scored = np.maximum(raw, 0)
        reference = np.load(path / "replay_reference.npz", allow_pickle=False)
        if (not np.array_equal(raw, reference["raw"]) or not np.array_equal(scored, reference["scored"])
                or params != report["parameters_sha256"]
                or array_hash(raw, "<f8") != report["raw_fixture_sha256"]
                or array_hash(scored, "<f8") != report["scored_fixture_sha256"]):
            raise ValueError(f"Fresh-process model replay differs for {slot}.")
        slots[slot] = {"parameter_sha256": params, "raw_sha256": report["raw_fixture_sha256"],
                       "scored_sha256": report["scored_fixture_sha256"], "fixture_rows": len(raw)}
    inventory = list(csv.DictReader(io.StringIO((INPUT / "features.csv").read_text())))
    shared = [i for i, row in enumerate(inventory) if row["B1_source"] == row["B2_source"]]
    left, right = (np.load(INPUT / f"models/{arm}/normalization.npz", allow_pickle=False) for arm in ("B1", "B2"))
    if not all(np.array_equal(left[field][shared], right[field][shared]) for field in ("mean", "scale")):
        raise ValueError("Shared feature scaling differs across Ridge arms.")
    return {"status": "passed", "input_role": "development predictors only", "new_computations": 0,
            "backend": runtime["device"], "threads": runtime["threads"],
            "protected_inference_runs": 0, "slots": slots}


def main():
    if sys.argv[1] != "--confined":
        boundary = restrict(STAGE, Path(os.environ.pop("HYDROSHIFT_WORKER_ROOT")))
        # Load the approved CPU libraries from inside the private root.
        env = {**os.environ, "HYDROSHIFT_WORKER_BOUNDARY": json.dumps(boundary)}
        os.execve(sys.executable, [sys.executable, "-B", __file__, "--confined", sys.argv[1]], env)
    boundary = json.loads(os.environ.pop("HYDROSHIFT_WORKER_BOUNDARY"))
    verify_worker(STAGE, boundary)
    sys.path.insert(0, str(CODE))
    mode = sys.argv[2]
    if mode == "preflight":
        return preflight(boundary)
    config = read_json(INPUT / "configuration.json")
    if mode == "prepare":
        return prepare(config)
    if mode == "replay":
        result = replay(config)
        write_json(OUTPUT / "replay.json", result)
        return result
    if mode not in NAMES:
        raise ValueError("Unknown final training operation.")
    return compute(mode, config)


if __name__ == "__main__":
    print(json.dumps(main(), sort_keys=True))
