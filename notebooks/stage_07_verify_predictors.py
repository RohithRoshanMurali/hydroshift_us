"""Independently verify the completed predictor-only bundle without opening outcomes."""

import argparse
import json
from collections import Counter
from datetime import timedelta
from math import isfinite

import numpy as np

from stage_07_evidence_audit import checked, digest, local_path, read_json, require, write_json
from stage_07_metadata_plan import OUTCOME, TARGET_FIRST, TARGET_LAST
from stage_07_predictor_freeze import EXACT, FEATURES, WORK, frozen_scope
from stage_07_prepare_predictors import BUNDLE, DAYMET, verify_ready
from stage_07_protected_weather import (
    DAILY_FIELDS, DAYS, EXCLUSION_FIELDS, FRAME_COUNT, HISTORY_DAYS, KEY_FIELDS, WEATHER_FIELDS, season,
)
from src.data import development_profile as eda
from src.features.baseline_weather import feature_vector

REPORT = f"{BUNDLE}/report.json"
PROOF = f"{WORK}/predictor_bundle_verification.json"


def verify_artifacts(report):
    directory = local_path(BUNDLE)
    actual_names = {str(path.relative_to(directory)) for path in directory.rglob("*") if path.is_file()}
    require(actual_names == set(report["artifacts"]) | {"report.json"}, "Predictor bundle file inventory differs.")
    for name, item in report["artifacts"].items():
        path = f"{BUNDLE}/{name}"
        require(digest(path) == item["sha256"] and local_path(path).stat().st_size == item["bytes"],
                f"Predictor artifact size or digest differs for {name}.")
    for path, sha in report["pins"].items():
        if path != "freeze_sha256":
            require(digest(path) == sha, "A pinned predictor source checksum differs.")


def verify_populations(scope):
    population = read_json(f"{BUNDLE}/population_proposal.json")
    dispositions = read_json(f"{BUNDLE}/spatial_disposition.json")
    cohort = {g["gauge_id"]: g for g in scope["cohort"]}
    selected = sorted(cohort)
    primary = sorted(g for g, row in dispositions.items() if not row["primary_hold_reasons"])
    held = sorted(set(selected) - set(primary))
    strict = []
    flags = Counter()
    for gauge, row in dispositions.items():
        area = row["daymet_header_area_km2"]
        polygon = row["polygon_km2"]
        gages2 = row["gages2_km2"]
        require(min(area, polygon, gages2) > 0 and (row["gauge_group"], row["stratum"]) ==
                (cohort[gauge]["group_id"], cohort[gauge]["stratum"]), "Spatial evidence differs from the frozen cohort.")
        fabric_gap = (row["fabric_km2"] - gages2) / gages2
        header_gap = (polygon - area) / area
        require((fabric_gap, header_gap) == (row["fabric_minus_gages2_fraction"], row["native_polygon_minus_daymet_fraction"]),
                "An area-disagreement denominator differs.")
        eligible = (gauge in primary and row["native_geometry_valid"] and not row["outlet_outside_native_polygon"]
                    and polygon >= 75 and row["largest_cell_weight"] < .5
                    and abs(fabric_gap) <= .10 and abs(header_gap) <= .10)
        require(row["primary_proposed"] == (gauge in primary) and row["stricter_spatial_subset"] == eligible,
                "Reported subset differs from the plain spatial support rules.")
        if eligible:
            strict.append(gauge)
        flags.update(row["strict_subset_exclusions"])
    strict.sort()
    require(sorted(dispositions) == selected and len({g["group_id"] for g in cohort.values()}) == len(selected) == 25
            and population["primary_proposal"] == primary and population["held"] == held
            and population["stricter_subset"] == strict and set(scope["initial_primary_holds"]) <= set(held),
            "Frozen cohort, spatial holds or fixed memberships differ.")
    return cohort, population, dispositions, {"frozen": selected, "primary_proposal": primary,
                                               "held": held, "stricter_subset": strict}, flags


def verify_calendar(role, gauges, cohort, inventory):
    base = f"{BUNDLE}/{role}"
    daily, keys = [list(eda.read_csv(local_path(f"{base}/{file}.csv"))) for file in ("daily_weather", "eligible_keys")]
    with local_path(f"{base}/excluded_keys.csv").open() as stream:
        header, *dropped = stream.read().splitlines()
    require(header == ",".join(EXCLUSION_FIELDS) and not dropped,
            "The complete-support result has unrecognized exclusion records.")
    possible = (TARGET_LAST - TARGET_FIRST).days + 1
    require(len(daily) == len(gauges) * len(DAYS) and len(keys) == len(gauges) * possible,
            "Weather or target row totals differ from the complete approved calendar.")
    matrices = [np.load(local_path(f"{base}/tabular_{name}.npy"), mmap_mode="r", allow_pickle=False)
                for name in ("daymet", "pardig")]
    common = [i for i, item in enumerate(inventory) if item["B1_source"] == item["B2_source"]]
    require(all(matrix.shape == (len(keys), 28) and matrix.dtype == "<f8" and np.isfinite(matrix).all()
                for matrix in matrices) and np.array_equal(matrices[0][:, common], matrices[1][:, common]),
            "Tabular representations have invalid values, shape or inconsistent shared columns.")
    terrain = (*WEATHER_FIELDS, *eda.STATICS)
    labels = [day.isoformat() for day in DAYS]
    targets = [(TARGET_FIRST + timedelta(days=i)).isoformat() for i in range(possible)]
    counts, zeros, checks = {}, Counter(), 0
    for ordinal, gauge in enumerate(gauges):
        base_idx = ordinal * len(DAYS)
        block = daily[base_idx:base_idx + len(DAYS)]
        for row, label in zip(block, labels, strict=True):
            require(tuple(row) == DAILY_FIELDS and (row["gauge_id"], row["weather_date_label"]) == (gauge, label),
                    "A predictor calendar is misordered or a weather row has extra fields.")
            for field in terrain:
                row[field] = float(row[field])
                require(isfinite(row[field]), "A complete weather window contains nonfinite input.")
            require(all(row[field] >= 0 for field in eda.RAIN)
                    and all(row[field] == float(cohort[gauge][field]) for field in eda.STATICS),
                    "Precipitation or frozen terrain has changed.")
            for field in eda.RAIN:
                zeros[field] += row[field] == 0
        for j, target in enumerate(targets):
            i = ordinal * possible + j
            row = keys[i]
            require(tuple(row) == KEY_FIELDS and (row["gauge_id"], row["target_date_label"]) == (gauge, target)
                    and row["first_weather_date_label"] == labels[j] and row["last_weather_date_label"] == labels[j + 89]
                    and int(row["weather_row_start"]) == base_idx + j,
                    "A target key breaks the 90-day window or the approved calendar bounds.")
            if j in (0, possible // 2, possible - 1):
                for arm, field in enumerate(eda.RAIN):
                    features = feature_vector(block[j:j + HISTORY_DAYS], cohort[gauge], field)
                    require(np.allclose(matrices[arm][i], features, atol=1e-11, rtol=0),
                            "A replayed tabular row differs from the approved weather history.")
                    checks += 1
        counts[gauge] = possible
    return counts, dict(zeros), checks


def verify_weather_support(cohort):
    path = f"{BUNDLE}/daily_weather_support.csv"
    count = 0
    expected = ((gauge, day) for gauge in sorted(cohort) for day in DAYS)
    for (gauge, day), row in zip(expected, eda.read_csv(local_path(path)), strict=True):
        require((row["gauge_id"], row["weather_date_label"], row["weather_season"], int(row["weather_year"])) ==
                (gauge, day.isoformat(), season(day), day.year)
                and int(row["pardig_valid_right_frames"]) == FRAME_COUNT
                and float(row["pardig_minimum_valid_area_fraction"]) == 1.0
                and not row["missing_weather_fields"],
                "Daily weather support has attrition or invalid area coverage.")
        count += 1
    return count


def verify_access_and_proposed_members(scope, report, groups):
    path = f"{DAYMET}/receipt.json"
    receipt = read_json(path)
    access = scope["predictor_archive_scope"]
    expected = {row["member"]: row for row in access["daymet"]}
    actual = receipt["daymet_opened"]
    require(digest(path) == report["daymet_receipt_sha256"] and receipt["freeze_sha256"] == report["freeze_sha256"]
            and receipt["archive_sha256"] == access["archive_identity"]["sha256"]
            and receipt["index_sha256"] == access["index_sha256"] and receipt["usgs_streamflow_opened"] == 0
            and len(actual) == 25 and {row["member"] for row in actual} == expected.keys(),
            "Verified Daymet extraction differs from its scope.")
    for record in actual:
        item = expected[record["member"]]
        relative = f"{DAYMET}/{record['gauge_id']}.daymet"
        require((record["compressed_offset"], record["compressed_bytes"], record["bytes"], record["member_crc32"])
                == (item["compressed_data_offset"], item["compressed_bytes"], item["member_bytes"], item["member_crc32"])
                and digest(relative) == record["sha256"] and local_path(relative).stat().st_size == record["bytes"],
                "A verified Daymet member differs from its exact range, size or plain checksum.")
    sealed = read_json(f"{BUNDLE}/protected_outcome_allowlist_proposal.json")
    proposal = read_json(EXACT)["camels"]["members"]
    require(sealed["status"] == "proposal_only" and not sealed["protected_outcome_access_authorized"]
            and sealed["archive_identity"] == access["archive_identity"] and sealed["index_sha256"] == access["index_sha256"]
            and sealed["target_dates"] == [TARGET_FIRST.isoformat(), TARGET_LAST.isoformat()]
            and sealed["members"] == [{"gauge_id": gauge, **proposal[gauge]["discharge_sealed"]}
                                      for gauge in groups["primary_proposal"]]
            and all(OUTCOME.fullmatch(item["member"])[2] == item["gauge_id"] for item in sealed["members"]),
            "The metadata-only outcome allowlist does not match the unheld primary proposal.")
    return len(actual), len(sealed["members"])


def verify(report_sha):
    checked({}, REPORT, report_sha)
    report = read_json(REPORT)
    require(report["status"] == "predictor_only_ready_for_review" and report["gate_C"] == "PENDING"
            and report["daymet_members_opened"] == 25
            and all(report[name] == 0 for name in ("protected_discharge_members_opened", "new_external_bytes",
                                                  "model_fits", "protected_inference_runs", "outcome_statistics")),
            "The receipt contradicts the predictor-only authorization.")
    scope = frozen_scope(report["freeze_sha256"])
    verify_ready(scope, report["freeze_sha256"])
    verify_artifacts(report)
    cohort, population, dispositions, groups, flags = verify_populations(scope)
    inventory = list(eda.read_csv(local_path(FEATURES)))
    require(report["schema"]["tabular_feature_order"] == [field["feature"] for field in inventory]
            and report["schema"]["sequence_weather_shape"] == [90, 5]
            and report["schema"]["sequence_weather_order"]
            == {"Daymet": [eda.RAIN[0], *eda.WEATHER], "PARDIG-LR": [eda.RAIN[1], *eda.WEATHER]}
            and report["schema"]["sequence_terrain_order"] == list(eda.STATICS), "The model input schema differs.")
    counts, zeros, checks = {}, Counter(), 0
    for role in ("primary_proposal", "held"):
        scoped, valid_zeros, samples = verify_calendar(role, groups[role], cohort, inventory)
        counts.update(scoped)
        zeros.update(valid_zeros)
        checks += samples
    possible = (TARGET_LAST - TARGET_FIRST).days + 1
    totals = {role: {"catchments": len(gs), "groups": len({cohort[g]["group_id"] for g in gs}),
                     "strata": dict(Counter(cohort[g]["stratum"] for g in gs)),
                     "eligible_predictor_keys": sum(counts[g] for g in gs), "possible_predictor_keys": len(gs) * possible,
                     "unsupported_predictor_keys": sum(possible - counts[g] for g in gs)}
              for role, gs in groups.items()}
    require(totals == report["population"] == population["summary"] and counts == population["per_gauge_eligible_predictor_keys"]
            and dict(flags) == report["strict_exclusion_counts"]
            and dict(Counter(reason for g in groups["held"] for reason in dispositions[g]["primary_hold_reasons"]))
            == report["held_reason_counts"], "Population summary or spatial flag counts differ from independent checks.")
    weather_days = verify_weather_support(cohort)
    opened, listed = verify_access_and_proposed_members(scope, report, groups)
    return {
        "status": "verified_for_gate_C_review", "gate_C": "PENDING", "predictor_bundle_sha256": report_sha,
        "freeze_sha256": report["freeze_sha256"], "artifacts_verified": len(report["artifacts"]),
        "daymet_predictor_members_verified": opened, "proposed_sealed_member_metadata_rows": listed,
        "tabular_feature_replays": checks, "complete_basin_weather_days": weather_days,
        "valid_zero_weather_values": dict(zeros), "population": totals, "protected_discharge_members_opened": 0,
        "model_fits": 0, "protected_inference_runs": 0, "outcome_statistics": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-sha256", required=True)
    args = parser.parse_args()
    result = verify(args.report_sha256)
    print(json.dumps({**result, "receipt": PROOF, "sha256": write_json(PROOF, result)}, indent=2))
