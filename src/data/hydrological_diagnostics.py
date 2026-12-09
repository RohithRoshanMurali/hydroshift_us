"""Matched rainfall–runoff associations on retrospective calendar labels."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from math import fsum, isfinite
from statistics import StatisticsError, correlation, median

from src.data import development_profile as eda

LAGS = (1, 2, 3, 5, 7, 14)
ACCUMULATION_DAYS = (3, 7, 14, 30)
HISTORY_DAYS = max(ACCUMULATION_DAYS)
ANTECEDENT_DAYS = 7
FEATURE_WINDOWS = {
    **{f"daily_lag_{lag}d": (lag, lag) for lag in LAGS},
    **{f"sum_{n}d_through_issue": (1, n) for n in ACCUMULATION_DAYS},
    "prior_7d_excluding_issue": (2, ANTECEDENT_DAYS + 1),
}
SEASONS = ("DJF", "MAM", "JJA", "SON")
TEMPERATURE_STATES = ("at_or_below_freezing", "spans_freezing", "above_freezing")
TEMPERATURE_ORDER_FLAG = "tmin_above_tmax"
TMIN, TMAX = eda.WEATHER[:2]
SWE_FIELD = "daymet_swe_mm"
SNOW_STATES = ("zero_swe_both_days", "swe_declined", "positive_swe_without_decline")
MIN_CORRELATION_DAYS = 30


@dataclass(frozen=True, slots=True)
class ProcessCase:
    target_label: date
    flow: float
    high_flow: bool
    quality: str
    temperature_state: str
    snow_state: str
    rain: dict


def load_swe(path, days):
    """Read archived Daymet SWE for descriptive snow diagnostics only."""
    for_gauge = {gauge: [] for gauge in days}
    with_records = ((gauge, row) for gauge, basin in days.items() for row in basin)
    for (gauge, row), source in zip(with_records, eda.read_csv(path), strict=True):
        eda.require((source["gauge_id"], source["date_label"]) == (gauge, row.label.isoformat()),
                    "Diagnostic SWE keys differ from the accepted weather calendar.")
        value = float(source[SWE_FIELD])
        eda.require(isfinite(value) and value >= 0, f"Invalid diagnostic SWE at {gauge} {row.label}.")
        for_gauge[gauge].append(value)
    return for_gauge


def temperature_state(weather):
    minimum, maximum = weather[TMIN], weather[TMAX]
    if minimum > maximum:
        return TEMPERATURE_ORDER_FLAG
    if maximum <= 0:
        return "at_or_below_freezing"
    if minimum <= 0:
        return "spans_freezing"
    return "above_freezing"


def snow_state(previous_swe, issue_swe):
    if previous_swe == issue_swe == 0:
        return "zero_swe_both_days"
    if issue_swe < previous_swe:
        return "swe_declined"
    return "positive_swe_without_decline"


def rain_descriptors(series, target_index):
    """Both window boundaries are positive offsets back from the target label."""
    return {
        feature: fsum(series[target_index - oldest : target_index - newest + 1])
        for feature, (newest, oldest) in FEATURE_WINDOWS.items()
    }


def matched_cases(basin, swe, high_threshold):
    """Retain one shared case per target once at least 30 past weather labels are available."""
    eda.require(len(basin) == len(swe), "SWE and weather calendars differ.")
    rain = {field: [row.weather[field] for row in basin] for field in eda.RAIN}
    for i in range(HISTORY_DAYS, len(basin)):
        issue, target = basin[i - 1], basin[i]
        eda.require(issue.label + eda.DAY == target.label, "Unexpected gap between issue and target.")
        if issue.history_days < HISTORY_DAYS or target.observed_flow is None:
            continue
        yield ProcessCase(
            target.label, target.observed_flow, target.observed_flow > high_threshold, target.flow_state,
            temperature_state(issue.weather), snow_state(swe[i - 2], swe[i - 1]),
            {source: rain_descriptors(rain[source], i) for source in eda.RAIN},
        )


def temperature_order_flags(gauge, basin, cases):
    matched_targets = {case.target_label for case in cases}
    for row in basin:
        if temperature_state(row.weather) == TEMPERATURE_ORDER_FLAG:
            target_label = row.label + eda.DAY
            yield {
                "gauge_id": gauge, "issue_date_label": row.label.isoformat(),
                "next_date_label": target_label.isoformat(), "matched_target": target_label in matched_targets,
                TMIN: row.weather[TMIN], TMAX: row.weather[TMAX],
            }


def midranks(values):
    ranks = [0.0] * len(values)
    ordered = sorted(range(len(values)), key=values.__getitem__)
    first_rank = 1
    for _, ties in groupby(ordered, key=values.__getitem__):
        indices = list(ties)
        rank = first_rank + (len(indices) - 1) / 2
        for i in indices:
            ranks[i] = rank
        first_rank += len(indices)
    return ranks


def rank_correlation(x, ranked_flow):
    if len(x) < MIN_CORRELATION_DAYS:
        return None
    try:
        return correlation(midranks(x), ranked_flow)
    except StatisticsError:
        return None


def flow_context(cases):
    count = len(cases)
    high = sum(case.high_flow for case in cases)
    return {
        "target_days": count, "estimated_target_days": sum(case.quality == "A:e" for case in cases),
        "issue_temperature_order_flag_days": sum(case.temperature_state == TEMPERATURE_ORDER_FLAG for case in cases),
        "zero_flow_days": sum(case.flow == 0 for case in cases),
        "median_flow_mm_day": median(case.flow for case in cases) if cases else None,
        "high_flow_days": high, "high_flow_fraction": high / count if count else None,
    }


def associations(cases, features):
    ranked_flow = midranks([case.flow for case in cases])
    results = {}
    for feature in features:
        left, right = (rank_correlation([case.rain[source][feature] for case in cases], ranked_flow)
                       for source in eda.RAIN)
        results[feature] = {
            "daymet_spearman": left, "pardig_spearman": right,
            "pardig_minus_daymet_spearman": right - left if left is not None and right is not None else None,
        }
    return results


def high_flow_rain_context(cases):
    high = [case for case in cases if case.high_flow]
    wet = Counter(tuple(case.rain[source]["daily_lag_1d"] >= eda.WET_DAY_MM for source in eda.RAIN)
                  for case in high)
    result = {
        "high_days_both_wet": wet[True, True], "high_days_daymet_only_wet": wet[True, False],
        "high_days_pardig_only_wet": wet[False, True], "high_days_neither_wet": wet[False, False],
    }
    for feature in ("daily_lag_1d", "prior_7d_excluding_issue", "sum_30d_through_issue"):
        for source, label in zip(eda.RAIN, ("daymet", "pardig"), strict=True):
            result[f"all_days_median_{label}_{feature}_mm"] = (
                median(case.rain[source][feature] for case in cases) if cases else None)
            result[f"high_days_median_{label}_{feature}_mm"] = (
                median(case.rain[source][feature] for case in high) if high else None)
    return result


def association_summary(rows, scopes):
    summaries = []
    for population, gauges in scopes.items():
        grouped = defaultdict(list)
        for row in rows:
            if row["gauge_id"] in gauges:
                grouped["all_strata", row["target_season"], row["feature"]].append(row)
                grouped[row["stratum"], row["target_season"], row["feature"]].append(row)
        for (stratum, season, feature), group in sorted(grouped.items()):
            paired = [r for r in group if r["pardig_minus_daymet_spearman"] is not None]
            stats = eda.describe(r["pardig_minus_daymet_spearman"] for r in paired)
            summaries.append({
                "population": population, "stratum": stratum, "target_season": season, "feature": feature,
                "gauges": len(group), "gauges_with_both_correlations": len(paired),
                "target_days_in_paired_gauges": sum(r["target_days"] for r in paired),
                "median_daymet_spearman": median(r["daymet_spearman"] for r in paired) if paired else None,
                "median_pardig_spearman": median(r["pardig_spearman"] for r in paired) if paired else None,
                "median_paired_difference": stats["p50"],
                "p25_paired_difference": stats["p25"], "p75_paired_difference": stats["p75"],
            })
    return summaries


def diagnose(days, swe, eligibility, scopes, high_thresholds):
    tables = {name: [] for name in ("rain_runoff_associations", "association_summary", "temperature_response",
                                   "snow_context", "high_flow_context")}
    flagged = []
    for gauge, basin in sorted(days.items()):
        cases = list(matched_cases(basin, swe[gauge], high_thresholds[gauge]))
        flagged.extend(temperature_order_flags(gauge, basin, cases))
        by_season = {season: [] for season in SEASONS}
        for case in cases:
            by_season[SEASONS[(case.target_label.month % 12) // 3]].append(case)
        for season, subset in (("all_seasons", cases), *by_season.items()):
            key = {"gauge_id": gauge, "stratum": eligibility[gauge]["stratum"], "target_season": season,
                   "population_A": gauge in scopes["population_A"], "population_B": gauge in scopes["population_B"]}
            context = flow_context(subset)
            for feature, correlations in associations(subset, FEATURE_WINDOWS).items():
                tables["rain_runoff_associations"].append({**key, "feature": feature, **context, **correlations})
            tables["high_flow_context"].append({
                **key, "observed_flow_p95_mm_day": high_thresholds[gauge], **context, **high_flow_rain_context(subset),
            })
            for state in TEMPERATURE_STATES:
                selected = [case for case in subset if case.temperature_state == state]
                for feature, correlations in associations(selected, ("daily_lag_1d", "prior_7d_excluding_issue")).items():
                    tables["temperature_response"].append({
                        **key, "issue_temperature_state": state, "feature": feature,
                        **flow_context(selected), **correlations,
                    })
            for state in SNOW_STATES:
                selected = [case for case in subset if case.snow_state == state]
                context = flow_context(selected)
                tables["snow_context"].append({
                    **key, "swe_state_from_t_minus_1_to_t": state, **context,
                    "issue_days_with_valid_temperature_order": len(selected) - context["issue_temperature_order_flag_days"],
                    "issue_days_above_freezing": sum(case.temperature_state == "above_freezing" for case in selected),
                })
    tables["association_summary"] = association_summary(tables["rain_runoff_associations"], scopes)
    return tables, flagged
