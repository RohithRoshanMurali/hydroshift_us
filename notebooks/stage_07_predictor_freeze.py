"""Freeze the approved Stage 07 predictor scope and development training keys."""

import csv
import io
from collections import Counter
from datetime import timedelta
from hashlib import sha256
from math import fsum

from stage_07_evidence_audit import (
    WORK as PREFLIGHT, check_population, checked, digest, local_path, read_json, require, write_json,
)
from stage_07_metadata_plan import FORCING, INDEX_DIR, SEED, STORE, TARGET_FIRST, TARGET_LAST, select
from src.data import development_profile as eda
from src.models import development_baselines as baseline

WORK = "data/interim/stage_07_predictors_v1"
CAP = 246_513_818
FREEZE = f"{WORK}/freeze.json"
CONTRACT = "configs/stage_04_inputs_v1.json"
BASELINE = "configs/stage_04_baseline_v1.json"
XGB = "configs/stage_05_xgboost_v1.json"
LSTM = "configs/stage_06_lstm_v1.json"
FEATURES = "data/splits/stage_05_xgboost_v1/feature_inventory.csv"
SCORING = "docs/stage_07_gate_c_proposal.md"
TRAIN_KEYS = f"{WORK}/development_training_keys.csv"
COHORT = f"{PREFLIGHT}/protected_cohort_proposal.json"
EXACT = f"{PREFLIGHT}/exact_acquisition_recheck.json"
INDEX = f"{INDEX_DIR}/complete_index.json"
APPROVED = {
    COHORT: "2fb40547f62cf8a656214fd0572766f2904ef8d792301ebcde11cea1d2eee42f",
    EXACT: "9fe8f9661435bc58b4b169429db21653392ac5e48ce02cd7b082ebe61cf84004",
    f"{PREFLIGHT}/provider_head_recheck.json": "e289ae1216239f59213b1da91462073d27d454fdf242317cf36db95b6d1c03c6",
    f"{PREFLIGHT}/evidence_audit.json": "886a8a92dad4f72823b7884ea9a5717c153416d1f3e478636d8b22d4b34d9886",
}


def write_key_manifest(candidates, observations):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("gauge_id", "target_date_label"))
    keys = [key for key in candidates if key in observations]
    writer.writerows(keys)
    data = output.getvalue().encode("ascii")
    path = local_path(TRAIN_KEYS)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(data)
    require(path.read_bytes() == data, "Existing development training keys differ.")
    return {
        "path": TRAIN_KEYS, "sha256": sha256(data).hexdigest(), "rows": len(keys),
        "predictor_candidates": len(candidates), "gauge_case_counts": dict(Counter(g for g, _ in keys)),
        "accepted_flag_counts": dict(Counter(flag for _, flag in observations.values())),
        "target_dates": [TARGET_FIRST.isoformat(), TARGET_LAST.isoformat()],
    }


def training_scope(pins, audit, protected):
    contract = read_json(CONTRACT)
    paths = {}
    for name, (relative, expected) in contract["inputs"].items():
        checked(pins, relative, expected)
        paths[name] = local_path(relative)
    _, _, statics, scopes = eda.load_cohort(paths, contract)
    for path in (BASELINE, XGB, LSTM, FEATURES, "data/splits/stage_04_baselines_v1/fold_roles.csv"):
        checked(pins, path, audit["development"]["files"][path])
    validate_roles = [
        row for row in eda.read_csv(local_path("data/splits/stage_04_baselines_v1/fold_roles.csv"))
        if (row["design"], row["role"]) == ("spatial", "validation")
    ]
    gauges = scopes["population_A"]
    require(len(validate_roles) == len(gauges) == 27
            and {row["gauge_id"] for row in validate_roles} == gauges
            and not gauges.intersection(protected), "Frozen training population differs.")
    candidates = sorted(baseline.role_keys(validate_roles))
    require(len(candidates) == 27 * ((TARGET_LAST - TARGET_FIRST).days + 1)
            and min(day for _, day in candidates) == TARGET_FIRST.isoformat()
            and max(day for _, day in candidates) == TARGET_LAST.isoformat(),
            "Frozen 90-day development predictor roles differ.")
    expected_weather_rows = (TARGET_LAST - (TARGET_FIRST - timedelta(days=90))).days + 1
    weather = baseline.weather_histories(
        eda.read_csv(paths["derived_daily"]), {g: statics[g] for g in gauges},
        TARGET_FIRST - timedelta(days=90), TARGET_LAST,
    )
    require(all(len(series) == expected_weather_rows for series in weather.values()),
            "Frozen development weather histories differ.")
    flags = read_json(BASELINE)["training"]["target_quality"]
    require(flags == ["A", "A:e"], "Training quality mask differs.")
    observations = baseline.training_observations(eda.read_csv(paths["derived_daily"]), set(candidates), flags)
    require({g for g, _ in observations} == gauges, "A development gauge has no eligible targets.")
    return write_key_manifest(candidates, observations)


def freeze():
    pins = {}
    for path, expected in APPROVED.items():
        checked(pins, path, expected)
    audit = read_json(f"{PREFLIGHT}/evidence_audit.json")
    cohort = read_json(COHORT)
    exact = read_json(EXACT)
    head_path = f"{PREFLIGHT}/provider_head_recheck.json"
    require(exact["provider_head_receipt_sha256"] == APPROVED[head_path]
            and exact["cohort_sha256"] == APPROVED[COHORT] and exact["status"] == "metadata_verified",
            "The accepted cohort and provider receipt do not link to the acquisition proposal.")
    for path, expected in cohort["files_sha256"].items():
        if "/zarr_chunks/" not in path:
            checked(pins, path, expected)
    catalog, eligible, _ = check_population()
    selected = cohort["proposed"]
    require(selected == select(catalog, eligible)[:25] and cohort["summary"]["seed"] == SEED
            and len({row["group_id"] for row in selected}) == 25
            and sorted(Counter(row["stratum"] for row in selected).values()) == [5] * 5,
            "The metadata selection or group balance differs from approval.")
    ids = [row["gauge_id"] for row in selected]
    require(ids == exact["primary_member_gauges"], "The acquisition cohort differs from the approved cohort.")
    geometry = {g: exact["geometry"][g] for g in ids}
    require(all(record["geometric_coverage_verified"] and abs(record["coverage_fraction"] - 1) <= .001
                and abs(fsum(w["weight"] for w in record["cell_weights"]) - 1) <= 1e-9
                for record in geometry.values()), "Exact spatial support does not match the accepted preflight.")
    held = [g for g, row in geometry.items() if row["outlet_outside_native_polygon"]]
    require(len(held) == 1 and round(geometry[held[0]]["outlet_distance_to_polygon_m"]) == 573,
            "The primary outlet discrepancy differs from the Master Chat decision.")
    chosen_tiles = sorted(set().union(*(set(row["rainfall_tile_keys"]) for row in geometry.values())))
    require(chosen_tiles == exact["primary_cohort_object_keys"], "The protected grid requests unapproved tiles.")
    rainfall = {key: exact["new_rainfall_catalog"][key] for key in chosen_tiles}
    cached = [record for record in rainfall.values() if record["status"] == "sha256_verified_cached"]
    transfers = [record for record in rainfall.values() if record["status"] == "provider_verified_head"]
    times = exact["cached_time_objects"]
    require(len(rainfall) == 61 and len(cached) == 14 and len(transfers) == 47 and len(times) == 11
            and sum(r["size_bytes"] for r in transfers) == exact["proposed_future_hard_byte_cap"] == CAP,
            "The approved acquisition scope or byte cap differs.")
    heads = read_json(head_path)["objects"]
    require(all(heads[r["key"]] == r and r["url"] == f"{STORE}/{r['key']}" for r in transfers),
            "An approved transfer differs from its pinned provider HEAD metadata.")
    for record in (*cached, *times):
        relative = f"data/raw/pardig/{record['local_path']}"
        checked(pins, relative, record["sha256"])
        require(local_path(relative).stat().st_size == record["size_bytes"], "A pinned cached size differs.")
    members = [exact["camels"]["members"][g]["daymet"] for g in ids]
    require(all((match := FORCING.fullmatch(entry["member"])) and match[2] == gauge
                for gauge, entry in zip(ids, members, strict=True)), "A Daymet member is outside the approved role.")
    training = training_scope(pins, audit, ids)
    chosen = audit["proposed_parameters"]
    require((chosen["shared_xgboost_depth"], chosen["shared_xgboost_rounds"], chosen["shared_lstm_epochs"]) == (4, 256, 5),
            "Final training settings differ from the approved development evidence.")
    for name in (SCORING, "notebooks/stage_07_metadata_plan.py", "src/data/catchment_screen.py"):
        pins[name] = digest(name)
    payload = {
        "scope": "Master Chat approved predictor preparation and bounded rainfall acquisition",
        "gate_C": "PENDING", "cohort": selected, "selection_seed": SEED, "geometry": geometry,
        "initial_primary_holds": {held[0]: "outlet_outside_unresolved"},
        "initial_primary_candidate_count": 24, "cohort_replacement_authorized": False,
        "pins": pins, "archive_body_cap_bytes": CAP, "approved_new_rainfall": transfers,
        "cached_rainfall": cached, "cached_coordinates": times,
        "predictor_archive_scope": {"archive": exact["camels"]["archive"],
                                    "archive_identity": exact["camels"]["archive_identity_from_verified_receipt"],
                                    "index": INDEX, "index_sha256": pins[INDEX], "daymet": members},
        "training": {
            "manifest": training, "training_population": "development Population A",
            "training_quality": ["A", "A:e"], "weights": "basin_balanced", "postprocess_floor_mm_day": 0,
            "xgboost": {"max_depth": 4, "boosting_rounds": 256, "config": XGB, "feature_inventory": FEATURES},
            "lstm": {"hidden_units": 64, "weather_days": 90, "weather_channels": 5, "epochs": 5, "config": LSTM},
            "baselines": {"arms": ["Daymet Ridge", "PARDIG-LR Ridge", "regional weighted median"], "config": BASELINE},
            "started_slots": 7, "new_selection_fits": 0, "execution_authorized": False,
        },
        "scoring": {"protocol": SCORING, "scope": "independent spatial only", "interaction": "(E4-E3)-(E2-E1)",
                    "intervals": "pointwise", "execution_authorized": False},
    }
    receipt_sha = write_json(FREEZE, payload)
    return {"status": "frozen", "receipt": FREEZE, "sha256": receipt_sha, "selected": 25,
            "initial_primary_candidates": 24, "provisional_primary_holds": 1,
            "new_rainfall_objects": len(transfers), "archive_body_cap_bytes": CAP,
            "development_training_keys": training["rows"], "training_keys_sha256": training["sha256"]}


def frozen_scope(expected):
    require(digest(FREEZE) == expected, "Execution scope differs from the locally verified freeze.")
    return read_json(FREEZE)


if __name__ == "__main__":
    import json

    print(json.dumps(freeze(), indent=2))
