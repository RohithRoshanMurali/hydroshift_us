"""Prepare the approved protected predictor bundle from pinned local data only."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from colab_stage_03_expansion_trial_2004 import RAIN_METADATA_SHA, TIME_METADATA_SHA
from colab_stage_03_test_batch_2000 import LAYOUT
from stage_07_acquire_predictors import CAP, LEDGER, live_environment, open_ledger
from stage_07_evidence_audit import ROOT, checked, digest, local_path, read_json, require, write_json
from stage_07_metadata_plan import OUTCOME, TARGET_FIRST, TARGET_LAST
from stage_07_predictor_access import extract_daymet, synthetic_preflight
from stage_07_predictor_freeze import EXACT, FEATURES, WORK, frozen_scope
from stage_07_protected_weather import (
    DAILY_FIELDS, DAYS, EXCLUSION_FIELDS, FRAME_COUNT, HISTORY_DAYS, KEY_FIELDS, QUALITY_FIELDS, WEATHER_FIELDS,
    basin_calendar, daymet_from_payload, rainfall_products, spatial_disposition, target_windows,
)
from stage_07_spatial_support import RECEIPT as SPATIAL
from src.data import development_profile as eda
from src.data.pilot_processing import CADENCE_MINUTES
from src.features import baseline_weather

ACCESS = f"{WORK}/access_preflight.json"
ARCHIVED_SHA = "b4de9bd961380d97773c025727c768c40c5d7c44eb89389ec537643fab34ba9d"
ACCESS_SHA = "24823fbb9ed6071e20edc977a5e38d4975883fe2ee46f9efa0b8992a2820f4cc"
LEDGER_SHA = "00b7a1257c61cb919b4bda75d9ef96b307f82d43bab1638c9d243e6411d47886"
BROKER = "notebooks/stage_07_predictor_access.py"
DAYMET = f"{WORK}/verified_daymet"
BUNDLE = f"{WORK}/predictor_bundle"


def relative(path):
    return str(path.relative_to(ROOT))


def verify_ready(scope, freeze_sha):
    pins = {"freeze_sha256": freeze_sha}
    for path, expected in ((ACCESS, ACCESS_SHA), (LEDGER, LEDGER_SHA), (SPATIAL, ARCHIVED_SHA)):
        checked(pins, path, expected)
    access, archived = read_json(ACCESS), read_json(SPATIAL)
    checked(pins, BROKER, access["broker_sha256"])
    require(access["scope"] == "synthetic_mixed_archive_only" and access["archive_policy_checks"] == 13
            and access["linux_isolation_checks"] == 7 and access["protected_series_opened"] == 0
            and access["freeze_sha256"] == archived["freeze_sha256"] == freeze_sha
            and archived["protected_time_series_members_opened"] == 0, "The live access or spatial receipt is invalid.")
    experiments = scope["training"]["manifest"]
    checked(pins, experiments["path"], experiments["sha256"])
    for path in (EXACT, FEATURES, scope["scoring"]["protocol"]):
        checked(pins, path, scope["pins"][path])
    for path in ("notebooks/stage_07_prepare_predictors.py", "notebooks/stage_07_protected_weather.py",
                 "notebooks/colab_pardig_sample.py", "src/features/baseline_weather.py"):
        pins[path] = digest(path)
    approved = {record["key"]: record for record in scope["approved_new_rainfall"]}
    ledger = open_ledger(local_path(LEDGER), local_path(f"{WORK}/rainfall"), approved, freeze_sha, CAP)
    attempts = ledger["attempts"]
    require(len(attempts) == len(approved) == 47 and sum(row["observed_bytes"] for row in attempts) == CAP,
            "Not all approved rainfall objects were transferred and verified.")
    rainfall = {row["key"]: (f"{WORK}/rainfall/{row['key']}", row["sha256"]) for row in attempts}
    for row in scope["cached_rainfall"]:
        path = f"data/raw/pardig/{row['local_path']}"
        require(row["key"] not in rainfall and local_path(path).stat().st_size == row["size_bytes"],
                "Cached rainfall reservation or object size differs.")
        rainfall[row["key"]] = (path, row["sha256"])
    require(len(rainfall) == 61, "Predictor rainfall scope must have 47 new and 14 cached objects.")
    return pins, rainfall, archived["rows"]


def daymet_inputs(scope, freeze_sha):
    folder = local_path(DAYMET)
    source = scope["predictor_archive_scope"]
    if not folder.exists():
        with TemporaryDirectory(prefix="daymet_", dir=folder.parent) as scratch:
            staged = Path(scratch) / "staged"
            actual = synthetic_preflight(live=True)
            require(actual["linux_isolation_checks"] == 7, "Live predictor worker lacks verified filesystem isolation.")
            extracted = extract_daymet(local_path(source["archive"]), local_path(source["index"]), source, staged)
            write_json(relative(staged / "receipt.json"), {
                "freeze_sha256": freeze_sha, "synthetic_checks": actual, "live_access_sha256": ACCESS_SHA,
                "archive_sha256": source["archive_identity"]["sha256"], "index_sha256": source["index_sha256"],
                "daymet_opened": extracted, "usgs_streamflow_opened": 0,
            })
            staged.rename(folder)
    receipt = read_json(f"{DAYMET}/receipt.json")
    require(receipt["freeze_sha256"] == freeze_sha and receipt["live_access_sha256"] == ACCESS_SHA
            and receipt["synthetic_checks"]["linux_isolation_checks"] == 7 and receipt["usgs_streamflow_opened"] == 0
            and receipt["archive_sha256"] == source["archive_identity"]["sha256"]
            and receipt["index_sha256"] == source["index_sha256"], "Extracted Daymet receipt differs from authorization.")
    entries = {item["member"]: item for item in source["daymet"]}
    actual = receipt["daymet_opened"]
    require({r["member"] for r in actual} == entries.keys() and len(actual) == len(entries) == 25,
            "Daymet receipt does not cover exactly the authorized entries.")
    result = {}
    for record in actual:
        entry = entries[record["member"]]
        path = f"{DAYMET}/{record['gauge_id']}.daymet"
        require((record["compressed_offset"], record["compressed_bytes"], record["bytes"], record["member_crc32"]) ==
                (entry["compressed_data_offset"], entry["compressed_bytes"], entry["member_bytes"], entry["member_crc32"])
                and local_path(path).stat().st_size == record["bytes"]
                and digest(path) == record["sha256"]
                and Path(record["member"]).name.startswith(record["gauge_id"] + "_"),
                "Daymet read-back differs from the approved member, range or checksum.")
        result[record["gauge_id"]] = (path, record["sha256"])
    require(len(result) == 25, "Daymet gauge identifiers must be unique.")
    return result


def pardig_inputs(scope, rainfall, pins):
    import numpy as np

    from colab_pardig_sample import chunk_shape, decode_chunk

    raw = "data/raw/pardig"
    time_path = f"{raw}/zarr_metadata/zarr/time/zarr.json"
    rain_path = f"{raw}/zarr_metadata/{LAYOUT}/precipitation/zarr.json"
    checked(pins, time_path, TIME_METADATA_SHA)
    checked(pins, rain_path, RAIN_METADATA_SHA)
    t_meta, p_meta = read_json(time_path), read_json(rain_path)
    require(t_meta["attributes"]["units"] == "minutes since 1999-01-01 00:00:00"
            and t_meta["attributes"]["calendar"] == "proleptic_gregorian",
            "PARDIG time conventions differ from the verified inventory.")
    require(p_meta["dimension_names"] == ["time", "latitude", "longitude"]
            and p_meta["attributes"]["units"] == "m h**-1" and p_meta["attributes"]["step_type"] == "instant"
            and p_meta["data_type"] == "float32" and p_meta["shape"] == [876576, 1801, 3600]
            and chunk_shape(p_meta) == (876576, 5, 5), "PARDIG array metadata differs from the approved layout.")
    coordinates = scope["cached_coordinates"]
    require([c["key"] for c in coordinates] == [f"time/c/{i}" for i in range(11)],
            "The cached time-object inventory differs.")
    next_minute = 0
    for entry in coordinates:
        path = f"{raw}/{entry['local_path']}"
        data = local_path(path).read_bytes()
        require(len(data) == entry["size_bytes"] and sha256(data).hexdigest() == entry["sha256"],
                "Cached PARDIG time-object size or checksum differs.")
        pins[path] = entry["sha256"]
        expected = np.arange(next_minute, entry["last_minute"] + CADENCE_MINUTES, CADENCE_MINUTES)
        require(entry["first_minute"] == next_minute and np.array_equal(decode_chunk(data, t_meta), expected),
                "The actual quarter-hour coordinate values or a chunk seam differ.")
        next_minute = entry["last_minute"] + CADENCE_MINUTES
    require(next_minute > len(DAYS) * FRAME_COUNT * CADENCE_MINUTES, "The last weather day lacks its right endpoint.")

    def load_tile(key):
        path, checksum = rainfall[key]
        data = local_path(path).read_bytes()
        require(sha256(data).hexdigest() == checksum, "Local rainfall tile content differs from its pinned checksum.")
        pins[path] = checksum
        return decode_chunk(data, p_meta)

    return rainfall_products(scope["geometry"], rainfall.keys(), load_tile, DAYS)


def write_csv(path, fields, rows):
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_population(destination, gauges, calendars, inventory):
    import numpy as np

    destination.mkdir(mode=0o700)
    keys, daily, exclusions, counts = [], [], [], {}
    jobs = []
    for gauge in sorted(gauges):
        rows, _, blockers = calendars[gauge]
        good, dropped, _ = target_windows(gauge, rows, blockers, DAYS, destination.name, len(daily))
        daily.extend(rows)
        exclusions.extend(dropped)
        counts[gauge] = len(good)
        jobs.append((rows, good))
        keys.extend(key for key, _, _ in good)
    write_csv(destination / "daily_weather.csv", DAILY_FIELDS, daily)
    write_csv(destination / "eligible_keys.csv", KEY_FIELDS, keys)
    write_csv(destination / "excluded_keys.csv", EXCLUSION_FIELDS, exclusions)
    shape = (len(keys), len(inventory))
    output = [np.lib.format.open_memmap(destination / f"tabular_{arm}.npy", mode="w+", dtype="<f8", shape=shape)
              for arm in ("daymet", "pardig")]
    common = [i for i, col in enumerate(inventory) if col["B1_source"] == col["B2_source"]]
    offset = 0
    for rows, good in jobs:
        weather = np.asarray([[row[name] for name in WEATHER_FIELDS] for row in rows], dtype=np.float32)
        invalid = np.concatenate(([0], (~np.isfinite(weather).all(axis=1)).cumsum()))
        static = {name: float(rows[0][name]) for name in eda.STATICS}
        require(np.isfinite(np.asarray(list(static.values()), dtype=np.float32)).all(),
                "A terrain feature would be invalid in the approved LSTM dtype.")
        for _, first, end in good:
            require(end - first == HISTORY_DAYS and invalid[end] == invalid[first],
                    "An approved sequence would have invalid inputs or incorrect history.")
            series = rows[first:end]
            for matrix, rain in zip(output, eda.RAIN, strict=True):
                matrix[offset] = baseline_weather.feature_vector(series, static, rain)
            offset += 1
    require(offset == len(keys) and all(np.isfinite(matrix).all() for matrix in output)
            and np.array_equal(output[0][:, common], output[1][:, common]),
            "Approved feature shape, values or shared weather and terrain columns differ.")
    for matrix in output:
        matrix.flush()
    return counts


def proposed_allowlist(scope, disposition):
    exact = read_json(EXACT)
    ids = sorted(g for g, row in disposition.items() if row["primary_proposed"])
    require(set(ids) <= {row["gauge_id"] for row in scope["cohort"]}, "Proposed primary rows left the frozen cohort.")
    members = []
    for gauge in ids:
        row = exact["camels"]["members"][gauge]["discharge_sealed"]
        match = OUTCOME.fullmatch(row["member"])
        require(match and match[2] == gauge and match[1] == row["huc02"], "Proposed sealed member identity differs.")
        members.append({"gauge_id": gauge, **row})
    require(len(members) == len({row["member"] for row in members}), "Duplicate outcome member in proposed scope.")
    return {"status": "proposal_only", "protected_outcome_access_authorized": False,
            "archive_identity": scope["predictor_archive_scope"]["archive_identity"],
            "index_sha256": scope["predictor_archive_scope"]["index_sha256"],
            "target_dates": [TARGET_FIRST.isoformat(), TARGET_LAST.isoformat()], "members": members}


def build_bundle(staged, daymet, rainfall, archived, scope, pins, environment, freeze_sha):
    import numpy as np

    rows, rain_audit = pardig_inputs(scope, rainfall, pins)
    calendars, dispositions = {}, {}
    holds = scope["initial_primary_holds"]
    for entry in scope["cohort"]:
        gauge = entry["gauge_id"]
        path, checksum = daymet[gauge]
        data = local_path(path).read_bytes()
        require(sha256(data).hexdigest() == checksum, "Daymet weather bytes differ from their extraction receipt.")
        header, days = daymet_from_payload(data, DAYS)
        statics = {name: float(entry[name]) for name in eda.STATICS}
        require(np.isfinite(list(statics.values())).all(), "Frozen terrain contains invalid values.")
        disposition = spatial_disposition(archived[gauge], header, scope["geometry"][gauge], holds.get(gauge))
        dispositions[gauge] = {**disposition, "daymet_source_hour_counts": dict(Counter(hour for hour, _ in days.values())),
                               "daymet_weather_rows": len(days), "unobserved_aggregation_footprint": True}
        calendars[gauge] = basin_calendar(gauge, days, rows[gauge], statics, DAYS)
    selected = sorted(dispositions)
    proposed = [g for g in selected if dispositions[g]["primary_proposed"]]
    held = [g for g in selected if g not in proposed]
    strict = [g for g in proposed if dispositions[g]["stricter_spatial_subset"]]
    require(len(selected) == 25 and proposed and set(holds) <= set(held), "The approved cohort or original hold changed.")
    inventory = list(eda.read_csv(local_path(FEATURES)))
    expected = baseline_weather.feature_inventory(dict(zip(("B1", "B2"), eda.RAIN, strict=True)))
    require(len(inventory) == 28 and inventory == [{k: "" if v is None else str(v) for k, v in row.items()}
                                                    for row in expected], "The approved 28-feature inventory differs.")
    counts = {}
    for population, gauges in (("primary_proposal", proposed), ("held", held)):
        counts.update(write_population(staged / population, gauges, calendars, inventory))
    write_csv(staged / "daily_weather_support.csv", QUALITY_FIELDS,
              (row for g in selected for row in calendars[g][1]))
    write_json(relative(staged / "spatial_disposition.json"), dispositions)
    write_json(relative(staged / "protected_outcome_allowlist_proposal.json"), proposed_allowlist(scope, dispositions))
    year_support = []
    for gauge in selected:
        for year in sorted({label.year for label in DAYS}):
            indices = [i for i, label in enumerate(DAYS) if label.year == year]
            block = [rows[gauge][i] for i in indices]
            block_bytes = json.dumps(block, separators=(",", ":"), allow_nan=False).encode()
            year_support.append({"gauge_id": gauge, "year": year, "days": len(block),
                                 "full_support_days": sum(depth is not None for depth, _, _ in block),
                                 "daily_rainfall_sha256": sha256(block_bytes).hexdigest(),
                                 "tiles": {k: rainfall[k][1] for k in scope["geometry"][gauge]["rainfall_tile_keys"]}})
    write_json(relative(staged / "rainfall_gauge_year_receipts.json"), year_support)
    max_targets = (TARGET_LAST - TARGET_FIRST).days + 1
    aggregate = {}
    for name, gauges in (("frozen", selected), ("primary_proposal", proposed), ("held", held), ("stricter_subset", strict)):
        aggregate[name] = {"catchments": len(gauges), "groups": len({dispositions[g]["gauge_group"] for g in gauges}),
                           "strata": dict(Counter(dispositions[g]["stratum"] for g in gauges)),
                           "eligible_predictor_keys": sum(counts[g] for g in gauges),
                           "possible_predictor_keys": len(gauges) * max_targets,
                           "unsupported_predictor_keys": sum(max_targets - counts[g] for g in gauges)}
    write_json(relative(staged / "population_proposal.json"), {
        "primary_proposal": proposed, "held": held, "stricter_subset": strict, "summary": aggregate,
        "per_gauge_eligible_predictor_keys": counts,
    })
    artifacts = {str(path.relative_to(staged)): {"sha256": digest(relative(path)), "bytes": path.stat().st_size}
                 for path in sorted(staged.rglob("*")) if path.is_file()}
    schema = {
        "tabular_feature_order": [col["feature"] for col in inventory],
        "sequence_weather_shape": [90, 5], "sequence_weather_order": {
            "Daymet": [eda.RAIN[0], *eda.WEATHER], "PARDIG-LR": [eda.RAIN[1], *eda.WEATHER]},
        "sequence_terrain_order": list(eda.STATICS), "sequence_dtype": "float32 at load time",
        "sequence_lookup": "90 consecutive data rows from weather_row_start in the same role's daily_weather.csv",
        "tabular_lookup": "tabular files follow eligible_keys.csv row order",
    }
    return {"status": "predictor_only_ready_for_review", "gate_C": "PENDING", "freeze_sha256": freeze_sha,
            "pins": pins, "daymet_receipt_sha256": digest(f"{DAYMET}/receipt.json"), "artifacts": artifacts,
            "schema": schema, "population": aggregate, "working_environment": environment, "rainfall": rain_audit,
            "held_reason_counts": dict(Counter(reason for g in held for reason in dispositions[g]["primary_hold_reasons"])),
            "strict_exclusion_counts": dict(Counter(reason for row in dispositions.values()
                                                    for reason in row["strict_subset_exclusions"])),
            "daymet_members_opened": 25, "protected_discharge_members_opened": 0, "new_external_bytes": 0,
            "model_fits": 0, "protected_inference_runs": 0, "outcome_statistics": 0}


def run(freeze_sha):
    started = perf_counter()
    scope = frozen_scope(freeze_sha)
    pins, rainfall, archived = verify_ready(scope, freeze_sha)
    destination = local_path(BUNDLE)
    if not destination.exists():
        lock = local_path(f"{WORK}/active_predictor_preparation")
        lock.mkdir(mode=0o700)
        try:
            environment = live_environment(destination.parent)
            daymet = daymet_inputs(scope, freeze_sha)
            with TemporaryDirectory(prefix="predictors_", dir=destination.parent) as scratch:
                staged = Path(scratch) / "staged"
                staged.mkdir(mode=0o700)
                print("Verified Daymet predictor extracts. Integrating 61 pinned rainfall tiles.", flush=True)
                report = build_bundle(staged, daymet, rainfall, archived, scope, pins, environment, freeze_sha)
                report["wall_seconds"] = round(perf_counter() - started, 3)
                write_json(relative(staged / "report.json"), report)
                staged.rename(destination)
        finally:
            lock.rmdir()
    report_path = f"{BUNDLE}/report.json"
    report = read_json(report_path)
    require(report["freeze_sha256"] == freeze_sha, "Existing bundle belongs to a different Stage 07 freeze.")
    for name, receipt in report["artifacts"].items():
        path = f"{BUNDLE}/{name}"
        require(digest(path) == receipt["sha256"] and local_path(path).stat().st_size == receipt["bytes"],
                "A completed predictor artifact failed read-back.")
    return {"receipt": report_path, "sha256": digest(report_path),
            **{key: report[key] for key in ("status", "gate_C", "population", "rainfall", "daymet_members_opened",
                                            "protected_discharge_members_opened", "new_external_bytes", "model_fits",
                                            "protected_inference_runs", "held_reason_counts", "strict_exclusion_counts",
                                            "outcome_statistics", "wall_seconds")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze-sha256", required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.freeze_sha256), indent=2))
