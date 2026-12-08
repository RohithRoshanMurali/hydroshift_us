"""Recover the approved 2000–2004 coordinate gap and preserve the baseline."""

import argparse
import base64
import json
import subprocess
import sys
from collections import Counter
from datetime import date
from math import isfinite
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import json_bytes, load_inputs
from colab_stage_03_multiyear_2000_2004 import (
    DATES, GAUGES, PAD, PARDIG_FIELDS, RAIN_FIELDS, STEM as BASELINE, build_table, csv_bytes, daymet_weather,
    extract_new, preflight, read_benchmarks, summarize, validate_coordinates,
)
from colab_stage_03_test_batch_2000 import (
    LAYOUT, STORE, assert_payload, charged_bytes, check_response, load_cached_inputs, receive_range,
    sha256, verified_prefix,
)
from src.data.multiyear_coverage import calendar_labels, minute
from src.data.pilot_processing import CADENCE_MINUTES, TOLERANCE_MM


ROOT = Path(__file__).resolve().parents[1]
STEM = "stage_03_gap_recovery_2000_2004"
KEY = "time/c/2"
CAP = 62_612
GENERATION = "1793775659876887"
MD5 = "8ou0vjGOxPLgICJZwMe6SQ=="
CRC32C = "V1xH9g=="
BASELINE_SHA256 = "35ba0db218f4c3c706a4db796aec0c5672532c5cf593217272bbb355bde65342"
GAP_FIRST, GAP_END = date(2002, 2, 15), date(2003, 9, 10)
GAP_DATES = calendar_labels(GAP_FIRST, GAP_END)
RECOVERY_WINDOW = (GAP_FIRST, GAP_END, minute(GAP_FIRST), minute(GAP_END) + PAD)
PAIR_FIELDS = ("common_rain_available", "eligible_within_block", "eligible_within_block_all_windows")
COMMON_HISTORY = ("common_utc_history_days", "common_all_windows_history_days")
URL = f"{STORE}/{KEY}"
LOCAL_PATH = f"zarr_chunks/{LAYOUT}/{KEY}"
SCOPE = {"key": KEY, "url": URL, "local_path": LOCAL_PATH, "generation": GENERATION,
         "size_bytes": CAP, "md5_base64": MD5, "crc32c_base64": CRC32C}


def approved_record(provider):
    matches = [item for item in provider["time_coordinate_objects"] if item["key"] == KEY]
    if len(matches) != 1 or any(matches[0][name] != value for name, value in SCOPE.items()):
        raise ValueError("Saved provider identity differs from the single approved coordinate object.")
    return matches[0]


def crc32c_table():
    table = []
    for byte in range(256):
        value = byte
        for _ in range(8):
            value = (value >> 1) ^ (0x82F63B78 if value & 1 else 0)
        table.append(value)
    return tuple(table)


_CRC32C_TABLE = crc32c_table()


def crc32c_base64(data):
    value = 0xFFFFFFFF
    for byte in data:
        value = (value >> 8) ^ _CRC32C_TABLE[(value ^ byte) & 0xFF]
    result = (value ^ 0xFFFFFFFF).to_bytes(4, "big")
    return base64.b64encode(result).decode("ascii")


def check_object(data, record):
    assert_payload(data, record)
    if crc32c_base64(data) != record["crc32c_base64"]:
        raise ValueError("Downloaded object differs from the provider CRC32C.")


def load_recovery_ledger(path):
    scope_sha = sha256(json_bytes(SCOPE))
    initial = {"authorization_sha256": scope_sha, "archive_body_cap_bytes": CAP, "attempts": [], "prefixes": {}}
    ledger = json.loads(path.read_bytes()) if path.is_file() else initial
    if ledger["authorization_sha256"] != scope_sha or ledger["archive_body_cap_bytes"] != CAP:
        raise ValueError("The ledger belongs to a different authorization.")
    prefix = 0
    attempts = ledger["attempts"]
    head = ledger.get("verified_provider_metadata", {})
    if attempts and (head.get("status_code"), head.get("url"), head.get("generation"), head.get("size_bytes")) != (
        200, URL, GENERATION, CAP
    ):
        raise ValueError("The reserved ranges lack the approved provider metadata check.")
    for index, entry in enumerate(attempts):
        length = entry["end"] - entry["start"] + 1
        if (entry["key"] != KEY or entry["start"] != prefix or not 0 < length <= CAP - prefix
                or not 0 <= entry["observed_bytes"] <= length
                or entry["status"] not in ("complete", "reserved", "stopped")):
            raise ValueError("Unexpected transfer bounds or object in the recovery ledger.")
        if entry["status"] == "complete":
            if entry["observed_bytes"] != length:
                raise ValueError("A committed range lacks its complete observed body.")
            prefix += length
        elif index != len(attempts) - 1:
            raise ValueError("An uncommitted reservation precedes another range.")
    if charged_bytes(ledger) > CAP or ledger["prefixes"].get(KEY, {}).get("bytes", 0) != prefix:
        raise ValueError("The transfer reservations and committed prefix disagree.")
    return ledger


def fetch_approved(raw, staging, record, report, session):
    if any(record[name] != value for name, value in SCOPE.items()):
        raise ValueError("Only the approved c/2 object can enter the transfer function.")
    staging.mkdir(parents=True, exist_ok=True)
    lock = staging / "active_transfer"
    try:
        lock.mkdir()
    except FileExistsError as error:
        raise RuntimeError("A transfer lock already exists. Review the ledger before resuming.") from error

    ledger_path = staging / "transfer_ledger.json"
    started = perf_counter()
    ledger = None
    try:
        ledger = load_recovery_ledger(ledger_path)
        initial_observed = sum(item["observed_bytes"] for item in ledger["attempts"])
        if "verified_provider_metadata" in ledger:
            report["verified_provider_metadata"] = ledger["verified_provider_metadata"]
        path = raw / LOCAL_PATH
        reused = path.is_file()
        if reused:
            data = path.read_bytes()
        else:
            part = staging / "time_2.part"
            data = verified_prefix(part, KEY, ledger)
            if charged_bytes(ledger) + CAP - len(data) > CAP:
                raise RuntimeError("The remaining hard byte budget cannot complete the verified suffix.")
            if len(data) < CAP:
                with session.head(URL, params={"generation": GENERATION}, headers={"Accept-Encoding": "identity"},
                                  allow_redirects=False, timeout=(10, 20)) as response:
                    check_response(response, record)
                    hashes = dict(item.strip().split("=", 1) for item in response.headers.get("x-goog-hash", "").split(",")
                                  if "=" in item)
                    if hashes.get("md5", MD5) != MD5 or hashes.get("crc32c", CRC32C) != CRC32C:
                        raise ValueError("Provider HEAD checksum differs from the approved object.")
                    metadata = {"status_code": response.status_code, "url": URL, "generation": GENERATION,
                                "size_bytes": CAP, "provider_hash_header": response.headers.get("x-goog-hash")}
                    ledger["verified_provider_metadata"] = report["verified_provider_metadata"] = metadata
                    write_report(ledger_path, ledger)
                while len(data) < CAP:
                    # A committed prefix and all reservations must fit with the entire remaining object.
                    # The shared range reader reserves each request before GET and never retries.
                    if charged_bytes(ledger) + CAP - len(data) > CAP:
                        raise RuntimeError("The remaining hard byte budget cannot complete the next range.")
                    data = receive_range(session, record, data, part, ledger, ledger_path)
        check_object(data, record)
        digest = sha256(data)
        if not reused:
            write_atomic(path, data)
            read_verified(path, digest)
        provenance = {**SCOPE, "sha256": digest, "archive_byte_cap": CAP,
                      "archive_bytes_observed_cumulative": sum(item["observed_bytes"] for item in ledger["attempts"]),
                      "archive_bytes_charged_cumulative": charged_bytes(ledger)}
        sidecar = path.with_name(path.name + ".provenance.json")
        if sidecar.is_file() and json.loads(sidecar.read_bytes()) != provenance:
            raise ValueError("Existing object provenance differs from the verified recovery scope.")
        if not sidecar.is_file():
            write_report(sidecar, provenance)
        report["verified_object"] = {**provenance, "cached_at_start": reused}
        return digest
    finally:
        if ledger is not None:
            observed = sum(item["observed_bytes"] for item in ledger["attempts"])
            charged = charged_bytes(ledger)
            report.update(archive_bytes_observed_this_run=observed - initial_observed,
                          archive_bytes_observed_cumulative=observed,
                          archive_bytes_charged_cumulative=charged,
                          archive_bytes_charged_but_unconfirmed=charged - observed,
                          range_attempts=ledger["attempts"])
        report["transfer_wall_seconds"] = round(perf_counter() - started, 3)
        lock.rmdir()


def load_baseline(paths, tables, source_manifest, plan, extraction):
    baseline = json.loads(read_verified(tables / f"{BASELINE}.json", BASELINE_SHA256))
    expected_csv = Path(paths["processed"]) / f"{BASELINE}.csv"
    if baseline["status"] != "passed_with_coverage_gaps" or baseline["coordinate_objects_missing"] != [KEY]:
        raise ValueError("The accepted baseline does not describe the approved coverage gap.")
    csv_digest = baseline["storage"]["outputs"][str(expected_csv)]["sha256"]
    csv_data = read_verified(ROOT / expected_csv, csv_digest)
    rain, benchmark_receipts = read_benchmarks(tables)
    if benchmark_receipts != baseline["reused_benchmarks"]:
        raise ValueError("Previously verified benchmark receipts changed.")
    digest = baseline["manifest_sha256"]
    directory = ROOT / baseline["storage"]["checkpoint_directory"]
    manifest = json.loads(read_verified(directory / "manifest.json", digest))
    if manifest["sources_sha256"] != sha256(json_bytes(source_manifest)):
        raise ValueError("Current source receipts differ from those used for the consolidation.")
    windows = [(date.fromisoformat(first), date.fromisoformat(end), start, stop)
               for first, end, start, stop in manifest["extraction_windows"]]
    reopened = {}
    shards = extract_new(None, None, plan, extraction, windows, directory, digest, reopened, resume_only=True)
    if reopened["payload_sha256"] != baseline["restart"]["payload_sha256"]:
        raise ValueError("Previously verified consolidation checkpoints changed.")
    for (_, gauge), payload in shards.items():
        for row in payload["rows"]:
            key = (gauge, date.fromisoformat(row["date_label"]))
            if key in rain:
                raise ValueError(f"Duplicate baseline rainfall row: {key}.")
            rain[key] = {**row, "pardig_provenance": "multiyear_cache_extraction"}
    return rain, csv_data, csv_digest, reopened["reused_shards"]


def overlay_recovery(baseline, recovered):
    """Fill missing rainfall fields and verify any overlapping variants."""
    merged = {**baseline}
    filled = Counter()
    overlap = Counter()
    maximum = 0.0
    for key, row in recovered.items():
        prior = baseline.get(key, {})
        replacement = {}
        for field in PARDIG_FIELDS:
            value, old = row[field], prior.get(field)
            if field in RAIN_FIELDS and value is not None and (not isfinite(value) or value < 0):
                raise ValueError(f"Invalid recovered rainfall depth: {key}, {field}.")
            if old is not None:
                difference = abs(old - value) if value is not None else float("inf")
                if difference > TOLERANCE_MM:
                    raise ValueError(f"Previously available value changed: {key}, {field}.")
                overlap[field] += 1
                maximum = max(maximum, difference)
            elif value is not None:
                filled[field] += 1
            replacement[field] = value if old is None else old
        if row["pardig_right_mm"] is not None and (
            row["pardig_valid_right_frames_of_96"] != 96 or row["pardig_minimum_valid_area_fraction"] != 1.0
        ):
            raise ValueError(f"UTC rainfall was published without full right-endpoint coverage: {key}.")
        if row["pardig_local_standard_mm"] is not None and row["local_minimum_valid_area_fraction"] != 1.0:
            raise ValueError(f"Shifted rainfall was published without full spatial coverage: {key}.")
        replacement["pardig_provenance"] = "coordinate_gap_recovery"
        merged[key] = replacement
    return merged, {"newly_available_fields": dict(filled), "prior_fields_rechecked_and_retained": dict(overlap),
                    "maximum_absolute_overlap_difference": maximum}


def compare_tables(before, after):
    field_changes = Counter()
    history_only = unchanged = weather_unchanged = 0
    for original, new in zip(before, after, strict=True):
        label = original["date_label"]
        gap = GAP_FIRST <= label < GAP_END
        fields = {field for field in original if original[field] != new[field]}
        permitted = set(COMMON_HISTORY if label >= GAP_FIRST else ())
        if gap:
            permitted.update((*PARDIG_FIELDS, *PAIR_FIELDS, "pardig_provenance"))
        if fields - permitted or any(new[name] < original[name] for name in COMMON_HISTORY):
            raise ValueError(f"Unexpected change outside the recovered fields: {original['gauge_id']} {label}.")
        field_changes.update(fields)
        unchanged += not fields
        history_only += bool(fields) and fields <= set(COMMON_HISTORY)
        weather_unchanged += not gap
    return {"unchanged_complete_rows": unchanged, "unchanged_source_and_target_rows_outside_gap": weather_unchanged,
            "rows_changed_only_by_derived_history": history_only, "fields_changed": dict(field_changes)}


def full_candidate_inventory(raw, provider, refreshed):
    keys = refreshed["required_coordinate_keys"]
    known = {item["key"]: item["sha256"] for item in refreshed["verified_cached_coordinate_objects"]}
    if keys != [f"time/c/{i}" for i in range(4)] or set(known) != set(keys):
        raise ValueError("Recovery must close exactly the approved four-object coordinate scope.")
    items = []
    for record in provider["time_coordinate_objects"]:
        path = raw / record["local_path"]
        if path.is_file():
            data = path.read_bytes()
            check_object(data, record)
            digest = sha256(data)
            if digest != known.get(record["key"], record.get("sha256", digest)):
                raise ValueError(f"Cached object differs from its verified receipt: {record['key']}.")
            items.append({**record, "cache_status": "cached_verified", "sha256": digest})
        else:
            items.append({**record, "cache_status": "missing_locally"})
    missing = [item for item in items if item["cache_status"] == "missing_locally"]
    first = date.fromisoformat(provider["candidate_label_start"])
    end = date.fromisoformat(provider["candidate_label_end_inclusive"])
    days = (end - first).days + 1
    return {
        "operation": "stage_03_full_candidate_extraction_inventory", "schema_version": 1, "gauges": GAUGES,
        "first_label": first.isoformat(), "last_label_inclusive": end.isoformat(),
        "padded_last_utc_inclusive": provider["candidate_padded_end_utc_inclusive"],
        "theoretical_basin_days": days * len(GAUGES),
        "theoretical_within_period_successor_pairs": (days - 1) * len(GAUGES),
        "rainfall_tiles": refreshed["rainfall_tiles_to_reuse"], "additional_rainfall_tiles_required": 0,
        "camels_source_receipts": refreshed["verified_camels_source_receipts"],
        "coordinate_objects": items, "missing_coordinate_objects": missing,
        "missing_coordinate_provider_bytes": sum(item["size_bytes"] for item in missing),
        "provider_size_evidence": refreshed["provider_size_evidence"],
        "additional_archive_bytes_authorized": 0,
    }


def reopened_recovery(paths, digest, plan, extraction):
    directory = ROOT / paths["interim"] / STEM / digest
    manifest = json.loads(read_verified(directory / "manifest.json", digest))
    if manifest["operation"] != STEM or manifest["extraction_window"] != [str(GAP_FIRST), str(GAP_END), *RECOVERY_WINDOW[2:]]:
        raise ValueError("Restart manifest differs from the approved gap scope.")
    report = {}
    extract_new(None, None, plan, extraction, [RECOVERY_WINDOW], directory, digest, report, resume_only=True)
    return report


def run(paths, report):
    import requests
    from colab_pardig_sample import decode_chunk

    raw, tables, provider, inventory, sources, plan, extraction, _ = preflight(paths)
    if {item["key"] for item in inventory["missing_coordinate_objects"]} - {KEY}:
        raise ValueError("A required cached coordinate object outside the approval is missing.")
    record = approved_record(provider)
    rain, baseline_csv, csv_digest, reused = load_baseline(paths, tables, sources, plan, extraction)
    _, _, _, camels = load_cached_inputs(paths, provider, report)
    weather = {receipt["gauge_id"]: daymet_weather(ROOT / paths["camels_raw"], receipt, set(DATES))
               for receipt in sources["camels_sources"] if receipt["kind"] == "daymet"}
    original = build_table(rain, camels, weather)
    if csv_bytes(original) != baseline_csv:
        raise ValueError("Current inputs do not reproduce the verified baseline CSV.")
    expected_keys = {(gauge, label) for gauge in GAUGES for label in GAP_DATES}
    missing_keys = {(row["gauge_id"], row["date_label"]) for row in original if any(row[field] is None for field in RAIN_FIELDS)}
    if missing_keys != expected_keys:
        raise ValueError("Baseline missing rainfall dates differ from the approved recovery scope.")
    report["baseline"] = {"report_sha256": BASELINE_SHA256, "daily_csv_sha256": csv_digest,
                          "consolidation_checkpoints_reused": reused, "affected_basin_days": len(expected_keys)}

    staging = ROOT / paths["interim"] / STEM / "transfer"
    report["transfer"] = {"archive_body_cap_bytes": CAP,
                          "ledger_path": str((staging / "transfer_ledger.json").relative_to(ROOT))}
    with requests.Session() as session:
        session.trust_env = False
        session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
        object_digest = fetch_approved(raw, staging, record, report["transfer"], session)

    _, _, _, recovered_inventory, _, _, _, metadata = preflight(paths)
    report["coordinate_validation"] = validate_coordinates(raw, recovered_inventory, metadata, decode_chunk)
    seams = report["coordinate_validation"]["chunk_boundaries"]
    if len(seams) != 3 or any(item["status"] != "verified" or item["interval_minutes"] != CADENCE_MINUTES for item in seams):
        raise ValueError("The recovered coordinate grid does not connect the adjacent chunks.")
    manifest = {"operation": STEM, "baseline_report_sha256": BASELINE_SHA256, "baseline_csv_sha256": csv_digest,
                "gauges": GAUGES, "coordinate_sha256": {item["key"]: item["sha256"]
                                                       for item in recovered_inventory["verified_cached_coordinate_objects"]},
                "recovered_object_sha256": object_digest, "archive_byte_cap": CAP,
                "extraction_window": [str(GAP_FIRST), str(GAP_END), *RECOVERY_WINDOW[2:]],
                "sources_sha256": sha256(json_bytes(sources)),
                "processing_code_sha256": {name: sha256((ROOT / name).read_bytes()) for name in (
                    f"notebooks/{Path(__file__).name}", "notebooks/colab_stage_03_multiyear_2000_2004.py",
                    "notebooks/colab_stage_03_test_batch_2000.py", "notebooks/colab_stage_03_pilot_raw_audit.py",
                    "src/data/multiyear_coverage.py", "src/data/pilot_processing.py",
                )}}
    manifest_data = json_bytes(manifest)
    digest = sha256(manifest_data)
    directory = ROOT / paths["interim"] / STEM / digest
    write_atomic(directory / "manifest.json", manifest_data)
    report["manifest_sha256"] = digest
    report["extraction"] = {}
    recovery = extract_new(raw, tables, plan, extraction, [RECOVERY_WINDOW], directory, digest, report["extraction"])
    process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--verify-restart", digest],
                             capture_output=True, text=True)
    if process.returncode:
        report["restart_failure"] = {"returncode": process.returncode, "stderr": process.stderr}
        raise RuntimeError("The recovery checkpoint restart verification failed.")
    report["restart"] = json.loads(process.stdout)
    if (report["extraction"]["payload_sha256"] != report["restart"]["payload_sha256"]
            or report["restart"]["reused_shards"] != len(GAUGES)):
        raise ValueError("Recovery checkpoint contents changed during restart.")
    report["restart"]["status"] = "passed"
    added = {(gauge, date.fromisoformat(row["date_label"])): row
             for (_, gauge), payload in recovery.items() for row in payload["rows"]}
    if added.keys() != expected_keys:
        raise ValueError("Recovery output keys differ from the approved gap.")
    merged, report["recovered_fields"] = overlay_recovery(rain, added)
    rows = build_table(merged, camels, weather)
    report["preservation"] = compare_tables(original, rows)
    report.update(summarize(rows, recovered_inventory))
    full_inventory = full_candidate_inventory(raw, provider, recovered_inventory)
    report["candidate_period"] = {"missing_coordinate_keys": [item["key"] for item in full_inventory["missing_coordinate_objects"]],
                                  "missing_coordinate_provider_bytes": full_inventory["missing_coordinate_provider_bytes"],
                                  "additional_rainfall_tiles_required": 0}

    table = ROOT / paths["processed"] / f"{BASELINE}_recovered.csv"
    inventory_path = tables / f"{STEM}_inventory_1999_2014.json"
    annual_path = tables / f"{STEM}_annual_coverage.csv"
    annual_rows = [{"year": year, "basin_days": info["basin_days"], "common_rain_basin_days": info["common_rain_basin_days"],
                    **info["depths_available_basin_days"], "eligible_within_block_pairs": info["eligible_within_block_pairs"],
                    "eligible_within_block_pairs_all_windows": info["eligible_within_block_pairs_all_windows"]}
                   for year, info in report["annual"].items()]
    report["storage"] = {"checkpoint_directory": str(directory.relative_to(ROOT)),
                         "manifest_bytes": len(manifest_data), "checkpoint_bytes": report["restart"]["checkpoint_bytes"],
                         "outputs": {}}
    for path, data in ((table, csv_bytes(rows)), (annual_path, csv_bytes(annual_rows)),
                       (inventory_path, (json.dumps(full_inventory, indent=2, allow_nan=False) + "\n").encode())):
        write_atomic(path, data)
        read_verified(path, sha256(data))
        report["storage"]["outputs"][str(path.relative_to(ROOT))] = {"bytes": len(data), "sha256": sha256(data)}
    read_verified(ROOT / paths["processed"] / f"{BASELINE}.csv", csv_digest)
    coverage = report["coverage"]
    report["status"] = ("passed" if coverage["eligible_within_block_pairs_all_windows"] ==
                        report["calendar"]["expected_within_block_pairs"] else "passed_with_source_gaps")


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-restart", help=argparse.SUPPRESS)
    args = parser.parse_args()
    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    paths, forecast = config["paths"], config["forecast"]
    if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
            or forecast["lead_days"] != 1 or forecast["last_weather_day_relative_to_issue"] != 0
            or forecast["issue_time_verified"]):
        raise ValueError("Recovery requires the approved retrospective nominal alignment.")
    if args.verify_restart:
        _, plan, extraction, _, _ = load_inputs(paths)
        print(json.dumps(reopened_recovery(paths, args.verify_restart, plan, extraction)))
        return
    report = {"operation": STEM, "schema_version": 1, "status": "running", "archive_byte_cap": CAP,
              "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
              "study_frame": "Retrospective nominal calendar labels. Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved."}
    started = perf_counter()
    try:
        run(paths, report)
    except Exception as error:
        report.update(status="stopped", issue={"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        report["peak_rss_bytes"] = process_peak_rss_bytes()
        report["archive_download_bytes"] = report.get("transfer", {}).get("archive_bytes_observed_this_run", 0)
        name = f"{STEM}_failure.json" if report["status"] == "stopped" else f"{STEM}.json"
        output = ROOT / paths["outputs"] / "tables" / name
        write_report(output, report)
        print("Saved", output, flush=True)
    summary = {key: report[key] for key in ("status", "calendar", "coverage", "recovered_fields", "preservation",
                                          "transfer", "candidate_period", "wall_seconds", "peak_rss_bytes")}
    summary["coordinate_boundaries"] = report["coordinate_validation"]["chunk_boundaries"]
    summary["checkpoint_shards_reopened"] = report["restart"]["reused_shards"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
