"""Run with %run after mounting Drive in Colab. Exposes PROJECT_ROOT and CONFIG."""

import os
import platform
import shutil
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path("/content/drive/MyDrive/My_Projects/Repositories/hydroshift_us")
required_dirs = """
agent_state agents/prompts app configs data/external data/interim data/processed
data/raw/camels data/raw/pardig data/splits docs/literature docs/reports experiments
models notebooks outputs/figures outputs/logs outputs/metrics outputs/precipitation_qc
outputs/predictions outputs/tables src/data src/evaluation src/features src/models
src/visualization tests
""".split()
required_files = """
AGENTS.md PROJECT_STATE.md DECISIONS.md ARTIFACTS.md README.md requirements.txt
.gitignore configs/project.yaml
""".split()

print("Drive project:", PROJECT_ROOT)
missing = [p for p in required_dirs if not (PROJECT_ROOT / p).is_dir()]
missing.extend(p for p in required_files if not (PROJECT_ROOT / p).is_file())
if missing:
    raise FileNotFoundError("Missing project paths: " + ", ".join(missing))

print("Python:", platform.python_version())
print("Available logical CPUs:", len(os.sched_getaffinity(0)))
ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
print(f"Runtime RAM: {ram / 2**30:.1f} GiB")
print(f"Temporary /content disk free: {shutil.disk_usage('/content').free / 2**30:.1f} GiB")
gpu_tool = shutil.which("nvidia-smi")
if gpu_tool:
    gpu = subprocess.run(
        [gpu_tool, "--query-gpu=name", "--format=csv,noheader"],
        capture_output=True, text=True, check=False,
    )
    print("NVIDIA GPU:", gpu.stdout.strip() or gpu.stderr.strip() or "none reported")
else:
    print("NVIDIA GPU: none detected")

try:
    print("Required package PyYAML:", version("PyYAML"))
    import yaml
except (PackageNotFoundError, ImportError) as err:
    raise RuntimeError("PyYAML is required to read configs/project.yaml.") from err

CONFIG = yaml.safe_load((PROJECT_ROOT / "configs/project.yaml").read_text())
if (CONFIG["project"], CONFIG["framework_version"]) != ("HydroShift-US", "3.0"):
    raise ValueError("Expected the HydroShift-US framework 3.0 configuration.")
for relative_path in CONFIG["paths"].values():
    path = Path(relative_path)
    if path.is_absolute() or ".." in path.parts or not (PROJECT_ROOT / path).is_dir():
        raise ValueError(f"Invalid configured project directory: {path}")

with TemporaryDirectory(dir=PROJECT_ROOT / "docs") as probe:
    test_file = Path(probe) / "probe.txt"
    test_file.write_bytes(b"HydroShift-US startup")
    if test_file.read_bytes() != b"HydroShift-US startup":
        raise OSError("Drive write/read check failed.")

print("Startup passed: 27 directories, 8 foundation files, configuration and Drive read/write.")
