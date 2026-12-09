"""Prespecified feature inventories for Task 04.7."""

from dataclasses import replace

from src.data import development_profile as eda
from src.features import baseline_weather as baseline

HISTORIES = (30, 90, 180, 365)


def feature_recipe(history, include_statics=True):
    eda.require(history in HISTORIES, "Weather history is outside the sensitivity protocol.")
    features, seen = [], set()
    for feature in baseline.FEATURES:
        if not include_statics and feature.statistic == "static":
            continue
        if feature.days == baseline.HISTORY_DAYS:
            feature = replace(feature, days=history, name=feature.name.replace("90d", f"{history}d"))
        identity = feature.field, feature.statistic, feature.days, feature.end_lag
        if identity not in seen:
            features.append(feature)
            seen.add(identity)
    eda.require(all(f.days + f.end_lag <= history for f in features), "A feature reaches beyond its history.")
    return tuple(features)


def inventory_rows():
    recipes = [(f"H{history}", history, True) for history in HISTORIES] + [("H90_weather_only", 90, False)]
    for name, history, use_statics in recipes:
        for index, feature in enumerate(feature_recipe(history, use_statics)):
            yield {
                "recipe": name, "history_days": history, "position": index + 1,
                "feature": feature.name, "source": feature.field, "aggregation": feature.statistic,
                "unit": feature.unit,
                "first_day_relative_to_issue": 1 - feature.end_lag - feature.days if feature.days else None,
                "last_day_relative_to_issue": -feature.end_lag if feature.days else None,
            }
