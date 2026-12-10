"""Frozen Stage 07 scoring on locked predictions and window-limited observations."""

import csv
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from math import isfinite

import numpy as np

from src.data.development_profile import DAY, require
from src.data.pilot_processing import discharge_depth
from src.evaluation import baseline_results as baseline
from src.evaluation import development_scoring as rules
from src.evaluation.baseline_uncertainty import block_layout

SLOTS = ("regional_reference", "B1", "B2", "E1", "E2", "E3", "E4")
WINDOW = (date(1999, 4, 1), date(2014, 12, 31))
DAYS = tuple(WINDOW[0] + i * DAY for i in range((WINDOW[1] - WINDOW[0]).days + 1))
KEY_COLUMNS = ("gauge_id", "target_date_label")
OBS_COLUMNS = (*KEY_COLUMNS, "discharge_ft3_s_text", "discharge_qc")
PRED_COLUMNS = (*KEY_COLUMNS, *(f"{arm}_{field}_mm_day" for arm in SLOTS for field in ("raw", "zero_floor")))
KEY_SHA = "43fcbbd49aa0faae691b2205b1500bd81a48462fbc1270b4707869fd5a95ae16"
PRIMARY = (("E2", "E1"), ("E4", "E3"))
SECONDARY = (("E1", "B1"), ("E2", "B2"), ("E3", "B1"), ("E4", "B2"),
             *((arm, "regional_reference") for arm in SLOTS[3:]),
             ("E3", "E1"), ("E4", "E2"))
INTERACTION = "(E4-E3)-(E2-E1)"
CONTRASTS = tuple(f"{a}-{b}" for a, b in (*PRIMARY, *SECONDARY)) + (INTERACTION,)
PEAK_METRICS = ("peak_abs_error_mm_day", "peak_signed_error_mm_day",
                "peak_timing_abs_days", "peak_timing_signed_days")
DAILY_METRICS = ("MAE", "RMSE", "PBIAS", "NSE", "KGE2009")
SEASONS = ("DJF", "MAM", "JJA", "SON")
DRAWS, SEED = 2000, 20261209


def load_predictions(path, gauges, stricter, *, dates=DAYS, expected_sha=KEY_SHA):
    """Check exact order, calendar, clipping and key bytes."""
    gauges = sorted(gauges)
    keys = ((gauge, day.isoformat()) for gauge in gauges for day in dates)
    stream_hash = sha256((",".join(KEY_COLUMNS) + "\n").encode())
    values = np.empty((len(gauges) * len(dates), len(SLOTS) * 2))
    with path.open(newline="", encoding="ascii") as source:
        reader = csv.reader(source, strict=True)
        require(tuple(next(reader)) == PRED_COLUMNS, "Locked prediction schema differs.")
        for i, (gauge, label) in enumerate(keys):
            row = next(reader, ())
            require(len(row) == len(PRED_COLUMNS) and row[:2] == [gauge, label],
                    "Unexpected, duplicate or missing locked prediction key.")
            stream_hash.update(f"{gauge},{label}\n".encode())
            values[i] = tuple(map(float, row[2:]))
        require(next(reader, None) is None, "Unexpected trailing locked prediction key.")
    require(stream_hash.hexdigest() == expected_sha and np.isfinite(values).all(), "Prediction keys or values differ.")
    require(np.array_equal(np.maximum(values[:, ::2], 0.0), values[:, 1::2]), "Prediction clipping differs.")
    require(set(stricter) <= set(gauges), "Stricter cohort falls outside the locked population.")
    return dict(zip(gauges, values.reshape(len(gauges), len(dates), len(SLOTS), 2), strict=True))


def load_observations(path, gauges):
    observed = {g: {} for g in gauges}
    with path.open(newline="", encoding="ascii") as source:
        reader = csv.reader(source, strict=True)
        require(tuple(next(reader)) == OBS_COLUMNS, "Windowed observation schema differs.")
        for gauge, label, flow, quality in reader:
            day = date.fromisoformat(label)
            require(gauge in observed and WINDOW[0] <= day <= WINDOW[1] and day not in observed[gauge]
                    and label == day.isoformat(), "Ambiguous, out-of-window or unapproved scoring observation.")
            observed[gauge][day] = (flow, quality)
    return observed


def observation(record, area):
    if record is None:
        return "unmatched_observation_date", None
    flow, quality = record
    if quality == "M" or flow == "":
        return "missing_discharge", None
    try:
        value = float(flow)
    except ValueError:
        return "invalid_discharge", None
    if not isfinite(value) or value < 0:
        return "invalid_discharge", None
    if quality not in ("A", "A:e"):
        return "unsupported_quality_flag", None
    depth = discharge_depth(value, area)
    require(isfinite(depth) and depth >= 0, "Approved discharge depth is not finite and nonnegative.")
    return "eligible_observed_discharge", depth


def selections(observed):
    """Apply approved minima, retaining primary threshold and windows for A-only."""
    coverage = rules.scoring_support(observed)
    threshold = coverage["observed_Q95_mm_day"]
    high = {day for day, item in observed.items() if threshold is not None and item.depth > threshold}
    complete, n_censored = rules.event_windows(observed, high)
    groups = []
    for day in sorted(high):
        if not groups or (day - groups[-1][-1] != DAY and
                          (day - groups[-1][-1] != 2 * DAY or day - DAY not in observed)):
            groups.append([])
        groups[-1].append(day)
    classified = []
    for high_days in groups:
        event = rules.EventWindow(high_days[0] - DAY, high_days[-1] + DAY)
        missing = [label for label in event.labels() if label not in observed]
        part = {"event_first": event.first.isoformat(), "event_last": event.last.isoformat(),
                "exceedance_days": len(high_days), "missing_or_ineligible_dates": " ".join(map(str, missing)),
                "primary_event_status": "complete" if not missing else
                ("censored_window_boundary" if any(d < WINDOW[0] or d > WINDOW[1] for d in missing)
                 else "censored_missing_or_ineligible_day"),
                "A_only_event_status": "complete" if not missing and all(
                    observed[d].quality == "A" for d in event.labels()) else
                ("excluded_estimated_day" if not missing else "censored_primary")}
        classified.append((event, part))
    require([event for event, row in classified if row["primary_event_status"] == "complete"] == complete
            and len(classified) - len(complete) == n_censored, "Event support differs from the frozen implementation.")
    return coverage, high, classified


def daily_metrics(values, flow, support):
    output = {}
    for start in range(0, len(SLOTS), len(baseline.ARMS)):
        slots = SLOTS[start:start + len(baseline.ARMS)]
        indices = range(start + 1, start + 1 + len(slots))
        columns = [0, *indices, *([indices[-1]] * (len(baseline.ARMS) - len(slots)))]
        raw = baseline.model_metrics(values[:, columns], flow, support)
        for name, arm in zip(slots, baseline.ARMS):
            output[name] = {field: raw[f"{arm}_{field}"] for metric in DAILY_METRICS
                            for field in (metric, f"{metric}_status")}
    return output


def contrasts(errors):
    slot = {arm: errors[:, i] for i, arm in enumerate(SLOTS)}
    result = [slot[a] - slot[b] for a, b in (*PRIMARY, *SECONDARY)]
    result.append((slot["E4"] - slot["E3"]) - (slot["E2"] - slot["E1"]))
    return np.column_stack(result)


def paired_intervals(parts, days, *, draws=DRAWS, seed=SEED):
    """One group/block draw for all error contrasts on the same fixed case set."""
    layout, n_blocks = block_layout({WINDOW}, days)
    _, width = layout[WINDOW]
    counts = np.zeros((len(parts), n_blocks))
    sums = np.zeros((len(parts), n_blocks, len(CONTRASTS)))
    groups = sorted({meta["group_id"] for meta, _, _ in parts})
    for i, (_, dates, delta) in enumerate(parts):
        index = np.array([(day - WINDOW[0]).days // days for day in dates], dtype=int)
        require(all(WINDOW[0] <= day <= WINDOW[1] for day in dates) and (index < width).all()
                and len(dates) == len(delta) > 0, "Invalid paired resampling cases.")
        counts[i] = np.bincount(index, minlength=width)
        for j in range(len(CONTRASTS)):
            sums[i, :, j] = np.bincount(index, weights=delta[:, j], minlength=width)
    supported_blocks = int(np.count_nonzero(counts.sum(axis=0)))
    point = (sums.sum(axis=1) / counts.sum(axis=1)[:, None]).mean(axis=0) if parts else [None] * len(CONTRASTS)
    common = {"block_days": days, "scored_basins": len(parts), "contributing_groups": len(groups),
              "observed_cases": int(counts.sum()), "supported_blocks": supported_blocks, "requested_draws": draws,
              "valid_draws": 0, "seed": seed, "interval_interpretation": "pointwise"}
    if len(groups) < 10 or supported_blocks < 8:
        reason = "too_few_connectivity_groups" if len(groups) < 10 else "too_few_supported_blocks"
        return [{**common, "contrast": name, "point": p, "ci_2_5": None, "ci_97_5": None, "status": reason}
                for name, p in zip(CONTRASTS, point, strict=True)]
    rng = np.random.default_rng(seed)
    group_mass = rng.multinomial(len(groups), np.repeat(1 / len(groups), len(groups)), size=draws)
    gauge_mass = group_mass[:, [groups.index(meta["group_id"]) for meta, _, _ in parts]]
    block_draws = rng.multinomial(width, np.repeat(1 / width, width), size=draws)
    n_cases = block_draws @ counts.T
    valid = np.all((n_cases > 0) | (gauge_mass == 0), axis=1)
    n_valid = int(valid.sum())
    result = []
    for j, name in enumerate(CONTRASTS):
        delta = block_draws @ sums[:, :, j].T
        by_basin = np.divide(delta, n_cases, out=np.zeros_like(delta), where=n_cases > 0)
        values = ((gauge_mass * by_basin).sum(axis=1) / gauge_mass.sum(axis=1))[valid]
        low, high = np.quantile(values, [0.025, 0.975]) if n_valid >= 1900 else (None, None)
        result.append({**common, "contrast": name, "point": point[j], "ci_2_5": low, "ci_97_5": high,
                       "valid_draws": n_valid, "status": "defined" if n_valid >= 1900 else "insufficient_valid_draws"})
    return result


def write_csv(path, rows, columns=()):
    rows = list(rows)
    fields = tuple(dict.fromkeys((*columns, *(field for row in rows for field in row))))
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def negative_diagnostics(raw, observed=None):
    negatives = raw[raw < 0]
    counts = {"prediction_rows": len(raw), "raw_negative_count": len(negatives),
              "raw_negative_fraction": len(negatives) / len(raw) if len(raw) else None,
              "raw_min_mm_day": float(raw.min()) if len(raw) else None,
              "negative_mean_magnitude_mm_day": float(-negatives.mean()) if len(negatives) else None,
              "negative_max_magnitude_mm_day": float(-negatives.min()) if len(negatives) else None}
    if observed is not None:
        counts["raw_MAE_mm_day"] = float(np.abs(raw - observed).mean()) if len(raw) else None
        counts["clipped_MAE_mm_day"] = float(np.abs(np.maximum(raw, 0) - observed).mean()) if len(raw) else None
        counts["MAE_decrease_due_to_clipping_mm_day"] = float(-negatives.sum() / len(raw)) if len(raw) else None
    return counts


def event_scores(event, observed, predicted, ordinal, metadata):
    labels = tuple(event.labels())
    positions = [ordinal[day] for day in labels]
    obs = np.array([observed[day].depth for day in labels])
    values = predicted[positions, :, 1]
    first = int(np.argmax(obs))
    model_positions = np.argmax(values, axis=0)
    peaks = values[model_positions, np.arange(len(SLOTS))]
    errors = peaks - obs[first]
    timing = model_positions - first
    metrics = np.column_stack((np.abs(errors), errors, np.abs(timing), timing))
    shared = {**metadata, "event_first": str(labels[0]), "event_last": str(labels[-1]),
              "observed_peak_date": str(labels[first]), "observed_peak_mm_day": float(obs[first])}
    rows = [{**shared, "slot": arm, "predicted_peak_date": str(labels[model_positions[i]]),
             "predicted_peak_mm_day": float(peaks[i]), **dict(zip(PEAK_METRICS, metrics[i], strict=True))}
            for i, arm in enumerate(SLOTS)]
    return labels[first], metrics, rows


def summaries(basin_rows):
    grouped = defaultdict(list)
    for row in basin_rows:
        key = row["population"], row["quality"], row["flow"], row["slot"]
        grouped[(*key, "all_strata")].append(row)
        grouped[(*key, row["stratum"])].append(row)
    for (population, quality, flow, arm, stratum), rows in sorted(grouped.items()):
        meta = {"population": population, "quality": quality, "flow": flow, "slot": arm, "stratum": stratum}
        for metric in (*DAILY_METRICS, *PEAK_METRICS):
            contributed = [r for r in rows if r[metric] is not None]
            values = [r[metric] for r in contributed]
            yield {**meta, "metric": metric, "equal_basin_mean": float(np.mean(values)) if values else None,
                   "basin_median": float(np.median(values)) if values else None,
                   "basin_q25": float(np.quantile(values, .25)) if values else None,
                   "basin_q75": float(np.quantile(values, .75)) if values else None,
                   "basins": len(contributed), "population_basins": len(rows),
                   "groups": len({r["group_id"] for r in contributed}),
                   "observed_basin_days": sum(r["available_basin_days"] for r in contributed),
                   "complete_events": sum(r["complete_events"] for r in contributed),
                   "negative_basins": sum(v < 0 for v in values),
                   "status": "defined" if values else "unsupported_all_basins"}


def score(predictions, observations, population, stricter, output, *, dates=DAYS, figures=None):
    """Compute scores for frozen cohorts and masks after the broker verification."""
    observed_per_gauge, basin_rows, peak_rows, coverage, event_inventory = {}, [], [], [], []
    neg_rows, basin_deltas, matched = [], [], []
    parts = defaultdict(list)
    counts = Counter()
    ordinal = {d: i for i, d in enumerate(dates)}
    for gauge, predicted in sorted(predictions.items()):
        meta = population[gauge]
        area = meta["daymet_header_area_m2"]
        require(isfinite(area) and area > 0, "Pinned Daymet header area is invalid.")
        obs = {}
        inventory = []
        for day in dates:
            record = observations[gauge].get(day)
            status, depth = observation(record, area)
            flow, quality = record or ("", "")
            if depth is not None:
                obs[day] = rules.Observation(depth, quality)
            time = {"target_year": day.year, "season": SEASONS[(day.month % 12) // 3]}
            counts[gauge, day.year, time["season"], meta["stratum"], status, quality] += 1
            inventory.append({"gauge_id": gauge, "target_date_label": str(day), **time, "stratum": meta["stratum"],
                              "group_id": meta["group_id"], "stricter_spatial_subset": gauge in stricter,
                              "daymet_header_area_m2": area, "discharge_ft3_s_text": flow, "discharge_qc": quality,
                              "observation_status": status, "observed_depth_mm_day": depth, "A_only": quality == "A" and depth is not None})
        observed_per_gauge[gauge] = obs
        support, high, windows = selections(obs)
        matched.extend({**row, "primary_strict_high_flow": day in high} for day, row in zip(dates, inventory, strict=True))
        coverage.append({**meta, **support, "reference_first_eligible_date": str(min(obs)) if obs else None,
                         "reference_last_eligible_date": str(max(obs)) if obs else None,
                         "locked_predictor_keys": len(dates), "stricter_spatial_subset": gauge in stricter,
                         "zero_flow_primary_days": sum(item.depth == 0 for item in obs.values()),
                         "estimated_primary_days": sum(item.quality == "A:e" for item in obs.values())})
        event_inventory.extend({"gauge_id": gauge, "group_id": meta["group_id"], "stratum": meta["stratum"], **row}
                               for _, row in windows)
        for j, arm in enumerate(SLOTS):
            neg_rows.append({"population": "primary", "gauge_id": gauge, "stratum": meta["stratum"], "slot": arm,
                             "quality": "predictor_keys", "flow": "all_flow",
                             **negative_diagnostics(predicted[:, j, 0])})
            if gauge in stricter:
                neg_rows.append({**neg_rows[-1], "population": "stricter"})
        for quality, chosen in (("primary", set(obs)), ("A_only", {d for d, item in obs.items() if item.quality == "A"})):
            for flow, days in (("all_flow", tuple(sorted(chosen))), ("high_flow", tuple(sorted(chosen & high)))):
                if flow == "all_flow":
                    support_code = "supported" if len(days) >= rules.MIN_ERROR_DAYS else "insufficient_dates"
                else:
                    support_code = support[f"{quality}_high_flow_support"]
                indices = [ordinal[day] for day in days]
                actual = np.array([obs[day].depth for day in days])
                observed_sum = float(actual.sum()) if len(actual) else None
                variance = float(actual.var()) if len(actual) else None
                clipped = predicted[indices, :, 1]
                values = np.column_stack((actual, clipped))
                metrics_by_slot = daily_metrics(values, flow, support_code)
                error = np.abs(clipped - actual[:, None])
                delta = contrasts(error)
                event_dates, event_values = [], []
                for event, info in (windows if flow == "high_flow" else []):
                    if info["primary_event_status" if quality == "primary" else "A_only_event_status"] == "complete":
                        peak_date, metrics, event_rows = event_scores(
                            event, obs, predicted, ordinal,
                            {"gauge_id": gauge, "group_id": meta["group_id"], "stratum": meta["stratum"],
                             "stricter_spatial_subset": gauge in stricter, "quality": quality,
                             "score_support": support_code})
                        peak_rows.extend(event_rows)
                        event_dates.append(peak_date)
                        event_values.append(metrics)
                events = np.array(event_values).reshape(-1, len(SLOTS), len(PEAK_METRICS))
                for cohort in (("primary", "stricter") if gauge in stricter else ("primary",)):
                    case_meta = {"gauge_id": gauge, "group_id": meta["group_id"], "stratum": meta["stratum"],
                                 "population": cohort, "quality": quality, "flow": flow}
                    if support_code == "supported":
                        parts[cohort, quality, flow, "MAE"].append((case_meta, days, delta))
                        if flow == "high_flow":
                            for metric in (PEAK_METRICS[0], PEAK_METRICS[2]):
                                j = PEAK_METRICS.index(metric)
                                parts[cohort, quality, flow, metric].append((case_meta, event_dates, contrasts(events[:, :, j])))
                    for j, contrast in enumerate(CONTRASTS):
                        basin_deltas.append({**case_meta, "contrast": contrast, "observed_basin_days": len(days),
                                             "MAE_difference_mm_day": float(delta[:, j].mean()) if support_code == "supported" else None,
                                             "status": support_code})
                    for j, arm in enumerate(SLOTS):
                        status = support_code if flow == "high_flow" else "high_flow_scope_only"
                        basin_rows.append({**case_meta, "slot": arm, "available_basin_days": len(days),
                                           "observed_sum_mm_day": observed_sum, "observed_variance": variance,
                                           "complete_events": len(events), "support": support_code,
                                           **metrics_by_slot[arm],
                                           **{metric: float(events[:, j, k].mean()) if len(events) and status == "supported" else None
                                              for k, metric in enumerate(PEAK_METRICS)},
                                           **{f"{metric}_status": "defined" if len(events) and status == "supported" else status
                                              for metric in PEAK_METRICS}})
                        neg_rows.append({**case_meta, "slot": arm, **negative_diagnostics(predicted[indices, j, 0], actual)})
    uncertainty = []
    for cohort in ("primary", "stricter"):
        for quality in ("primary", "A_only"):
            for flow in ("all_flow", "high_flow"):
                for metric in (("MAE", *[PEAK_METRICS[i] for i in (0, 2)]) if flow == "high_flow" else ("MAE",)):
                    for days in (30, 60):
                        for row in paired_intervals(parts[cohort, quality, flow, metric], days):
                            if metric != "MAE" and row["contrast"] not in CONTRASTS[:len(PRIMARY)]:
                                continue
                            primary = ((cohort, quality, metric) == ("primary", "primary", "MAE") and
                                       row["contrast"] in CONTRASTS[:len(PRIMARY)])
                            uncertainty.append({"population": cohort, "quality": quality, "flow": flow,
                                                "metric": metric, "hypothesis": "primary" if primary else "secondary_or_sensitivity", **row})
    scope_deltas = defaultdict(list)
    for row in basin_deltas:
        key = row["population"], row["quality"], row["flow"], row["contrast"]
        if row["MAE_difference_mm_day"] is not None:
            scope_deltas[key].append(row)
    for row in uncertainty:
        key = row["population"], row["quality"], row["flow"], row["contrast"]
        matched_delta = [item["MAE_difference_mm_day"] for item in scope_deltas[key]] if row["metric"] == "MAE" else []
        row.update(basins_negative=sum(v < 0 for v in matched_delta) if matched_delta else None,
                   basins_positive=sum(v > 0 for v in matched_delta) if matched_delta else None,
                   basins_equal=sum(v == 0 for v in matched_delta) if matched_delta else None,
                   basin_median=float(np.median(matched_delta)) if matched_delta else None,
                   basin_q25=float(np.quantile(matched_delta, .25)) if matched_delta else None,
                   basin_q75=float(np.quantile(matched_delta, .75)) if matched_delta else None)
    comparison = list(summaries(basin_rows))
    exclusion_columns = ("gauge_id", "target_year", "season", "stratum", "observation_status", "discharge_qc", "locked_keys")
    for name, rows, columns in (
        ("matched_scoring_inventory", matched, ()),
        ("exclusion_and_coverage", [dict(zip(exclusion_columns, (*k, n), strict=True)) for k, n in sorted(counts.items())], exclusion_columns),
        ("high_flow_support", coverage, ()),
        ("event_inventory", event_inventory, ("gauge_id", "event_first", "event_last")),
        ("peak_event_scores", peak_rows, ("gauge_id", "event_first", "event_last", "slot")),
        ("basin_metrics", basin_rows, ()),
        ("seven_configuration_comparison", [row for row in comparison if row["stratum"] == "all_strata"], ()),
        ("hydroclimatic_metrics", [row for row in comparison if row["stratum"] != "all_strata"], ()),
        ("basin_MAE_contrasts", basin_deltas, ()),
        ("primary_contrasts", [row for row in uncertainty if row["hypothesis"] == "primary" and row["block_days"] == 30], ()),
        ("secondary_contrasts", [row for row in uncertainty if row["block_days"] == 30 and row["population"] == row["quality"] == "primary"
                                 and row["hypothesis"] != "primary"], ()),
        ("paired_uncertainty_and_sensitivity", uncertainty, ()),
        ("raw_negative_and_clipping", neg_rows, ()),
    ):
        write_csv(output / f"{name}.csv", rows, columns)
    if figures:
        figures(output, dates, predictions, observed_per_gauge, population, peak_rows)
    total = Counter()
    for (_, _, _, _, status, quality), count in counts.items():
        total[status] += count
        if status == "eligible_observed_discharge":
            total[f"eligible_{quality}"] += count
    return {"locked_keys": len(matched), "matched_observations": total["eligible_observed_discharge"],
            "observation_flow": dict(total), "basins": len(predictions), "stricter_basins": len(stricter),
            "primary_contrasts": [row for row in uncertainty if row["hypothesis"] == "primary" and row["block_days"] == 30],
            "event_support": {"primary_complete_total": sum(r["primary_event_status"] == "complete" for r in event_inventory),
                              "primary_censored_total": sum(r["primary_event_status"] != "complete" for r in event_inventory),
                              "A_only_complete_total": sum(r["A_only_event_status"] == "complete" for r in event_inventory)}}
