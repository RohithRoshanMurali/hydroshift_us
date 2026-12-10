"""Authorize only predictor-side work, then lock and replay all final predictions."""

import argparse
import filecmp
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from stage_07_evidence_audit import digest, local_path, read_json, require
from stage_07_final_development import (
    CHRONOLOGY, IMPLEMENTATION as TRAIN_IMPLEMENTATION, PAYLOAD_FILES, checksum, directories,
    inventory, json_bytes, make_readable, publish, select_rows, stage_code, verified_inputs, verify_finished,
)
from stage_07_gate_c_freeze import BUNDLE, CONFIG, CONTRACT, DATES, DEST, EXACT, FEATURES, FREEZE, GATE, OUTCOME_ALLOWLIST, SLOTS, TRAIN_KEYS
from stage_07_inference_worker import CROSS_RUNTIME_ABS_MM_DAY, LSTM_SLOTS
from stage_07_training_isolation import GID, UID

ROOT = Path(__file__).resolve().parents[1]
WORK = "data/interim/stage_07_prediction_lock_v1"
CODE_RECEIPT = f"{WORK}/implementation_bounded_cpu_compatibility_v3.json"
TRAIN_REPORT = f"{DEST}/report.json"
BUNDLE_REPORT = f"{BUNDLE}/report.json"
APPROVAL_DOC = "docs/stage_07_protected_inference_protocol.md"
AMENDMENT_DOC = "docs/stage_07_cpu_runtime_compatibility_amendment.md"
AMENDED_RUNTIME = f"{WORK}/attempts/20261210T181541-f77213de/preflight/runtime_observed.json"
BOUNDED_AMENDMENT = "docs/stage_07_bounded_cpu_compatibility_amendment.md"
FAILED_EXACT = f"{WORK}/attempts/20261210T182708-34459af8/audit/compatibility.json"
EXACT_NORMALIZATION = f"{WORK}/attempts/20261210T182708-34459af8/audit/normalization.json"
WORKER = "notebooks/stage_07_inference_worker.py"
TESTS = "tests/test_stage_07_prediction_lock.py"
NEW_CODE = (WORKER, TESTS, "notebooks/stage_07_prediction_lock.py", APPROVAL_DOC, AMENDMENT_DOC, BOUNDED_AMENDMENT)
REUSED_CODE = (
    "notebooks/stage_07_training_isolation.py", "notebooks/stage_07_cpu_benchmark.py",
    "notebooks/stage_07_final_training_worker.py", "src/data/development_profile.py",
    "src/data/multiyear_coverage.py", "src/data/static_predictors.py", "src/data/pilot_processing.py",
    "src/features/baseline_weather.py", "src/features/regional_lstm_weather.py",
    "src/models/development_baselines.py", "src/models/development_lstm.py",
)
PINS = {
    GATE: "dd73dea2b8526389712375692467bf17f9aed59c4282164e590179f87eb81f06",
    TRAIN_IMPLEMENTATION: "e230690d95b974b5df4a9407bf62609ba2fbc508b04c82b8cb58534696806422",
    TRAIN_REPORT: "6ed2874b34fb708918f52bbc0a6f4363ebac7910aefc2ab0d66aae7935510e8c",
    BUNDLE_REPORT: "af602e2df12c0a295637fca5617ec7f487430b7fc899389ca2abcf7518ef5b61",
    OUTCOME_ALLOWLIST: "be2ffe06064a1908b850cd89edb846b756a975aedb80c603792a011af39f8d2f",
    AMENDED_RUNTIME: "d8069474b23063aee46d708b029ee5e7d44af573d5b5846d1bf47a7f78fc8d83",
    FAILED_EXACT: "24d7f7aab2222153805ea9f833533b0d9b551bcf7a1dc37f85f8d8076aab2da7",
    EXACT_NORMALIZATION: "763a1ce79656d0cee26da944363c021e4e92942e6d8ee3d0c482ef1e425c3e42",
}
PREDICTOR_FILES = ("eligible_keys.csv", "daily_weather.csv", "tabular_daymet.npy", "tabular_pardig.npy")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def record_code():
    code = {name: digest(name) for name in NEW_CODE}
    path = local_path(CODE_RECEIPT)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    publish(path, json_bytes({"scope": "Master Chat approved protected predictor-only inference",
                              "gates": {"A": "CONDITIONAL PASS", "B": "CONDITIONAL PASS",
                                        "C": "CONDITIONAL PASS", "D": "PENDING"},
                              "implementation": code, "frozen_inputs": PINS, "outcome_access_authorized": False}))
    return {"receipt": CODE_RECEIPT, "sha256": checksum(path)}


def approved(code_sha):
    for name, sha in {**PINS, CODE_RECEIPT: code_sha}.items():
        require(digest(name) == sha, f"An approved checksum differs for {name}.")
    code_manifest = read_json(CODE_RECEIPT)
    require(code_manifest["frozen_inputs"] == PINS and not code_manifest["outcome_access_authorized"]
            and set(code_manifest["implementation"]) == set(NEW_CODE), "The inference approval boundary differs.")
    for name, sha in code_manifest["implementation"].items():
        require(digest(name) == sha, f"Inference implementation differs for {name}.")
    config, old_code = verified_inputs(PINS[GATE], PINS[TRAIN_IMPLEMENTATION])
    training = verify_finished(local_path(DEST), read_json(TRAIN_REPORT))
    require(training["gate_c_freeze_sha256"] == PINS[GATE]
            and training["implementation_sha256"] == PINS[TRAIN_IMPLEMENTATION], "The training binding differs.")
    code = {name: old_code[name] for name in REUSED_CODE}
    code.update({name: code_manifest["implementation"][name] for name in (WORKER, TESTS)})
    predictor = read_json(BUNDLE_REPORT)
    manifests = read_json(f"{DEST}/populations.json")["manifests"]
    cases = {label: read_json(manifests[label]["path"]) for label in ("primary", "stricter", "held")}
    gauges = {label: [row["gauge_id"] for row in item["cases"]] for label, item in cases.items()}
    require(len(set(gauges["primary"])) == 24 and len(set(gauges["stricter"])) == 15
            and len(gauges["held"]) == 1 and gauges["held"][0] not in gauges["primary"]
            and cases["held"]["cases"][0]["stratum"] == "semi_arid", "The held population or primary scope differs.")
    require(len({row["group_id"] for row in cases["primary"]["cases"]}) == 24
            and set(gauges["stricter"]) <= set(gauges["primary"])
            and cases["primary"]["eligible_predictor_keys"] == 138096
            and cases["stricter"]["eligible_predictor_keys"] == 86310, "The approved key totals differ.")
    sealed = read_json(OUTCOME_ALLOWLIST)
    exact = read_json(EXACT)["camels"]["members"]
    require(sealed["status"] == "proposal_only" and not sealed["protected_outcome_access_authorized"]
            and sealed["target_dates"] == config["target_dates"] == DATES
            and sealed["members"] == [{"gauge_id": g, **exact[g]["discharge_sealed"]} for g in gauges["primary"]]
            and all(row["member"].endswith(f"/{row['huc02']}/{row['gauge_id']}_streamflow_qc.txt")
                    and "/usgs_streamflow/" in row["member"] for row in sealed["members"]),
            "Inactive outcome allowlist does not exactly match the frozen unheld primary population.")
    attempt = Path(training["cpu_benchmark"]["receipt"]).parent.as_posix()
    dev_inputs = read_json(f"{attempt}/training_inputs.json")
    shared = {training["slots"][arm]["files"]["normalization.npz"]["sha256"] for arm in ("E3", "E4")}
    require(shared == {dev_inputs["prepared_arrays"]["normalization.npz"]["sha256"]},
            "The LSTM payloads do not both match the shared training preprocessing artifact.")
    return config, code, training, predictor, manifests, cases, attempt


def copy_pinned(src, dst, sha):
    require(src.is_file() and not src.is_symlink(), "An approved staging source is missing or a symlink.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    require(checksum(dst) == sha, f"A staged artifact differs for {dst.name}.")


def stage_common(stage, code, config, train_attempt, synthetic, *, numerical_libraries=None):
    directories(stage)
    stage_code(stage, code)
    incoming = stage / "input"
    (incoming / "isolation_canary.txt").write_text("development-only\n")
    (incoming / "cpu_identity.json").write_bytes(json_bytes(read_json(AMENDED_RUNTIME)["cpu"]))
    (incoming / "training_cpu_identity.json").write_bytes(json_bytes(read_json(f"{train_attempt}/runtime.json")["runtime"]))
    if numerical_libraries is not None:
        (incoming / "numerical_libraries.json").write_bytes(json_bytes(numerical_libraries))
    (incoming / "resource_limits.json").write_bytes(json_bytes(config["runtime"]))
    scope = read_json(FREEZE)
    denied = {"mixed_CAMELS_archive": local_path(scope["predictor_archive_scope"]["archive"]),
              "outcome_storage_synthetic": synthetic / "protected_outcomes/discharge.txt",
              "held_catchment_predictors": local_path(f"{BUNDLE}/held/daily_weather.csv"),
              "unapproved_development_source": local_path(read_json(CONTRACT)["inputs"]["derived_daily"][0]),
              "unapproved_external_source_synthetic": synthetic / "unapproved_external.csv",
              "repository_filesystem": ROOT, "launcher_filesystem_via_proc": Path(f"/proc/{os.getpid()}/root")}
    if stage.name in ("preflight", "audit"):
        denied["protected_primary_bundle"] = local_path(f"{BUNDLE}/primary_proposal/daily_weather.csv")
    require(all(path.exists() for path in denied.values()), "An access challenge source is missing from the launcher.")
    (incoming / "permission_challenge.json").write_bytes(json_bytes({key: str(path) for key, path in denied.items()}))
    return incoming


def stage_models(incoming, training, slots, *, fixture=False):
    for slot in slots:
        names = PAYLOAD_FILES[slot] | {"fit.json"}
        if fixture:
            names.add("replay_reference.npz")
        for name in sorted(names):
            copy_pinned(local_path(f"{DEST}/slots/{slot}/payload/{name}"), incoming / "models" / slot / name,
                        training["slots"][slot]["files"][name]["sha256"])


def stage_audit(incoming, config, training, train_attempt):
    raw = read_json(CONTRACT)["inputs"]
    gauges = set(config["training"]["gauge_case_counts"])
    permitted = CHRONOLOGY["daily"][:-3]
    require(len(gauges) == 27 and "discharge_qc" not in permitted
            and select_rows(local_path(raw["derived_daily"][0]), incoming / "daily.csv", permitted, gauges) == 157788
            and select_rows(local_path(raw["static_table"][0]), incoming / "static.csv", CHRONOLOGY["static"], gauges) == 27,
            "The normalization-only development stage differs from the approved predictor columns or support.")
    copy_pinned(local_path(TRAIN_KEYS), incoming / "training_keys.csv", config["training"]["sha256"])
    copy_pinned(local_path(CONFIG), incoming / "configuration.json", digest(CONFIG))
    copy_pinned(local_path(FEATURES), incoming / "feature_inventory.csv", digest(FEATURES))
    original = f"{train_attempt}/fresh_process_replay.json"
    copy_pinned(local_path(original), incoming / "original_replay.json",
                training["receipt_sha256"][str(Path(original).relative_to(DEST))])
    copy_pinned(local_path(FAILED_EXACT), incoming / "failed_exact_compatibility.json", PINS[FAILED_EXACT])
    stage_models(incoming, training, SLOTS, fixture=True)


def stage_predictors(incoming, training, predictor, manifests):
    copy_pinned(local_path(CONFIG), incoming / "configuration.json", digest(CONFIG))
    copy_pinned(local_path(FEATURES), incoming / "feature_inventory.csv", digest(FEATURES))
    (incoming / "predictor_schema.json").write_bytes(json_bytes(predictor["schema"]))
    for role in ("primary", "stricter"):
        copy_pinned(local_path(manifests[role]["path"]), incoming / f"{role}_population.json", manifests[role]["sha256"])
    for name in PREDICTOR_FILES:
        relative = f"primary_proposal/{name}"
        copy_pinned(local_path(f"{BUNDLE}/{relative}"), incoming / "predictors" / name,
                    predictor["artifacts"][relative]["sha256"])
    stage_models(incoming, training, SLOTS)


def launch(stage, mode, evidence):
    evidence.mkdir(mode=0o700)
    env = {**dict.fromkeys(("MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"), "2"),
           "OMP_DYNAMIC": "FALSE", "MKL_DYNAMIC": "FALSE", "CUDA_VISIBLE_DEVICES": "",
           "HOME": str(stage / "output"), "TMPDIR": str(stage / "output/tmp"), "PATH": "/usr/local/bin:/usr/bin:/bin",
           "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8"}
    started = perf_counter()
    log = evidence / "worker.log"
    with TemporaryDirectory(prefix="worker_root_", dir=stage) as jail, log.open("xb") as stream:
        os.chmod(jail, 0o755)
        with subprocess.Popen([sys.executable, "-u", "-B", str(stage / "code" / WORKER), mode], cwd=stage / "code",
                              env={**env, "HYDROSHIFT_WORKER_ROOT": jail}, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, close_fds=True) as worker:
            for line in worker.stdout:
                stream.write(line)
                if line.startswith(f"{mode} ".encode()):
                    print(line.decode(errors="replace").strip(), flush=True)
            status = worker.wait()
        stream.flush()
        os.fsync(stream.fileno())
    for name in ("isolation.json", "runtime_observed.json", "tests.json", "result.json",
                 "normalization.json", "compatibility.json", "development_fixture.csv"):
        path = stage / "output" / name
        if path.is_file():
            publish(evidence / name, path.read_bytes())
    if mode == "audit":
        for name in ("normalization.json", "compatibility.json"):
            path = evidence / name
            if path.is_file():
                print(f"{name} {path.relative_to(ROOT)} SHA-256 {checksum(path)}", flush=True)
    require(status == 0, f"{mode} stopped with exit status {status}.\n" + "\n".join(log.read_text(errors="replace").splitlines()[-20:]))
    return {"wall_seconds": perf_counter() - started, "worker_log_sha256": checksum(log), "worker_pid": worker.pid}


def fresh_output(stage, previous):
    (stage / "output").rename(previous)
    (stage / "output/tmp").mkdir(parents=True, mode=0o700)
    for path in (stage / "output", stage / "output/tmp"):
        os.chown(path, UID, GID)
        path.chmod(0o700)


def file_readonly(path):
    path.chmod(0o444)
    require(stat.S_IMODE(path.stat().st_mode) & 0o222 == 0,
            "The durable prediction snapshot did not retain its read-only mode.")


def lock_snapshot(work, candidate, binding, result, original_receipts):
    snapshot = work / "snapshot"
    require(not snapshot.exists(), "The existing prediction lock is immutable.")
    temporary = work / f"snapshot_{uuid4().hex}.tmp"
    temporary.mkdir(mode=0o700)
    target = temporary / "predictions.csv"
    with candidate.open("rb") as source, target.open("xb") as destination:
        shutil.copyfileobj(source, destination)
        destination.flush()
        os.fsync(destination.fileno())
    prediction_sha = checksum(candidate)
    require(checksum(target) == prediction_sha, "Durable prediction bytes differ at lock.")
    file_readonly(target)
    record = {"status": "locked_before_replay", "locked_at_utc": now(), "binding": binding,
              "prediction_file": f"{WORK}/snapshot/predictions.csv", "prediction_sha256": prediction_sha,
              "bytes": target.stat().st_size, "prediction_key_sha256": result["prediction_key_sha256"],
              "rows": result["rows"], "columns": result["columns"], "column_names": result["column_names"],
              "first_inference_receipts": original_receipts,
              "prediction_metrics_sha256": checksum(work / "prediction_metrics.json"),
              "protected_outcome_access_authorized": False}
    publish(temporary / "lock.json", json_bytes(record))
    file_readonly(temporary / "lock.json")
    temporary.rename(snapshot)
    return record


def check_snapshot(work, binding=None):
    record = json.loads((work / "snapshot/lock.json").read_bytes())
    path = work / "snapshot/predictions.csv"
    require(record["prediction_file"] == f"{WORK}/snapshot/predictions.csv"
            and record["status"] == "locked_before_replay" and record["rows"] == 138096 and record["columns"] == 16
            and not record["protected_outcome_access_authorized"] and checksum(path) == record["prediction_sha256"]
            and path.stat().st_size == record["bytes"]
            and all(stat.S_IMODE(p.stat().st_mode) & 0o222 == 0 for p in (path, work / "snapshot/lock.json")),
            "The durable read-only prediction lock differs.")
    require(checksum(work / "prediction_metrics.json") == record["prediction_metrics_sha256"],
            "Prediction metrics changed after lock.")
    for item in record["first_inference_receipts"].values():
        require(checksum(local_path(item["path"])) == item["sha256"], "A first inference receipt changed after lock.")
    if binding is not None:
        require(binding == record["binding"], "The snapshot input and implementation bindings differ.")
    return record


def training_replay_sha():
    report = read_json(TRAIN_REPORT)
    run = Path(report["cpu_benchmark"]["receipt"]).parent
    return report["receipt_sha256"][str((run / "fresh_process_replay.json").relative_to(DEST))]


def verify_compatibility(receipt):
    checks = receipt["slots"]
    require(receipt["status"] == "verified" and not receipt["failed_slots"] and receipt["fixture_rows_per_slot"] == 256
            and receipt["comparison_scope"] == "amended cross-runtime development fixture only"
            and receipt["failed_exact_compatibility_sha256"] == PINS[FAILED_EXACT]
            and receipt["original_replay_sha256"] == training_replay_sha()
            and receipt["fixture_key_sha256"] == read_json(FAILED_EXACT)["fixture_key_sha256"]
            and set(checks) == set(SLOTS)
            and receipt["model_fits"] == receipt["protected_predictor_payload_reads"] == receipt["protected_outcome_payload_reads"] == 0,
            "The amended development compatibility scope or frozen key binding differs.")
    for slot, row in checks.items():
        bound = CROSS_RUNTIME_ABS_MM_DAY if slot in LSTM_SLOTS else 0.0
        require(row["parameters_exact"] and row["accepted"] and row["absolute_tolerance_mm_day"] == bound
                and row["relative_tolerance"] == 0.0 and all(
                    row[f"{kind}_exceeding_tolerance_rows"] == 0
                    and row[f"{kind}_max_abs_difference_mm_day"] <= bound
                    and (bound > 0 or (row["exact"] and row[f"{kind}_different_rows"] == 0))
                    for kind in ("raw", "zero_floor")), f"Amended replay acceptance is invalid for {slot}.")
    return checks


def exact_development_replay(attempt, first_worker, second_worker):
    first = attempt / "audit"
    second = attempt / "audit_repeat"
    one = json.loads((first / "compatibility.json").read_bytes())
    two = json.loads((second / "compatibility.json").read_bytes())
    checks = verify_compatibility(one)
    repeated = verify_compatibility(two)
    original_norm = local_path(EXACT_NORMALIZATION)
    sha = checksum(first / "development_fixture.csv")
    repeat_sha = checksum(second / "development_fixture.csv")
    csv_match = (sha == repeat_sha == one["fixture_csv_sha256"] == two["fixture_csv_sha256"]
                 and filecmp.cmp(first / "development_fixture.csv", second / "development_fixture.csv", shallow=False))
    norm_match = (checksum(first / "normalization.json") == checksum(second / "normalization.json")
                  == PINS[EXACT_NORMALIZATION] and filecmp.cmp(first / "normalization.json", original_norm, shallow=False))
    checks_match = (checks == repeated and one["fixture_key_sha256"] == two["fixture_key_sha256"])
    pin_match = all(one["runtime"][key] == two["runtime"][key] for key in ("cpu", "numerical_libraries"))
    fresh_workers = first_worker["worker_pid"] != second_worker["worker_pid"]
    accepted = csv_match and norm_match and checks_match and pin_match and fresh_workers
    value = {"status": "verified" if accepted else "failed", "scope": "two isolated runs of the 256 development cases",
             "comparison_tolerance_mm_day": 0.0, "byte_for_byte_match": csv_match,
             "model_prediction_hashes_match": checks_match, "normalization_matches_original_audit": norm_match,
             "same_pinned_cpu_and_numerical_libraries": pin_match, "separate_worker_processes": fresh_workers,
             "first_worker": first_worker, "second_worker": second_worker,
             "fixture_rows_per_slot": one["fixture_rows_per_slot"], "slots": list(SLOTS),
             "fixture_csv_sha256": sha, "repeated_fixture_csv_sha256": repeat_sha,
             "fixture_key_sha256": one["fixture_key_sha256"],
             "original_failed_exact_receipt": {"path": FAILED_EXACT, "sha256": PINS[FAILED_EXACT]},
             "protected_predictor_payload_reads": 0, "protected_outcome_payload_reads": 0, "model_fits": 0}
    publish(attempt / "within_runtime_replay.json", json_bytes(value))
    require(accepted, "The two fresh development fixture processes did not reproduce exact outputs and bindings.")
    return value


def verify_report(work, sha):
    require(checksum(work / "report.json") == sha, "Final prediction report checksum differs.")
    record = json.loads((work / "report.json").read_bytes())
    locked = check_snapshot(work)
    require(record["status"] == "prediction_lock_verified" and record["prediction"] == locked
            and record["replay"]["byte_for_byte_match"] and not record["outcome_access_authorized"]
            and all(record[k] == 0 for k in ("model_fits", "protected_outcome_payload_reads", "external_acquisition_bytes"))
            and record["allowlist"]["sha256"] == digest(OUTCOME_ALLOWLIST), "The final prediction report exceeds the scope.")
    approved(record["implementation_sha256"])
    for key, evidence in record["receipts"].items():
        require(checksum(local_path(evidence["path"])) == evidence["sha256"], f"A prediction receipt changed for {key}.")
    for name in ("compatibility", "second_compatibility"):
        verify_compatibility(read_json(record["receipts"][name]["path"]))
    within = read_json(record["receipts"]["within_runtime_replay"]["path"])
    require(within["status"] == "verified" and within["comparison_tolerance_mm_day"] == 0
            and within["byte_for_byte_match"] and within["separate_worker_processes"]
            and within["fixture_csv_sha256"] == locked["binding"]["amended_development_fixture_sha256"]
            and within["original_failed_exact_receipt"]["sha256"] == PINS[FAILED_EXACT]
            and filecmp.cmp(local_path(record["receipts"]["development_fixture"]["path"]),
                            local_path(record["receipts"]["second_development_fixture"]["path"]), shallow=False),
            "The amended compatibility, exact development replay or historical receipt binding differs.")
    return record


def execute(code_sha):
    clock = perf_counter()
    require(platform.system() == "Linux" and os.geteuid() == 0
            and ROOT.is_relative_to("/content/drive/MyDrive"), "Use the approved Linux Colab Drive workspace.")
    work = local_path(WORK)
    if (work / "report.json").exists():
        return verify_report(work, checksum(work / "report.json"))
    require(not (work / "failed_replay.json").exists(), "A previous replay failed. Preserve the locked evidence for review.")
    config, code, training, predictor, manifests, cases, train_attempt = approved(code_sha)
    require(shutil.disk_usage(work).free >= config["runtime"]["minimum_durable_free_bytes"],
            "Free durable storage is below the approved minimum.")
    attempt = work / "attempts" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}"
    attempt.mkdir(mode=0o700, parents=True)
    with TemporaryDirectory(dir="/content") as temp:
        root = Path(temp)
        root.chmod(0o755)
        synthetic = root / "outside_worker"
        (synthetic / "protected_outcomes").mkdir(parents=True)
        for path in (synthetic / "protected_outcomes/discharge.txt", synthetic / "unapproved_external.csv"):
            path.write_text("synthetic access challenge\n")
            path.chmod(0o444)
        preflight = root / "preflight"
        incoming = stage_common(preflight, code, config, train_attempt, synthetic)
        make_readable(incoming)
        make_readable(preflight / "code")
        print("Running isolated runtime and scientific preflight.", flush=True)
        launch(preflight, "preflight", attempt / "preflight")
        observed = json.loads((attempt / "preflight/runtime_observed.json").read_bytes())
        numerical_libraries = observed["numerical_libraries"]
        shutil.rmtree(preflight)

        development = root / "audit"
        incoming = stage_common(development, code, config, train_attempt, synthetic, numerical_libraries=numerical_libraries)
        stage_audit(incoming, config, training, train_attempt)
        make_readable(incoming)
        make_readable(development / "code")
        audit_inventory = inventory(incoming)
        print("Running first isolated development compatibility audit.", flush=True)
        first_worker = launch(development, "audit", attempt / "audit")
        fresh_output(development, root / "original_audit_output")
        require(inventory(incoming) == audit_inventory, "Development audit inputs changed before replay.")
        print("Running second fresh isolated development compatibility audit.", flush=True)
        second_worker = launch(development, "audit", attempt / "audit_repeat")
        exact = exact_development_replay(attempt, first_worker, second_worker)
        shutil.rmtree(development)
        audit_receipt = attempt / "audit/normalization.json"
        compat_receipt = attempt / "audit/compatibility.json"
        print("Bounded cross-runtime compatibility and exact within-runtime development replay verified. Staging frozen primary predictors.",
              flush=True)
        stage = root / "inference"
        incoming = stage_common(stage, code, config, train_attempt, synthetic, numerical_libraries=numerical_libraries)
        stage_predictors(incoming, training, predictor, manifests)
        make_readable(incoming)
        make_readable(stage / "code")
        items = inventory(incoming)
        model_files = {slot: {name: items[f"models/{slot}/{name}"]["sha256"]
                              for name in sorted(PAYLOAD_FILES[slot])} for slot in SLOTS}
        binding = {"gate_c_freeze_sha256": PINS[GATE], "final_training_sha256": PINS[TRAIN_REPORT],
                   "implementation_sha256": code_sha, "predictor_bundle_sha256": PINS[BUNDLE_REPORT],
                   "eligible_key_file_sha256": items["predictors/eligible_keys.csv"]["sha256"],
                   "primary_population_sha256": manifests["primary"]["sha256"],
                   "stricter_population_sha256": manifests["stricter"]["sha256"], "model_and_preprocessing_sha256": model_files,
                   "amended_runtime_sha256": items["cpu_identity.json"]["sha256"],
                   "numerical_libraries_sha256": items["numerical_libraries.json"]["sha256"],
                   "amended_development_fixture_sha256": exact["fixture_csv_sha256"],
                   "original_failed_exact_compatibility_sha256": PINS[FAILED_EXACT]}
        publish(attempt / "staged_input.json", json_bytes(items))
        if (work / "snapshot").exists():
            locked = check_snapshot(work, binding)
            prediction = json.loads((work / "prediction_metrics.json").read_bytes())
            require(prediction["prediction_key_sha256"] == locked["prediction_key_sha256"]
                    and prediction["rows"] == locked["rows"], "The stored prediction metrics differ from the lock.")
        else:
            launch(stage, "predict", attempt / "predict")
            prediction = json.loads((attempt / "predict/result.json").read_bytes())
            publish(work / "prediction_metrics.json", json_bytes(prediction))
            original_receipts = {name: {"path": source.relative_to(ROOT).as_posix(), "sha256": checksum(source)}
                                 for name, source in {
                                     "predict_isolation": attempt / "predict/isolation.json",
                                     "predict_runtime": attempt / "predict/runtime_observed.json",
                                     "predict_worker_log": attempt / "predict/worker.log",
                                 }.items()}
            locked = lock_snapshot(work, stage / "output/predictions.csv", binding, prediction, original_receipts)
            fresh_output(stage, root / "first_output")
        print(f"Locked {locked['rows']} predictor rows. Starting a fresh isolated CPU replay.", flush=True)
        try:
            require(inventory(incoming) == items, "One or more staged inference inputs changed before replay.")
            replay_runtime = launch(stage, "replay", attempt / "replay")
            replay_result = json.loads((attempt / "replay/result.json").read_bytes())
            replay_path = stage / "output/predictions.csv"
            replay_sha = checksum(replay_path)
            require(replay_sha == locked["prediction_sha256"]
                    and filecmp.cmp(replay_path, work / "snapshot/predictions.csv", shallow=False)
                    and replay_result["prediction_key_sha256"] == locked["prediction_key_sha256"]
                    and replay_result["rows"] == locked["rows"] and replay_result["columns"] == locked["columns"]
                    and replay_result["diagnostics"] == prediction["diagnostics"], "Full protected prediction replay is not byte-identical.")
        except Exception as error:
            publish(work / "failed_replay.json", json_bytes({"status": "failed", "error": str(error),
                                                            "protected_outcome_payload_reads": 0}))
            raise
        check_snapshot(work, binding)
    replay = {"status": "passed", "byte_for_byte_match": True, "prediction_sha256": replay_sha,
              "prediction_key_sha256": locked["prediction_key_sha256"], "rows": locked["rows"],
              "columns": locked["columns"], "verified_at_utc": now(), "model_fits": 0,
              "protected_outcome_payload_reads": 0, **replay_runtime}
    publish(attempt / "exact_replay.json", json_bytes(replay))
    receipts = {name: {"path": path.relative_to(ROOT).as_posix(), "sha256": checksum(path)} for name, path in {
        "tests": attempt / "preflight/tests.json", "normalization": audit_receipt, "compatibility": compat_receipt,
        "second_compatibility": attempt / "audit_repeat/compatibility.json",
        "second_audit_isolation": attempt / "audit_repeat/isolation.json",
        "development_fixture": attempt / "audit/development_fixture.csv",
        "second_development_fixture": attempt / "audit_repeat/development_fixture.csv",
        "within_runtime_replay": attempt / "within_runtime_replay.json",
        "original_failed_exact_compatibility": local_path(FAILED_EXACT),
        "amended_runtime": attempt / "preflight/runtime_observed.json",
        "normalization_isolation": attempt / "audit/isolation.json",
        "preflight_isolation": attempt / "preflight/isolation.json",
        "replay_isolation": attempt / "replay/isolation.json", "replay_runtime": attempt / "replay/runtime_observed.json",
        "replay_worker": attempt / "replay/result.json", "exact_replay": attempt / "exact_replay.json",
        "staged_inference_inputs": attempt / "staged_input.json", "prediction_metrics": work / "prediction_metrics.json",
        "prediction_lock": work / "snapshot/lock.json",
    }.items()}
    receipts.update(locked["first_inference_receipts"])
    record = {"status": "prediction_lock_verified", "gate_C": "CONDITIONAL PASS", "gate_D": "PENDING",
              "implementation_sha256": code_sha, "prediction": locked, "replay": replay, "receipts": receipts,
              "compatibility": receipts["compatibility"], "normalization": receipts["normalization"],
              "within_runtime_development_replay": receipts["within_runtime_replay"],
              "prediction_diagnostics": prediction["diagnostics"], "runtime": prediction["runtime"],
              "prediction_peak_rss_bytes": prediction["host_peak_rss_bytes"], "prediction_by_slot_seconds": prediction["seconds_by_slot"],
              "wall_seconds": perf_counter() - clock, "key_inventory": {
                  "primary_catchments": 24, "primary_keys": 138096, "stricter_catchments": 15,
                  "stricter_keys": 86310, "held_predictions": 0, "dates": DATES,
                  "per_basin_keys": {row["gauge_id"]: row["eligible_predictor_keys"] for row in cases["primary"]["cases"]}},
              "allowlist": {"path": OUTCOME_ALLOWLIST, "sha256": PINS[OUTCOME_ALLOWLIST], "active": False,
                            "members": 24, "excludes_held": True},
              "model_fits": 0, "external_acquisition_bytes": 0, "protected_outcome_payload_reads": 0,
              "outcome_access_authorized": False}
    publish(work / "report.json", json_bytes(record))
    return verify_report(work, checksum(work / "report.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-implementation", action="store_true")
    parser.add_argument("--implementation-sha")
    parser.add_argument("--verify-report-sha")
    args = parser.parse_args()
    if args.record_implementation:
        print(json.dumps(record_code(), indent=2))
        return
    work = local_path(WORK)
    if args.verify_report_sha:
        result = verify_report(work, args.verify_report_sha)
    else:
        require(args.implementation_sha, "Provide the pinned inference implementation checksum.")
        lock = work / "active"
        lock.mkdir(mode=0o700)
        try:
            result = execute(args.implementation_sha)
        finally:
            lock.rmdir()
    print(json.dumps({key: result[key] for key in ("status", "gate_C", "gate_D", "compatibility", "normalization", "within_runtime_development_replay",
                                                  "prediction", "replay",
                                                  "allowlist", "model_fits", "protected_outcome_payload_reads")}
                     | {"report": f"{WORK}/report.json", "report_sha256": checksum(work / "report.json")}, indent=2))


if __name__ == "__main__":
    main()
