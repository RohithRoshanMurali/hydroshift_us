"""Descriptive, development-only HydroShift-US diagnostics."""

import csv
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import chain, groupby
from math import fsum, isfinite

from src.data.multiyear_coverage import HISTORY_LENGTHS
from src.data.static_predictors import gauge_key, index_static

DAY = timedelta(days=1)
RAIN = ("daymet_precip_mm", "pardig_right_mm")
WEATHER = ("daymet_tmin_c", "daymet_tmax_c", "daymet_srad_w_m2", "daymet_vp_pa")
STATICS = ("elev_mean", "slope_mean")
FLOW = "flow_depth_mm_day_using_daymet_area"
WET_DAY_MM = 1.0
QUALITY_STATES = ("A", "A:e", "M", "absent_source_row")
SPATIAL_FIELDS = (
    "area_gages2_km2", "area_geospa_fabric_km2", "forcing_header_area_km2",
    "pardig_polygon_area_km2", "fabric_minus_gages2_percent_of_gages2",
    "pardig_intersected_cells", "pardig_maximum_cell_weight",
    "pardig_geometry_grid_coverage_fraction", "small_basin_or_dominant_cell_diagnostic",
    "pardig_outlet_covered", "pardig_outlet_distance_m",
)
QUANTILES = {"p05": 0.05, "p25": 0.25, "p50": 0.50, "p75": 0.75, "p95": 0.95, "p99": 0.99}


@dataclass(frozen=True, slots=True)
class BasinDay:
    label: date
    weather: dict
    observed_flow: float | None
    flow_state: str
    target_state: str
    history_days: int


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as source:
        yield from csv.DictReader(source)


def gauge_rows(rows):
    indexed = {}
    for row in rows:
        key = gauge_key(row["gauge_id"])
        require(key not in indexed, f"Duplicate gauge in metadata: {key}.")
        indexed[key] = row
    return indexed


def load_cohort(paths, contract):
    """Verify fixed membership before opening the development daily table."""
    manifest = json.loads(paths["development_manifest"].read_bytes())
    groups = json.loads(paths["connectivity"].read_bytes())["groups"]
    protected = json.loads(paths["protected_groups"].read_bytes())["groups"]
    enrolled = gauge_rows(manifest["proposed"])
    eligibility = gauge_rows(read_csv(paths["eligibility"]))
    spatial = gauge_rows(read_csv(paths["spatial_support"]))
    require(not manifest["stage04_split_frozen"]
            and len(groups) == contract["connectivity_groups"]
            and len(protected) == contract["protected_groups"]
            and protected.keys() <= groups.keys(), "The baseline group inventory changed.")
    require(len(enrolled) == contract["development_gauges"]
            and enrolled.keys() == eligibility.keys() == spatial.keys(),
            "Development metadata disagree on gauge coverage.")
    static = index_static(read_csv(paths["static_table"]), STATICS, enrolled)
    for gauge, row in eligibility.items():
        group = row["group_id"]
        require((group, row["stratum"]) == (enrolled[gauge]["group_id"], enrolled[gauge]["stratum"])
                and group not in protected and gauge in groups[group]["members"]
                and row["dataset_membership"] == "retained_development",
                f"Unexpected development or protected group assignment for {gauge}.")
        require(all(isfinite(float(value)) for value in static[gauge].values()),
                f"Static features must be finite for {gauge}.")
        require(row["area_definition_disagreement_over_10_percent"]
                == spatial[gauge]["fabric_vs_gages2_over_10_percent"], f"Area flags disagree for {gauge}.")
    held = {g for g, row in eligibility.items() if row["spatial_support_status"] == "provisional_primary_hold"}
    flagged = {g for g, row in eligibility.items() if row["area_definition_disagreement_over_10_percent"] == "True"}
    require(held == set(contract["primary_holds"]) and flagged - held == set(contract["additional_area_flags"]),
            "Primary holds or Population B area exclusions changed.")
    scopes = {"all_30": set(enrolled), "population_A": set(enrolled) - held,
              "population_B": set(enrolled) - held - flagged}
    return eligibility, spatial, static, scopes


def flow_value(value, flag, row_present):
    if flag in ("A", "A:e"):
        require(row_present == "True" and value != "", "A usable flow flag requires a source value.")
        depth = float(value)
        require(isfinite(depth) and depth >= 0, "Observed depth must be finite and nonnegative.")
        return depth, flag
    require(value == "" and (flag, row_present) in (("M", "True"), ("", "False")),
            "A missing discharge value or source-row marker conflicts with its flag.")
    return None, flag or "absent_source_row"


def load_days(path, eligibility, static, first, last):
    """Check the daily calendar and matched coverage using the pinned derivative only."""
    days = {}
    for gauge, records in groupby(read_csv(path), key=lambda row: gauge_key(row["gauge_id"])):
        require(gauge in eligibility and gauge not in days, f"Unexpected or repeated gauge block: {gauge}.")
        basin = []
        for i, row in enumerate(records):
            label = first + i * DAY
            target = label + DAY
            require(label <= last and row["date_label"] == label.isoformat()
                    and row["target_date_label"] == target.isoformat(), f"Invalid calendar at {gauge} {label}.")
            weather = {field: float(row[field]) for field in (*RAIN, *WEATHER)}
            require(all(map(isfinite, weather.values())) and min(weather[name] for name in RAIN) >= 0
                    and row["daymet_weather_complete"] == row["common_rain_available"] == "True",
                    f"Missing common weather or precipitation at {gauge} {label}.")
            require(int(row["common_utc_history_days"]) == i + 1
                    and all(row[name] == static[gauge][name] for name in STATICS),
                    f"Common weather history or static values disagree at {gauge} {label}.")
            flow, flow_state = flow_value(row[FLOW], row["discharge_qc"], row["discharge_row_present"])
            target_value = None
            target_state = "outside_study_period"
            if target <= last:
                target_value, target_state = flow_value(row["target_flow_depth_mm_day"], row["target_discharge_qc"],
                                                       row["target_discharge_present"])
            require(row["target_within_block"] == str(target <= last)
                    and all(row[field] == str(target_value is not None)
                            for field in ("eligible_daymet", "eligible_pardig_right_mm", "eligible_within_block")),
                    f"The paired eligibility mask disagrees at {gauge} {label}.")
            if basin:
                previous_target = basin[-1].target_state
                require(previous_target == flow_state and previous_depth == flow,
                        f"The previous row does not point to the observed successor at {gauge} {label}.")
            previous_depth = target_value
            basin.append(BasinDay(label, weather, flow, flow_state, target_state, i + 1))
        require(len(basin) == (last - first).days + 1, f"Truncated daily coverage at {gauge}.")
        days[gauge] = basin
    require(days.keys() == eligibility.keys(), "Daily gauges differ from the authorized manifest.")
    return days


def linear_quantile(ordered, probability):
    """Type 7 sample quantile. The input is sorted in increasing order."""
    if not ordered:
        return None
    index = (len(ordered) - 1) * probability
    left = int(index)
    return ordered[left] + (index - left) * (ordered[min(left + 1, len(ordered) - 1)] - ordered[left])


def describe(values):
    ordered = sorted(x for x in values if x is not None)
    if not ordered:
        return dict(n=0, zero_days=0, mean=None, minimum=None, **dict.fromkeys(QUANTILES), maximum=None)
    return {
        "n": len(ordered), "zero_days": ordered.count(0), "mean": fsum(ordered) / len(ordered),
        "minimum": ordered[0], **{k: linear_quantile(ordered, p) for k, p in QUANTILES.items()},
        "maximum": ordered[-1],
    }


def paired_rain(rows):
    signed, wet = [], Counter()
    for row in rows:
        left, right = (row.weather[name] for name in RAIN)
        signed.append(right - left)
        wet[left >= WET_DAY_MM, right >= WET_DAY_MM] += 1
    return {
        "paired_days": len(signed),
        "wet_both": wet[True, True], "wet_daymet_only": wet[True, False],
        "wet_pardig_only": wet[False, True], "below_wet_threshold_both": wet[False, False],
        "mean_pardig_minus_daymet_mm": fsum(signed) / len(signed),
        "mean_absolute_source_difference_mm": fsum(map(abs, signed)) / len(signed),
    }


def coverage(rows):
    """Keep target quality, observed zero flow, and weather history as distinct quantities."""
    observed = Counter(row.flow_state for row in rows)
    targets = Counter(row.target_state for row in rows)
    eligible = [row for row in rows if row.target_state in ("A", "A:e")]
    return {
        "basin_days": len(rows), "observed_flow_days": observed["A"] + observed["A:e"],
        "observed_zero_flow_days": sum(row.observed_flow == 0 for row in rows),
        **{f"observed_{flag}_days": observed[flag] for flag in QUALITY_STATES},
        "within_period_target_candidates": len(rows) - targets["outside_study_period"],
        "target_outside_study_period": targets["outside_study_period"],
        "source_eligible_pairs": len(eligible),
        **{f"target_{flag}_days": targets[flag] for flag in QUALITY_STATES},
        **{f"weather_days_with_{n}d_history": sum(row.history_days >= n for row in rows) for n in HISTORY_LENGTHS},
        **{f"eligible_pairs_with_{n}d_history": sum(row.history_days >= n for row in eligible) for n in HISTORY_LENGTHS},
    }


def for_variable(rows, field):
    if field == FLOW:
        return (row.observed_flow for row in rows)
    return (row.weather[field] for row in rows)


def extremes(rows, field):
    dated = [(row.label, value) for row, value in zip(rows, for_variable(rows, field), strict=True)
             if value is not None]
    ordered = sorted(value for _, value in dated)
    if not ordered:
        return dict(valid_days=0, p95=None, above_p95_days=0, tied_at_p95_days=0,
                    maximum=None, first_maximum_label=None, maximum_days=0)
    p95 = linear_quantile(ordered, 0.95)
    peak = ordered[-1]
    return {
        "valid_days": len(ordered), "p95": p95,
        "above_p95_days": sum(value > p95 for value in ordered),
        "tied_at_p95_days": ordered.count(p95), "maximum": peak,
        "first_maximum_label": next(day.isoformat() for day, value in dated if value == peak),
        "maximum_days": ordered.count(peak),
    }


def period_rows(gauge, rows):
    seasons = ("DJF", "MAM", "JJA", "SON")
    periods = defaultdict(list)
    for row in rows:
        periods["calendar_year", str(row.label.year)].append(row)
        periods["season_pooled_across_years", seasons[(row.label.month % 12) // 3]].append(row)
    for (kind, label), subset in sorted(periods.items()):
        record = {"gauge_id": gauge, "period_type": kind, "period_label": label, "basin_days": len(subset)}
        for field in (*RAIN, *WEATHER, FLOW):
            stats = describe(for_variable(subset, field))
            for name in ("n", "mean", "p50", "p95"):
                record[f"{field}_{name}"] = stats[name]
        yield record


def target_year_rows(gauge, rows):
    years = defaultdict(Counter)
    for row in rows:
        if row.target_state != "outside_study_period":
            counts = years[(row.label + DAY).year]
            counts[row.target_state] += 1
            if row.target_state in ("A", "A:e"):
                for n in HISTORY_LENGTHS:
                    counts[f"eligible_{n}d"] += row.history_days >= n
    for year, counts in sorted(years.items()):
        yield {"gauge_id": gauge, "target_year": year,
               "within_period_target_candidates": sum(counts[flag] for flag in QUALITY_STATES),
               **{f"target_{flag}_days": counts[flag] for flag in QUALITY_STATES},
               **{f"eligible_pairs_with_{n}d_history": counts[f"eligible_{n}d"] for n in HISTORY_LENGTHS}}


def profile(days, eligibility, spatial, static, scopes):
    tables = {name: [] for name in ("distributions", "paired_rain", "period_profiles", "extremes",
                                   "gauge_coverage", "target_year_coverage", "cohort_support")}

    def distributions(level, label, rows):
        key = {"level": level, "label": label}
        for field in (*RAIN, *WEATHER, FLOW):
            tables["distributions"].append({**key, "variable": field, **describe(for_variable(rows, field))})
        tables["paired_rain"].append({**key, **paired_rain(rows)})

    for gauge, rows in sorted(days.items()):
        meta = eligibility[gauge]
        counts = coverage(rows)
        missing = counts["target_M_days"] + counts["target_absent_source_row_days"]
        require(missing == int(meta["source_missing_targets"])
                and counts["source_eligible_pairs"] == int(meta["source_eligible_pairs"]),
                f"Counts disagree with the Stage 03 manifest for {gauge}.")
        tables["gauge_coverage"].append({
            "gauge_id": gauge, "group_id": meta["group_id"], "stratum": meta["stratum"],
            "population_A": gauge in scopes["population_A"], "population_B": gauge in scopes["population_B"],
            "hold_reason": meta["spatial_support_hold_reason"],
            "area_flag": meta["area_definition_disagreement_over_10_percent"],
            **static[gauge], **{name: spatial[gauge][name] for name in SPATIAL_FIELDS}, **counts,
        })
        distributions("gauge", gauge, rows)
        tables["period_profiles"].extend(period_rows(gauge, rows))
        tables["target_year_coverage"].extend(target_year_rows(gauge, rows))
        for field in (*RAIN, FLOW):
            tables["extremes"].append({"gauge_id": gauge, "variable": field, **extremes(rows, field)})

    for scope, members in scopes.items():
        by_stratum = defaultdict(list)
        for gauge in sorted(members):
            by_stratum[eligibility[gauge]["stratum"]].append(gauge)
        rows = list(chain.from_iterable(days[g] for g in sorted(members)))
        distributions("population", scope, rows)
        for stratum, gauges in (("all_strata", sorted(members)), *sorted(by_stratum.items())):
            subset = list(chain.from_iterable(days[g] for g in gauges))
            tables["cohort_support"].append({
                "population": scope, "stratum": stratum, "gauges": len(gauges),
                "groups": len({eligibility[g]["group_id"] for g in gauges}), **coverage(subset),
            })
            if stratum != "all_strata":
                distributions("population_stratum", f"{scope}/{stratum}", subset)
    return tables
