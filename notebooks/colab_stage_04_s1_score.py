"""Score the two S1 alternatives on the fixed Task 04.6 observation masks."""

import argparse
import csv
import gzip
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from datetime import date
from itertools import groupby
from math import isclose, isfinite
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import frozen_inputs
from colab_stage_04_baseline_score import FIT_SHA, SCORE_TABLES, build_tables, reconcile_support, verified_fit
from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_04_s1_fit import ARMS, KEYS, PREDICTION_COLUMNS, S1_FIT_TABLES, SENSITIVITY_FREEZE_SHA
from colab_stage_04_s1_fit import verified_sensitivity_freeze
from colab_stage_04_sensitivity_freeze import verify_score_and_figures
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import baseline_splits
from src.evaluation import development_scoring as scoring

S1_FIT_SHA = "4102a2a5cab0f5f1964f828130239be5c8ec1e5fb0788d5ce60eebcbfd241cf3"
S1_SCORE_TABLES = "stage_04_s1_scores_v1"
FIXED_ARMS = {"daymet": "B1", "utc_right": "B2"}
COMPARISONS = tuple((candidate, comparator) for candidate in ARMS for comparator in FIXED_ARMS)
FOLD_GAUGE_FIELDS = ("design", "fold", "gauge_id")
EVENT_FIELDS = ("design", "fold", "gauge_id", "quality", "event_first", "event_last", "observed_peak_date")


def verified_s1_fit(root, outputs, base, sensitivity):
    directory = outputs / "tables" / S1_FIT_TABLES
    path = directory / "report.json"
    eda.require(file_digest(path) == S1_FIT_SHA, "The verified S1 fit receipt changed.")
    receipt = json.loads(path.read_bytes())
    columns = dict(zip(ARMS, sensitivity["S1"]["alternatives"], strict=True))
    eda.require(receipt["status"] == "passed" and receipt["stage"] == "fit" and receipt["experiment"] == "S1"
                and receipt["sensitivity_freeze_sha256"] == SENSITIVITY_FREEZE_SHA
                and receipt["baseline_fit_sha256"] == FIT_SHA
                and receipt["baseline_prediction_sha256"] == base["prediction_sha256"]
                and receipt["prediction_keys"] == base["prediction_keys"]
                and receipt["precipitation_columns"] == columns
                and all(v == 0 for v in receipt["scope"].values()), "Unexpected S1 fitting scope or provenance.")
    for relative, digest in receipt["provenance"].items():
        eda.require(file_digest(root / relative) == digest, f"S1 fitting code changed: {relative}.")
    for file, info in receipt["tables"].items():
        eda.require(file_digest(directory / file) == info["sha256"], f"Verified S1 fit table changed: {file}.")
    predictions = root / receipt["prediction_file"]
    eda.require(file_digest(predictions) == receipt["prediction_sha256"], "Fixed S1 prediction bytes changed.")
    return receipt, predictions


def row_key(row, fields=KEYS):
    return tuple(row[field] for field in fields)


def join_rows(alternatives, fixed, scored, floor):
    """Match all held-out predictor keys and the fixed subset with observations."""
    scored = iter(scored)
    observed = next(scored, None)
    for alternate, original in zip(alternatives, fixed, strict=True):
        key = row_key(original)
        eda.require(row_key(alternate) == key and alternate["issue_date_label"] == original["issue_date_label"],
                    f"S1 and baseline held-out rows differ: {key}.")
        raw, predictions = {}, {"median": float(original["regional_reference_mm_day"])}
        for arm, prefix in FIXED_ARMS.items():
            raw[arm] = float(original[prefix + "_raw_mm_day"])
            predictions[arm] = float(original[prefix + "_mm_day"])
        for arm in ARMS:
            raw[arm] = float(alternate[arm + "_raw"])
            predictions[arm] = float(alternate[arm])
        eda.require(all(isfinite(value) and predictions[arm] == max(floor, value) for arm, value in raw.items())
                    and isfinite(predictions["median"]), f"Invalid raw prediction or clipping at {key}.")
        if observed is None or row_key(observed) != key:
            yield key, raw, predictions, None
            continue
        eda.require(observed["issue_date_label"] == original["issue_date_label"]
                    and all(float(observed[k]) == float(original[k]) for k in
                            ("regional_reference_mm_day", "B1_mm_day", "B2_mm_day", "B1_raw_mm_day", "B2_raw_mm_day")),
                    f"The fixed scored predictions differ from the fit: {key}.")
        yield key, raw, predictions, observed
        observed = next(scored, None)
    eda.require(observed is None, "A verified baseline scored case had no matched predictor row.")


def score_keys(rows, roles, coverage_audit):
    fields = (*FOLD_GAUGE_FIELDS, "group_id", "stratum")
    parts = {contrast: [] for contrast in COMPARISONS}
    events = {contrast: [] for contrast in COMPARISONS}
    coverage_rows, negatives = [], []
    seen = set()
    for key, block in groupby(rows, key=lambda row: row[0][:3]):
        eda.require(key in roles and key not in seen, f"Unexpected or duplicate S1 basin-fold: {key}.")
        seen.add(key)
        role = roles[key]
        meta = {field: role[field] for field in fields}
        meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
        pairs, values, prior_high = {}, {}, {}
        raw_counts, scored_raw_counts = Counter(), Counter()
        count = 0
        for row_key_value, raw, prediction, scored in block:
            count += 1
            raw_counts.update(arm for arm, value in raw.items() if value < 0)
            if scored is None:
                continue
            target = date.fromisoformat(row_key_value[-1])
            depth, quality = float(scored["observed_mm_day"]), scored["discharge_qc"]
            eda.require(target not in pairs and isfinite(depth) and depth >= 0 and quality in ("A", "A:e"),
                        f"Invalid fixed scored case at {row_key_value}.")
            pairs[target] = scoring.Observation(depth, quality)
            values[target] = prediction
            prior_high[target] = scored["above_Q95"]
            scored_raw_counts.update(arm for arm, value in raw.items() if value < 0)
        eda.require(count == int(role["predictor_keys"]) == int(coverage_audit[key]["predictor_keys"]),
                    f"S1 predictor case count changed for {key}.")
        coverage = scoring.scoring_support(pairs)
        reconcile_support(coverage, coverage_audit[key], key)
        threshold = coverage["observed_Q95_mm_day"]
        eda.require(all(str(threshold is not None and obs.depth > threshold) == prior_high[label]
                        for label, obs in pairs.items()), f"A fixed high-flow day changed for {key}.")
        window = (date.fromisoformat(role["target_first"]), date.fromisoformat(role["target_last"]))
        coverage_rows.append({**meta, "target_first": role["target_first"], "target_last": role["target_last"],
                              "predictor_keys": count, **coverage})
        for candidate, comparator in COMPARISONS:
            triple = {day: (row["median"], row[comparator], row[candidate]) for day, row in values.items()}
            slices, peaks = results.score_basin_fold(meta, window, pairs, triple, coverage)
            parts[candidate, comparator].extend(slices)
            events[candidate, comparator].extend(peaks)
        for arm in (*FIXED_ARMS, *ARMS):
            negatives.append({**meta, "arm": arm, "predictor_keys": count, "scored_cases": len(pairs),
                              "predictor_raw_negatives": raw_counts[arm], "scored_raw_negatives": scored_raw_counts[arm]})
    eda.require(seen == roles.keys() == coverage_audit.keys(), "A frozen S1 basin-fold is missing.")
    return parts, events, coverage_rows, negatives


def label_contrast(row, candidate, comparator):
    values = {"candidate": candidate, "comparator": comparator}
    for field, value in row.items():
        if field.startswith("B1_"):
            field = "comparator_" + field[3:]
        elif field.startswith("B2_"):
            field = "candidate_" + field[3:]
        elif field == "delta_MAE_B2_minus_B1":
            field = "delta_MAE_candidate_minus_comparator"
        values[field] = value
    return values


def event_index(rows):
    return {row_key(row, EVENT_FIELDS): float(row["observed_peak_mm_day"]) for row in rows}


def summarize_negatives(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["design"], "A", row["arm"]].append(row)
        if row["population_B_scoring_member"]:
            groups[row["design"], "B_subset", row["arm"]].append(row)
    summary = []
    for (design, population, arm), items in sorted(groups.items()):
        sums = {k: sum(row[k] for row in items) for k in (
            "predictor_keys", "scored_cases", "predictor_raw_negatives", "scored_raw_negatives")}
        summary.append({
            "design": design, "population": population, "arm": arm, **sums,
            "predictor_negative_fraction": sums["predictor_raw_negatives"] / sums["predictor_keys"],
            "scored_negative_fraction": sums["scored_raw_negatives"] / sums["scored_cases"] if sums["scored_cases"] else None,
        })
    return summary


def verify_fixed_summaries(rows, baseline_rows):
    fields = ("design", "population", "quality", "flow")
    reference = baseline_splits.index_unique(baseline_rows, fields)
    for row in rows:
        original = reference[row_key(row, fields)]
        prefix = FIXED_ARMS[row["comparator"]]
        eda.require(row["scored_basins"] == int(original["scored_basins"])
                    and row["scored_days"] == int(original["scored_days"])
                    and row["complete_events_scored"] == int(original["complete_events_scored"]),
                    "Fixed S1 comparator score support changed.")
        for new, old in (("comparator_MAE_mean", prefix + "_MAE_mean"), ("reference_MAE_mean", "reference_MAE_mean")):
            expected = original[old]
            eda.require((row[new] is None if not expected
                         else row[new] is not None and isclose(row[new], float(expected), abs_tol=1e-12)),
                        "The saved comparator's equal-basin MAE changed.")


def preview(report):
    return {field: report[field] for field in ("status", "report_file", "scorable_cases", "primary_spatial_scores",
                                             "scope", "runtime")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    baseline_spec, _, pins, roles, _, _ = frozen_inputs(root, project)
    spec, _ = verified_sensitivity_freeze(root, project, pins)
    base, fixed_predictions, _ = verified_fit(root, outputs)
    s1, s1_predictions = verified_s1_fit(root, outputs, base, spec)
    baseline_report = verify_score_and_figures(root, outputs, spec, base)
    baseline_folder = outputs / "tables" / SCORE_TABLES
    destination = outputs / "tables" / S1_SCORE_TABLES
    path = destination / "report.json"
    provenance = {str(file.relative_to(root)): file_digest(file) for file in (Path(__file__).resolve(),)}
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and report["provenance"] == provenance
                    and report["s1_fit_sha256"] == S1_FIT_SHA
                    and report["baseline_score_sha256"] == spec["baseline_score_sha256"],
                    "Existing S1 score receipt differs from this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(destination / name) == info["sha256"], f"S1 scoring table changed: {name}.")
        return preview(report)
    active_roles = baseline_splits.index_unique((row for row in roles if row["role"] == "validation"), FOLD_GAUGE_FIELDS)
    audit = baseline_splits.index_unique(eda.read_csv(baseline_folder / "high_flow_coverage.csv"), FOLD_GAUGE_FIELDS)
    with gzip.open(s1_predictions, "rt", encoding="utf-8", newline="") as a, (
        gzip.open(fixed_predictions, "rt", encoding="utf-8", newline="")
    ) as b, gzip.open(root / baseline_report["scored_case_file"], "rt", encoding="utf-8", newline="") as c:
        alternatives = csv.DictReader(a)
        eda.require(tuple(alternatives.fieldnames) == PREDICTION_COLUMNS, "Unexpected S1 prediction columns.")
        rows = join_rows(alternatives, csv.DictReader(b), csv.DictReader(c), baseline_spec["training"]["prediction_floor_mm_day"])
        parts, events, coverage, negatives = score_keys(rows, active_roles, audit)
    cases = Counter()
    for row in coverage:
        cases[row["design"]] += row["reference_days"]
    eda.require(dict(cases) == baseline_report["scorable_cases"], "The S1 common observed-case totals changed.")
    eda.require(sum(row["predictor_keys"] for row in coverage) == s1["prediction_keys"], "S1 predictor row count changed.")
    for receipt, labels in ((s1, {arm: arm for arm in ARMS}), (base, FIXED_ARMS)):
        eda.require(all(sum(r["predictor_raw_negatives"] for r in negatives if r["arm"] == arm)
                        == receipt["raw_negative_counts"][label] for arm, label in labels.items()),
                    "Negative-prediction inventory does not match the fit receipts.")
    tables = defaultdict(list)
    fixed_events = event_index(eda.read_csv(baseline_folder / "peak_event_scores.csv"))
    for candidate, comparator in COMPARISONS:
        key = candidate, comparator
        eda.require(len(events[key]) == len(fixed_events) and event_index(events[key]) == fixed_events,
                    f"S1 complete high-flow event windows differ from the baseline: {key}.")
        for name, values in build_tables(parts[key], coverage, events[key], baseline_spec).items():
            if name != "high_flow_coverage":
                tables[name].extend(label_contrast(row, candidate, comparator) for row in values)
    verify_fixed_summaries(tables["design_summary"], eda.read_csv(baseline_folder / "design_summary.csv"))
    tables.update(high_flow_coverage=coverage, raw_negative_diagnostics=negatives,
                  raw_negative_summary=summarize_negatives(negatives))
    keep = ("candidate", "comparator", "flow", "scored_basins", "scored_days", "complete_events_scored",
            "comparator_MAE_mean", "candidate_MAE_mean", "delta_MAE_mean")
    headline = [{k: row[k] for k in keep} for row in tables["design_summary"]
                if row["design"] == "spatial" and row["population"] == "A" and row["quality"] == "primary"]
    report = {
        "task": "04.7", "experiment": "S1", "stage": "score", "status": "passed",
        "report_file": str(path.relative_to(root)), "s1_fit_sha256": S1_FIT_SHA,
        "s1_prediction_sha256": s1["prediction_sha256"], "baseline_score_sha256": spec["baseline_score_sha256"],
        "baseline_scored_case_sha256": baseline_report["scored_case_sha256"], "provenance": provenance,
        "scorable_cases": dict(cases), "primary_spatial_scores": headline,
        "runtime": {"total_seconds": round(perf_counter() - start, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    * (1 if sys.platform == "darwin" else 1024)},
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "fixed_baseline_scoring_cases_reused": True},
    }
    save_bundle(destination, tables, report)
    return preview(report)


def main():
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
