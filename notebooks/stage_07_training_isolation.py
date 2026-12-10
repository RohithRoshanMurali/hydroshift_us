"""Build a private Linux filesystem root for each development worker."""

import ctypes
import errno
import os
import platform
import re
import stat
from pathlib import Path

UID = GID = 65534
CLONE_NEWNS = 0x00020000
MS_RDONLY, MS_NOSUID, MS_NODEV, MS_NOEXEC, MS_REMOUNT = 1, 2, 4, 8, 32
MS_BIND, MS_REC, MS_PRIVATE = 4096, 16384, 1 << 18
RUNTIME_TREES = ("/usr", "/bin", "/lib", "/lib64", "/opt/conda")
METADATA_TREES = ("/etc", "/sys")
PROC_FILES = (
    "/proc/cpuinfo", "/proc/meminfo", "/proc/stat", "/proc/version", "/proc/devices",
    "/proc/self/status", "/proc/self/maps",
)
DEVICE_FILES = ("/dev/null", "/dev/zero", "/dev/random", "/dev/urandom")
C_ESCAPE = re.compile(r"\\([0-7]{3})")


def runtime_submounts(mountinfo, roots):
    """Preserve separately mounted runtime files without admitting other host trees."""
    selected = set()
    for line in mountinfo.splitlines():
        escaped = line.split()[4]
        mountpoint = Path(C_ESCAPE.sub(lambda match: chr(int(match[1], 8)), escaped))
        if any(root in mountpoint.parents for root in roots):
            selected.add(mountpoint)
    return sorted(selected, key=lambda path: (len(path.parts), str(path)))


def restrict(stage, jail):
    if platform.system() != "Linux" or platform.machine() != "x86_64" or os.geteuid() != 0:
        raise RuntimeError("Isolation requires the approved x86-64 Linux Colab launcher with privilege drop.")
    if jail.parent != stage or jail.is_symlink() or any(jail.iterdir()):
        raise RuntimeError("The private filesystem root must be an empty directory in the worker stage.")
    libc = ctypes.CDLL(None, use_errno=True)
    # Capture the original mount inventory before creating any worker mounts.
    original_mounts = Path("/proc/self/mountinfo").read_text()
    original_namespace = os.readlink("/proc/self/ns/mnt")

    def checked(value):
        if value != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))

    def mount(source, target, flags):
        try:
            checked(libc.mount(os.fsencode(source) if source is not None else None,
                               os.fsencode(target), None, ctypes.c_ulong(flags), None))
        except OSError as error:
            operation = "bind" if source is not None else "mount flag change"
            subject = source if source is not None else target
            error_name = errno.errorcode.get(error.errno, str(error.errno))
            raise RuntimeError(f"Isolated {operation} failed for {subject} with {error_name}.") from error

    def bind(source, flags):
        source = Path(source)
        target = jail / source.relative_to("/")
        if not target.resolve().is_relative_to(jail):
            raise RuntimeError("A worker mount target resolves outside its private root.")
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            target.mkdir(exist_ok=True)
        elif not target.exists():
            target.touch(exist_ok=False)
        mount(source, target, MS_BIND)
        mount(None, target, MS_BIND | MS_REMOUNT | flags)
        expected_readonly = bool(flags & MS_RDONLY)
        if bool(os.statvfs(target).f_flag & os.ST_RDONLY) != expected_readonly:
            raise RuntimeError("The worker mount did not retain its expected read-only or writable state.")

    checked(libc.unshare(CLONE_NEWNS))
    private_namespace = os.readlink("/proc/self/ns/mnt")
    if private_namespace == original_namespace:
        raise RuntimeError("The training process did not enter a new mount namespace.")
    mount(None, Path("/"), MS_REC | MS_PRIVATE)
    # Bind no project paths. Expose only the runtime subtree,
    # system identification files, devices and the staged development role.
    readonly = MS_RDONLY | MS_NOSUID | MS_NODEV
    runtime_roots = tuple(Path(name) for name in RUNTIME_TREES if Path(name).is_dir())
    metadata_roots = tuple(Path(name) for name in METADATA_TREES if Path(name).is_dir())
    # Reattach injected dependency mounts only under executable/library trees.
    # Metadata trees are single binds and deliberately omit host submounts.
    for source in (*runtime_roots, *runtime_submounts(original_mounts, runtime_roots), *metadata_roots):
        if source.resolve().is_relative_to("/content"):
            raise RuntimeError("A runtime mount points into the Colab workspace.")
        bind(source, readonly)
    for source in map(Path, PROC_FILES):
        if source.is_file():
            bind(source, readonly | MS_NOEXEC)
    for source in map(Path, DEVICE_FILES):
        if source.exists():
            if not stat.S_ISCHR(source.stat().st_mode):
                raise RuntimeError("An approved device path is not a character device.")
            bind(source, MS_NOSUID | MS_NOEXEC)
    for name in ("code", "input"):
        bind(stage / name, readonly)
    bind(stage / "output", MS_NOSUID | MS_NODEV | MS_NOEXEC)
    (jail / "tmp").symlink_to(stage / "output/tmp", target_is_directory=True)

    # Only the harmless stdin and log streams survive the chroot. The next
    # Python code path has no host directory descriptor or mount privileges.
    for fd in os.listdir("/proc/self/fd"):
        if int(fd) > 2:
            try:
                os.close(int(fd))
            except OSError as error:
                if error.errno != errno.EBADF:
                    raise
    os.chroot(jail)
    os.chdir(stage / "code")
    checked(libc.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    os.setgroups([])
    os.setresgid(GID, GID, GID)
    os.setresuid(UID, UID, UID)
    if (os.getresuid() != (UID, UID, UID) or os.getresgid() != (GID, GID, GID) or os.getgroups()
            or Path("/content/drive").exists()):
        raise RuntimeError("Training worker privilege drop or filesystem separation failed.")
    return {"mechanism": "private_mount_namespace_chroot", "private_mount_namespace": True,
            "drive_present": False, "uid": UID, "gid": GID}


def prove_denial(path, flags):
    """Open with no payload operation and require denial or absence in the jail."""
    try:
        fd = os.open(path, flags | os.O_CLOEXEC)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOENT):
            return errno.errorcode[error.errno]
        raise
    os.close(fd)
    raise RuntimeError("An isolation challenge unexpectedly acquired a file descriptor.")


def verify_worker(stage, boundary):
    if (boundary["mechanism"] != "private_mount_namespace_chroot"
            or os.getresuid() != (UID, UID, UID) or os.getresgid() != (GID, GID, GID)
            or os.getgroups() or Path("/content/drive").exists()):
        raise RuntimeError("Worker entry requires the verified unprivileged filesystem root.")
    if any(Path("/dev").glob("nvidia*")):
        raise RuntimeError("The approved CPU training root contains an NVIDIA device.")
    if any(not (os.statvfs(stage / name).f_flag & os.ST_RDONLY) for name in ("code", "input")):
        raise RuntimeError("The staged code or inputs are not mounted read-only.")
    status = dict(line.split(":\t", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":\t" in line)
    if status["NoNewPrivs"] != "1" or int(status["CapEff"], 16) != 0:
        raise RuntimeError("The training worker retained privileges.")


def verify(stage, paths):
    source = stage / "input/isolation_canary.txt"
    if source.read_text() != "development-only\n":
        raise RuntimeError("The staged input is unreadable or changed.")
    challenge = stage / "output/write_test"
    challenge.write_text("output-only\n")
    if challenge.read_text() != "output-only\n":
        raise RuntimeError("The approved output directory is not writable.")
    challenge.unlink()
    denials = {name: prove_denial(path, os.O_RDONLY) for name, path in paths.items()}
    denials["staged_input_write"] = prove_denial(source, os.O_WRONLY)
    denials["staged_code_write"] = prove_denial(Path(__file__), os.O_WRONLY)
    return {"uid": os.getuid(), "gid": os.getgid(), "no_new_privs": True, "effective_capabilities": 0,
            "approved_input_read": True, "approved_output_write": True, "denials": denials,
            "gpu_device_nodes_present": False,
            "protected_series_payload_reads": 0, "protected_predictor_payload_reads": 0}
