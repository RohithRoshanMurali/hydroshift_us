"""Exact CAMELS slice broker and synthetic filesystem isolation preflight."""

import ctypes
import json
import os
import struct
import sys
import zlib
from contextlib import contextmanager
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from stage_07_evidence_audit import require
from stage_07_metadata_plan import FORCING

LOCAL_HEADER = struct.Struct("<4s5H3I2H")
WORKER_UID = 65534


@contextmanager
def verified_archive(archive, archive_identity, index, index_sha, allowed):
    """Verify a raw archive handle and index before granting any member access."""
    index_bytes = index.read_bytes()
    require(sha256(index_bytes).hexdigest() == index_sha, "Archive index SHA-256 differs.")
    entries = json.loads(index_bytes)
    index_by_name = {record["member"]: record for record in entries}
    require(len(index_by_name) == len(entries), "Archive index contains duplicate member names.")
    with archive.open("rb") as raw:
        state = os.fstat(raw.fileno())
        require(state.st_size == archive_identity["bytes"]
                and file_digest(raw, "sha256").hexdigest() == archive_identity["sha256"],
                "Raw archive identity differs.")
        yield DaymetSlices(raw.fileno(), state.st_size, index_by_name, allowed)


class DaymetSlices:
    def __init__(self, descriptor, archive_size, index, allowed):
        self.descriptor = descriptor
        self.allowed = {entry["member"]: entry for entry in allowed}
        require(len(self.allowed) == len(allowed), "Duplicate Daymet allowance.")
        for member, entry in self.allowed.items():
            expected = {key: value for key, value in entry.items() if key != "huc02"}
            require(FORCING.fullmatch(member) and index.get(member) == expected
                    and 0 <= entry["local_header_offset"] < entry["compressed_data_offset"]
                    < entry["compressed_data_end_exclusive"] <= archive_size
                    and entry["compressed_data_offset"] + entry["compressed_bytes"] == entry["compressed_data_end_exclusive"]
                    and entry["compression_method"] == ZIP_DEFLATED and entry["zip_flags"] == 0
                    and not entry["is_directory"] and entry["member_bytes"] > 0,
                    "Invalid Daymet allowance or compressed range.")
        self.receipts = []

    def read(self, name, start, size):
        if not FORCING.fullmatch(name) or name not in self.allowed:
            raise PermissionError("The named CAMELS member is outside the predictor role.")
        entry = self.allowed[name]
        if (start, size) != (entry["compressed_data_offset"], entry["compressed_bytes"]):
            raise PermissionError("The requested byte range is outside the predictor role.")
        offset = entry["local_header_offset"]
        header = os.pread(self.descriptor, LOCAL_HEADER.size, offset)
        require(len(header) == LOCAL_HEADER.size, "Truncated local ZIP header.")
        signature, _, flags, method, _, _, crc, compressed, plain, name_size, extra = LOCAL_HEADER.unpack(header)
        require((signature, flags, method, crc, compressed, plain, extra) ==
                (b"PK\x03\x04", 0, ZIP_DEFLATED, int(entry["member_crc32"], 16), size,
                 entry["member_bytes"], entry["local_extra_field_bytes"])
                and offset + LOCAL_HEADER.size + name_size + extra == start
                and os.pread(self.descriptor, name_size, offset + LOCAL_HEADER.size) == name.encode("ascii"),
                "Local ZIP header differs from the approved Daymet entry.")
        packed = os.pread(self.descriptor, size, start)
        require(len(packed) == size, "Truncated approved Daymet slice.")
        self.receipts.append({"member": name, "compressed_offset": start, "compressed_bytes": size,
                              "compressed_sha256": sha256(packed).hexdigest()})
        return packed


def decode_slice(packed, expected_size, expected_crc):
    decoder = zlib.decompressobj(-zlib.MAX_WBITS)
    payload = decoder.decompress(packed, expected_size + 1)
    require(len(payload) == expected_size and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail
            and f"{zlib.crc32(payload):08x}" == expected_crc.lower(), "Daymet ZIP payload failed size or CRC.")
    return payload


def run_confined(jail, worker):
    """Run the preloaded worker with only one filesystem root and no host file descriptors."""
    require(sys.platform == "linux" and os.geteuid() == 0,
            "Filesystem isolation preflight requires Linux with chroot and UID-drop permissions.")
    libc = ctypes.CDLL(None, use_errno=True)
    reader, writer = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            for fd in os.listdir("/proc/self/fd"):
                fd = int(fd)
                if fd != writer:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            os.chroot(jail)
            os.chdir("/")
            os.setgroups([])
            os.setgid(WORKER_UID)
            os.setuid(WORKER_UID)
            require(libc.prctl(38, 1, 0, 0, 0) == 0, "Could not enable no-new-privileges.")
            require(os.getuid() == os.geteuid() == WORKER_UID and os.getgroups() == [],
                    "Worker did not drop elevated permissions.")
            os.umask(0o077)
            os.environ.clear()
            worker()
            os.write(writer, b"passed")
            os._exit(0)
        except BaseException as error:
            os.write(writer, f"{type(error).__name__}: {error}".encode()[:1024])
            os._exit(1)
    os.close(writer)
    try:
        result = os.read(reader, 1024).decode(errors="replace")
    finally:
        os.close(reader)
        _, status = os.waitpid(child, 0)
    require(status == 0 and result == "passed", f"Confined worker failed: {result}")


def create_jail(parent, name):
    jail = parent / name
    jail.mkdir(mode=0o755)
    jail.chmod(0o755)
    incoming = jail / "input"
    incoming.mkdir(mode=0o755)
    incoming.chmod(0o755)
    output = jail / "out"
    output.mkdir(mode=0o700)
    os.chown(output, WORKER_UID, WORKER_UID)
    return jail


def decoder_worker():
    entries = json.loads(Path("/input/entries.json").read_bytes())
    for gauge, size, crc in entries:
        packed = Path(f"/input/{gauge}.deflate").read_bytes()
        with Path(f"/out/{gauge}.daymet").open("xb") as destination:
            destination.write(decode_slice(packed, size, crc))


def extract_daymet(archive, index, scope, directory):
    """Materialize only the pinned Daymet entries after the live access preflight."""
    directory.mkdir(mode=0o700)
    with TemporaryDirectory(prefix="hydroshift_daymet_") as temp:
        jail = create_jail(Path(temp), "predictor")
        metadata = []
        with verified_archive(archive, scope["archive_identity"], index, scope["index_sha256"], scope["daymet"]) as broker:
            for entry in scope["daymet"]:
                gauge = FORCING.fullmatch(entry["member"])[2]
                packed = broker.read(entry["member"], entry["compressed_data_offset"], entry["compressed_bytes"])
                staged = jail / "input" / f"{gauge}.deflate"
                staged.write_bytes(packed)
                staged.chmod(0o444)
                metadata.append((gauge, entry["member_bytes"], entry["member_crc32"]))
            receipts = broker.receipts
        index_file = jail / "input" / "entries.json"
        index_file.write_text(json.dumps(metadata), encoding="ascii")
        index_file.chmod(0o444)
        run_confined(jail, decoder_worker)
        for (gauge, length, crc), receipt in zip(metadata, receipts, strict=True):
            data = (jail / "out" / f"{gauge}.daymet").read_bytes()
            require(len(data) == length and f"{zlib.crc32(data):08x}" == crc,
                    "Confined Daymet extraction failed read-back.")
            path = directory / f"{gauge}.daymet"
            with path.open("xb") as stream:
                stream.write(data)
            receipt.update(gauge_id=gauge, bytes=length, sha256=sha256(data).hexdigest(), member_crc32=crc)
    return receipts


def expect(error, action):
    try:
        action()
    except error:
        return
    raise AssertionError(f"Expected {error.__name__} from an invalid archive or filesystem request.")


def synthetic_preflight(*, live):
    allowed = "basin_dataset_public_v1p2/basin_mean_forcing/daymet/01/01000000_lump_cida_forcing_leap.txt"
    disallowed = "basin_dataset_public_v1p2/usgs_streamflow/01/01000000_streamflow_qc.txt"
    other = allowed.replace("01000000", "01000001")
    with TemporaryDirectory(prefix="hydroshift_access_test_") as scratch:
        root = Path(scratch)
        archive = root / "mixed.zip"
        with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zipped:
            zipped.writestr(allowed, b"synthetic daymet predictor")
            zipped.writestr(disallowed, b"synthetic protected member")
            zipped.writestr(other, b"synthetic out-of-scope predictor")
        entries = []
        with ZipFile(archive) as zipped, archive.open("rb") as raw:
            for item in zipped.infolist():
                raw.seek(item.header_offset)
                *_, name_size, extra = LOCAL_HEADER.unpack(raw.read(LOCAL_HEADER.size))
                start = item.header_offset + LOCAL_HEADER.size + name_size + extra
                entries.append({"member": item.filename, "local_header_offset": item.header_offset,
                                "local_extra_field_bytes": extra, "compressed_data_offset": start,
                                "compressed_data_end_exclusive": start + item.compress_size,
                                "compressed_bytes": item.compress_size, "compression_method": item.compress_type,
                                "zip_flags": item.flag_bits, "is_directory": False, "member_bytes": item.file_size,
                                "member_crc32": f"{item.CRC:08x}"})
        index = root / "index.json"
        serialized = json.dumps(entries).encode()
        index.write_bytes(serialized)
        archive_data = archive.read_bytes()
        index_sha = sha256(serialized).hexdigest()
        identity = {"bytes": len(archive_data), "sha256": sha256(archive_data).hexdigest()}
        start, size = (entries[0][k] for k in ("compressed_data_offset", "compressed_bytes"))
        with verified_archive(archive, identity, index, index_sha, entries[:1]) as broker:
            for name in (other, disallowed, "../" + allowed, "/" + allowed, "*", ""):
                expect(PermissionError, lambda: broker.read(name, start, size))
            expect(PermissionError, lambda: broker.read(allowed, start + 1, size - 1))
            expect(PermissionError, lambda: broker.read(allowed, 0, len(archive_data)))
            require(not broker.receipts and not hasattr(broker, "extractall"), "Archive policy exposed an unsafe operation.")
            packed = broker.read(allowed, start, size)
            require(decode_slice(packed, entries[0]["member_bytes"], entries[0]["member_crc32"]) == b"synthetic daymet predictor"
                    and broker.receipts[0]["compressed_sha256"] == sha256(packed).hexdigest(),
                    "Daymet access receipt differs from the selected bytes.")
        def verify_scope(archive_sha, index_hash, member_entries):
            with verified_archive(archive, {**identity, "sha256": archive_sha}, index, index_hash, member_entries):
                pass

        expect(ValueError, lambda: verify_scope("0" * 64, index_sha, entries[:1]))
        expect(ValueError, lambda: verify_scope(identity["sha256"], "0" * 64, entries[:1]))
        expect(ValueError, lambda: verify_scope(identity["sha256"], index_sha, entries[1:2]))
        os_tests = 0
        if live:
            scope = {"archive_identity": identity, "index_sha256": index_sha, "daymet": entries[:1]}
            receipts = extract_daymet(archive, index, scope, root / "decoded")
            require(len(receipts) == 1 and receipts[0]["sha256"] == sha256(b"synthetic daymet predictor").hexdigest(),
                    "Synthetic extraction did not use the exact approved member.")
            predictor = create_jail(root, "predictor")
            other_role = create_jail(root, "separate_role")
            permitted = predictor / "input" / "permitted"
            permitted.write_text("synthetic predictor")
            permitted.chmod(0o444)
            inaccessible = other_role / "input" / "sealed"
            inaccessible.write_text("synthetic isolated outcome")

            def probe():
                require(Path("/input/permitted").read_text() == "synthetic predictor", "Predictor input is inaccessible.")
                Path("/out/receipt").write_text("verified")
                for path in (archive, inaccessible, Path("/proc/self/root") / archive.relative_to("/")):
                    expect(FileNotFoundError, path.read_bytes)
                expect(PermissionError, lambda: Path("/input/new").write_text("forbidden"))
                expect(PermissionError, lambda: os.setuid(0))

            run_confined(predictor, probe)
            require((predictor / "out" / "receipt").read_text() == "verified", "Isolation receipt is missing.")
            os_tests = 7
    return {"scope": "synthetic_mixed_archive_only", "archive_policy_checks": 13,
            "linux_isolation_checks": os_tests, "protected_series_opened": 0}
