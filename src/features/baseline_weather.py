"""Frozen 90-day weather features for the HydroShift-US Ridge baselines."""

from dataclasses import dataclass
from math import fsum

from src.data import development_profile as eda

HISTORY_DAYS = 90
PRECIPITATION = "precipitation"
WEATHER_UNITS = dict(zip(
    eda.WEATHER, ("deg C", "deg C", "W/m^2", "Pa"), strict=True,
))
STATIC_UNITS = dict(zip(eda.STATICS, ("m", "m/km"), strict=True))


@dataclass(frozen=True, slots=True)
class Feature:
    name: str
    field: str
    statistic: str
    unit: str
    days: int = 1
    end_lag: int = 0


FEATURES = (
    Feature("precipitation_t", PRECIPITATION, "value", "mm/day"),
    *(Feature(f"{field}_t", field, "value", unit) for field, unit in WEATHER_UNITS.items()),
    *(Feature(f"precipitation_t_minus_{lag}d", PRECIPITATION, "value", "mm/day", end_lag=lag)
      for lag in (1, 2, 6)),
    *(Feature(f"precipitation_sum_{days}d", PRECIPITATION, "sum", "mm", days=days)
      for days in (3, 7, 14, 30, HISTORY_DAYS)),
    Feature("precipitation_prior_7d_excluding_t", PRECIPITATION, "sum", "mm", days=7, end_lag=1),
    *(Feature(f"{field}_mean_{days}d", field, "mean", unit, days=days)
      for field, unit in WEATHER_UNITS.items() for days in (7, 30, HISTORY_DAYS)),
    *(Feature(field, field, "static", unit, days=0) for field, unit in STATIC_UNITS.items()),
)


def feature_inventory(arms):
    """Give the exact columns and issue-relative inclusive interval for each feature."""
    eda.require((arms["B1"], arms["B2"]) == eda.RAIN, "The approved precipitation fields changed.")
    return [
        {
            "feature": feature.name,
            "B1_source": arms["B1"] if feature.field == PRECIPITATION else feature.field,
            "B2_source": arms["B2"] if feature.field == PRECIPITATION else feature.field,
            "aggregation": feature.statistic, "unit": feature.unit,
            "first_day_relative_to_issue": 1 - feature.end_lag - feature.days if feature.days else None,
            "last_day_relative_to_issue": -feature.end_lag if feature.days else None,
        }
        for feature in FEATURES
    ]


def feature_vector(weather, static, precipitation_field):
    """Produce features from exactly t-89 through t in ascending order."""
    eda.require(precipitation_field in eda.RAIN and len(weather) == HISTORY_DAYS,
                "Ridge requires an approved precipitation field and a full 90-day history.")
    values = []
    for feature in FEATURES:
        if feature.statistic == "static":
            values.append(float(static[feature.field]))
            continue
        field = precipitation_field if feature.field == PRECIPITATION else feature.field
        stop = HISTORY_DAYS - feature.end_lag
        if feature.statistic == "value":
            values.append(weather[stop - 1][field])
            continue
        total = fsum(weather[i][field] for i in range(stop - feature.days, stop))
        values.append(total / feature.days if feature.statistic == "mean" else total)
    return values
