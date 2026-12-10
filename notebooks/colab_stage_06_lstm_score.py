"""Score the verified S1 regional LSTM predictions against all frozen controls."""

import io
import json
import os
import sys
from collections import defaultdict
from contextlib import ExitStack
from datetime import date
from itertools import groupby
from math import isclose, isfinite
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import keys_digest
from colab_stage_04_baseline_score import SCORED_CASE_COLUMNS, build_tables, reconcile_support, verified_fit
from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, event_index, label_contrast, row_key
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_05_xgboost_fit import load_frozen, read_json
from colab_stage_05_xgboost_score import RIDGE_COLUMNS, XGBOOST_COLUMNS, join_predictions, negative_stats
from src.data import development_profile as eda
from src.evaluation import baseline_results, development_scoring as rules
from src.evaluation.baseline_splits import index_unique
from src.models.development_baselines import role_keys
from stage_06_lstm_startup import BASE_SCORE, FIT, FOLD, PREDICTION_FIELDS, TABLES, verify

CONTRASTS = (("E3", "E1"), ("E4", "E2"), ("E3", "B1"), ("E4", "B2"),
             ("E3", "reference"), ("E4", "reference"), ("E4", "E3"))


def same_fold(rows):
    return (row for row in rows if (row["design"], row["fold"]) == FOLD)


def matched_rows(lstm, previous, roles, fold=FOLD):
    expected = role_keys(roles)
    for (gauge, label), current, (key, raw, scored, observation) in zip(expected, lstm, previous, strict=True):
        eda.require(key == row_key(current) == (*fold, gauge, label)
                    and current["issue_date_label"] == (date.fromisoformat(label) - eda.DAY).isoformat(),
                    f"Expected the frozen key and issue date for {fold}: {key}.")
        for arm in ("E3", "E4"):
            raw[arm] = float(current[f"{arm}_raw_mm_day"])
            scored[arm] = float(current[f"{arm}_mm_day"])
            eda.require(isfinite(raw[arm]) and scored[arm] == max(0.0, raw[arm]), f"Invalid raw or clipped {arm} at {key}.")
        yield key, raw, scored, observation


def score_matched(joined, roles, coverage, fixed_events, spec):
    role_index = index_unique(roles, FOLD_GAUGE_FIELDS)
    uses_windows = any(row["design"] in ("temporal", "combined") for row in roles)
    all_slices, all_peaks = defaultdict(list), defaultdict(list)
    support_rows, negatives = [], []
    seen = set()
    for key, group in groupby(joined, key=lambda row: row[0][:3]):
        eda.require(key in role_index and key not in seen, f"Unexpected matched Stage 06 basin-fold: {key}.")
        seen.add(key)
        role = role_index[key]
        support = coverage[key]
        threshold = float(support["observed_Q95_mm_day"]) if support["observed_Q95_mm_day"] else None
        meta = {**dict(zip(FOLD_GAUGE_FIELDS, key, strict=True)), "group_id": role["group_id"],
                "stratum": role["stratum"], "population_B_scoring_member": role["population_B_scoring_member"] == "True"}
        observations, predictions, raw_values = {}, {}, {}
        for (_, _, _, label), raw, scores, observed in group:
            day = date.fromisoformat(label)
            raw_values[day] = raw
            predictions[day] = scores
            if observed is not None:
                depth, quality = float(observed["observed_mm_day"]), observed["discharge_qc"]
                eda.require(isfinite(depth) and depth >= 0 and quality in ("A", "A:e")
                            and observed["above_Q95"] == str(threshold is not None and depth > threshold),
                            f"Unexpected fixed observation or high-flow indicator at {key} {day}.")
                observations[day] = rules.Observation(depth, quality)
        actual = rules.scoring_support(observations)
        reconcile_support(actual, support, key)
        window = tuple(date.fromisoformat(role[field]) for field in ("target_first", "target_last"))
        support_rows.append({**meta, "target_first": role["target_first"], "target_last": role["target_last"],
                             "predictor_keys": len(predictions), **actual})
        for candidate, comparator in CONTRASTS:
            points = {day: (scores["reference"], scores[comparator], scores[candidate]) for day, scores in predictions.items()}
            slices, peak_rows = baseline_results.score_basin_fold(meta, window, observations, points, actual)
            all_slices[candidate, comparator].extend(slices)
            all_peaks[candidate, comparator].extend(peak_rows)
        primary = set(observations)
        a_only = {day for day, o in observations.items() if o.quality == "A"}
        high = {day for day, o in observations.items() if threshold is not None and o.depth > threshold}
        for mask, days in (("predictor", raw_values), ("primary", primary), ("A_only", a_only),
                           ("primary_high_flow", high), ("A_only_high_flow", a_only & high)):
            for arm in ("B1", "B2", "E1", "E2", "E3", "E4"):
                stats = negative_stats(len(days), [-raw_values[day][arm] for day in sorted(days) if raw_values[day][arm] < 0])
                negatives.append({**meta, "quality": mask, "arm": arm, **stats})
    eda.require(seen == role_index.keys() == coverage.keys(), "Matched scoring omitted a frozen basin-fold.")
    output = defaultdict(list)
    for candidate, comparator in CONTRASTS:
        key = candidate, comparator
        eda.require(len(all_peaks[key]) == len(fixed_events) and event_index(all_peaks[key]) == fixed_events,
                    "A frozen event definition or observed peak changed.")
        contrast_tables = build_tables(all_slices[key], support_rows, all_peaks[key], spec)
        eda.require(bool(contrast_tables["window_summary"]) == uses_windows,
                    "Temporal-window summary availability differs from the evaluation designs.")
        if not uses_windows:
            del contrast_tables["window_summary"]
        del contrast_tables["high_flow_coverage"]
        for name, rows in contrast_tables.items():
            output[name].extend(label_contrast(row, candidate, comparator) for row in rows)
    return {**output, "high_flow_coverage": support_rows, "raw_negative_diagnostics": negatives}


def plot_curves(fit_directory, selection, target, fold=FOLD[1]):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = list(eda.read_csv(fit_directory / "epoch_curves.csv"))
    fig, (training, validation) = plt.subplots(2, 1, figsize=(9, 7), layout="constrained")
    for (phase, arm), group in groupby(rows, key=lambda row: (row["phase"], row["arm"])):
        points = list(group)
        training.plot([int(row["epoch"]) for row in points], [float(row["weighted_MSE"]) for row in points], label=f"{phase} {arm}")
    training.set(ylabel="Weighted MSE (mm/day)²", xlabel="Epoch", title=f"{fold} training")
    training.legend(ncols=3)
    path = fit_directory / "shared_validation_curve.csv"
    if path.exists():
        rows = list(eda.read_csv(path))
        for field in list(rows[0])[1:]:
            shared = field == "shared_MAE_mm_day"
            validation.plot([int(row["epoch"]) for row in rows], [float(row[field]) for row in rows],
                            linewidth=2.5 if shared else 1.0, label="Shared mean" if shared else field)
        validation.axvline(selection["epoch"], color="#424242", linestyle="--", label=f"Selected epoch {selection['epoch']}")
        validation.legend(ncols=3)
    else:
        validation.text(0.5, 0.5, f"Fallback epoch {selection['epoch']}. Inner support unavailable.", ha="center")
    validation.set(ylabel="Clipped equal-basin MAE (mm/day)", xlabel="Epoch", title=f"{fold} inner validation")
    payload = io.BytesIO()
    fig.savefig(payload, format="png", dpi=160)
    plt.close(fig)
    write_atomic(target, payload.getvalue())


def run(root, project):
    fit_dir = root / TABLES / "S1"
    fit_path, replay_path = fit_dir / "fit_report.json", fit_dir / "replay.json"
    fit, replay = read_json(fit_path), read_json(replay_path)
    prediction = root / fit["predictions"]["path"]
    eda.require(fit["status"] == replay["status"] == "passed" and fit["fold"] == FOLD[1]
                and fit["fit_attempts_started"] <= 6 and replay["new_fit_attempts"] == 0
                and not any(fit["scope"].values()) and replay["fit_report_sha256"] == file_digest(fit_path)
                and replay["prediction_sha256"] == fit["predictions"]["sha256"] == file_digest(prediction),
                "S1 predictions must pass checksum and fresh-process replay checks before scoring.")
    for filename, digest in fit["tables"].items():
        eda.require(file_digest(fit_dir / filename) == digest, f"S1 fit artifact changed: {filename}.")
    outputs = root / project["paths"]["outputs"]
    startup = verify(root)
    _, _, _, spec, _, fold_roles, _, _, _ = load_frozen(root, project)
    roles = fold_roles[FOLD]["validation"]
    keys = role_keys(roles)
    eda.require(len(keys) == fit["predictions"]["keys"] and keys_digest(keys) == fit["predictions"]["key_sha256"],
                "S1 predictor keys differ from the fit receipt.")
    _, ridge, _ = verified_fit(root, outputs)
    xgb = read_json(root / FIT / "report.json")["folds"][FOLD[1]]["prediction_file"]
    baseline_dir = root / BASE_SCORE
    frozen_scored = root / read_json(baseline_dir / "report.json")["scored_case_file"]
    fixed_coverage = index_unique(same_fold(eda.read_csv(baseline_dir / "high_flow_coverage.csv")), FOLD_GAUGE_FIELDS)
    fixed_events = event_index(same_fold(eda.read_csv(baseline_dir / "peak_event_scores.csv")))
    with ExitStack() as stack:
        lstm = read_gzip_csv(stack, prediction, PREDICTION_FIELDS)
        past = join_predictions(read_gzip_csv(stack, root / xgb, XGBOOST_COLUMNS),
                                same_fold(read_gzip_csv(stack, ridge, RIDGE_COLUMNS)),
                                same_fold(read_gzip_csv(stack, frozen_scored, SCORED_CASE_COLUMNS)), 0.0)
        tables = score_matched(matched_rows(lstm, past, roles), roles, fixed_coverage, fixed_events, spec)
    frozen_xgb = index_unique(same_fold(eda.read_csv(outputs / "tables/stage_05_xgboost_scores_v1/fold_summary.csv")),
                              ("candidate", "comparator", "quality", "flow", "population"))
    comparator_pins = {"E1": ("E2", "E1", "comparator"), "E2": ("E2", "E1", "candidate"),
                       "B1": ("E1", "B1", "comparator"), "B2": ("E2", "B2", "comparator"),
                       "reference": ("E2", "E1", "reference")}
    for row in tables["fold_summary"]:
        if row["comparator"] == "E3":
            continue
        candidate, comparator, role = comparator_pins[row["comparator"]]
        frozen = frozen_xgb[candidate, comparator, row["quality"], row["flow"], row["population"]]
        observed = row["comparator_MAE_mean"]
        expected = frozen[f"{role}_MAE_mean"]
        stable = observed is None if expected == "" else observed is not None and isclose(observed, float(expected), abs_tol=1e-12)
        eda.require(stable
                    and all(int(frozen[key]) == row[key] for key in ("scored_basins", "scored_days", "complete_events_scored")),
                    "Matched S1 comparator or support changed from Stage 05.")
    selected = [row for row in tables["fold_summary"] if (row["quality"], row["population"]) == ("primary", "A")]
    empty_tables = sorted(name for name, rows in tables.items() if not rows)
    eda.require(not empty_tables, f"Unexpected empty S1 scoring tables: {', '.join(empty_tables)}.")
    report = {"status": "passed", "scope": "preliminary S1 matched scoring", "fit_report_sha256": file_digest(fit_path),
              "replay_sha256": file_digest(replay_path), "prediction_sha256": file_digest(prediction),
              "frozen_stage05_score_sha256": startup["evidence_pins"]["outputs/tables/stage_05_xgboost_scores_v1/report.json"],
              "not_applicable_tables": {"window_summary.csv": "Window summaries apply to temporal and combined designs."},
              "primary_scores": selected, "fit_attempts_started": 0, "protected_outcome_files_opened": 0}
    destination = fit_dir / "scores"
    figure = outputs / "figures" / "stage_06_lstm_v1" / "S1" / "learning_curves.png"
    if not figure.exists():
        plot_curves(fit_dir, fit["selection"], figure)
    report["learning_curves"] = {"path": str(figure.relative_to(root)), "sha256": file_digest(figure)}
    save_bundle(destination, tables, report)
    return {"status": "passed", "score_report_sha256": file_digest(destination / "report.json"),
            "scored_basin_folds": len(tables["high_flow_coverage"]), "score_tables": len(tables),
            "primary_MAE_mm_day": [{key: row[key] for key in ("candidate", "comparator", "flow", "candidate_MAE_mean",
                                                                "comparator_MAE_mean", "scored_days")}
                                   for row in selected]}


if __name__ == "__main__":
    for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[variable] = "1"
    import yaml

    project_config = yaml.safe_load((ROOT / PROJECT_CONFIG).read_bytes())
    print(json.dumps(run(ROOT, project_config), indent=2))
