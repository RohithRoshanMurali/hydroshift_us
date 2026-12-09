"""Prepare matched sensitivity matrices using the frozen Ridge implementation."""

from math import fsum, isfinite

from src.data import development_profile as eda
from src.evaluation.sensitivity_masks import PARDIG_VARIANTS
from src.features import baseline_weather
from src.features import sensitivity_weather
from src.models.development_baselines import BasinFeatures


def select_weather(rows, statics, first, last, rain_fields):
    """Read complete frozen catchment calendars and approved weather columns."""
    authorised = {eda.RAIN[0], *PARDIG_VARIANTS}
    eda.require(set(rain_fields) <= authorised, "Unexpected precipitation column in sensitivity run.")
    fields = (*dict.fromkeys(rain_fields), *eda.WEATHER)
    histories = {gauge: {field: [] for field in fields} for gauge in statics}
    for row in rows:
        gauge = row["gauge_id"]
        if gauge not in histories:
            continue
        history = histories[gauge]
        i = len(history[fields[0]])
        label = first + i * eda.DAY
        eda.require(label <= last and row["date_label"] == label.isoformat()
                    and row["common_all_windows_history_days"] == str(i + 1)
                    and row["daymet_weather_complete"] == "True"
                    and all(row[field] == statics[gauge][field] for field in eda.STATICS),
                    f"Weather calendar or static columns differ from the sensitivity freeze: {gauge} {label}.")
        for field in fields:
            value = float(row[field])
            eda.require(isfinite(value) and (field not in authorised or value >= 0),
                        f"Invalid approved weather value: {gauge} {label} {field}.")
            history[field].append(value)
    expected = (last - first).days + 1
    eda.require(all(len(history[fields[0]]) == expected for history in histories.values()),
                "Incomplete sensitivity weather calendar.")
    return histories


def _column(history, static, feature, width, label_count, precipitation):
    field = precipitation if feature.field == baseline_weather.PRECIPITATION else feature.field
    length = label_count - width
    if feature.statistic == "static":
        return [float(static[field])] * length
    values = history[field]
    start, end = width - feature.end_lag, label_count - feature.end_lag
    if feature.statistic == "value":
        return values[start - 1:end - 1]
    divisor = feature.days if feature.statistic == "mean" else 1
    return [fsum(values[stop - feature.days:stop]) / divisor for stop in range(start, end)]


def feature_matrices(histories, statics, first, sources, history_days, include_statics=True):
    """Compute shared columns once and keep the same issue-relative sums as 04.6."""
    import numpy as np

    recipe = sensitivity_weather.feature_recipe(history_days, include_statics)
    matrices = {}
    for gauge, history in histories.items():
        first_column = next(iter(history.values()))
        calendar_days = len(first_column)
        shared = {
            feature.name: _column(history, statics[gauge], feature, history_days, calendar_days, "")
            for feature in recipe if feature.field != baseline_weather.PRECIPITATION
        }
        by_arm = {
            arm: np.column_stack([
                (_column(history, statics[gauge], feature, history_days, calendar_days, precipitation)
                 if feature.field == baseline_weather.PRECIPITATION else shared[feature.name])
                for feature in recipe
            ])
            for arm, precipitation in sources.items()
        }
        eda.require(all(matrix.shape == (calendar_days - history_days, len(recipe))
                        and np.isfinite(matrix).all() for matrix in by_arm.values()), f"Invalid feature matrix for {gauge}.")
        matrices[gauge] = BasinFeatures(first + history_days * eda.DAY, by_arm)
    return matrices
