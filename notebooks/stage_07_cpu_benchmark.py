"""Pin the Stage 07 CPU backend and benchmark the frozen LSTM on synthetic inputs."""

import os
import platform
import resource
import shutil
from hashlib import sha256
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from time import perf_counter

THREADS = 2
WARMUP_BATCHES = 2
TIMED_BATCHES = 12


def cpu_identity():
    import numpy as np
    import torch
    import xgboost
    import yaml

    from src.data.development_profile import require

    torch.set_num_threads(THREADS)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    torch.set_default_dtype(torch.float32)
    torch.set_float32_matmul_precision("highest")
    torch.backends.mkldnn.deterministic = True
    affinity = len(os.sched_getaffinity(0))
    require(affinity >= THREADS and torch.get_num_threads() == THREADS
            and torch.get_num_interop_threads() == 1 and torch.are_deterministic_algorithms_enabled()
            and torch.get_default_dtype() == torch.float32 and os.environ.get("CUDA_VISIBLE_DEVICES") == "",
            "The CPU worker does not have the approved deterministic two-thread float32 setup.")
    cpu = sorted({row.split(":", 1)[1].strip() for row in Path("/proc/cpuinfo").read_text().splitlines()
                  if row.startswith("model name")})
    return {"device": "cpu", "architecture": platform.machine(), "platform": platform.platform(),
            "libc": list(platform.libc_ver()), "cpu_model": cpu, "affinity_cpu_count": affinity,
            "python": platform.python_version(), "numpy": np.__version__, "torch": str(torch.__version__),
            "xgboost": xgboost.__version__, "yaml": yaml.__version__, "torch_build": torch.__config__.show(),
            "threads": torch.get_num_threads(), "interop_threads": torch.get_num_interop_threads(),
            "thread_environment": {key: os.environ.get(key) for key in
                                   ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_DYNAMIC", "MKL_DYNAMIC")},
            "deterministic_algorithms": torch.are_deterministic_algorithms_enabled(),
            "mkldnn_enabled": torch.backends.mkldnn.enabled,
            "mkldnn_deterministic": torch.backends.mkldnn.deterministic,
            "float32_matmul_precision": torch.get_float32_matmul_precision(),
            "default_dtype": str(torch.get_default_dtype()), "cuda_enabled_for_worker": False}


def available_resources(temp_path=None):
    mem = next(line for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:"))
    return {"available_host_ram_bytes": int(mem.split()[1]) * 1024,
            "total_host_ram_bytes": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"),
            "free_temp_bytes": shutil.disk_usage(temp_path or gettempdir()).free}


def parameter_digest(model):
    digest = sha256()
    for name, parameter in model.state_dict().items():
        digest.update(name.encode() + b"\0" + parameter.detach().cpu().numpy().astype("<f4").tobytes())
    return digest.hexdigest()


def benchmark(spec):
    import torch

    from src.data.development_profile import require
    from src.models.development_baselines import basin_weights
    from src.models.development_lstm import RegionalLSTM, optimizer_for, training_step

    seed, batch = spec["seed"], spec["batch_size"]
    rng = torch.Generator(device="cpu").manual_seed(seed + 1)
    weather = torch.randn((batch, spec["history_days"], 5), generator=rng, dtype=torch.float32)
    terrain = torch.randn((batch, 2), generator=rng, dtype=torch.float32)
    target = torch.rand((batch, 1), generator=rng, dtype=torch.float32)
    gauges = [f"synthetic_{i % 27:02d}" for i in range(batch)]
    weights, counts = basin_weights(gauges)
    weight = torch.tensor(weights, dtype=torch.float32).reshape(batch, 1) * batch
    require(batch == 256 and spec["history_days"] == 90 and spec["parameters"] == 20569
            and len(counts) == 27 and torch.isclose(weight.mean(), torch.tensor(1.0))
            and all(torch.allclose(weight[[i for i, label in enumerate(gauges) if label == gauge]].sum(),
                                   torch.tensor(batch / len(counts))) for gauge in counts),
            "Synthetic benchmark shape or basin-balanced weights differ.")
    runs = []
    outputs = []
    for _ in range(2):
        torch.manual_seed(seed)
        model = RegionalLSTM().to("cpu")
        require(sum(p.numel() for p in model.parameters()) == 20569, "The CPU LSTM architecture differs.")
        initial = parameter_digest(model)
        optimizer = optimizer_for(model)
        losses = []
        for _ in range(WARMUP_BATCHES):
            losses.append(float(training_step(model, optimizer, weather, terrain, target, weight)))
        started = perf_counter()
        for _ in range(TIMED_BATCHES):
            losses.append(float(training_step(model, optimizer, weather, terrain, target, weight)))
        elapsed = perf_counter() - started
        model.eval()
        with torch.inference_mode():
            output = model(weather, terrain)
        require(elapsed > 0 and all(isfinite(value) and value >= 0 for value in losses)
                and output.shape == (256, 1) and output.dtype == torch.float32 and output.isfinite().all().item(),
                "The isolated CPU benchmark produced an invalid loss, prediction or elapsed time.")
        runs.append({"initial_parameters_sha256": initial, "trained_parameters_sha256": parameter_digest(model),
                     "losses": losses, "timed_seconds": elapsed, "batches_per_second": TIMED_BATCHES / elapsed})
        outputs.append(output)
    exact_fields = ("initial_parameters_sha256", "trained_parameters_sha256", "losses")
    require(all(runs[0][key] == runs[1][key] for key in exact_fields) and torch.equal(*outputs),
            "CPU initialization, weight updates or repeated predictions differ at the frozen seed.")
    with TemporaryDirectory() as folder:
        checkpoint = Path(folder) / "synthetic.pt"
        start = perf_counter()
        torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict()}, checkpoint)
        save = perf_counter() - start
        checkpoint_bytes = checkpoint.stat().st_size
        start = perf_counter()
        loaded = RegionalLSTM().to("cpu")
        loaded.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True)["model"])
        loaded.eval()
        with torch.inference_mode():
            restored = loaded(weather, terrain)
        load_and_replay = perf_counter() - start
        require(torch.equal(restored, outputs[-1]), "The synthetic CPU checkpoint did not replay exactly.")
    return {"status": "passed", "mode": "synthetic only", "scientific_slots_started": 0, "seed": seed,
            "parameters": 20569, "weather_shape": list(weather.shape), "terrain_shape": list(terrain.shape),
            "target_shape": list(target.shape), "weight_shape": list(weight.shape), "synthetic_basins": len(counts),
            "warmup_batches_per_run": WARMUP_BATCHES, "timed_batches_per_run": TIMED_BATCHES,
            "optimizer": spec["optimizer"], "loss": "basin-balanced weighted mean squared error",
            "runs": runs, "repeatable_initialization": True, "repeatable_predictions": True,
            "prediction_sha256": sha256(outputs[-1].numpy().astype("<f4").tobytes()).hexdigest(),
            "conservative_batches_per_second": min(row["batches_per_second"] for row in runs),
            "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
            "checkpoint_bytes": checkpoint_bytes, "checkpoint_save_seconds": save,
            "checkpoint_load_and_replay_seconds": load_and_replay}
