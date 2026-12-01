"""Probe public PARDIG-LR Zarr metadata without requesting raster chunks."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml


BUCKET_URL = "https://storage.googleapis.com/pardig_1/LR"
STORE_SUFFIX = "1999_to_2023/predictions.zarr"
ARRAYS = {
    "zarr": ("precipitation", "time", "latitude", "longitude"),
    "zarr_rechunked_as_timeseries": ("precipitation",),
}
METADATA_LIMIT = 128 * 1024


def inspect_metadata_object(session, url):
    outcome = {"url": url, "requested_at_utc": datetime.now(timezone.utc).isoformat()}
    payload = bytearray()
    try:
        with session.get(url, timeout=(10, 20), stream=True, allow_redirects=False) as response:
            outcome.update({
                "http_status": response.status_code,
                "generation": response.headers.get("x-goog-generation"),
                "etag": response.headers.get("ETag"),
                "retry_after": response.headers.get("Retry-After"),
            })
            if response.status_code != 200:
                return outcome, None
            for chunk in response.iter_content(chunk_size=8192):
                if len(payload) + len(chunk) > METADATA_LIMIT:
                    outcome["error"] = "Response exceeds the metadata byte limit."
                    return outcome, None
                payload.extend(chunk)
    except requests.RequestException as error:
        outcome["error"] = str(error)
        return outcome, None

    outcome["bytes"] = len(payload)
    try:
        metadata = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        outcome["error"] = "Response is not valid JSON metadata."
        return outcome, None
    if not isinstance(metadata, dict) or metadata.get("zarr_format") != 3 or metadata.get("node_type") != "array":
        outcome["error"] = "Response is not a Zarr v3 array metadata object."
        return outcome, None

    try:
        attrs = metadata.get("attributes", {})
        codecs = metadata.get("codecs", [])
        sharding = next((codec.get("configuration", {}) for codec in codecs if codec["name"] == "sharding_indexed"), {})
        outcome.update({
            "sha256": hashlib.sha256(payload).hexdigest(),
            "shape": metadata["shape"],
            "dimension_names": metadata.get("dimension_names"),
            "chunk_shape": metadata["chunk_grid"]["configuration"]["chunk_shape"],
            "inner_chunk_shape": sharding.get("chunk_shape"),
            "codec_names": [codec["name"] for codec in codecs],
            "data_type": metadata["data_type"],
            "units": attrs.get("units"),
            "step_type": attrs.get("step_type"),
            "calendar": attrs.get("calendar"),
        })
    except (KeyError, TypeError, AttributeError) as error:
        outcome["error"] = f"Incomplete or unsupported Zarr array metadata: {error}"
        return outcome, None
    return outcome, bytes(payload)


def main():
    project = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((project / "configs/project.yaml").read_text())
    raw = project / config["paths"]["pardig_raw"] / "zarr_metadata"
    report_path = project / config["paths"]["outputs"] / "tables/stage_02_pardig_metadata_probe.json"
    outcomes = {}
    with requests.Session() as session:
        session.trust_env = False
        for layout, arrays in ARRAYS.items():
            for array in arrays:
                label = f"{layout}/{array}"
                url = f"{BUCKET_URL}/{layout}/{STORE_SUFFIX}/{array}/zarr.json"
                outcome, payload = inspect_metadata_object(session, url)
                if payload is not None:
                    path = raw / layout / array / "zarr.json"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        with path.open("xb") as output:
                            output.write(payload)
                    except FileExistsError:
                        if path.read_bytes() != payload:
                            outcome["error"] = "Metadata changed since the saved probe. Original preserved."
                    outcome["local_path"] = str(path.relative_to(project))
                outcomes[label] = outcome

    text = json.dumps(outcomes, indent=2, allow_nan=False)
    report_path.write_text(text + "\n", encoding="utf-8")
    print("Saved PARDIG metadata probe", report_path)
    print(text)


if __name__ == "__main__":
    main()
