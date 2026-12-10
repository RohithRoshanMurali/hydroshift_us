"""Read only the frozen USGS ZIP slices. Project the evaluation window separately."""

import csv
import json
import os
import re
import socket
import sys
import zlib
from datetime import date, datetime, timezone
from hashlib import md5, sha256
from zipfile import ZIP_DEFLATED

from stage_07_evidence_audit import require
from stage_07_predictor_access import LOCAL_HEADER, decode_slice

MEMBER = re.compile(r"basin_dataset_public_v1p2/usgs_streamflow/(\d{2})/(\d{8})_streamflow_qc\.txt")
OBS_COLUMNS = ("gauge_id", "target_date_label", "discharge_ft3_s_text", "discharge_qc")
WINDOW = (date(1999, 4, 1), date(2014, 12, 31))


def no_external_requests():
    # Both the broker process and the isolated worker run with pinned code.
    # Reject Python IPv4 and IPv6 socket creation before an external client can connect.
    def guard(event, args):
        if event == "socket.__new__" and args[1] in (socket.AF_INET, socket.AF_INET6):
            raise PermissionError("External IP requests are outside the evaluation role.")
    sys.addaudithook(guard)
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            handle = socket.socket(family)
        except PermissionError:
            continue
        handle.close()
        raise RuntimeError("IP socket denial failed.")
    return {"python_ipv4_socket": "denied", "python_ipv6_socket": "denied"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def frozen_file(path, payload):
    """Publish an immutable private file without overwriting earlier evidence."""
    with path.open("xb") as handle:
        path.chmod(0o600)
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    path.chmod(0o400)
    require(path.stat().st_mode & 0o222 == 0, "Private evidence is writable.")


def receipt(path, value):
    frozen_file(path, (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode())


def approved_ranges(index, entries, size):
    directory = {row["member"]: row for row in index}
    require(len(directory) == len(index), "Duplicate CAMELS index names.")
    allowed = {}
    bounds = []
    for row in entries:
        name = row["member"]
        match = MEMBER.fullmatch(name)
        original = {key: value for key, value in row.items() if key not in ("gauge_id", "huc02")}
        require(match and match.groups() == (row["huc02"], row["gauge_id"])
                and directory.get(name) == original and name not in allowed
                and re.fullmatch(r"[0-9a-f]{8}", row["member_crc32"])
                and row["zip_flags"] == 0 and row["compression_method"] == ZIP_DEFLATED
                and not row["is_directory"] and row["member_bytes"] > 0
                and 0 <= row["local_header_offset"] < row["compressed_data_offset"]
                < row["compressed_data_end_exclusive"] <= row["next_local_header_or_directory_offset"] <= size
                and row["compressed_data_offset"] + row["compressed_bytes"] == row["compressed_data_end_exclusive"],
                "Unapproved outcome member, index entry or compressed range.")
        allowed[name] = row.copy()
        bounds.append((row["local_header_offset"], row["compressed_data_end_exclusive"]))
    require(all(end <= offset for (_, end), (offset, _) in zip(sorted(bounds), sorted(bounds)[1:])),
            "Approved outcome ranges overlap.")
    return allowed


class OutcomeBroker:
    def __init__(self, descriptor, allowed):
        self.descriptor = descriptor
        self.allowed = allowed
        self.accessed = set()

    def read(self, name, offset, count, on_access):
        if name not in self.allowed or name in self.accessed:
            raise PermissionError("The outcome role denies this member or repeated access.")
        entry = self.allowed[name]
        if (offset, count) != (entry["compressed_data_offset"], entry["compressed_bytes"]):
            raise PermissionError("The outcome role denies this compressed range.")
        start = entry["local_header_offset"]
        header = os.pread(self.descriptor, LOCAL_HEADER.size, start)
        require(len(header) == LOCAL_HEADER.size, "Truncated authorized member header.")
        sig, _, flags, method, _, _, crc, compressed, plain, namesize, extra = LOCAL_HEADER.unpack(header)
        require((sig, flags, method, crc, compressed, plain, extra) ==
                (b"PK\x03\x04", 0, ZIP_DEFLATED, int(entry["member_crc32"], 16), count,
                 entry["member_bytes"], entry["local_extra_field_bytes"])
                and start + LOCAL_HEADER.size + namesize + extra == offset
                and os.pread(self.descriptor, namesize, start + LOCAL_HEADER.size) == name.encode("ascii"),
                "Outcome ZIP header differs from the approved entry.")
        stamp = utc_now()
        on_access(stamp)
        self.accessed.add(name)
        packed = os.pread(self.descriptor, count, offset)
        require(len(packed) == count, "Truncated authorized compressed outcome member.")
        try:
            payload = decode_slice(packed, entry["member_bytes"], entry["member_crc32"])
        except (ValueError, zlib.error) as error:
            raise ValueError("Outcome member size, deflate stream or CRC differs.") from error
        return payload, {"outcome_member_access_at_utc": stamp, "compressed_sha256": sha256(packed).hexdigest(),
                         "raw_bytes": len(payload), "raw_sha256": sha256(payload).hexdigest()}


def verified_index(path, expected):
    blob = path.read_bytes()
    require(sha256(blob).hexdigest() == expected, "CAMELS index SHA-256 differs.")
    return json.loads(blob)


def verify_archive(raw, identity):
    observed_sha, observed_md5 = sha256(), md5(usedforsecurity=False)
    file_before = os.fstat(raw.fileno())
    require(file_before.st_size == identity["bytes"], "CAMELS archive size differs.")
    for block in iter(lambda: raw.read(4 * 1024 * 1024), b""):
        observed_sha.update(block)
        observed_md5.update(block)
    require((observed_sha.hexdigest(), observed_md5.hexdigest()) == (identity["sha256"], identity["md5"]),
            "CAMELS archive SHA-256 or MD5 differs.")
    check_archive_state(raw, file_before)
    return file_before


def check_archive_state(raw, expected):
    current = os.fstat(raw.fileno())
    require((current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) ==
            (expected.st_dev, expected.st_ino, expected.st_size, expected.st_mtime_ns),
            "CAMELS archive state changed while the broker held it open.")


def window_records(payload, gauge, window=WINDOW):
    seen = set()
    result = []
    for line in payload.decode("ascii").splitlines():
        if not line.strip():
            continue
        member_gauge, year, month, day, flow, flag = line.split()
        label = date(int(year), int(month), int(day))
        require(member_gauge == gauge and label not in seen, "Wrong gauge or ambiguous date in approved USGS member.")
        seen.add(label)
        if window[0] <= label <= window[1]:
            result.append((gauge, label.isoformat(), flow, flag))
    return sorted(result)


def extract(archive, index, proposal, allowlist_sha, destination, preflight_sha):
    """The only production extraction path, called after lock and live preflight."""
    entries = proposal["members"]
    require(len(entries) == len({row["gauge_id"] for row in entries}) == 24,
            "Outcome broker requires exactly 24 distinct approved members.")
    identity = proposal["archive_identity"]
    allowed = approved_ranges(verified_index(index, proposal["index_sha256"]), entries, identity["bytes"])
    manifest = []
    # A successful checksum pass reads the archive as opaque bytes without decoding any members.
    with archive.open("rb") as archive_stream:
        file_state = verify_archive(archive_stream, identity)
        destination.mkdir(mode=0o700, exist_ok=False)
        originals = destination / "raw_members"
        originals.mkdir(mode=0o700)
        activated = {"status": "active_for_exact_approved_members", "activated_at_utc": utc_now(),
                     "source_allowlist_sha256": allowlist_sha, "preflight_sha256": preflight_sha,
                     "authorized_members": len(allowed), "archive_identity": identity,
                     "index_sha256": proposal["index_sha256"],
                     "scoring_date_window": [d.isoformat() for d in WINDOW]}
        receipt(destination / "activation.json", activated)
        broker = OutcomeBroker(archive_stream.fileno(), allowed)
        window_path = destination / "windowed_observations.csv"
        with window_path.open("x", newline="", encoding="ascii") as stream:
            window_path.chmod(0o600)
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(OBS_COLUMNS)
            for ordinal, (name, row) in enumerate(allowed.items(), 1):
                def before_data(stamp):
                    receipt(destination / f"access_start_{ordinal:02d}.json",
                            {"first_payload_access_for_member_utc": stamp, "requested_member": row})
                payload, access = broker.read(name, row["compressed_data_offset"], row["compressed_bytes"], before_data)
                path = originals / f"{row['gauge_id']}.txt"
                frozen_file(path, payload)
                access = {**row, **access, "file": path.relative_to(destination).as_posix(), "crc_verified": True}
                receipt(destination / f"access_verified_{ordinal:02d}.json", access)
                window = window_records(payload, row["gauge_id"])
                writer.writerows(window)
                manifest.append({**access, "projected_records": len(window)})
            stream.flush()
            os.fsync(stream.fileno())
        window_path.chmod(0o400)
        check_archive_state(archive_stream, file_state)
    checksum_path = destination / "raw_outcome_checksums.json"
    receipt(checksum_path, {r["file"]: {k: r[k] for k in ("raw_sha256", "raw_bytes", "member_crc32")}
                            for r in manifest})
    result = {**activated, "status": "verified", "actual_members": len(manifest),
              "first_protected_outcome_access_at_utc": manifest[0]["outcome_member_access_at_utc"],
              "raw_outcome_checksums_sha256": sha256(checksum_path.read_bytes()).hexdigest(),
              "members": manifest, "windowed_rows": sum(row["projected_records"] for row in manifest),
              "windowed_observations_sha256": sha256(window_path.read_bytes()).hexdigest(),
              "unapproved_outcome_members_opened": 0, "external_acquisition_bytes": 0}
    receipt(destination / "extraction_manifest.json", result)
    return result
