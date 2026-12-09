"""Score fixed paired development predictions and summarize equal-basin results."""

from collections import defaultdict
from dataclasses import dataclass

from src.data import development_profile as eda
from src.evaluation import development_scoring as rules

ARMS = ("reference", "B1", "B2")
METRICS = ("MAE", "RMSE", "PBIAS", "NSE", "KGE2009", "peak_abs_error_mm_day",
           "peak_signed_error_mm_day", "peak_timing_abs_days", "peak_timing_signed_days")


@dataclass(frozen=True, slots=True)
class ScoreSlice:
    meta: dict
    window: tuple
    dates: tuple
    values: object
    peak_dates: tuple
    peaks: object
    support: str


def model_metrics(values, flow, support):
    import numpy as np

    result = {}
    for i, arm in enumerate(ARMS, 1):
        result.update({f"{arm}_{name}": None for name in METRICS})
        if support != "supported":
            for metric in METRICS[:5]:
                result[f"{arm}_{metric}_status"] = support
            continue
        observed, predicted = values[:, 0], values[:, i]
        error = predicted - observed
        squared = float(error @ error)
        total = float(observed.sum())
        result.update({
            f"{arm}_MAE": float(np.mean(np.abs(error))), f"{arm}_MAE_status": "defined",
            f"{arm}_RMSE": float(np.sqrt(squared / len(observed))), f"{arm}_RMSE_status": "defined",
            f"{arm}_PBIAS": 100 * float(error.sum()) / total if total > 0 else None,
            f"{arm}_PBIAS_status": "defined" if total > 0 else "zero_observed_sum",
        })
        unavailable = "high_flow_scope" if flow == "high_flow" else "insufficient_dates"
        result[f"{arm}_NSE_status"] = result[f"{arm}_KGE2009_status"] = unavailable
        if flow == "high_flow" or len(observed) < rules.MIN_EFFICIENCY_DAYS:
            continue
        if np.ptp(observed) == 0:
            result[f"{arm}_NSE_status"] = result[f"{arm}_KGE2009_status"] = "constant_observations"
            continue
        obs_centered = observed - observed.mean()
        obs_ss = float(obs_centered @ obs_centered)
        result[f"{arm}_NSE"] = 1 - squared / obs_ss
        result[f"{arm}_NSE_status"] = "defined"
        if np.ptp(predicted) == 0:
            result[f"{arm}_KGE2009_status"] = "constant_predictions"
            continue
        pred_centered = predicted - predicted.mean()
        pred_ss = float(pred_centered @ pred_centered)
        rho = float(np.clip((obs_centered @ pred_centered) / np.sqrt(obs_ss * pred_ss), -1, 1))
        variability = np.sqrt(pred_ss / obs_ss)
        bias = float(predicted.sum()) / total
        result[f"{arm}_KGE2009"] = 1 - float(np.sqrt((rho - 1)**2 + (variability - 1)**2 + (bias - 1)**2))
        result[f"{arm}_KGE2009_status"] = "defined"
    return result


def peak_records(meta, windows, lookup):
    """Match predicted and observed daily maxima inside the same event window."""
    for window in windows:
        labels = tuple(window.labels())
        obs_date = max(labels, key=lambda day: lookup[day][0])
        obs_peak = float(lookup[obs_date][0])
        row = {**meta, "event_first": window.first.isoformat(), "event_last": window.last.isoformat(),
               "observed_peak_date": obs_date.isoformat(), "observed_peak_mm_day": obs_peak}
        metrics = []
        for index, arm in enumerate(ARMS, 1):
            pred_date = max(labels, key=lambda day: lookup[day][index])
            pred_peak = float(lookup[pred_date][index])
            error, timing = pred_peak - obs_peak, (pred_date - obs_date).days
            metrics.append((abs(error), error, abs(timing), timing))
            row.update({f"{arm}_peak_date": pred_date.isoformat(), f"{arm}_peak_mm_day": pred_peak,
                        f"{arm}_peak_signed_error_mm_day": error, f"{arm}_peak_timing_signed_days": timing})
        yield row, obs_date, metrics


def score_basin_fold(meta, window, observations, predictions, coverage):
    """Build primary and A-only flow slices with common dates and events."""
    import numpy as np

    threshold = coverage["observed_Q95_mm_day"]
    high = {day for day, obs in observations.items() if threshold is not None and obs.depth > threshold}
    complete, _ = rules.event_windows(observations, high)
    lookup = {day: (obs.depth, *predictions[day]) for day, obs in observations.items()}
    scores, peaks = [], []
    for quality, dates in (("primary", set(lookup)),
                           ("A_only", {day for day, obs in observations.items() if obs.quality == "A"})):
        eda.require(dates <= lookup.keys(), "A quality subset falls outside the common observation dates.")
        all_dates = tuple(sorted(dates))
        support = "supported" if len(all_dates) >= rules.MIN_ERROR_DAYS else "insufficient_dates"
        scores.append(ScoreSlice({**meta, "quality": quality, "flow": "all_flow"}, window, all_dates,
                                 np.array([lookup[day] for day in all_dates]).reshape(-1, 4),
                                 (), np.empty((0, 3, 4)), support))
        high_dates = tuple(sorted(high & dates))
        high_support = coverage[f"{quality}_high_flow_support"]
        peak_dates, peak_values = [], []
        high_meta = {**meta, "quality": quality, "flow": "high_flow"}
        if high_support == "supported":
            eligible = [event for event in complete if all(day in dates for day in event.labels())]
            for row, peak_date, metrics in peak_records(high_meta, eligible, lookup):
                peaks.append(row)
                peak_dates.append(peak_date)
                peak_values.append(metrics)
        scores.append(ScoreSlice(high_meta, window, high_dates,
                                 np.array([lookup[day] for day in high_dates]).reshape(-1, 4),
                                 tuple(peak_dates), np.array(peak_values).reshape(-1, 3, 4), high_support))
    return scores, peaks


def basin_result(parts, fold_name):
    import numpy as np

    meta = {**parts[0].meta, "fold": fold_name}
    admitted = [p for p in parts if p.support == "supported"]
    reasons = sorted({p.support for p in parts if p.support != "supported"})
    status = "supported" if admitted else "|".join(reasons)
    dates = [day for part in admitted for day in part.dates]
    eda.require(len(set(dates)) == len(dates), f"Duplicate within-basin pooled validation dates for {meta}.")
    data = np.concatenate([p.values for p in admitted]) if admitted else np.empty((0, 4))
    row = {
        **meta, "available_days": sum(len(p.dates) for p in parts), "scored_days": len(data),
        "observed_zero_days": int(np.sum(data[:, 0] == 0)), "folds_admitted": len(admitted),
        "folds_considered": len(parts), "support_status": status, "omission_reasons": "|".join(reasons),
        **model_metrics(data, meta["flow"], status),
    }
    events = [p.peaks for p in admitted]
    event_total = sum(len(p) for p in events)
    if event_total:
        pooled = np.concatenate(events).mean(axis=0)
        for i, arm in enumerate(ARMS):
            for j, metric in enumerate(METRICS[5:]):
                row[f"{arm}_{metric}"] = float(pooled[i, j])
    row["complete_events_scored"] = event_total
    ref = row["reference_MAE"]
    row["delta_MAE_B2_minus_B1"] = row["B2_MAE"] - row["B1_MAE"] if ref is not None else None
    for arm in ("B1", "B2"):
        gain = ref - row[f"{arm}_MAE"] if ref is not None else None
        row[f"{arm}_gain_vs_reference"] = gain
        row[f"{arm}_percent_gain_vs_reference"] = 100 * gain / ref if ref else None
    return row


def equal_basin_summary(rows):
    from statistics import mean

    eda.require(len({row["gauge_id"] for row in rows}) == len(rows), "A basin has more than one vote.")
    supported = [r for r in rows if r["delta_MAE_B2_minus_B1"] is not None]
    delta = sorted(r["delta_MAE_B2_minus_B1"] for r in supported)
    result = {
        "basins": len(rows), "scored_basins": len(supported),
        "scored_groups": len({r["group_id"] for r in supported}),
        "scored_days": sum(r["scored_days"] for r in rows),
        "complete_events_scored": sum(r["complete_events_scored"] for r in rows),
        "delta_MAE_mean": mean(delta) if delta else None,
        "delta_MAE_median": eda.linear_quantile(delta, 0.5),
        "delta_MAE_q25": eda.linear_quantile(delta, 0.25), "delta_MAE_q75": eda.linear_quantile(delta, 0.75),
        "B2_MAE_improvements": sum(x < 0 for x in delta),
        "B2_MAE_deteriorations": sum(x > 0 for x in delta), "B2_MAE_ties": delta.count(0),
    }
    for metric in METRICS:
        common = [r for r in rows if all(r[f"{arm}_{metric}"] is not None for arm in ("B1", "B2"))]
        result[f"ridge_pair_{metric}_basins"] = len(common)
        for arm in ARMS:
            subset = rows if arm == "reference" else common
            values = [r[f"{arm}_{metric}"] for r in subset if r[f"{arm}_{metric}"] is not None]
            result[f"{arm}_{metric}_mean"] = mean(values) if values else None
            result[f"{arm}_{metric}_basins"] = len(values)
    for arm in ("B1", "B2"):
        gains = [r[f"{arm}_gain_vs_reference"] for r in supported]
        relative = [r[f"{arm}_percent_gain_vs_reference"] for r in supported
                    if r[f"{arm}_percent_gain_vs_reference"] is not None]
        result[f"{arm}_mean_gain_vs_reference"] = mean(gains) if gains else None
        result[f"{arm}_basins_improving_reference"] = sum(x > 0 for x in gains)
        result[f"{arm}_mean_percent_gain_vs_reference"] = mean(relative) if relative else None
    return result


def basin_tables(slices):
    pools = defaultdict(list)
    for part in slices:
        m = part.meta
        pools[m["design"], m["quality"], m["flow"], m["gauge_id"]].append(part)
    fold_rows = [basin_result([part], part.meta["fold"]) for part in slices]
    pooled_rows = [basin_result(parts, "pooled") for parts in pools.values()]
    windows = defaultdict(list)
    for part in slices:
        m = part.meta
        if m["design"] in ("combined", "temporal"):
            window = m["fold"].split("_")[-1]
            windows[m["design"], window, m["quality"], m["flow"], m["gauge_id"]].append(part)
    window_rows = [basin_result(parts, key[1]) for key, parts in windows.items()]
    return fold_rows, pooled_rows, window_rows


def summary_rows(rows, fields):
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row[field] for field in fields)
        groups[(*key, "A")].append(row)
        if row["population_B_scoring_member"]:
            groups[(*key, "B_subset")].append(row)
    return [{**dict(zip((*fields, "population"), key, strict=True)), **equal_basin_summary(group)}
            for key, group in sorted(groups.items())]
