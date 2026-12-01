"""Retrieve selected CAMELS source files in Colab."""

import argparse
import csv
import hashlib
import io
import json
import struct
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

import requests
import yaml


ARCHIVE_URL = (
    "https://zenodo.org/records/15529996/files/"
    "basin_timeseries_v1p2_metForcing_obsFlow.zip?download=1"
)
ARCHIVE_SIZE = 3_406_626_583
LOCAL_HEADER = struct.Struct("<4s5H3I2H")
HEADER_ALLOWANCE = 4096
ARCHIVE_ROOT = "basin_dataset_public_v1p2"
DAYMET_SAMPLE = "03049800_lump_cida_forcing_leap.txt"
DISCHARGE_SAMPLE = "03049800_streamflow_qc.txt"
TOPOGRAPHY_FILE = "camels_topo.txt"
TOPOGRAPHY_URL = f"https://zenodo.org/records/15529996/files/{TOPOGRAPHY_FILE}?download=1"
TOPOGRAPHY_MD5 = "0f6267838c40b1507b64582433bc0b8e"
CLIMATE_FILE = "camels_clim.txt"
CLIMATE_URL = f"https://zenodo.org/records/15529996/files/{CLIMATE_FILE}?download=1"
CLIMATE_MD5 = "67f22592f3fb72c57df81358ce68458b"
FULLRES_FILE = "basin_set_full_res.zip"
FULLRES_URL = f"https://zenodo.org/records/15529996/files/{FULLRES_FILE}?download=1"
FULLRES_BYTES = 45_179_559
FULLRES_MD5 = "958fe520f6c4062dbddbbb67cfc28985"
REGION_05 = "region_05_boundaries"
REGION_05_STEM = f"{ARCHIVE_ROOT}/shapefiles/merge/Region_05_nhru_simplify_100"
REGION_05_MEMBERS = {
    f"{REGION_05_STEM}.prj": 480,
    f"{REGION_05_STEM}.shp": 599884,
    f"{REGION_05_STEM}.dbf": 572222,
    f"{REGION_05_STEM}.shx": 3412,
}
CAMELS_MEMBERS = {
    "readme_FIRST.txt": (f"{ARCHIVE_ROOT}/readme_FIRST.txt", 4101),
    "dataset_summary.txt": (f"{ARCHIVE_ROOT}/dataset_summary.txt", 4884),
    "readme_basin_mean_forcing.txt": (f"{ARCHIVE_ROOT}/readme_basin_mean_forcing.txt", 1905),
    DAYMET_SAMPLE: (f"{ARCHIVE_ROOT}/basin_mean_forcing/daymet/05/{DAYMET_SAMPLE}", 754661),
    DISCHARGE_SAMPLE: (f"{ARCHIVE_ROOT}/usgs_streamflow/05/{DISCHARGE_SAMPLE}", 397694),
}


def fetch_archive_range(start, end):
    if not 0 <= start <= end < ARCHIVE_SIZE:
        raise ValueError(f"Invalid CAMELS archive range: {start}-{end}")
    byte_count = end - start + 1
    expected_range = f"bytes {start}-{end}/{ARCHIVE_SIZE}"

    with requests.get(
        ARCHIVE_URL,
        headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"},
        stream=True,
        timeout=(10, 30),
    ) as response:
        actual_range = response.headers.get("Content-Range")
        retry_after = response.headers.get("Retry-After")
        print(f"HTTP {response.status_code}, Content-Range {actual_range}, Retry-After {retry_after}")
        if response.status_code != 206 or actual_range != expected_range:
            raise RuntimeError("Unexpected source range response. Body left unread.")
        chunk = response.raw.read(byte_count)
    if len(chunk) != byte_count:
        raise RuntimeError(f"Incomplete source response. Read {len(chunk)} of {byte_count} bytes.")

    return chunk, {
        "source_doi": "10.5065/D6MW2F4D",
        "source_record": 15529996,
        "release": "CAMELS-US v1.2",
        "source_url": ARCHIVE_URL,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "content_range": actual_range,
        "transfer_bytes": byte_count,
    }


def decode_camels_member(chunk, entry, transfer_provenance):
    member_path = entry.filename
    expected_size = entry.file_size
    if len(chunk) < LOCAL_HEADER.size:
        raise ValueError(f"Incomplete ZIP local header for {member_path}")
    signature, _, flags, method, *_, name_size, extra_size = LOCAL_HEADER.unpack_from(chunk)
    if signature != b"PK\x03\x04" or flags & 1 or method != entry.compress_type:
        raise ValueError(f"Unexpected ZIP local header for {member_path}")
    name_end = LOCAL_HEADER.size + name_size
    data_start = name_end + extra_size
    data_end = data_start + entry.compress_size
    if chunk[LOCAL_HEADER.size:name_end] != member_path.encode("ascii") or data_end > len(chunk):
        raise ValueError(f"ZIP member name or data bounds failed verification for {member_path}")
    compressed = chunk[data_start:data_end]

    if method == zipfile.ZIP_STORED:
        contents = compressed
    elif method == zipfile.ZIP_DEFLATED:
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        contents = decoder.decompress(compressed, expected_size + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError(f"ZIP member has invalid compressed data for {member_path}")
    else:
        raise ValueError(f"Unsupported ZIP compression method {method}")
    if len(contents) != expected_size or zlib.crc32(contents) != entry.CRC:
        raise ValueError(f"ZIP member length or CRC-32 did not match the index for {member_path}")

    return contents, {
        **transfer_provenance,
        "archive_member": member_path,
        "member_bytes": len(contents),
        "member_crc32": f"{entry.CRC:08x}",
        "member_sha256": hashlib.sha256(contents).hexdigest(),
    }


def fetch_camels_member(archive_tail, member_path, expected_size):
    with zipfile.ZipFile(io.BytesIO(archive_tail)) as index:
        matching_entries = [entry for entry in index.infolist() if entry.filename == member_path]
    if len(matching_entries) != 1:
        raise ValueError(f"Expected one indexed ZIP member for {member_path}")
    entry = matching_entries[0]
    if entry.file_size != expected_size or entry.compress_size > expected_size + 1024:
        raise ValueError(f"Unexpected ZIP member size for {member_path}")

    # ZipFile interprets the local header offset relative to the tail buffer.
    start = ARCHIVE_SIZE - len(archive_tail) + entry.header_offset
    end = min(start + LOCAL_HEADER.size + HEADER_ALLOWANCE + entry.compress_size, ARCHIVE_SIZE) - 1
    chunk, transfer_provenance = fetch_archive_range(start, end)
    return decode_camels_member(chunk, entry, transfer_provenance)


def save_source(member_path, contents, provenance):
    project_root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((project_root / "configs/project.yaml").read_text())
    raw_root = (project_root / config["paths"]["camels_raw"]).resolve()
    if not raw_root.is_dir() or not raw_root.is_relative_to(project_root):
        raise ValueError(f"Invalid configured CAMELS raw directory: {raw_root}")
    destination = (raw_root / member_path).resolve()
    if not destination.is_relative_to(raw_root):
        raise ValueError(f"Member path leaves the CAMELS raw directory: {member_path}")
    sidecar = destination.with_name(f"{destination.name}.provenance.json")

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as output:
            output.write(contents)
    except FileExistsError:
        if destination.read_bytes() != contents:
            raise ValueError(f"Existing raw file differs from the verified member: {destination}")

    try:
        with sidecar.open("x", encoding="utf-8") as output:
            output.write(json.dumps(provenance, indent=2) + "\n")
    except FileExistsError:
        existing = json.loads(sidecar.read_text())
        if existing["member_sha256"] != provenance["member_sha256"]:
            raise ValueError(f"Existing provenance checksum does not match: {sidecar}")
        provenance = existing

    print("Saved source member", destination)
    print("Saved provenance", sidecar)
    print(json.dumps(provenance, indent=2))


def retrieve_and_preview(archive_tail, member_name):
    member_path, expected_size = CAMELS_MEMBERS[member_name]
    contents, provenance = fetch_camels_member(archive_tail, member_path, expected_size)
    save_source(member_path, contents, provenance)
    source_text = contents.decode("utf-8", errors="replace")
    if member_name in (DAYMET_SAMPLE, DISCHARGE_SAMPLE):
        lines = source_text.splitlines()
        print("First eight source lines")
        print("\n".join(lines[:8]))
        print("Last three source lines")
        print("\n".join(lines[-3:]))
    else:
        print(source_text)


def fetch_direct_file(source_url, byte_limit, publisher_md5):
    contents = bytearray()
    with requests.get(
        source_url, headers={"Accept-Encoding": "identity"}, stream=True, timeout=(10, 30),
    ) as response:
        print(f"HTTP {response.status_code}, Retry-After {response.headers.get('Retry-After')}")
        print("Content-Type", response.headers.get("Content-Type"))
        print("Content-Encoding", response.headers.get("Content-Encoding", "identity"))
        if response.status_code != 200:
            raise RuntimeError("Unexpected direct file response. Body left unread.")
        for chunk in response.iter_content(chunk_size=65_536):
            if len(contents) + len(chunk) > byte_limit:
                raise ValueError(f"Decoded file response exceeds the {byte_limit:,}-byte limit.")
            contents.extend(chunk)

    checksum = hashlib.md5(contents, usedforsecurity=False).hexdigest()
    print("Decoded response bytes", len(contents))
    print("Computed MD5", checksum)
    if checksum != publisher_md5:
        raise ValueError("Decoded file bytes differ from the publisher checksum.")
    return bytes(contents), {
        "source_record": 15529996,
        "source_url": source_url,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "member_bytes": len(contents),
        "provider_md5": checksum,
        "member_sha256": hashlib.sha256(contents).hexdigest(),
    }


def retrieve_topography():
    contents, provenance = fetch_direct_file(TOPOGRAPHY_URL, 128 * 1024, TOPOGRAPHY_MD5)
    provenance.update({"source_doi": "10.5065/D6G73C3Q", "release": "CAMELS attributes v2.0"})
    rows = csv.DictReader(io.StringIO(contents.decode("ascii")), delimiter=";")
    matches = [row for row in rows if row["gauge_id"] == "03049800"]
    if len(matches) != 1:
        raise ValueError(f"Expected one topography row for 03049800. Found {len(matches)}.")
    row = matches[0]
    gages_area = float(row["area_gages2"])
    fabric_area = float(row["area_geospa_fabric"])

    save_source(f"camels_attributes_v2.0/{TOPOGRAPHY_FILE}", contents, provenance)
    print("Gauge", row["gauge_id"])
    print("GAGES-II area (km²)", gages_area)
    print("Geospatial Fabric area (km²)", fabric_area)
    print("Daymet header area (km²)", 14_963_732 / 1_000_000)


def retrieve_fullres_boundaries():
    contents, provenance = fetch_direct_file(FULLRES_URL, FULLRES_BYTES, FULLRES_MD5)
    if len(contents) != FULLRES_BYTES:
        raise ValueError("Full-resolution archive length differs from the indexed source size.")
    provenance.update({"source_doi": "10.5065/D6MW2F4D", "release": "CAMELS-US v1.2"})
    save_source(FULLRES_FILE, contents, provenance)


def retrieve_climate():
    contents, provenance = fetch_direct_file(CLIMATE_URL, 128 * 1024, CLIMATE_MD5)
    provenance.update({"source_doi": "10.5065/D6G73C3Q", "release": "CAMELS attributes v2.0"})
    save_source(f"camels_attributes_v2.0/{CLIMATE_FILE}", contents, provenance)


def retrieve_region_05(archive_tail):
    with zipfile.ZipFile(io.BytesIO(archive_tail)) as index:
        entries = [entry for entry in index.infolist() if entry.filename in REGION_05_MEMBERS]
    if len(entries) != len(REGION_05_MEMBERS) or {entry.filename for entry in entries} != REGION_05_MEMBERS.keys():
        raise ValueError("Expected one each of the four indexed Region 05 shapefile components.")

    tail_offset = ARCHIVE_SIZE - len(archive_tail)
    member_ranges = []
    for entry in entries:
        if entry.file_size != REGION_05_MEMBERS[entry.filename] or entry.compress_size > entry.file_size + 1024:
            raise ValueError(f"Unexpected ZIP member size for {entry.filename}")
        offset = tail_offset + entry.header_offset
        end = offset + LOCAL_HEADER.size + HEADER_ALLOWANCE + entry.compress_size
        if offset < 0 or end > ARCHIVE_SIZE:
            raise ValueError(f"Invalid ZIP member range for {entry.filename}")
        member_ranges.append((entry, offset, end))

    batch_start = min(offset for _, offset, _ in member_ranges)
    batch_end = max(end for _, _, end in member_ranges)
    if batch_end - batch_start > 5 * 1024 * 1024:
        raise ValueError("Combined Region 05 request exceeds the 5 MiB limit.")
    chunk, transfer_provenance = fetch_archive_range(batch_start, batch_end - 1)
    members = [
        decode_camels_member(chunk[offset - batch_start:end - batch_start], entry, transfer_provenance)
        for entry, offset, end in member_ranges
    ]
    for contents, provenance in members:
        path = provenance["archive_member"]
        save_source(path, contents, provenance)
        if path.endswith(".prj"):
            print("Source projection WKT")
            print(contents.decode("ascii").strip())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    direct_files = {
        TOPOGRAPHY_FILE: retrieve_topography, CLIMATE_FILE: retrieve_climate, FULLRES_FILE: retrieve_fullres_boundaries,
    }
    parser.add_argument("member", nargs="?", choices=(*CAMELS_MEMBERS, *direct_files, REGION_05), default="readme_FIRST.txt")
    args = parser.parse_args()
    if args.member in direct_files:
        direct_files[args.member]()
    else:
        if "tail" not in globals():
            raise RuntimeError("Run the verified ZIP index cell in this Colab runtime first.")
        if args.member == REGION_05:
            retrieve_region_05(tail)
        else:
            retrieve_and_preview(tail, args.member)
