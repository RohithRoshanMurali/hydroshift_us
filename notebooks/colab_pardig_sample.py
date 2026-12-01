"""Read one bounded PARDIG-LR tile and verify sample rates at gauge 03049800."""

import base64
import csv
import hashlib
import json
from datetime import datetime, timezone
from math import prod
from pathlib import Path
from time import perf_counter

import numpy as np
import requests
import yaml
import zstandard


LAYOUT = "zarr_rechunked_as_timeseries"
STORE = f"https://storage.googleapis.com/pardig_1/LR/{LAYOUT}/1999_to_2023/predictions.zarr"
GAUGE_ID = "03049800"
TILE_LIMIT = 32 * 1024 * 1024
ORIGIN = datetime(1999, 1, 1, tzinfo=timezone.utc)
SAMPLE_STARTS = ("2004-07-01T00:00:00+00:00", "2010-07-01T00:00:00+00:00")


def read_object(session, url, byte_limit, receipts, *, expected=None):
    started = perf_counter()
    record = {"url": url, "requested_at_utc": datetime.now(timezone.utc).isoformat()}
    receipts.append(record)
    payload = bytearray()
    with session.get(
        url, headers={"Accept-Encoding": "identity"}, timeout=(10, 45), stream=True, allow_redirects=False,
    ) as response:
        record.update({
            "http_status": response.status_code,
            "generation": response.headers.get("x-goog-generation"),
            "etag": response.headers.get("ETag"),
            "provider_hash": response.headers.get("x-goog-hash"),
        })
        if response.status_code != 200:
            raise RuntimeError(f"Object request returned HTTP {response.status_code}: {url}")
        if expected and (
            record["generation"] != expected["generation"]
            or response.headers.get("Content-Encoding", "identity").lower() != "identity"
        ):
            raise ValueError("Tile response generation or encoding differs from its HEAD probe.")
        for chunk in response.iter_content(chunk_size=65_536):
            if len(payload) + len(chunk) > byte_limit:
                raise ValueError(f"Object exceeds the {byte_limit:,}-byte limit: {url}")
            payload.extend(chunk)
    if expected and len(payload) != expected["compressed_bytes"]:
        raise ValueError("Tile byte count differs from its HEAD probe.")
    hashes = (record["provider_hash"] or "").split(",")
    published_md5 = next((item.strip()[4:] for item in hashes if item.strip().startswith("md5=")), None)
    if published_md5 is not None:
        computed_md5 = base64.b64encode(hashlib.md5(payload, usedforsecurity=False).digest()).decode("ascii")
        if computed_md5 != published_md5:
            raise ValueError(f"Object does not match its provider MD5: {url}")
    record.update({
        "compressed_or_metadata_bytes": len(payload),
        "wall_seconds": round(perf_counter() - started, 3),
        "sha256": hashlib.sha256(payload).hexdigest(),
    })
    return bytes(payload), record


def chunk_url(array_name, metadata, indices):
    encoding = metadata["chunk_key_encoding"]
    if encoding["name"] != "default" or encoding.get("configuration", {}).get("separator", "/") != "/":
        raise ValueError(f"Unsupported chunk-key encoding for {array_name}.")
    return f"{STORE}/{array_name}/c/" + "/".join(map(str, indices))


def chunk_shape(metadata):
    return tuple(metadata["chunk_grid"]["configuration"]["chunk_shape"])


def decode_chunk(payload, metadata):
    codecs = metadata["codecs"]
    if [codec["name"] for codec in codecs] != ["bytes", "zstd"]:
        raise ValueError("Expected a little-endian bytes codec followed by Zstandard.")
    if codecs[0]["configuration"]["endian"] != "little":
        raise ValueError("Unexpected byte order in chunk metadata.")
    shape = chunk_shape(metadata)
    dtype = np.dtype(metadata["data_type"]).newbyteorder("<")
    expected_bytes = prod(shape) * dtype.itemsize
    with zstandard.ZstdDecompressor().stream_reader(payload) as stream:
        decoded = stream.read(expected_bytes + 1)
    if len(decoded) != expected_bytes:
        raise ValueError(f"Decoded chunk has {len(decoded):,} bytes. Expected {expected_bytes:,}.")
    return np.frombuffer(decoded, dtype=dtype).reshape(shape)


def inspect_tile_size(session, url):
    started = perf_counter()
    with session.head(url, timeout=(10, 20), allow_redirects=False) as response:
        size = response.headers.get("Content-Length", "")
        return {
            "url": url,
            "http_status": response.status_code,
            "compressed_bytes": int(size) if size.isdecimal() else None,
            "generation": response.headers.get("x-goog-generation"),
            "wall_seconds": round(perf_counter() - started, 3),
        }


def sample_rates(session, raw_pardig, raw_camels, report):
    receipts = report["requests"]
    precipitation = json.loads(
        (raw_pardig / f"zarr_metadata/{LAYOUT}/precipitation/zarr.json").read_text(),
    )
    if (
        precipitation["dimension_names"] != ["time", "latitude", "longitude"]
        or precipitation["shape"] != [876576, 1801, 3600]
        or precipitation["data_type"] != "float32"
        or chunk_shape(precipitation) != (876576, 5, 5)
        or precipitation["attributes"].get("units") != "m h**-1"
        or precipitation["attributes"].get("step_type") != "instant"
    ):
        raise ValueError("Precipitation metadata differs from the verified layout or unit convention.")

    coordinate_metadata = {}
    for axis in ("time", "latitude", "longitude"):
        payload, _ = read_object(session, f"{STORE}/{axis}/zarr.json", 128 * 1024, receipts)
        coordinate_metadata[axis] = json.loads(payload)
    axes = {}
    for axis, expected_points in (("latitude", 1801), ("longitude", 3600)):
        metadata = coordinate_metadata[axis]
        if chunk_shape(metadata) != (expected_points,) or metadata["shape"] != [expected_points]:
            raise ValueError(f"Unexpected {axis} chunk layout.")
        payload, _ = read_object(session, chunk_url(axis, metadata, (0,)), 2 * 1024 * 1024, receipts)
        axes[axis] = decode_chunk(payload, metadata)
    if not np.allclose(axes["latitude"], -90 + np.arange(1801) / 10, rtol=0, atol=1e-6):
        raise ValueError("Latitude centres differ from the documented grid.")
    if not np.allclose(axes["longitude"], np.arange(3600) / 10, rtol=0, atol=1e-6):
        raise ValueError("Longitude centres differ from the documented grid.")

    topography = raw_camels / "camels_attributes_v2.0/camels_topo.txt"
    with topography.open(encoding="ascii", newline="") as source:
        gauges = [row for row in csv.DictReader(source, delimiter=";") if row["gauge_id"] == GAUGE_ID]
    if len(gauges) != 1:
        raise ValueError(f"Expected one topography row for {GAUGE_ID}.")
    latitude = float(gauges[0]["gauge_lat"])
    longitude = float(gauges[0]["gauge_lon"]) % 360
    lat_tile, lat_in_tile = divmod(int(np.argmin(abs(axes["latitude"] - latitude))), 5)
    lon_tile, lon_in_tile = divmod(int(np.argmin(abs(axes["longitude"] - longitude))), 5)
    report["grid_point"] = {
        "latitude": float(axes["latitude"][5 * lat_tile + lat_in_tile]),
        "longitude_0_360": float(axes["longitude"][5 * lon_tile + lon_in_tile]),
        "selection": "Nearest grid centre to the development gauge location.",
    }

    frames = []
    time_metadata = coordinate_metadata["time"]
    units = time_metadata["attributes"].get("units", "")
    unit, _, origin_text = units.partition(" since ")
    time_origin = datetime.fromisoformat(origin_text) if origin_text else None
    if time_origin is not None and time_origin.tzinfo is None:
        time_origin = time_origin.replace(tzinfo=timezone.utc)
    if (
        unit != "minutes" or time_origin != ORIGIN
        or time_metadata["attributes"].get("calendar") != "proleptic_gregorian"
        or time_metadata["shape"] != [876576] or time_metadata["data_type"] != "int64"
        or len(chunk_shape(time_metadata)) != 1 or not 0 < chunk_shape(time_metadata)[0] <= 876576
    ):
        raise ValueError("Unexpected time units or calendar in the time-series layout.")
    for sample_start in SAMPLE_STARTS:
        minutes = int((datetime.fromisoformat(sample_start) - ORIGIN).total_seconds()) // 60
        first_frame = minutes // 15
        time_tile, index = divmod(first_frame, chunk_shape(time_metadata)[0])
        url = chunk_url("time", time_metadata, (time_tile,))
        payload, _ = read_object(session, url, 8 * 1024 * 1024, receipts)
        times = decode_chunk(payload, time_metadata)[index:index + 4]
        if not np.array_equal(times, np.arange(minutes, minutes + 60, 15)):
            raise ValueError(f"Actual source times differ from the requested 15-minute slots at {sample_start}.")
        frames.append((sample_start, first_frame))

    tile_indices = (0, lat_tile, lon_tile)
    url = chunk_url("precipitation", precipitation, tile_indices)
    head = inspect_tile_size(session, url)
    report["tile_head"] = head
    size = head["compressed_bytes"]
    if head["http_status"] != 200 or not head["generation"] or size is None or not 0 < size <= TILE_LIMIT:
        raise RuntimeError("Tile HEAD did not verify access, a generation, and a size within 32 MiB.")

    payload, receipt = read_object(session, url, size, receipts, expected=head)
    tile = decode_chunk(payload, precipitation)
    report["decoded_tile_bytes"] = tile.nbytes
    report["samples"] = []
    for sample_start, first_frame in frames:
        rates = tile[first_frame:first_frame + 4, lat_in_tile, lon_in_tile]
        report["samples"].append({
            "start_utc": sample_start,
            "interval_minutes": 15,
            "rates_mm_per_hour": [float(rate) * 1000 if np.isfinite(rate) else None for rate in rates],
            "negative_values": int(np.count_nonzero(rates < 0)),
        })

    path = raw_pardig / f"zarr_chunks/{LAYOUT}/precipitation/c/0/{lat_tile}/{lon_tile}"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as destination:
            destination.write(payload)
    except FileExistsError:
        if hashlib.sha256(path.read_bytes()).hexdigest() != receipt["sha256"]:
            raise ValueError("The saved tile has different bytes. Original preserved.")
    report["saved_tile"] = str(path.relative_to(raw_pardig))


def main():
    project = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    raw_pardig = project / config["paths"]["pardig_raw"]
    raw_camels = project / config["paths"]["camels_raw"]
    output = project / config["paths"]["outputs"] / "tables/stage_02_pardig_first_tile.json"
    report = {"gauge_id": GAUGE_ID, "layout": LAYOUT, "zstandard_version": zstandard.__version__, "requests": []}
    with requests.Session() as session:
        session.trust_env = False
        try:
            sample_rates(session, raw_pardig, raw_camels, report)
        except (requests.RequestException, KeyError, ValueError, RuntimeError, zstandard.ZstdError) as error:
            report["error"] = str(error)
    text = json.dumps(report, indent=2, allow_nan=False)
    output.write_text(text + "\n", encoding="utf-8")
    print("Saved PARDIG tile probe", output)
    print(text)


if __name__ == "__main__":
    main()
