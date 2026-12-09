"""Training-role data access and deterministic weighted baseline calculations."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from math import isfinite, lcm

from src.data import development_profile as eda
from src.features import baseline_weather

ARMS = ("regional_reference", "B1", "B2")


@dataclass(frozen=True, slots=True)
class BasinFeatures:
    first_target: date
    matrices: dict

    def interval(self, row, arm):
        first = date.fromisoformat(row["predictor_target_first"])
        last = date.fromisoformat(row["predictor_target_last"])
        start, end = (first - self.first_target).days, (last - self.first_target).days + 1
        matrix = self.matrices[arm]
        eda.require(0 <= start < end <= len(matrix) and end - start == int(row["predictor_keys"]),
                    f"Feature interval disagrees with the fold role for {row['gauge_id']}.")
        return matrix[start:end]


def weather_histories(rows, statics, first, last):
    """Read approved weather and shared terrain for the Population A calendars."""
    expected = (last - first).days + 1
    by_gauge = {gauge: [] for gauge in statics}
    for row in rows:
        gauge = row["gauge_id"]
        if gauge not in by_gauge:
            continue
        index = len(by_gauge[gauge])
        label = first + index * eda.DAY
        eda.require(label <= last and row["date_label"] == label.isoformat()
                    and row["common_utc_history_days"] == str(index + 1)
                    and row["daymet_weather_complete"] == row["common_rain_available"] == "True"
                    and all(row[field] == statics[gauge][field] for field in eda.STATICS),
                    f"Unexpected weather calendar or static values at {gauge} {label}.")
        values = {field: float(row[field]) for field in (*eda.RAIN, *eda.WEATHER)}
        eda.require(all(isfinite(v) for v in values.values()) and min(values[f] for f in eda.RAIN) >= 0,
                    f"Invalid approved weather value at {gauge} {label}.")
        by_gauge[gauge].append(values)
    eda.require(all(len(rows) == expected for rows in by_gauge.values()), "A weather calendar is incomplete.")
    return by_gauge


def construct_features(histories, statics, first, sources, inventory):
    import numpy as np

    width = baseline_weather.HISTORY_DAYS
    common = [i for i, row in enumerate(inventory) if row["B1_source"] == row["B2_source"]]
    first_target = first + width * eda.DAY
    features = {}
    for gauge, series in histories.items():
        arrays = {}
        for arm in ("B1", "B2"):
            arrays[arm] = np.array([
                baseline_weather.feature_vector(series[end - width:end], statics[gauge], sources[arm])
                for end in range(width, len(series))
            ], dtype=np.float64)
        eda.require(all(x.shape == (len(series) - width, len(inventory)) and np.isfinite(x).all()
                        for x in arrays.values()) and np.array_equal(arrays["B1"][:, common], arrays["B2"][:, common]),
                    f"Paired features are nonfinite or shared inputs differ for {gauge}.")
        features[gauge] = BasinFeatures(first_target, arrays)
    return features


def role_keys(roles):
    keys = []
    for row in roles:
        if not int(row["predictor_keys"]):
            continue
        first = date.fromisoformat(row["predictor_target_first"])
        last = date.fromisoformat(row["predictor_target_last"])
        eda.require((last - first).days + 1 == int(row["predictor_keys"])
                    and row["target_first"] <= first.isoformat() <= last.isoformat() <= row["target_last"],
                    "A predictor interval is inconsistent with the frozen target dates.")
        keys.extend((row["gauge_id"], (first + i * eda.DAY).isoformat())
                    for i in range(int(row["predictor_keys"])))
    eda.require(len(set(keys)) == len(keys), "Duplicate target key in a fold role.")
    return keys


def training_observations(rows, training_keys, accepted_flags):
    """Access discharge fields only after the exact training key is admitted."""
    labels = {}
    found = set()
    for row in rows:
        key = row["gauge_id"], row["date_label"]
        if key not in training_keys:
            continue
        eda.require(key not in found, f"Duplicate training target: {key}.")
        found.add(key)
        depth, flag = eda.flow_value(row[eda.FLOW], row["discharge_qc"], row["discharge_row_present"])
        if flag in accepted_flags:
            labels[key] = (depth, flag)
    eda.require(found == training_keys, "An expected training target key is missing from the source calendar.")
    eda.require(bool(labels), "A baseline fold has no eligible training targets.")
    return labels


def basin_weights(gauges):
    counts = Counter(gauges)
    eda.require(bool(counts), "Expected nonempty training gauge support.")
    base = {gauge: 1 / (len(counts) * count) for gauge, count in counts.items()}
    return [base[gauge] for gauge in gauges], counts


def lower_basin_median(targets, gauges, counts):
    """Compute the lower inverse weighted CDF at half with exact integer weights."""
    unit = lcm(*counts.values())
    reached = 0
    for target, gauge in sorted(zip(targets, gauges, strict=True)):
        reached += unit // counts[gauge]
        if reached * 2 >= unit * len(counts):
            return float(target)
    raise ValueError("Could not compute the training regional median.")


@dataclass(frozen=True, slots=True)
class Ridge:
    mean: object
    scale: object
    coefficients: object
    intercept: float

    def predict(self, features):
        scaled = (features - self.mean) / self.scale
        return scaled @ self.coefficients + self.intercept


def fit_ridge(features, targets, weights, penalty, constant_scale):
    import numpy as np

    weights = weights / weights.sum()
    w = weights[:, None]
    mean = np.sum(w * features, axis=0)
    centered = features - mean
    scale = np.sqrt(np.sum(w * centered ** 2, axis=0))
    constant = np.all(features == features[0], axis=0) | (scale == 0)
    mean[constant] = features[0, constant]
    scale[constant] = constant_scale
    standardized = (features - mean) / scale
    intercept = float(weights @ targets)
    system = standardized.T @ (w * standardized) + penalty * np.eye(features.shape[1])
    response = standardized.T @ (weights * (targets - intercept))
    coefficients = np.linalg.solve(system, response)
    eda.require(np.isfinite(coefficients).all() and np.isfinite(scale).all() and isfinite(intercept),
                "The training-only Ridge solve returned nonfinite parameters.")
    return Ridge(mean, scale, coefficients, intercept)
