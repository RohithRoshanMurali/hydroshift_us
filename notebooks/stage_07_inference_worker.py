"""Confined normalization audit and predictor-only inference for the final seven slots."""

import csv
import json
import os
import resource
import sys
from collections import Counter
from datetime import date, timedelta
from hashlib import file_digest, sha256
from pathlib import Path
from time import perf_counter

from stage_07_training_isolation import restrict, verify, verify_worker

CODE = Path(__file__).resolve().parents[1]
STAGE = CODE.parent
INPUT, OUTPUT = STAGE / "input", STAGE / "output"
SLOTS = ("regional_reference", "B1", "B2", "E1", "E2", "E3", "E4")
LSTM_SLOTS = ("E3", "E4")
CROSS_RUNTIME_ABS_MM_DAY = 1e-5
RAIN = ("daymet_precip_mm", "pardig_right_mm")
WEATHER = ("daymet_tmin_c", "daymet_tmax_c", "daymet_srad_w_m2", "daymet_vp_pa")
TERRAIN = ("elev_mean", "slope_mean")
KEY_COLUMNS = ("gauge_id", "target_date_label")
KEY_FIELDS = (*KEY_COLUMNS, "first_weather_date_label", "last_weather_date_label", "weather_row_start")
WEATHER_FIELDS = ("gauge_id", "weather_date_label", *RAIN, *WEATHER, *TERRAIN)
HISTORY = 90
TABULAR_ARM = {"B1": "daymet", "B2": "pardig", "E1": "daymet", "E2": "pardig"}
NORM_FIELDS = {"weather_mean": (6,), "weather_scale": (6,), "terrain_mean": (2,), "terrain_scale": (2,)}
COMMON_INPUTS = {"cpu_identity.json", "training_cpu_identity.json", "resource_limits.json",
                 "isolation_canary.txt", "permission_challenge.json"}
NUMERICAL_LIBRARIES = ("libtorch_cpu", "libopenblas", "libscipy_openblas", "libxgboost", "libgomp",
                       "libmkl", "libiomp", "libdnnl", "libblas", "liblapack", "libm.so", "libc.so",
                       "_multiarray_umath")
MODEL_INPUTS = {"regional_reference": {"model.json"}, "B1": {"model.npz", "normalization.npz"},
                "B2": {"model.npz", "normalization.npz"}, "E1": {"model.ubj"}, "E2": {"model.ubj"},
                "E3": {"model.pt", "normalization.npz"}, "E4": {"model.pt", "normalization.npz"}}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        yield from csv.DictReader(stream)


def receipt(name, value):
    with (OUTPUT / name).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def peaks():
    return {"host_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}


def calendar(first, last):
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def numerical_identity():
    import numpy as np

    paths = set()
    for entry in Path("/proc/self/maps").read_text().splitlines():
        columns = entry.split(maxsplit=5)
        if len(columns) == 6:
            path = Path(columns[5])
            if path.is_absolute() and path.name.startswith(NUMERICAL_LIBRARIES) and path.is_file():
                paths.add(path.resolve())
    loaded = {}
    for path in sorted(paths):
        with path.open("rb") as stream:
            loaded[str(path)] = file_digest(stream, "sha256").hexdigest()
    require(all(any(Path(p).name.startswith(name) for p in loaded)
                for name in ("libtorch_cpu", "libxgboost", "_multiarray_umath")),
            "The live CPU numerical library inventory is incomplete.")
    return {"numpy_build": np.show_config(mode="dicts"), "loaded_library_sha256": loaded}


def runtime(mode):
    from stage_07_cpu_benchmark import available_resources, cpu_identity

    observed = cpu_identity()
    approved = read_json(INPUT / "cpu_identity.json")
    training = read_json(INPUT / "training_cpu_identity.json")
    host = available_resources()
    differs = [key for key in sorted(set(observed) | set(approved)) if observed.get(key) != approved.get(key)]
    changes = {key: {"original": training.get(key), "current": observed.get(key)}
               for key in sorted(set(training) | set(observed)) if training.get(key) != observed.get(key)}
    result = {"cpu": observed, "host": host, "differences_from_training": changes}
    if differs:
        receipt("runtime_observed.json", result)
        raise ValueError(f"The approved CPU runtime differs in {', '.join(differs)}.")
    result["numerical_libraries"] = numerical_identity()
    receipt("runtime_observed.json", result)
    if mode != "preflight":
        require(result["numerical_libraries"] == read_json(INPUT / "numerical_libraries.json"),
                "Live numerical libraries differ from the compatibility preflight.")
    limits = read_json(INPUT / "resource_limits.json")
    require(host["available_host_ram_bytes"] >= limits["minimum_available_ram_bytes"]
            and host["free_temp_bytes"] >= limits["minimum_temp_free_bytes"],
            "Available RAM or temporary storage is below the frozen minimum.")
    return result


def shared_normalization(path):
    import numpy as np

    with np.load(path, allow_pickle=False) as source:
        require(set(source.files) == NORM_FIELDS.keys() and len(source.files) == 4,
                "The LSTM normalization archive has unexpected arrays.")
        values = {key: source[key] for key in NORM_FIELDS}
    require(all(a.shape == NORM_FIELDS[key] and a.dtype == "<f4" and np.isfinite(a).all()
                and (not key.endswith("_scale") or (a > 0).all()) for key, a in values.items()),
            "The LSTM normalization arrays have invalid shape, dtype, or scale.")
    return values


def independent_normalization(weather, terrain, admitted_ends):
    """Give each basin total weight one/G using independent convolution of the key mask."""
    import numpy as np

    weights = []
    for ends in admitted_ends:
        require(len(ends) and len(set(ends)) == len(ends) and min(ends) >= HISTORY
                and max(ends) < weather.shape[1], "A training window crosses its weather calendar.")
        mask = np.zeros(weather.shape[1], dtype=np.int64)
        mask[ends] = 1
        # For weather day i, collect admitted targets i+1 through i+90.
        multiplicity = np.convolve(mask, np.ones(HISTORY, dtype=np.int64), mode="full")[HISTORY - 1:]
        multiplicity = np.r_[multiplicity[1:], 0]
        require(int(multiplicity.sum()) == len(ends) * HISTORY, "Training weather weight mass differs.")
        weights.append(multiplicity / (len(admitted_ends) * len(ends) * HISTORY))
    mass = np.asarray(weights)
    require(np.isclose(mass.sum(), 1, rtol=0, atol=1e-13) and (mass >= 0).all(),
            "Equal-basin weather weights do not sum to one.")
    present = mass > 0
    values, w = weather[present].astype(np.float64), mass[present]
    mean = np.einsum("ij,i->j", values, w) / w.sum()
    scale = np.sqrt(np.einsum("ij,i->j", (values - mean) ** 2, w) / w.sum())
    scale[np.ptp(values, axis=0) == 0] = 1
    static = terrain.astype(np.float64)
    static_mean = static.sum(axis=0) / len(static)
    static_scale = np.sqrt(((static - static_mean) ** 2).sum(axis=0) / len(static))
    static_scale[static_scale == 0] = 1
    return {key: a.astype("<f4") for key, a in zip(NORM_FIELDS, (mean, scale, static_mean, static_scale), strict=True)}


def load_lstm(arm, config):
    import torch

    from src.models.development_lstm import RegionalLSTM
    from stage_07_cpu_benchmark import parameter_digest

    root = INPUT / "models" / arm
    checkpoint = torch.load(root / "model.pt", map_location="cpu", weights_only=True)
    require(checkpoint["slot"] == arm and checkpoint["epoch"] == config["lstm"]["epochs"]
            and checkpoint["backend"] == "cpu", "The frozen LSTM checkpoint identity differs.")
    model = RegionalLSTM().to("cpu")
    model.load_state_dict(checkpoint["model"], strict=True)
    require(sum(a.numel() for a in model.parameters()) == config["lstm"]["parameters"]
            and parameter_digest(model) == read_json(root / "fit.json")["parameters_sha256"],
            "The reloaded LSTM parameter inventory differs.")
    return model, shared_normalization(root / "normalization.npz")


def audit(config, host):
    import numpy as np

    from src.features.regional_lstm_weather import RAIN_INDEX, read_weather
    from stage_07_final_training_worker import array_hash, lstm_prediction

    first = date.fromisoformat(config["weather_labels_used"][0])
    last = date.fromisoformat(config["target_dates"][-1])
    statics = {row["gauge_id"]: {field: row[field] for field in TERRAIN} for row in rows(INPUT / "static.csv")}
    daily = read_weather(rows(INPUT / "daily.csv"), statics, first, last)
    keys_file = INPUT / "training_keys.csv"
    keys = [(row["gauge_id"], row["target_date_label"]) for row in rows(keys_file)]
    count = Counter(g for g, _ in keys)
    authority = config["training"]
    require(len(keys) == authority["rows"] == 152431 and count == authority["gauge_case_counts"]
            and sorted(statics) == sorted(count) and len(count) == 27
            and sha256(keys_file.read_bytes()).hexdigest() == authority["sha256"],
            "Development normalization keys or basin support differ.")
    index = daily.index(keys)
    independent = independent_normalization(daily.weather, daily.terrain,
                                             [index[index[:, 0] == i, 1] for i in range(len(count))])
    require(RAIN_INDEX == {"E3": 0, "E4": 1}
            and config["lstm"]["arms"] == dict(zip(("E3", "E4"), RAIN, strict=True)),
            "The pinned final training code selects unexpected rainfall columns.")
    models = {arm: load_lstm(arm, config) for arm in RAIN_INDEX}
    deviations = {arm: {key: {"saved": actual[key].tolist(), "reconstructed": independent[key].tolist()}
                        for key in NORM_FIELDS if not np.array_equal(actual[key], independent[key])}
                  for arm, (_, actual) in models.items()}
    normalization = {"status": "verified" if not any(deviations.values()) else "failed",
                     "training_cases": len(keys), "training_basins": len(count),
                     "training_key_sha256": authority["sha256"],
                     "float32_exact_reconstruction": not any(deviations.values()),
                     "reference_weighting": "each basin equal mass, each admitted window equal mass within basin, each day 1/90 per window",
                     "terrain_weighting": "each basin equal mass", "channels": [*RAIN, *WEATHER],
                     "terrain_channels": list(TERRAIN), "statistics": {key: a.tolist() for key, a in independent.items()},
                     "normalization_deviations": deviations}
    if any(deviations.values()):
        receipt("normalization.json", normalization)
        raise ValueError("Saved LSTM normalization differs from independent training-only float32 reconstruction.")
    case_index = index[:256]
    by_arm = {}
    raw = {}
    for arm, channel in RAIN_INDEX.items():
        model, norm = models[arm]
        histories, terrain = daily.batches(case_index, arm, norm)
        b, end = case_index.T
        channels = [channel, 2, 3, 4, 5]
        offsets = np.arange(-HISTORY, 0)[None, :, None]
        raw_weather = daily.weather[b[:, None, None], end[:, None, None] + offsets, channels]
        require(np.array_equal(histories, (raw_weather - independent["weather_mean"][channels])
                               / independent["weather_scale"][channels])
                and np.array_equal(terrain, (daily.terrain[b] - independent["terrain_mean"])
                                   / independent["terrain_scale"]),
                "The LSTM loader applies different rainfall, meteorology or terrain statistics.")
        raw[arm] = lstm_prediction(model, daily, case_index, arm, norm)
        swapped = "E4" if arm == "E3" else "E3"
        require(not np.array_equal(lstm_prediction(model, daily, case_index, swapped, norm), raw[arm]),
                "The wrong rainfall arm is indistinguishable on the replay audit fixture.")
        by_arm[arm] = {"rainfall": RAIN[channel], "channel": channel, "mean": float(norm["weather_mean"][channel]),
                       "scale": float(norm["weather_scale"][channel]), "wrong_arm_replay_differed": True}
    normalization["arm_checks"] = by_arm
    receipt("normalization.json", normalization)

    from src.features.baseline_weather import feature_inventory, feature_vector
    from src.models.development_baselines import weather_histories

    fixture = keys[:256]
    fixture_gauges = {gauge: statics[gauge] for gauge, _ in fixture}
    values = weather_histories(rows(INPUT / "daily.csv"), fixture_gauges, first, last)
    inventory = list(rows(INPUT / "feature_inventory.csv"))
    frozen_mapping = [{field: "" if value is None else str(value) for field, value in row.items()}
                      for row in feature_inventory(config["ridge_arms"])]
    names = [row["feature"] for row in inventory]
    require(inventory == frozen_mapping and len(set(names)) == 28
            and TABULAR_ARM == {"B1": "daymet", "B2": "pardig", "E1": "daymet", "E2": "pardig"}
            and config["xgboost"]["arms"] == {"E1": RAIN[0], "E2": RAIN[1]},
            "The development replay feature or rainfall mapping differs.")
    features = {}
    for source, field in zip(("daymet", "pardig"), RAIN, strict=True):
        features[source] = np.asarray(
            [feature_vector(values[g][int(end) - HISTORY:int(end)], fixture_gauges[g], field)
             for (g, _), (_, end) in zip(fixture, case_index, strict=True)], dtype="<f8")
    parameter_hashes = {}
    for slot in SLOTS:
        if slot in models:
            parameter_hashes[slot] = read_json(INPUT / "models" / slot / "fit.json")["parameters_sha256"]
        else:
            raw[slot], parameter_hashes[slot] = tabular_prediction(slot, features, names, config, len(fixture))
    reference_replay = read_json(INPUT / "original_replay.json")
    require(reference_replay["status"] == "passed" and set(reference_replay["slots"]) == set(SLOTS),
            "The original development replay receipt has unexpected scope or status.")
    key_sha = sha256("".join(f"{g},{day}\n" for g, day in fixture).encode("ascii")).hexdigest()
    failed_original = read_json(INPUT / "failed_exact_compatibility.json")
    require(failed_original["status"] == "failed" and failed_original["failed_slots"] == ["E3", "E4"]
            and failed_original["fixture_key_sha256"] == key_sha,
            "The regenerated development keys differ from the exact compatibility attempt.")
    reports = {}
    for slot in SLOTS:
        root = INPUT / "models" / slot
        recorded = reference_replay["slots"][slot]
        fit = read_json(root / "fit.json")
        with np.load(root / "replay_reference.npz", allow_pickle=False) as expected:
            require(recorded == {"fixture_rows": len(fixture), "parameter_sha256": fit["parameters_sha256"],
                                 "raw_sha256": array_hash(expected["raw"], "<f8"),
                                 "scored_sha256": array_hash(expected["scored"], "<f8")},
                    f"The original replay values or parameter receipt differ for {slot}.")
            reports[slot] = compare_fixture(raw[slot], expected["raw"], expected["scored"], historical_slot=slot)
        reports[slot].update({"raw_sha256": array_hash(raw[slot], "<f8"),
                              "scored_sha256": array_hash(np.maximum(raw[slot], 0), "<f8"),
                              "parameter_sha256": parameter_hashes[slot],
                              "parameters_exact": parameter_hashes[slot] == recorded["parameter_sha256"]})
        reports[slot]["accepted"] = reports[slot]["accepted"] and reports[slot]["parameters_exact"]
    failed = [slot for slot, check in reports.items() if not check["accepted"]]
    csv_path = OUTPUT / "development_fixture.csv"
    canonical_predictions(csv_path, fixture, np.column_stack([raw[slot] for slot in SLOTS]))
    with csv_path.open("rb") as stream:
        prediction_sha = file_digest(stream, "sha256").hexdigest()
    result = {"status": "failed" if failed else "verified", "failed_slots": failed, "fixture_rows_per_slot": len(fixture),
              "comparison_scope": "amended cross-runtime development fixture only",
              "fixture_selection": "first 256 canonically ordered frozen development training keys",
              "fixture_key_sha256": key_sha, "fixture_csv_sha256": prediction_sha,
              "original_replay_sha256": sha256((INPUT / "original_replay.json").read_bytes()).hexdigest(),
              "failed_exact_compatibility_sha256": sha256((INPUT / "failed_exact_compatibility.json").read_bytes()).hexdigest(),
              "slots": reports, "runtime": host, "model_fits": 0, "protected_predictor_payload_reads": 0,
              "protected_outcome_payload_reads": 0, **peaks()}
    receipt("compatibility.json", result)
    for slot in (*LSTM_SLOTS, *(slot for slot in failed if slot not in LSTM_SLOTS)):
        row = reports[slot]
        print(f"audit {slot}: {row['raw_different_rows']} nonidentical raw values, "
              f"{row['raw_exceeding_tolerance_rows']} over bound, maximum {row['raw_max_abs_difference_mm_day']:.9g} mm/day",
              flush=True)
    require(not failed, "The amended cross-runtime fixture exceeded its approved comparison rules.")
    return result


def compare_fixture(raw, expected_raw, expected_floor, *, historical_slot=None):
    import numpy as np

    values, ref_raw, ref_floor = (np.asarray(x, dtype="<f8") for x in (raw, expected_raw, expected_floor))
    require(all(x.shape == (256,) and np.isfinite(x).all() for x in (values, ref_raw, ref_floor)),
            "The development replay case inventory or finite-value check differs.")
    require(np.array_equal(ref_floor.view("<u8"), np.maximum(ref_raw, 0).view("<u8")),
            "The original development fixture does not preserve the verified zero-floor rule.")
    bound = CROSS_RUNTIME_ABS_MM_DAY if historical_slot in LSTM_SLOTS else 0.0
    metrics = {"absolute_tolerance_mm_day": bound, "relative_tolerance": 0.0,
               "raw_sign_changes": int(np.count_nonzero(np.sign(values) != np.sign(ref_raw))),
               "raw_signbit_changes": int(np.count_nonzero(np.signbit(values) != np.signbit(ref_raw))),
               "clipping_status_changes": int(np.count_nonzero((values < 0) != (ref_raw < 0)))}
    exact = accepted = True
    for key, submitted, expected in (("raw", values, ref_raw), ("zero_floor", np.maximum(values, 0), ref_floor)):
        delta = np.abs(submitted - expected)
        different = int(np.count_nonzero(submitted.view("<u8") != expected.view("<u8")))
        exceeded = int(np.count_nonzero(delta > bound))
        exact &= different == 0
        accepted &= (exceeded == 0 if bound else different == 0)
        metrics.update({f"{key}_different_rows": different, f"{key}_exceeding_tolerance_rows": exceeded,
                        f"{key}_max_abs_difference_mm_day": float(delta.max()),
                        f"{key}_mean_abs_difference_mm_day": float(delta.mean()),
                        f"{key}_rms_difference_mm_day": float(np.sqrt(np.mean(delta ** 2)))})
    return {**metrics, "exact": exact, "accepted": accepted}


def tabular_prediction(slot, matrices, names, config, length):
    import numpy as np
    import xgboost as xgb

    from src.models.development_baselines import Ridge
    from stage_07_final_training_worker import array_hash, xgboost_parameter_digest

    root = INPUT / "models" / slot
    if slot == "regional_reference":
        raw = np.full(length, read_json(root / "model.json")["median_mm_day"])
        return raw, array_hash(raw[:1], "<f8")
    features = matrices[TABULAR_ARM[slot]]
    if slot in ("B1", "B2"):
        with np.load(root / "model.npz", allow_pickle=False) as payload, np.load(
                root / "normalization.npz", allow_pickle=False) as norm:
            ridge = Ridge(norm["mean"], norm["scale"], payload["coefficients"], float(payload["intercept"]))
        require(all(a.shape == (28,) and np.isfinite(a).all() for a in (ridge.mean, ridge.scale, ridge.coefficients))
                and (ridge.scale > 0).all(), "Ridge model or preprocessing schema differs.")
        return ridge.predict(features), array_hash(np.append(ridge.coefficients, ridge.intercept), "<f8")
    booster = xgb.Booster(params={"device": "cpu", "nthread": 2}, model_file=root / "model.ubj")
    require(booster.feature_names == names and booster.num_boosted_rounds() == config["xgboost"]["rounds"],
            "The XGBoost feature inventory or number of rounds differs.")
    return booster.predict(xgb.DMatrix(features, feature_names=names, nthread=2)), xgboost_parameter_digest(booster)


def approved_inputs(config, schema, primary, strict):
    import numpy as np

    from src.features.baseline_weather import feature_vector
    from src.features.regional_lstm_weather import DailyWeather

    members = [row["gauge_id"] for row in primary["cases"]]
    subset = {row["gauge_id"] for row in strict["cases"]}
    require(len(members) == 24 and members == sorted(set(members)) and len(subset) == 15 and subset <= set(members),
            "The frozen protected population or strict subset differs.")
    start, end = map(date.fromisoformat, config["target_dates"])
    first = start - timedelta(days=HISTORY)
    dates = calendar(start, end)
    labels = calendar(first, end - timedelta(days=1))
    require(len(dates) == 5754 and len(labels) == len(dates) + HISTORY - 1
            and [labels[0], labels[-1]] == config["weather_labels_used"], "The pinned predictor calendar differs.")
    base = INPUT / "predictors"
    day_count = len(labels)
    nkeys = len(dates) * len(members)
    weather = np.empty((len(members), day_count, 6), dtype="<f4")
    terrain = np.empty((len(members), 2), dtype="<f4")
    matrices = {arm: np.load(base / f"tabular_{arm}.npy", mmap_mode="r", allow_pickle=False)
                for arm in ("daymet", "pardig")}
    require(all(x.shape == (nkeys, 28) and x.dtype == "<f8" and np.isfinite(x).all() for x in matrices.values()),
            "Frozen predictor matrices contain invalid values or have the wrong schema.")
    inventory = list(rows(INPUT / "feature_inventory.csv"))
    names = [row["feature"] for row in inventory]
    require(len(names) == len(set(names)) == 28 and names == schema["tabular_feature_order"]
            and schema["sequence_weather_shape"] == [90, 5]
            and schema["sequence_weather_order"] == {"Daymet": [RAIN[0], *WEATHER], "PARDIG-LR": [RAIN[1], *WEATHER]}
            and schema["sequence_terrain_order"] == list(TERRAIN), "The pinned feature schema differs.")
    shared = [i for i, col in enumerate(inventory) if col["B1_source"] == col["B2_source"]]
    require(np.array_equal(matrices["daymet"][:, shared], matrices["pardig"][:, shared]),
            "Shared predictors differ across the two frozen matrices.")
    weather_rows = iter(rows(base / "daily_weather.csv"))
    target_rows = iter(rows(base / "eligible_keys.csv"))
    keys, endpoints = [], []
    sample_checks = 0
    for i, gauge in enumerate(members):
        days = []
        for j, label in enumerate(labels):
            row = next(weather_rows)
            require(tuple(row) == WEATHER_FIELDS and (row["gauge_id"], row["weather_date_label"]) == (gauge, label),
                    "A weather row has unapproved fields, dates or gauge order.")
            numeric = {field: float(row[field]) for field in (*RAIN, *WEATHER, *TERRAIN)}
            days.append(numeric)
            weather[i, j] = [numeric[field] for field in (*RAIN, *WEATHER)]
            values = [numeric[field] for field in TERRAIN]
            if j == 0:
                terrain[i] = values
            require(all(numeric[field] == days[0][field] for field in TERRAIN), "A predictor terrain value changed within basin.")
        for j, label in enumerate(dates):
            row = next(target_rows)
            require(tuple(row) == KEY_FIELDS and (row["gauge_id"], row["target_date_label"]) == (gauge, label)
                    and row["first_weather_date_label"] == labels[j]
                    and row["last_weather_date_label"] == labels[j + HISTORY - 1]
                    and int(row["weather_row_start"]) == i * day_count + j,
                    "An eligible key is missing, duplicated, outside scope, or has an incorrect weather window.")
            keys.append((gauge, label))
            endpoints.append((i, j + HISTORY))
            if j in (0, len(dates) // 2, len(dates) - 1):
                for arm, field in zip(("daymet", "pardig"), RAIN, strict=True):
                    expected = feature_vector(days[j:j + HISTORY], days[0], field)
                    require(np.allclose(matrices[arm][i * len(dates) + j], expected, rtol=0, atol=1e-11),
                            "A frozen tabular row fails the source rainfall and weather reconstruction.")
                    sample_checks += 1
    require(next(weather_rows, None) is next(target_rows, None) is None
            and len(keys) == nkeys == primary["eligible_predictor_keys"] == 138096
            and len(subset) * len(dates) == strict["eligible_predictor_keys"] == 86310
            and np.isfinite(weather).all() and np.isfinite(terrain).all() and (weather[:, :, :2] >= 0).all(),
            "The approved predictor bundle has extra rows, invalid weather, or incorrect support.")
    daily = DailyWeather(np.datetime64(first), dict(zip(members, range(len(members)), strict=True)), weather, terrain)
    return keys, np.asarray(endpoints, dtype=np.intp), daily, matrices, names, sample_checks


def canonical_predictions(path, keys, raw):
    import numpy as np

    require(raw.shape == (len(keys), len(SLOTS)) and np.isfinite(raw).all() and len(keys) > 0
            and all(left < right for left, right in zip(keys, keys[1:])),
            "Canonical predictions require sorted unique keys and seven finite model columns.")
    clipped = np.maximum(raw, 0)
    require(np.isfinite(clipped).all() and np.array_equal(clipped[raw >= 0], raw[raw >= 0])
            and (clipped[raw < 0] == 0).all(), "Zero-floor verification failed.")
    diagnostics = {}
    for j, slot in enumerate(SLOTS):
        negative = -raw[raw[:, j] < 0, j]
        diagnostics[slot] = {"finite_raw": len(keys), "finite_zero_floor": len(keys),
                             "negative_count": len(negative), "raw_minimum_mm_day": float(raw[:, j].min()),
                             "sum_negative_magnitudes_mm_day": float(negative.sum()),
                             "maximum_negative_magnitude_mm_day": float(negative.max()) if len(negative) else 0.0,
                             "mean_negative_magnitude_mm_day": float(negative.mean()) if len(negative) else None,
                             "clipped_values": len(negative)}
    key_hash = sha256(b"gauge_id,target_date_label\n")
    header = [*KEY_COLUMNS, *(f"{slot}_{kind}_mm_day" for slot in SLOTS for kind in ("raw", "zero_floor"))]
    with path.open("x", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        for key, values, floors in zip(keys, raw, clipped, strict=True):
            key_hash.update(f"{key[0]},{key[1]}\n".encode("ascii"))
            writer.writerow((*key, *(format(x, ".17g") for pair in zip(values, floors, strict=True) for x in pair)))
    return {"prediction_key_sha256": key_hash.hexdigest(), "rows": len(keys), "columns": len(header),
            "column_names": header, "diagnostics": diagnostics, "zero_floor_verified": True}


def predict(config, host, mode):
    import numpy as np

    from stage_07_final_training_worker import lstm_prediction

    start = perf_counter()
    keys, index, daily, matrices, names, checks = approved_inputs(
        config, read_json(INPUT / "predictor_schema.json"), read_json(INPUT / "primary_population.json"),
        read_json(INPUT / "stricter_population.json"))
    raw = np.empty((len(keys), len(SLOTS)), dtype="<f8")
    times = {}
    for j, slot in enumerate(SLOTS):
        clock = perf_counter()
        root = INPUT / "models" / slot
        expected = read_json(root / "fit.json")["parameters_sha256"]
        if slot not in ("E3", "E4"):
            raw[:, j], observed = tabular_prediction(slot, matrices, names, config, len(keys))
        else:
            model, norm = load_lstm(slot, config)
            for offset in range(0, len(keys), 256):
                part = slice(offset, offset + 256)
                raw[part, j] = lstm_prediction(model, daily, index[part], slot, norm)
            observed = expected  # load_lstm verified the actual parameter digest.
        require(observed == expected and np.isfinite(raw[:, j]).all(), f"The frozen {slot} payload or predictions differ.")
        times[slot] = perf_counter() - clock
        print(f"{mode} {slot} finished", flush=True)
    result = canonical_predictions(OUTPUT / "predictions.csv", keys, raw)
    return {**result, "status": "passed", "mode": mode, "units": "mm/day", "catchments": 24,
            "stricter_catchments": 15, "stricter_keys": 86310, "held_predictions": 0, "model_fits": 0,
            "protected_outcome_payload_reads": 0, "external_acquisition_bytes": 0,
            "tabular_source_reconstructions": checks, "runtime": host, "seconds_by_slot": times,
            "wall_seconds": perf_counter() - start, **peaks()}


def run_tests():
    import unittest

    sys.path.insert(0, str(CODE / "tests"))
    suite = unittest.defaultTestLoader.loadTestsFromName("test_stage_07_prediction_lock")
    results = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    receipt("tests.json", {"total": results.testsRun, "errors": len(results.errors),
                           "failed": len(results.failures), "skipped": len(results.skipped)})
    require(results.testsRun and results.wasSuccessful() and not results.skipped, "A scientific inference test failed.")
    return {"status": "passed", "model_fits": 0, "protected_outcome_payload_reads": 0}


def check_role_inputs(mode):
    expected = set(COMMON_INPUTS)
    if mode != "preflight":
        expected.add("numerical_libraries.json")
    if mode == "audit":
        expected |= {"configuration.json", "daily.csv", "static.csv", "training_keys.csv",
                     "feature_inventory.csv", "original_replay.json", "failed_exact_compatibility.json"}
        for slot in SLOTS:
            expected |= {f"models/{slot}/{name}" for name in MODEL_INPUTS[slot] | {"fit.json", "replay_reference.npz"}}
    elif mode in ("predict", "replay"):
        expected |= {"configuration.json", "feature_inventory.csv", "predictor_schema.json",
                     "primary_population.json", "stricter_population.json"}
        expected |= {f"predictors/{name}" for name in (
            "daily_weather.csv", "eligible_keys.csv", "tabular_daymet.npy", "tabular_pardig.npy")}
        for slot in SLOTS:
            expected |= {f"models/{slot}/{name}" for name in MODEL_INPUTS[slot] | {"fit.json"}}
    else:
        require(mode == "preflight", "Unsupported worker task.")
    actual = sorted(str(path.relative_to(INPUT)) for path in INPUT.rglob("*") if path.is_file())
    require(set(actual) == expected, f"The {mode} worker has files outside its approved input inventory.")
    return actual


def main():
    if sys.argv[1] != "--confined":
        boundary = restrict(STAGE, Path(os.environ.pop("HYDROSHIFT_WORKER_ROOT")))
        env = {**os.environ, "HYDROSHIFT_WORKER_BOUNDARY": json.dumps(boundary)}
        os.execve(sys.executable, [sys.executable, "-B", __file__, "--confined", sys.argv[1]], env)
    boundary = json.loads(os.environ.pop("HYDROSHIFT_WORKER_BOUNDARY"))
    verify_worker(STAGE, boundary)
    sys.path.insert(0, str(CODE))
    mode = sys.argv[2]
    actual = check_role_inputs(mode)
    scope = verify(STAGE, read_json(INPUT / "permission_challenge.json"))
    receipt("isolation.json", {**boundary, **scope, "staged_input_inventory": actual,
                               "model_fits": 0, "protected_outcome_payload_reads": 0})
    host = runtime(mode)
    if mode == "preflight":
        result = run_tests()
    elif mode == "audit":
        result = audit(read_json(INPUT / "configuration.json"), host)
    else:
        require(mode in ("predict", "replay"), "Unsupported worker task.")
        result = predict(read_json(INPUT / "configuration.json"), host, mode)
    receipt("result.json", result)


if __name__ == "__main__":
    main()
