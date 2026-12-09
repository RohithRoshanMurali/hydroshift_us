"""Score S2 history, training-support and precipitation contrasts on frozen keys."""

import argparse
import csv
import gzip
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from hashlib import sha256
from itertools import groupby
from math import isclose, isfinite
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import PREDICTION_COLUMNS, frozen_inputs
from colab_stage_04_baseline_score import (
    FIT_SHA, SCORED_CASE_COLUMNS, SCORE_TABLES, build_tables, reconcile_support, verified_fit,
)
from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, label_contrast, row_key
from colab_stage_04_s2_fit import matched_folds
from colab_stage_04_sensitivity_freeze import verify_score_and_figures
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import baseline_splits
from src.evaluation import development_scoring as rules
from src.models.development_baselines import role_keys

S2_FIT_SHA = "048ecb42e5e4bddda1adab8944b1229f689b6e09925a93cbf5a5a766280d39a3"
TABLES = "stage_04_s2_scores_v1"
ARMS = ("B1", "B2")
PREDICTORS = {
    "history_B1": ("matched_90_B1", "alternative_B1"),
    "history_B2": ("matched_90_B2", "alternative_B2"),
    "training_support_B1": ("fixed_90_B1", "matched_90_B1"),
    "training_support_B2": ("fixed_90_B2", "matched_90_B2"),
    "source_alternative": ("alternative_B1", "alternative_B2"),
    "source_matched_90": ("matched_90_B1", "matched_90_B2"),
    "source_fixed_90": ("fixed_90_B1", "fixed_90_B2"),
}


def verified_s2_fit(root, outputs, baseline, spec):
    path = outputs / "tables/stage_04_s2_fit_v1/report.json"
    eda.require(file_digest(path) == S2_FIT_SHA, "The verified S2 fit receipt changed.")
    report = json.loads(path.read_bytes())
    eda.require((report["status"], report["experiment"], report["stage"]) == ("passed", "S2", "fit")
                and report["sensitivity_freeze_sha256"] == SENSITIVITY_FREEZE_SHA
                and report["baseline_fit_sha256"] == FIT_SHA
                and report["baseline_prediction_sha256"] == baseline["prediction_sha256"]
                and report["precipitation_columns"] == {arm: spec["arms"][arm] for arm in ARMS}
                and all(v == 0 for v in report["scope"].values()), "Unexpected S2 fit scope or inputs.")
    for relative, digest in report["provenance"].items():
        eda.require(file_digest(root / relative) == digest, f"S2 fit implementation changed: {relative}.")
    for name, entry in report["tables"].items():
        eda.require(file_digest(path.parent / name) == entry["sha256"], f"S2 fit table changed: {name}.")
    manifest = baseline_splits.index_unique(report["predictions"], ("alternative_history_days", "fit_history_days"))
    for entry in manifest.values():
        eda.require(file_digest(root / entry["path"]) == entry["sha256"], f"S2 predictions changed: {entry['path']}.")
    return report, manifest


def read_gzip_csv(stack, path, expected):
    stream = stack.enter_context(gzip.open(path, "rt", encoding="utf-8", newline=""))
    reader = csv.DictReader(stream)
    eda.require(tuple(reader.fieldnames) == expected, f"Unexpected scoring input columns: {path.name}.")
    return reader


def match_basin_keys(role, rows, observed, floor):
    """Join each saved history prediction to the frozen observation where present."""
    obs, predictions = {}, {}
    raw_negatives, scored_negatives = Counter(), Counter()
    key = row_key(role, FOLD_GAUGE_FIELDS)
    for _, target in role_keys([role]):
        day = date.fromisoformat(target)
        issue = (day - eda.DAY).isoformat()
        values = {}
        for name, stream in rows.items():
            row = next(stream, None)
            eda.require(row is not None and row_key(row, FOLD_GAUGE_FIELDS) == key
                        and row["target_date_label"] == target and row["issue_date_label"] == issue,
                        f"S2 {name} prediction key differs: {key} {target}.")
            median = float(row["regional_reference_mm_day"])
            eda.require(isfinite(median) and median >= 0, f"Invalid S2 regional prediction: {key} {target}.")
            values[name + "_median"] = median
            for arm in ARMS:
                raw = float(row[arm + "_raw_mm_day"])
                clipped = float(row[arm + "_mm_day"])
                eda.require(isfinite(raw) and clipped == max(floor, raw), f"Invalid scoring prediction: {key} {target}.")
                label = name + "_" + arm
                values[label] = clipped
                raw_negatives[label] += raw < 0
                if target in observed:
                    scored_negatives[label] += raw < 0
        eda.require(values["matched_90_median"] == values["alternative_median"],
                    f"The two S2 histories changed the common fitted median: {key} {target}.")
        original = observed.get(target)
        if original is None:
            continue
        depth, quality = float(original["observed_mm_day"]), original["discharge_qc"]
        eda.require(original["issue_date_label"] == issue and isfinite(depth) and depth >= 0 and quality in ("A", "A:e"),
                    f"Invalid frozen observation: {key} {target}.")
        obs[day] = rules.Observation(depth, quality)
        values["fixed_90_median"] = float(original["regional_reference_mm_day"])
        for arm in ARMS:
            label = "fixed_90_" + arm
            raw = float(original[arm + "_raw_mm_day"])
            values[label] = float(original[arm + "_mm_day"])
            eda.require(isfinite(raw) and values[label] == max(floor, raw),
                        f"Invalid saved 90-day prediction: {key} {target}.")
            scored_negatives[label] += raw < 0
        predictions[day] = values
    return obs, predictions, raw_negatives, scored_negatives


def score_match(roles, rows, scored_rows, gauge_audit, fold_audit, original_coverage, floor):
    observed_groups = groupby(scored_rows, key=lambda row: row_key(row, FOLD_GAUGE_FIELDS))
    current = next(observed_groups, None)
    parts, events = defaultdict(list), defaultdict(list)
    coverage_rows, negatives = [], []
    hashes = defaultdict(lambda: {"available": sha256(), "A_only": sha256()})
    for role in roles:
        key = row_key(role, FOLD_GAUGE_FIELDS)
        observed = {}
        if current is not None and current[0] == key:
            observed = baseline_splits.index_unique(current[1], ("target_date_label",))
            observed = {date_key[0]: row for date_key, row in observed.items()}
            current = next(observed_groups, None)
        obs, predictions, raw_negatives, scored_negatives = match_basin_keys(role, rows, observed, floor)
        for day, value in obs.items():
            encoded = f"{key[-1]},{day.isoformat()}\n".encode()
            hashes[key[:2]]["available"].update(encoded)
            if value.quality == "A":
                hashes[key[:2]]["A_only"].update(encoded)
        coverage = rules.scoring_support(obs)
        check = gauge_audit[key]
        count = int(role["predictor_keys"])
        eda.require(count == int(check["predictor_keys"]) and coverage["A_only_days"] == int(check["A_days"])
                    and coverage["reference_days"] == int(check["A_days"]) + int(check["estimated_A_e_days"]),
                    f"S2 observed days differ from the frozen per-gauge audit: {key}.")
        original = original_coverage[key]
        if count == int(original["predictor_keys"]):
            reconcile_support(coverage, original, key)
        meta = {field: role[field] for field in (*FOLD_GAUGE_FIELDS, "group_id", "stratum")}
        meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
        bounds = (role["target_first"], role["target_last"])
        window = tuple(date.fromisoformat(x) for x in bounds)
        coverage_rows.append({
            **meta, "target_first": bounds[0], "target_last": bounds[1], "predictor_keys": count,
            "baseline_predictor_keys": int(original["predictor_keys"]), "baseline_reference_days": int(original["reference_days"]),
            "baseline_observed_Q95_mm_day": original["observed_Q95_mm_day"], **coverage,
        })
        for comparison, (control, candidate) in PREDICTORS.items():
            median = "fixed_90_median" if comparison == "source_fixed_90" else "matched_90_median"
            triple = {day: (values[median], values[control], values[candidate]) for day, values in predictions.items()}
            slices, peaks = results.score_basin_fold(meta, window, obs, triple, coverage)
            parts[comparison].extend(slices)
            events[comparison].extend(peaks)
        for arm in (*raw_negatives, *("fixed_90_" + arm for arm in ARMS)):
            negatives.append({
                **meta, "arm": arm, "predictor_keys": count if arm in raw_negatives else None,
                "predictor_raw_negatives": raw_negatives.get(arm), "scored_keys": len(obs),
                "scored_raw_negatives": scored_negatives[arm],
                "scored_negative_frequency": scored_negatives[arm] / len(obs) if obs else None,
            })
    eda.require(current is None and all(next(stream, None) is None for stream in rows.values()),
                "Scoring input includes a case outside the frozen held-out roles.")
    eda.require(hashes.keys() == fold_audit.keys(), "S2 validation folds changed.")
    for key, digests in hashes.items():
        for name, digest in digests.items():
            eda.require(digest.hexdigest() == fold_audit[key][name + "_key_sha256"],
                        f"S2 {name} observed keys differ from the frozen fold audit: {key}.")
    return parts, events, coverage_rows, negatives


def evaluation_support_effect(summary, baseline):
    """Report descriptive differences between restricted and original scored sets."""
    keys = ("design", "quality", "flow", "population")
    for row in summary:
        if row["comparison"] != "source_fixed_90":
            continue
        original = baseline[row_key(row, keys)]
        for arm, column in zip(ARMS, ("comparator_MAE_mean", "candidate_MAE_mean"), strict=True):
            before = float(original[arm + "_MAE_mean"]) if original[arm + "_MAE_mean"] else None
            after = row[column]
            if (row["alternative_history_days"] == 30 or row["design"] != "spatial") and before is not None:
                eda.require(after is not None and isclose(before, after, abs_tol=1e-12)
                            and row["scored_days"] == int(original["scored_days"])
                            and row["complete_events_scored"] == int(original["complete_events_scored"]),
                            "Scores changed where the original and restricted evaluation support coincide.")
            yield {
                "alternative_history_days": row["alternative_history_days"], **{k: row[k] for k in keys}, "arm": arm,
                "original_scored_basins": int(original["scored_basins"]), "restricted_scored_basins": row["scored_basins"],
                "original_scored_days": int(original["scored_days"]), "restricted_scored_days": row["scored_days"],
                "original_complete_events": int(original["complete_events_scored"]),
                "restricted_complete_events": row["complete_events_scored"],
                "original_fixed90_MAE": before, "restricted_fixed90_MAE": after,
                "restricted_minus_original_MAE": after - before if before is not None and after is not None else None,
            }


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "cases", "spatial_history_effect",
                                        "runtime", "scope")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    baseline_spec, _, pins, approved, _, _ = frozen_inputs(root, project)
    sensitivity, frozen = verified_sensitivity_freeze(root, project, pins)
    baseline, _, _ = verified_fit(root, outputs)
    fit, manifest = verified_s2_fit(root, outputs, baseline, baseline_spec)
    score = verify_score_and_figures(root, outputs, sensitivity, baseline)
    destination = outputs / "tables" / TABLES
    path = destination / "report.json"
    signature = {
        "task": "04.7", "experiment": "S2", "stage": "score", "s2_fit_sha256": S2_FIT_SHA,
        "baseline_score_sha256": sensitivity["baseline_score_sha256"],
        "baseline_scored_case_sha256": score["scored_case_sha256"],
        "provenance": {str(Path(__file__).resolve().relative_to(root)): file_digest(Path(__file__).resolve())},
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items()),
                    "Existing S2 score receipt differs from the verified inputs.")
        for name, entry in report["tables"].items():
            eda.require(file_digest(destination / name) == entry["sha256"], f"S2 score table changed: {name}.")
        return preview(report)

    baseline_scores = outputs / "tables" / SCORE_TABLES
    original_coverage = baseline_splits.index_unique(eda.read_csv(baseline_scores / "high_flow_coverage.csv"), FOLD_GAUGE_FIELDS)
    original_summary = baseline_splits.index_unique(eda.read_csv(baseline_scores / "design_summary.csv"),
                                                   ("design", "quality", "flow", "population"))
    first = date.fromisoformat(json.loads((root / CONTRACT_PATH).read_bytes())["period"][0])
    all_roles = list(eda.read_csv(frozen / "role_windows.csv"))
    all_gauge = list(eda.read_csv(frozen / "gauge_support.csv"))
    all_fold = list(eda.read_csv(frozen / "fold_mask_audit.csv"))
    tables, all_cases = defaultdict(list), {}
    for contrast in sensitivity["S2"]:
        alternative = contrast["alternative_history_days"]
        mask = contrast["mask"]
        folds = matched_folds(approved, all_roles, mask, first, max(alternative, 90))
        roles = [row for fold in folds.values() for row in fold["validation"]]
        gauge_audit = baseline_splits.index_unique((r for r in all_gauge if r["mask"] == mask and r["role"] == "validation"),
                                                  FOLD_GAUGE_FIELDS)
        fold_audit = baseline_splits.index_unique((r for r in all_fold if r["mask"] == mask and r["role"] == "validation"),
                                                 ("design", "fold"))
        entries = {"matched_90": manifest[alternative, 90], "alternative": manifest[alternative, alternative]}
        eda.require(all(e["mask"] == mask for e in entries.values()), "S2 prediction mask differs from the frozen score mask.")
        with ExitStack() as stack:
            rows = {configuration: read_gzip_csv(stack, root / entry["path"], PREDICTION_COLUMNS)
                    for configuration, entry in entries.items()}
            observed = read_gzip_csv(stack, root / score["scored_case_file"], SCORED_CASE_COLUMNS)
            parts, events, coverage, negatives = score_match(roles, rows, observed, gauge_audit, fold_audit,
                                                            original_coverage, baseline_spec["training"]["prediction_floor_mm_day"])
        cases = Counter()
        for row in coverage:
            cases[row["design"]] += row["reference_days"]
        eda.require(dict(cases) == fit["comparison_support"][str(alternative)]["matched"],
                    "The S2 scoring totals differ from the frozen matched-day receipt.")
        for configuration, entry in entries.items():
            eda.require(sum(row["predictor_keys"] for row in coverage) == entry["prediction_keys"]
                        and all(sum(r["predictor_raw_negatives"] for r in negatives if r["arm"] == configuration + "_" + arm)
                                == entry[arm + "_raw_negative"] for arm in ARMS),
                        f"S2 scoring differs from the verified predictor or raw-negative counts: {configuration}.")
        all_cases[str(alternative)] = dict(cases)
        meta = {"alternative_history_days": alternative, "mask": mask}
        tables["high_flow_coverage"].extend({**meta, **row} for row in coverage)
        tables["raw_negative_diagnostics"].extend({**meta, **row} for row in negatives)
        for comparison, (control, candidate) in PREDICTORS.items():
            tag = {**meta, "comparison": comparison}
            for name, values in build_tables(parts[comparison], coverage, events[comparison], baseline_spec).items():
                if name != "high_flow_coverage":
                    tables[name].extend({**tag, **label_contrast(row, candidate, control)} for row in values)
        del parts, events
    tables["evaluation_support_effect"] = list(evaluation_support_effect(tables["design_summary"], original_summary))
    fields = ("alternative_history_days", "comparison", "flow", "scored_basins", "scored_days",
              "comparator_MAE_mean", "candidate_MAE_mean", "delta_MAE_mean")
    headline = [{k: row[k] for k in fields} for row in tables["design_summary"]
                if (row["design"], row["quality"], row["population"]) == ("spatial", "primary", "A")
                and row["comparison"].startswith("history_")]
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)), "cases": all_cases,
        "spatial_history_effect": headline,
        "runtime": {"total_seconds": round(perf_counter() - start, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    * (1 if sys.platform == "darwin" else 1024)},
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "fixed_baseline_scoring_cases_reused": True, "Q95_recomputed_on_matched_observed_cases": True},
    }
    save_bundle(destination, tables, report)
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
