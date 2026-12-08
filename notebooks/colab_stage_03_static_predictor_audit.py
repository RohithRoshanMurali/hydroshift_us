"""Read the frozen development cohort and cached metadata without joining real rows."""

import argparse
import csv
import io
import json
from collections import Counter
from datetime import date, timedelta
from hashlib import md5, sha256
from itertools import combinations, groupby
from math import isfinite
from pathlib import Path
from statistics import correlation, median

from colab_pardig_pilot_extract import write_atomic
from src.data.static_predictors import gauge_key

STEM = "stage_03_static_predictors"
MANIFEST_SHA = "f631479ae391927dbd8a93bcda38c60c21c28e34037387c78ba6ae3d1770897f"
EXPANSION_SHA = "6d7b62f34bdef6f6895a75d6819585219be250839aa9d01400170f61c7bd55b7"
FIRST, LAST = date(1999, 1, 1), date(2014, 12, 31)
DAY = timedelta(days=1)
AREA = ("area_gages2", "area_geospa_fabric", "forcing_header_area_km2", "verified_polygon_area_km2")
CATEGORIES = {"high_prec_timing", "low_prec_timing"}
SEASONS = {"djf", "mam", "jja", "son"}
RANGES = {
    "gauge_lat": (-90, 90), "gauge_lon": (-180, 180), "elev_mean": (-500, 9000), "slope_mean": (0, None),
    "area_gages2": (0, None), "area_geospa_fabric": (0, None),
    "p_mean": (0, None), "pet_mean": (0, None), "frac_snow": (0, 1), "aridity": (0, None),
    "high_prec_freq": (0, 366), "low_prec_freq": (0, 366), "high_prec_dur": (0, None), "low_prec_dur": (0, None),
}


def file_digest(path):
    with path.open("rb") as stream:
        return sha256_stream(stream)


def sha256_stream(stream):
    digest = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def checked_json(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Verified JSON changed: {path}.")
    return json.loads(data)


def csv_payload(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def load_attributes(raw, fields, declared_md5, development):
    data = raw.read_bytes()
    receipt_path = raw.with_name(raw.name + ".provenance.json")
    receipt_data = receipt_path.read_bytes()
    receipt = json.loads(receipt_data)
    fingerprint = (md5(data, usedforsecurity=False).hexdigest(), sha256(data).hexdigest(), len(data))
    if (fingerprint != (declared_md5, receipt["member_sha256"], receipt["member_bytes"])
            or receipt["provider_md5"] != declared_md5 or receipt["source_doi"].upper() != "10.5065/D6G73C3Q"
            or int(receipt["source_record"]) != 15529996
            or receipt["release"] != "CAMELS attributes v2.0"):
        raise ValueError(f"Source receipt did not match the documented release: {raw}.")
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";")
    header = next(reader)
    if len(set(header)) != len(header) or set(header) != set(fields) or header[0] != "gauge_id":
        raise ValueError(f"Unexpected CAMELS source schema: {raw}.")
    ids = set()
    selected = {}
    for row in reader:
        if len(row) != len(header):
            raise ValueError(f"Malformed attribute record: {raw}.")
        gauge = gauge_key(row[0])
        if gauge in ids:
            raise ValueError(f"Duplicate CAMELS source key: {gauge}.")
        ids.add(gauge)
        if gauge in development:
            selected[gauge] = dict(zip(header[1:], row[1:]))
    if selected.keys() != development:
        raise ValueError(f"Unmatched development gauges: {development - selected.keys()}.")
    return selected, ids, {
        "source_rows": len(ids), "unique_source_ids": len(ids), "matched_development_keys": len(selected),
        "header": header, "bytes": fingerprint[2], "md5": fingerprint[0], "sha256": fingerprint[1],
        "receipt_sha256": sha256(receipt_data).hexdigest(), "source_doi": receipt["source_doi"],
        "source_record": receipt["source_record"], "release": receipt["release"],
    }


def parse_value(text, missing_markers):
    token = text.strip()
    if token.upper() in missing_markers:
        return None
    return token


def attribute_quality(attributes, markers):
    columns = sorted(next(iter(attributes.values())))
    diagnostics = {}
    vectors = {}
    categorical_vectors = {}
    for field in columns:
        values = {gauge: parse_value(row[field], markers) for gauge, row in attributes.items()}
        missing = sorted(gauge for gauge, val in values.items() if val is None)
        issue = []
        base = {"development_rows": len(values), "missing": len(missing), "missing_gauges": missing,
                "missing_marker_counts": dict(Counter(attributes[g][field] for g in missing))}
        if field in CATEGORIES:
            categorical_vectors[field] = values
            counts = Counter(value for value in values.values() if value is not None)
            issue = sorted(set(counts) - SEASONS)
            diagnostics[field] = {**base, "distinct": len(counts), "counts": dict(counts),
                                  "unrepresented_seasons": sorted(SEASONS - counts.keys()),
                                  "range_flags": issue, "constant": len(counts) <= 1,
                                  "near_constant": max(counts.values(), default=0) / max(1, sum(counts.values())) >= 0.95}
            continue
        numeric = {gauge: float(value) for gauge, value in values.items() if value is not None}
        low, high = RANGES.get(field, (None, None))
        for gauge, value in numeric.items():
            if (not isfinite(value) or (low is not None and value < low) or (high is not None and value > high)
                    or (field.startswith("area_") and value <= 0)):
                issue.append({"gauge_id": gauge, "raw_value": values[gauge]})
        finite = [value for value in numeric.values() if isfinite(value)]
        counts = Counter(finite)
        span = max(finite) - min(finite) if finite else None
        if span is not None:
            span /= max(1.0, max(map(abs, finite)))
        diagnostics[field] = {**base, "distinct": len(counts), "min": min(finite, default=None),
                              "max": max(finite, default=None), "median": median(finite) if finite else None,
                              "range_flags": issue, "constant": len(counts) <= 1, "relative_span": span,
                              "near_constant": bool(finite) and (span < 1e-6
                                  or max(counts.values()) / len(finite) >= 0.95)}
        vectors[field] = numeric
    redundancy = []
    exact_duplicates = []
    for left, right in combinations(vectors, 2):
        a, b = vectors[left], vectors[right]
        common = sorted(a.keys() & b.keys())
        if a == b:
            exact_duplicates.append([left, right])
        if len(common) >= 3 and len({a[k] for k in common}) > 1 and len({b[k] for k in common}) > 1:
            corr = correlation([a[k] for k in common], [b[k] for k in common])
            if abs(corr) >= 0.95:
                redundancy.append({"columns": [left, right], "pairs": len(common), "pearson_r": corr})
    pet, rain, aridity = (vectors[key] for key in ("pet_mean", "p_mean", "aridity"))
    ratio = [abs(aridity[g] - pet[g] / rain[g]) for g in pet.keys() & rain.keys() & aridity.keys() if rain[g] > 0]
    exact_categories = [[a, b] for a, b in combinations(categorical_vectors, 2)
                        if categorical_vectors[a] == categorical_vectors[b]]
    return diagnostics, {"exact_duplicate_numeric_columns": exact_duplicates,
                         "exact_duplicate_categorical_columns": exact_categories,
                         "abs_pearson_at_least_0_95": redundancy,
                         "aridity_formula_verified_rows": len(ratio),
                         "aridity_formula_max_absolute_deviation": max(ratio, default=None)}


def read_development_daily(path, expected, gauges):
    if file_digest(path) != expected:
        raise ValueError("The authoritative daily dataset checksum differs from the accepted expansion.")
    daily_areas = {}
    diagnostics, dates, periods = [], [], []
    required = (LAST - FIRST).days + 1
    with path.open(newline="", encoding="utf-8") as stream:
        daily = csv.DictReader(stream)
        for gauge, block in groupby(daily, key=lambda row: gauge_key(row["gauge_id"])):
            if gauge not in gauges or gauge in daily_areas:
                raise ValueError(f"Unauthorized or duplicate daily gauge block: {gauge}.")
            quality, target_quality, reasons = Counter(), Counter(), Counter()
            count = eligible_count = 0
            start = None
            gauge_periods = []
            for row in block:
                day = date.fromisoformat(row["date_label"])
                target = date.fromisoformat(row["target_date_label"])
                if day != FIRST + count * DAY or target != day + DAY:
                    raise ValueError(f"Daily dates are not unique and consecutive for {gauge}.")
                area = float(row["daymet_area_m2"]) / 1_000_000
                if daily_areas.setdefault(gauge, area) != area:
                    raise ValueError(f"Forcing header area changed over time for {gauge}.")
                count += 1
                quality[row["discharge_qc"] or "missing_row"] += 1
                within = row["target_within_block"] == "True"
                eligible = row["eligible_within_block_all_windows"] == "True"
                observed = bool(row["target_discharge_ft3_s"])
                if within != (day < LAST) or eligible != (within and observed):
                    raise ValueError(f"Coverage does not match accepted missing-target-only scope at {gauge} {day}.")
                if within:
                    flag = row["target_discharge_qc"] or "missing_row"
                    target_quality[flag] += 1
                    if not observed:
                        if flag not in ("M", "missing_row") or (row["target_discharge_present"] == "True") != (flag == "M"):
                            raise ValueError(f"Unexpected missing-target provenance: {gauge} {target}.")
                        reasons[flag] += 1
                        dates.append({"gauge_id": gauge, "predictor_date_label": day.isoformat(),
                                      "target_date_label": target.isoformat(), "target_quality_flag": flag,
                                      "target_source_row_present": row["target_discharge_present"] == "True"})
                if eligible:
                    eligible_count += 1
                    if start is None:
                        start = day
                elif start is not None:
                    gauge_periods.append({"gauge_id": gauge, "first_predictor_date": start.isoformat(),
                                          "last_predictor_date": (day - DAY).isoformat(),
                                          "first_target_date": (start + DAY).isoformat(), "last_target_date": day.isoformat(),
                                          "pairs": (day - start).days})
                    start = None
            if count != required or start is not None:
                raise ValueError(f"Incomplete calendar or unclosed predictor period for {gauge}.")
            periods.extend(gauge_periods)
            diagnostics.append({
                "gauge_id": gauge, "basin_days": count, "within_period_candidates": count - 1,
                "eligible_pairs": eligible_count, "missing_target_pairs": sum(reasons.values()),
                "eligible_pair_fraction": eligible_count / (count - 1),
                "same_label_A": quality["A"], "same_label_A_estimated": quality["A:e"],
                "same_label_M": quality["M"], "same_label_row_absent": quality["missing_row"],
                "target_A": target_quality["A"], "target_A_estimated": target_quality["A:e"],
                "target_M": target_quality["M"], "target_row_absent": target_quality["missing_row"],
                "continuous_eligible_periods": len(gauge_periods),
                "longest_eligible_period_pairs": max((r["pairs"] for r in gauge_periods), default=0),
            })
    if (daily_areas.keys() != gauges or sum(r["eligible_pairs"] for r in diagnostics) != 172_289
            or len(dates) != 3001 or sum(r["pairs"] for r in periods) != 172_289):
        raise ValueError("Discharge diagnostics do not reconcile with the accepted development result.")
    return diagnostics, dates, periods, daily_areas


def check_areas(attributes, daily_areas, spatial):
    definitions = {
        gauge: {
            **{key: float(attributes[gauge][key]) for key in AREA[:2]},
            "forcing_header_area_km2": daily_areas[gauge],
            "verified_polygon_area_km2": spatial[gauge]["polygon_area_km2"],
        } for gauge in sorted(attributes)
    }
    comparison = {}
    for reference, other in combinations(AREA, 2):
        differences = {gauge: 100 * (row[other] - row[reference]) / row[reference] for gauge, row in definitions.items()}
        comparison[f"{other}_relative_to_{reference}"] = {
            "median_absolute_percent": median(map(abs, differences.values())),
            "maximum_absolute_percent": max(map(abs, differences.values())),
            "largest_gauge": max(differences, key=lambda g: abs(differences[g])),
            "difference_over_5_percent_gauges": [g for g, value in differences.items() if abs(value) > 5],
            "difference_over_10_percent_gauges": [g for g, value in differences.items() if abs(value) > 10],
            "signed_percent_by_gauge": differences,
        }
    return {"units": "km²", "values_by_gauge": definitions, "pairwise_comparison": comparison}


def run(root):
    config_path = root / "configs" / f"{STEM}.json"
    schema = json.loads(config_path.read_bytes())
    tables = root / "outputs" / "tables"
    expansion = checked_json(tables / "stage_03_development_1999_2014.json", EXPANSION_SHA)
    if expansion["status"] != "passed_with_source_gaps":
        raise ValueError("The accepted expansion QC is required.")
    frozen_manifest = checked_json(tables / "stage_03_catchment_screen_development_manifest.json", MANIFEST_SHA)
    gauges = {gauge_key(row["gauge_id"]) for row in frozen_manifest["proposed"]}
    if len(gauges) != 30:
        raise ValueError("The frozen manifest no longer identifies thirty unique gauges.")
    spatial_rel = "outputs/tables/stage_03_development_1999_2014_spatial.json"
    spatial = checked_json(root / spatial_rel, expansion["artifacts"][spatial_rel]["sha256"])
    if spatial.keys() != gauges:
        raise ValueError("The accepted spatial audit does not match the development cohort.")
    source = {gauge: {} for gauge in gauges}
    tables_report, key_sets = {}, {}
    for table, policy in schema["tables"].items():
        raw = root / "data" / "raw" / "camels" / "camels_attributes_v2.0" / f"camels_{table}.txt"
        all_fields = [row["source_column"] for row in schema["attributes"] if table in row["source_tables"]]
        tables_report[table] = {**policy, "data_columns_documented": len(all_fields),
                                "expected_release_columns": all_fields}
        if policy["data_status"] == "cached":
            selected, key_sets[table], receipt = load_attributes(raw, all_fields, policy["md5"], gauges)
            tables_report[table].update(receipt, path=str(raw.relative_to(root)))
            for gauge, row in selected.items():
                if set(row) & source[gauge].keys():
                    raise ValueError("Same-named attributes require an explicit provenance decision.")
                source[gauge].update(row)
        elif raw.exists():
            raise ValueError(f"Documented cache scope has changed: {raw}.")
    if key_sets["topo"] != key_sets["clim"] or len(key_sets["clim"]) != 671:
        raise ValueError("Source key cardinality differs from the accepted release.")
    quality, redundancy = attribute_quality(source, {x.upper() for x in schema["data_missing_markers_screened"]})
    decisions = {field["source_column"]: field["eligibility"] for field in schema["attributes"]}
    if len(decisions) != len(schema["attributes"]):
        raise ValueError("The eligibility matrix contains duplicate field definitions.")
    primary = schema["feature_sets"]["proposed_primary"]
    if (set(primary) != {name for name, status in decisions.items() if status == "ELIGIBLE"}
            or any(name not in quality or quality[name]["missing"] or quality[name]["range_flags"] for name in primary)):
        raise ValueError("Proposed primary features do not match the eligible, checked variables.")
    daily_rel = "data/processed/stage_03_development_1999_2014.csv"
    daily_path = root / daily_rel
    before = expansion["artifacts"][daily_rel]["sha256"]
    coverage, dates, periods, daily_areas = read_development_daily(daily_path, before, gauges)
    by_column = []
    for field in schema["attributes"]:
        name = field["source_column"]
        observed = quality.get(name)
        cached = observed is not None or name == "gauge_id"
        by_column.append({
            **field, "source_tables": "|".join(f"camels_{x}.txt" for x in field["source_tables"]),
            "header_evidence": "verified_cached_header" if cached else "published_schema_only_unverified_file_header",
            "development_missing": observed["missing"] if observed else 0 if name == "gauge_id" else None,
            "development_sentinels": json.dumps(observed["missing_marker_counts"], sort_keys=True)
            if observed else "{}" if name == "gauge_id" else "unassessed_no_cached_values",
        })
    files = {
        "inventory": csv_payload(by_column),
        "discharge_coverage": csv_payload(coverage),
        "missing_targets": csv_payload(dates),
        "eligible_periods": csv_payload(periods),
    }
    audit = {
        "status": "complete_pending_master_chat_approval", "authorized_gauges": sorted(gauges),
        "attributes": len(by_column), "classification_counts": dict(Counter(row["eligibility"] for row in by_column)),
        "audited_cached_columns_including_id": len(quality) + 1, "tables": tables_report,
        "references": schema["references"], "eligibility_matrix": schema["attributes"],
        "legacy_v1_2_metadata": schema["legacy_v1_2_metadata"],
        "temporal_and_fairness": {
            "development_period": [FIRST.isoformat(), LAST.isoformat()],
            "camels_climate_reference_period": ["1989-10-01", "2009-09-30"],
            "camels_climate_overlap_days": (date(2009, 9, 30) - FIRST).days + 1,
            "modis_reference_years": [2002, 2014],
            "temporal_cutoff": "pending Master Chat; freeze before scoring",
            "primary_requires_identical_static_fields_and_values": True,
            "daymet_climate_primary": False,
            "spatial_support_requires_review_gauges": ["10166430", "05057200", "14137000"],
        },
        "feature_sets": schema["feature_sets"], "development_quality": quality,
        "development_missing_markers_screened": schema["data_missing_markers_screened"],
        "duplicate_and_redundant_descriptors": redundancy, "drainage_area": check_areas(source, daily_areas, spatial),
        "attribute_key_reconciliation": {"topography_to_climate": "one_to_one", "future_daily_to_static": "many_to_one",
                                         "matched_keys": len(gauges), "duplicate_or_unmatched_development_keys": 0},
        "discharge_coverage": {
            "unique_basin_days": sum(row["basin_days"] for row in coverage),
            "eligible_pairs": sum(row["eligible_pairs"] for row in coverage),
            "missing_target_pairs": len(dates), "continuous_eligible_periods": len(periods),
            "missing_target_flags": dict(Counter(row["target_quality_flag"] for row in dates)),
            "matched_pairs_at_06154410": next(row["eligible_pairs"] for row in coverage if row["gauge_id"] == "06154410"),
            "missing_targets_at_06154410": sum(row["gauge_id"] == "06154410" for row in dates),
        },
        "verified_input_sha256": {daily_rel: before, "development_manifest": MANIFEST_SHA,
                                  "accepted_expansion_qc": EXPANSION_SHA,
                                  "static_audit_config": file_digest(config_path),
                                  spatial_rel: expansion["artifacts"][spatial_rel]["sha256"]},
        "external_data_bytes": 0, "real_attribute_join_executed": False,
        "gate_A": "CONDITIONAL PASS", "gate_B": "PENDING",
    }
    if file_digest(daily_path) != before:
        raise ValueError("The authoritative daily dataset changed during the audit.")
    audit["outputs"] = {}
    for suffix, payload in files.items():
        path = tables / f"{STEM}_{suffix}.csv"
        write_atomic(path, payload)
        audit["outputs"][str(path.relative_to(root))] = {"bytes": len(payload), "sha256": sha256(payload).hexdigest()}
    write_atomic(tables / f"{STEM}.json", (json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode())
    return {key: audit[key] for key in ("status", "attributes", "classification_counts",
                                        "audited_cached_columns_including_id", "discharge_coverage", "feature_sets")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print(json.dumps(run(args.project.resolve()), indent=2))
