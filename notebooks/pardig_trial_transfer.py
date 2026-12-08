"""One bounded, generation-pinned GET for each approved rainfall tile."""

import json
from time import perf_counter

from colab_pardig_pilot_extract import write_atomic, write_report
from colab_stage_03_camels_full_archive import archive_response, utc_now
from colab_stage_03_gap_recovery import check_object
from colab_stage_03_test_batch_2000 import LAYOUT, STORE, check_response, sha256

CAP = 46_472_968
BLOCK_BYTES = 256 * 1024


def normalized_tiles(manifest, *, expected_count=11, cap=CAP):
    records = {}
    for row in manifest:
        key = row["key"]
        parts = key.split("/")
        if (len(parts) != 5 or parts[:3] != ["precipitation", "c", "0"]
                or not all(x.isascii() and x.isdecimal() for x in parts[3:])
                or key in records or row["url"] != f"{STORE}/{key}" or row["status"] != "verified_metadata"
                or not str(row["provider_generation"]).isdecimal() or not 0 < row["compressed_bytes"] <= cap
                or not row["md5_base64"] or not row["crc32c_base64"]):
            raise ValueError(f"Invalid approved tile manifest object: {key}.")
        records[key] = {**row, "generation": row["provider_generation"], "size_bytes": row["compressed_bytes"],
                        "local_path": f"zarr_chunks/{LAYOUT}/{key}"}
    if len(records) != expected_count or sum(row["size_bytes"] for row in records.values()) != cap:
        raise ValueError("Tile manifest differs from the approved count or cap.")
    return records


def checksums(response, record, *, require_both):
    hashes = dict(item.strip().split("=", 1) for item in response.headers.get("x-goog-hash", "").split(",") if "=" in item)
    for key in ("md5", "crc32c"):
        if (require_both or key in hashes) and hashes.get(key) != record[f"{key}_base64"]:
            raise ValueError(f"Provider {key} checksum is missing or changed for {record['key']}.")
    return hashes


def pinned_url(record):
    return f"{record['url']}?generation={record['generation']}"


def verify_headers(response, record):
    check_response(response, record)
    if response.url != pinned_url(record) or any(key in response.headers for key in (
        "Location", "Transfer-Encoding", "Content-Range",
    )):
        raise ValueError(f"Unexpected origin, redirect or response framing for {record['key']}.")


def head(session, record):
    with session.head(pinned_url(record), headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"},
                      allow_redirects=False, stream=True, timeout=(15, 45)) as response:
        verify_headers(response, record)
        return {"url": response.url, "provider_checksums": checksums(response, record, require_both=True),
                "generation": record["generation"], "size_bytes": record["size_bytes"], "checked_at_utc": utc_now()}


def receive(response, record, attempt):
    verify_headers(response, record)
    attempt["provider_response_checksums"] = checksums(response, record, require_both=False)
    payload = bytearray()
    while len(payload) < record["size_bytes"]:
        remaining = record["size_bytes"] - len(payload)
        block = response.raw.read(min(BLOCK_BYTES, remaining), decode_content=False)
        if not block:
            raise OSError(f"Truncated rainfall object: {record['key']}.")
        if len(block) > remaining:
            raise OSError("Rainfall body exceeded its reserved byte count.")
        payload.extend(block)
        attempt["observed_bytes"] = len(payload)
    return payload


def fetch(raw, records, work, scope_digest, report, *, cap=CAP):
    import requests

    work.mkdir(parents=True, exist_ok=True)
    path = work / "transfer_ledger.json"
    ledger = (json.loads(path.read_bytes()) if path.is_file() else
              {"scope_sha256": scope_digest, "archive_body_cap_bytes": cap, "attempts": {}, "provider_heads": {}})
    attempts = ledger["attempts"]
    if ((ledger["scope_sha256"], ledger["archive_body_cap_bytes"]) != (scope_digest, cap)
            or attempts.keys() - records.keys() or ledger["provider_heads"].keys() - records.keys()
            or any(entry["reserved_bytes"] != records[key]["size_bytes"] or
                   not 0 <= entry["observed_bytes"] <= entry["reserved_bytes"] or entry["status"]
                   not in ("reserved", "stopped", "complete") for key, entry in attempts.items())):
        raise ValueError("Rainfall ledger differs from the approved acquisition scope or reservation bounds.")
    charged = lambda: sum(item["reserved_bytes"] for item in attempts.values())
    if charged() > cap:
        raise ValueError("The existing reservation ledger exceeds the approved cap.")
    observed_before = sum(item["observed_bytes"] for item in attempts.values())
    reused, written = {}, {}
    started = perf_counter()
    try:
        pending = []
        for key, record in sorted(records.items()):
            destination = raw / record["local_path"]
            if destination.is_file():
                payload = destination.read_bytes()
                check_object(payload, record)
                digest = sha256(payload)
                entry = attempts.get(key)
                if entry and entry["status"] == "complete" and (
                    entry["sha256"] != digest or entry["observed_bytes"] != record["size_bytes"]
                ):
                    raise ValueError(f"Completed acquisition receipt differs from the cache: {key}.")
                reused[key] = digest
            elif key in attempts:
                raise RuntimeError(f"{key} was already reserved. A lost or incomplete transfer cannot be retried under the exact cap.")
            else:
                pending.append((key, record, destination))
        if charged() + sum(record["size_bytes"] for _, record, _ in pending) > cap:
            raise RuntimeError("Remaining archive byte cap cannot fund all missing objects.")
        with requests.Session() as session:
            for key, record, _ in pending:
                ledger["provider_heads"][key] = head(session, record)
            write_report(path, ledger)
            for key, record, destination in pending:
                attempt = {"reserved_bytes": record["size_bytes"], "observed_bytes": 0, "status": "reserved",
                           "requested_url": pinned_url(record), "started_at_utc": utc_now()}
                attempts[key] = attempt
                write_report(path, ledger)
                try:
                    with archive_response(session, pinned_url(record), {"Accept-Encoding": "identity"}) as response:
                        attempt["http_status"] = response.status_code
                        payload = receive(response, record, attempt)
                    check_object(payload, record)
                    digest = sha256(payload)
                    write_atomic(destination, payload)
                    if sha256(destination.read_bytes()) != digest:
                        raise ValueError(f"Failed cache read-back: {key}.")
                    attempt.update(status="complete", sha256=digest)
                    written[key] = digest
                except BaseException as error:
                    attempt.update(status="stopped", issue=f"{type(error).__name__}: {error}")
                    raise
                finally:
                    write_report(path, ledger)
    finally:
        observed = sum(item["observed_bytes"] for item in attempts.values())
        report.update(archive_bytes_observed_this_run=observed - observed_before,
                      archive_bytes_observed_cumulative=observed, archive_bytes_charged_cumulative=charged(),
                      reused_tiles=reused, acquired_tiles=written, wall_seconds=perf_counter() - started,
                      max_object_staging_bytes=max((records[key]["size_bytes"] for key in written), default=0))
    return {**reused, **written}
