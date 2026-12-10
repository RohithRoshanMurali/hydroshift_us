"""Check the Colab CUDA environment in a fresh process without scientific fits."""

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import gettempdir

os.environ["CUBLAS_WORKSPACE_CONFIG"] = ":4096:8"
os.environ["NVIDIA_TF32_OVERRIDE"] = "0"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def command(args):
    if shutil.which(args[0]) is None:
        return None
    result = subprocess.run(args, text=True, capture_output=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else result.stderr.strip()


def pin_runtime():
    import numpy as np
    import torch

    torch.set_num_threads(min(2, os.cpu_count() or 1))
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    torch.set_float32_matmul_precision("highest")
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.set_default_dtype(torch.float32)

    cpu_info = Path("/proc/cpuinfo")
    models = {line.split(":", 1)[1].strip() for line in cpu_info.read_text().splitlines()
              if line.startswith("model name")} if cpu_info.is_file() else set()
    host = {"cpu_model": sorted(models) or [platform.processor()], "logical_cores": os.cpu_count(),
            "affinity_logical_cores": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
            "host_ram_bytes": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"),
            "temp_free_bytes": shutil.disk_usage(gettempdir()).free}
    runtime = {"python": platform.python_version(), "os": platform.platform(), "libc": list(platform.libc_ver()),
               "torch": str(torch.__version__), "numpy": np.__version__, "cuda_build": torch.version.cuda,
               "cudnn": torch.backends.cudnn.version(), "threads": torch.get_num_threads(),
               "interop_threads": torch.get_num_interop_threads(), "float32_matmul_precision": torch.get_float32_matmul_precision(),
               "cuda_workspace_config": os.environ["CUBLAS_WORKSPACE_CONFIG"],
               "cuda_matmul_tf32": torch.backends.cuda.matmul.allow_tf32, "cudnn_tf32": torch.backends.cudnn.allow_tf32,
               "cudnn_benchmark": torch.backends.cudnn.benchmark, "cudnn_deterministic": torch.backends.cudnn.deterministic,
               "deterministic_algorithms": torch.are_deterministic_algorithms_enabled(),
               "nvidia_tf32_override": os.environ["NVIDIA_TF32_OVERRIDE"],
               "torch_build": torch.__config__.show(), "nvcc": command(["nvcc", "--version"]),
               "nvidia_driver": command(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"])}
    available = torch.cuda.is_available() and torch.cuda.device_count() == 1
    gpu = None
    if available:
        props = torch.cuda.get_device_properties(0)
        free, total = torch.cuda.mem_get_info(0)
        gpu = {"model": props.name, "compute_capability": [props.major, props.minor],
               "total_vram_bytes": total, "free_vram_bytes": free}
    return {"host": host, "runtime": runtime, "gpu": gpu,
            "visible_cuda_devices": torch.cuda.device_count()}


def environment_identity(receipt):
    return {"runtime": receipt["runtime"], "cpu": receipt["host"]["cpu_model"],
            "logical_cores": receipt["host"]["logical_cores"], "gpu": {
                key: receipt["gpu"][key] for key in ("model", "compute_capability", "total_vram_bytes")}}


def smoke_test():
    import torch
    from src.models.development_lstm import RegionalLSTM, optimizer_for, training_step

    runs = []
    for _ in range(2):
        torch.manual_seed(20261209)
        model = RegionalLSTM().to("cuda")
        optimizer = optimizer_for(model)
        weather = torch.full((256, 90, 5), 0.25, dtype=torch.float32, device="cuda")
        terrain = torch.ones((256, 2), dtype=torch.float32, device="cuda")
        target = weight = torch.ones((256, 1), dtype=torch.float32, device="cuda")
        assert sum(parameter.numel() for parameter in model.parameters()) == 20569
        loss = training_step(model, optimizer, weather, terrain, target, weight)
        model.eval()
        with torch.no_grad():
            result = model(weather, terrain)
        assert result.shape == (256, 1) and result.dtype == torch.float32 and result.isfinite().all()
        runs.append((result.cpu(), loss.cpu(), *(p.detach().cpu() for p in model.parameters())))
    assert all(torch.equal(a, b) for a, b in zip(*runs, strict=True)), "CUDA smoke test is non-deterministic."
    return {"parameter_count": 20569, "weather_shape": [256, 90, 5], "static_shape": [256, 2],
            "target_shape": [256, 1], "deterministic_synthetic_steps": 2, "scientific_fits": 0}


def run():
    receipt = pin_runtime()
    gpu = receipt["gpu"]
    if gpu is None or gpu["free_vram_bytes"] < 8 * 1024**3 or not receipt["runtime"]["cudnn"]:
        return {**receipt, "status": "blocked", "reason": "Need one CUDA GPU with cuDNN and at least 8 GiB free VRAM."}
    try:
        return {**receipt, "status": "passed", "synthetic_verification": smoke_test()}
    except (AssertionError, RuntimeError) as error:
        return {**receipt, "status": "blocked", "reason": f"{type(error).__name__}: {error}"}


if __name__ == "__main__":
    receipt = run()
    rendered = json.dumps(receipt, indent=2, sort_keys=True)
    destination = ROOT / "outputs/tables/stage_06_lstm_v1"
    destination.mkdir(parents=True, exist_ok=True)
    # Keep the initial passed environment pin when preflight is run again.
    path = destination / "gpu_preflight.json"
    if path.exists() and json.loads(path.read_bytes())["status"] == "passed":
        path = destination / "gpu_preflight_latest.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(rendered + "\n", encoding="utf-8")
    temporary.replace(path)
    print(rendered)
    print(path)
