"""Score the matched, verified Stage 05 XGBoost predictions with Task 04.6 rules."""

import argparse
import csv
import gzip
import io
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from itertools import groupby
from math import fsum, isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import PREDICTION_COLUMNS as RIDGE_COLUMNS
from colab_stage_04_baseline_score import (
    SCORE_TABLES as BASELINE_TABLES, SCORED_CASE_COLUMNS, build_tables, reconcile_support, verified_fit,
)
from colab_stage_04_eda import PROJECT_CONFIG, csv_payload, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, event_index, label_contrast, row_key
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_04_sensitivity_freeze import SENSITIVITY_CONFIG, verify_score_and_figures
from colab_stage_05_xgboost_fit import COLS as XGBOOST_COLUMNS, FREEZE_SHA, load_frozen
from colab_stage_05_xgboost_freeze import checked_file
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import baseline_uncertainty as uncertainty
from src.evaluation import development_scoring as rules
from src.evaluation.baseline_splits import index_unique
from src.models.development_baselines import role_keys
from stage_05_xgboost_fit_audit import FOLD_SET_SHA, MANIFEST, VERSION

SCORE_TABLES = "stage_05_xgboost_scores_v1"
ARMS = ("B1", "B2", "E1", "E2")
COMPARISONS = (("E2", "E1"), ("E1", "B1"), ("E2", "B2"), ("E1", "reference"), ("E2", "reference"))
CASE_COLUMNS = (*SCORED_CASE_COLUMNS, "E1_mm_day", "E2_mm_day", "E1_raw_mm_day", "E2_raw_mm_day")


def verified_xgboost(root, outputs, expected_sha256, outer, freeze):
    directory = outputs / "tables" / MANIFEST
    path = directory / "report.json"
    checked_file(root, str(path.relative_to(root)), expected_sha256)
    report = json.loads(path.read_bytes())
    eda.require(report["status"] == "passed" and report["version"] == VERSION and report["freeze_sha256"] == FREEZE_SHA
                and report["fold_receipt_set_sha256"] == FOLD_SET_SHA
                and not any(report["scope"].values()) and report["fit_totals"]["fit_attempts"] == freeze["scheduled_fits"]["total"]
                and report["folds"].keys() == {fold for _, fold in outer}, "Unexpected XGBoost fit manifest or scope.")
    for name, info in report["tables"].items():
        checked_file(root, str((directory / name).relative_to(root)), info["sha256"])
    for relative, digest in report["fit_runner_provenance"].items():
        checked_file(root, relative, digest)
    for design, fold in outer:
        info = report["folds"][fold]
        eda.require(info["design"] == design, f"Unexpected design in XGBoost fit manifest for {fold}.")
        checked_file(root, info["receipt_file"], info["receipt_sha256"])
        checked_file(root, info["prediction_file"], info["prediction_sha256"])
    return report


def prediction_rows(root, fit, outer):
    for _, fold in outer:
        with ExitStack() as stack:
            path = root / fit["folds"][fold]["prediction_file"]
            yield from read_gzip_csv(stack, path, XGBOOST_COLUMNS)


def join_predictions(xgboost, ridge, scored, floor):
    """Align the two full prediction streams to the pinned Stage 04 scored subset."""
    original = iter(scored)
    observed = next(original, None)
    for current, fixed in zip(xgboost, ridge, strict=True):
        key = row_key(fixed)
        issue = fixed["issue_date_label"]
        eda.require(row_key(current) == key and current["issue_date_label"] == issue,
                    f"XGBoost and Ridge prediction keys or issue dates differ at {key}.")
        median = float(fixed["regional_reference_mm_day"])
        eda.require(isfinite(median) and median >= 0, f"Invalid regional median at {key}.")
        raw, predictions = {}, {"reference": median}
        for arm, row in zip(ARMS, (fixed, fixed, current, current), strict=True):
            raw[arm] = float(row[f"{arm}_raw_mm_day"])
            predictions[arm] = float(row[f"{arm}_mm_day"])
            eda.require(isfinite(raw[arm]) and predictions[arm] == max(floor, raw[arm]),
                        f"Nonfinite raw prediction or invalid clipping for {arm} at {key}.")
        if observed is None or row_key(observed) != key:
            yield key, raw, predictions, None
            continue
        eda.require(observed["issue_date_label"] == issue and
                    all(float(observed[field]) == float(fixed[field]) for field in RIDGE_COLUMNS[5:]),
                    f"Frozen scored cases do not match the original fit values at {key}.")
        yield key, raw, predictions, observed
        observed = next(original, None)
    eda.require(observed is None, "A verified observation has no matched XGBoost prediction.")


def negative_stats(count, magnitudes):
    total = fsum(magnitudes)
    return {"cases": count, "raw_negative_count": len(magnitudes),
            "raw_negative_fraction": len(magnitudes) / count if count else None,
            "raw_negative_magnitude_sum_mm_day": total,
            "raw_negative_magnitude_mean_mm_day": total / len(magnitudes) if magnitudes else None,
            "raw_negative_magnitude_max_mm_day": max(magnitudes, default=0.0)}


def score_rows(rows, roles, fixed_coverage, writer):
    parts, events = defaultdict(list), defaultdict(list)
    coverage_rows, negatives, seen = [], [], set()
    for key, block in groupby(rows, key=lambda row: row[0][:3]):
        eda.require(key in roles and key not in seen, f"Unexpected or repeated Stage 05 basin-fold: {key}.")
        seen.add(key)
        role = roles[key]
        observations, predictions = {}, {}
        counts = Counter({"predictor": 0, "primary": 0, "A_only": 0})
        magnitudes = defaultdict(list)
        for expected, (key_date, raw, predicted, observed) in zip(role_keys([role]), block, strict=True):
            eda.require(key_date[-2:] == expected, f"Unexpected target key at {key_date}.")
            counts["predictor"] += 1
            for arm, value in raw.items():
                if value < 0:
                    magnitudes["predictor", arm].append(-value)
            if observed is None:
                continue
            day = date.fromisoformat(key_date[-1])
            depth, quality = float(observed["observed_mm_day"]), observed["discharge_qc"]
            eda.require(day not in observations and isfinite(depth) and depth >= 0 and quality in ("A", "A:e"),
                        f"Invalid fixed observation for {key_date}.")
            observations[day] = rules.Observation(depth, quality)
            predictions[day] = predicted
            qualities = ("primary", "A_only") if quality == "A" else ("primary",)
            for mask in qualities:
                counts[mask] += 1
                for arm, value in raw.items():
                    if value < 0:
                        magnitudes[mask, arm].append(-value)
            threshold = fixed_coverage[key]["observed_Q95_mm_day"]
            eda.require(str(bool(threshold) and depth > float(threshold)) == observed["above_Q95"],
                        f"Frozen high-flow indicator changed at {key_date}.")
            writer.writerow([*(observed[field] for field in SCORED_CASE_COLUMNS), predicted["E1"], predicted["E2"],
                             raw["E1"], raw["E2"]])
        coverage = rules.scoring_support(observations)
        reconcile_support(coverage, fixed_coverage[key], key)
        meta = {name: role[name] for name in (*FOLD_GAUGE_FIELDS, "group_id", "stratum")}
        meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
        coverage_rows.append({**meta, "target_first": role["target_first"], "target_last": role["target_last"],
                              "predictor_keys": counts["predictor"], **coverage})
        window = tuple(date.fromisoformat(role[name]) for name in ("target_first", "target_last"))
        for candidate, comparator in COMPARISONS:
            triple = {day: (values["reference"], values[comparator], values[candidate]) for day, values in predictions.items()}
            slices, peaks = results.score_basin_fold(meta, window, observations, triple, coverage)
            parts[candidate, comparator].extend(slices)
            events[candidate, comparator].extend(peaks)
        for mask, count in counts.items():
            for arm in ARMS:
                negatives.append({**meta, "quality": mask, "arm": arm, **negative_stats(count, magnitudes[mask, arm])})
    eda.require(seen == roles.keys() == fixed_coverage.keys(), "A frozen basin-fold was omitted.")
    return parts, events, coverage_rows, negatives


def summarize_negatives(rows):
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row[field] for field in ("design", "quality", "arm"))
        groups[(*key, "A")].append(row)
        if row["population_B_scoring_member"]:
            groups[(*key, "B_subset")].append(row)
    output = []
    for (design, quality, arm, population), items in sorted(groups.items()):
        cases = sum(row["cases"] for row in items)
        count = sum(row["raw_negative_count"] for row in items)
        total = fsum(row["raw_negative_magnitude_sum_mm_day"] for row in items)
        output.append({"design": design, "quality": quality, "arm": arm, "population": population,
                       "cases": cases, "raw_negative_count": count, "raw_negative_fraction": count / cases if cases else None,
                       "raw_negative_magnitude_sum_mm_day": total,
                       "raw_negative_magnitude_mean_mm_day": total / count if count else None,
                       "raw_negative_magnitude_max_mm_day": max(row["raw_negative_magnitude_max_mm_day"] for row in items)})
    return output


def comparison_tables(parts, events, coverage, baseline_dir, spec):
    fixed_events = event_index(eda.read_csv(baseline_dir / "peak_event_scores.csv"))
    out = defaultdict(list)
    for candidate, comparator in COMPARISONS:
        key = candidate, comparator
        eda.require(len(events[key]) == len(fixed_events) and event_index(events[key]) == fixed_events,
                    f"Frozen event windows changed for {candidate} versus {comparator}.")
        for name, rows in build_tables(parts[key], coverage, events[key], spec).items():
            if name != "high_flow_coverage":
                out[name].extend({field.replace("ridge_pair_", "paired_", 1) if field.startswith("ridge_pair_") else field: value
                                  for field, value in label_contrast(row, candidate, comparator).items()} for row in rows)
    keys = "design", "quality", "flow", "population"
    fixed = index_unique(eda.read_csv(baseline_dir / "design_summary.csv"), keys)
    for row in out["design_summary"]:
        base = fixed[row_key(row, keys)]
        eda.require(all(row[field] == int(base[field]) for field in ("scored_basins", "scored_days", "complete_events_scored")),
                    "Matched overall or high-flow evaluation support changed.")
        pairs = [("reference_MAE_mean", "reference_MAE_mean")]
        if row["comparator"] in ("B1", "B2", "reference"):
            pairs.append(("comparator_MAE_mean", f"{row['comparator']}_MAE_mean"))
        for current, previous in pairs:
            value, expected = row[current], base[previous]
            eda.require(value is None if expected == "" else value is not None and isclose(value, float(expected), abs_tol=1e-12),
                        f"The frozen {previous} changed in the matched score summary.")
    return out


def preview(report, receipt):
    fields = ("status", "report_file", "scorable_cases", "primary_scores", "interval_rows", "runtime_seconds", "scope")
    return {**{field: report[field] for field in fields}, "report_sha256": file_digest(receipt)}


def primary_scores(rows):
    summary = {}
    for row in rows:
        if (row["population"], row["quality"]) != ("A", "primary"):
            continue
        key = row["design"], row["flow"]
        shared = {field: row[field] for field in ("design", "flow", "scored_basins", "scored_days", "complete_events_scored")}
        result = summary.setdefault(key, shared)
        for role in ("candidate", "comparator"):
            name = f"{row[role]}_MAE_mm_day"
            value = row[f"{role}_MAE_mean"]
            eda.require(result.setdefault(name, value) == value, f"Inconsistent equal-basin MAE for {name} on {key}.")
    return list(summary.values())


def model_summary(pooled, fields):
    """Summarize each model on the basins where its own metric is defined."""
    columns = {("E2", "E1"): {"candidate": "E2", "comparator": "E1", "reference": "reference"},
               ("E1", "B1"): {"comparator": "B1"}, ("E2", "B2"): {"comparator": "B2"}}
    groups = defaultdict(list)
    for row in pooled:
        ratings = columns.get((row["candidate"], row["comparator"]), {})
        labels = tuple(row[field] for field in fields)
        for prefix, arm in ratings.items():
            scores = {name: row[f"{prefix}_{name}"] for name in results.METRICS}
            groups[(*labels, "A", arm)].append(scores)
            if row["population_B_scoring_member"]:
                groups[(*labels, "B_subset", arm)].append(scores)
    output = []
    for labels, basins in sorted(groups.items()):
        summary = dict(zip((*fields, "population", "arm"), labels, strict=True))
        summary["basins"] = len(basins)
        for metric in results.METRICS:
            defined = [row[metric] for row in basins if row[metric] is not None]
            summary[f"{metric}_basins"] = len(defined)
            summary[f"{metric}_equal_basin_mean"] = fsum(defined) / len(defined) if defined else None
            if metric in ("NSE", "KGE2009"):
                summary[f"{metric}_negative_basins"] = sum(value < 0 for value in defined)
        output.append(summary)
    return output


def run(root, project, fit_manifest_sha256):
    started = perf_counter()
    outputs = root / project["paths"]["outputs"]
    _, _, freeze, spec, _, outer, _, _, _ = load_frozen(root, project)
    fit = verified_xgboost(root, outputs, fit_manifest_sha256, outer, freeze)
    baseline, ridge_path, _ = verified_fit(root, outputs)
    integrity_path = "outputs/tables/stage_04_8_integrity_v1.json"
    checked_file(root, integrity_path, freeze["evidence_pins"][integrity_path])
    integrity = json.loads((root / integrity_path).read_bytes())
    checked_file(root, SENSITIVITY_CONFIG, integrity["sha256"][SENSITIVITY_CONFIG])
    stage04 = json.loads((root / SENSITIVITY_CONFIG).read_bytes())
    reference = verify_score_and_figures(root, outputs, stage04, baseline)
    eda.require(fit["fit_totals"]["prediction_rows"] == baseline["prediction_keys"] == reference["verified_prediction_keys"],
                "The frozen XGBoost and Stage 04 prediction populations differ.")
    destination = outputs / "tables" / SCORE_TABLES
    receipt = destination / "report.json"
    scored_path = outputs / "predictions" / SCORE_TABLES / "scored_cases.csv.gz"
    provenance = {str(path.relative_to(root)): file_digest(path) for path in
                  (Path(__file__).resolve(), Path(results.__file__), Path(uncertainty.__file__), Path(rules.__file__))}
    if receipt.exists():
        score = json.loads(receipt.read_bytes())
        eda.require(score["status"] == "passed" and score["fit_manifest_sha256"] == fit_manifest_sha256
                    and score["provenance"] == provenance and score["scored_case_sha256"] == file_digest(scored_path),
                    "Existing Stage 05 score receipt differs from the active evaluation inputs.")
        for name, info in score["tables"].items():
            checked_file(root, str((destination / name).relative_to(root)), info["sha256"])
        return preview(score, receipt)

    baseline_dir = outputs / "tables" / BASELINE_TABLES
    fixed_coverage = index_unique(eda.read_csv(baseline_dir / "high_flow_coverage.csv"), FOLD_GAUGE_FIELDS)
    validation_roles = index_unique((row for roles in outer.values() for row in roles["validation"]), FOLD_GAUGE_FIELDS)
    with TemporaryDirectory(prefix="hydroshift_xgb_score_") as temporary, ExitStack() as stack:
        ridge = read_gzip_csv(stack, ridge_path, RIDGE_COLUMNS)
        fixed = read_gzip_csv(stack, root / reference["scored_case_file"], SCORED_CASE_COLUMNS)
        staged = Path(temporary) / scored_path.name
        with staged.open("wb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as zipped, (
            io.TextIOWrapper(zipped, encoding="utf-8", newline="")
        ) as text:
            writer = csv.writer(text, lineterminator="\n")
            writer.writerow(CASE_COLUMNS)
            joined = join_predictions(prediction_rows(root, fit, outer), ridge, fixed, spec["training"]["prediction_floor_mm_day"])
            parts, events, coverage, negatives = score_rows(joined, validation_roles, fixed_coverage, writer)
        eda.require(csv_payload(coverage) == (baseline_dir / "high_flow_coverage.csv").read_bytes(),
                    "Stage 05 coverage bytes differ from the frozen Stage 04 thresholds and support.")
        scorable = Counter()
        for row in coverage:
            scorable[row["design"]] += row["reference_days"]
        eda.require(dict(scorable) == reference["scorable_cases"] and
                    sum(row["predictor_keys"] for row in coverage) == fit["fit_totals"]["prediction_rows"],
                    "Matched prediction or observed case totals differ from the pinned results.")
        negative_counts = Counter()
        for row in negatives:
            if row["quality"] == "predictor":
                negative_counts[row["fold"], row["arm"]] += row["raw_negative_count"]
        for fold, info in fit["folds"].items():
            known = json.loads((root / info["receipt_file"]).read_bytes())["predictions"]["raw_negative"]
            eda.require(all(negative_counts[fold, arm] == known[arm]["count"] for arm in ("E1", "E2")),
                        f"Raw negative counts differ from the fit receipt for {fold}.")
        tables = comparison_tables(parts, events, coverage, baseline_dir, spec)
        tables.update(high_flow_coverage=coverage, raw_negative_diagnostics=negatives,
                      raw_negative_summary=summarize_negatives(negatives))
        fields = "design", "quality", "flow"
        tables["model_summary"] = model_summary(tables["basin_pooled_scores"], fields)
        tables["model_hydroclimatic_summary"] = model_summary(tables["basin_pooled_scores"], (*fields, "stratum"))
        scored_digest = file_digest(staged)
        if scored_path.exists():
            eda.require(scored_digest == file_digest(scored_path), "An existing matched score file differs.")
        else:
            write_atomic(scored_path, staged.read_bytes())
        checked_file(root, str(scored_path.relative_to(root)), scored_digest)

    report = {"task": "05.6", "stage": "score", "status": "passed", "report_file": str(receipt.relative_to(root)),
              "fit_manifest_sha256": fit_manifest_sha256, "baseline_score_sha256": stage04["baseline_score_sha256"],
              "verified_prediction_keys": fit["fit_totals"]["prediction_rows"], "scorable_cases": dict(scorable),
              "primary_scores": primary_scores(tables["design_summary"]),
              "interval_rows": len(tables["paired_uncertainty"]), "provenance": provenance,
              "scored_case_file": str(scored_path.relative_to(root)), "scored_case_sha256": scored_digest,
              "runtime_seconds": round(perf_counter() - started, 3),
              "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
              "scope": {"model_fits": 0, "protected_outcome_files_opened": 0, "external_data_downloads": 0}}
    save_bundle(destination, tables, report)
    return preview(report, receipt)


if __name__ == "__main__":
    for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[variable] = "1"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    parser.add_argument("--fit-manifest-sha256", required=True)
    args = parser.parse_args()
    import yaml

    root = args.project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project, args.fit_manifest_sha256), indent=2))
