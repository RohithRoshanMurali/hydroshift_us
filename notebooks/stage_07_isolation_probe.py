"""Probe Colab isolation capabilities without staging data or starting training."""

import ctypes
import errno
import importlib.metadata
import json
import os
import platform
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "data/interim/stage_07_final_development_v1"
LIBC = ctypes.CDLL(None, use_errno=True)


def result(call):
    try:
        return {"status": "available", "result": call()}
    except OSError as error:
        return {"status": "unavailable", "errno": error.errno, "error": errno.errorcode.get(error.errno, str(error))}


def checked(code):
    if code < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return code


def access(path, flags):
    fd = os.open(path, flags | os.O_CLOEXEC)
    os.close(fd)
    return "opened_without_reading_payload"


def landlock():
    LIBC.syscall.restype = ctypes.c_long
    return checked(LIBC.syscall(ctypes.c_long(444), None, 0, 1))


def chroot_fixture():
    with TemporaryDirectory(dir="/content", prefix="hydroshift_probe_") as folder:
        jail = Path(folder) / "jail"
        jail.mkdir(mode=0o755)
        (Path(folder) / "outside").touch()
        (jail / "inside").touch()
        pid = os.fork()
        if pid == 0:
            try:
                os.chroot(jail)
                os.chdir("/")
                os.setgroups([])
                os.setresgid(65534, 65534, 65534)
                os.setresuid(65534, 65534, 65534)
                checked(LIBC.prctl(38, 1, 0, 0, 0))
                assert Path("/inside").is_file() and not (Path(folder) / "outside").exists()
                os._exit(0)
            except BaseException:
                os._exit(1)
        _, status = os.waitpid(pid, 0)
        return {"status": "passed" if status == 0 else "failed", "wait_status": status}


def namespace_and_bind():
    CLONE_NEWNS = 0x00020000
    MS_REC, MS_PRIVATE, MS_BIND = 16384, 1 << 18, 4096
    namespace = result(lambda: checked(LIBC.unshare(CLONE_NEWNS)))
    if namespace["status"] != "available":
        return {"mount_namespace": namespace}
    propagation = result(lambda: checked(LIBC.mount(None, b"/", None, ctypes.c_ulong(MS_REC | MS_PRIVATE), None)))
    report = {"mount_namespace": namespace, "private_mount_propagation": propagation}
    if propagation["status"] != "available":
        return report
    with TemporaryDirectory(dir="/content", prefix="hydroshift_probe_") as folder:
        target = Path(folder) / "bound"
        target.touch()
        bind = result(lambda: checked(LIBC.mount(b"/dev/nvidiactl", os.fsencode(target), None,
                                                 ctypes.c_ulong(MS_BIND), None)))
        report["bind_nvidia_control"] = bind
        if bind["status"] == "available":
            try:
                report["bound_nvidia_control"] = result(lambda: access(target, os.O_RDWR))
            finally:
                checked(LIBC.umount2(os.fsencode(target), 2))
    return report


def device_nodes():
    def make_and_open(source, target):
        device = source.stat()
        if not stat.S_ISCHR(device.st_mode):
            raise OSError(errno.ENODEV, "Expected an NVIDIA character device.")
        os.mknod(target, stat.S_IFCHR | 0o600, device.st_rdev)
        return access(target, os.O_RDWR)

    with TemporaryDirectory(dir="/content", prefix="hydroshift_probe_") as folder:
        report = {}
        for name in ("nvidiactl", "nvidia-uvm", "nvidia0"):
            source, target = Path("/dev") / name, Path(folder) / name
            report[name] = {"original": result(lambda: access(source, os.O_RDWR)),
                            "private_node": result(lambda: make_and_open(source, target))}
        return report


def unprivileged_drive():
    os.setgroups([])
    os.setresgid(65534, 65534, 65534)
    os.setresuid(65534, 65534, 65534)
    checked(LIBC.prctl(38, 1, 0, 0, 0))
    pin = DEST / "implementation.json"
    return {"effective_uid": os.geteuid(),
            "harmless_implementation_receipt": result(lambda: access(pin, os.O_RDONLY)),
            "nvidia_control": result(lambda: access(Path("/dev/nvidiactl"), os.O_RDWR))}


def run_child(role):
    proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child", role],
                          cwd="/content", capture_output=True, text=True, check=False)
    if proc.returncode:
        return {"status": "probe_error", "returncode": proc.returncode, "detail": proc.stderr.strip().splitlines()[-3:]}
    return json.loads(proc.stdout)


def main():
    if platform.system() != "Linux" or platform.machine() != "x86_64" or os.geteuid() != 0:
        raise SystemExit("Use the mounted x86-64 Colab runtime.")
    if (DEST / "active_final_training").exists() or any((DEST / "slots").iterdir()):
        raise SystemExit("A training attempt is active or has started slots. Preserve the ledger and stop.")
    try:
        nvidia = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.free",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True, check=False)
        gpu_tool = {"returncode": nvidia.returncode, "stdout": nvidia.stdout.strip(), "stderr": nvidia.stderr.strip()}
    except FileNotFoundError:
        gpu_tool = {"returncode": None, "stderr": "nvidia-smi is unavailable"}
    packages = {}
    for name in ("numpy", "torch", "xgboost", "PyYAML"):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    checks = {"landlock_abi": result(landlock), "chroot_fixture": chroot_fixture(),
              "private_mount": run_child("namespace"), "gpu_device_nodes": run_child("nodes"),
              "unprivileged_drive_access": run_child("drive")}
    receipt = {"status": "isolation_capabilities_observed", "python": platform.python_version(),
               "platform": platform.platform(), "packages": packages, "nvidia": gpu_tool,
               "checks": checks, "training_slots_started": 0,
               "protected_predictor_or_outcome_payloads_read": 0}
    directory = DEST / "isolation_capability_probes"
    directory.mkdir(exist_ok=True, mode=0o700)
    name = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}.json"
    path = directory / name
    with path.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps({**receipt, "receipt": str(path.relative_to(ROOT))}, indent=2, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        probes = {"namespace": namespace_and_bind, "nodes": device_nodes, "drive": unprivileged_drive}
        print(json.dumps(probes[sys.argv[2]]()))
    else:
        main()
