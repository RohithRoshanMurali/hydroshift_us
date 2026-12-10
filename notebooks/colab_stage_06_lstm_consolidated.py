"""Audit and score all 19 verified Stage 06 development folds without fitting models."""

import csv
import gzip
import io
import json
import os
import resource
import sys
from collections import Counter
from contextlib import ExitStack
from itertools import islice
from math import fsum, isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_score import SCORED_CASE_COLUMNS, verified_fit
from colab_stage_04_eda import PROJECT_CONFIG, csv_payload, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, event_index, row_key
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_05_xgboost_fit import load_frozen, read_json, write_json
from colab_stage_05_xgboost_score import (
    CASE_COLUMNS as STAGE05_CASE_COLUMNS, RIDGE_COLUMNS, join_predictions, prediction_rows,
    primary_scores, summarize_negatives,
)
from colab_stage_06_lstm_score import matched_rows, plot_curves, score_matched
from src.data import development_profile as eda
from src.evaluation import baseline_results, baseline_uncertainty, development_scoring
from src.evaluation.baseline_splits import index_unique
from stage_06_lstm_continuation import audit_all, schedule
from stage_06_lstm_startup import BASE_SCORE, FIT, FOLD, PREDICTION_FIELDS, SCORE, TABLES, VERSION, verify

CASE_COLUMNS = (*STAGE05_CASE_COLUMNS, "E3_mm_day", "E4_mm_day", "E3_raw_mm_day", "E4_raw_mm_day")
COMPARATOR_COLUMNS = {"E1": ("E2", "E1", "comparator"), "E2": ("E2", "E1", "candidate"),
                      "B1": ("E1", "B1", "comparator"), "B2": ("E2", "B2", "comparator"),
                      "reference": ("E2", "E1", "reference")}


def matched_cases(root, outer, audit, xgb_fit, ridge, baseline, stage05, floor, writer, counts):
    """Write and score only the original observed cases after all prediction roles match."""
    with ExitStack() as stack:
        fixed = read_gzip_csv(stack, root / baseline["scored_case_file"], SCORED_CASE_COLUMNS)
        previous = read_gzip_csv(stack, root / stage05["scored_case_file"], STAGE05_CASE_COLUMNS)
        paired = join_predictions(prediction_rows(root, xgb_fit, outer), ridge, fixed, floor)
        for key, roles in outer.items():
            fold = audit["folds"][key[1]]["prediction"]
            with ExitStack() as fold_stack:
                lstm = read_gzip_csv(fold_stack, root / fold["path"], PREDICTION_FIELDS)
                for case in matched_rows(lstm, islice(paired, fold["keys"]), roles["validation"], fold=key):
                    row, raw, predictions, observed = case
                    if observed is not None:
                        frozen = next(previous, None)
                        eda.require(frozen is not None and all(frozen[field] == observed[field] for field in SCORED_CASE_COLUMNS)
                                    and all(float(frozen[f"{arm}_mm_day"]) == predictions[arm]
                                            and float(frozen[f"{arm}_raw_mm_day"]) == raw[arm] for arm in ("E1", "E2")),
                                    f"Stage 04 and Stage 05 scored keys or values differ at {row}.")
                        writer.writerow([*(frozen[field] for field in STAGE05_CASE_COLUMNS),
                                         predictions["E3"], predictions["E4"], raw["E3"], raw["E4"]])
                        counts[key[0]] += 1
                    yield case
        eda.require(next(paired, None) is None and next(previous, None) is None,
                    "Stage 06 scoring did not consume all frozen predictions and observed cases.")


def verify_comparators(rows, baseline_rows, dimensions):
    fields = ("candidate", "comparator", *dimensions)
    expected = index_unique(baseline_rows, fields)
    for row in rows:
        candidate, comparator, source = COMPARATOR_COLUMNS.get(row["comparator"], COMPARATOR_COLUMNS["reference"])
        past = expected[candidate, comparator, *row_key(row, dimensions)]
        for name in ("basins", "scored_basins", "scored_groups", "scored_days", "complete_events_scored"):
            eda.require(row[name] == int(past[name]), f"Frozen {name} changed for {row_key(row, fields)}.")
        compared = [("reference_MAE_mean", "reference_MAE_mean")]
        if row["comparator"] in COMPARATOR_COLUMNS:
            compared.append(("comparator_MAE_mean", f"{source}_MAE_mean"))
        for field, prior in compared:
            actual, frozen = row[field], past[prior]
            eda.require(actual is None if frozen == "" else actual is not None and isclose(actual, float(frozen), abs_tol=1e-12),
                        f"Frozen comparator changed at {row_key(row, fields)}: {field}.")


def resource_tables(audit):
    rows = []
    for item in audit["folds"].values():
        bench = item["benchmarks"]
        rows.append({"design": item["design"], "fold": item["fold"], "fit_attempts": item["fit_attempts"],
                     "selected_epoch": item["selection"]["epoch"], "method": item["selection"]["method"],
                     "evaluated_inner_epochs": item["selection"].get("epochs_evaluated", 0),
                     "inner_MAE_mm_day": item["selection"].get("MAE_mm_day"),
                     "fit_report_sha256": item["fit_report_sha256"], "replay_sha256": item["replay_sha256"],
                     "checkpoint_receipts": item["checkpoint_receipts"], "predictor_keys": item["prediction"]["keys"],
                     "prediction_sha256": item["prediction"]["sha256"],
                     **{name: bench[name] for name in ("sequence_preparation_seconds", "training_seconds", "validation_seconds",
                         "prediction_seconds", "fit_process_wall_seconds", "training_batches", "training_batches_per_second",
                         "host_peak_RSS_bytes", "gpu_peak_allocated_bytes", "gpu_peak_reserved_bytes", "checkpoint_bytes",
                         "prediction_bytes", "previously_committed_epochs")}})
    sums = ("training_batches", "training_seconds", "validation_seconds", "prediction_seconds", "checkpoint_bytes", "prediction_bytes")
    peaks = ("host_peak_RSS_bytes", "gpu_peak_allocated_bytes", "gpu_peak_reserved_bytes")
    totals = {**{field: sum(row[field] for row in rows) for field in sums},
              **{field: max(row[field] for row in rows) for field in peaks}}
    totals["training_batches_per_second"] = totals["training_batches"] / totals["training_seconds"]
    return rows, totals


def run(root, project):
    started = perf_counter()
    outputs = root / project["paths"]["outputs"]
    destination = root / TABLES / "consolidated"
    receipt = destination / "report.json"
    startup = verify(root)
    eda.require(startup == read_json(root / TABLES / "startup.json"), "The Stage 06 startup receipt changed.")
    _, _, _, spec, _, outer, _, _, _ = load_frozen(root, project)
    planned = schedule(root)
    eda.require(planned.keys() == outer.keys(), "Continuation and frozen scoring folds differ.")
    audit = audit_all(root, outputs, planned)
    audit_path = destination / "fit_audit.json"
    if audit_path.exists():
        eda.require(read_json(audit_path) == audit, "The saved continuation audit differs.")
    else:
        write_json(audit_path, audit)
    baseline = read_json(root / BASE_SCORE / "report.json")
    stage05 = read_json(root / SCORE / "report.json")
    xgb_fit = read_json(root / FIT / "report.json")
    baseline_fit, ridge_path, _ = verified_fit(root, outputs)
    eda.require(audit["prediction_rows"] == baseline_fit["prediction_keys"] == stage05["verified_prediction_keys"]
                == xgb_fit["fit_totals"]["prediction_rows"] and baseline["scorable_cases"] == stage05["scorable_cases"],
                "The frozen development populations differ across model families.")
    scored_file = outputs / "predictions" / VERSION / "scored_cases.csv.gz"
    provenance = {str(path.relative_to(root)): file_digest(path) for path in
                  (Path(__file__).resolve(), root / "notebooks/colab_stage_06_lstm_score.py",
                   Path(baseline_results.__file__), Path(baseline_uncertainty.__file__), Path(development_scoring.__file__))}
    fit_digest = file_digest(audit_path)
    if receipt.exists():
        report = read_json(receipt)
        eda.require(report["fit_audit_sha256"] == fit_digest and report["provenance"] == provenance
                    and report["scored_case_sha256"] == file_digest(scored_file), "Existing Stage 06 score evidence differs.")
        for name, info in report["tables"].items():
            eda.require(file_digest(destination / name) == info["sha256"], f"Stage 06 score table differs: {name}.")
        for path, digest in report["learning_curves"].items():
            eda.require(file_digest(root / path) == digest, f"Saved learning curve differs: {path}.")
    else:
        roles = [role for item in outer.values() for role in item["validation"]]
        coverage_path = root / BASE_SCORE / "high_flow_coverage.csv"
        coverage = index_unique(eda.read_csv(coverage_path), FOLD_GAUGE_FIELDS)
        events = event_index(eda.read_csv(root / BASE_SCORE / "peak_event_scores.csv"))
        counts = Counter()
        with TemporaryDirectory(prefix="hydroshift_lstm_score_") as tmp, ExitStack() as stack:
            ridge = read_gzip_csv(stack, ridge_path, RIDGE_COLUMNS)
            staged = Path(tmp) / scored_file.name
            with staged.open("wb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as zipped, (
                io.TextIOWrapper(zipped, encoding="utf-8", newline="")
            ) as text:
                writer = csv.writer(text, lineterminator="\n")
                writer.writerow(CASE_COLUMNS)
                joined = matched_cases(root, outer, audit, xgb_fit, ridge, baseline, stage05,
                                       spec["training"]["prediction_floor_mm_day"], writer, counts)
                tables = score_matched(joined, roles, coverage, events, spec)
            eda.require(dict(counts) == baseline["scorable_cases"]
                        and csv_payload(tables["high_flow_coverage"]) == coverage_path.read_bytes(),
                        "The matched observed population or frozen high-flow support changed.")
            expected_s1 = list(eda.read_csv(root / TABLES / FOLD[1] / "scores/fold_summary.csv"))
            s1 = [row for row in tables["fold_summary"] if (row["design"], row["fold"]) == FOLD]
            eda.require(csv_payload(s1) == csv_payload(expected_s1), "Consolidation changed the accepted S1 score summary.")
            scored_digest = file_digest(staged)
            if scored_file.exists():
                eda.require(file_digest(scored_file) == scored_digest, "An existing scored-case file differs.")
            else:
                write_atomic(scored_file, staged.read_bytes())
            eda.require(file_digest(scored_file) == scored_digest, "Saved scored-case checksum differs.")
        for stem, dimensions in (("fold_summary", ("design", "quality", "flow", "fold", "population")),
                                 ("design_summary", ("design", "quality", "flow", "population"))):
            verify_comparators(tables[stem], eda.read_csv(root / SCORE / f"{stem}.csv"), dimensions)
        tables["raw_negative_summary"] = summarize_negatives(tables["raw_negative_diagnostics"])
        tables["fit_resources"], totals = resource_tables(audit)
        s1_figure = read_json(root / TABLES / FOLD[1] / "scores/report.json")["learning_curves"]
        eda.require(file_digest(root / s1_figure["path"]) == s1_figure["sha256"], "The accepted S1 learning curves changed.")
        figures = {}
        for fold, item in audit["folds"].items():
            path = outputs / "figures" / VERSION / fold / "learning_curves.png"
            if not path.exists():
                eda.require(fold != FOLD[1], "The accepted S1 learning curves are missing.")
                plot_curves(root / TABLES / fold, item["selection"], path, fold=fold)
            figures[str(path.relative_to(root))] = file_digest(path)
        report = {"status": "passed", "fit_audit_sha256": fit_digest, "provenance": provenance,
                  "verified_prediction_keys": audit["prediction_rows"], "scorable_cases": dict(counts),
                  "primary_scores": primary_scores(tables["design_summary"]),
                  "interval_status_counts": dict(Counter(row["status"] for row in tables["paired_uncertainty"])),
                  "resources": totals, "learning_curves": figures, "scored_case_file": str(scored_file.relative_to(root)),
                  "scored_case_sha256": scored_digest, "runtime_seconds": round(perf_counter() - started, 3),
                  "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                  "scope": {"fit_attempts": 0, "protected_outcome_files_opened": 0, "external_data_downloads": 0}}
        save_bundle(destination, tables, report)
    return {"status": report["status"], "report": str(receipt.relative_to(root)), "report_sha256": file_digest(receipt),
            "fit_attempts": audit["total_fit_attempts"], "scorable_cases": report["scorable_cases"],
            "primary_scores": report["primary_scores"], "interval_status_counts": report["interval_status_counts"]}


if __name__ == "__main__":
    for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[variable] = "1"
    import yaml

    project_config = yaml.safe_load((ROOT / PROJECT_CONFIG).read_bytes())
    print(json.dumps(run(ROOT, project_config), indent=2))
