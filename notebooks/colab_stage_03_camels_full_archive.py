"""Acquire the single approved CAMELS archive and inspect ZIP metadata only."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from camels_zip_recovery import (
    ARCHIVE_MD5, ARCHIVE_SIZE, CAP as TAIL_BYTES, FILE, RECORD,
    headers_of, identity_encoding, index_pairs,
    parse_directory, source_identity, validate_content_md5, verify_prior_entries,
)
from catchment_screen_metadata import camels_pair
from colab_pardig_pilot_extract import write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_camels_index import TRIAL_GAUGES, TRIAL_RAIN_BYTES, approved_inputs

STEM = "stage_03_camels_full_archive"
FRESH_AUTHORIZATION = "stage_03_camels_full_archive_attempt_2"
RECORD_URL = f"https://zenodo.org/api/records/{RECORD}"
FILE_URL = f"{RECORD_URL}/files/{FILE}"
CONTENT_URL = f"{FILE_URL}/content"
DOI = "10.5065/D6MW2F4D"
FILE_ID = "c0e9d42c-1e36-40a5-b8c3-78c444f26526"
VERSION_ID = "35cd9aed-7587-44b2-aad1-157e3296a5ec"
OLD_LEDGER = "data/interim/stage_03_camels_index/transfer_ledger.json"
OLD_LEDGER_SHA = "5feac6b6b24b1c6afbc38782bc70f95002165ea36c42ede7095952ff6df3a70f"
PREVIOUS_FULL_RECEIPTS = {
    f"data/interim/{STEM}/transfer_ledger.json": "35eb9920b11df9d1e4b7f5a3fb11b2c5f8e6a203bdbe837cb05e1ef2dd7dcaa3",
    f"data/interim/{STEM}/stopped.json": "c2993aaa6a1ff379805ffe5af91ef3402e191cddf7038eb74f303d05d10d0813",
}
WORKING_BYTES = 8_000_000_000
INDEX_WORKSPACE_BYTES = 256 * 1024 * 1024
CHUNK_BYTES = 4 * 1024 * 1024
CHECKPOINT_BYTES = 128 * 1024 * 1024
LOCAL_HEADER = struct.Struct("<4s5H3L2H")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def archive_identity():
    return {**source_identity(), "doi": DOI, "file_id": FILE_ID, "file_version_id": VERSION_ID,
            "content_endpoint": CONTENT_URL}


def get_json(session, url):
    with session.get(url, stream=True, allow_redirects=False, timeout=(15, 40),
                     headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as response:
        if response.status_code != 200 or "application/json" not in response.headers.get("Content-Type", ""):
            raise ValueError(f"Expected official Zenodo JSON metadata at {url}, received {response.status_code}.")
        payload = response.raw.read(2_097_153, decode_content=True)
        if len(payload) > 2_097_152:
            raise ValueError("Zenodo metadata exceeded its read limit.")
        return json.loads(payload)


def check_content_headers(status, headers):
    values = [value.strip().lower() for value in headers.get("Content-Type", "").split(",")]
    allowed_types = {"application/octet-stream", "application/zip", "application/x-zip-compressed"}
    media_ok = (values[0].split(";", 1)[0].strip() in allowed_types if len(values) == 1 else
                values[0] in allowed_types and all(value == values[0] for value in values))
    if (status != 200 or "Content-Range" in headers or "Transfer-Encoding" in headers
            or headers.get("Content-Length") != str(ARCHIVE_SIZE) or not identity_encoding(headers)
            or not media_ok or "Location" in headers):
        raise ValueError("Expected HTTP 200 for the complete archive with exact framing and identity encoding.")
    validate_content_md5(headers)


def content_headers(response):
    report = headers_of(response)
    report.update({key: response.headers[key] for key in ("Content-Type", "Transfer-Encoding", "Location",
                                                         "Content-Disposition") if key in response.headers})
    return report


def archive_response(session, url, headers):
    from requests import Request

    # Send through the adapter with the normal TLS and proxy configuration,
    # avoiding Session.send's automatic handling of redirect bodies.
    prepared = session.prepare_request(Request("GET", url, headers=headers))
    options = session.merge_environment_settings(url, {}, True, None, None)
    adapter = session.get_adapter(url)
    if adapter.max_retries.total != 0:
        raise ValueError("The archive transport must have zero automatic retries.")
    return adapter.send(prepared, timeout=(20, 90), **options)


def live_metadata(session):
    record = get_json(session, RECORD_URL)
    file = get_json(session, FILE_URL)
    if (str(record["id"]), record["doi"], record["status"]) != (RECORD, DOI, "published"):
        raise ValueError("The official Zenodo record identity changed.")
    if (file["key"], file["size"], file["checksum"], file["file_id"], file["version_id"],
            file["status"], file["links"]["content"]) != (
        FILE, ARCHIVE_SIZE, f"md5:{ARCHIVE_MD5}", FILE_ID, VERSION_ID, "completed", CONTENT_URL
    ):
        raise ValueError("The published Zenodo file or version identity changed.")
    with session.head(CONTENT_URL, stream=True, allow_redirects=False, timeout=(15, 45),
                      headers={"Accept-Encoding": "identity"}) as response:
        headers = content_headers(response)
        check_content_headers(response.status_code, headers)
    return {"record_revision": record.get("revision"), "file_metadata": file, "head_headers": headers,
            "verified_at_utc": utc_now()}


def archive_hashes(path):
    md5, sha = hashlib.md5(usedforsecurity=False), hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(CHUNK_BYTES), b""):
            count += len(block)
            md5.update(block)
            sha.update(block)
    return {"bytes": count, "md5": md5.hexdigest(), "sha256": sha.hexdigest()}


def check_hashes(hashes):
    if (hashes["bytes"], hashes["md5"]) != (ARCHIVE_SIZE, ARCHIVE_MD5):
        raise ValueError("Complete-file size or published MD5 verification failed.")


def download_once(part, ledger_path, session, metadata):
    ledger = {"authorization": ledger_path.parent.name, "source": archive_identity(), "preflight": metadata,
              "archive_body_cap_bytes": ARCHIVE_SIZE, "archive_bytes_charged": ARCHIVE_SIZE,
              "archive_bytes_observed": 0, "archive_budget_remaining_bytes": 0, "attempts": 1,
              "status": "reserved", "reserved_at_utc": utc_now()}
    headers = {"Accept-Encoding": "identity"}
    # Exclusive creation prevents a repeat even after an interrupted Colab session.
    fd = os.open(ledger_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as receipt:
        json.dump(ledger, receipt, indent=2)
        receipt.flush()
        os.fsync(receipt.fileno())
    md5, sha = hashlib.md5(usedforsecurity=False), hashlib.sha256()
    count = last_checkpoint = 0
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as staged, archive_response(session, CONTENT_URL, headers) as response:
            got = content_headers(response)
            ledger.update(http_status=response.status_code, response_headers=got)
            check_content_headers(response.status_code, got)
            for key in ("ETag", "Last-Modified"):
                before = metadata["head_headers"].get(key)
                after = got.get(key)
                if before and after and before != after:
                    raise ValueError(f"Conflicting Zenodo version metadata across HEAD and GET: {key}.")
            while count < ARCHIVE_SIZE:
                block = response.raw.read(min(CHUNK_BYTES, ARCHIVE_SIZE - count), decode_content=False)
                if not block:
                    raise OSError("The complete archive response ended before the pinned byte count.")
                count += len(block)
                if count > ARCHIVE_SIZE:
                    raise OSError("Archive response exceeded the authorized byte ceiling.")
                ledger["archive_bytes_observed"] = count
                staged.write(block)
                md5.update(block)
                sha.update(block)
                if count - last_checkpoint >= CHECKPOINT_BYTES:
                    staged.flush()
                    write_report(ledger_path, ledger)
                    last_checkpoint = count
            staged.flush()
            os.fsync(staged.fileno())
        hashes = {"bytes": count, "md5": md5.hexdigest(), "sha256": sha.hexdigest()}
        ledger["computed_hashes"] = hashes
        check_hashes(hashes)
        ledger["status"] = "checksum_verified_pending_zip_structure"
        return hashes
    except BaseException as error:
        ledger.update(status="stopped", issue=f"{type(error).__name__}: {error}")
        raise
    finally:
        ledger["updated_at_utc"] = utc_now()
        write_report(ledger_path, ledger)


def local_member_offsets(stream, entries):
    """Verify local declarations and expose byte offsets without decompressing any member."""
    for entry in entries:
        name = entry["member"]
        if (not name or PurePosixPath(name).is_absolute() or chr(92) in name or ":" in name
                or any(part in {"", ".", ".."} for part in name.rstrip("/").split("/"))
                or any(ord(char) < 32 for char in name)):
            raise ValueError(f"Unsafe ZIP member path: {name!r}.")
        offset = entry["local_header_offset"]
        stream.seek(offset)
        raw = stream.read(LOCAL_HEADER.size)
        if len(raw) != LOCAL_HEADER.size:
            raise ValueError(f"Truncated ZIP local header: {name}.")
        signature, _, flags, compression, _, _, crc, compressed, size, name_length, extra_length = LOCAL_HEADER.unpack(raw)
        data_start = offset + LOCAL_HEADER.size + name_length + extra_length
        data_end = data_start + entry["compressed_bytes"]
        if (signature != b"PK\x03\x04" or compression != entry["compression_method"] or flags != entry["zip_flags"]
                or flags & 1 or data_end > entry["next_local_header_or_directory_offset"]
                or stream.read(name_length).decode("utf-8" if flags & 0x800 else "cp437") != name):
            raise ValueError(f"ZIP local header conflicts with central metadata: {name}.")
        if not flags & 8:
            if (size not in (entry["member_bytes"], 0xFFFFFFFF)
                    or compressed not in (entry["compressed_bytes"], 0xFFFFFFFF)
                    or f"{crc:08x}" != entry["member_crc32"]):
                raise ValueError(f"ZIP local CRC or sizes conflict with central metadata: {name}.")
        entry.update(local_extra_field_bytes=extra_length, compressed_data_offset=data_start,
                     compressed_data_end_exclusive=data_end)


def verify_archive(path, cache, project, expected_sha):
    hashes = archive_hashes(path)
    check_hashes(hashes)
    if hashes["sha256"] != expected_sha:
        raise ValueError("Fresh-process SHA-256 differs from the acquisition receipt.")
    _, additions, trial, _, receipts = approved_inputs(project)
    with path.open("rb") as stream:
        stream.seek(-TAIL_BYTES, os.SEEK_END)
        tail = stream.read(TAIL_BYTES)
        entries, directory, directory_start = parse_directory(tail)
        verify_prior_entries(entries, receipts)
        local_member_offsets(stream, entries)
    with zipfile.ZipFile(path) as entire:
        if entire.start_dir != directory_start or len(entire.infolist()) != len(entries):
            raise ValueError("The complete archive and independent tail parser disagree on the directory.")
    for receipt in receipts:
        cached = read_verified(project / "data/raw/camels" / receipt["archive_member"], receipt["member_sha256"])
        if len(cached) != receipt["member_bytes"] or f"{zlib.crc32(cached):08x}" != receipt["member_crc32"]:
            raise ValueError(f"Stage 02 cached member disagrees with its stored receipt: {receipt['archive_member']}")
    pairs = index_pairs(entries)
    inventory = {gauge: camels_pair(pairs, gauge) for gauge in additions}
    missing = [gauge for gauge, pair in inventory.items() if not pair]
    trial_missing = [gauge for gauge in TRIAL_GAUGES if gauge in missing]
    trial_members = [item for gauge in TRIAL_GAUGES for item in (inventory[gauge] or [])]
    decoded = sum(item["member_bytes"] for item in trial_members)
    estimates = trial["resource_estimates"]
    proposal = {
        "status": "pending_trial_approval" if not trial_missing else "blocked_by_missing_pairs",
        "year": 2004, "trial_gauges": list(TRIAL_GAUGES), "trial_missing_pairs": trial_missing,
        "first_predictor_label": trial["first_predictor_label"], "last_predictor_label": trial["last_predictor_label"],
        "final_padded_coordinate_utc": trial["last_padded_coordinate_utc_inclusive"],
        "expected_basin_days": trial["expected_basin_days"],
        "theoretical_within_trial_pairs": trial["theoretical_within_trial_pairs"],
        "all_25_member_pairs": inventory, "missing_pairs_among_25": missing, "local_camels_members": trial_members,
        "local_camels_compressed_payload_bytes": sum(item["compressed_bytes"] for item in trial_members),
        "local_camels_uncompressed_member_bytes": decoded, "camels_external_acquisition_bytes": 0,
        "pardig_objects": trial["rainfall_objects"], "pardig_external_acquisition_bytes": TRIAL_RAIN_BYTES,
        "combined_trial_external_acquisition_bytes": TRIAL_RAIN_BYTES if not trial_missing else None,
        "estimated_incremental_trial_storage_bytes": (
            decoded + TRIAL_RAIN_BYTES + estimates["estimated_daily_csv_bytes"] + estimates["estimated_checkpoint_bytes"]
        ) if not trial_missing else None,
        "persistent_camels_archive_bytes": ARCHIVE_SIZE, "trial_executed": False,
        "planned_local_extraction": [
            "After trial approval, use the promoted archive and only the ten listed member paths.",
            "Validate each path and decoded size and CRC32 and record a local SHA-256 for each extracted file.",
            "Reuse the cached coordinates and acquire only the eleven listed PARDIG objects if separately approved.",
        ],
    }
    write_atomic(cache / "raw_tail.bin", tail)
    write_atomic(cache / "central_directory.bin", directory)
    write_report(cache / "complete_index.json", entries)
    write_report(cache / "trial_proposal.json", proposal)
    return {"archive_hashes": hashes, "non_directory_entries": sum(not item["is_directory"] for item in entries),
            "total_directory_entries": len(entries), "archive_member_contents_opened": 0,
            "stage_02_receipts_checked": len(receipts), "central_directory_start": directory_start,
            "independent_process_pid": os.getpid(), "matched_pairs_among_25": len(inventory) - len(missing),
            "missing_pairs_among_25": missing, "trial_missing_pairs": trial_missing,
            "local_trial_camels_decoded_bytes": decoded,
            "remaining_external_trial_bytes": proposal["combined_trial_external_acquisition_bytes"],
            "estimated_incremental_trial_storage_bytes": proposal["estimated_incremental_trial_storage_bytes"],
            "index_artifacts": {name: {"bytes": (cache / name).stat().st_size,
                                      "sha256": hashlib.sha256((cache / name).read_bytes()).hexdigest()}
                                for name in ("raw_tail.bin", "central_directory.bin", "complete_index.json", "trial_proposal.json")}}


def existing_archive(project, destination):
    if destination.is_symlink():
        raise ValueError("The approved archive destination must be a regular project file.")
    if destination.is_file():
        return destination
    for folder in ("data/raw", "data/external", "data/interim"):
        for path in sorted((project / folder).rglob("*")):
            if (not path.is_symlink() and path.is_file() and path.stat().st_size == ARCHIVE_SIZE
                    and archive_hashes(path)["md5"] == ARCHIVE_MD5):
                return path
    return None


def check_preserved_attempts(project, fresh):
    protected = {OLD_LEDGER: OLD_LEDGER_SHA, **(PREVIOUS_FULL_RECEIPTS if fresh else {})}
    for relative, digest in protected.items():
        payload = read_verified(project / relative, digest)
        if fresh and relative == f"data/interim/{STEM}/transfer_ledger.json":
            previous = json.loads(payload)
            check_content_headers(previous["http_status"], previous["response_headers"])
    return protected


def run(project):
    return acquire(project, STEM)


def run_fresh(project):
    return acquire(project, FRESH_AUTHORIZATION)


def acquire(project, authorization):
    import requests

    if authorization not in (STEM, FRESH_AUTHORIZATION):
        raise ValueError("Unknown full-archive authorization.")
    project = Path(project).resolve()
    raw = project / "data/raw/camels"
    cache = project / "data/interim" / authorization
    cache.mkdir(parents=True, exist_ok=True)
    ledger_path = cache / "transfer_ledger.json"
    destination = raw / FILE
    staged = raw / (f"{FILE}.full_archive_attempt_2.part" if authorization == FRESH_AUTHORIZATION
                    else f"{FILE}.full_archive.part")
    report_path = cache / "verification.json"
    lock = cache / "execution.lock"
    lock.mkdir()
    try:
        screen, _, _, _, _ = approved_inputs(project)
        previous_receipts = check_preserved_attempts(project, authorization == FRESH_AUTHORIZATION)
        path = existing_archive(project, destination)
        mode = "reused_existing_full_archive"
        scratch = Path(tempfile.gettempdir())
        storage = {str(folder): shutil.disk_usage(folder).free for folder in (raw, scratch)}
        if path is not None:
            hashes = archive_hashes(path)
            check_hashes(hashes)
        else:
            if ledger_path.exists() or staged.exists():
                raise RuntimeError("The sole transfer was previously reserved or staged. No retry is authorized.")
            if storage[str(raw)] < ARCHIVE_SIZE + INDEX_WORKSPACE_BYTES or storage[str(scratch)] < INDEX_WORKSPACE_BYTES:
                raise RuntimeError(f"Insufficient storage for the archive and verification artifacts: {storage}.")
            with requests.Session() as session:
                hashes = download_once(staged, ledger_path, session, live_metadata(session))
            path, mode = staged, "full_archive_acquired"

        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--verify", str(project),
                                 str(path), str(cache), hashes["sha256"]], cwd=project, text=True,
                                capture_output=True, check=False)
        if result.returncode:
            raise RuntimeError(f"Independent ZIP verification failed: {result.stderr.strip()[-1800:]}")
        report = json.loads(result.stdout)
        for rel, digest in screen["accepted_dataset_digests"].items():
            read_verified(project / rel, digest)
        check_preserved_attempts(project, authorization == FRESH_AUTHORIZATION)
        if path == staged:
            if destination.exists():
                raise FileExistsError("An archive appeared at the intended destination during verification.")
            os.replace(staged, destination)
            path = destination
        report.update(status="passed" if not report["missing_pairs_among_25"] else "passed_with_member_gaps",
                      mode=mode, archive_path=str(path.relative_to(project)), source=archive_identity(),
                      archive_bytes_read_this_run=ARCHIVE_SIZE if mode == "full_archive_acquired" else 0,
                      storage_available_before_bytes=storage, old_ledger_sha256=OLD_LEDGER_SHA,
                      preserved_transfer_receipts=previous_receipts,
                      working_space_target_bytes=WORKING_BYTES,
                      meets_8_gb_working_space_target=min(storage.values()) >= WORKING_BYTES,
                      trial_source=f"data/interim/{authorization}/trial_proposal.json")
        if ledger_path.exists():
            ledger = json.loads(ledger_path.read_bytes())
            if ledger.get("computed_hashes") == hashes:
                ledger.update(status="verified_and_promoted", archive_path=report["archive_path"],
                              verified_archive_hashes=hashes, verified_at_utc=utc_now())
                write_report(ledger_path, ledger)
        write_report(report_path, report)
    except Exception as error:
        if ledger_path.exists():
            ledger = json.loads(ledger_path.read_bytes())
            if ledger["status"] != "verified_and_promoted":
                ledger.update(status="stopped", issue=f"{type(error).__name__}: {error}")
                write_report(ledger_path, ledger)
        else:
            ledger = {"archive_bytes_observed": 0, "archive_bytes_charged": 0}
        report = {"status": "stopped", "issue": f"{type(error).__name__}: {error}",
                  "archive_bytes_observed": ledger["archive_bytes_observed"],
                  "archive_bytes_charged": ledger["archive_bytes_charged"],
                  "archive_budget_remaining_bytes": ARCHIVE_SIZE - ledger["archive_bytes_charged"]}
        write_report(cache / "stopped.json", report)
    finally:
        lock.rmdir()
    return report


if __name__ == "__main__" and len(sys.argv) == 6 and sys.argv[1] == "--verify":
    print(json.dumps(verify_archive(Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[2]), sys.argv[5])))
