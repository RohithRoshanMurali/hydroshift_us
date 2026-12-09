"""Compare the S5 label-quality refits on both frozen evaluation masks."""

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
from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, event_index, label_contrast, row_key, summarize_negatives
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_04_s4_score import join_predictions
from colab_stage_04_s5_fit import TABLES as FIT_TABLES
from colab_stage_04_sensitivity_freeze import verify_score_and_figures
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules
from src.evaluation.baseline_splits import index_unique
from src.models.development_baselines import role_keys

S5_FIT_SHA = "a3dfe03693b5eda64721774c71310dfd136c4eadb5591a2296eb75b7be86659d"
TABLES = "stage_04_s5_scores_v1"
PREDICTION_LABELS = {
    "A_Daymet": "baseline_Daymet", "A_PARDIG": "baseline_PARDIG",
    "B_Daymet": "A_only_Daymet", "B_PARDIG": "A_only_PARDIG",
}
COMPARISONS = {
    "training_quality_Daymet": ("baseline_Daymet", "A_only_Daymet"),
    "training_quality_PARDIG": ("baseline_PARDIG", "A_only_PARDIG"),
    "source_baseline_training": ("baseline_Daymet", "baseline_PARDIG"),
    "source_A_only_training": ("A_only_Daymet", "A_only_PARDIG"),
}


def verify_fit_receipt(root, outputs, baseline, baseline_spec, contrast):
    folder = outputs / "tables" / FIT_TABLES
    path = folder / "report.json"
    eda.require(file_digest(path) == S5_FIT_SHA, "The verified S5 fit receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require((report["status"], report["experiment"], report["stage"], report["fit_population"]) == ("passed", "S5", "fit", "A")
                and report["sensitivity_freeze_sha256"] == SENSITIVITY_FREEZE_SHA
                and report["baseline_fit_sha256"] == FIT_SHA
                and report["baseline_prediction_sha256"] == baseline["prediction_sha256"]
                and report["training_quality"] == contrast["alternative_training_quality"]
                and report["reference_training_quality"] == contrast["reference_training_quality"]
                and report["mask"] == contrast["mask"]
                and report["precipitation_columns"] == {arm: baseline_spec["arms"][arm] for arm in ("B1", "B2")}
                and report["prediction_keys"] == baseline["prediction_keys"]
                and all(value == 0 for value in report["scope"].values()), "Unexpected S5 fitting scope or inputs.")
    for name, digest in report["provenance"].items():
        eda.require(file_digest(root / name) == digest, f"S5 fit implementation changed: {name}.")
    for name, info in report["tables"].items():
        eda.require(file_digest(folder / name) == info["sha256"], f"S5 fit table changed: {name}.")
    predictions = root / report["prediction_file"]
    eda.require(file_digest(predictions) == report["prediction_sha256"], "The fixed S5 prediction file changed.")
    return report, predictions


def score_keys(joined, roles, fixed_coverage):
    parts, events = defaultdict(list), defaultdict(list)
    coverage_rows, negatives = [], []
    seen = set()
    for key, rows in groupby(joined, key=lambda row: row[0][:3]):
        eda.require(key in roles and key in fixed_coverage and key not in seen, f"Unexpected S5 basin-fold: {key}.")
        seen.add(key)
        role = roles[key]
        observations, predictions, old_high = {}, {}, {}
        raw_negatives, scored_negatives = Counter(), Counter()
        for (_, target), (prediction_key, raw, values, scored) in zip(role_keys([role]), rows, strict=True):
            eda.require(prediction_key[-1] == target and values["A_median"] == values["B_median"],
                        f"S5 target or frozen median changed: {prediction_key}.")
            raw_negatives.update(PREDICTION_LABELS[label] for label, value in raw.items() if value < 0)
            if scored is None:
                continue
            day = date.fromisoformat(target)
            depth, quality = float(scored["observed_mm_day"]), scored["discharge_qc"]
            eda.require(isfinite(depth) and depth >= 0 and quality in ("A", "A:e"), f"Invalid observation: {key} {target}.")
            observations[day] = rules.Observation(depth, quality)
            predictions[day] = {"median": values["A_median"], **{new: values[old] for old, new in PREDICTION_LABELS.items()}}
            old_high[day] = scored["above_Q95"]
            scored_negatives.update(PREDICTION_LABELS[label] for label, value in raw.items() if value < 0)
        coverage = rules.scoring_support(observations)
        reconcile_support(coverage, fixed_coverage[key], key)
        count = int(role["predictor_keys"])
        threshold = coverage["observed_Q95_mm_day"]
        eda.require(count == int(fixed_coverage[key]["predictor_keys"])
                    and all(str(threshold is not None and obs.depth > threshold) == old_high[day]
                            for day, obs in observations.items()), f"S5 predictor or high-flow coverage changed: {key}.")
        meta = {field: role[field] for field in (*FOLD_GAUGE_FIELDS, "group_id", "stratum")}
        meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
        first, last = (role[f] for f in ("target_first", "target_last"))
        window = (date.fromisoformat(first), date.fromisoformat(last))
        coverage_rows.append({**meta, "target_first": first, "target_last": last, "predictor_keys": count, **coverage})
        for name, (comparator, candidate) in COMPARISONS.items():
            triples = {day: (r["median"], r[comparator], r[candidate]) for day, r in predictions.items()}
            slices, peaks = results.score_basin_fold(meta, window, observations, triples, coverage)
            parts[name].extend(slices)
            events[name].extend(peaks)
        for label in PREDICTION_LABELS.values():
            negatives.append({
                **meta, "arm": label, "predictor_keys": count, "scored_cases": len(observations),
                "predictor_raw_negatives": raw_negatives[label], "scored_raw_negatives": scored_negatives[label],
            })
    eda.require(seen == roles.keys() == fixed_coverage.keys(), "A frozen S5 basin-fold is missing.")
    return parts, events, coverage_rows, negatives


def quality_inventory(coverage):
    counts = defaultdict(Counter)
    for row in coverage:
        populations = ("A", "B_subset") if row["population_B_scoring_member"] else ("A",)
        for population in populations:
            counts[row["design"], population].update({
                "predictor_keys": row["predictor_keys"],
                "observed_A_days": row["A_only_days"],
                "observed_A_estimated_days": row["reference_days"] - row["A_only_days"],
                "days_without_usable_observations": row["predictor_keys"] - row["reference_days"],
                "primary_Q95_days": row["primary_high_flow_days"] or 0,
                "A_only_Q95_days": row["A_only_high_flow_days"] or 0,
                "primary_high_flow_basin_folds_supported": int(row["primary_high_flow_support"] == "supported"),
                "A_only_high_flow_basin_folds_supported": int(row["A_only_high_flow_support"] == "supported"),
            })
    return [{"design": design, "population": population, **count} for (design, population), count in sorted(counts.items())]


def compare_evaluation_masks(summary, prior):
    """Contrast two evaluation masks descriptively while keeping model weights fixed."""
    fields = ("design", "population", "flow")
    old = index_unique(prior, (*fields, "quality"))
    for configuration in ("source_baseline_training", "source_A_only_training"):
        rows = index_unique((r for r in summary if r["comparison"] == configuration), (*fields, "quality"))
        eda.require(rows.keys() == old.keys(), "S5 evaluation strata differ from the frozen baseline.")
        for key, primary in rows.items():
            if key[-1] != "primary":
                continue
            a = rows[(*key[:-1], "A_only")]
            if configuration == "source_baseline_training":
                for quality, row in (("primary", primary), ("A_only", a)):
                    reference = old[(*key[:-1], quality)]
                    eda.require(all(row[k] == int(reference[k]) for k in ("scored_basins", "scored_days", "complete_events_scored")),
                                f"S5 baseline scoring support changed at {key}.")
                    for name, arm in (("reference", "reference"), ("comparator", "B1"), ("candidate", "B2")):
                        value, expected = row[f"{name}_MAE_mean"], reference[f"{arm}_MAE_mean"]
                        eda.require(value is None if not expected else
                                    value is not None and isclose(value, float(expected), rel_tol=0, abs_tol=1e-12),
                                    f"S5 fixed baseline MAE changed at {key} {arm}.")
            for name, arm in (("reference", "regional_median"), ("comparator", "Daymet"), ("candidate", "PARDIG-LR")):
                p, q = primary[f"{name}_MAE_mean"], a[f"{name}_MAE_mean"]
                yield {
                    **dict(zip(fields, key[:-1], strict=True)), "training_configuration": configuration, "arm": arm,
                    "primary_basins": primary["scored_basins"], "A_only_basins": a["scored_basins"],
                    "primary_scored_days": primary["scored_days"], "A_only_scored_days": a["scored_days"],
                    "primary_complete_events_scored": primary["complete_events_scored"],
                    "A_only_complete_events_scored": a["complete_events_scored"],
                    "primary_MAE": p, "A_only_MAE": q,
                    "A_only_minus_primary_MAE": q - p if p is not None and q is not None else None,
                }


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "scorable_cases", "primary_spatial_quality_inventory",
                                        "primary_spatial_scores", "runtime", "scope")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    baseline_spec, _, pins, all_roles, _, _ = frozen_inputs(root, project)
    spec, _ = verified_sensitivity_freeze(root, project, pins)
    baseline, fixed, _ = verified_fit(root, outputs)
    fit, new = verify_fit_receipt(root, outputs, baseline, baseline_spec, spec["S5"])
    score = verify_score_and_figures(root, outputs, spec, baseline)
    baseline_tables = outputs / "tables" / SCORE_TABLES
    out = outputs / "tables" / TABLES
    path = out / "report.json"
    signature = {
        "task": "04.7", "experiment": "S5", "stage": "score", "s5_fit_sha256": S5_FIT_SHA,
        "s5_prediction_sha256": fit["prediction_sha256"], "baseline_score_sha256": spec["baseline_score_sha256"],
        "baseline_scored_case_sha256": score["scored_case_sha256"],
        "provenance": {f"notebooks/{name}": file_digest(root / "notebooks" / name) for name in (
            "colab_stage_04_s5_score.py", "colab_stage_04_s1_score.py",
            "colab_stage_04_s2_score.py", "colab_stage_04_s4_score.py",
        )},
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items()),
                    "Existing S5 score receipt differs from the verified inputs.")
        for name, info in report["tables"].items():
            eda.require(file_digest(out / name) == info["sha256"], f"S5 score table changed: {name}.")
        return preview(report)

    roles = index_unique((row for row in all_roles if row["role"] == "validation"), FOLD_GAUGE_FIELDS)
    gauges = {row["gauge_id"] for row in roles.values()}
    audit = index_unique(eda.read_csv(baseline_tables / "high_flow_coverage.csv"), FOLD_GAUGE_FIELDS)
    with ExitStack() as stack:
        a = read_gzip_csv(stack, fixed, PREDICTION_COLUMNS)
        b = read_gzip_csv(stack, new, PREDICTION_COLUMNS)
        observed = read_gzip_csv(stack, root / score["scored_case_file"], SCORED_CASE_COLUMNS)
        joined = join_predictions(b, a, observed, gauges, baseline_spec["training"]["prediction_floor_mm_day"])
        parts, events, coverage, negatives = score_keys(joined, roles, audit)
    cases = Counter()
    for row in coverage:
        cases[row["design"]] += row["reference_days"]
    eda.require(dict(cases) == score["scorable_cases"] and sum(row["predictor_keys"] for row in coverage) == fit["prediction_keys"],
                "S5 scored or predictor case totals differ from the frozen receipts.")
    for receipt, prefix in ((baseline, "baseline"), (fit, "A_only")):
        for name, arm in (("Daymet", "B1"), ("PARDIG", "B2")):
            label = f"{prefix}_{name}"
            eda.require(sum(row["predictor_raw_negatives"] for row in negatives if row["arm"] == label)
                        == receipt["raw_negative_counts"][arm], "S5 raw-negative counts differ from the fit receipt.")
    tables = defaultdict(list)
    original_events = event_index(eda.read_csv(baseline_tables / "peak_event_scores.csv"))
    for name, (comparator, candidate) in COMPARISONS.items():
        eda.require(len(events[name]) == len(original_events) and event_index(events[name]) == original_events,
                    f"Frozen complete events changed for {name}.")
        for table, values in build_tables(parts[name], coverage, events[name], baseline_spec).items():
            if table != "high_flow_coverage":
                tables[table].extend({"comparison": name, **label_contrast(row, candidate, comparator)} for row in values)
    inventory = quality_inventory(coverage)
    tables.update(
        high_flow_coverage=coverage, raw_negative_diagnostics=negatives,
        raw_negative_summary=summarize_negatives(negatives), quality_inventory=inventory,
        evaluation_quality_sensitivity=list(compare_evaluation_masks(tables["design_summary"],
                                             eda.read_csv(baseline_tables / "design_summary.csv"))),
    )
    fields = ("comparison", "quality", "flow", "scored_basins", "scored_days", "complete_events_scored",
              "comparator_MAE_mean", "candidate_MAE_mean", "delta_MAE_mean")
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)), "scorable_cases": dict(cases),
        "primary_spatial_quality_inventory": next(row for row in inventory if (row["design"], row["population"]) == ("spatial", "A")),
        "primary_spatial_scores": [{k: row[k] for k in fields} for row in tables["design_summary"]
                                   if (row["design"], row["population"]) == ("spatial", "A")
                                   and row["comparison"] != "source_baseline_training"],
        "runtime": {"total_seconds": round(perf_counter() - start, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    * (1 if sys.platform == "darwin" else 1024)},
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "fixed_baseline_scoring_cases_reused": True, "Q95_recomputed_for_A_only_evaluation": False},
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
