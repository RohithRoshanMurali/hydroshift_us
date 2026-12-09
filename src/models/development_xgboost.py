"""Frozen regional XGBoost weighting, scoring and configuration checks."""

import json
from math import fsum, isclose, isfinite

from src.data.development_profile import require
from src.models.development_baselines import basin_weights


def weighted_training(keys, observations):
    import numpy as np

    gauges = [gauge for gauge, _ in keys]
    normalized, counts = basin_weights(gauges)
    weights = np.asarray(normalized, dtype=np.float64) * len(keys)
    targets = np.array([observations[key][0] for key in keys], dtype=np.float64)
    require(np.isfinite(targets).all() and (targets >= 0).all() and (weights > 0).all(),
            "Training labels and basin weights must be finite and physically valid.")
    expected = len(keys) / len(counts)
    start = 0
    for gauge, count in counts.items():
        end = start + count
        require(all(item == gauge for item in gauges[start:end])
                and isclose(fsum(weights[start:end]), expected, rel_tol=1e-14), f"Invalid total mass at {gauge}.")
        start = end
    require(isclose(float(weights.mean()), 1, rel_tol=1e-14), "Training weights do not have mean one.")
    base = fsum(weights * targets) / fsum(weights)
    return targets, weights, base, dict(counts)


def prediction_array(values, expected_rows):
    import numpy as np

    values = np.asarray(values, dtype=np.float64)
    require(values.shape == (expected_rows,) and np.isfinite(values).all(),
            "XGBoost returned nonfinite or misaligned prediction rows.")
    return values


def equal_basin_mae(keys, observations, raw, minimum):
    from itertools import groupby

    groups = []
    require(len(keys) > 0 and len(keys) == len(raw), "Inner MAE requires nonempty matched predictor cases.")
    for _, group in groupby(zip(keys, raw, strict=True), key=lambda row: row[0][0]):
        errors = [abs(max(0.0, float(pred)) - observations[key][0]) for key, pred in group]
        require(len(errors) >= minimum, "Inner validation basin under the frozen support minimum.")
        groups.append(fsum(errors) / len(errors))
    return fsum(groups) / len(groups)


def select_configuration(inner_receipts, spec, use_fallback=False):
    if use_fallback:
        require(not inner_receipts, "Fallback has zero scheduled inner fits.")
        return {"method": "fallback", **spec["fallback"], "candidates": []}
    expected = {(name, arm, depth) for name in ("I1", "I2") for arm in spec["arms"] for depth in spec["depths"]}
    indexed = {(row["inner"], row["arm"], row["max_depth"]): row for row in inner_receipts}
    require(indexed.keys() == expected and len(indexed) == len(inner_receipts), "Incomplete inner checkpoint receipts.")
    candidates = []
    for depth in spec["depths"]:
        for rounds in spec["round_checkpoints"]:
            scores = [indexed[inner, arm, depth]["mae_mm_day"][str(rounds)]
                      for inner in ("I1", "I2") for arm in spec["arms"]]
            require(all(isfinite(score) and score >= 0.0 for score in scores), "Invalid inner MAE checkpoint score.")
            candidates.append({"max_depth": depth, "rounds": rounds, "mean_mae_mm_day": fsum(scores) / len(scores)})
    winner = min(candidates, key=lambda row: (row["mean_mae_mm_day"], row["rounds"], row["max_depth"]))
    return {"method": "nested_mae", **winner, "candidates": candidates}


def verify_booster(booster, names, params, rounds):
    config = json.loads(booster.save_config())
    learner = config["learner"]
    generic = learner["generic_param"]
    gradient = learner["gradient_booster"]
    base = json.loads(learner["learner_model_param"]["base_score"])
    if isinstance(base, list):
        require(len(base) == 1, "Expected a single-target XGBoost base intercept.")
        base = base[0]
    require(generic["device"] == "cpu" and int(generic["nthread"]) == int(params["nthread"])
            and gradient["name"] == "gbtree" and gradient["gbtree_train_param"]["tree_method"] == "hist"
            and learner["objective"]["name"] == params["objective"] and booster.feature_names == names
            and booster.num_boosted_rounds() == rounds and isclose(base, params["base_score"], rel_tol=2e-7),
            "XGBoost fitted configuration differs from the frozen CPU regression run.")
    return config
