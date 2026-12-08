"""Recover the CAMELS v1.2 ZIP directory and prepare a metadata-only trial plan."""

import csv
import io
import json
import zipfile
from collections import Counter
from pathlib import Path
from time import perf_counter

from camels_zip_recovery import (
    ARCHIVE_URL, CAP, CONTENT_RANGE, FILE, KNOWN_READMES, RECORD, download_tail, index_pairs,
    parse_directory, planned_range, source_identity, verify_prior_entries,
)
from catchment_screen_metadata import camels_pair
from colab_pardig_pilot_extract import PILOT_GAUGES, process_peak_rss_bytes, write_atomic, write_report
from colab_stage_03_alignment_check import read_verified
from colab_stage_03_test_batch_2000 import sha256


STEM = "stage_03_camels_index"
SCREEN = "outputs/tables/stage_03_catchment_screen"
SCREEN_SHA = "30daa38e3d21745da3f72733c74c2f637e22f0ed4b5e081e212b4747625d10e8"
BASELINE_INVENTORY = "outputs/tables/stage_03_full_period_1999_2014_coordinate_inventory.json"
BASELINE_INVENTORY_SHA = "091c456a6c4cb469f59b0f7ed36a7d68294da86e4a7feedba4efd5a6ed3eb53d"
STAGE_02_INDEX_RECEIPT = "outputs/tables/stage_02_camels_pilot_audit.json"
STAGE_02_INDEX_RECEIPT_SHA = "c963bdeef7982afe3188e26099d841ebd973a4056ca90ed53968aeea7466d699"
TRIAL_GAUGES = ("11528700", "08271000", "11180500", "03237280", "11473900")
TRIAL_RAIN_BYTES = 46_472_968
DIRECTORY = "camels_v1p2_zip_directory.bin"
PROVENANCE = "camels_v1p2_zip_directory.provenance.json"
INDEX = "camels_v1p2_zip_index.json"
LEDGER = "transfer_ledger.json"


def approved_inputs(project):
    screen = json.loads(read_verified(project / f"{SCREEN}.json", SCREEN_SHA))

    def screen_file(suffix):
        path = f"{SCREEN}_{suffix}"
        return read_verified(project / path, screen["outputs"][path])

    development = json.loads(screen_file("development_manifest.json"))["proposed"]
    protected = json.loads(screen_file("protected_groups.json"))["groups"]
    proposed = {item["gauge_id"] for item in development}
    additions = sorted(proposed - PILOT_GAUGES)
    if (len(development) != 30 or len(additions) != 25 or not PILOT_GAUGES <= proposed
            or {item["group_id"] for item in development}.intersection(protected)):
        raise ValueError("The approved development or protected group manifest changed.")
    trial = json.loads(screen_file("trial_proposal.json"))
    rain = trial["rainfall_objects"]
    if (tuple(trial["gauges"]) != TRIAL_GAUGES or not set(TRIAL_GAUGES) <= set(additions)
            or (trial["first_predictor_label"], trial["last_predictor_label"]) != ("2004-01-01", "2004-12-31")
            or len(rain) != 11 or len({item["key"] for item in rain}) != 11
            or any(item["status"] != "verified_metadata" or not item["provider_generation"]
                   or item["compressed_bytes"] <= 0 for item in rain)
            or sum(item["compressed_bytes"] for item in rain) != TRIAL_RAIN_BYTES
            or screen["time_cache"]["new_time_objects_required"] != 0):
        raise ValueError("The approved trial scope or pinned rainfall inventory changed.")
    candidates = {row["gauge_id"]: row for row in csv.DictReader(
        io.StringIO(screen_file("candidates.csv").decode("utf-8"))
    )}
    for path, digest in screen["accepted_dataset_digests"].items():
        read_verified(project / path, digest)
    inventory = json.loads(read_verified(project / BASELINE_INVENTORY, BASELINE_INVENTORY_SHA))
    receipts = []
    for item in inventory["camels_source_receipts"]:
        receipt_path = project / "data/raw/camels" / (item["member"] + ".provenance.json")
        received = json.loads(receipt_path.read_bytes())
        if (received["archive_member"] != item["member"] or received["member_sha256"] != item["sha256"]
                or received["source_url"] != ARCHIVE_URL or str(received["source_record"]) != RECORD):
            raise ValueError(f"Prior CAMELS receipt changed: {receipt_path.name}.")
        receipts.append({"gauge_id": item["gauge_id"], "kind": item["kind"], **received})
    expected = {(gauge, kind) for gauge in PILOT_GAUGES for kind in ("daymet", "discharge")}
    if len(receipts) != 10 or {(item["gauge_id"], item["kind"]) for item in receipts} != expected:
        raise ValueError("Expected ten verified member receipts for the original five gauges.")
    for name, size in KNOWN_READMES.items():
        member = f"basin_dataset_public_v1p2/{name}"
        received = json.loads((project / "data/raw/camels" / (member + ".provenance.json")).read_bytes())
        if (received["archive_member"] != member or received["source_url"] != ARCHIVE_URL
                or str(received["source_record"]) != RECORD or received["member_bytes"] != size):
            raise ValueError(f"Prior CAMELS documentation receipt changed: {name}.")
        receipts.append({"kind": "documentation", **received})
    return screen, additions, trial, candidates, receipts


def native_geometry_audit(project, candidates, digest):
    import geopandas as gpd
    from shapely import __version__ as shapely_version
    from shapely.validation import explain_validity

    archive = project / "data/raw/camels/basin_set_full_res.zip"
    read_verified(archive, digest)
    frame = gpd.read_file(f"zip://{archive}!HCDN_nhru_final_671.shp", columns=["hru_id"])
    gauges = [f"{int(value):08d}" for value in frame.hru_id]
    if frame.crs is None or frame.crs.to_epsg() != 4269 or set(gauges) != candidates.keys() or len(gauges) != 671:
        raise ValueError("The native CAMELS geometry source or gauge linkage changed.")
    failures = []
    for gauge, shape in zip(gauges, frame.geometry, strict=True):
        category = None
        detail = None
        if shape is None:
            category = "missing_geometry"
        elif shape.is_empty:
            category = "empty_geometry"
        elif shape.geom_type not in ("Polygon", "MultiPolygon"):
            category = "nonpolygon_geometry"
        elif not shape.is_valid:
            detail = explain_validity(shape)
            category = detail.split("[", 1)[0]
        row = candidates[gauge]
        if row["native_geometry_valid"] != str(category is None):
            raise ValueError(f"Native validity classification changed for {gauge}.")
        if category is not None:
            failures.append({"gauge_id": gauge, "stratum": row["stratum"], "group_id": row["group_id"],
                             "grouping_geometry_status": row["grouping_geometry_status"],
                             "geometry_type": None if shape is None else shape.geom_type,
                             "reason": category, "native_validation_detail": detail})
    if len(failures) != 163:
        raise ValueError("Expected 163 previously flagged native geometries.")
    return {"source_sha256": digest, "native_crs": "EPSG:4269", "geopandas_version": gpd.__version__,
            "shapely_version": shapely_version, "failed_native_geometry_count": len(failures),
            "affected_group_count": len({row["group_id"] for row in failures}),
            "counts_by_reason": dict(Counter(row["reason"] for row in failures)),
            "counts_by_stratum": dict(Counter(row["stratum"] for row in failures)),
            "failures": sorted(failures, key=lambda row: row["gauge_id"]),
            "disposition": "Retain the approved proxy-only grouping and provisional eligibility for review."}


def verified_prior_range(project):
    payload = read_verified(project / STAGE_02_INDEX_RECEIPT, STAGE_02_INDEX_RECEIPT_SHA)
    receipt = json.loads(payload)["archive_index"]
    if (str(receipt["source_record"]), receipt["source_url"], receipt["content_range"], receipt["transfer_bytes"]) != (
        RECORD, ARCHIVE_URL, CONTENT_RANGE, CAP
    ):
        raise ValueError("The Stage 02 receipt does not match the approved CAMELS archive tail.")
    return {**receipt, "receipt_path": STAGE_02_INDEX_RECEIPT, "receipt_sha256": STAGE_02_INDEX_RECEIPT_SHA}


def recover(project, cache, retained_tail, receipts, report):
    source = source_identity()
    inspection = report["cache_inspection"] = []
    saved_provenance = cache / PROVENANCE

    def checked(payload, *, directory_only=False):
        records, directory, start = parse_directory(payload, require_directory_only=directory_only)
        verify_prior_entries(records, receipts)
        return records, directory, start

    if saved_provenance.is_file():
        try:
            provenance = json.loads(saved_provenance.read_bytes())
            if provenance["source"] != source:
                raise ValueError("The saved directory names another archive.")
            saved = read_verified(cache / DIRECTORY, provenance["directory_sha256"])
            result = checked(saved, directory_only=True)
            if (result[2], len(result[0]), len(saved)) != (
                provenance["central_directory_absolute_offset"], provenance["central_directory_entries"],
                provenance["directory_bytes"],
            ):
                raise ValueError("The saved directory disagrees with its provenance.")
            return *result, provenance, "verified_index_reuse"
        except (KeyError, OSError, ValueError, zipfile.BadZipFile) as error:
            inspection.append({"source": str(saved_provenance.relative_to(project)), "rejected": str(error)})

    raw = project / "data/raw/camels"
    interim = project / "data/interim"
    paths = (
        interim / "stage_02" / "camels_v1p2_archive_tail.zip",
        interim / "stage_02_data_feasibility" / "camels_v1p2_archive_tail.zip",
        interim / "stage_03_catchment_screen" / "camels_v1p2_archive_tail.zip",
        raw / "camels_v1p2_archive_tail.zip",
        raw / FILE,
    )
    legacy = interim / "stage_03_catchment_screen/camels_v1p2_member_index.json"
    if legacy.is_file():
        inspection.append({"source": str(legacy.relative_to(project)),
                           "rejected": "A Daymet and discharge member subset does not verify the complete directory."})
    for location in ("colab_memory_tail", *paths):
        label = location if isinstance(location, str) else str(location.relative_to(project))
        try:
            if isinstance(location, str):
                payload = retained_tail
            elif not location.is_file():
                payload = None
            elif location.name == FILE:
                if location.stat().st_size != source["archive_bytes"]:
                    raise ValueError("The retained full ZIP size does not match the verified source.")
                with location.open("rb") as stream:
                    stream.seek(-CAP, 2)
                    payload = stream.read(CAP)
            elif location.stat().st_size == CAP:
                payload = location.read_bytes()
            else:
                raise ValueError("The retained tail is not the approved slice length.")
            if payload is None:
                inspection.append({"source": label, "status": "unavailable"})
                continue
            if not isinstance(payload, bytes) or len(payload) != CAP:
                raise ValueError("The retained tail is not the approved slice length.")
            result = checked(payload)
        except (KeyError, OSError, ValueError, zipfile.BadZipFile) as error:
            inspection.append({"source": label, "rejected": str(error)})
        else:
            inspection.append({"source": label, "status": "verified"})
            save_source = {"recovery_source": label, "tail_sha256": sha256(payload),
                           "archive_identity_evidence": "Saved source receipts and full central-directory checks."}
            break
    else:
        import requests

        prior_range = verified_prior_range(project)
        with requests.Session() as session:
            payload = download_tail(session, cache / LEDGER, report, prior_range=prior_range)
        result = checked(payload)
        save_source = {"recovery_source": "authorized_http_tail", "tail_sha256": sha256(payload),
                       "archive_identity_evidence": report["provider_catalog"],
                       "range_support_evidence": report["range_support_evidence"],
                       "archive_version_response_headers": report["transfer"]["response_headers"],
                       "content_range": CONTENT_RANGE, "transfer_ledger": str((cache / LEDGER).relative_to(project))}
    records, directory, start = result
    provenance = {**save_source, "source": source, "directory_sha256": sha256(directory),
                  "directory_bytes": len(directory), "central_directory_absolute_offset": start,
                  "central_directory_entries": len(records),
                  "non_directory_members": sum(not entry["is_directory"] for entry in records),
                  "matched_prior_gauge_member_receipts": sum(item["kind"] != "documentation" for item in receipts),
                  "matched_prior_documentation_receipts": sum(item["kind"] == "documentation" for item in receipts)}
    write_atomic(cache / DIRECTORY, directory)
    write_report(saved_provenance, provenance)
    if checked(read_verified(cache / DIRECTORY, provenance["directory_sha256"]), directory_only=True) != result:
        raise ValueError("The saved directory did not reproduce the recovered index.")
    return *result, provenance, save_source["recovery_source"]


def trial_plan(trial, member_inventory):
    proposed = [member_inventory[gauge] for gauge in TRIAL_GAUGES]
    gauges_missing = [gauge for gauge, pair in zip(TRIAL_GAUGES, proposed, strict=True) if pair is None]
    members = [entry for pair in proposed if pair for entry in pair]
    ranges = sorted(members, key=lambda row: row["http_range_start"])
    if any(left["http_range_end_inclusive"] >= right["http_range_start"] for left, right in zip(ranges, ranges[1:])):
        raise ValueError("Trial member ranges overlap.")
    estimates = trial["resource_estimates"]
    compressed_bytes = sum(item["compressed_bytes"] for item in ranges)
    member_bytes = sum(item["member_bytes"] for item in ranges)
    transfer_bytes = sum(item["planned_transfer_bytes"] for item in ranges)
    persistent = TRIAL_RAIN_BYTES + member_bytes + estimates["estimated_daily_csv_bytes"] + estimates["estimated_checkpoint_bytes"]
    return {
        "status": "proposal_pending_approval" if not gauges_missing else "blocked_by_missing_member_pairs",
        "gauges": list(TRIAL_GAUGES), "missing_camels_pair_gauges": gauges_missing,
        "first_predictor_label": trial["first_predictor_label"], "last_predictor_label": trial["last_predictor_label"],
        "final_padded_coordinate_utc": trial["last_padded_coordinate_utc_inclusive"],
        "theoretical_basin_days": trial["expected_basin_days"],
        "theoretical_within_trial_pairs": trial["theoretical_within_trial_pairs"],
        "camels_archive": source_identity(), "camels_ranges": ranges,
        "camels_compressed_member_bytes_known": compressed_bytes,
        "camels_uncompressed_member_bytes_known": member_bytes,
        "camels_local_header_descriptor_and_padding_allowance_bytes": transfer_bytes - compressed_bytes,
        "camels_planned_http_transfer_bytes_known": transfer_bytes,
        "proposed_camels_archive_body_cap_bytes": transfer_bytes if not gauges_missing else None,
        "pardig_rainfall_objects": trial["rainfall_objects"],
        "verified_pardig_provider_bytes": TRIAL_RAIN_BYTES,
        "proposed_pardig_archive_body_cap_bytes": TRIAL_RAIN_BYTES,
        "proposed_combined_archive_body_cap_bytes": transfer_bytes + TRIAL_RAIN_BYTES if not gauges_missing else None,
        "additional_time_coordinate_objects": 0,
        "estimated_persistent_trial_bytes": persistent if not gauges_missing else None,
        "estimated_persistent_daily_csv_bytes": estimates["estimated_daily_csv_bytes"],
        "estimated_persistent_checkpoint_bytes": estimates["estimated_checkpoint_bytes"],
        "current_trial_archive_body_authorization_bytes": 0,
        "benchmarks": {
            "cold": [
                "Check Zenodo version, offsets and exact HTTP 206 range headers. Check PARDIG generation, size and hashes.",
                "Reserve each requested body range or object before reading. Persist cumulative charges across restarts.",
                "Verify CAMELS local header name, flags, method and lengths, then decompressed size and CRC32.",
                "Measure requested and received bytes, wall time, peak RSS, decoded tile bytes and persisted bytes.",
            ],
            "warm": [
                "Reuse checksum-verified source caches, require zero archive body bytes, and measure processing resources.",
                "Compare cold and warm output hashes and source provenance.",
            ],
            "restart": [
                "Interrupt after a verified transfer or date-block checkpoint and reopen it by checksum.",
                "Reuse complete verified payloads without extra downloads. Halt if the remaining budget excludes the next range.",
                "Rebuild a checkpoint from local inputs and require identical payload and final table checksums.",
            ],
        },
        "scientific_checks": trial["scientific_checks"],
        "limits": [
            "ZIP local extra-field lengths and compressed payload start offsets await the approved member-range trial.",
            "HTTP transfer totals include the planned range overhead and exclude request headers.",
            "Persistent storage assumes extracted CAMELS members, compressed PARDIG tiles and the estimated output and checkpoints.",
            "The exact-size caps leave no spare budget for repeat transfers after a complete charge.",
        ],
    }


def run(project, *, retained_tail=None):
    project = Path(project)
    cache = project / "data/interim" / STEM
    tables = project / "outputs/tables"
    cache.mkdir(parents=True, exist_ok=True)
    lock = cache / "recovery.lock"
    lock.mkdir()
    started = perf_counter()
    qc = {"operation": STEM, "schema_version": 1, "status": "running",
          "gate_a": "CONDITIONAL PASS", "gate_b": "PENDING",
          "archive_body_cap_bytes": CAP, "archive_body_bytes_observed_this_run": 0,
          "rainfall_archive_body_bytes": 0, "archive_members_opened": 0,
          "protected_outcomes_accessed": False, "outputs": {}}
    summary_path = tables / f"{STEM}.json"

    def publish(path, contents):
        write_report(path, contents)
        payload = path.read_bytes()
        if json.loads(payload) != contents:
            raise ValueError(f"Saved artifact failed read-back verification: {path.name}.")
        qc["outputs"][str(path.relative_to(project))] = {"sha256": sha256(payload), "bytes": len(payload)}

    try:
        screen, additions, trial, candidates, receipts = approved_inputs(project)
        audit = native_geometry_audit(project, candidates, screen["metadata_sha256"]["basin_set_full_res.zip"])
        publish(tables / f"{STEM}_native_geometry.json", audit)
        qc["native_geometry"] = {key: audit[key] for key in ("failed_native_geometry_count", "affected_group_count", "counts_by_reason")}
        records, directory, start, provenance, mode = recover(project, cache, retained_tail, receipts, qc)
        for artifact in (DIRECTORY, PROVENANCE):
            path = cache / artifact
            data = path.read_bytes()
            qc["outputs"][str(path.relative_to(project))] = {"sha256": sha256(data), "bytes": len(data)}
        index_path = cache / INDEX
        index = {"schema_version": 1, "source": source_identity(), "directory_sha256": sha256(directory),
                 "directory_absolute_offset": start, "records": records}
        index_bytes = (json.dumps(index, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
        write_atomic(index_path, index_bytes)
        if json.loads(read_verified(index_path, sha256(index_bytes))) != index:
            raise ValueError("The published full member index failed read-back verification.")
        qc["outputs"][str(index_path.relative_to(project))] = {"sha256": sha256(index_bytes), "bytes": len(index_bytes)}
        pairs = index_pairs(records)
        all_gauges = {}
        for gauge in sorted(PILOT_GAUGES | set(additions)):
            pair = camels_pair(pairs, gauge)
            all_gauges[gauge] = [planned_range(item) for item in pair] if pair is not None else None
        missing = [gauge for gauge in additions if all_gauges[gauge] is None]
        if any(all_gauges[gauge] is None for gauge in PILOT_GAUGES):
            raise ValueError("Recovered member metadata do not contain all original five source pairs.")
        publish(tables / f"{STEM}_members.json", {
            "source": source_identity(), "directory_sha256": provenance["directory_sha256"],
            "existing_gauge_count": len(PILOT_GAUGES), "proposed_additions": additions,
            "proposed_additions_without_unique_huc_matched_pairs": missing,
            "gauges": all_gauges,
            "unpaired_candidate_members": {gauge: pairs.get(gauge, {}) for gauge in missing},
        })
        plan = trial_plan(trial, all_gauges)
        publish(tables / f"{STEM}_trial_proposal.json", plan)
        for path, digest in screen["accepted_dataset_digests"].items():
            read_verified(project / path, digest)
        qc.update(status="passed" if not missing else "passed_with_member_gaps", archive_source=mode,
                  directory=provenance, verified_existing_gauges=len(PILOT_GAUGES),
                  proposed_additions_with_member_pairs=len(additions) - len(missing), missing_pair_gauges=missing,
                  catalog_daymet_members=sum(len(item.get("daymet", [])) for item in pairs.values()),
                  catalog_discharge_members=sum(len(item.get("discharge", [])) for item in pairs.values()),
                  preservation_sha256=screen["accepted_dataset_digests"],
                  network_uncertainties={"targeted_nldi_queries": 52, "verified_positive_pairs": 45,
                                         "scope": "250 km downstream mainstem. Unqueried pathways and diversions remain unresolved."},
                  trial={key: value for key, value in plan.items() if key.endswith("_bytes") or key in ("status", "gauges")})
    except (Exception, KeyboardInterrupt) as error:
        qc.update(status="stopped", error=f"{type(error).__name__}: {error}")
    finally:
        try:
            qc["wall_seconds"] = round(perf_counter() - started, 3)
            qc["peak_rss_bytes"] = process_peak_rss_bytes()
            ledger_path = cache / LEDGER
            if ledger_path.is_file():
                qc["transfer_ledger"] = str(ledger_path.relative_to(project))
                ledger_bytes = ledger_path.read_bytes()
                qc["transfer_ledger_sha256"] = sha256(ledger_bytes)
                try:
                    ledger = json.loads(ledger_bytes)
                    qc["archive_body_bytes_charged_cumulative"] = ledger["archive_bytes_charged"]
                    qc["archive_body_bytes_observed_cumulative"] = ledger["archive_bytes_observed"]
                except (ValueError, KeyError) as error:
                    qc.update(status="stopped", transfer_ledger_error=str(error),
                              archive_body_bytes_charged_cumulative=CAP,
                              archive_body_bytes_observed_cumulative=None)
                if qc.get("archive_body_request_started_this_run"):
                    qc["archive_body_bytes_observed_this_run"] = qc["archive_body_bytes_observed_cumulative"]
            else:
                qc["archive_body_bytes_charged_cumulative"] = qc["archive_body_bytes_observed_cumulative"] = 0
            if qc["status"] == "stopped":
                summary_path = tables / f"{STEM}_stopped.json"
                attempt = 1
                while summary_path.exists():
                    attempt += 1
                    summary_path = tables / f"{STEM}_stopped_{attempt}.json"
            write_report(summary_path, qc)
        finally:
            lock.rmdir()
    print("Saved", summary_path)
    display = ("status", "error", "transfer_ledger_error", "archive_source", "archive_body_bytes_observed_this_run",
               "archive_body_bytes_charged_cumulative", "verified_existing_gauges",
               "proposed_additions_with_member_pairs", "missing_pair_gauges", "native_geometry", "trial", "wall_seconds")
    print(json.dumps({key: qc[key] for key in display if key in qc}, indent=2))
    return qc
