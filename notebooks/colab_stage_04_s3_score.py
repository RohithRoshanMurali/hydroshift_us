"""Score the 90-day terrain ablation on the locked Task 04.6 evaluation cases."""

import argparse
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import replace
from datetime import date
from itertools import groupby
from math import isfinite
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import PREDICTION_COLUMNS, frozen_inputs
from colab_stage_04_baseline_score import (
    FIT_SHA, SCORED_CASE_COLUMNS, SCORE_TABLES, build_tables, reconcile_support, verified_fit,
)
from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s1_score import (
    FOLD_GAUGE_FIELDS, event_index, label_contrast, row_key, summarize_negatives, verify_fixed_summaries,
)
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_04_s3_fit import TABLES as FIT_TABLES
from colab_stage_04_sensitivity_freeze import verify_score_and_figures
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules
from src.evaluation.baseline_splits import index_unique
from src.evaluation.baseline_uncertainty import paired_interval
from src.models.development_baselines import role_keys

S3_FIT_SHA = "75f7900e08d558dcf46789247309f36862fba410a019018a874dcd0d8596fefa"
TABLES = "stage_04_s3_scores_v1"
FIXED = {"daymet": "B1", "utc_right": "B2"}
WEATHER_ONLY = {"daymet_weather_only": "B1", "utc_right_weather_only": "B2"}
COMPARISONS = {
    "terrain_removal_B1": ("daymet", "daymet_weather_only"),
    "terrain_removal_B2": ("utc_right", "utc_right_weather_only"),
    "precipitation_source_weather_only": ("daymet_weather_only", "utc_right_weather_only"),
}


def verify_fit_receipt(root, outputs, baseline, baseline_spec, spec):
    folder = outputs / "tables" / FIT_TABLES
    path = folder / "report.json"
    eda.require(file_digest(path) == S3_FIT_SHA, "The verified S3 fit receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require((report["status"], report["experiment"], report["stage"]) == ("passed", "S3", "fit")
                and report["sensitivity_freeze_sha256"] == SENSITIVITY_FREEZE_SHA
                and report["baseline_fit_sha256"] == FIT_SHA
                and report["baseline_prediction_sha256"] == baseline["prediction_sha256"]
                and report["prediction_keys"] == baseline["prediction_keys"]
                and report["removed_features"] == spec["remove_together"] and report["mask"] == spec["mask"]
                and report["precipitation_columns"] == {arm: baseline_spec["arms"][arm] for arm in FIXED.values()}
                and all(value == 0 for value in report["scope"].values()), "Unexpected S3 fitting scope or inputs.")
    for name, digest in report["provenance"].items():
        eda.require(file_digest(root / name) == digest, f"S3 fit implementation changed: {name}.")
    for name, info in report["tables"].items():
        eda.require(file_digest(folder / name) == info["sha256"], f"S3 fit table changed: {name}.")
    predictions = root / report["prediction_file"]
    eda.require(file_digest(predictions) == report["prediction_sha256"], "The fixed S3 prediction file changed.")
    return report, predictions


def join_predictions(alternatives, fixed, scored, floor):
    """Attach the frozen observations only where both S3 configurations have the same prediction key."""
    observed = next(scored, None)
    for alternate, original in zip(alternatives, fixed, strict=True):
        key = row_key(original)
        issue = original["issue_date_label"]
        median = float(original["regional_reference_mm_day"])
        eda.require(row_key(alternate) == key and alternate["issue_date_label"] == issue
                    and isfinite(median) and median >= 0 and float(alternate["regional_reference_mm_day"]) == median,
                    f"An S3 key, issue date or regional median differs: {key}.")
        raw, values = {}, {"median": median}
        for columns, row in ((FIXED, original), (WEATHER_ONLY, alternate)):
            for label, arm in columns.items():
                raw[label] = float(row[arm + "_raw_mm_day"])
                values[label] = float(row[arm + "_mm_day"])
                eda.require(isfinite(raw[label]) and values[label] == max(floor, raw[label]),
                            f"Invalid S3 raw or clipped prediction: {key} {label}.")
        if observed is not None and key == row_key(observed):
            eda.require(observed["issue_date_label"] == issue
                        and all(float(observed[k]) == float(original[k]) for k in PREDICTION_COLUMNS[5:]),
                        f"The original scored predictions differ from the fixed fit: {key}.")
            yield key, raw, values, observed
            observed = next(scored, None)
        else:
            yield key, raw, values, None
    eda.require(observed is None, "A frozen scored case is missing an S3 prediction.")


def score_keys(rows, roles, fixed_coverage):
    parts, events = defaultdict(list), defaultdict(list)
    coverage_rows, negatives = [], []
    seen = set()
    for key, block in groupby(rows, key=lambda row: row[0][:3]):
        eda.require(key in roles and key in fixed_coverage and key not in seen, f"Unexpected S3 basin-fold: {key}.")
        seen.add(key)
        role = roles[key]
        observations, values, fixed_high = {}, {}, {}
        raw_counts, scored_counts = Counter(), Counter()
        for (gauge, label), (prediction_key, raw, predictions, scored) in zip(role_keys([role]), block, strict=True):
            eda.require(prediction_key[-2:] == (gauge, label), f"Unexpected S3 target key: {prediction_key}.")
            raw_counts.update(arm for arm, value in raw.items() if value < 0)
            if scored is None:
                continue
            depth, quality = float(scored["observed_mm_day"]), scored["discharge_qc"]
            eda.require(isfinite(depth) and depth >= 0 and quality in ("A", "A:e"), f"Invalid observed case: {key} {label}.")
            day = date.fromisoformat(label)
            observations[day] = rules.Observation(depth, quality)
            values[day] = predictions
            fixed_high[day] = scored["above_Q95"]
            scored_counts.update(arm for arm, value in raw.items() if value < 0)
        coverage = rules.scoring_support(observations)
        reconcile_support(coverage, fixed_coverage[key], key)
        count = int(role["predictor_keys"])
        threshold = coverage["observed_Q95_mm_day"]
        eda.require(count == int(fixed_coverage[key]["predictor_keys"])
                    and all(str(threshold is not None and obs.depth > threshold) == fixed_high[day]
                            for day, obs in observations.items()), f"An S3 predictor or Q95 mask changed: {key}.")
        meta = {field: role[field] for field in (*FOLD_GAUGE_FIELDS, "group_id", "stratum")}
        meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
        window = tuple(date.fromisoformat(role[f]) for f in ("target_first", "target_last"))
        coverage_rows.append({**meta, "target_first": window[0].isoformat(), "target_last": window[1].isoformat(),
                              "predictor_keys": count, **coverage})
        for name, (comparator, candidate) in COMPARISONS.items():
            triple = {day: (row["median"], row[comparator], row[candidate]) for day, row in values.items()}
            slices, peaks = results.score_basin_fold(meta, window, observations, triple, coverage)
            parts[name].extend(slices)
            events[name].extend(peaks)
        for arm in (*FIXED, *WEATHER_ONLY):
            negatives.append({
                **meta, "arm": arm, "predictor_keys": count, "scored_cases": len(observations),
                "predictor_raw_negatives": raw_counts[arm], "scored_raw_negatives": scored_counts[arm],
            })
    eda.require(seen == roles.keys() == fixed_coverage.keys(), "An S3 basin-fold is missing.")
    return parts, events, coverage_rows, negatives


def source_interaction(daymet, pardig, scoring):
    """Paired change in the PARDIG-minus-Daymet MAE gap when terrain is removed."""
    import numpy as np

    groups = defaultdict(list)
    for a, b in zip(daymet, pardig, strict=True):
        eda.require(a.meta == b.meta and a.support == b.support and a.window == b.window and a.dates == b.dates
                    and np.array_equal(a.values[:, 0], b.values[:, 0]),
                    "Terrain effects across sources do not share the exact observed cases.")
        error_a = np.abs(a.values[:, 2:4] - a.values[:, 0, None])
        error_b = np.abs(b.values[:, 2:4] - b.values[:, 0, None])
        # The bootstrap subtracts the comparator error from the candidate error.
        # These cross-sums give (B2 weather-only - B2 terrain) - (B1 weather-only - B1 terrain).
        combined = np.zeros_like(a.values)
        combined[:, 2] = error_b[:, 0] + error_a[:, 1]
        combined[:, 3] = error_b[:, 1] + error_a[:, 0]
        part = replace(a, values=combined)
        meta = a.meta
        key = (meta["design"], meta["quality"], meta["flow"])
        groups[(*key, "A")].append(part)
        if meta["population_B_scoring_member"]:
            groups[(*key, "B_subset")].append(part)
    for (design, quality, flow, population), group in sorted(groups.items()):
        for block in scoring["bootstrap_calendar_block_days"]:
            interval = paired_interval(group, "delta_MAE", block, scoring["bootstrap_draws"], scoring["bootstrap_seed"])
            yield {"design": design, "quality": quality, "flow": flow, "population": population,
                   **interval, "metric": "change_in_PARDIG_minus_Daymet_MAE_gap"}


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "scorable_cases", "primary_spatial_scores",
                                        "primary_spatial_interaction", "runtime", "scope")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    baseline_spec, _, pins, all_roles, _, _ = frozen_inputs(root, project)
    spec, _ = verified_sensitivity_freeze(root, project, pins)
    baseline, fixed, _ = verified_fit(root, outputs)
    fit, alternatives = verify_fit_receipt(root, outputs, baseline, baseline_spec, spec["S3"])
    score = verify_score_and_figures(root, outputs, spec, baseline)
    baseline_tables = outputs / "tables" / SCORE_TABLES
    out = outputs / "tables" / TABLES
    path = out / "report.json"
    signature = {
        "task": "04.7", "experiment": "S3", "stage": "score", "s3_fit_sha256": S3_FIT_SHA,
        "s3_prediction_sha256": fit["prediction_sha256"], "baseline_score_sha256": spec["baseline_score_sha256"],
        "baseline_scored_case_sha256": score["scored_case_sha256"],
        "provenance": {f"notebooks/{name}": file_digest(root / "notebooks" / name) for name in (
            "colab_stage_04_s3_score.py", "colab_stage_04_s1_score.py", "colab_stage_04_s2_score.py",
        )},
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items()),
                    "Existing S3 score receipt differs from the verified inputs.")
        for name, info in report["tables"].items():
            eda.require(file_digest(out / name) == info["sha256"], f"S3 score table changed: {name}.")
        return preview(report)

    roles = index_unique((row for row in all_roles if row["role"] == "validation"), FOLD_GAUGE_FIELDS)
    audit = index_unique(eda.read_csv(baseline_tables / "high_flow_coverage.csv"), FOLD_GAUGE_FIELDS)
    with ExitStack() as stack:
        a = read_gzip_csv(stack, alternatives, PREDICTION_COLUMNS)
        b = read_gzip_csv(stack, fixed, PREDICTION_COLUMNS)
        observed = read_gzip_csv(stack, root / score["scored_case_file"], SCORED_CASE_COLUMNS)
        joined = join_predictions(a, b, observed, baseline_spec["training"]["prediction_floor_mm_day"])
        parts, events, coverage, negatives = score_keys(joined, roles, audit)
    cases = Counter()
    for row in coverage:
        cases[row["design"]] += row["reference_days"]
    eda.require(dict(cases) == score["scorable_cases"] and sum(row["predictor_keys"] for row in coverage) == fit["prediction_keys"],
                "S3 scored or predictor case totals differ from the frozen receipts.")
    for receipt, labels in ((baseline, FIXED), (fit, WEATHER_ONLY)):
        eda.require(all(sum(r["predictor_raw_negatives"] for r in negatives if r["arm"] == arm)
                        == receipt["raw_negative_counts"][prefix] for arm, prefix in labels.items()),
                    "S3 raw-negative counts differ from the verified fit.")
    tables = defaultdict(list)
    fixed_events = event_index(eda.read_csv(baseline_tables / "peak_event_scores.csv"))
    for name, (comparator, candidate) in COMPARISONS.items():
        eda.require(len(events[name]) == len(fixed_events) and event_index(events[name]) == fixed_events,
                    f"The complete observed event windows changed for {name}.")
        for table, values in build_tables(parts[name], coverage, events[name], baseline_spec).items():
            if table != "high_flow_coverage":
                tables[table].extend({"comparison": name, **label_contrast(row, candidate, comparator)} for row in values)
    verify_fixed_summaries((row for row in tables["design_summary"] if row["comparator"] in FIXED),
                           eda.read_csv(baseline_tables / "design_summary.csv"))
    interaction = list(source_interaction(parts["terrain_removal_B1"], parts["terrain_removal_B2"], baseline_spec["scoring"]))
    tables.update(high_flow_coverage=coverage, raw_negative_diagnostics=negatives,
                  raw_negative_summary=summarize_negatives(negatives), terrain_source_interaction=interaction)
    fields = ("comparison", "flow", "scored_basins", "scored_days", "complete_events_scored",
              "comparator_MAE_mean", "candidate_MAE_mean", "delta_MAE_mean")
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)), "scorable_cases": dict(cases),
        "primary_spatial_scores": [{k: row[k] for k in fields} for row in tables["design_summary"]
                                   if (row["design"], row["quality"], row["population"]) == ("spatial", "primary", "A")],
        "primary_spatial_interaction": [row for row in interaction
                                        if (row["design"], row["quality"], row["population"]) == ("spatial", "primary", "A")],
        "runtime": {"total_seconds": round(perf_counter() - start, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    * (1 if sys.platform == "darwin" else 1024)},
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "fixed_baseline_scoring_cases_reused": True},
    }
    save_bundle(out, tables, report)
    return preview(report)


def main():
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
