"""Verify live access controls and acquire only the approved rainfall objects."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from importlib import metadata
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from colab_stage_03_gap_recovery import check_object
from stage_07_evidence_audit import digest, local_path, require, write_json
from stage_07_metadata_plan import RejectRedirect, provider_checksums
from stage_07_predictor_access import synthetic_preflight
from stage_07_predictor_freeze import CAP, WORK, frozen_scope

APPROVED_RESERVE = 8_000_000_000
LEDGER = f"{WORK}/rainfall_acquisition_ledger.json"


def now():
    return datetime.now(timezone.utc).isoformat()


def save_ledger(path, ledger):
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as temporary:
        json.dump(ledger, temporary, sort_keys=True, indent=2)
        temporary.write("\n")
        temporary.flush()
        os.fsync(temporary.fileno())
    os.replace(temporary.name, path)


def checked_response(opener, record, method):
    url = record["url"]
    if method == "GET":
        url += "?" + urlencode({"generation": record["generation"]})
    headers = {"Accept-Encoding": "identity", "Cache-Control": "no-cache"}
    response = opener.open(Request(url, headers=headers, method=method), timeout=60)
    try:
        actual = response.headers
        require(response.status == 200 and response.geturl() == url
                and actual.get("x-goog-generation") == record["generation"]
                and actual.get("Content-Length") == str(record["size_bytes"])
                and actual.get("Content-Encoding", "identity").lower() == "identity"
                and not actual.get("Content-Range") and not actual.get("Transfer-Encoding")
                and provider_checksums(actual) == {"md5": record["md5_base64"], "crc32c": record["crc32c_base64"]},
                f"{method} identity, length, encoding or provider checksum differs for {record['key']}.")
    except BaseException:
        response.close()
        raise
    return response


def target_path(destination, key):
    path = destination / key
    require(path.resolve().is_relative_to(destination.resolve()), "Rainfall destination escapes the approved scope.")
    return path


def verify_complete(path, attempt):
    require(path.is_file() and path.stat().st_size == attempt["observed_bytes"], "A completed rainfall object is missing.")
    with path.open("rb") as stream:
        require(file_digest(stream, "sha256").hexdigest() == attempt["sha256"],
                "Completed rainfall content differs from its local checksum.")


def open_ledger(path, destination, approved, freeze_sha, cap):
    ledger = json.loads(path.read_bytes()) if path.exists() else {
        "freeze_sha256": freeze_sha, "archive_body_cap_bytes": cap, "approved_objects": len(approved), "attempts": [],
    }
    require((ledger["freeze_sha256"], ledger["archive_body_cap_bytes"], ledger["approved_objects"]) ==
            (freeze_sha, cap, len(approved)), "The transfer ledger belongs to a different authorization.")
    attempts = ledger["attempts"]
    require([entry["key"] for entry in attempts] == list(approved)[:len(attempts)],
            "Transfer order or approved object inventory changed.")
    require(sum(item["reserved_bytes"] for item in attempts) <= cap, "Archive reservations exceed the byte cap.")
    for attempt in attempts:
        record = approved[attempt["key"]]
        require((attempt["reserved_bytes"], attempt["generation"]) == (record["size_bytes"], record["generation"]),
                "A reservation differs from the approved object.")
        require(attempt["status"] == "complete", "A stopped or interrupted reservation requires Master Chat review.")
        require(attempt["observed_bytes"] == record["size_bytes"], "A completed reservation lacks verified bytes.")
        verify_complete(target_path(destination, attempt["key"]), attempt)
    return ledger


def fetch_body(opener, record, destination, ledger, ledger_path):
    key = record["key"]
    path = target_path(destination, key)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    require(not path.exists() and not part.exists(), "An object has an unexplained local file. Transfer stopped.")
    charge = record["size_bytes"]
    require(sum(item["reserved_bytes"] for item in ledger["attempts"]) + charge <= ledger["archive_body_cap_bytes"],
            "Remaining approved bytes cannot fund the next full object.")
    attempt = {"key": key, "status": "reserved", "generation": record["generation"], "reserved_bytes": charge,
               "observed_bytes": 0, "reserved_utc": now(),
               "provider_md5_base64": record["md5_base64"], "provider_crc32c_base64": record["crc32c_base64"]}
    ledger["attempts"].append(attempt)
    save_ledger(ledger_path, ledger)
    try:
        with checked_response(opener, record, "GET") as response, part.open("xb") as sink:
            while attempt["observed_bytes"] < charge:
                remaining = charge - attempt["observed_bytes"]
                chunk = response.read(min(1 << 20, remaining))
                if not chunk:
                    raise EOFError("Rainfall response ended before the reserved length.")
                attempt["observed_bytes"] += len(chunk)
                sink.write(chunk)
            sink.flush()
            os.fsync(sink.fileno())
        payload = part.read_bytes()
        check_object(payload, record)
        attempt["sha256"] = sha256(payload).hexdigest()
        part.replace(path)
        verify_complete(path, attempt)
        attempt.update(status="complete", finished_utc=now())
    except BaseException as error:
        attempt.update(status="stopped", error=f"{type(error).__name__}: {error}", finished_utc=now())
        raise
    finally:
        save_ledger(ledger_path, ledger)


def acquire(records, destination, ledger_path, freeze_sha, cap, opener):
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    approved = {record["key"]: record for record in records}
    require(len(approved) == len(records) and sum(record["size_bytes"] for record in records) == cap,
            "Approved rainfall object sizes or key count differ.")
    lock = ledger_path.parent / "active_rainfall_transfer"
    lock.mkdir(mode=0o700)
    try:
        ledger = open_ledger(ledger_path, destination, approved, freeze_sha, cap)
        pending = records[len(ledger["attempts"]):]
        if not pending:
            return ledger
        if "provider_head_recheck_utc" not in ledger:
            for record in pending:
                with checked_response(opener, record, "HEAD"):
                    pass
            ledger["provider_head_recheck_utc"] = now()
            save_ledger(ledger_path, ledger)
        for record in pending:
            fetch_body(opener, record, destination, ledger, ledger_path)
        return ledger
    finally:
        lock.rmdir()


def live_environment(directory):
    free = {"drive_bytes": shutil.disk_usage(directory).free, "tmp_bytes": shutil.disk_usage("/tmp").free}
    require(min(free.values()) >= APPROVED_RESERVE, "Drive or temporary disk has less than the approved 8 GB reserve.")
    packages = {}
    for name in ("numpy", "zstandard", "geopandas", "shapely", "torch", "xgboost"):
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    gpu = []
    if shutil.which("nvidia-smi"):
        result = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.free",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True, check=False)
        if result.returncode == 0:
            gpu = result.stdout.splitlines()
    memory = Path("/proc/meminfo").read_text().splitlines()
    host_ram = 1024 * int(next(row.split()[1] for row in memory if row.startswith("MemTotal:")))
    available_ram = 1024 * int(next(row.split()[1] for row in memory if row.startswith("MemAvailable:")))
    return {"system": platform.platform(), "python": platform.python_version(), "packages": packages,
            "available_cpu_count": len(os.sched_getaffinity(0)), "host_ram_bytes": host_ram,
            "available_ram_bytes": available_ram, "gpu_model_driver_free_mib": gpu, **free}


def run(freeze_sha):
    scope = frozen_scope(freeze_sha)
    require(len(scope["approved_new_rainfall"]) == 47 and scope["archive_body_cap_bytes"] == CAP,
            "Runtime acquisition scope differs from the 47-object approval.")
    for record in scope["cached_rainfall"] + scope["cached_coordinates"]:
        relative = f"data/raw/pardig/{record['local_path']}"
        require(digest(relative) == record["sha256"] and local_path(relative).stat().st_size == record["size_bytes"],
                "A required existing cache object differs from the freeze.")
    directory = local_path(WORK)
    environment = live_environment(directory)
    access = synthetic_preflight(live=True)
    access.update(freeze_sha256=freeze_sha, broker_sha256=digest("notebooks/stage_07_predictor_access.py"))
    access_path = f"{WORK}/access_preflight.json"
    access_sha = write_json(access_path, access)
    environment_path = f"{WORK}/acquisition_environment.json"
    if not local_path(environment_path).exists():
        write_json(environment_path, {"freeze_sha256": freeze_sha, **environment})
    print(json.dumps({"status": "access_preflight_passed", "scope": "synthetic fixtures",
                      "access_receipt_sha256": access_sha, "environment": environment}, sort_keys=True), flush=True)
    path = local_path(LEDGER)
    try:
        ledger = acquire(scope["approved_new_rainfall"], directory / "rainfall", path, freeze_sha,
                         CAP, build_opener(RejectRedirect))
    except BaseException as error:
        attempts = json.loads(path.read_bytes())["attempts"] if path.exists() else []
        print(json.dumps({"status": "acquisition_stopped", "reason": f"{type(error).__name__}: {error}",
                          "completed_objects": sum(a["status"] == "complete" for a in attempts),
                          "reserved_bytes": sum(a["reserved_bytes"] for a in attempts),
                          "observed_bytes": sum(a["observed_bytes"] for a in attempts),
                          "ledger": LEDGER if path.exists() else None}, indent=2), flush=True)
        raise
    attempts = ledger["attempts"]
    require(len(attempts) == 47 and sum(a["observed_bytes"] for a in attempts) == CAP,
            "The completed receipt differs from the 47-object approval.")
    return {"status": "rainfall_acquired", "ledger": LEDGER, "ledger_sha256": digest(LEDGER),
            "completed_objects": len(attempts), "reserved_bytes": CAP, "observed_bytes": CAP,
            "reused_rainfall_objects": 14, "reused_time_objects": 11, "access_receipt": access_path,
            "access_receipt_sha256": access_sha, "environment_receipt": environment_path,
            "protected_time_series_members_opened": 0, "model_fits": 0, "protected_inference_runs": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.freeze_sha256), indent=2))
