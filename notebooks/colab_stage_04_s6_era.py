"""Stratify the frozen Task 04.6 development predictions by target-date era."""

import argparse
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from itertools import groupby, product
from math import fsum, isfinite
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_baseline_fit import frozen_inputs
from colab_stage_04_baseline_score import SCORED_CASE_COLUMNS, SCORE_TABLES, build_tables, verified_fit
from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle
from colab_stage_04_s1_fit import SENSITIVITY_FREEZE_SHA, verified_sensitivity_freeze
from colab_stage_04_s1_score import FOLD_GAUGE_FIELDS, row_key
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_04_sensitivity_freeze import verify_score_and_figures
from src.data import development_profile as eda
from src.evaluation import baseline_results as results
from src.evaluation import development_scoring as rules
from src.evaluation.baseline_splits import index_unique
from src.models.development_baselines import role_keys

TABLES = "stage_04_s6_era_v1"
DESIGNS = ("spatial", "temporal", "combined")
QUALITIES = ("primary", "A_only")
PREDICTIONS = ("regional_reference_mm_day", "B1_mm_day", "B2_mm_day")


def matched_rain(source, gauges):
    """Read precipitation on issue dates from the checksum-verified development table."""
    rain = {}
    for row in eda.read_csv(source):
        gauge = row["gauge_id"]
        if gauge not in gauges:
            continue
        key = gauge, date.fromisoformat(row["date_label"])
        values = tuple(float(row[name]) for name in eda.RAIN)
        eda.require(key not in rain and all(isfinite(x) and x >= 0 for x in values), f"Invalid era precipitation pair: {key}.")
        rain[key] = values
    return rain


def frozen_cases(rows, expected_targets, audit, key):
    """Use the saved observation flag and verify it against the pinned full-fold Q95."""
    pairs, data, high, raw = {}, {}, set(), {}
    threshold = float(audit["observed_Q95_mm_day"]) if audit["observed_Q95_mm_day"] else None
    for row in rows:
        day = date.fromisoformat(row["target_date_label"])
        depth, quality = float(row["observed_mm_day"]), row["discharge_qc"]
        above = threshold is not None and depth > threshold
        eda.require(day in expected_targets and day not in pairs and isfinite(depth) and depth >= 0
                    and quality in ("A", "A:e") and str(above) == row["above_Q95"]
                    and row["issue_date_label"] == (day - eda.DAY).isoformat(), f"Invalid frozen case: {key} {day}.")
        pairs[day] = rules.Observation(depth, quality)
        data[day] = (depth, *(float(row[name]) for name in PREDICTIONS))
        raw[day] = tuple(float(row[name]) < 0 for name in ("B1_raw_mm_day", "B2_raw_mm_day"))
        if above:
            high.add(day)
    eda.require(len(pairs) == int(audit["reference_days"])
                and sum(obs.quality == "A" for obs in pairs.values()) == int(audit["A_only_days"]),
                f"Frozen evaluation quality counts changed: {key}.")
    complete, censored = rules.event_windows(pairs, high)
    for field, value in (("primary_high_flow_days", len(high)), ("primary_complete_events", len(complete)),
                         ("primary_censored_events", censored)):
        eda.require(int(audit[field] or 0) == value, f"Frozen high-flow inventory changed: {key} {field}.")
    return pairs, data, high, raw, complete


def period_slice(records, full_events, frozen_peaks, bounds, window, quality, meta, reference_days):
    """Slice the saved high days and retain only full original event windows."""
    import numpy as np

    pairs, values, high, raw = records
    eligible = {day for day, obs in pairs.items() if quality == "primary" or obs.quality == "A"}
    start, end = bounds
    dates = tuple(sorted(day for day in eligible if start <= day <= end))
    exceedances = tuple(day for day in dates if day in high)
    complete = [event for event in full_events if start <= event.first and event.last <= end]
    crossing = sum(event.first <= end and event.last >= start and not (start <= event.first and event.last <= end)
                   for event in full_events)
    high_support = ("outside_evaluation_window" if window is None else "no_observed_dates" if not dates
                    else rules.support_class(reference_days, len(exceedances), len(complete)))
    picked = []
    if high_support == "supported":
        for event in complete:
            key = quality, event.first.isoformat(), event.last.isoformat()
            eda.require(key in frozen_peaks, f"An eligible era event is missing from the frozen peak scores: {key}.")
            picked.append(frozen_peaks[key])
    diagnostics = {
        "observed_days_in_era": len(dates), "Q95_exceedances_in_era": len(exceedances),
        "complete_events_in_era": len(complete), "complete_events_crossing_era_boundary": crossing,
        "high_flow_support": high_support, "complete_events_scored": len(picked),
        "observed_total_mm_day": fsum(pairs[day].depth for day in dates),
        "observed_variance_mm2_day2": float(np.var([pairs[day].depth for day in dates])) if dates else None,
        "B1_raw_negative_days": sum(raw[day][0] for day in dates),
        "B2_raw_negative_days": sum(raw[day][1] for day in dates),
    }
    if window is None:
        return dates, diagnostics, [], picked
    all_support = "supported" if len(dates) >= rules.MIN_ERROR_DAYS else "insufficient_dates"
    peak_days = tuple(date.fromisoformat(row["observed_peak_date"]) for row in picked)
    peak_values = []
    for row in picked:
        metrics = []
        for arm in results.ARMS:
            error, timing = (float(row[f"{arm}_peak_signed_error_mm_day"]), int(row[f"{arm}_peak_timing_signed_days"]))
            metrics.append((abs(error), error, abs(timing), timing))
        peak_values.append(metrics)
    parts = [
        results.ScoreSlice({**meta, "quality": quality, "flow": "all_flow"}, window, dates,
                           np.array([values[day] for day in dates]).reshape(-1, 4), (), np.empty((0, 3, 4)), all_support),
        results.ScoreSlice({**meta, "quality": quality, "flow": "high_flow"}, window, exceedances,
                           np.array([values[day] for day in exceedances]).reshape(-1, 4),
                           peak_days, np.array(peak_values).reshape(-1, 3, 4), high_support),
    ]
    return dates, diagnostics, parts, picked


def collect_periods(scored, approved, audit, peaks, periods, rain):
    scored_groups = groupby(scored, key=lambda row: row_key(row, FOLD_GAUGE_FIELDS))
    current = next(scored_groups, None)
    coverage, slices, events, samples = [], defaultdict(list), defaultdict(list), defaultdict(list)
    for role in approved:
        key = row_key(role, FOLD_GAUGE_FIELDS)
        targets = {date.fromisoformat(label) for _, label in role_keys([role])}
        rows = []
        if current is not None and current[0] == key:
            rows = list(current[1])
            current = next(scored_groups, None)
        old = audit[key]
        eda.require(len(targets) == int(old["predictor_keys"]), f"Frozen predictor count changed: {key}.")
        pairs, data, high, raw, complete = frozen_cases(rows, targets, old, key)
        meta = {field: role[field] for field in (*FOLD_GAUGE_FIELDS, "group_id", "stratum")}
        meta["population_B_scoring_member"] = role["population_B_scoring_member"] == "True"
        populations = ("A", "B_subset") if meta["population_B_scoring_member"] else ("A",)
        full_window = tuple(date.fromisoformat(role[f]) for f in ("target_first", "target_last"))
        for quality in QUALITIES:
            windows = complete if quality == "primary" else [e for e in complete if all(pairs[d].quality == "A" for d in e.labels())]
            eda.require(len(windows) == int(old[f"{quality}_complete_events"] or 0), f"Frozen complete events changed: {key} {quality}.")
            for period, bounds in periods.items():
                low, high_date = max(bounds[0], full_window[0]), min(bounds[1], full_window[1])
                window = (low, high_date) if low <= high_date else None
                dates, detail, parts, picked = period_slice(
                    (pairs, data, high, raw), windows, peaks.get(key, {}), bounds, window, quality, meta, len(pairs))
                count = sum(bounds[0] <= day <= bounds[1] for day in targets)
                coverage.append({
                    "period": period, **meta, "quality": quality, "predictor_keys_in_era": count,
                    "frozen_Q95_reference_days": len(pairs), "frozen_Q95_mm_day": old["observed_Q95_mm_day"], **detail,
                })
                slices[period].extend(parts)
                events[period].extend(picked)
                paired_rain = [(day, *rain[key[-1], day - eda.DAY]) for day in dates]
                for population in populations:
                    samples[period, key[0], population, quality].extend(paired_rain)
    eda.require(current is None, "A frozen observed case falls outside the verified development roles.")
    return slices, events, coverage, samples


def distribution_tables(samples, periods, marker, history_days):
    precipitation, timing = [], []
    for period, design, population, quality in product(periods, DESIGNS, ("A", "B_subset"), QUALITIES):
        meta = {"period": period, "design": design, "population": population, "quality": quality}
        rows = samples.get((period, design, population, quality), ())
        starts = [day - history_days * eda.DAY for day, _, _ in rows]
        issues = [day - eda.DAY for day, _, _ in rows]
        days = [day for day, _, _ in rows]
        timing.append({
            **meta, "matched_cases": len(rows), "first_target": min(days).isoformat() if days else None,
            "last_target": max(days).isoformat() if days else None, "earliest_weather": min(starts).isoformat() if starts else None,
            "latest_issue": max(issues).isoformat() if issues else None,
            "histories_starting_before_target_period": sum(start < periods[period][0] for start in starts),
            "histories_wholly_before_vintage_marker": sum(issue < marker for issue in issues),
            "histories_crossing_vintage_marker": sum(start < marker <= issue for start, issue in zip(starts, issues, strict=True)),
            "histories_on_or_after_vintage_marker": sum(start >= marker for start in starts),
        })
        for source, values in (
            ("Daymet", [a for _, a, _ in rows]), ("PARDIG-LR UTC right-endpoint", [b for _, _, b in rows]),
            ("PARDIG-LR minus Daymet", [b - a for _, a, b in rows]),
        ):
            precipitation.append({
                **meta, "source": source, **eda.describe(values),
                "wet_days_1mm": sum(v >= eda.WET_DAY_MM for v in values) if source != "PARDIG-LR minus Daymet" else None,
            })
    return precipitation, timing


def coverage_summary(coverage):
    counts = defaultdict(Counter)
    for row in coverage:
        for population in (("A", "B_subset") if row["population_B_scoring_member"] else ("A",)):
            key = (row["period"], row["design"], population, row["quality"])
            counts[key].update({k: row[k] for k in ("predictor_keys_in_era", "observed_days_in_era", "Q95_exceedances_in_era",
                                                   "complete_events_in_era", "complete_events_crossing_era_boundary",
                                                   "complete_events_scored")})
            counts[key]["basin_folds_with_observations"] += int(row["observed_days_in_era"] > 0)
            counts[key]["basin_folds_supported_for_high_flow"] += int(row["high_flow_support"] == "supported")
    return [{**dict(zip(("period", "design", "population", "quality"), key, strict=True)), **count,
             "availability": "observed_cases" if count["observed_days_in_era"] else "no_observed_cases"}
            for key, count in sorted(counts.items())]


def preview(report):
    return {key: report[key] for key in ("status", "report_file", "era_case_counts", "primary_spatial_scores",
                                        "vintage_marker_history", "runtime", "scope")}


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    baseline_spec, source, pins, roles, _, _ = frozen_inputs(root, project)
    spec, _ = verified_sensitivity_freeze(root, project, pins)
    baseline, _, _ = verified_fit(root, outputs)
    score = verify_score_and_figures(root, outputs, spec, baseline)
    era = spec["S6"]
    eda.require(era["refit"] is False and era["days_of_weather"] == baseline_spec["history_days"],
                "S6 scope differs from the frozen baseline.")
    periods = {name: tuple(map(date.fromisoformat, span)) for name, span in era["target_periods"].items()}
    marker = date.fromisoformat(era["vintage_marker"])
    baseline_tables = outputs / "tables" / SCORE_TABLES
    out = outputs / "tables" / TABLES
    path = out / "report.json"
    signature = {
        "task": "04.7", "experiment": "S6", "stage": "descriptive_score", "sensitivity_freeze_sha256": SENSITIVITY_FREEZE_SHA,
        "baseline_score_sha256": spec["baseline_score_sha256"], "baseline_scored_case_sha256": score["scored_case_sha256"],
        "provenance": {f"notebooks/{name}": file_digest(root / "notebooks" / name) for name in (
            "colab_stage_04_s6_era.py", "colab_stage_04_s2_score.py",
        )},
    }
    if path.exists():
        report = json.loads(path.read_bytes())
        eda.require(report["status"] == "passed" and all(report[k] == v for k, v in signature.items()),
                    "Existing S6 receipt differs from the verified inputs.")
        for name, info in report["tables"].items():
            eda.require(file_digest(out / name) == info["sha256"], f"S6 table changed: {name}.")
        return preview(report)

    approved = [row for row in roles if row["role"] == "validation"]
    audit = index_unique(eda.read_csv(baseline_tables / "high_flow_coverage.csv"), FOLD_GAUGE_FIELDS)
    eda.require(index_unique(approved, FOLD_GAUGE_FIELDS).keys() == audit.keys(), "The frozen scoring basin-folds differ.")
    peaks = {key: index_unique(rows, ("quality", "event_first", "event_last")) for key, rows in groupby(
        eda.read_csv(baseline_tables / "peak_event_scores.csv"), key=lambda row: row_key(row, FOLD_GAUGE_FIELDS))}
    rain = matched_rain(source, {row["gauge_id"] for row in approved})
    with ExitStack() as stack:
        scored = read_gzip_csv(stack, root / score["scored_case_file"], SCORED_CASE_COLUMNS)
        parts, events, coverage, samples = collect_periods(scored, approved, audit, peaks, periods, rain)
    summaries = coverage_summary(coverage)
    era_counts = {period: {row["design"]: row["observed_days_in_era"] for row in summaries
                          if (row["period"], row["population"], row["quality"]) == (period, "A", "primary")}
                  for period in periods}
    eda.require(all(era_counts["1999_2007"][design] + era_counts["2008_2014"][design] == count
                    for design, count in score["scorable_cases"].items()), "The two broad eras fail to cover the baseline observations.")
    precipitation, timing = distribution_tables(samples, periods, marker, era["days_of_weather"])
    tables = defaultdict(list)
    for period in periods:
        for name, rows in build_tables(parts[period], (), events[period], baseline_spec).items():
            if name != "high_flow_coverage":
                tables[name].extend({"period": period, **row} for row in rows)
    tables.update(high_flow_coverage=coverage, era_coverage_summary=summaries, precipitation_summary=precipitation,
                  weather_history_timing=timing)
    fields = ("period", "flow", "scored_basins", "scored_days", "complete_events_scored", "B1_MAE_mean", "B2_MAE_mean", "delta_MAE_mean")
    report = {
        **signature, "status": "passed", "report_file": str(path.relative_to(root)), "era_case_counts": era_counts,
        "target_periods": era["target_periods"], "vintage_marker": era["vintage_marker"],
        "history_days": era["days_of_weather"],
        "primary_spatial_scores": [{k: row[k] for k in fields} for row in tables["design_summary"]
                                   if (row["design"], row["population"], row["quality"]) == ("spatial", "A", "primary")],
        "vintage_marker_history": [r for r in timing if r["period"] in ("2014_Jan_Feb", "2014_Mar_Dec")
                                   and (r["design"], r["population"], r["quality"]) == ("spatial", "A", "primary")],
        "runtime": {"total_seconds": round(perf_counter() - start, 3),
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    * (1 if sys.platform == "darwin" else 1024)},
        "scope": {"model_fits": 0, "external_data_downloads": 0, "protected_outcome_files_opened": 0,
                  "Q95_estimates_recomputed": 0, "exact_PARDIG_training_scene_membership_known": False},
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
