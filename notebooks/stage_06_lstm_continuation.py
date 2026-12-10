"""Verify accepted S1 evidence and the authorized continuation ledger."""

from collections import Counter
from pathlib import Path

from colab_stage_04_eda import file_digest
from colab_stage_05_xgboost_fit import read_json
from src.data import development_profile as eda
from stage_06_lstm_startup import FOLD, SPLIT, TABLES, VERSION

ARMS = ("E3", "E4")
PARTITIONS = ("I1", "I2")
DESIGN_COUNTS = {"spatial": 3, "temporal": 3, "combined": 12}
CEILING = {"inner": 72, "outer": 36, "total": 108}
S1_PINS = {
    "fit_report.json": "98de85836d7c65927f0f0ea385fbd06304ef14816e81c4ae48c467620b0a5e31",
    "replay.json": "066d7db781614912137e39fdf6126082f628ef2e8b15531b17188fbb958debff",
    "scores/report.json": "5032690c3aab74333a616529702277d504d5df4f32e4327d7ed539a07a029b79",
}


def verify_s1(root):
    folder = root / TABLES / FOLD[1]
    for name, digest in S1_PINS.items():
        eda.require(file_digest(folder / name) == digest, f"Accepted S1 evidence changed: {name}.")
    fit = read_json(folder / "fit_report.json")
    replay = read_json(folder / "replay.json")
    score = read_json(folder / "scores/report.json")
    prediction = fit["predictions"]
    identity = fit["identity"]
    eda.require(fit["fit_attempts_started"] == 6 and fit["selection"]["epoch"] == 5
                and sum(len(slot["checkpoints"]) for slot in fit["ledger"].values()) == 56
                and replay["new_fit_attempts"] == score["fit_attempts_started"] == 0
                and not any(fit["scope"].values()) and score["protected_outcome_files_opened"] == 0
                and file_digest(root / prediction["path"]) == prediction["sha256"]
                == replay["prediction_sha256"] == score["prediction_sha256"]
                and identity["gpu_preflight_sha256"] == file_digest(root / TABLES / "gpu_preflight.json")
                and identity["startup_sha256"] == file_digest(root / TABLES / "startup.json"),
                "Accepted S1 scope, runtime, or prediction evidence differs.")
    for path, digest in identity["code"].items():
        eda.require(file_digest(root / path) == digest, f"Pinned Stage 06 training code changed: {path}.")
    return fit, replay


def schedule(root):
    directory = root / SPLIT
    support = {(row["design"], row["fold"], row["inner"]): row
               for row in eda.read_csv(directory / "inner_partition_support.csv")}
    scheduled = {}
    for row in eda.read_csv(directory / "outer_key_audit.csv"):
        key = row["design"], row["fold"]
        eda.require(key not in scheduled, f"Duplicate Stage 06 outer fold: {key}.")
        reasons = {inner: support[*key, inner]["reason"] for inner in PARTITIONS
                   if support[*key, inner]["status"] != "supported"}
        eda.require(all(reasons.values()), f"Unsupported inner partition has no frozen reason: {key}.")
        phases = ("outer",) if reasons else (*PARTITIONS, "outer")
        scheduled[key] = {"slots": [f"{phase}-{arm}" for phase in phases for arm in ARMS],
                          "unsupported": reasons, "outer_audit": row}
    remaining = {key: item for key, item in scheduled.items() if key != FOLD}
    eda.require(FOLD in scheduled and len(support) == 2 * len(scheduled)
                and Counter(key[0] for key in remaining) == DESIGN_COUNTS
                and sum(len(row["slots"]) - 2 for row in remaining.values()) <= CEILING["inner"],
                "Frozen continuation schedule exceeds the authorized development scope.")
    return scheduled


def started_attempts(outputs, scheduled):
    """Count reserved slots, including failed and partially executed fits."""
    allowed = {(key[1], slot): key for key, item in scheduled.items() if key != FOLD for slot in item["slots"]}
    started = {}
    for marker in sorted((Path(outputs) / "logs" / VERSION).glob("*/*/started.json")):
        slot = marker.parent.parent.name, marker.parent.name
        if slot[0] == FOLD[1]:
            continue
        eda.require(slot in allowed, f"Unexpected Stage 06 fit attempt: {slot}.")
        binding = read_json(marker)
        eda.require(binding["fold"] == slot[0] and f"{binding['phase']}-{binding['arm']}" == slot[1],
                    f"Fit attempt binding changed: {slot}.")
        started[slot] = marker.parent / "failed.json"
    outer = sum(slot.startswith("outer-") for _, slot in started)
    counts = {"inner": len(started) - outer, "outer": outer, "total": len(started)}
    eda.require(all(count <= CEILING[key] for key, count in counts.items()), "Continuation fit-attempt ceiling exceeded.")
    return started, counts


def check_cuda_receipt(root, record, fold, mode):
    from colab_stage_06_lstm_gpu import environment_identity

    path = root / record["cuda_receipt"]
    eda.require(path.is_file() and path.parent == root / TABLES / "validation"
                and file_digest(path) == record["cuda_receipt_sha256"], f"CUDA receipt differs for {fold}/{mode}.")
    got = read_json(path)
    pinned = read_json(root / TABLES / "gpu_preflight.json")
    eda.require((got["fold"], got["mode"]) == (fold, mode) and got["cuda"]["status"] == "passed"
                and environment_identity(got["cuda"]) == environment_identity(pinned)
                and got["colab_test_receipt_sha256"] == read_json(root / TABLES / fold / "fit_report.json")["identity"]["colab_test_receipt_sha256"]
                and got["cuda"]["synthetic_verification"]["scientific_fits"] == 0,
                f"CUDA runtime or test scope differs for {fold}/{mode}.")


def verify_fold(root, outputs, key, item, require_replay=True):
    """Verify one completed fold against the frozen keys and on-disk checkpoint chain."""
    design, fold = key
    folder = outputs / "tables" / VERSION / fold
    fit_path = folder / "fit_report.json"
    fit = read_json(fit_path)
    ledger = fit["ledger"]
    selection = fit["selection"]
    expected_method = "fallback" if item["unsupported"] else "nested_MAE"
    eda.require(fit["status"] == "passed" and fit["fold"] == fold and fit.get("design", design) == design
                and not any(fit["scope"].values()) and set(ledger) == set(item["slots"])
                and fit["fit_attempts_started"] == len(ledger) and selection["method"] == expected_method
                and 1 <= selection["epoch"] <= 30,
                f"Fit report differs from the frozen allocation for {fold}.")
    if expected_method == "fallback":
        eda.require(selection["epoch"] == 15 and selection["reason"] == item["unsupported"],
                    f"Unexpected fallback record for {fold}.")
    if key != FOLD:
        check_cuda_receipt(root, fit, fold, "fit")
    audit = item["outer_audit"]
    prediction = fit["predictions"]
    path = outputs / "predictions" / VERSION / fold / "held_out_predictions.csv.gz"
    eda.require(root / prediction["path"] == path and file_digest(path) == prediction["sha256"]
                and prediction["keys"] == int(audit["prediction_keys"])
                and prediction["key_sha256"] == audit["prediction_key_sha256"], f"Prediction evidence differs for {fold}.")
    for name, digest in fit["tables"].items():
        eda.require(file_digest(folder / name) == digest, f"Fit table changed for {fold}: {name}.")
    reopened = {}
    checkpoint_count = 0
    for slot, line in ledger.items():
        phase, arm = slot.split("-")
        directory = outputs / "logs" / VERSION / fold / slot
        started = directory / "started.json"
        marker = read_json(started)
        epochs = selection["epoch"] if phase == "outer" else selection["epochs_evaluated"]
        eda.require(line["status"] == "completed" and line["attempts_started"] == 1 and line["epochs"] == epochs
                    and file_digest(started) == line["started_sha256"] and not (directory / "failed.json").exists()
                    and (marker["fold"], marker["phase"], marker["arm"]) == (fold, phase, arm)
                    and marker["identity"] == fit["identity"], f"Unexpected fit ledger for {fold}/{slot}.")
        records = line["checkpoints"]
        eda.require([row["epoch"] for row in records] == list(range(epochs + 1))
                    and len(list(directory.glob("epoch-*.json"))) == len(records)
                    and len(list(directory.glob("epoch-*.pt"))) == len(records), f"Unexpected epoch sequence for {fold}/{slot}.")
        for record in records:
            stem = f"epoch-{record['epoch']:02}"
            checkpoint = directory / f"{stem}.pt"
            eda.require(read_json(directory / f"{stem}.json") == record
                        and checkpoint.stat().st_size == record["checkpoint_bytes"]
                        and file_digest(checkpoint) == record["checkpoint_sha256"], f"Invalid {fold}/{slot}/{stem} checkpoint.")
        checkpoint_count += len(records)
        reopened[slot] = {"reopened_epoch": epochs, "checkpoint_sha256": records[-1]["checkpoint_sha256"]}
    replay_path = folder / "replay.json"
    fit_sha = file_digest(fit_path)
    replay_sha = None
    if require_replay or replay_path.exists():
        replay = read_json(replay_path)
        eda.require(replay["status"] == "passed" and replay["new_fit_attempts"] == 0
                    and replay["fit_report_sha256"] == fit_sha and replay["prediction_sha256"] == prediction["sha256"]
                    and replay["verified_fit_slots"] == reopened, f"Fresh-process prediction replay differs for {fold}.")
        if key != FOLD:
            check_cuda_receipt(root, replay, fold, "replay")
        replay_sha = file_digest(replay_path)
    return {"design": design, "fold": fold, "fit_report_sha256": fit_sha, "replay_sha256": replay_sha,
            "checkpoint_receipts": checkpoint_count, "fit_attempts": len(ledger), "prediction": prediction,
            "selection": selection, "benchmarks": fit["benchmarks"]}


def audit_all(root, outputs, scheduled):
    verify_s1(root)
    started, counts = started_attempts(outputs, scheduled)
    completed = {key[1]: verify_fold(root, outputs, key, item) for key, item in scheduled.items()}
    expected = {(key[1], slot) for key, item in scheduled.items() if key != FOLD for slot in item["slots"]}
    eda.require(set(started) == expected and sum(row["fit_attempts"] for row in completed.values()) == counts["total"] + 6,
                "Completed folds differ from the authorized scientific attempt ledger.")
    return {"status": "passed", "folds": completed, "continuation_attempts": counts,
            "total_fit_attempts": counts["total"] + 6,
            "prediction_rows": sum(row["prediction"]["keys"] for row in completed.values()),
            "checkpoint_receipts": sum(row["checkpoint_receipts"] for row in completed.values()),
            "protected_outcome_files_opened": 0}
