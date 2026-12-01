"""Extract UTC daily PARDIG-LR for the verified five-basin pilot."""

import hashlib
import json
import resource
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

from colab_pardig_integration import (
    CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, WINDOW_DAYS, WINDOW_STARTS,
    inspect_days, validate_timestamps,
)


PILOT_GAUGES = {"03049800", "12043000", "06623800", "09447800", "02481510"}
ANCHOR_TILE = (261, 560)
MAX_NEW_BYTES = 80_608_026


def write_atomic(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        staged = Path(temporary.name)
        try:
            temporary.write(payload)
            temporary.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def write_report(path, report):
    write_atomic(path, (json.dumps(report, indent=2, allow_nan=False) + "\n").encode("utf-8"))


def load_tile_plan(plan, store, object_limit):
    basins = plan["basins"]
    if len(basins) != len(PILOT_GAUGES) or {basin["gauge_id"] for basin in basins} != PILOT_GAUGES:
        raise ValueError("Expected the five approved development gauge IDs in the verified pilot plan.")
    planned_cells = defaultdict(set)
    for basin in basins:
        if basin["population"] != "development only":
            raise ValueError(f"Gauge {basin['gauge_id']} is outside the development pilot.")
        cells = [(cell["latitude_index"], cell["longitude_index"]) for cell in basin["cell_weights"]]
        if not cells or len(cells) != len(set(cells)):
            raise ValueError(f"Missing or duplicate grid cells for gauge {basin['gauge_id']}.")
        for j, i in cells:
            if not 0 <= j < 1801 or not 0 <= i < 3600:
                raise ValueError("A pilot cell is outside the verified grid.")
            planned_cells[j // 5, i // 5].add((j, i))

    expected_urls = {f"{store}/precipitation/c/0/{j}/{i}": (j, i) for j, i in planned_cells}
    if len(plan["tiles"]) != 14 or set(expected_urls) != {tile["url"] for tile in plan["tiles"]}:
        raise ValueError("The tile HEAD records do not match the 14 planned tile objects.")
    heads = {}
    for tile in plan["tiles"]:
        if (
            tile["http_status"] != 200 or not tile["generation"]
            or tile["compressed_bytes"] is None or not 0 < tile["compressed_bytes"] <= object_limit
        ):
            raise ValueError(f"Invalid HEAD receipt for {tile['url']}.")
        heads[expected_urls[tile["url"]]] = tile
    if sum(tile["compressed_bytes"] for key, tile in heads.items() if key != ANCHOR_TILE) > MAX_NEW_BYTES:
        raise ValueError("The planned transfer exceeds the verified pilot byte limit.")
    return planned_cells, heads


def load_tile(session, path, head, receipts, read_object, *, previous=None):
    sidecar = path.with_name(path.name + ".provenance.json")
    known = previous
    if sidecar.is_file() and previous is None:
        known = json.loads(sidecar.read_text())
    if known and (
        known["url"] != head["url"] or known["generation"] != head["generation"]
        or known["compressed_or_metadata_bytes"] != head["compressed_bytes"]
    ):
        raise ValueError(f"Cached tile receipt differs from the planned version of {head['url']}.")
    if path.is_file() and known:
        payload = path.read_bytes()
        if len(payload) != head["compressed_bytes"] or hashlib.sha256(payload).hexdigest() != known["sha256"]:
            raise ValueError(f"Cached tile failed verification for {head['url']}.")
        return payload, known, True
    if previous:
        raise FileNotFoundError("Restore the verified anchor tile before running the bounded pilot.")

    payload, receipt = read_object(session, head["url"], head["compressed_bytes"], receipts, expected=head)
    if known and receipt["sha256"] != known["sha256"]:
        raise ValueError(f"Tile checksum differs from the saved version of {head['url']}.")
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() != receipt["sha256"]:
        raise ValueError(f"Existing tile data differ from the verified source for {head['url']}.")
    write_report(sidecar, receipt)
    if not path.is_file():
        write_atomic(path, payload)
    return payload, receipt, False


def pilot_windows(raw, store, layout, anchor, chunk_shape, decode_chunk):
    metadata = json.loads((raw / "zarr_metadata/zarr/time/zarr.json").read_text())
    if (
        metadata["attributes"].get("units") != "minutes since 1999-01-01 00:00:00"
        or metadata["attributes"].get("calendar") != "proleptic_gregorian"
        or metadata["shape"] != [876576] or metadata["data_type"] != "int64"
    ):
        raise ValueError("Time metadata differs from the pilot's verified convention.")
    size, = chunk_shape(metadata)
    sources = {source["url"]: source for source in anchor["time_sources"]}
    windows = []
    for day in WINDOW_STARTS:
        start = (day - ORIGIN_DATE).days * MINUTES_PER_DAY
        end = start + WINDOW_DAYS * MINUTES_PER_DAY
        first, last = start // CADENCE_MINUTES, end // CADENCE_MINUTES
        index, offset = divmod(first, size)
        if last // size != index:
            raise ValueError("The verified window must be contained in one time object.")
        source = sources[f"{store}/time/c/{index}"]
        path = raw / f"zarr_chunks/{layout}/time/c/{index}"
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != source["sha256"]:
            raise ValueError(f"Cached time object failed verification for {source['url']}.")
        minutes = decode_chunk(payload, metadata)[offset:offset + last - first + 1].tolist()
        validate_timestamps(minutes, start, end)
        windows.append((day, minutes, slice(first, last + 1)))
    return windows


def extract_pilot(raw, tables, report):
    import requests

    from colab_pardig_sample import LAYOUT, STORE, TILE_LIMIT, chunk_shape, decode_chunk, read_object

    plan_path = tables / "stage_02_pardig_pilot_plan.json"
    plan_bytes = plan_path.read_bytes()
    report["plan_sha256"] = hashlib.sha256(plan_bytes).hexdigest()
    plan = json.loads(plan_bytes)
    anchor = json.loads((tables / "stage_02_pardig_anchor_integration.json").read_text())
    planned_cells, heads = load_tile_plan(plan, STORE, TILE_LIMIT)
    if ANCHOR_TILE not in heads:
        raise ValueError("The verified anchor tile is absent from the pilot plan.")
    metadata_report = json.loads((tables / "stage_02_pardig_metadata_probe.json").read_text())
    metadata_bytes = (raw / f"zarr_metadata/{LAYOUT}/precipitation/zarr.json").read_bytes()
    metadata_sha = hashlib.sha256(metadata_bytes).hexdigest()
    if metadata_sha != metadata_report[f"{LAYOUT}/precipitation"]["sha256"]:
        raise ValueError("Cached precipitation metadata failed verification.")
    report["precipitation_metadata_sha256"] = metadata_sha
    metadata = json.loads(metadata_bytes)
    if (
        metadata["dimension_names"] != ["time", "latitude", "longitude"]
        or chunk_shape(metadata) != (876576, 5, 5)
        or metadata["attributes"].get("units") != "m h**-1"
        or metadata["attributes"].get("step_type") != "instant"
    ):
        raise ValueError("Expected the verified tiles with instantaneous m/h rates.")
    time_sha = hashlib.sha256((raw / "zarr_metadata/zarr/time/zarr.json").read_bytes()).hexdigest()
    if time_sha != metadata_report["zarr/time"]["sha256"]:
        raise ValueError("Cached time metadata failed verification.")
    report["time_sources"] = anchor["time_sources"]
    windows = pilot_windows(raw, STORE, LAYOUT, anchor, chunk_shape, decode_chunk)

    series = {}
    tile_order = [ANCHOR_TILE, *sorted(planned_cells.keys() - {ANCHOR_TILE})]
    with requests.Session() as session:
        session.trust_env = False
        for key in tile_order:
            started = perf_counter()
            j, i = key
            path = raw / f"zarr_chunks/{LAYOUT}/precipitation/c/0/{j}/{i}"
            previous = anchor["precipitation_source"] if key == ANCHOR_TILE else None
            payload, provenance, reused = load_tile(
                session, path, heads[key], report["requests"], read_object, previous=previous,
            )
            decoded = decode_chunk(payload, metadata)
            for cell in planned_cells[key]:
                a, b = cell
                series[cell] = [
                    (decoded[slots, a % 5, b % 5].astype("float64") * 1000).tolist()
                    for _, _, slots in windows
                ]
            report["tiles"].append({
                "url": provenance["url"], "generation": provenance["generation"], "sha256": provenance["sha256"],
                "local_path": str(path.relative_to(raw)), "cached": reused, "compressed_bytes": len(payload),
                "decoded_bytes": decoded.nbytes, "decode_and_transfer_wall_seconds": round(perf_counter() - started, 3),
                "extracted_cells": len(planned_cells[key]),
            })
            del decoded, payload
            print("Tile", j, i, "cached" if reused else "retrieved", flush=True)

    for basin in plan["basins"]:
        cells = basin["cell_weights"]
        weights = [cell["weight"] for cell in cells]
        grid_indices = [(cell["latitude_index"], cell["longitude_index"]) for cell in cells]
        basin_windows = []
        for index, (day, minutes, _) in enumerate(windows):
            window_rates = [series[cell][index] for cell in grid_indices]
            result = inspect_days(day, minutes, window_rates, weights)
            basin_windows.append({"start_date_utc": day.isoformat(), "checked_time_samples": len(minutes), **result})
        report["basins"].append({
            "gauge_id": basin["gauge_id"], "footprint": basin["footprint"], "intersected_grid_cells": len(cells),
            "windows": basin_windows,
        })
    rows = [day for basin in report["basins"] for window in basin["windows"] for day in window["days"]]
    keys = {(basin["gauge_id"], day["date_utc"]) for basin in report["basins"]
            for window in basin["windows"] for day in window["days"]}
    if len(keys) != len(rows) or len(rows) != len(PILOT_GAUGES) * len(WINDOW_STARTS) * WINDOW_DAYS:
        raise ValueError("The pilot did not produce the expected unique basin-date keys.")
    reproduced_anchor = next(basin["windows"] for basin in report["basins"] if basin["gauge_id"] == "03049800")
    if json.loads(json.dumps(reproduced_anchor, allow_nan=False)) != anchor["windows"]:
        raise ValueError("The pilot did not reproduce the saved anchor calculation.")
    report["counts"] = {
        "archive_time_slots_used": sum(len(minutes) for _, minutes, _ in windows),
        "unique_grid_cells": len(series),
        "cell_frame_values_processed": sum(len(minutes) for _, minutes, _ in windows) * len(series),
        "basin_days": len(rows),
        "basin_days_with_complete_right_endpoints": sum(day["pardig_right_mm"] is not None for day in rows),
        "basin_days_with_complete_trapezoids": sum(day["pardig_trapezoid_mm"] is not None for day in rows),
    }


def process_peak_rss_bytes():
    maximum = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return maximum * 1024 if sys.platform.startswith("linux") else maximum


def main():
    import yaml

    root = Path(__file__).resolve().parents[1]
    paths = yaml.safe_load((root / "configs/project.yaml").read_text())["paths"]
    raw = root / paths["pardig_raw"]
    tables = root / paths["outputs"] / "tables"
    report = {
        "purpose": "Development-only retrospective UTC depths. Forecast cutoff and CAMELS alignment unresolved.",
        "tiles": [], "requests": [], "basins": [],
    }
    started = perf_counter()
    peak_at_start = process_peak_rss_bytes()
    try:
        extract_pilot(raw, tables, report)
    except Exception as error:
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        completed_gets = [request for request in report["requests"] if "compressed_or_metadata_bytes" in request]
        report["resources"] = {
            "wall_seconds": round(perf_counter() - started, 3),
            "tile_get_attempts": len(report["requests"]),
            "completed_tile_gets": len(completed_gets),
            "incomplete_tile_gets": len(report["requests"]) - len(completed_gets),
            "verified_download_bytes": sum(request["compressed_or_metadata_bytes"] for request in completed_gets),
            "verified_tile_storage_bytes": sum(tile["compressed_bytes"] for tile in report["tiles"]),
            "total_decoded_bytes_across_tiles": sum(tile["decoded_bytes"] for tile in report["tiles"]),
            "maximum_decoded_tile_bytes": max((tile["decoded_bytes"] for tile in report["tiles"]), default=0),
            "colab_process_peak_rss_bytes_at_start": peak_at_start,
            "colab_process_peak_rss_bytes_at_end": process_peak_rss_bytes(),
        }
        suffix = "_failure" if "error" in report else ""
        output = tables / f"stage_02_pardig_pilot_extract{suffix}.json"
        write_report(output, report)
        print("Saved PARDIG pilot report", output)

    print("Counts", report["counts"])
    for basin in report["basins"]:
        for window in basin["windows"]:
            days = window["days"]
            complete = sum(day["pardig_right_mm"] is not None for day in days)
            print(basin["gauge_id"], window["start_date_utc"], "complete days", complete, "of", len(days))
    print("Resources", report["resources"])


if __name__ == "__main__":
    main()
