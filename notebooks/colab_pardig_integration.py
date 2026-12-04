"""Validate retrospective daily integration on the cached CAMELS anchor tile."""

import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter


# The original Colab entry point also runs when only notebooks/ is on sys.path.
project_root = str(Path(__file__).resolve().parents[1])
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.data.pilot_processing import (
    CADENCE_MINUTES, CAP_TOLERANCE_MM_H, MINUTES_PER_DAY, ORIGIN_DATE, ORIGIN_UTC, RATE_CAP_MM_H,
    WINDOW_DAYS, WINDOW_STARTS, inspect_days, integrate_rates, validate_timestamps, weighted_basin_rate,
)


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
