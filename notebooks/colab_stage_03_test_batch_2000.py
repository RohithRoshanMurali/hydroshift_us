"""Run the approved July 2000 PARDIG-LR coordinate transfer and development QC."""

import base64
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter

from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_benchmark_2004 import cadence_diagnostics, load_inputs
from colab_stage_03_pilot_raw_audit import cached_pardig
from colab_stage_03_window_sensitivity import STANDARD_UTC_OFFSETS_H
from src.data.pilot_processing import (
    CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE, ORIGIN_UTC, discharge_depth, inspect_days,
    integrate_window, merge_basin, verify_cell_weights, weighted_basin_rate,
)


ROOT = Path(__file__).resolve().parents[1]
STEM = "stage_03_test_batch_2000"
LAYOUT = "zarr_rechunked_as_timeseries"
STORE = f"https://storage.googleapis.com/pardig_1/LR/{LAYOUT}/1999_to_2023/predictions.zarr"
FIRST = date(2000, 7, 23)
DAYS = 3
CAP = 129_335
RANGE_BYTES = 16_384
APPROVED = {
    "time/c/0": (66_724, "1793775659859554", "FlbFuoykfI5mT6QilFFl/g=="),
    "time/c/1": (62_611, "1793775659896701", "AVJS8PiXIH6EsllWKGjXVg=="),
}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def assert_payload(data, record):
    digest = base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode("ascii")
    if len(data) != record["size_bytes"] or digest != record["md5_base64"]:
        raise ValueError(f"Object size or provider MD5 mismatch for {record['key']}.")


def load_ledger(path, manifest_sha):
    if path.is_file():
        ledger = json.loads(path.read_bytes())
    else:
        ledger = {"inventory_sha256": manifest_sha, "archive_body_cap_bytes": CAP, "attempts": [], "prefixes": {}}
    if ledger["inventory_sha256"] != manifest_sha or ledger["archive_body_cap_bytes"] != CAP:
        raise ValueError("Existing transfer ledger belongs to a different scope. Stop for review.")
    for entry in ledger["attempts"]:
        key = entry["key"]
        if (key not in APPROVED or not 0 <= entry["start"] <= entry["end"] < APPROVED[key][0]
                or not 0 <= entry["observed_bytes"] <= entry["end"] - entry["start"] + 1):
            raise ValueError("Existing ledger has invalid transfer bounds.")
    if charged_bytes(ledger) > CAP:
        raise ValueError("Existing transfer ledger exceeds the approved byte cap.")
    return ledger


def charged_bytes(ledger):
    # The full reservation is charged even if an interrupted response left unmeasured bytes.
    return sum(entry["end"] - entry["start"] + 1 for entry in ledger["attempts"])


def verified_prefix(path, key, ledger):
    data = path.read_bytes() if path.is_file() else b""
    receipt = ledger["prefixes"].get(key, {"bytes": 0, "sha256": sha256(b"")})
    if len(data) != receipt["bytes"] or sha256(data) != receipt["sha256"]:
        raise ValueError(f"Staged bytes for {key} differ from the last committed prefix. Stop for review.")
    return data


def check_response(response, record, *, start=None, end=None):
    size = record["size_bytes"]
    headers = response.headers
    if headers.get("x-goog-generation") != record["generation"]:
        raise ValueError(f"Provider generation mismatch for {record['key']}.")
    if headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError(f"Unexpected content encoding for {record['key']}.")
    expected_length = size if start is None else end - start + 1
    if headers.get("Content-Length") != str(expected_length):
        raise ValueError(f"Unexpected Content-Length for {record['key']}.")
    if start is None:
        if response.status_code != 200:
            raise ValueError(f"Unexpected HEAD status {response.status_code} for {record['key']}.")
    elif response.status_code != 206 or headers.get("Content-Range") != f"bytes {start}-{end}/{size}":
        raise ValueError(f"Unexpected range response for {record['key']}.")


def receive_range(session, record, prefix, part_path, ledger, ledger_path):
    start = len(prefix)
    size = min(RANGE_BYTES, record["size_bytes"] - start)
    if size <= 0 or charged_bytes(ledger) + size > CAP:
        raise RuntimeError("Remaining archive byte budget is insufficient for the next bounded range.")
    end = start + size - 1
    attempt = {"key": record["key"], "start": start, "end": end, "observed_bytes": 0, "status": "reserved"}
    ledger["attempts"].append(attempt)
    write_report(ledger_path, ledger)
    body = bytearray()
    try:
        with session.get(record["url"], params={"generation": record["generation"]},
                         headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"},
                         stream=True, allow_redirects=False, timeout=(10, 45)) as response:
            check_response(response, record, start=start, end=end)
            while len(body) < size:
                chunk = response.raw.read(min(4096, size - len(body)), decode_content=False)
                if not chunk:
                    raise IOError(f"Incomplete body for {record['key']} after {len(body)} range bytes.")
                body.extend(chunk)
                attempt["observed_bytes"] = len(body)
        combined = prefix + body
        write_atomic(part_path, combined)
        ledger["prefixes"][record["key"]] = {"bytes": len(combined), "sha256": sha256(combined)}
        attempt["status"] = "complete"
        return combined
    except BaseException as error:
        attempt["status"] = "stopped"
        attempt["issue"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        write_report(ledger_path, ledger)


def fetch_coordinates(raw, staging, objects, manifest_sha, report):
    import requests

    ledger_path = staging / "transfer_ledger.json"
    ledger = load_ledger(ledger_path, manifest_sha)
    report["transfer_ledger_path"] = str(ledger_path.relative_to(ROOT))
    report["coordinates_objects"] = []
    initially_observed = sum(item["observed_bytes"] for item in ledger["attempts"])
    try:
        work = []
        for record in objects:
            key = record["key"]
            path = raw / record["local_path"]
            if path.is_file():
                data = path.read_bytes()
                assert_payload(data, record)
                report["coordinates_objects"].append({"key": key, "reused": True, "archive_bytes_this_run": 0,
                                                       "generation": record["generation"], "sha256": sha256(data)})
                continue
            part = staging / f"time_{key.rsplit('/', 1)[1]}.part"
            prefix = verified_prefix(part, key, ledger)
            if len(prefix) > record["size_bytes"]:
                raise ValueError(f"Staged prefix exceeds the provider size for {key}.")
            work.append((record, path, part, prefix))
        if charged_bytes(ledger) + sum(item[0]["size_bytes"] - len(item[3]) for item in work) > CAP:
            raise RuntimeError("Remaining archive budget does not cover the verified missing suffixes. Stop for review.")
        with requests.Session() as session:
            session.trust_env = False
            session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
            # Check both outstanding objects before requesting any archive bytes.
            for record, _, _, prefix in work:
                if len(prefix) < record["size_bytes"]:
                    with session.head(record["url"], params={"generation": record["generation"]},
                                      headers={"Accept-Encoding": "identity"}, allow_redirects=False,
                                      timeout=(10, 20)) as response:
                        check_response(response, record)
            for record, path, part, prefix in work:
                prior_length = len(prefix)
                while len(prefix) < record["size_bytes"]:
                    prefix = receive_range(session, record, prefix, part, ledger, ledger_path)
                assert_payload(prefix, record)
                checksum = sha256(prefix)
                write_atomic(path, prefix)
                if sha256(path.read_bytes()) != checksum:
                    raise ValueError(f"Published cache bytes differ for {record['key']}.")
                write_report(path.with_name(path.name + ".provenance.json"), {
                    "url": record["url"], "generation": record["generation"], "size_bytes": len(prefix),
                    "md5_base64": record["md5_base64"], "sha256": checksum, "inventory_sha256": manifest_sha,
                })
                report["coordinates_objects"].append({"key": record["key"], "reused": False,
                                                       "archive_bytes_this_run": len(prefix) - prior_length,
                                                       "generation": record["generation"], "sha256": checksum})
    finally:
        observed = sum(item["observed_bytes"] for item in ledger["attempts"])
        report["archive_bytes_observed_this_run"] = observed - initially_observed
        report["archive_bytes_observed_cumulative"] = observed
        report["archive_bytes_charged_cumulative"] = charged_bytes(ledger)
        report["archive_bytes_charged_but_unconfirmed"] = charged_bytes(ledger) - observed
        report["range_attempts"] = ledger["attempts"]


def approved_inventory(path):
    data = path.read_bytes()
    inventory = json.loads(data)
    batch = inventory["proposed_batch"]
    required = range((FIRST - ORIGIN_DATE).days * MINUTES_PER_DAY,
                     (FIRST - ORIGIN_DATE).days * MINUTES_PER_DAY + DAYS * MINUTES_PER_DAY + 8 * 60 + CADENCE_MINUTES,
                     CADENCE_MINUTES)
    if (batch["gauges"] != sorted(PILOT_GAUGES)
            or batch["first_predictor_date"] != FIRST.isoformat()
            or batch["last_predictor_date_inclusive"] != (FIRST + timedelta(days=DAYS - 1)).isoformat()
            or batch["required_frames"] != len(required)
            or batch["required_frame_first_utc"] != (ORIGIN_UTC + timedelta(minutes=required[0])).isoformat()
            or batch["required_frame_last_utc_inclusive"] != (ORIGIN_UTC + timedelta(minutes=required[-1])).isoformat()
            or batch["maximum_archive_body_bytes_requested_including_retransmissions"] != CAP):
        raise ValueError("Inventory scope differs from the approved gauges, dates or byte cap.")
    if [record["key"] for record in batch["archive_files"]] != list(APPROVED):
        raise ValueError("Inventory does not list precisely the two approved coordinate objects.")
    for record in batch["archive_files"]:
        key = record["key"]
        if ((record["size_bytes"], record["generation"], record["md5_base64"]) != APPROVED[key]
                or record["url"] != f"{STORE}/{key}" or record["local_path"] != f"zarr_chunks/{LAYOUT}/{key}"):
            raise ValueError(f"Inventory identity differs from the approval for {key}.")
    return inventory, sha256(data), required


def load_cached_inputs(paths, inventory, report):
    from colab_camels_pilot_audit import verified_series
    from colab_stage_02_pilot_compare import indexed_camels

    manifest, plan, extraction, receipts, _ = load_inputs(paths)
    raw = ROOT / paths["pardig_raw"]
    inventory_hashes = inventory["source_hashes"]
    for field, relative in (("time_zarr_metadata", "zarr_metadata/zarr/time/zarr.json"),
                            ("rainfall_zarr_metadata", f"zarr_metadata/{LAYOUT}/precipitation/zarr.json")):
        read_verified(raw / relative, inventory_hashes[field])
    plan_path = str(Path(paths["outputs"], "tables", "stage_02_pardig_pilot_plan.json"))
    if inventory_hashes[plan_path] != manifest["source_reports_sha256"]["pardig_pilot_plan"]:
        raise ValueError("The cached footprint plan differs from the approved inventory.")
    inventory_tiles = {tile["local_path"]: tile["sha256"] for tile in inventory["rainfall_tiles"]}
    if inventory_tiles != {tile["local_path"]: tile["sha256"] for tile in manifest["tiles"]} or len(inventory_tiles) != 14:
        raise ValueError("The required rainfall cache differs from the approved inventory.")
    report["verified_cached_rainfall_tiles_before_transfer"] = 0
    for relative, digest in inventory_tiles.items():
        read_verified(raw / relative, digest)
        report["verified_cached_rainfall_tiles_before_transfer"] += 1
    report["verified_cached_camels_files_before_transfer"] = 0
    camels = {}
    for basin in plan["basins"]:
        gauge = basin["gauge_id"]
        files = {}
        for kind in ("daymet", "discharge"):
            member, size = basin["source_members"][kind]
            text, receipt = verified_series(ROOT / paths["camels_raw"], member, size, None)
            if receipt["sha256"] != receipts[gauge, kind]["sha256"]:
                raise ValueError(f"Cached CAMELS source differs from the saved receipt for {gauge} {kind}.")
            files[kind] = text
            report["verified_cached_camels_files_before_transfer"] += 1
        camels[gauge] = indexed_camels(files["daymet"], files["discharge"], gauge)
    return raw, plan, extraction, camels


def coordinate_window(raw, objects, required, chunk_shape, decode_chunk, report):
    time_meta = json.loads((raw / "zarr_metadata/zarr/time/zarr.json").read_bytes())
    size, = chunk_shape(time_meta)
    if (size != 54_786 or time_meta["data_type"] != "int64"
            or time_meta["attributes"]["units"] != "minutes since 1999-01-01 00:00:00"
            or time_meta["attributes"]["calendar"] != "proleptic_gregorian"):
        raise ValueError("Unexpected source time units, calendar or chunk shape.")
    combined = []
    report["timestamp_chunks"] = []
    for index, record in enumerate(objects):
        data = (raw / record["local_path"]).read_bytes()
        assert_payload(data, record)
        decoded = decode_chunk(data, time_meta).tolist()
        expected = range(index * size * CADENCE_MINUTES, (index + 1) * size * CADENCE_MINUTES, CADENCE_MINUTES)
        diagnostic = {"key": record["key"], **cadence_diagnostics(decoded, expected)}
        diagnostic["matches_expected_grid"] = decoded == list(expected)
        report["timestamp_chunks"].append(diagnostic)
        combined.extend(decoded)
    first = required[0] // CADENCE_MINUTES
    last = required[-1] // CADENCE_MINUTES + 1
    selected = combined[first:last]
    report["batch_timestamp_diagnostics"] = cadence_diagnostics(selected, required)
    difference = combined[size] - combined[size - 1]
    report["chunk_boundary"] = {
        "last_c0_utc": (ORIGIN_UTC + timedelta(minutes=combined[size - 1])).isoformat(),
        "first_c1_utc": (ORIGIN_UTC + timedelta(minutes=combined[size])).isoformat(),
        "interval_minutes": difference,
    }
    if difference != CADENCE_MINUTES or selected != list(required) or any(
        not item["matches_expected_grid"] for item in report["timestamp_chunks"]
    ):
        raise ValueError("Decoded timestamp order or coverage differs from the approved grid. See timestamp diagnostics.")
    return [(FIRST, selected, slice(first, last))]


def assess_basin(basin, camels, minutes, cell_series, *, first_day=FIRST, days=DAYS):
    gauge = basin["gauge_id"]
    area, daymet, discharge = camels
    coverage = verify_cell_weights(basin)
    indices = [(cell["latitude_index"], cell["longitude_index"]) for cell in basin["cell_weights"]]
    weights = [cell["weight"] for cell in basin["cell_weights"]]
    members = [cell_series[key][0] for key in indices]
    frames_per_day = MINUTES_PER_DAY // CADENCE_MINUTES
    utc_frame_count = frames_per_day * days + 1
    inspected = inspect_days(first_day, minutes[:utc_frame_count], [rates[:utc_frame_count] for rates in members],
                             weights, window_days=days)
    rows = merge_basin(gauge, [{"start_date_utc": first_day.isoformat(), "days": inspected["days"]}], daymet, discharge, area,
                       window_starts=(first_day,), window_days=days)
    rates, valid_area = zip(*(weighted_basin_rate(values, weights) for values in zip(*members, strict=True)), strict=True)
    for index, row in enumerate(rows):
        label = date.fromisoformat(row["date_label"])
        next_label = label + timedelta(days=1)
        target_flow, target_flag = discharge.get(next_label, (None, None))
        shifted_start = minutes[index * frames_per_day] - STANDARD_UTC_OFFSETS_H[gauge] * 60
        shifted_depth, shifted_area = integrate_window(minutes, rates, valid_area, shifted_start)
        rain_pair = row["daymet_precip_mm"] is not None and row["pardig_right_mm"] is not None
        row.update({
            "target_date_label": next_label.isoformat(), "target_discharge_present": next_label in discharge,
            "target_discharge_ft3_s": target_flow, "target_discharge_qc": target_flag,
            "target_flow_depth_mm_day": None if target_flow is None else discharge_depth(target_flow, area),
            "pardig_local_standard_mm": shifted_depth, "local_minimum_valid_area_fraction": shifted_area,
            "local_start_utc": (ORIGIN_UTC + timedelta(minutes=shifted_start)).isoformat(),
            "local_end_utc": (ORIGIN_UTC + timedelta(minutes=shifted_start + MINUTES_PER_DAY)).isoformat(),
            "eligible_common_next_day_pair": rain_pair and target_flow is not None,
            "eligible_with_local_standard": rain_pair and target_flow is not None and shifted_depth is not None,
        })
    counts = {"expected_basin_days": days, "actual_basin_days": len(rows), "utc_complete_right_endpoint_days": 0,
              "daymet_available_days": 0, "target_discharge_available_days": 0, "common_next_day_pairs": 0,
              "shifted_complete_days": 0, "common_pairs_with_shift": 0}
    for row in rows:
        counts["utc_complete_right_endpoint_days"] += row["pardig_right_mm"] is not None
        counts["daymet_available_days"] += row["daymet_precip_mm"] is not None
        counts["target_discharge_available_days"] += row["target_discharge_ft3_s"] is not None
        counts["common_next_day_pairs"] += row["eligible_common_next_day_pair"]
        counts["shifted_complete_days"] += row["pardig_local_standard_mm"] is not None
        counts["common_pairs_with_shift"] += row["eligible_with_local_standard"]
    return {"gauge_id": gauge, "counts": counts, "native_cells": len(indices), "polygon_coverage": coverage,
            "source_rate_diagnostics_utc": inspected["rate_limits"], "rows": rows}


def run_batch(paths, report):
    tables = ROOT / paths["outputs"] / "tables"
    inventory, manifest_sha, required = approved_inventory(tables / "stage_03_tile_inventory.json")
    report["inventory_sha256"] = manifest_sha
    report["expected_basin_days"] = DAYS * len(PILOT_GAUGES)
    raw, plan, extraction, camels = load_cached_inputs(paths, inventory, report)
    objects = inventory["proposed_batch"]["archive_files"]
    staging = ROOT / paths["interim"] / STEM
    staging.mkdir(parents=True, exist_ok=True)
    lock = staging / "active_transfer.lock"
    lock.mkdir()
    try:
        before_transfer = perf_counter()
        try:
            fetch_coordinates(raw, staging, objects, manifest_sha, report)
        finally:
            report["transfer_wall_seconds"] = round(perf_counter() - before_transfer, 3)

        def window_loader(raw_path, store, layout, _, chunk_shape, decode_chunk):
            if (store, layout) != (STORE, LAYOUT):
                raise ValueError("Rainfall format differs from the approved layout.")
            return coordinate_window(raw_path, objects, required, chunk_shape, decode_chunk, report)

        before_qc = perf_counter()
        (window,), series = cached_pardig(raw, tables, plan, extraction, report, window_loader=window_loader)
        _, minutes, _ = window
        reports = [assess_basin(basin, camels[basin["gauge_id"]], minutes, series) for basin in plan["basins"]]
        report["gauges"] = reports
        report["counts"] = {field: sum(gauge["counts"][field] for gauge in reports) for field in reports[0]["counts"]}
        rows = [row for gauge in reports for row in gauge["rows"]]
        if len({(row["gauge_id"], row["date_label"]) for row in rows}) != len(rows) or len(rows) != report["expected_basin_days"]:
            raise ValueError("Batch daily keys are duplicated or differ from expected scope.")
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        data = buffer.getvalue().encode()
        csv_path = ROOT / paths["processed"] / f"{STEM}.csv"
        write_atomic(csv_path, data)
        read_verified(csv_path, sha256(data))
        report["daily_csv"] = {"path": str(csv_path.relative_to(ROOT)), "bytes": len(data), "sha256": sha256(data)}
        report["rainfall_tiles_reused"] = len(report["tiles"])
        report["rainfall_tiles_downloaded"] = 0
        report["qc_wall_seconds"] = round(perf_counter() - before_qc, 3)
        report["status"] = ("passed" if report["counts"]["common_pairs_with_shift"] == report["expected_basin_days"]
                            else "passed_with_coverage_gaps")
    finally:
        lock.rmdir()


def main():
    import yaml

    config = yaml.safe_load((ROOT / "configs/project.yaml").read_text())
    forecast, paths = config["forecast"], config["paths"]
    report = {
        "operation": STEM, "schema_version": 1, "status": "running", "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
        "archive_body_cap_bytes": CAP, "archive_bytes_observed_this_run": 0, "tiles": [],
        "study_frame": "Retrospective nominal calendar labels with a one-day lead. Historical observation windows and reconstruction dependencies remain unresolved.",
    }
    started = perf_counter()
    try:
        if (forecast["mode"] != "retrospective" or forecast["time_basis"] != "nominal_calendar_labels"
                or forecast["lead_days"] != 1 or forecast["issue_time_verified"]):
            raise ValueError("The test batch is approved for retrospective nominal one-day joins.")
        run_batch(paths, report)
    except BaseException as error:
        report["status"] = "stopped"
        report["issue"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["wall_seconds"] = round(perf_counter() - started, 3)
        report["process_peak_rss_bytes"] = process_peak_rss_bytes()
        tables = ROOT / paths["outputs"] / "tables"
        output = tables / (f"{STEM}_failure.json" if report["status"] == "stopped" else f"{STEM}.json")
        write_report(output, report)
        print("Saved", output)
    fields = ("status", "counts", "chunk_boundary", "archive_bytes_observed_this_run", "archive_bytes_observed_cumulative",
              "archive_bytes_charged_cumulative", "rainfall_tiles_reused", "transfer_wall_seconds", "qc_wall_seconds", "wall_seconds")
    print(json.dumps({**{field: report[field] for field in fields},
                      "next_day_pairs_by_gauge": {gauge["gauge_id"]: gauge["counts"]["common_next_day_pairs"]
                                                  for gauge in report["gauges"]}}, indent=2))


if __name__ == "__main__":
    main()
