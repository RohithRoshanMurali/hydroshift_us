"""Verify Stage 07 preparation inputs without opening protected series or running models."""

import csv
import json
from collections import Counter
from functools import cache
from hashlib import file_digest, sha256
from math import fsum
from pathlib import Path
from statistics import median_low
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.catchment_screen import components, edges_at

TABLES = "outputs/tables"
SCREEN = f"{TABLES}/stage_03_catchment_screen"
LSTM = f"{TABLES}/stage_06_lstm_v1"
XGB = f"{TABLES}/stage_05_xgboost_fit_audit_v1"
INTEGRITY = f"{TABLES}/stage_04_8_integrity_v1.json"
SPLIT = "data/splits/stage_05_xgboost_v1"
WORK = "data/interim/stage_07_gate_c_v1"
DEV_CACHE = "data/interim/stage_03_development_1999_2014/verified_inputs.json"
DEV_CACHE_SHA = "c564cf9f62b5dc97ae8b93beb380065a82e01cff45398a6f4f464425d52fcc7f"
FOLDS = ("S1", "S2", "S3", "S4")
PINS = {
    INTEGRITY: "c3a016e3bc8a4ab694ef76a8ec8e98be45f44ebc69f16a25132c52f4dfed95a7",
    f"{XGB}/report.json": "dadbe6a62ae554d16627feff5f36c1dbbb50eac708f69c31802030cfd4c496d6",
    f"{LSTM}/consolidated/fit_audit.json": "2297869e4262dca929f5d1d952f34790949cb9a988155c83ddc8b09d57d8cc1c",
    f"{LSTM}/consolidated/report.json": "ffe33b1e5833a89037b2fb7b7d652135595cffb236b73051d9af150b22dfb86f",
    f"{LSTM}/diagnostics/report.json": "99fe84d3e3f405c74859435da07ba9fa303a1e1d2c8f5e2c21df10a06b3cf0df",
    f"{LSTM}/validation/colab_20261210T093729474469Z.json":
        "5b8cb453c2202d5ee9135f199ecdb15acdbded45ad45131d950c11fbb0c2ac40",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local_path(relative):
    path = ROOT / relative
    require(path.resolve().is_relative_to(ROOT), "Evidence path escapes the workspace.")
    return path


def read_json(relative):
    return json.loads(local_path(relative).read_bytes())


def rows(relative):
    with local_path(relative).open(newline="") as stream:
        return list(csv.DictReader(stream))


@cache
def digest(relative):
    with local_path(relative).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write_json(relative, obj):
    path = local_path(relative)
    payload = (json.dumps(obj, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists():
        require(path.read_bytes() == payload, f"Existing receipt differs: {relative}.")
    else:
        temp = path.with_suffix(".tmp")
        with temp.open("xb") as stream:
            stream.write(payload)
        temp.replace(path)
    return sha256(payload).hexdigest()


def checked(pinned, relative, expected):
    require(digest(relative) == expected, f"Checksum mismatch: {relative}.")
    pinned[relative] = expected


def check_development():
    pinned = {}
    for relative, expected in PINS.items():
        checked(pinned, relative, expected)
    integrity = read_json(INTEGRITY)
    startup = read_json(f"{LSTM}/startup.json")
    require(integrity["status"] == startup["status"] == "passed"
            and not any(integrity["scope"].values()) and startup["protected_outcome_files_opened"] == 0
            and len(startup["evidence_pins"]) == 311 and len(integrity["sha256"]) == 221,
            "Unexpected scope in the accepted evidence.")
    for receipt in (integrity["sha256"], startup["evidence_pins"]):
        for relative, expected in receipt.items():
            checked(pinned, relative, expected)
    checked(pinned, "configs/stage_06_lstm_v1.json", startup["stage_06_config_sha256"])
    checked(pinned, "docs/stage_06_lstm_protocol.md", startup["stage_06_protocol_sha256"])
    for suffix, expected in read_json(f"{SCREEN}.json")["outputs"].items():
        checked(pinned, suffix, expected)
    final = read_json(f"{TABLES}/stage_03_final_integrity.json")
    require(final["scope"]["protected_outcome_members_opened"] == 0, "Invalid Stage 03 scope.")
    for part in ("authoritative_daily", "derived_daily"):
        checked(pinned, final[part]["path"], final[part]["sha256"])
    for relative, record in final["outputs"].items():
        checked(pinned, relative, record["sha256"] if isinstance(record, dict) else record)

    frozen_keys = {row["fold"]: row for row in rows(f"{SPLIT}/outer_key_audit.csv")}
    xgb = read_json(f"{XGB}/report.json")
    lstm = read_json(f"{LSTM}/consolidated/fit_audit.json")
    require(frozen_keys.keys() == xgb["folds"].keys() == lstm["folds"].keys() and len(frozen_keys) == 19,
            "Development fold identities differ.")
    counts = Counter()
    for fold, key in sorted(frozen_keys.items()):
        x = xgb["folds"][fold]
        checked(pinned, x["receipt_file"], x["receipt_sha256"])
        checked(pinned, x["prediction_file"], x["prediction_sha256"])
        fit = read_json(x["receipt_file"])
        require(not any(fit["scope"].values()) and len(fit["fit_receipt_sha256"]) == 14,
                f"XGBoost fit scope differs in {fold}.")
        for slot, expected in fit["fit_receipt_sha256"].items():
            checked(pinned, f"outputs/logs/stage_05_xgboost_v1/{fold}/{slot}/report.json", expected)
        counts["xgboost_attempts"] += len(fit["fit_receipt_sha256"])

        l = lstm["folds"][fold]
        pred = l["prediction"]
        require(x["prediction_rows"] == pred["keys"] == int(key["prediction_keys"])
                and x["prediction_key_sha256"] == pred["key_sha256"] == key["prediction_key_sha256"],
                f"Prediction keys differ in {fold}.")
        counts["predictor_keys"] += pred["keys"]
        checked(pinned, pred["path"], pred["sha256"])
        fit_path, replay_path = (f"{LSTM}/{fold}/{name}.json" for name in ("fit_report", "replay"))
        checked(pinned, fit_path, l["fit_report_sha256"])
        checked(pinned, replay_path, l["replay_sha256"])
        fit, replay = read_json(fit_path), read_json(replay_path)
        require(fit["status"] == replay["status"] == "passed" and not any(fit["scope"].values())
                and len(fit["ledger"]) == fit["fit_attempts_started"] == l["fit_attempts"] == 6
                and replay["new_fit_attempts"] == 0 and replay["prediction_sha256"] == pred["sha256"]
                and replay["fit_report_sha256"] == l["fit_report_sha256"], f"LSTM receipt differs in {fold}.")
        for report in (fit, replay):
            if "cuda_receipt" in report:
                checked(pinned, report["cuda_receipt"], report["cuda_receipt_sha256"])
        for name, expected in fit["tables"].items():
            checked(pinned, f"{LSTM}/{fold}/{name}", expected)
        reopened = {}
        checkpoint_count = 0
        for slot, line in fit["ledger"].items():
            directory = f"outputs/logs/stage_06_lstm_v1/{fold}/{slot}"
            checked(pinned, f"{directory}/started.json", line["started_sha256"])
            require(line["status"] == "completed" and line["attempts_started"] == 1
                    and not local_path(f"{directory}/failed.json").exists()
                    and [r["epoch"] for r in line["checkpoints"]] == list(range(line["epochs"] + 1)),
                    f"LSTM attempt ledger differs in {fold}.")
            for checkpoint in line["checkpoints"]:
                stem = f"{directory}/epoch-{checkpoint['epoch']:02}"
                require(read_json(f"{stem}.json") == checkpoint
                        and local_path(f"{stem}.pt").stat().st_size == checkpoint["checkpoint_bytes"],
                        f"LSTM checkpoint metadata differs in {fold}.")
                checked(pinned, f"{stem}.pt", checkpoint["checkpoint_sha256"])
                pinned[f"{stem}.json"] = digest(f"{stem}.json")
                checkpoint_count += 1
            reopened[slot] = {"reopened_epoch": line["epochs"],
                              "checkpoint_sha256": line["checkpoints"][-1]["checkpoint_sha256"]}
        require(reopened == replay["verified_fit_slots"] and checkpoint_count == l["checkpoint_receipts"],
                f"LSTM replay checkpoint chain differs in {fold}.")
        counts["lstm_attempts"] += l["fit_attempts"]
        counts["lstm_checkpoints"] += checkpoint_count
        counts["replay_receipts"] += 1
    for suffix in ("consolidated", "diagnostics"):
        report = read_json(f"{LSTM}/{suffix}/report.json")
        require(report["status"] == "passed" and not any(report["scope"].values()),
                f"Stage 06 report has unexpected scope: {suffix}.")
        for name, record in report["tables"].items():
            checked(pinned, f"{LSTM}/{suffix}/{name}", record["sha256"])
        for relative, expected in report.get("learning_curves", report.get("figures", {})).items():
            checked(pinned, relative, expected)
    score = read_json(f"{LSTM}/consolidated/report.json")
    checked(pinned, score["scored_case_file"], score["scored_case_sha256"])
    checked(pinned, f"{LSTM}/S1/scores/report.json",
            "5032690c3aab74333a616529702277d504d5df4f32e4327d7ed539a07a029b79")
    require(score["fit_audit_sha256"] == PINS[f"{LSTM}/consolidated/fit_audit.json"]
            and sum(score["scorable_cases"].values()) == 304365, "Stage 06 score linkage differs.")
    names = ("reference", "B1", "B2", "E1", "E2", "E3", "E4")
    spatial = {row["flow"]: [round(row[f"{name}_MAE_mm_day"], 3) for name in names]
               for row in score["primary_scores"] if row["design"] == "spatial"}
    require(spatial == {"all_flow": [2.042, 1.696, 1.964, 1.289, 1.392, 1.187, 1.349],
                        "high_flow": [12.590, 8.469, 9.298, 7.722, 8.130, 7.292, 7.877]}
            and all(row["E3_MAE_mm_day"] < row["E4_MAE_mm_day"] for row in score["primary_scores"]),
            "The accepted spatial MAE or LSTM source comparison differs.")
    intervals = [r for r in rows(f"{LSTM}/consolidated/paired_uncertainty.csv")
                 if (r["candidate"], r["comparator"]) in {("E3", "E1"), ("E4", "E2")}
                 and (r["population"], r["quality"], r["metric"]) == ("A", "primary", "delta_MAE")]
    require(len(intervals) == 24 and all(float(r["ci_2_5"]) <= 0 <= float(r["ci_97_5"]) for r in intervals),
            "The primary LSTM versus XGBoost interval evidence differs.")
    test = read_json(f"{LSTM}/validation/colab_20261210T093729474469Z.json")
    checked(pinned, test["log"]["path"], test["log"]["sha256"])
    require(test["test_summary"] == {"expected_failures": 0, "failures": 0, "passed": 168, "run": 168, "skips": []}
            and test["protected_outcome_files_opened"] == test["scientific_fits"] == 0,
            "The accepted scientific runtime receipt differs.")
    require(counts == {"xgboost_attempts": 266, "lstm_attempts": 114, "lstm_checkpoints": 1604,
                       "replay_receipts": 19, "predictor_keys": 313146}, "Development audit totals differ.")
    return {"files": pinned, "counts": dict(counts), "spatial_mae": spatial, "scientific_runtime_tests_passed": 168}


def check_population():
    inventory = read_json(f"{SCREEN}_connectivity.json")
    groups = inventory["groups"]
    protected = read_json(f"{SCREEN}_protected_groups.json")
    catalog = {row["gauge_id"]: row for row in rows(f"{SCREEN}_candidates.csv")}
    members = {key: row["members"] for key, row in groups.items()}
    reverse = {gauge: key for key, gauges in members.items() for gauge in gauges}
    require(components(catalog, edges_at(inventory["edges_and_positive_intersections"])) == members,
            "The frozen connectivity graph does not reproduce the group inventory.")
    require(len(groups) == 624 and len(catalog) == len(reverse) == 671
            and all(reverse[gauge] == row["group_id"] for gauge, row in catalog.items()),
            "Invalid catalog or frozen group mapping.")
    pool = protected["groups"]
    require(len(pool) == 443 and all(groups[key] == row and not row["contains_geometry_review_member"]
                                    for key, row in pool.items()), "Invalid protected candidate assignments.")
    development_rows = read_json(f"{SCREEN}_development_manifest.json")["proposed"]
    inspected = {row["gauge_id"] for row in development_rows}
    linked = {reverse[gauge] for gauge in inspected}
    require(len(inspected) == len(linked) == 30 and linked == set(protected["grouping_excluded_from_test"])
            and not linked.intersection(pool), "Development is not isolated from the protected assignments.")
    require(digest(DEV_CACHE) == DEV_CACHE_SHA, "Inspected development source inventory changed.")
    sources = read_json(DEV_CACHE)
    require(set(sources["gauges"]) == inspected
            and {key.removesuffix("/discharge") for key in sources["camels"] if key.endswith("/discharge")} == inspected,
            "The development archive read receipts do not match the excluded population.")
    held = set(protected["uninspected_groups_held_for_review"])
    require(len(held) == 151 and set(groups) == set(pool) | linked | held and not (held & (set(pool) | linked)),
            "The protected and held populations do not reconcile.")
    eligible = {gauge for row in pool.values() for gauge in row["metadata_eligible_members"]}
    invalid = {gauge for gauge, row in catalog.items() if row["native_geometry_valid"] != "True"}
    held_gauges = {gauge for key in held for gauge in members[key]}
    require(len(eligible) == 457 and len(invalid) == 163 and invalid <= held_gauges
            and len(held_gauges - invalid) == 18 and not eligible.intersection(held_gauges | inspected)
            and all(catalog[g]["grouping_geometry_status"] == "native"
                    and not json.loads(catalog[g]["eligibility_exclusions"]) for g in eligible),
            "Geometry holds or protected candidate membership changed.")
    model = rows(f"{TABLES}/stage_03_modelling_eligibility_v1.csv")
    recorded = read_json(INTEGRITY)
    named = {row["gauge_id"] for row in model if row["spatial_support_status"] == "provisional_primary_hold"}
    area_flags = {row["gauge_id"] for row in model if row["area_definition_disagreement_over_10_percent"] == "True"}
    require(named == set(recorded["geometry_holds"]) and area_flags - named == set(recorded["additional_area_flags"])
            and {row["gauge_id"] for row in model} == inspected and named <= inspected,
            "The named development holds or area flags differ.")
    roles = rows("data/splits/stage_04_baselines_v1/fold_roles.csv")
    require(len(roles) == recorded["fold_role_rows"] == 594
            and {row["gauge_id"] for row in roles} == inspected - named
            and all(row["group_id"] == reverse[row["gauge_id"]] and row["group_id"] not in pool for row in roles),
            "Frozen development roles differ from the permitted modelling population.")
    return catalog, eligible, {"catalog_gauges": len(catalog), "connectivity_groups": len(groups),
                              "protected_candidate_groups": len(pool), "protected_candidate_gauges": len(eligible),
                              "inspected_development_gauges": len(inspected), "excluded_development_groups": len(linked),
                              "excluded_development_linked_gauges": sum(len(members[key]) for key in linked),
                              "uninspected_held_groups": len(held), "native_invalid_held_gauges": len(invalid),
                              "native_valid_held_gauges": len(held_gauges - invalid),
                              "named_development_holds": sorted(named),
                              "additional_development_area_flags": sorted(area_flags - named)}


def proposed_parameters():
    """Reduce accepted spatial inner-selection records without new fits or holdout scoring."""
    xgb = [read_json(f"{TABLES}/stage_05_xgboost_v1/{fold}/report.json")["selection"] for fold in FOLDS]
    lstm = read_json(f"{LSTM}/consolidated/fit_audit.json")["folds"]
    expected = {(d, n) for d in (2, 4, 6) for n in (128, 256, 512)}
    queries = [{(r["max_depth"], r["rounds"]): r["mean_mae_mm_day"] for r in fit["candidates"]} for fit in xgb]
    require(all(query.keys() == expected for query in queries) and
            all(lstm[fold]["selection"]["method"] == "nested_MAE" for fold in FOLDS),
            "Accepted spatial selection evidence is incomplete. Stop for review.")
    candidates = [(fsum(q[d, n] for q in queries) / len(FOLDS), n, d) for d, n in expected]
    _, rounds, depth = min(candidates)
    epochs = [lstm[fold]["selection"]["epoch"] for fold in FOLDS]
    return {"spatial_folds": list(FOLDS),
            "xgboost_candidates": [{"depth": d, "rounds": n, "mean_inner_mae_mm_day": s}
                                   for s, n, d in sorted(candidates)],
            "shared_xgboost_depth": depth, "shared_xgboost_rounds": rounds,
            "lstm_fold_selected_epochs": epochs, "shared_lstm_epochs": median_low(epochs)}


def run():
    development = check_development()
    _, _, protected = check_population()
    parameters = proposed_parameters()
    return {"status": "passed", "stage_06": "CLOSED CONDITIONAL", "gate_C": "PENDING",
            "development": development, "population": protected, "proposed_parameters": parameters,
            "scope": {"new_research_data_bytes": 0, "new_fits": 0, "protected_series_opened": 0,
                      "protected_assignments_released": 0}}


if __name__ == "__main__":
    summary = run()
    filename = f"{WORK}/evidence_audit.json"
    print(json.dumps({"receipt": filename, "sha256": write_json(filename, summary),
                      "pinned_development_files": len(summary["development"]["files"]),
                      "development": summary["development"]["counts"], "population": summary["population"],
                      "parameters": summary["proposed_parameters"]}, indent=2))
