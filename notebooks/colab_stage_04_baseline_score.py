"""Score and audit the fixed Task 04.6 predictor-only holdout file."""

import argparse
import csv
import gzip
import io
import json
import os
import sys
from datetime import date
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import FIT_TABLES, FREEZE_SHA, frozen_inputs, group_roles, verify_saved_predictions
from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import baseline_uncertainty as uncertainty
from src.evaluation import development_scoring as rules

FIT_SHA = "b8261a044fa5b0e247e604b19a7121ff3f4f864fe01b17db9d975d6f68c14bc8"
SCORE_TABLES = "stage_04_baseline_scores_v1"
SCORED_CASE_COLUMNS = (
    "design", "fold", "gauge_id", "issue_date_label", "target_date_label", "observed_mm_day",
    "discharge_qc", "above_Q95", "regional_reference_mm_day", "B1_mm_day", "B2_mm_day",
    "B1_raw_mm_day", "B2_raw_mm_day",
)


def verified_fit(root, outputs):
    folder = outputs / "tables" / FIT_TABLES
    path = folder / "report.json"
    eda.require(file_digest(path) == FIT_SHA, "The verified Task 04.6 fit receipt changed.")
    receipt = json.loads(path.read_bytes())
    eda.require(receipt["status"] == "passed" and receipt["stage"] == "fit"
                and receipt["freeze_sha256"] == FREEZE_SHA and all(v == 0 for v in receipt["scope"].values()),
                "The prediction receipt is outside the verified fit or scoring isolation failed.")
    for relative, digest in receipt["provenance"].items():
        eda.require(file_digest(root / relative) == digest, f"Verified fitting code changed: {relative}.")
    for name, detail in receipt["tables"].items():
        eda.require(file_digest(folder / name) == detail["sha256"], f"Verified fitting table changed: {name}.")
    predictions = root / receipt["prediction_file"]
    eda.require(file_digest(predictions) == receipt["prediction_sha256"], "Fixed held-out prediction bytes changed.")
    fold_reports = [{**r, "reference_mm_day": float(r["reference_mm_day"])}
                    for r in eda.read_csv(folder / "fit_folds.csv")]
    return receipt, predictions, fold_reports


def pinned_support(outputs, spec):
    folder, digest = spec["prior_receipts"]["04.5"]
    directory = outputs / "tables" / folder
    path = directory / "report.json"
    eda.require(file_digest(path) == digest, "Original high-flow support receipt changed.")
    meta = json.loads(path.read_bytes())
    table = directory / "scoring_support_by_gauge.csv"
    eda.require(file_digest(table) == meta["tables"][table.name]["sha256"],
                "The audited high-flow support table changed.")
    fields = ("design", "fold", "gauge_id")
    return {tuple(row[f] for f in fields): row for row in eda.read_csv(table)
            if row["population"] == "population_A"}


def load_observations(source, population):
    observations = {gauge: {} for gauge in population}
    for row in eda.read_csv(source):
        gauge = row["gauge_id"]
        if gauge not in observations:
            continue
        depth, quality = eda.flow_value(row[eda.FLOW], row["discharge_qc"], row["discharge_row_present"])
        if quality in ("A", "A:e"):
            label = date.fromisoformat(row["date_label"])
            eda.require(label not in observations[gauge], f"Duplicate scored observation: {gauge} {label}.")
            observations[gauge][label] = rules.Observation(depth, quality)
    return observations


def reconcile_support(coverage, expected, key):
    for field, value in coverage.items():
        prior = expected[field]
        eda.require(("" if value is None else str(value)) == prior,
                    f"Scored common-mask or event support changed for {key}: {field}.")


def score_predictions(predictions, roles, observations, prior, writer):
    coverage_rows, peak_rows, parts = [], [], []
    fields = ("design", "fold", "gauge_id")
    validation = {tuple(row[f] for f in fields): row for row in roles if row["role"] == "validation"}
    eda.require(validation.keys() == prior.keys(), "The fit and frozen scoring basin-folds differ.")
    seen = set()
    with gzip.open(predictions, "rt", encoding="utf-8", newline="") as stream:
        grouped = groupby(csv.DictReader(stream), key=lambda r: tuple(r[f] for f in fields))
        for key, rows in grouped:
            eda.require(key not in seen and key in validation, f"Unexpected prediction basin-fold: {key}.")
            seen.add(key)
            role = validation[key]
            dates, pairs, values = [], {}, {}
            observation_gauge = observations[role["gauge_id"]]
            for row in rows:
                label = date.fromisoformat(row["target_date_label"])
                if label not in observation_gauge:
                    continue
                eda.require(label not in pairs, f"Duplicate scored prediction: {key} {label}.")
                pairs[label] = observation_gauge[label]
                values[label] = tuple(float(row[f]) for f in ("regional_reference_mm_day", "B1_mm_day", "B2_mm_day"))
                dates.append((label, row["issue_date_label"], row["B1_raw_mm_day"], row["B2_raw_mm_day"]))
            coverage = rules.scoring_support(pairs)
            reconcile_support(coverage, prior[key], key)
            meta = {field: role[field] for field in (*fields, "group_id", "stratum")}
            meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
            window = (date.fromisoformat(role["target_first"]), date.fromisoformat(role["target_last"]))
            coverage_rows.append({**meta, "target_first": role["target_first"], "target_last": role["target_last"],
                                  "predictor_keys": int(role["predictor_keys"]), **coverage})
            slices, peaks = results.score_basin_fold(meta, window, pairs, values, coverage)
            parts.extend(slices)
            peak_rows.extend(peaks)
            threshold = coverage["observed_Q95_mm_day"]
            for label, issue, a_raw, b_raw in dates:
                o = pairs[label]
                high = threshold is not None and o.depth > threshold
                writer.writerow((*key, issue, label.isoformat(), o.depth, o.quality, high,
                                 *values[label], a_raw, b_raw))
    eda.require(seen == validation.keys(), "Prediction groups omitted a frozen validation basin-fold.")
    return parts, coverage_rows, peak_rows


def build_tables(parts, coverage, peaks, spec):
    fold_rows, pooled, windows = results.basin_tables(parts)
    fields = ("design", "quality", "flow")
    return {
        "basin_fold_scores": fold_rows,
        "basin_pooled_scores": pooled,
        "fold_summary": results.summary_rows(fold_rows, (*fields, "fold")),
        "window_summary": results.summary_rows(windows, (*fields, "fold")),
        "design_summary": results.summary_rows(pooled, fields),
        "hydroclimatic_summary": results.summary_rows(pooled, (*fields, "stratum")),
        "high_flow_coverage": coverage,
        "peak_event_scores": peaks,
        "paired_uncertainty": uncertainty.uncertainty_rows(parts, spec["scoring"]),
    }


def preview(report):
    return {k: report[k] for k in ("status", "report_file", "scorable_cases", "primary_scores", "scope")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    spec, source, pins, roles, _, statics = frozen_inputs(root, project)
    fit, predictions, fold_reports = verified_fit(root, outputs)
    eda.require(fit["input_pins"] == pins, "Fitting and scoring input pins differ.")
    destination = outputs / "tables" / SCORE_TABLES
    committed = outputs / "predictions" / SCORE_TABLES / "scored_cases.csv.gz"
    provenance = {str(path.relative_to(root)): file_digest(path) for path in
                  (Path(__file__).resolve(), Path(results.__file__).resolve(), Path(uncertainty.__file__).resolve())}
    report_path = destination / "report.json"
    if report_path.exists():
        report = json.loads(report_path.read_bytes())
        eda.require(report["status"] == "passed" and report["fit_sha256"] == FIT_SHA
                    and report["provenance"] == provenance and report["scored_case_sha256"] == file_digest(committed),
                    "Existing scorer receipt differs from this run.")
        for name, info in report["tables"].items():
            eda.require(file_digest(destination / name) == info["sha256"], f"Scoring artifact changed: {name}.")
        return preview(report)

    count = verify_saved_predictions(predictions, group_roles(roles), fold_reports, spec["training"]["prediction_floor_mm_day"])
    eda.require(count == fit["prediction_keys"], "The verified fit and scoring prediction counts differ.")
    prior = pinned_support(outputs, spec)
    observations = load_observations(source, statics)
    with TemporaryDirectory(prefix="hydroshift_scoring_") as directory:
        staged = Path(directory) / committed.name
        with staged.open("wb") as target, gzip.GzipFile(filename="", fileobj=target, mode="wb", mtime=0) as zipped, (
            io.TextIOWrapper(zipped, encoding="utf-8", newline="")
        ) as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(SCORED_CASE_COLUMNS)
            parts, coverage, peaks = score_predictions(predictions, roles, observations, prior, writer)
        tables = build_tables(parts, coverage, peaks, spec)
        digest = file_digest(staged)
        if committed.exists():
            eda.require(file_digest(committed) == digest, "An earlier scored case file differs from this scorer.")
        else:
            write_atomic(committed, staged.read_bytes())
        eda.require(file_digest(committed) == digest, "Scored cases failed their committed checksum.")
    scorable = {}
    for design in fit["outer_folds"]:
        scorable[design] = sum(r["reference_days"] for r in coverage if r["design"] == design)
    headline = [
        {field: row[field] for field in ("design", "flow", "scored_basins", "scored_days", "complete_events_scored",
                                      "reference_MAE_mean", "B1_MAE_mean", "B2_MAE_mean", "delta_MAE_mean")}
        for row in tables["design_summary"] if row["population"] == "A" and row["quality"] == "primary"
    ]
    report = {
        "task": "04.6", "stage": "score", "status": "passed",
        "report_file": str(report_path.relative_to(root)), "fit_sha256": FIT_SHA, "freeze_sha256": FREEZE_SHA,
        "prediction_sha256": fit["prediction_sha256"], "verified_prediction_keys": count,
        "scored_case_file": str(committed.relative_to(root)), "scored_case_sha256": digest,
        "scorable_cases": scorable, "primary_scores": headline, "provenance": provenance,
        "runtime_seconds": round(perf_counter() - start, 3),
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "thresholds_estimated_after_prediction_verification": True},
    }
    save_bundle(destination, tables, report)
    return preview(report)


def main():
    for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = "1"
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
