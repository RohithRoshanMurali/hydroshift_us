"""Validate retrospective daily integration on the cached CAMELS anchor tile."""

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from itertools import pairwise
from math import fsum, isclose, isfinite
from pathlib import Path
from time import perf_counter


ORIGIN_DATE = date(1999, 1, 1)
ORIGIN_UTC = datetime(1999, 1, 1, tzinfo=timezone.utc)
WINDOW_STARTS = (date(2004, 7, 1), date(2010, 7, 1))
WINDOW_DAYS = 14
MINUTES_PER_DAY = 1440
CADENCE_MINUTES = 15
RATE_CAP_MM_H = 75.0
CAP_TOLERANCE_MM_H = 0.00001


def validate_timestamps(minutes, start_minute, end_minute):
    """Require both endpoints and one frame for each 15-minute slot."""
    if len(minutes) == 0 or minutes[0] != start_minute or minutes[-1] != end_minute:
        raise ValueError("Source times do not include the exact expected start and end.")
    for previous, current in pairwise(minutes):
        if current - previous != CADENCE_MINUTES:
            raise ValueError(f"Expected 15 minutes between source times {previous} and {current}.")
    if end_minute <= start_minute or start_minute % CADENCE_MINUTES:
        raise ValueError("Integration requires a positive window on the 15-minute grid.")


def weighted_basin_rate(cell_rates_mm_h, weights):
    """Return a rate and valid-area fraction for one timestamp."""
    if len(cell_rates_mm_h) != len(weights) or not weights:
        raise ValueError("Cell rates and basin weights must match and be nonempty.")
    if any(not isfinite(weight) or weight <= 0 for weight in weights) or not isclose(fsum(weights), 1):
        raise ValueError("Basin weights must be positive and sum to one.")
    valid = [isfinite(rate) and rate >= 0 for rate in cell_rates_mm_h]
    if not all(valid):
        return None, fsum(weight for weight, usable in zip(weights, valid) if usable)
    return fsum(rate * weight for rate, weight in zip(cell_rates_mm_h, weights)), 1.0


def integrate_rates(minutes, rates_mm_h, start_minute, end_minute):
    """Return depths in mm using right endpoints and a trapezoidal sensitivity."""
    validate_timestamps(minutes, start_minute, end_minute)
    if len(rates_mm_h) != len(minutes):
        raise ValueError("Expected one basin rate per source timestamp.")
    usable = [rate is not None and isfinite(rate) and rate >= 0 for rate in rates_mm_h]
    intervals_h = [(current - previous) / 60 for previous, current in pairwise(minutes)]
    right = None
    trapezoid = None
    if all(usable[1:]):
        right = fsum(rate * hours for rate, hours in zip(rates_mm_h[1:], intervals_h))
    if all(usable):
        trapezoid = fsum(
            (rate_before + rate_after) / 2 * hours
            for (rate_before, rate_after), hours in zip(pairwise(rates_mm_h), intervals_h)
        )
    return right, trapezoid


def check_synthetic():
    if weighted_basin_rate([0.0, 8.0], [.25, .75]) != (6.0, 1.0):
        raise ValueError("Synthetic weighted rate should be 6 mm/h.")
    if weighted_basin_rate([0.0, float("nan")], [.25, .75]) != (None, .25):
        raise ValueError("Missing area should produce a null rate and 25% coverage.")
    cases = (
        ([2, 2, 2, 2, 2], (2.0, 2.0)),
        ([0, 0, 0, 0, 8], (2.0, 1.0)),
        ([None, 2, 2, 2, 2], (2.0, None)),
        ([0, 0, None, 0, 0], (None, None)),
        ([0, 0, 0, 0, 0], (0.0, 0.0)),
    )
    for rates, expected in cases:
        if integrate_rates([0, 15, 30, 45, 60], rates, 0, 60) != expected:
            raise ValueError(f"Synthetic integration failed for {rates}.")
    for invalid_minutes in ([0, 15, 45, 60], [0, 15, 15, 30, 45, 60], [0, 15, 30, 45]):
        try:
            validate_timestamps(invalid_minutes, 0, 60)
        except ValueError:
            continue
        raise ValueError(f"Synthetic timestamp validation accepted {invalid_minutes}.")
    leap_start = (date(2004, 2, 29) - ORIGIN_DATE).days * MINUTES_PER_DAY
    leap_minutes = range(leap_start, leap_start + MINUTES_PER_DAY + 1, CADENCE_MINUTES)
    if integrate_rates(leap_minutes, [1.0] * 97, leap_minutes[0], leap_minutes[-1]) != (24.0, 24.0):
        raise ValueError("Synthetic leap day should have 24 mm at 1 mm/h.")


def inspect_days(start_day, minutes, cell_series, weights):
    frame_rates = list(zip(*cell_series, strict=True))
    basin_rates, coverage = zip(*(weighted_basin_rate(rates, weights) for rates in frame_rates))
    days, wet_examples = [], []
    for day_index in range(WINDOW_DAYS):
        day = start_day + timedelta(days=day_index)
        start = (day - ORIGIN_DATE).days * MINUTES_PER_DAY
        offset = day_index * (MINUTES_PER_DAY // CADENCE_MINUTES)
        slots = slice(offset, offset + 97)
        day_minutes, day_rates = minutes[slots], basin_rates[slots]
        right, trapezoid = integrate_rates(day_minutes, day_rates, start, start + MINUTES_PER_DAY)
        days.append({
            "date_utc": day.isoformat(),
            "pardig_right_mm": right,
            "pardig_trapezoid_mm": trapezoid,
            "valid_right_frames_of_96": sum(rate is not None for rate in day_rates[1:]),
            "minimum_valid_area_fraction_at_right_endpoints": min(coverage[slots][1:]),
            "start_endpoint_rate_mm_h": day_rates[0],
            "end_endpoint_rate_mm_h": day_rates[-1],
        })
        for frame in range(offset + 1, offset + 97):
            if basin_rates[frame] is not None and basin_rates[frame] > 0 and basin_rates[frame - 1] is not None:
                wet_examples.append((basin_rates[frame], frame))
    sample = None
    if wet_examples:
        _, frame = max(wet_examples)
        previous, current = minutes[frame - 1:frame + 1]
        right, trapezoid = integrate_rates([previous, current], basin_rates[frame - 1:frame + 1], previous, current)
        sample = {
            "start_utc": (ORIGIN_UTC + timedelta(minutes=previous)).isoformat(),
            "end_utc": (ORIGIN_UTC + timedelta(minutes=current)).isoformat(),
            "interval_minutes": int(current - previous),
            "cell_weights": weights,
            "cell_rates_mm_h_at_start": frame_rates[frame - 1],
            "cell_rates_mm_h_at_end": frame_rates[frame],
            "basin_rates_mm_h_at_endpoints": basin_rates[frame - 1:frame + 1],
            "right_mm": right,
            "trapezoid_mm": trapezoid,
        }
    finite_rates = [rate for series in cell_series for rate in series if isfinite(rate)]
    limits = {
        "max_cell_rate_mm_h": max(finite_rates, default=None),
        "negative_cell_samples": sum(rate < 0 for rate in finite_rates),
        "nonfinite_cell_samples": sum(len(series) for series in cell_series) - len(finite_rates),
        "cell_samples_at_reported_cap": sum(abs(rate - RATE_CAP_MM_H) <= CAP_TOLERANCE_MM_H for rate in finite_rates),
        "cell_samples_above_reported_cap": sum(rate > RATE_CAP_MM_H + CAP_TOLERANCE_MM_H for rate in finite_rates),
    }
    return {"days": days, "positive_interval_example": sample, "rate_limits": limits}


def inspect_anchor(raw, tables, report):
    import requests

    from colab_pardig_sample import (
        GAUGE_ID, LAYOUT, STORE, chunk_shape, chunk_url, decode_chunk, read_object,
    )

    plan = json.loads((tables / "stage_02_pardig_pilot_plan.json").read_text())
    first = json.loads((tables / "stage_02_pardig_first_tile.json").read_text())
    basin, = (basin for basin in plan["basins"] if basin["gauge_id"] == GAUGE_ID)
    cells = basin["cell_weights"]
    key = first["saved_tile"]
    tile_j, tile_i = map(int, key.split("/")[-2:])
    if {(cell["latitude_index"] // 5, cell["longitude_index"] // 5) for cell in cells} != {(tile_j, tile_i)}:
        raise ValueError("The selected anchor cells fall outside the cached tile.")
    tile_receipt, = (item for item in first["requests"] if item["url"] == f"{STORE}/precipitation/c/0/{tile_j}/{tile_i}")
    raw_tile = (raw / key).read_bytes()
    if hashlib.sha256(raw_tile).hexdigest() != tile_receipt["sha256"]:
        raise ValueError("Cached precipitation SHA-256 differs from the verified receipt.")
    report["precipitation_source"] = tile_receipt
    metadata_probe = json.loads((tables / "stage_02_pardig_metadata_probe.json").read_text())
    metadata_bytes = (raw / f"zarr_metadata/{LAYOUT}/precipitation/zarr.json").read_bytes()
    if hashlib.sha256(metadata_bytes).hexdigest() != metadata_probe[f"{LAYOUT}/precipitation"]["sha256"]:
        raise ValueError("Cached precipitation metadata does not match the verified receipt.")
    precipitation = json.loads(metadata_bytes)
    if (
        precipitation["dimension_names"] != ["time", "latitude", "longitude"]
        or chunk_shape(precipitation) != (876576, 5, 5)
        or precipitation["attributes"].get("units") != "m h**-1"
        or precipitation["attributes"].get("step_type") != "instant"
    ):
        raise ValueError("The source must provide the verified tile layout and instantaneous rates in m/h.")
    tile = decode_chunk(raw_tile, precipitation)
    report["decoded_tile_bytes"] = tile.nbytes
    time_bytes = (raw / "zarr_metadata/zarr/time/zarr.json").read_bytes()
    time_metadata_receipt, = (item for item in first["requests"] if item["url"] == f"{STORE}/time/zarr.json")
    if hashlib.sha256(time_bytes).hexdigest() != time_metadata_receipt["sha256"]:
        raise ValueError("Cached time metadata does not match the time-series layout receipt.")
    time_metadata = json.loads(time_bytes)
    if (
        time_metadata["attributes"].get("units") != "minutes since 1999-01-01 00:00:00"
        or time_metadata["attributes"].get("calendar") != "proleptic_gregorian"
    ):
        raise ValueError("Unexpected time units or calendar.")
    size, = chunk_shape(time_metadata)
    weights = [cell["weight"] for cell in cells]
    with requests.Session() as session:
        session.trust_env = False
        for day in WINDOW_STARTS:
            start = (day - ORIGIN_DATE).days * MINUTES_PER_DAY
            end = start + WINDOW_DAYS * MINUTES_PER_DAY
            first_frame, last_frame = start // CADENCE_MINUTES, end // CADENCE_MINUTES
            index, offset = divmod(first_frame, size)
            if last_frame // size != index:
                raise ValueError("This bounded probe expects each window within one known time chunk.")
            url = chunk_url("time", time_metadata, (index,))
            previous, = (item for item in first["requests"] if item["url"] == url)
            cache = raw / f"zarr_chunks/{LAYOUT}/time/c/{index}"
            cached = cache.is_file()
            if cached:
                payload = cache.read_bytes()
            else:
                expected = {"compressed_bytes": previous["compressed_or_metadata_bytes"], "generation": previous["generation"]}
                payload, _ = read_object(session, url, expected["compressed_bytes"], report["requests"], expected=expected)
            if hashlib.sha256(payload).hexdigest() != previous["sha256"]:
                raise ValueError("Time coordinate chunk checksum changed from the first probe.")
            if not cached:
                cache.parent.mkdir(parents=True, exist_ok=True)
                with cache.open("xb") as output:
                    output.write(payload)
            report["time_sources"].append({
                "url": url, "sha256": previous["sha256"], "generation": previous["generation"],
                "local_path": str(cache.relative_to(raw)), "reused": cached,
            })
            minutes = decode_chunk(payload, time_metadata)[offset:offset + last_frame - first_frame + 1].tolist()
            validate_timestamps(minutes, start, end)
            cell_series = [
                [float(rate) * 1000 for rate in tile[first_frame:last_frame + 1, cell["latitude_index"] % 5, cell["longitude_index"] % 5]]
                for cell in cells
            ]
            result = inspect_days(day, minutes, cell_series, weights)
            report["windows"].append({"start_date_utc": day.isoformat(), "checked_time_samples": len(minutes), **result})


def main():
    import yaml

    project = Path(__file__).resolve().parents[1]
    paths = yaml.safe_load((project / "configs/project.yaml").read_text())["paths"]
    raw = project / paths["pardig_raw"]
    tables = project / paths["outputs"] / "tables"
    report = {
        "gauge_id": "03049800",
        "purpose": "Retrospective feasibility. UTC days. Forecast cutoff and CAMELS day alignment unresolved.",
        "daily_convention": "Right-labeled 15-minute intervals with trapezoidal sensitivity",
        "requests": [],
        "time_sources": [],
        "windows": [],
    }
    started = perf_counter()
    try:
        check_synthetic()
        report["synthetic_checks"] = "passed"
        inspect_anchor(raw, tables, report)
    except Exception as error:
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        suffix = "_failure" if "error" in report else ""
        target = tables / f"stage_02_pardig_anchor_integration{suffix}.json"
        target.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print("Saved integration check", target)
    print("Synthetic checks", report["synthetic_checks"])
    for window in report["windows"]:
        print(window["start_date_utc"], "verified timestamps", window["checked_time_samples"])
        print("Complete days", sum(day["pardig_right_mm"] is not None for day in window["days"]))
        print("Rate diagnostics", window["rate_limits"])
        print("Wet interval", window["positive_interval_example"])
    print("Wall seconds", report["wall_seconds"])


if __name__ == "__main__":
    main()
