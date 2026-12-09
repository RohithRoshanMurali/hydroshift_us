"""Compare Population A and B fits on the frozen Population B observations."""

import argparse
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from itertools import groupby
from math import isclose, isfinite
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import PREDICTION_COLUMNS, frozen_inputs
from colab_stage_04_baseline_score import (
    FIT_SHA, SCORE_TABLES, SCORED_CASE_COLUMNS, build_tables, reconcile_support, verified_fit,
)
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, event_index, label_contrast, row_key, summarize_negatives
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_04_s4_fit import TABLES as FIT_TABLES, population_folds
from colab_stage_04_sensitivity_freeze import verify_score_and_figures
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules
from src.evaluation.baseline_splits import index_unique
from src.models.development_baselines import role_keys

S4_FIT_SHA = "ce06741f7fac6b6c4aa48d320d7e720cffdd9a4929ea5083040e5f63ab9e24c6"
TABLES = "stage_04_s4_scores_v1"
ARMS = {"Daymet": "B1", "PARDIG": "B2"}
COMPARISONS = {
    "refit_median": ("A_median", "B_median", "A_median"),
    "refit_Daymet": ("A_Daymet", "B_Daymet", "A_median"),
    "refit_PARDIG": ("A_PARDIG", "B_PARDIG", "A_median"),
    "source_A_fit_on_B": ("A_Daymet", "A_PARDIG", "A_median"),
    "source_B_refit_on_B": ("B_Daymet", "B_PARDIG", "B_median"),
}


def verify_fit_receipt(root, outputs, baseline, baseline_spec, spec, gauges):
    folder = outputs / "tables" / FIT_TABLES
    path = folder / "report.json"
    eda.require(file_digest(path) == S4_FIT_SHA, "The verified S4 fit receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require((report["status"], report["experiment"], report["stage"], report["fit_population"]) == ("passed", "S4", "fit", "B")
                and report["sensitivity_freeze_sha256"] == SENSITIVITY_FREEZE_SHA
                and report["baseline_fit_sha256"] == FIT_SHA
                and report["baseline_prediction_sha256"] == baseline["prediction_sha256"]
                and report["population_gauge_ids"] == sorted(gauges)
                and report["mask"] == spec["mask"]
                and report["precipitation_columns"] == {arm: baseline_spec["arms"][arm] for arm in ARMS.values()}
                and all(value == 0 for value in report["scope"].values()), "Unexpected S4 fitting scope or inputs.")
    for name, digest in report["provenance"].items():
        eda.require(file_digest(root / name) == digest, f"S4 fit implementation changed: {name}.")
    for name, info in report["tables"].items():
        eda.require(file_digest(folder / name) == info["sha256"], f"S4 fit table changed: {name}.")
    predictions = root / report["prediction_file"]
    eda.require(file_digest(predictions) == report["prediction_sha256"], "The fixed S4 prediction file changed.")
    return report, predictions


def join_predictions(refitted, fixed, scored, gauges, floor):
    """Select A baseline predictions and observations for B gauges, using exact prediction keys."""
    original = (row for row in fixed if row["gauge_id"] in gauges)
    labels = (row for row in scored if row["gauge_id"] in gauges)
    observed = next(labels, None)
    for new, old in zip(refitted, original, strict=True):
        key, issue = row_key(old), old["issue_date_label"]
        eda.require(row_key(new) == key and issue == new["issue_date_label"],
                    f"S4 prediction keys or issue dates differ: {key}.")
        raw, values = {}, {}
        for pop, row in (("A", old), ("B", new)):
            median = float(row["regional_reference_mm_day"])
            eda.require(isfinite(median) and median >= 0, f"Invalid S4 regional median: {key} {pop}.")
            values[f"{pop}_median"] = median
            for name, arm in ARMS.items():
                label = f"{pop}_{name}"
                raw[label] = float(row[f"{arm}_raw_mm_day"])
                values[label] = float(row[f"{arm}_mm_day"])
                eda.require(isfinite(raw[label]) and values[label] == max(floor, raw[label]),
                            f"Invalid S4 raw or clipped prediction: {key} {label}.")
        if observed is not None and key == row_key(observed):
            eda.require(observed["issue_date_label"] == issue
                        and all(float(observed[k]) == float(old[k]) for k in PREDICTION_COLUMNS[5:]),
                        f"The scored A predictions differ from the fixed fit: {key}.")
            yield key, raw, values, observed
            observed = next(labels, None)
        else:
            yield key, raw, values, None
    eda.require(observed is None, "A frozen Population B observation is missing a matched prediction.")


def score_keys(joined, roles, fixed_coverage):
    parts, events = defaultdict(list), defaultdict(list)
    coverage_rows, negatives = [], []
    seen = set()
    for key, rows in groupby(joined, key=lambda row: row[0][:3]):
        eda.require(key in roles and key in fixed_coverage and key not in seen, f"Unexpected S4 basin-fold: {key}.")
        seen.add(key)
        role = roles[key]
        observations, predictions, old_high = {}, {}, {}
        raw_negatives, scored_negatives = Counter(), Counter()
        for (_, target), (prediction_key, raw, values, scored) in zip(role_keys([role]), rows, strict=True):
            eda.require(prediction_key[-1] == target, f"S4 target key differs from the B90 roles: {prediction_key}.")
            raw_negatives.update(label for label, value in raw.items() if value < 0)
            if scored is None:
                continue
            day = date.fromisoformat(target)
            depth, quality = float(scored["observed_mm_day"]), scored["discharge_qc"]
            eda.require(isfinite(depth) and depth >= 0 and quality in ("A", "A:e"), f"Invalid observation: {key} {target}.")
            observations[day] = rules.Observation(depth, quality)
            predictions[day] = values
            old_high[day] = scored["above_Q95"]
            scored_negatives.update(label for label, value in raw.items() if value < 0)
        coverage = rules.scoring_support(observations)
        reconcile_support(coverage, fixed_coverage[key], key)
        count = int(role["predictor_keys"])
        threshold = coverage["observed_Q95_mm_day"]
        eda.require(count == int(fixed_coverage[key]["predictor_keys"])
                    and all(str(threshold is not None and obs.depth > threshold) == old_high[day]
                            for day, obs in observations.items()), f"S4 predictor or high-flow coverage changed: {key}.")
        meta = {field: role[field] for field in (*FOLD_GAUGE_FIELDS, "group_id", "stratum")}
        meta["population_B_scoring_member"] = True
        first, last = (role[f] for f in ("target_first", "target_last"))
        window = (date.fromisoformat(first), date.fromisoformat(last))
        coverage_rows.append({**meta, "target_first": first, "target_last": last, "predictor_keys": count, **coverage})
        for name, (comparator, candidate, median) in COMPARISONS.items():
            triples = {day: (r[median], r[comparator], r[candidate]) for day, r in predictions.items()}
            slices, peaks = results.score_basin_fold(meta, window, observations, triples, coverage)
            parts[name].extend(slices)
            events[name].extend(peaks)
        for pop in ("A", "B"):
            for arm in ARMS:
                label = f"{pop}_{arm}"
                negatives.append({
                    **meta, "arm": label, "predictor_keys": count, "scored_cases": len(observations),
                    "predictor_raw_negatives": raw_negatives[label], "scored_raw_negatives": scored_negatives[label],
                })
    eda.require(seen == roles.keys() == fixed_coverage.keys(), "A frozen Population B basin-fold is missing.")
    return parts, events, coverage_rows, negatives


def only_population_b(rows):
    """The shared scorer emits a full-set row and a B-subset row for these same gauges."""
    for row in rows:
        if row.get("population") == "B_subset":
            yield {**row, "population": "B"}
        elif "population" not in row:
            yield row


def verify_a_comparator(summary, prior):
    fields = ("design", "quality", "flow")
    reference = index_unique((row for row in prior if row["population"] == "B_subset"), fields)
    current = index_unique((row for row in summary if row["comparison"] == "source_A_fit_on_B"), fields)
    eda.require(current.keys() == reference.keys(), "The frozen A-fit-on-B score groups changed.")
    for key, row in current.items():
        old = reference[key]
        eda.require(all(row[k] == int(old[k]) for k in ("scored_basins", "scored_days", "complete_events_scored")),
                    f"The A-fit-on-B score support changed: {key}.")
        for field, name in (("reference", "reference"), ("comparator", "B1"), ("candidate", "B2")):
            value, expected = row[field + "_MAE_mean"], old[name + "_MAE_mean"]
            eda.require((value is None if not expected else
                         value is not None and isclose(value, float(expected), rel_tol=0, abs_tol=1e-12)),
                        f"A frozen A-fit-on-B MAE changed: {key} {field}.")


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "population_gauges", "scorable_cases",
                                        "primary_spatial_scores", "zero_semi_arid_training_folds", "runtime", "scope")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    baseline_spec, _, pins, approved, _, _ = frozen_inputs(root, project)
    spec, frozen = verified_sensitivity_freeze(root, project, pins)
    baseline, fixed, _ = verified_fit(root, outputs)
    first = date.fromisoformat(json.loads((root / CONTRACT_PATH).read_bytes())["period"][0])
    folds, gauges = population_folds(approved, eda.read_csv(frozen / "role_windows.csv"), spec["S4"]["mask"], first,
                                     baseline_spec["history_days"], spec["populations"]["B"]["gauges"])
    fit, new = verify_fit_receipt(root, outputs, baseline, baseline_spec, spec["S4"], gauges)
    score = verify_score_and_figures(root, outputs, spec, baseline)
    baseline_tables = outputs / "tables" / SCORE_TABLES
    out = outputs / "tables" / TABLES
    path = out / "report.json"
    signature = {
        "task": "04.7", "experiment": "S4", "stage": "score", "s4_fit_sha256": S4_FIT_SHA,
        "s4_prediction_sha256": fit["prediction_sha256"], "baseline_score_sha256": spec["baseline_score_sha256"],
        "baseline_scored_case_sha256": score["scored_case_sha256"],
        "provenance": {f"notebooks/{name}": file_digest(root / "notebooks" / name) for name in (
            "colab_stage_04_s4_score.py", "colab_stage_04_s1_score.py", "colab_stage_04_s2_score.py",
        )},
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items()),
                    "Existing S4 score receipt differs from the verified inputs.")
        for name, info in report["tables"].items():
            eda.require(file_digest(out / name) == info["sha256"], f"S4 score table changed: {name}.")
        return preview(report)

    roles = index_unique((row for fold in folds.values() for row in fold["validation"]), FOLD_GAUGE_FIELDS)
    audit = index_unique((row for row in eda.read_csv(baseline_tables / "high_flow_coverage.csv")
                          if row["gauge_id"] in gauges), FOLD_GAUGE_FIELDS)
    with ExitStack() as stack:
        a = read_gzip_csv(stack, fixed, PREDICTION_COLUMNS)
        b = read_gzip_csv(stack, new, PREDICTION_COLUMNS)
        observed = read_gzip_csv(stack, root / score["scored_case_file"], SCORED_CASE_COLUMNS)
        joined = join_predictions(b, a, observed, gauges, baseline_spec["training"]["prediction_floor_mm_day"])
        parts, events, coverage, negatives = score_keys(joined, roles, audit)
    cases = Counter()
    for row in coverage:
        cases[row["design"]] += row["reference_days"]
    eda.require(dict(cases) == fit["matched_observed_counts"]
                and sum(row["predictor_keys"] for row in coverage) == fit["prediction_keys"],
                "S4 common scored or predictor case totals differ from the fitting receipt.")
    for name, arm in ARMS.items():
        eda.require(sum(row["predictor_raw_negatives"] for row in negatives if row["arm"] == "B_" + name)
                    == fit["raw_negative_counts"][arm], "S4 refit raw-negative counts differ from the fit receipt.")
    tables = defaultdict(list)
    original_events = event_index(row for row in eda.read_csv(baseline_tables / "peak_event_scores.csv")
                                  if row["gauge_id"] in gauges)
    for name, (comparator, candidate, median) in COMPARISONS.items():
        eda.require(len(events[name]) == len(original_events) and event_index(events[name]) == original_events,
                    f"Frozen complete events changed for {name}.")
        for table, values in build_tables(parts[name], coverage, events[name], baseline_spec).items():
            if table != "high_flow_coverage":
                tables[table].extend({"comparison": name, "reference_arm": median, **label_contrast(row, candidate, comparator)}
                                     for row in only_population_b(values))
    verify_a_comparator(tables["design_summary"], eda.read_csv(baseline_tables / "design_summary.csv"))
    support = index_unique((row for row in eda.read_csv(outputs / "tables" / FIT_TABLES / "fold_support.csv")
                            if row["role"] == "train"), ("design", "fold"))
    tables.update(
        high_flow_coverage=coverage, raw_negative_diagnostics=negatives,
        raw_negative_summary=list(only_population_b(summarize_negatives(negatives))),
        semi_arid_diagnostics=[
            {"B_semi_arid_training_gauges": int(support[row["design"], row["fold"]]["B_semi_arid_gauges_with_available_labels"]),
             **row}
            for row in tables["basin_fold_scores"] if row["gauge_id"] in fit["semi_arid_gauge_ids"]
        ],
    )
    fields = ("comparison", "flow", "scored_basins", "scored_days", "complete_events_scored",
              "comparator_MAE_mean", "candidate_MAE_mean", "delta_MAE_mean")
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)),
        "population_gauges": len(gauges), "scorable_cases": dict(cases),
        "primary_spatial_scores": [{k: row[k] for k in fields} for row in tables["design_summary"]
                                   if (row["design"], row["quality"]) == ("spatial", "primary")],
        "zero_semi_arid_training_folds": fit["zero_semi_arid_training_folds"],
        "runtime": {"total_seconds": round(perf_counter() - start, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    * (1 if sys.platform == "darwin" else 1024)},
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "fixed_baseline_scoring_cases_reused": True},
    }
    save_bundle(out, tables, report)
    return preview(report)


def main():
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
