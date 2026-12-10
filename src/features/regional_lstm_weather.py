"""Indexed common daily weather and role-local Stage 06 normalization."""

from dataclasses import dataclass

import numpy as np

from src.data import development_profile as eda

HISTORY = 90
OFFSETS = np.arange(-HISTORY, 0)
RAIN_INDEX = {arm: index for index, arm in enumerate(("E3", "E4"))}


@dataclass(frozen=True, slots=True)
class DailyWeather:
    first: np.datetime64
    gauges: dict
    weather: np.ndarray
    terrain: np.ndarray

    def index(self, keys):
        eda.require(sorted(set(keys)) == keys, "Sequence keys must be unique and canonically ordered.")
        indices = np.fromiter((self.gauges[gauge] for gauge, _ in keys), dtype=np.intp, count=len(keys))
        targets = (np.array([day for _, day in keys], dtype="datetime64[D]") - self.first).astype(np.intp)
        eda.require(((targets >= HISTORY) & (targets < self.weather.shape[1])).all(),
                    "A sequence is outside the complete daily weather calendar.")
        return np.column_stack((indices, targets))

    def batches(self, index, arm, normalization):
        basin, target = index.T
        channel = [RAIN_INDEX[arm], 2, 3, 4, 5]
        weather = self.weather[basin[:, None, None], target[:, None, None] + OFFSETS[None, :, None], channel]
        weather = (weather - normalization["weather_mean"][channel]) / normalization["weather_scale"][channel]
        terrain = (self.terrain[basin] - normalization["terrain_mean"]) / normalization["terrain_scale"]
        return weather, terrain


def read_weather(rows, statics, first, last):
    gauges = {gauge: index for index, gauge in enumerate(sorted(statics))}
    length = (last - first).days + 1
    counts = np.zeros(len(gauges), dtype=np.intp)
    weather = np.empty((len(gauges), length, 6), dtype=np.float32)
    terrain = np.array([[float(statics[gauge][field]) for field in eda.STATICS] for gauge in gauges], dtype=np.float32)
    for row in rows:
        gauge = row["gauge_id"]
        if gauge not in gauges:
            continue
        basin = gauges[gauge]
        pos = counts[basin]
        label = first + int(pos) * eda.DAY
        eda.require(pos < length and row["date_label"] == label.isoformat()
                    and row["common_utc_history_days"] == str(pos + 1)
                    and row["daymet_weather_complete"] == row["common_rain_available"] == "True"
                    and all(row[field] == statics[gauge][field] for field in eda.STATICS),
                    f"Incomplete or changed weather or terrain at {gauge} {label}.")
        weather[basin, pos] = [float(row[field]) for field in (*eda.RAIN, *eda.WEATHER)]
        counts[basin] += 1
    eda.require(len(gauges) > 0 and (counts == length).all() and np.isfinite(weather).all()
                and (weather[:, :, :2] >= 0).all() and np.isfinite(terrain).all(),
                "The common daily weather or terrain calendar is incomplete or nonfinite.")
    return DailyWeather(np.datetime64(first), gauges, weather, terrain)


def training_normalizer(daily, index):
    """Count the multiplicity of each daily row without materializing the windows."""
    basin, end = index.T
    gauges, counts = np.unique(basin, return_counts=True)
    weights = np.zeros(daily.weather.shape[:2], dtype=np.float64)
    for gauge, count in zip(gauges, counts, strict=True):
        ends = end[basin == gauge]
        difference = np.bincount(ends - HISTORY, minlength=weights.shape[1])
        difference -= np.bincount(ends, minlength=weights.shape[1])
        weights[gauge] = difference.cumsum() / (len(gauges) * int(count) * HISTORY)
    eda.require(np.isclose(weights.sum(), 1) and (weights >= 0).all(), "Invalid training window normalization weights.")
    use = weights > 0
    weather = daily.weather[use].astype(np.float64)
    daily_weights = weights[use]
    average = np.average(weather, axis=0, weights=daily_weights)
    weather_scale = np.sqrt(np.average((weather - average) ** 2, axis=0, weights=daily_weights))
    weather_scale[np.ptp(weather, axis=0) == 0] = 1
    terrain = daily.terrain[gauges].astype(np.float64)
    terrain_scale = terrain.std(axis=0)
    terrain_scale[terrain_scale == 0] = 1
    return {name: values.astype(np.float32) for name, values in {
        "weather_mean": average, "weather_scale": weather_scale,
        "terrain_mean": terrain.mean(axis=0), "terrain_scale": terrain_scale,
    }.items()}
