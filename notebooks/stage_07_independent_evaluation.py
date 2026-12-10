"""Guard authorized Stage 07 outcome access, scoring, and the prediction lock."""

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from stage_07_evidence_audit import ROOT, local_path, read_json, require
from stage_07_final_development import checksum, directories, stage_code
from stage_07_gate_c_freeze import BUNDLE, FREEZE, GATE, OUTCOME_ALLOWLIST
from stage_07_outcome_broker import (approved_ranges, extract, frozen_file, no_external_requests,
                                     receipt, utc_now, verified_index)
from stage_07_prediction_lock import PREDICTOR_FILES, WORK as PRED_WORK, verify_report

DEST = "data/interim/stage_07_independent_v1"
MANIFEST = f"{DEST}/implementation.json"
WORKER = "notebooks/stage_07_independent_scoring_worker.py"
PROTOCOL = "docs/stage_07_independent_evaluation_protocol.md"
EVALUATION = "src/evaluation/independent_scoring.py"
PRED_FILE = f"{PRED_WORK}/snapshot/predictions.csv"
LOCK_FILE = f"{PRED_WORK}/snapshot/lock.json"
PINS = {
    PRED_FILE: "058b7861d16e17aa90dea9c7d174b84f7b435d73d717f8a4e91963c7228d7517",
    LOCK_FILE: "071d711d653a3f07c5fc273e8f03b57d6fc3b2bbaf1391771d21f9771d5d118a",
    f"{PRED_WORK}/report.json": "862bf19869569f9091686ec7aa13ca122112ea1a126629e9d0af26acb4580968",
    f"{PRED_WORK}/attempts/20261210T184118-ea669b17/exact_replay.json": "74a1dfc6b715dd9816002d97946bd861ce13580b5a6dc69d384f6917f74d87e1",
    GATE: "dd73dea2b8526389712375692467bf17f9aed59c4282164e590179f87eb81f06",
    OUTCOME_ALLOWLIST: "be2ffe06064a1908b850cd89edb846b756a975aedb80c603792a011af39f8d2f",
}
KEY_SHA = "43fcbbd49aa0faae691b2205b1500bd81a48462fbc1270b4707869fd5a95ae16"
DEV_PINS = {
    "stage_04_baseline_scores_v1": "9f8afd3c7fcc3c5678a19e6a3904f41fdac34ad0487a00dae166c4498f063d5c",
    "stage_05_xgboost_scores_v1": "ec5eceaec0fc93e0f6a43fd76e4fa110a1c91ab7f058b2ff60442abf34acd513",
    "stage_06_lstm_v1/consolidated": "73a0cdcb6de5f60e4e1571ebe51f54f231cfd488f7dd1f8abba1f21a6cc6f2f3",
}
STAGED_CODE = (
    WORKER, EVALUATION, "src/evaluation/development_scoring.py", "src/evaluation/baseline_results.py",
    "src/evaluation/baseline_uncertainty.py", "src/data/development_profile.py", "src/data/multiyear_coverage.py",
    "src/data/static_predictors.py", "src/data/pilot_processing.py", "src/data/catchment_screen.py",
    "notebooks/stage_07_training_isolation.py", "notebooks/stage_07_outcome_broker.py",
    "notebooks/stage_07_predictor_access.py", "notebooks/stage_07_metadata_plan.py", "notebooks/stage_07_evidence_audit.py",
    "tests/test_stage_04_baseline_scores.py", "tests/test_stage_04_scoring_support.py",
    "tests/test_stage_07_independent_scoring.py",
)
CODE = (*STAGED_CODE, PROTOCOL, "notebooks/stage_07_independent_evaluation.py",
        "notebooks/stage_07_independent_reporting.py")


def pin(path, expected):
    require(path.is_file() and not path.is_symlink() and checksum(path) == expected,
            f"A required SHA-256 differs for {path.name}.")


def reference(path):
    return {"path": path.relative_to(ROOT).as_posix(), "sha256": checksum(path), "bytes": path.stat().st_size}


def manifest_payload():
    return {"protocol": PROTOCOL, "frozen_inputs": PINS, "development_scores": DEV_PINS,
            "implementation": {name: checksum(local_path(name)) for name in CODE}}


def verify_prediction_lock(*, reconcile_permissions=False):
    for relative, expected in PINS.items():
        pin(local_path(relative), expected)
    mode = {}
    for relative in (PRED_FILE, LOCK_FILE):
        path = local_path(relative)
        before = stat.S_IMODE(path.stat().st_mode)
        if before & 0o222 and reconcile_permissions:
            path.chmod(0o400)
        after = stat.S_IMODE(path.stat().st_mode)
        require(after & 0o222 == 0, "Drive snapshot is writable.")
        mode[path.name] = {"before": oct(before), "after": oct(after)}
        pin(path, PINS[relative])
    record = verify_report(local_path(PRED_WORK), PINS[f"{PRED_WORK}/report.json"])
    replay = record["replay"]
    lock = record["prediction"]
    require(replay["status"] == "passed" and replay["byte_for_byte_match"]
            and replay["prediction_sha256"] == lock["prediction_sha256"] == PINS[PRED_FILE]
            and replay["prediction_key_sha256"] == lock["prediction_key_sha256"] == KEY_SHA
            and (replay["rows"], replay["columns"]) == (138096, 16)
            and replay["protected_outcome_payload_reads"] == replay["model_fits"] == 0,
            "Exact protected prediction replay binding differs.")
    return {"verified_at_utc": utc_now(), "prediction_file": reference(local_path(PRED_FILE)),
            "prediction_lock": reference(local_path(LOCK_FILE)), "replay": record["receipts"]["exact_replay"],
            "prediction_key_sha256": KEY_SHA, "binding": lock["binding"],
            "rows": lock["rows"], "columns": lock["columns"], "read_only_modes": mode,
            "prior_linked_receipts_verified": len(record["receipts"])}


def source_scope():
    gate = read_json(GATE)
    bundle = read_json(f"{BUNDLE}/report.json")
    scope = read_json(FREEZE)["predictor_archive_scope"]
    population = {}
    files = gate["populations"]
    for role in ("primary", "stricter", "held"):
        pin(local_path(files[role]["path"]), files[role]["sha256"])
        population[role] = read_json(files[role]["path"])
    primary = {r["gauge_id"]: r for r in population["primary"]["cases"]}
    strict = [r["gauge_id"] for r in population["stricter"]["cases"]]
    held = [r["gauge_id"] for r in population["held"]["cases"]]
    approved = read_json(OUTCOME_ALLOWLIST)
    require(len(primary) == len({r["group_id"] for r in primary.values()}) == 24 and len(set(strict)) == 15
            and len(held) == 1 and set(strict) <= primary.keys() and not primary.keys() & set(held)
            and sum(r["eligible_predictor_keys"] for r in primary.values()) == 138096
            and sum(primary[g]["eligible_predictor_keys"] for g in strict) == 86310
            and [r["gauge_id"] for r in approved["members"]] == sorted(primary)
            and approved["archive_identity"] == scope["archive_identity"]
            and approved["index_sha256"] == scope["index_sha256"],
            "Exact outcome member manifest, population, hold or index differs.")
    rows = approved["members"]
    index = verified_index(local_path(scope["index"]), scope["index_sha256"])
    approved_ranges(index, rows, scope["archive_identity"]["bytes"])
    for name in PREDICTOR_FILES:
        relative = f"primary_proposal/{name}"
        pin(local_path(f"{BUNDLE}/{relative}"), bundle["artifacts"][relative]["sha256"])
    spatial_name = "spatial_disposition.json"
    pin(local_path(f"{BUNDLE}/{spatial_name}"), bundle["artifacts"][spatial_name]["sha256"])
    spatial = read_json(f"{BUNDLE}/{spatial_name}")
    directory = f"{Path(BUNDLE).parent}/verified_daymet"
    pin(local_path(f"{directory}/receipt.json"), bundle["daymet_receipt_sha256"])
    payloads = {r["gauge_id"]: r for r in read_json(f"{directory}/receipt.json")["daymet_opened"]}
    keep = ("strict_subset_exclusions", "primary_hold_reasons", "native_geometry_valid", "outlet_distance_m",
            "largest_cell_weight", "small_or_dominant_cell", "steep_mean_slope", "grid_coverage_fraction",
            "potential_coastal_region_geographic_proxy", "unobserved_aggregation_footprint",
            "polygon_km2", "fabric_km2", "gages2_km2", "daymet_header_area_km2", "archive_station_area_km2",
            "archive_physical_area_km2", "archive_physical_elev_m", "archive_physical_slope_m_per_km",
            "fabric_minus_gages2_fraction", "native_polygon_minus_daymet_fraction")
    for g, row in primary.items():
        original = local_path(f"{directory}/{g}.daymet")
        pin(original, payloads[g]["sha256"])
        with original.open("rb") as handle:
            handle.readline()
            handle.readline()
            area = float(handle.readline())
        require(isfinite(area) and area > 0 and area / 1e6 == spatial[g]["daymet_header_area_km2"]
                and spatial[g]["stratum"] == row["stratum"] and not spatial[g]["primary_hold_reasons"],
                "The approved Daymet header area or basin metadata differs.")
        row.update(daymet_header_area_m2=area, **{name: spatial[g][name] for name in keep})
    archive = local_path(scope["archive"])
    require(archive.is_file() and not archive.is_symlink() and archive.stat().st_size == scope["archive_identity"]["bytes"],
            "The approved local CAMELS archive is unavailable or has a different byte size.")
    return archive, local_path(scope["index"]), approved, primary, strict


def stage_role(parent, mode, manifest, denials):
    stage = parent / mode
    directories(stage)
    stage_code(stage, {name: manifest["implementation"][name] for name in STAGED_CODE})
    incoming = stage / "input"
    (incoming / "isolation_canary.txt").write_text("development-only\n")
    (incoming / "permission_challenge.json").write_text(json.dumps({k: str(v) for k, v in denials.items()}))
    return stage


def run_worker(stage, mode, output):
    output.mkdir(mode=0o700)
    start = perf_counter()
    env = {**dict.fromkeys(("MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"), "2"),
           "OMP_DYNAMIC": "FALSE", "MKL_DYNAMIC": "FALSE", "CUDA_VISIBLE_DEVICES": "", "LC_ALL": "C.UTF-8",
           "HOME": str(stage / "output"), "TMPDIR": str(stage / "output/tmp"),
           "MPLCONFIGDIR": str(stage / "output/tmp"), "MPLBACKEND": "Agg",
           "PATH": "/usr/local/bin:/usr/bin:/bin", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    with TemporaryDirectory(prefix="worker_root_", dir=stage) as jail, (output / "worker.log").open("xb") as log:
        os.chmod(jail, 0o755)
        result = subprocess.run([sys.executable, "-B", "-u", str(stage / "code" / WORKER), mode],
                                cwd=stage / "code", env={**env, "HYDROSHIFT_WORKER_ROOT": jail},
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, close_fds=True)
        log.flush()
        os.fsync(log.fileno())
    log_path = output / "worker.log"
    log_path.chmod(0o400)
    file_list = ("isolation.json", "runtime.json", "tests.json") if result.returncode else sorted(
        path.name for path in (stage / "output").iterdir() if path.is_file())
    for name in file_list:
        path = stage / "output" / name
        if path.is_file():
            frozen_file(output / name, path.read_bytes())
    require(result.returncode == 0, f"{mode} worker exited with {result.returncode}.\n" +
            "\n".join(log_path.read_text(errors="replace").splitlines()[-22:]))
    return {"pid_isolated_process": True, "wall_seconds": perf_counter() - start,
            "receipts": {p.name: reference(p) for p in sorted(output.iterdir()) if p.is_file()}}


def verify_extraction(path, allowed):
    import zlib

    result = json.loads((path / "extraction_manifest.json").read_bytes())
    activation = json.loads((path / "activation.json").read_bytes())
    preflight = [p for p in path.parent.glob("attempts/*/preflight.json") if checksum(p) == activation["preflight_sha256"]]
    require(len(preflight) == 1 and json.loads(preflight[0].read_bytes())["status"] == "passed"
            and activation["preflight_sha256"] == result["preflight_sha256"],
            "Extraction is missing its verified original live preflight.")
    require(result["status"] == "verified" and result["actual_members"] == result["authorized_members"] == 24
            and result["source_allowlist_sha256"] == PINS[OUTCOME_ALLOWLIST]
            and result["archive_identity"] == allowed["archive_identity"]
            and result["index_sha256"] == allowed["index_sha256"], "Completed extraction identity differs.")
    originals = path / "raw_members"
    require({p.name for p in originals.iterdir()} == {f"{r['gauge_id']}.txt" for r in allowed["members"]},
            "Raw outcome directory contains unapproved members.")
    for row, entry in zip(result["members"], allowed["members"], strict=True):
        require(all(row[k] == v for k, v in entry.items()), "A broker member binding differs.")
        original = originals / f"{entry['gauge_id']}.txt"
        pin(original, row["raw_sha256"])
        require(row["file"] == original.relative_to(path).as_posix() and row["crc_verified"]
                and original.stat().st_size == row["raw_bytes"] == entry["member_bytes"]
                and f"{zlib.crc32(original.read_bytes()):08x}" == entry["member_crc32"],
                "A saved original member size or CRC differs.")
    pin(path / "windowed_observations.csv", result["windowed_observations_sha256"])
    pin(path / "raw_outcome_checksums.json", result["raw_outcome_checksums_sha256"])
    return result


def evaluate(expected):
    from stage_07_independent_reporting import compare_development

    started = perf_counter()
    destination = local_path(DEST)
    pin(local_path(MANIFEST), expected)
    manifest = read_json(MANIFEST)
    require(manifest == manifest_payload(), "The evaluation implementation or fixed protocol changed.")
    require(not (destination / "report.json").exists(), "The independent evaluation report already exists.")
    require(shutil.disk_usage(destination).free >= 1_000_000_000 and os.geteuid() == 0
            and sys.platform == "linux" and Path("/content/drive").is_dir(),
            "Run scoring in the Colab Linux launcher with at least 1 GB free in Drive.")
    network = no_external_requests()
    before = verify_prediction_lock(reconcile_permissions=True)
    archive, index, allowed, population, strict = source_scope()
    for name, sha in DEV_PINS.items():
        pin(local_path(f"outputs/tables/{name}/basin_pooled_scores.csv"), sha)
    from src.evaluation.independent_scoring import load_predictions
    load_predictions(local_path(PRED_FILE), population, strict)
    attempt = destination / "attempts" / (utc_now().replace(":", "").replace(".", "-") + "_" + uuid4().hex[:8])
    attempt.mkdir(mode=0o700, parents=True)
    receipt(attempt / "pre_scoring_prediction_lock.json", before)
    raw_path = destination / "authorized_outcomes"
    with TemporaryDirectory(prefix="hydroshift_independent_", dir="/content") as temp:
        work = Path(temp)
        work.chmod(0o755)
        canary = work / "outside_window.txt"
        canary.write_text("synthetic outside-scope record\n")
        denials = {"mixed_raw_CAMELS_archive": archive, "full_outcome_storage": raw_path,
                   "outside_window_synthetic": canary, "original_prediction_snapshot": local_path(PRED_FILE),
                   "held_predictor_bundle": local_path(f"{BUNDLE}/held/daily_weather.csv"),
                   "unapproved_development_data": local_path(
                       read_json(GATE)["configuration"]).parent / "slots",
                   "launcher_root": Path(f"/proc/{os.getpid()}/root"), "drive_repository": ROOT}
        print("Running protected outcome policy tests and live scoring isolation preflight.", flush=True)
        preflight = run_worker(stage_role(work, "preflight", manifest, denials), "preflight", attempt / "preflight")
        receipt(attempt / "preflight.json", {"status": "passed", **preflight, "network": network,
                                             "authorized_outcome_members_extracted_in_preflight": 0,
                                             "verified_at_utc": utc_now(), "allowlist_sha256": PINS[OUTCOME_ALLOWLIST]})
        checkpoint = checksum(attempt / "preflight.json")
        # Require the same immutable prediction hashes again immediately before the first broker call.
        for name in (PRED_FILE, LOCK_FILE):
            pin(local_path(name), PINS[name])
            require(local_path(name).stat().st_mode & 0o222 == 0, "Prediction lock permissions changed after preflight.")
        if raw_path.exists():
            require((raw_path / "extraction_manifest.json").is_file(),
                    "An interrupted outcome extraction exists. Preserve its receipts for Master Chat review.")
        else:
            print("Verifying the pinned local CAMELS archive, then opening only the 24 approved USGS members.", flush=True)
            extract(archive, index, allowed, PINS[OUTCOME_ALLOWLIST], raw_path, checkpoint)
        extraction = verify_extraction(raw_path, allowed)
        stage = stage_role(work, "score", manifest, denials)
        incoming = stage / "input"
        files = {"predictions.csv": PINS[PRED_FILE],
                 "windowed_observations.csv": extraction["windowed_observations_sha256"]}
        for name, path in (("predictions.csv", local_path(PRED_FILE)),
                           ("windowed_observations.csv", raw_path / "windowed_observations.csv")):
            shutil.copyfile(path, incoming / name)
            (incoming / name).chmod(0o444)
            pin(incoming / name, files[name])
        (incoming / "scope.json").write_text(json.dumps({"primary": population, "stricter": strict, "files": files}))
        print("Scoring the window-limited matched observations in an isolated worker.", flush=True)
        try:
            score_worker = run_worker(stage, "score", attempt / "scores")
        finally:
            after = verify_prediction_lock()
            receipt(attempt / "post_scoring_prediction_lock.json", after)
    compare_development(ROOT, attempt / "scores", attempt, DEV_PINS)
    result = json.loads((attempt / "scores/scoring_result.json").read_bytes())
    evidence = {p.relative_to(attempt).as_posix(): reference(p) for p in sorted(attempt.rglob("*")) if p.is_file()}
    report = {
        "status": "independent_spatial_evaluation_verified", "gate_A": "CONDITIONAL PASS", "gate_B": "CONDITIONAL PASS",
        "gate_C": "CONDITIONAL PASS", "gate_D": "PENDING", "stage_08_authorized": False,
        "prediction_csv_sha256": PINS[PRED_FILE], "canonical_prediction_key_sha256": KEY_SHA,
        "prediction_lock_sha256": PINS[LOCK_FILE], "implementation_sha256": expected,
        "outcome_allowlist_sha256": PINS[OUTCOME_ALLOWLIST],
        "outcome_extraction_manifest": reference(raw_path / "extraction_manifest.json"),
        "access_activation": reference(raw_path / "activation.json"),
        "raw_outcome_checksums": reference(raw_path / "raw_outcome_checksums.json"),
        "extraction_access_receipts": {p.name: reference(p) for p in sorted(raw_path.glob("access_*.json"))},
        "first_protected_outcome_access_at_utc": extraction["first_protected_outcome_access_at_utc"],
        "authorized_outcome_members": extraction["authorized_members"], "actual_outcome_members": extraction["actual_members"],
        "unapproved_outcome_members_opened": 0, "held_catchment_outcomes_opened": 0,
        "strict_predictor_keys": 86310, "prediction_columns": 16, "prediction_file_unchanged": True,
        "no_post_test_optimization": True, "scoring_worker_wall_seconds": score_worker["wall_seconds"],
        "wall_seconds": perf_counter() - started, "result": result, "artifacts": evidence,
        "closure_handoff": reference(attempt / "stage_07_closure_handoff.md"),
    }
    receipt(destination / "report.json", report)
    return {"status": report["status"], "gate_D": report["gate_D"], "report": reference(destination / "report.json"),
            "handoff": report["closure_handoff"], "rows": result["locked_keys"],
            "outcome_members_extracted": extraction["actual_members"], "observation_flow": result["observation_flow"],
            "primary_contrasts": result["primary_contrasts"], "event_support": result["event_support"],
            "post_scoring_lock_hash": PINS[LOCK_FILE], "model_fits": 0, "new_predictions": 0}


def main():
    cli = argparse.ArgumentParser()
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--record-implementation", action="store_true")
    group.add_argument("--verify-lock-only", action="store_true")
    group.add_argument("--implementation-sha")
    args = cli.parse_args()
    if args.record_implementation:
        path = local_path(MANIFEST)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        receipt(path, manifest_payload())
        result = reference(path)
    elif args.verify_lock_only:
        result = verify_prediction_lock()
        source_scope()  # only pinned metadata, Daymet headers, and the CAMELS file stat
        result["allowlist_scope_verified"] = 24
    else:
        result = evaluate(args.implementation_sha)
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
