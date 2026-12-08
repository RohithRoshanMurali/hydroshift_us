"""Metadata adapters. This module has no archive-body retrieval entry point."""

import io
import json
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from statistics import mean

from colab_stage_03_alignment_check import read_verified
from colab_stage_03_test_batch_2000 import LAYOUT, STORE, sha256


ARCHIVE_SIZE = 3_406_626_583
ARCHIVE_MEMBERS = 17_518
HEADER_ALLOWANCE = 30 + 4096
NLDI_DISTANCE_KM = 250
TILE_DECODED_BYTES = 87_657_600
MEMBER = re.compile(
    r"^basin_dataset_public_v1p2/(basin_mean_forcing/daymet|usgs_streamflow)/"
    r"(\d{2})/(\d{8})_(lump_cida_forcing_leap|streamflow_qc)\.txt$"
)


def zip_members(data, known):
    """Read only the central directory of an existing ZIP or retained tail."""
    results = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = [item for item in archive.infolist() if not item.is_dir()]
        if len(entries) != ARCHIVE_MEMBERS:
            raise ValueError("The retained buffer is not the verified CAMELS v1.2 ZIP index.")
        for entry in entries:
            match = MEMBER.fullmatch(entry.filename)
            if not match:
                continue
            directory, huc, gauge, suffix = match.groups()
            kind = "daymet" if directory.startswith("basin") else "discharge"
            if suffix != ("lump_cida_forcing_leap" if kind == "daymet" else "streamflow_qc"):
                continue
            start = ARCHIVE_SIZE - len(data) + entry.header_offset
            stop = min(ARCHIVE_SIZE, start + HEADER_ALLOWANCE + entry.compress_size) - 1
            if start < 0 or stop < start or entry.compress_size <= 0:
                raise ValueError(f"Invalid cached ZIP member bounds for {entry.filename}.")
            results.append({"gauge_id": gauge, "kind": kind, "huc02": huc, "member": entry.filename,
                            "member_bytes": entry.file_size, "compressed_bytes": entry.compress_size,
                            "member_crc32": f"{entry.CRC:08x}", "expected_range_start": start,
                            "expected_range_end_inclusive": stop, "planned_range_bytes": stop - start + 1})
    validate_index(results, known)
    return results


def validate_index(records, known):
    by_member = {row["member"]: row for row in records}
    if len(by_member) != len(records):
        raise ValueError("The ZIP index contains repeated member paths.")
    for receipt in known:
        row = by_member[receipt["member"]]
        first, last = map(int, receipt["content_range"].split()[1].split("/")[0].split("-"))
        if (row["member_bytes"], row["member_crc32"], row["expected_range_start"],
            row["expected_range_end_inclusive"], row["planned_range_bytes"]) != (
            receipt["member_bytes"], receipt["member_crc32"], first, last, receipt["transfer_bytes"]
        ):
            raise ValueError("The retained ZIP index does not reproduce the prior verified source range.")


def cached_camels_index(cache, raw, source_receipts, tail=None):
    known = []
    for item in source_receipts:
        member = raw / item["member"]
        record = json.loads(member.with_name(member.name + ".provenance.json").read_bytes())
        known.append({"member": item["member"], **record})
    provenance = {"status": "unavailable_without_archive_body", "matched_prior_source_receipts": 0}
    records = []
    # The original archive body is left untouched. Only a retained index or tail can supply exact new ranges.
    index = cache / "camels_v1p2_member_index.json"
    if index.is_file():
        saved = json.loads(index.read_bytes())
        if saved["archive_bytes"] != ARCHIVE_SIZE:
            raise ValueError("Cached member index names a different CAMELS archive size.")
        records = saved["records"]
        validate_index(records, known)
        provenance = {"status": "verified_cached_index", "matched_prior_source_receipts": len(known),
                      "index_sha256": sha256(index.read_bytes()), "tail_sha256": saved["tail_sha256"]}
    else:
        for candidate in (cache / "camels_v1p2_archive_tail.zip", raw / "camels_v1p2_archive_tail.zip"):
            if tail is None and candidate.is_file():
                tail = candidate.read_bytes()
        if tail is not None:
            try:
                records = zip_members(tail, known)
            except (KeyError, ValueError, zipfile.BadZipFile, UnicodeError) as error:
                provenance["retained_tail_error"] = str(error)
            else:
                from colab_pardig_pilot_extract import write_report

                write_report(index, {"archive_bytes": ARCHIVE_SIZE, "tail_sha256": sha256(tail), "records": records})
                provenance = {"status": "verified_retained_zip_tail", "matched_prior_source_receipts": len(known),
                              "index_sha256": sha256(index.read_bytes()), "tail_sha256": sha256(tail)}
    by_gauge = {}
    for row in records:
        parts = by_gauge.setdefault(row["gauge_id"], {})
        parts.setdefault(row["kind"], []).append(row)
    return by_gauge, provenance, known


def camels_pair(index, gauge):
    sources = index.get(gauge, {})
    if any(len(sources.get(kind, [])) != 1 for kind in ("daymet", "discharge")):
        return None
    daymet, flow = sources["daymet"][0], sources["discharge"][0]
    if daymet["huc02"] != flow["huc02"]:
        return None
    return [daymet, flow]


def camels_budget(additions, source_index, known, index_status):
    exact = {gauge: camels_pair(source_index, gauge) for gauge in additions}
    exact_available = all(pair is not None for pair in exact.values())
    ranges = sum(item["planned_range_bytes"] for pair in exact.values() if pair for item in pair)
    # A drawn member size is never substituted for the provider ZIP directory.
    historic_range_estimate = round(mean(item["transfer_bytes"] for item in known) * 2 * len(additions))
    return {"status": "exact_cached_index" if exact_available else index_status,
            "member_plan": exact, "exact_planned_range_bytes": ranges if exact_available else None,
            "known_range_bytes": ranges, "estimate_from_prior_mean_range_bytes": historic_range_estimate,
            "exact_uncompressed_bytes": sum(item["member_bytes"] for pair in exact.values() if pair for item in pair)
            if exact_available else None, "body_bytes_transferred_in_screen": 0}


def now():
    return datetime.now(timezone.utc).isoformat()


def nldi_lookup(gauge, population):
    import requests

    url = f"https://api.water.usgs.gov/nldi/linked-data/nwissite/USGS-{gauge}/navigation/DM/nwissite"
    params = {"f": "json", "distance": NLDI_DISTANCE_KM, "excludeGeometry": "true"}
    record = {"gauge_id": gauge, "url": url, "params": params, "queried_at_utc": now(), "downstream_gauges": [],
              "metadata_response_bytes": 0}
    try:
        with requests.get(url, params=params, timeout=(6, 12), stream=True, allow_redirects=False) as response:
            record["http_status"] = response.status_code
            if response.status_code != 200:
                return {**record, "status": "unresolved_http_status"}
            body = bytearray()
            for part in response.iter_content(16_384):
                body.extend(part)
                record["metadata_response_bytes"] = len(body)
                if len(body) > 1_048_576:
                    return {**record, "status": "unresolved_large_metadata_response"}
        data = json.loads(body)
        features = data["features"]
        if not isinstance(features, list):
            raise TypeError("NLDI features must be a list.")
        ids = set()
        for entry in features:
            props = entry["properties"]
            source_id = str(props.get("identifier") or props.get("id") or "")
            if source_id.startswith("USGS-"):
                ids.add(source_id[5:])
        if features and not ids:
            return {**record, "status": "unresolved_nwis_identifier_schema", "response_sha256": sha256(body)}
        return {**record, "status": "queried", "response_sha256": sha256(body), "catalog_features_returned": len(features),
                "recognized_nwis_identifiers": len(ids), "downstream_gauges": sorted((ids & population) - {gauge})}
    except (KeyError, ValueError, TypeError, requests.RequestException) as error:
        return {**record, "status": "unresolved_metadata_error", "error": str(error)}


def network_evidence(priority, extra, population, journal):
    from colab_pardig_pilot_extract import write_report

    old = json.loads(journal.read_bytes()) if journal.is_file() else {}
    current = {g: row for g, row in old.items() if g in population and row["status"] == "queried"}
    attempted = dict(current)

    def query(gauges):
        with ThreadPoolExecutor(max_workers=6) as pool:
            records = pool.map(lambda gauge: nldi_lookup(gauge, population), sorted(set(gauges) - current.keys()))
            for row in records:
                attempted[row["gauge_id"]] = row
                current[row["gauge_id"]] = row
        write_report(journal, attempted)

    query(priority)
    available = any(current[gauge]["status"] == "queried" for gauge in priority)
    if available:
        query(extra)
    return {"probed": attempted, "unattempted_due_to_service_probe": sorted(set(extra) - attempted.keys()),
            "distance_km": NLDI_DISTANCE_KM, "search_mode": "downstream mainstem NWIS site metadata"}


def tile_head(key):
    import requests

    url = f"{STORE}/{key}"
    record = {"key": key, "url": url, "head_utc": now()}
    try:
        with requests.head(url, headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"},
                           allow_redirects=False, stream=True, timeout=(8, 20)) as response:
            size = response.headers.get("Content-Length")
            hashes = response.headers.get("x-goog-hash", "")
            values = dict(part.strip().split("=", 1) for part in hashes.split(",") if "=" in part)
            generation = response.headers.get("x-goog-generation")
            ok = (response.status_code == 200 and size and size.isdecimal() and int(size) > 0
                  and generation and generation.isdecimal()
                  and response.headers.get("Content-Encoding", "identity").lower() == "identity")
            return {**record, "status": "verified_metadata" if ok else "metadata_unresolved",
                    "http_status": response.status_code, "provider_generation": generation,
                    "compressed_bytes": int(size) if size and size.isdecimal() and response.status_code == 200 else None,
                    "md5_base64": values.get("md5"), "crc32c_base64": values.get("crc32c")}
    except requests.RequestException as error:
        return {**record, "status": "metadata_unresolved", "error": str(error), "compressed_bytes": None}


def rainfall_inventory(raw, selected, prior):
    required = {}
    for row in selected:
        for key in row["rainfall_tile_keys"]:
            required.setdefault(key, []).append(row["gauge_id"])
    cache = {row["url"].removeprefix(f"{STORE}/"): row for row in prior["rainfall_tiles"]}
    verified = {}
    for key, record in sorted(cache.items()):
        payload = read_verified(raw / record["local_path"], record["sha256"])
        if len(payload) != record["compressed_bytes"]:
            raise ValueError(f"Cached rainfall byte count changed for {key}.")
        verified[key] = {"key": key, "url": record["url"], "status": "verified_cached",
                         "compressed_bytes": len(payload), "provider_generation": str(record["generation"]),
                         "sha256": record["sha256"]}
    with ThreadPoolExecutor(max_workers=6) as pool:
        queries = {row["key"]: row for row in pool.map(tile_head, sorted(required.keys() - verified.keys()))}
    objects = []
    for key, gauges in sorted(required.items()):
        row = verified[key] if key in verified else queries[key]
        unreceipted_local = key not in verified and (raw / f"zarr_chunks/{LAYOUT}/{key}").is_file()
        objects.append({**row, "gauge_ids": sorted(gauges), "unverified_local_path_present": unreceipted_local,
                        "decoded_bytes_per_read": TILE_DECODED_BYTES})
    return objects, len(verified)


def rainfall_budget(objects):
    needed = [row for row in objects if row["status"] != "verified_cached"]
    complete = all(row["status"] == "verified_metadata" for row in needed)
    known = sum(row["compressed_bytes"] or 0 for row in needed)
    return {"unique_tiles": len(objects), "verified_cached_tiles": len(objects) - len(needed),
            "additional_unique_tiles": len(needed),
            "provider_reported_additional_bytes_known": known,
            "provider_reported_additional_bytes_total": known if complete else None,
            "proposed_rainfall_archive_body_cap_bytes": known if complete else None,
            "unresolved_provider_keys": [row["key"] for row in needed if row["status"] != "verified_metadata"],
            "total_compressed_rainfall_storage_bytes": sum(row["compressed_bytes"] or 0 for row in objects) if complete else None,
            "decoded_bytes_per_tile_pass": len(objects) * TILE_DECODED_BYTES}
