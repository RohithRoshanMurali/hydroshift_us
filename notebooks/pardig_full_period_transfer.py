"""Strictly bounded acquisition for the six approved development coordinates."""

import json
from time import perf_counter

from colab_pardig_pilot_extract import write_atomic, write_report
from colab_stage_03_gap_recovery import check_object
from colab_stage_03_test_batch_2000 import (
    LAYOUT, RANGE_BYTES, STORE, charged_bytes, check_response, sha256, verified_prefix,
)


CAP = 375_672
APPROVED = {
    "time/c/4": ("1793775659862792", 62_612, "ual1OMlyETKowH0fCHtQVw==", "azcMIA=="),
    "time/c/5": ("1793775659804094", 62_615, "BDeACkDXFYpCxvD8hLfuVw==", "atSVvQ=="),
    "time/c/6": ("1793775659755588", 62_612, "HsYzdy3D7ahPBwtNeBX9OA==", "cHD+BA=="),
    "time/c/8": ("1793775659797529", 62_611, "WXHb1ABOvHZiPdl88Q+YMQ==", "fiIu8A=="),
    "time/c/9": ("1793775659877392", 62_613, "v2jJBuVbu7U4DqP7a6UIrw==", "6T7yJA=="),
    "time/c/10": ("1793775659705207", 62_609, "WEugN0bLRsqnqH1sPtrBHg==", "4Khj/A=="),
}


def approved_objects(objects):
    listed = {item["key"]: item for item in objects}
    if len(listed) != len(objects):
        raise ValueError("Duplicate coordinate keys in the accepted inventory.")
    selected = []
    for key, expected in APPROVED.items():
        obj = listed[key]
        if ((obj["generation"], obj["size_bytes"], obj["md5_base64"], obj["crc32c_base64"]) != expected
                or obj["url"] != f"{STORE}/{key}" or obj["local_path"] != f"zarr_chunks/{LAYOUT}/{key}"):
            raise ValueError(f"Provider metadata differs from the approved object identity: {key}.")
        selected.append(obj)
    if sum(obj["size_bytes"] for obj in selected) != CAP:
        raise ValueError("The six approved object sizes do not match the cumulative byte cap.")
    return selected


def ledger_scope():
    return sha256(json.dumps(APPROVED, sort_keys=True).encode())


def read_ledger(path):
    expected = {"authorization_sha256": ledger_scope(), "archive_body_cap_bytes": CAP, "prefixes": {},
                "provider_heads": {}, "attempts": []}
    ledger = json.loads(path.read_bytes()) if path.is_file() else expected
    if (ledger["authorization_sha256"], ledger["archive_body_cap_bytes"]) != (ledger_scope(), CAP):
        raise ValueError("The transfer ledger does not match this authorization.")
    if set(ledger["prefixes"]) - APPROVED.keys() or set(ledger["provider_heads"]) - APPROVED.keys():
        raise ValueError("The transfer ledger contains an unapproved object.")
    offsets = dict.fromkeys(APPROVED, 0)
    for index, item in enumerate(ledger["attempts"]):
        key = item["key"]
        if key not in APPROVED:
            raise ValueError("The transfer ledger contains an unapproved range.")
        generation, size, _, _ = APPROVED[key]
        head = ledger["provider_heads"].get(key, {})
        length = item["end"] - item["start"] + 1
        if ((head.get("url"), head.get("generation"), head.get("size_bytes"), head.get("status_code"))
                != (f"{STORE}/{key}", generation, size, 200) or
                item["start"] != offsets[key] or not 0 < length <= size - offsets[key] or
                not 0 <= item["observed_bytes"] <= length):
            raise ValueError("A range reservation differs from the approved object or verified prefix.")
        if item["status"] == "complete" and item["observed_bytes"] == length:
            offsets[key] += length
        elif item["status"] not in ("reserved", "stopped") or index != len(ledger["attempts"]) - 1:
            raise ValueError("Non-final reservation or inconsistent completed range in the ledger.")
    if any(ledger["prefixes"].get(key, {}).get("bytes", 0) != length for key, length in offsets.items()):
        raise ValueError("Committed object prefixes disagree with the transfer reservations.")
    if charged_bytes(ledger) > CAP:
        raise ValueError("The transfer ledger exceeds the approved archive-body cap.")
    return ledger


def receive_range(session, record, prefix, part, ledger, ledger_path):
    start = len(prefix)
    length = min(RANGE_BYTES, record["size_bytes"] - start)
    if length <= 0 or charged_bytes(ledger) + length > CAP:
        raise RuntimeError("The remaining archive byte cap cannot fund the next range.")
    end = start + length - 1
    attempt = {"key": record["key"], "start": start, "end": end, "observed_bytes": 0, "status": "reserved"}
    ledger["attempts"].append(attempt)
    write_report(ledger_path, ledger)
    data = bytearray()
    try:
        with session.get(record["url"], params={"generation": record["generation"]},
                         headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"},
                         allow_redirects=False, stream=True, timeout=(10, 45)) as response:
            check_response(response, record, start=start, end=end)
            while len(data) < length:
                chunk = response.raw.read(min(4096, length - len(data)), decode_content=False)
                if not chunk:
                    raise IOError(f"Incomplete body for {record['key']} after {len(data)} range bytes.")
                data.extend(chunk)
                attempt["observed_bytes"] = len(data)
        combined = prefix + data
        write_atomic(part, combined)
        ledger["prefixes"][record["key"]] = {"bytes": len(combined), "sha256": sha256(combined)}
        attempt["status"] = "complete"
        return combined
    except BaseException as error:
        attempt.update(status="stopped", issue=f"{type(error).__name__}: {error}")
        raise
    finally:
        write_report(ledger_path, ledger)


def provider_head(session, record):
    # Inspect the live generation, then pin all range requests to that generation.
    with session.head(record["url"], headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"},
                      allow_redirects=False, timeout=(10, 20)) as response:
        check_response(response, record)
        raw_hashes = response.headers.get("x-goog-hash", "")
        hashes = dict(item.strip().split("=", 1) for item in raw_hashes.split(",") if "=" in item)
        expected = {"md5": record["md5_base64"], "crc32c": record["crc32c_base64"]}
        if any(key in hashes and hashes[key] != value for key, value in expected.items()):
            raise ValueError(f"Provider checksum metadata changed: {record['key']}.")
        return {"url": record["url"], "status_code": response.status_code, "generation": record["generation"],
                "size_bytes": record["size_bytes"], "provider_hash_header": raw_hashes}


def fetch_coordinates(raw, staging, records, report, session):
    records = approved_objects(records)
    staging.mkdir(parents=True, exist_ok=True)
    lock = staging / "active_transfer"
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise RuntimeError("A transfer lock exists. Review the ledger before continuing.") from error
    ledger_path = staging / "transfer_ledger.json"
    ledger = None
    started = perf_counter()
    report["verified_objects"] = []
    try:
        ledger = read_ledger(ledger_path)
        observed_before = sum(item["observed_bytes"] for item in ledger["attempts"])
        work = []
        for record in records:
            key = record["key"]
            path = raw / record["local_path"]
            if path.is_file():
                data = path.read_bytes()
                check_object(data, record)
                report["verified_objects"].append({"key": key, "sha256": sha256(data), "reused": True})
                continue
            part = staging / f"coordinate_{key.rsplit('/', 1)[-1]}.part"
            prefix = verified_prefix(part, key, ledger)
            work.append((record, path, part, prefix))
        remaining = sum(record["size_bytes"] - len(prefix) for record, _, _, prefix in work)
        if charged_bytes(ledger) + remaining > CAP:
            raise RuntimeError("The remaining cap cannot complete the verified missing suffixes.")
        for record, _, _, prefix in work:
            if len(prefix) < record["size_bytes"]:
                ledger["provider_heads"][record["key"]] = provider_head(session, record)
        if not ledger_path.is_file() or work:
            write_report(ledger_path, ledger)
        for record, path, part, data in work:
            while len(data) < record["size_bytes"]:
                data = receive_range(session, record, data, part, ledger, ledger_path)
            check_object(data, record)
            digest = sha256(data)
            write_atomic(path, data)
            if sha256(path.read_bytes()) != digest:
                raise ValueError(f"Cache publication failed read-back verification: {record['key']}.")
            write_report(path.with_name(path.name + ".provenance.json"), {
                **{k: record[k] for k in ("key", "url", "generation", "size_bytes", "md5_base64", "crc32c_base64")},
                "sha256": digest, "transfer_authorization_sha256": ledger["authorization_sha256"],
            })
            report["verified_objects"].append({"key": record["key"], "sha256": digest, "reused": False})
    finally:
        if ledger is not None:
            observed = sum(item["observed_bytes"] for item in ledger["attempts"])
            charged = charged_bytes(ledger)
            report.update(archive_bytes_observed_this_run=observed - observed_before, archive_bytes_observed_cumulative=observed,
                          archive_bytes_charged_cumulative=charged, archive_bytes_charged_but_unconfirmed=charged - observed,
                          provider_heads=ledger["provider_heads"], range_attempt_count=len(ledger["attempts"]))
        report["wall_seconds"] = round(perf_counter() - started, 3)
        lock.rmdir()
