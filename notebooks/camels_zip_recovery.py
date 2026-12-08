"""Validate a retained CAMELS index or retrieve exactly its approved tail."""

import base64
import io
import json
import re
import struct
import zipfile
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from catchment_screen_metadata import ARCHIVE_MEMBERS, ARCHIVE_SIZE, HEADER_ALLOWANCE, MEMBER
from colab_pardig_pilot_extract import write_report
from colab_stage_03_test_batch_2000 import sha256


FILE = "basin_timeseries_v1p2_metForcing_obsFlow.zip"
RECORD = "15529996"
ARCHIVE_MD5 = "8e9a466710e8270b58f01d332a87184f"
CATALOG = f"https://zenodo.org/records/{RECORD}"
API = f"https://zenodo.org/api/records/{RECORD}/files"
ARCHIVE_URL = f"{CATALOG}/files/{FILE}?download=1"
CAP = 4_194_304
START, END = ARCHIVE_SIZE - CAP, ARCHIVE_SIZE - 1
RANGE = f"bytes={START}-{END}"
CONTENT_RANGE = f"bytes {START}-{END}/{ARCHIVE_SIZE}"
KNOWN_READMES = {"readme_FIRST.txt": 4101, "dataset_summary.txt": 4884, "readme_basin_mean_forcing.txt": 1905}


def source_identity():
    return {"record": RECORD, "file": FILE, "archive_bytes": ARCHIVE_SIZE, "provider_archive_md5": ARCHIVE_MD5,
            "archive_url": ARCHIVE_URL}


def read_catalog(session, report):
    """Read bounded record metadata. Archive responses are handled separately."""
    result = None
    for url in (API, CATALOG):
        with session.get(url, headers={"Accept-Encoding": "identity"}, stream=True,
                         allow_redirects=False, timeout=(10, 25)) as response:
            report.append({"url": url, "http_status": response.status_code})
            if response.status_code != 200:
                continue
            content_type = response.headers.get("Content-Type", "").lower()
            expected_type = "json" if url == API else "html"
            if expected_type not in content_type:
                continue
            data = bytearray()
            for chunk in response.iter_content(16384):
                if len(data) + len(chunk) > 2_097_152:
                    raise ValueError("The Zenodo record metadata exceeds the read limit.")
                data.extend(chunk)
            if url == API:
                payload = json.loads(data)
                container = payload.get("entries", payload.get("files", [])) if isinstance(payload, dict) else payload
                if isinstance(container, dict):
                    container = container.get("entries", container)
                if isinstance(container, dict):
                    container = list(container.values())
                entries = [item for item in container if isinstance(item, dict) and item.get("key") == FILE]
                if len(entries) == 1:
                    item = entries[0]
                    if (str(item.get("checksum", "")).lower(), item.get("size")) != (f"md5:{ARCHIVE_MD5}", ARCHIVE_SIZE):
                        raise ValueError("The published Zenodo file checksum or total size changed.")
                    result = {"method": "zenodo_files_api", "size_bytes": ARCHIVE_SIZE,
                              "checksum": f"md5:{ARCHIVE_MD5}", "metadata_url": url}
            else:
                html = data.decode("utf-8", errors="replace")
                rows = re.findall(r"<tr(?:\s[^>]*)?>.*?</tr\s*>", html, flags=re.IGNORECASE | re.DOTALL)
                matches = [row for row in rows if FILE in row]
                if not matches:
                    pos = html.find(f">{FILE}<")
                    matches = [html[max(0, pos - 160):pos + len(FILE) + 900]] if pos >= 0 else []
                md5s = {digest.lower() for row in matches
                        for digest in re.findall(r"md5:\s*([a-f0-9]{32})", row, flags=re.IGNORECASE)}
                if md5s == {ARCHIVE_MD5}:
                    result = {"method": "zenodo_record_file_listing", "size_bytes": None,
                              "checksum": f"md5:{ARCHIVE_MD5}", "metadata_url": url}
                elif md5s:
                    raise ValueError("The Zenodo record file listing no longer matches the saved archive checksum.")
            if result is not None:
                return result
    raise RuntimeError("Archive identity could not be confirmed in the live Zenodo record metadata.")


def headers_of(response):
    keys = ("Content-Range", "Content-Length", "Accept-Ranges", "Content-Encoding", "ETag",
            "Last-Modified", "Content-MD5", "X-Checksum-MD5", "Retry-After")
    return {key: response.headers[key] for key in keys if key in response.headers}


def known_target(url):
    location = urlsplit(url)
    path = location.path.rstrip("/")
    return (location.scheme == "https" and location.netloc == "zenodo.org"
            and (path == f"/records/{RECORD}/files/{FILE}" or path == f"/api/records/{RECORD}/files/{FILE}/content"
                 or (path.startswith("/api/files/") and path.endswith(f"/{FILE}"))))


def identity_encoding(headers):
    return headers.get("Content-Encoding", "identity").lower() == "identity"


def exact_response(status, headers):
    return (status == 206 and headers.get("Content-Range") == CONTENT_RANGE
            and headers.get("Content-Length", str(CAP)) == str(CAP) and identity_encoding(headers))


def validate_content_md5(headers):
    expected = {ARCHIVE_MD5, base64.b64encode(bytes.fromhex(ARCHIVE_MD5)).decode("ascii")}
    if any(headers[key].strip('"') not in expected for key in ("Content-MD5", "X-Checksum-MD5") if key in headers):
        raise ValueError("The archive HEAD checksum differs from the published archive MD5.")


def preflight(session, report, prior_range=None):
    report["catalog_attempts"] = []
    report["provider_catalog"] = read_catalog(session, report["catalog_attempts"])
    report["head_attempts"] = []
    url = ARCHIVE_URL
    request_headers = {"Accept-Encoding": "identity"}
    for _ in range(4):
        if not known_target(url):
            raise ValueError("The archive redirects outside the verified Zenodo file route.")
        with session.head(url, headers=request_headers, stream=True,
                          allow_redirects=False, timeout=(10, 25)) as response:
            headers = headers_of(response)
            report["head_attempts"].append({"url": url, "status_code": response.status_code, "headers": headers})
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status_code in (200, 206):
                if not identity_encoding(headers):
                    raise ValueError("Zenodo is serving a different archive encoding.")
                if response.status_code == 206 and not exact_response(206, headers):
                    raise ValueError("The archive HEAD range or total size changed.")
                if response.status_code == 200:
                    supplied_length = headers.get("Content-Length")
                    if supplied_length is not None and supplied_length != str(ARCHIVE_SIZE):
                        raise ValueError("The archive HEAD total size changed.")
                range_supported = headers.get("Accept-Ranges", "").lower() == "bytes"
                length_known = headers.get("Content-Length") == str(ARCHIVE_SIZE)
                if response.status_code == 206 or (range_supported and length_known):
                    if response.status_code == 200:
                        validate_content_md5(headers)
                    report["range_support_evidence"] = {"method": "live_head"}
                    return url, headers
                # Range is defined for GET. Zenodo HEAD can omit Accept-Ranges.
                # Combine live identity and size with the prior exact 206 receipt.
                if (response.status_code == 200 and length_known and "Accept-Ranges" not in headers
                        and report["provider_catalog"]["size_bytes"] == ARCHIVE_SIZE
                        and (headers.get("ETag") or headers.get("Last-Modified"))
                        and prior_range and prior_range["source_url"] == url
                        and prior_range["content_range"] == CONTENT_RANGE
                        and prior_range["transfer_bytes"] == CAP):
                    validate_content_md5(headers)
                    report["range_support_evidence"] = {"method": "verified_stage_02_exact_get", **prior_range}
                    return url, headers
            raise RuntimeError("Live archive metadata did not verify the expected size and HTTP byte-range support.")
    raise RuntimeError("The archive metadata redirect chain could not be verified.")


def archive_response(session, url, headers):
    from requests import Request

    # Session.get prepares redirect requests even when automatic redirects are off.
    # Sending through the adapter leaves a rejected response body untouched.
    request = session.prepare_request(Request("GET", url, headers=headers))
    return session.get_adapter(url).send(request, stream=True, timeout=(10, 40))


def download_tail(session, ledger_path, report, *, prior_range=None):
    """Reserve the whole allowance before issuing the only permissible body request."""
    if ledger_path.is_file():
        ledger = json.loads(ledger_path.read_bytes())
        report["transfer"] = ledger
        if ledger.get("archive_bytes_charged") != CAP or ledger.get("content_range_expected") != CONTENT_RANGE:
            raise ValueError("The retained transfer reservation belongs to a different authorization.")
        raise RuntimeError("The authorized archive-body budget has already been reserved.")
    url, head = preflight(session, report, prior_range)
    request_headers = {"Range": RANGE, "Accept-Encoding": "identity"}
    etag = head.get("ETag", "")
    if etag.startswith('"') and etag.endswith('"'):
        request_headers["If-Match"] = etag
    elif head.get("Last-Modified"):
        request_headers["If-Unmodified-Since"] = head["Last-Modified"]
    ledger = {"source": source_identity(), "url": url, "archive_bytes_charged": CAP,
              "archive_bytes_observed": 0, "content_range_expected": CONTENT_RANGE,
              "reserved_at_utc": datetime.now(timezone.utc).isoformat(), "request_headers": request_headers,
              "preflight_headers": head, "status": "reserved"}
    report["transfer"] = ledger
    write_report(ledger_path, ledger)
    report["archive_body_request_started_this_run"] = True
    payload = bytearray()
    try:
        with archive_response(session, url, request_headers) as response:
            received = headers_of(response)
            ledger.update(http_status=response.status_code, response_headers=received)
            if not exact_response(response.status_code, received):
                raise ValueError("Expected HTTP 206, the exact approved Content-Range and identity encoding. Body left unread.")
            for key in ("ETag", "Last-Modified"):
                if key in head and received.get(key) != head[key]:
                    raise ValueError(f"Archive version validator changed or disappeared before body read: {key}.")
            while len(payload) < CAP:
                chunk = response.raw.read(min(65_536, CAP - len(payload)), decode_content=False)
                if not chunk:
                    raise OSError("The authorized ZIP tail was truncated.")
                payload.extend(chunk)
                ledger["archive_bytes_observed"] = len(payload)
        ledger.update(status="received", tail_sha256=sha256(payload))
        return bytes(payload)
    except BaseException as error:
        ledger.update(status="stopped", issue=str(error))
        raise
    finally:
        write_report(ledger_path, ledger)


def parse_directory(data, *, require_directory_only=False):
    """Parse ZIP headers using the standard library. Never open a ZIP member."""
    if not 22 <= len(data) <= CAP:
        raise ValueError("The retained slice is outside the authorized ZIP-tail bounds.")
    eocd = data.rfind(b"PK\x05\x06", max(0, len(data) - 65_557))
    if eocd < 0 or eocd + 22 > len(data):
        raise ValueError("The ZIP end-of-central-directory record is missing or truncated.")
    _, disk, start_disk, disk_entries, total_entries, byte_count, start, comment_size = struct.unpack_from(
        "<4s4H2LH", data, eocd
    )
    if disk or start_disk or disk_entries != total_entries or eocd + 22 + comment_size != len(data):
        raise ValueError("The ZIP end-of-central-directory record is inconsistent.")
    if data[max(0, eocd - 20):eocd - 16] == b"PK\x06\x07":
        _, zip64_disk, zip64_start, disks = struct.unpack_from("<4sLQL", data, eocd - 20)
        local_zip64 = zip64_start - (ARCHIVE_SIZE - len(data))
        if zip64_disk or disks != 1 or not 0 <= local_zip64 <= eocd - 76:
            raise ValueError("The ZIP64 central-directory locator is inconsistent.")
        sig, size, _, _, disk, start_disk, disk_entries, total_entries, byte_count, start = struct.unpack_from(
            "<4sQ2H2L4Q", data, local_zip64
        )
        if (sig != b"PK\x06\x06" or size < 44 or local_zip64 + 12 + size != eocd - 20
                or disk or start_disk or disk_entries != total_entries):
            raise ValueError("The ZIP64 end-of-central-directory record is inconsistent.")
        eocd = local_zip64
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        local_start = archive.start_dir
        if not 0 <= local_start < len(data) or require_directory_only and local_start != 0:
            raise ValueError("The central directory is outside the available archive slice.")
        absolute_start = ARCHIVE_SIZE - len(data) + local_start
        if (absolute_start != start or local_start + byte_count != eocd or len(entries) != total_entries):
            raise ValueError("The ZIP central-directory count, position or size does not match the end record.")
        directory = data[local_start:]
        if not directory.startswith(b"PK\x01\x02"):
            raise ValueError("The central-directory ZIP signature is missing.")
        offsets = [(ARCHIVE_SIZE - len(data) + entry.header_offset, entry) for entry in entries]
    if sum(not item.is_dir() for _, item in offsets) != ARCHIVE_MEMBERS:
        raise ValueError("The ZIP non-directory member count differs from Stage 02.")
    if not 0 < absolute_start < ARCHIVE_SIZE or min(offset for offset, _ in offsets) != 0:
        raise ValueError("ZIP local-header offsets do not identify the expected archive origin.")
    offsets.sort(key=lambda item: item[0])
    start_list = [offset for offset, _ in offsets]
    records = []
    names = set()
    for ((start, entry), stop) in zip(offsets, start_list[1:] + [absolute_start], strict=True):
        if (not 0 <= start < stop <= absolute_start or entry.orig_filename in names
                or entry.compress_size < 0 or entry.file_size < 0 or start + 30 + entry.compress_size > stop):
            raise ValueError(f"Inconsistent or duplicate ZIP central-directory member: {entry.filename}.")
        names.add(entry.orig_filename)
        records.append({"member": entry.filename, "is_directory": entry.is_dir(), "member_bytes": entry.file_size,
                        "compressed_bytes": entry.compress_size, "compression_method": entry.compress_type,
                        "zip_flags": entry.flag_bits, "member_crc32": f"{entry.CRC:08x}",
                        "local_header_offset": start, "next_local_header_or_directory_offset": stop})
    return records, directory, absolute_start


def verify_prior_entries(records, prior_receipts):
    by_name = {row["member"]: row for row in records}
    for name, length in KNOWN_READMES.items():
        row = by_name[f"basin_dataset_public_v1p2/{name}"]
        if row["member_bytes"] != length:
            raise ValueError(f"Stage 02 README size no longer matches: {name}.")
    for receipt in prior_receipts:
        entry = by_name[receipt["archive_member"]]
        start = entry["local_header_offset"]
        stop = min(ARCHIVE_SIZE, start + HEADER_ALLOWANCE + entry["compressed_bytes"]) - 1
        content_range = f"bytes {start}-{stop}/{ARCHIVE_SIZE}"
        if (entry["member_bytes"], entry["member_crc32"], content_range, stop - start + 1) != (
            receipt["member_bytes"], receipt["member_crc32"], receipt["content_range"], receipt["transfer_bytes"]
        ):
            raise ValueError(f"The central directory does not independently match the prior source receipt: {entry['member']}.")


def index_pairs(records):
    grouped = {}
    for record in records:
        candidate = MEMBER.fullmatch(record["member"])
        if candidate is None:
            continue
        directory, huc, gauge, suffix = candidate.groups()
        kind = "daymet" if directory.endswith("/daymet") else "discharge"
        if suffix != ("lump_cida_forcing_leap" if kind == "daymet" else "streamflow_qc"):
            continue
        grouped.setdefault(gauge, {}).setdefault(kind, []).append({**record, "gauge_id": gauge, "kind": kind, "huc02": huc})
    return grouped


def planned_range(entry):
    if entry["zip_flags"] & 1 or entry["compression_method"] not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError(f"Unexpected CAMELS member wrapping: {entry['member']}.")
    start = entry["local_header_offset"]
    next_offset = entry["next_local_header_or_directory_offset"]
    # The next physical header bounds all extra fields, compressed data, descriptors and padding.
    # The two length fields in a local ZIP header are each unsigned 16-bit values.
    descriptor_allowance = 24 if entry["zip_flags"] & 8 else 0
    max_end = min(next_offset, start + 30 + 2 * 65_535 + entry["compressed_bytes"] + descriptor_allowance)
    return {**entry, "http_range_start": start, "http_range_end_inclusive": max_end - 1,
            "planned_transfer_bytes": max_end - start, "overhead_budget_bytes": max_end - start - entry["compressed_bytes"],
            "compressed_data_start_verified": False, "local_header_extra_field_bytes": None}
