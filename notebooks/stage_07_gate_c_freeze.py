"""Bind the approved evaluation metadata without opening a raw archive or series."""

from collections import Counter

from stage_07_evidence_audit import checked, digest, read_json, require, write_json
from stage_07_metadata_plan import OUTCOME
from stage_07_predictor_freeze import BASELINE, CONTRACT, EXACT, FEATURES, FREEZE, LSTM, SCORING, TRAIN_KEYS, WORK, XGB

DEST = "data/interim/stage_07_final_development_v1"
BUNDLE = f"{WORK}/predictor_bundle"
GATE = f"{DEST}/gate_c_freeze.json"
CONFIG = f"{DEST}/final_configuration.json"
GPU = "outputs/tables/stage_06_lstm_v1/gpu_preflight.json"
XGB_ENV = "outputs/tables/stage_05_xgboost_v1/S1/report.json"
POPULATIONS = f"{DEST}/populations.json"
SLOTS = ("regional_reference", "B1", "B2", "E1", "E2", "E3", "E4")
DATES = ["1999-04-01", "2014-12-31"]
DATES_WEATHER = ["1999-01-01", "2014-12-30"]
FLAGS = {"A": 143066, "A:e": 9365}
INTEGRATION = "outputs/tables/stage_03_static_integration_manifest_v1.json"
OUTCOME_ALLOWLIST = f"{BUNDLE}/protected_outcome_allowlist_proposal.json"
PROTOCOL = "docs/stage_07_final_development_training.md"
EXPECTED = {
    FREEZE: "198bcfad1b14811a7bc872f881ca402861c7dd0d6974ebbc1816fbb67fd6dc7b",
    TRAIN_KEYS: "78af6ff088a3f4e9ba10273982589d1c186bd377a78d9dd8fb0479aef434e95f",
    EXACT: "9fe8f9661435bc58b4b169429db21653392ac5e48ce02cd7b082ebe61cf84004",
    f"{WORK}/predictor_bundle_verification.json": "c380936f52552cafceb024440083c24c4982b5d17be79ad7164ec44af7053452",
    f"{BUNDLE}/report.json": "af602e2df12c0a295637fca5617ec7f487430b7fc899389ca2abcf7518ef5b61",
    f"{BUNDLE}/population_proposal.json": "5820b13bce7b7a9244c2c4790eacf843b64b4cc78448e4cedd4e7fe78ef08e9e",
    OUTCOME_ALLOWLIST: "be2ffe06064a1908b850cd89edb846b756a975aedb80c603792a011af39f8d2f",
    GPU: "f8d87ca0be5b6bf0af3b6dd81105d71f3f7b09266a537881290a4b7bb3e85329",
    XGB_ENV: "ab92811c8d9f6cc792da52bf90b02fee2d4e25f6810d814f34b1b30f692cfe30",
    INTEGRATION: "0975a11e71e94e407da4b86db01bad5055453ad7f462758027941f5038defd05",
    "docs/stage_04_scoring_protocol.md": "4bbdd4314d1aa0eaa12bab870ce3ec9b2a7ffa6192285e74e2037d19b5fbdf9b",
    "docs/stage_06_lstm_protocol.md": "02dad3e55336c371e380aca71285313ea4a66a0a3196588749a173fca037dceb",
}
SCIENTIFIC_CODE = (
    "src/data/development_profile.py", "src/features/baseline_weather.py",
    "src/features/regional_lstm_weather.py", "src/models/development_baselines.py",
    "src/models/development_xgboost.py", "src/models/development_lstm.py",
    "src/evaluation/baseline_uncertainty.py", "notebooks/colab_stage_06_lstm_gpu.py",
)


def freeze_populations(scope, pins):
    report = read_json(f"{BUNDLE}/report.json")
    for path in ("spatial_disposition.json", "population_proposal.json", "protected_outcome_allowlist_proposal.json"):
        checked(pins, f"{BUNDLE}/{path}", report["artifacts"][path]["sha256"])
    disposition = read_json(f"{BUNDLE}/spatial_disposition.json")
    population = read_json(f"{BUNDLE}/population_proposal.json")
    cohort = {row["gauge_id"]: row for row in scope["cohort"]}
    primary, strict, held = (population[name] for name in ("primary_proposal", "stricter_subset", "held"))
    require(len(cohort) == len({row["group_id"] for row in cohort.values()}) == 25
            and Counter(row["stratum"] for row in cohort.values()) == Counter(dict.fromkeys(
                ("continental_or_mixed", "humid_lowland", "semi_arid", "snow_dominated_mountain", "wet_maritime"), 5))
            and len(primary) == 24 and len(strict) == 15 and len(held) == 1
            and sorted(set(primary) | set(held)) == sorted(cohort)
            and not set(primary) & set(held) and set(strict) <= set(primary)
            and all(
                (g in primary) == (not row["primary_hold_reasons"])
                and (g in strict) == row["stricter_spatial_subset"]
                and (row["gauge_group"], row["stratum"]) == (cohort[g]["group_id"], cohort[g]["stratum"])
                for g, row in disposition.items()
            ) and set(disposition) == set(cohort)
            and held == sorted(scope["initial_primary_holds"]) and disposition[held[0]]["stratum"] == "semi_arid"
            and round(scope["geometry"][held[0]]["outlet_distance_to_polygon_m"]) == 573,
            "Evaluation population, group or hold differs from authorization.")
    sealed = read_json(OUTCOME_ALLOWLIST)
    exact = read_json(EXACT)["camels"]["members"]
    require(len(sealed["members"]) == 24 and sealed["status"] == "proposal_only"
            and not sealed["protected_outcome_access_authorized"] and sealed["target_dates"] == DATES
            and sealed["archive_identity"] == scope["predictor_archive_scope"]["archive_identity"]
            and sealed["index_sha256"] == scope["predictor_archive_scope"]["index_sha256"]
            and sealed["members"] == [{"gauge_id": g, **exact[g]["discharge_sealed"]} for g in primary]
            and all(OUTCOME.fullmatch(row["member"])[2] == row["gauge_id"] for row in sealed["members"]),
            "Inactive outcome member allowlist differs from the approved primary population.")
    entries = {}
    keys = population["per_gauge_eligible_predictor_keys"]
    for role, gauges, expected in (("original", sorted(cohort), 143850), ("primary", primary, 138096),
                                    ("stricter", strict, 86310), ("held", held, 5754)):
        selected = [{"gauge_id": g, "group_id": cohort[g]["group_id"], "stratum": cohort[g]["stratum"],
                     "eligible_predictor_keys": keys[g]} for g in gauges]
        require(sum(row["eligible_predictor_keys"] for row in selected) == expected
                and all(row["eligible_predictor_keys"] == 5754 for row in selected),
                "Approved predictor key support differs.")
        path = f"{DEST}/{role}_population.json"
        pins[path] = write_json(path, {"role": role, "cases": selected, "eligible_predictor_keys": expected})
        entries[role] = {"path": path, "sha256": pins[path], "catchments": len(gauges),
                         "groups": len(gauges), "eligible_predictor_keys": expected}
    return {"manifests": entries, "selection_seed": scope["selection_seed"],
            "source_freeze": {"path": FREEZE, "sha256": pins[FREEZE]},
            "cohort_replacement_authorized": False, "geometry_and_support_flags": {
                "path": f"{BUNDLE}/spatial_disposition.json", "sha256": pins[f"{BUNDLE}/spatial_disposition.json"]},
            "outcome_allowlist": {"path": OUTCOME_ALLOWLIST, "sha256": pins[OUTCOME_ALLOWLIST],
                                  "members": 24, "active": False}}


def freeze():
    pins = {}
    for path, sha in EXPECTED.items():
        checked(pins, path, sha)
    scope = read_json(FREEZE)
    for path in (BASELINE, XGB, LSTM, FEATURES, SCORING):
        checked(pins, path, scope["pins"][path])
    manifest = scope["training"]["manifest"]
    inputs = read_json(CONTRACT)["inputs"]
    for key in ("authoritative_daily", "derived_daily", "static_table"):
        checked(pins, *inputs[key])
    integration = read_json(INTEGRATION)
    base, xgb, lstm = (read_json(name) for name in (BASELINE, XGB, LSTM))
    require(manifest["sha256"] == pins[TRAIN_KEYS] and manifest["rows"] == 152431
            and manifest["target_dates"] == DATES and manifest["accepted_flag_counts"] == FLAGS
            and len(manifest["gauge_case_counts"]) == 27
            and all(g not in manifest["gauge_case_counts"] for g in (row["gauge_id"] for row in scope["cohort"]))
            and base["training"]["target_transform"] == "identity"
            and base["training"]["intercept_penalized"] is False and base["training"]["ridge_penalty"] == .01
            and xgb["booster"]["eta"] == .05 and xgb["booster"]["nthread"] == 2
            and lstm["parameters"] == 20569 and integration["comparison_input_schema"]["target"] == "target_flow_depth_mm_day",
            "Approved training design differs from the frozen inputs.")
    chosen = scope["training"]
    require((chosen["xgboost"]["max_depth"], chosen["xgboost"]["boosting_rounds"], chosen["lstm"]["epochs"])
            == (4, 256, 5), "Final development selections differ.")
    settings = {"slots": list(SLOTS), "started_ceiling": 7, "new_selection_fits": 0,
                "target_dates": DATES, "weather_labels_used": DATES_WEATHER, "history_days": 90,
                "training": manifest, "baseline": base["training"], "ridge_arms": {"B1": base["arms"]["B1"], "B2": base["arms"]["B2"]},
                "xgboost": {"arms": xgb["arms"], "rounds": 256, "parameters": {**xgb["booster"], "max_depth": 4}},
                "lstm": {key: lstm[key] for key in (
                    "arms", "weather_units", "shared_weather", "static_columns", "static_units", "target_units",
                    "seed", "batch_size", "parameters"
                )} | {"epochs": 5, "history_days": 90, "hidden_size": 64, "early_stopping": False,
                      "optimizer": {"name": "AdamW", "lr": .001, "weight_decay": .0001, "betas": [.9, .999],
                                    "eps": 1e-8, "gradient_clip_norm": 1.0, "foreach": False, "fused": False}},
                "predictor_feature_inventory": {"path": FEATURES, "sha256": pins[FEATURES], "width": 28},
                "runtime": {"gpu_identity_sha256": pins[GPU], "xgboost_reference_sha256": pins[XGB_ENV],
                            "minimum_available_ram_bytes": 8 * 1024**3, "minimum_free_vram_bytes": 8 * 1024**3,
                            "minimum_temp_free_bytes": 8_000_000_000, "minimum_durable_free_bytes": 8_000_000_000}}
    pins[CONFIG] = write_json(CONFIG, settings)
    populations = freeze_populations(scope, pins)
    pins[POPULATIONS] = write_json(POPULATIONS, populations)
    for path in (PROTOCOL, *SCIENTIFIC_CODE):
        pins[path] = digest(path)
    payload = {"gate_A": "CONDITIONAL PASS", "gate_B": "CONDITIONAL PASS", "gate_C": "CONDITIONAL PASS",
               "gate_D": "PENDING", "design": "independent spatial", "evaluation_target_dates": DATES,
               "protocol": PROTOCOL, "populations": populations["manifests"], "configuration": CONFIG,
               "scoring_enabled": False, "protected_inference_authorized": False,
               "protected_outcome_access_authorized": False, "development_training_authorized_after_live_preflight": True,
               "sha256": pins}
    return {"receipt": GATE, "sha256": write_json(GATE, payload), "populations": populations["manifests"],
            "configuration_sha256": pins[CONFIG], "training_keys_sha256": pins[TRAIN_KEYS]}


if __name__ == "__main__":
    import json

    print(json.dumps(freeze(), indent=2))
