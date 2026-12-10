"""Colab guardian for Stage 07 development-only preflight, seven slots and replay."""

import argparse
import csv
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from hashlib import file_digest
from math import ceil, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from stage_07_cpu_benchmark import available_resources
from stage_07_evidence_audit import digest, local_path, read_json, require
from stage_07_gate_c_freeze import BUNDLE, CONFIG, CONTRACT, DEST, FEATURES, FREEZE, GATE, SLOTS, TRAIN_KEYS, XGB_ENV
from stage_07_training_isolation import GID, UID
from src.data import development_profile as eda

ROOT = Path(__file__).resolve().parents[1]
IMPLEMENTATION = f"{DEST}/implementation_cpu_v1.json"
AMENDMENT = "docs/stage_07_cpu_execution_amendment.md"
LSTM_ARMS = ("E3", "E4")
TRAINER = "notebooks/stage_07_final_training_worker.py"
PAYLOAD_FILES = {
    "regional_reference": {"model.json"},
    "B1": {"model.npz", "normalization.npz"}, "B2": {"model.npz", "normalization.npz"},
    "E1": {"model.ubj"}, "E2": {"model.ubj"},
    "E3": {"model.pt", "normalization.npz"}, "E4": {"model.pt", "normalization.npz"},
}
CHRONOLOGY = {"daily": ("gauge_id", "date_label", *eda.RAIN, *eda.WEATHER, *eda.STATICS,
                        "daymet_weather_complete", "common_rain_available", "common_utc_history_days",
                        "discharge_row_present", "discharge_qc", eda.FLOW),
              "static": ("gauge_id", *eda.STATICS)}


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def inventory(root):
    entries = sorted(root.rglob("*"))
    require(not root.is_symlink() and not any(path.is_symlink() for path in entries),
            "A staged or model artifact contains a symbolic link.")
    return {str(path.relative_to(root)): {"sha256": checksum(path), "bytes": path.stat().st_size}
            for path in entries if path.is_file()}


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def publish(path, data):
    """Publish immutable bytes and permit a repeat only if they already match."""
    if path.exists():
        require(path.read_bytes() == data, f"An existing receipt differs: {path.name}.")
        return
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    with temporary.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.rename(path)
    require(path.read_bytes() == data, f"Durable receipt read-back failed: {path.name}.")


def implementation():
    files = {str(p.relative_to(ROOT)): checksum(p) for parent in ("src", "notebooks", "tests")
             for p in sorted((ROOT / parent).rglob("*.py"))}
    files.update({name: digest(name) for name in ("configs/stage_05_xgboost_v1.json", CONTRACT, AMENDMENT)})
    path = local_path(IMPLEMENTATION)
    publish(path, json_bytes({"sha256": files}))
    return {"receipt": IMPLEMENTATION, "sha256": checksum(path), "source_files": len(files)}


def verified_inputs(gate_sha, implementation_sha, *, full_evidence=True):
    require(digest(GATE) == gate_sha and digest(IMPLEMENTATION) == implementation_sha,
            "The Gate C or implementation receipt differs from the local authorization pins.")
    gate = read_json(GATE)
    require(gate["gate_C"] == "CONDITIONAL PASS" and gate["development_training_authorized_after_live_preflight"]
            and not any(gate[name] for name in (
                "protected_inference_authorized", "protected_outcome_access_authorized", "scoring_enabled")),
            "The execution boundary differs from the Gate C decision.")
    if full_evidence:
        for path, sha in gate["sha256"].items():
            require(digest(path) == sha, f"Frozen evidence checksum differs: {path}.")
    else:
        for path in (CONFIG, XGB_ENV, FREEZE):
            require(digest(path) == gate["sha256"][path], f"Frozen preflight metadata checksum differs: {path}.")
    code = read_json(IMPLEMENTATION)["sha256"]
    for path, sha in code.items():
        require(digest(path) == sha, f"Frozen implementation checksum differs: {path}.")
    return read_json(CONFIG), code


def select_rows(source, output, fields, gauges):
    included = set()
    rows = 0
    with source.open(newline="", encoding="utf-8") as stream, output.open("x", newline="", encoding="utf-8") as target:
        reader = csv.DictReader(stream)
        writer = csv.DictWriter(target, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        require(set(fields) <= set(reader.fieldnames), "The staged source schema is incomplete.")
        for row in reader:
            gauge = row["gauge_id"]
            if gauge in gauges:
                writer.writerow({field: row[field] for field in fields})
                included.add(gauge)
                rows += 1
    require(included == gauges, "A development gauge is absent from staged training input.")
    return rows


def directories(root):
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    for name in ("input", "output", "code"):
        (root / name).mkdir(mode=0o755)
        (root / name).chmod(0o755)
    (root / "output/tmp").mkdir(mode=0o700)
    for path in (root / "output", root / "output/tmp"):
        os.chown(path, UID, GID)
        path.chmod(0o700)


def stage_code(stage, code):
    for relative, sha in code.items():
        target = stage / "code" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_path(relative), target)
        require(checksum(target) == sha, f"The staged implementation differs: {relative}.")


def stage_inputs(stage, config):
    scope = read_json(FREEZE)
    gauges = set(config["training"]["gauge_case_counts"])
    require(len(gauges) == 27 and not gauges.intersection(row["gauge_id"] for row in scope["cohort"]),
            "Development and frozen protected populations overlap.")
    inputs = read_json(CONTRACT)["inputs"]
    local = stage / "input"
    selected = {}
    for key, source in (("daily", "derived_daily"), ("static", "static_table")):
        selected[key] = select_rows(local_path(inputs[source][0]), local / f"{key}.csv", CHRONOLOGY[key], gauges)
    require(selected == {"daily": 27 * 5844, "static": 27}, "The isolated input bundle row counts differ.")
    for relative, name in ((CONFIG, "configuration.json"), (TRAIN_KEYS, "keys.csv"), (FEATURES, "features.csv")):
        shutil.copyfile(local_path(relative), local / name)
        require(checksum(local / name) == digest(relative), f"Staged development input differs: {name}.")
    return {"staged": inventory(local), "rows": selected, "accepted_development_gauges": 27,
            "source_sha256": {name: inputs[name][1] for name in ("authoritative_daily", "derived_daily", "static_table")}}


def stage_preflight(stage, config, protected_canary):
    scope = read_json(FREEZE)
    local = stage / "input"
    limits = config["runtime"]
    (local / "benchmark_configuration.json").write_bytes(json_bytes({"lstm": config["lstm"], "resources": {
        name: limits[name] for name in ("minimum_available_ram_bytes", "minimum_temp_free_bytes")}}))
    (local / "xgb_identity.json").write_bytes(json_bytes(read_json(XGB_ENV)["inputs"]["environment"]))
    (local / "isolation_canary.txt").write_text("development-only\n")
    denied = {"mixed_raw_camels_archive": local_path(scope["predictor_archive_scope"]["archive"]),
              "protected_predictor_bundle": local_path(f"{BUNDLE}/primary_proposal/daily_weather.csv"),
              "protected_outcome_storage_synthetic_canary": protected_canary,
              "repository_directory": ROOT,
              "launcher_filesystem_via_proc": Path(f"/proc/{os.getpid()}/root")}
    require(all(path.exists() for path in denied.values()), "A required live isolation challenge path is absent.")
    (local / "permission_challenge.json").write_bytes(json_bytes({key: str(path) for key, path in denied.items()}))


def make_readable(directory):
    for path in directory.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o444)


def launch(stage, role, destination):
    env = {**dict.fromkeys(("MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"), "2"),
           "OMP_DYNAMIC": "FALSE", "MKL_DYNAMIC": "FALSE", "CUDA_VISIBLE_DEVICES": "",
           "HOME": str(stage / "output"), "TMPDIR": str(stage / "output/tmp"),
           "PATH": "/usr/local/bin:/usr/bin:/bin",
           "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8"}
    started = perf_counter()
    output_path = destination / f"{role}.log"
    # Run with no inherited descriptors for archive, Drive or predictor storage.
    with TemporaryDirectory(prefix="worker_root_", dir=stage) as sandbox, output_path.open("xb") as output:
        os.chmod(sandbox, 0o755)
        with subprocess.Popen([sys.executable, "-u", "-B", str(stage / "code" / TRAINER), role],
                              cwd=stage / "code", env={**env, "HYDROSHIFT_WORKER_ROOT": sandbox},
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              close_fds=True) as worker:
            for line in worker.stdout:
                output.write(line)
                if role in LSTM_ARMS and line.startswith(f"{role} completed epoch ".encode()):
                    print(line.decode(errors="replace").strip(), flush=True)
            returncode = worker.wait()
        output.flush()
        os.fsync(output.fileno())
    if returncode:
        # Logs are private. Only the relevant failure tail is returned to the notebook.
        tail = output_path.read_text(errors="replace").splitlines()[-16:]
        raise RuntimeError(f"{role} failed with status {returncode}.\n" + "\n".join(tail))
    return {"wall_seconds": perf_counter() - started, "log_sha256": checksum(output_path)}


def slot_state(root, slot, binding):
    folder = root / slot
    if not folder.exists():
        return None
    start, finish = folder / "started.json", folder / "completed.json"
    require(start.is_file() and finish.is_file(), f"{slot} has an incomplete reservation. The started slot cannot be retried.")
    require(json.loads(start.read_bytes()) == binding, f"{slot} is bound to different training inputs.")
    receipt = json.loads(finish.read_bytes())
    require(receipt["slot"] == slot and receipt["started_sha256"] == checksum(start)
            and receipt["files"] == inventory(folder / "payload"), f"{slot} artifact receipt differs.")
    return {**receipt, "completion_sha256": checksum(finish)}


def run_slot(stage, slots, logs, slot, binding):
    prior = slot_state(slots, slot, binding)
    if prior is not None:
        return prior
    path = slots / slot
    path.mkdir(mode=0o700)
    publish(path / "started.json", json_bytes(binding))
    print(f"Reserved {slot} in the seven-slot ledger.", flush=True)
    try:
        execution = launch(stage, slot, logs)
        source = stage / "output" / slot
        allowed = PAYLOAD_FILES[slot] | {"fit.json", "replay_reference.npz"}
        require(source.is_dir() and not source.is_symlink() and {p.name for p in source.iterdir()} == allowed
                and all(p.is_file() and not p.is_symlink() for p in source.iterdir()),
                "The isolated worker produced a different artifact inventory.")
        (path / "payload").mkdir(mode=0o700)
        for name in sorted(allowed):
            publish(path / "payload" / name, (source / name).read_bytes())
        files = inventory(path / "payload")
        require(files == inventory(source), "Drive model payload checksum differs from the isolated worker output.")
        publish(path / "completed.json", json_bytes({
            "slot": slot, "started_sha256": checksum(path / "started.json"),
            "runtime_execution": execution, "files": files,
        }))
    except BaseException as error:
        publish(path / "failed.json", json_bytes({"slot": slot, "error": str(error), "started_slots_consumed": 1}))
        raise
    return slot_state(slots, slot, binding)


def verify_finished(root, receipt):
    require(receipt["status"] == "final_development_training_verified" and receipt["train_started_slots"] == 7
            and set(receipt["slots"]) == set(SLOTS) and receipt["regressor_fits"] == 6
            and receipt["weighted_regional_median_calculations"] == 1
            and not any(receipt[name] for name in ("new_selection_fits", "protected_predictor_payload_reads",
                                                   "protected_outcome_payload_reads", "protected_inference_runs",
                                                   "external_research_data_bytes")),
            "The final training report expands the authorized slot plan or access scope.")
    for name, sha in receipt["receipt_sha256"].items():
        require(checksum(root / name) == sha, f"A final training receipt differs: {name}.")
    benchmark_path = local_path(receipt["cpu_benchmark"]["receipt"])
    require(benchmark_path.is_relative_to(root) and checksum(benchmark_path) == receipt["cpu_benchmark"]["sha256"],
            "The isolated CPU benchmark did not match its durable receipt.")
    benchmark = json.loads(benchmark_path.read_bytes())
    require(benchmark["status"] == "passed" and benchmark["scientific_slots_started"] == 0
            and benchmark["real_development_cases_loaded"] == 0
            and benchmark["repeatable_initialization"] and benchmark["repeatable_predictions"],
            "The CPU benchmark receipt does not certify the required synthetic verification.")
    require(receipt["final_lstm_pair"] == verify_cpu_pair(root / "slots", benchmark["runs"][0]["initial_parameters_sha256"]),
            "The final CPU LSTM pairing differs from the preserved slot payloads.")
    for slot, value in receipt["slots"].items():
        path = root / "slots" / slot
        require(checksum(path / "completed.json") == value["completion_sha256"]
                and checksum(path / "started.json") == value["started_sha256"]
                and inventory(path / "payload") == value["files"], f"Final artifact mismatch for {slot}.")
    return receipt


def project_runtime(config, result, completed, budget_seconds, elapsed_seconds):
    spec = config["lstm"]
    batches_per_epoch = ceil(config["training"]["rows"] / spec["batch_size"])
    total = batches_per_epoch * spec["epochs"] * len(LSTM_ARMS)
    rate = result["conservative_batches_per_second"]
    require(batches_per_epoch == 596 and total == 5960 and result["status"] == "passed"
            and result["scientific_slots_started"] == 0 and isfinite(rate) and rate > 0,
            "The synthetic CPU receipt or final training workload differs from the amendment.")
    remaining = batches_per_epoch * spec["epochs"] * sum(slot not in completed for slot in LSTM_ARMS)
    checkpoint_seconds = len(LSTM_ARMS) * (result["checkpoint_save_seconds"] + result["checkpoint_load_and_replay_seconds"])
    planning_buffer = 300
    estimate = 1.25 * (remaining / rate) + checkpoint_seconds + planning_buffer
    return {"batches_per_epoch": batches_per_epoch, "total_lstm_batches": total, "remaining_lstm_batches": remaining,
            "conservative_batches_per_second": rate, "projected_full_lstm_seconds": total / rate,
            "checkpoint_and_replay_seconds_from_synthetic_fixture": checkpoint_seconds,
            "lstm_time_margin_fraction": .25, "other_work_planning_seconds": planning_buffer,
            "projected_remaining_seconds": estimate, "requested_session_budget_seconds": budget_seconds,
            "seconds_already_used": elapsed_seconds, "within_requested_budget": elapsed_seconds + estimate <= budget_seconds}


def verify_cpu_pair(slots, expected_initialization):
    reports = [json.loads((slots / arm / "payload/fit.json").read_bytes()) for arm in LSTM_ARMS]
    require(all(row["device"] == "cpu" and row["threads"] == 2
                and row["initialization_sha256"] == expected_initialization
                and [r["epoch"] for r in row["epochs"]] == [1, 2, 3, 4, 5]
                and all(r["batches"] == 596 for r in row["epochs"]) for row in reports),
            "The CPU LSTM implementation, initialization or training workload differs.")
    orders = [[epoch["order_sha256"] for epoch in report["epochs"]] for report in reports]
    require(orders[0] == orders[1], "The LSTM batch order differs across precipitation arms.")
    return {"backend": "cpu", "threads": 2, "initialization_sha256": expected_initialization,
            "shared_epoch_order_sha256": orders[0]}


def execute(gate_sha, code_sha, destination, budget_seconds):
    clock = perf_counter()
    require(platform.system() == "Linux" and os.geteuid() == 0 and Path("/content/drive/MyDrive").is_dir()
            and ROOT.is_relative_to(Path("/content/drive/MyDrive")), "Run training in the approved mounted Colab workspace.")
    config, code = verified_inputs(gate_sha, code_sha, full_evidence=False)
    require(config["slots"] == list(SLOTS) and config["started_ceiling"] == 7, "Final slot plan differs.")
    proof_path = destination / "report.json"
    if proof_path.exists():
        proof = json.loads(proof_path.read_bytes())
        require((proof["gate_c_freeze_sha256"], proof["implementation_sha256"]) == (gate_sha, code_sha),
                "The completed run belongs to a different frozen identity.")
        return verify_finished(destination, proof)
    slots = destination / "slots"
    slots.mkdir(exist_ok=True)
    existing = {p.name for p in slots.iterdir()}
    require(existing <= set(SLOTS), "An unapproved training slot exists.")
    for slot in existing:
        require((slots / slot / "completed.json").is_file(),
                f"{slot} has an incomplete started slot. A repeat is outside this authorization.")
    resources = config["runtime"]
    drive = shutil.disk_usage(destination).free
    require(drive >= resources["minimum_durable_free_bytes"], "Durable free storage is below the approved minimum.")
    attempt = destination / "preflight_attempts" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8])
    attempt.mkdir(parents=True, mode=0o700)
    with TemporaryDirectory(dir="/content") as folder:
        temp = Path(folder)
        temp.chmod(0o755)
        canary = temp / "sealed-outcome-fixture"
        canary.write_bytes(b"synthetic protected outcome canary\n")
        canary.chmod(0o444)
        stage = temp / "training"
        directories(stage)
        stage_code(stage, code)
        stage_preflight(stage, config, canary)
        make_readable(stage / "input")
        make_readable(stage / "code")
        print("Running the isolated synthetic CPU benchmark, permission checks and scientific tests.", flush=True)
        try:
            preflight_exec = launch(stage, "preflight", attempt)
        finally:
            for name in ("runtime_observed.json", "runtime.json", "isolation.json", "tests.json", "cpu_benchmark.json"):
                observed = stage / "output" / name
                if observed.is_file():
                    publish(attempt / name, observed.read_bytes())
        benchmark = json.loads((attempt / "cpu_benchmark.json").read_bytes())
        plan = project_runtime(config, benchmark, existing, budget_seconds, perf_counter() - clock)
        publish(attempt / "runtime_projection.json", json_bytes(plan))
        print(f"CPU benchmark {plan['conservative_batches_per_second']:.2f} batches/s. "
              f"Projected remaining work {plan['projected_remaining_seconds'] / 60:.1f} min. "
              f"Requested session budget {budget_seconds / 60:.0f} min.", flush=True)
        require(plan["within_requested_budget"], "The projected wall time exceeds the requested session budget.")
        for path in (stage / "input").iterdir():
            path.unlink()
        print("Synthetic CPU preflight passed. Verifying exact development inputs.", flush=True)
        verified_inputs(gate_sha, code_sha)
        runtime_receipt = json.loads((attempt / "runtime.json").read_bytes())
        identity = runtime_receipt["runtime"]
        (stage / "input/cpu_identity.json").write_bytes(json_bytes(identity))
        materials = stage_inputs(stage, config)
        make_readable(stage / "input")
        preparation_exec = launch(stage, "prepare", attempt)
        prepared = stage / "input/prepared"
        (stage / "output/arrays").rename(prepared)
        make_readable(prepared)
        data_proof = json.loads((prepared / "preparation.json").read_bytes())
        require(data_proof["training_keys_sha256"] == config["training"]["sha256"]
                and data_proof["training_keys"] == 152431, "The prepared data do not bind to the frozen training keys.")
        runtime_names = ("runtime.json", "isolation.json", "tests.json", "cpu_benchmark.json", "runtime_projection.json")
        runtime_receipts = {name: checksum(attempt / name) for name in runtime_names}
        materials["preparation"] = data_proof
        materials["preparation_resources"] = json.loads((stage / "output/preparation_resources.json").read_bytes())
        materials["prepared_arrays"] = inventory(prepared)
        materials["development_replay_fixture"] = inventory(stage / "output/fixture")
        publish(attempt / "training_inputs.json", json_bytes(materials))
        remaining = project_runtime(config, benchmark, existing, budget_seconds, perf_counter() - clock)
        observed = available_resources(stage)
        drive_after_prep = shutil.disk_usage(destination).free
        ready = (remaining["within_requested_budget"]
                 and observed["available_host_ram_bytes"] >= resources["minimum_available_ram_bytes"]
                 and observed["free_temp_bytes"] >= resources["minimum_temp_free_bytes"]
                 and drive_after_prep >= resources["minimum_durable_free_bytes"])
        publish(attempt / "execution_capacity.json", json_bytes({"status": "passed" if ready else "blocked",
                "runtime_projection": remaining, "resources_after_preparation": observed,
                "durable_free_bytes_after_preparation": drive_after_prep, "prepared_array_bytes": sum(
                    item["bytes"] for item in materials["prepared_arrays"].values()),
                "synthetic_checkpoint_bytes_per_arm": benchmark["checkpoint_bytes"]}))
        require(ready, "Runtime, host memory or storage is insufficient after exact input preparation.")
        publish(attempt / "preflight.json", json_bytes({"status": "passed", "durable_free_bytes": drive,
                "gate_c_freeze_sha256": gate_sha, "implementation_sha256": code_sha,
                "cpu_amendment_sha256": digest(AMENDMENT), "preflight_runtime": preflight_exec,
                "preparation_runtime": preparation_exec, "receipt_sha256": runtime_receipts,
                "execution_capacity_sha256": checksum(attempt / "execution_capacity.json"),
                "training_inputs_sha256": checksum(attempt / "training_inputs.json")}))
        binding = {"gate_c_freeze_sha256": gate_sha, "implementation_sha256": code_sha,
                   "configuration_sha256": digest(CONFIG), "cpu_amendment_sha256": digest(AMENDMENT),
                   "data_receipt": data_proof, "environment": identity}
        finished = {}
        for slot in SLOTS:
            if slot not in existing and slot in LSTM_ARMS:
                available = project_runtime(config, benchmark, existing | finished.keys(), budget_seconds, perf_counter() - clock)
                require(available["within_requested_budget"], "The remaining session budget is too short for the next LSTM slot.")
            finished[slot] = run_slot(stage, slots, attempt, slot, {**binding, "slot": slot})
        pair = verify_cpu_pair(slots, benchmark["runs"][0]["initial_parameters_sha256"])
        publish(attempt / "lstm_pair.json", json_bytes(pair))
        replay = temp / "replay"
        directories(replay)
        stage_code(replay, code)
        for name in ("configuration.json", "features.csv", "cpu_identity.json"):
            shutil.copyfile(stage / "input" / name, replay / "input" / name)
        shutil.copytree(stage / "output/fixture", replay / "input/fixture")
        (replay / "input/models").mkdir()
        for slot in SLOTS:
            shutil.copytree(slots / slot / "payload", replay / "input/models" / slot)
        make_readable(replay / "input")
        make_readable(replay / "code")
        print("Replaying each saved model in a fresh CPU worker.", flush=True)
        replay_exec = launch(replay, "replay", attempt)
        publish(attempt / "fresh_process_replay.json", (replay / "output/replay.json").read_bytes())
    receipts = {str((attempt / name).relative_to(destination)): checksum(attempt / name)
                for name in ("preflight.json", "training_inputs.json", *runtime_names, "execution_capacity.json",
                             "lstm_pair.json", "fresh_process_replay.json")}
    proof = {"status": "final_development_training_verified", "gate_C": "CONDITIONAL PASS", "gate_D": "PENDING",
             "gate_c_freeze_sha256": gate_sha, "implementation_sha256": code_sha, "cpu_amendment_sha256": digest(AMENDMENT),
             "training": data_proof, "train_started_slots": len(finished), "regressor_fits": 6,
             "weighted_regional_median_calculations": 1, "new_selection_fits": 0,
             "protected_predictor_payload_reads": 0, "protected_outcome_payload_reads": 0,
             "protected_inference_runs": 0, "external_research_data_bytes": 0, "slots": finished,
             "final_lstm_pair": pair, "lstm_development_comparison_limitation": "historical CUDA fits and final CPU fits",
             "cpu_benchmark": {"receipt": str((attempt / "cpu_benchmark.json").relative_to(ROOT)),
                               "sha256": runtime_receipts["cpu_benchmark.json"],
                               "batches_per_second": plan["conservative_batches_per_second"],
                               "projected_full_lstm_seconds": plan["projected_full_lstm_seconds"]},
             "fresh_process_replay": replay_exec, "receipt_sha256": receipts,
             "wall_seconds_this_run": perf_counter() - clock}
    publish(proof_path, json_bytes(proof))
    return verify_finished(destination, proof)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record-implementation", action="store_true")
    parser.add_argument("--gate-sha")
    parser.add_argument("--implementation-sha")
    parser.add_argument("--verify-report-sha")
    parser.add_argument("--runtime-budget-minutes", type=float)
    args = parser.parse_args()
    if args.record_implementation:
        print(json.dumps(implementation(), indent=2))
        return
    destination = local_path(DEST)
    if args.verify_report_sha:
        require(checksum(destination / "report.json") == args.verify_report_sha, "Colab report checksum differs.")
        proof = verify_finished(destination, read_json(f"{DEST}/report.json"))
        verified_inputs(proof["gate_c_freeze_sha256"], proof["implementation_sha256"])
        print(json.dumps({"status": "verified_locally", "train_started_slots": 7, "report_sha256": args.verify_report_sha,
                          "receipts": proof["receipt_sha256"]}, indent=2))
        return
    require(args.gate_sha and args.implementation_sha, "Both frozen execution digests are required.")
    require(args.runtime_budget_minutes is not None and isfinite(args.runtime_budget_minutes)
            and args.runtime_budget_minutes > 0, "Provide a positive Colab session budget in minutes.")
    lock = destination / "active_final_training"
    lock.mkdir(mode=0o700)
    try:
        proof = execute(args.gate_sha, args.implementation_sha, destination, args.runtime_budget_minutes * 60)
    finally:
        lock.rmdir()
    print(json.dumps({"status": proof["status"], "gate_C": proof["gate_C"], "gate_D": proof["gate_D"],
                      "receipt": f"{DEST}/report.json", "receipt_sha256": checksum(destination / "report.json"),
                      "train_started_slots": proof["train_started_slots"], "regressor_fits": proof["regressor_fits"],
                      "cpu_benchmark": proof["cpu_benchmark"], "final_lstm_pair": proof["final_lstm_pair"],
                      "parameter_artifacts": {slot: {name: item["sha256"] for name, item in result["files"].items()
                                                     if name.startswith(("model.", "normalization."))}
                                              for slot, result in proof["slots"].items()},
                      "protected_predictor_payload_reads": proof["protected_predictor_payload_reads"],
                      "protected_outcome_payload_reads": proof["protected_outcome_payload_reads"],
                      "protected_inference_runs": proof["protected_inference_runs"],
                      "wall_seconds_this_run": proof["wall_seconds_this_run"]}, indent=2))


if __name__ == "__main__":
    main()
