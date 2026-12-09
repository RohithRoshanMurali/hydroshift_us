"""Provisional validation-support checks on pinned development gauges."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from src.data import development_profile as eda

HISTORY_LENGTHS = (1, *eda.HISTORY_LENGTHS)
REFERENCE_HISTORY = 90
SPATIAL_FOLD_COUNT = 4
TEMPORAL_VALIDATION = (
    (date(2007, 1, 1), date(2009, 12, 31)),
    (date(2010, 1, 1), date(2012, 12, 31)),
    (date(2013, 1, 1), date(2014, 12, 31)),
)


@dataclass(frozen=True, slots=True)
class Fold:
    design: str
    name: str
    training: tuple[date, date]
    validation: tuple[date, date]
    held_groups: frozenset[str] = frozenset()


def group_folds(eligibility, population_a, population_b, n_folds=SPATIAL_FOLD_COUNT):
    """Assign whole groups using hydroclimatic labels and fixed membership only."""
    eda.require(population_b <= population_a, "Population B must be a subset of Population A.")
    members = defaultdict(list)
    for gauge in sorted(population_a):
        members[eligibility[gauge]["group_id"]].append(gauge)
    a_counts = {group: Counter(eligibility[g]["stratum"] for g in gauges) for group, gauges in members.items()}
    b_counts = {group: Counter(eligibility[g]["stratum"] for g in gauges if g in population_b)
                for group, gauges in members.items()}
    a_load = [Counter() for _ in range(n_folds)]
    b_load = [Counter() for _ in range(n_folds)]
    assigned = [set() for _ in range(n_folds)]
    ordered = sorted(members, key=lambda g: (-len(members[g]), -b_counts[g].total(), g))
    for group in ordered:
        fold = min(range(n_folds), key=lambda i: (
            sum(count * a_load[i][stratum] for stratum, count in a_counts[group].items()),
            sum(count * b_load[i][stratum] for stratum, count in b_counts[group].items()),
            a_load[i].total(), b_load[i].total(), i,
        ))
        assigned[fold].add(group)
        a_load[fold].update(a_counts[group])
        b_load[fold].update(b_counts[group])
    eda.require(all(assigned) and set.union(*assigned) == members.keys()
                and sum(map(len, assigned)) == len(members), "Spatial folds do not partition the development groups.")
    return tuple(frozenset(groups) for groups in assigned)


def candidate_folds(full, spatial, temporal_validation=TEMPORAL_VALIDATION):
    eda.require(all(full[0] < start <= last <= full[1] for start, last in temporal_validation)
                and all(left[1] + eda.DAY == right[0] for left, right in zip(temporal_validation, temporal_validation[1:])),
                "Proposed validation periods must be chronological, continuous and within development.")
    for i, held in enumerate(spatial, 1):
        yield Fold("spatial", f"S{i}", full, full, held)
    for i, window in enumerate(temporal_validation, 1):
        training = (full[0], window[0] - eda.DAY)
        yield Fold("temporal", f"T{i}", training, window)
        for j, held in enumerate(spatial, 1):
            yield Fold("combined", f"S{j}_T{i}", training, window, held)


def role_groups(fold, groups):
    if fold.design == "temporal":
        return {"train": groups, "validation": groups}
    validation = groups & fold.held_groups
    training = groups - validation
    eda.require(training and validation and training.isdisjoint(validation),
                f"Group isolation or representation failed in {fold.name}.")
    return {"train": training, "validation": validation}


def window_support(basin, window):
    """Count eligibility on target labels. Weather may precede the role window."""
    first, last = window
    dates = [(row.label + eda.DAY, row) for row in basin if first <= row.label + eda.DAY <= last]
    eda.require(len(dates) == (last - first).days + 1
                and all(target == first + i * eda.DAY for i, (target, _) in enumerate(dates))
                and all(row.target_state in eda.QUALITY_STATES for _, row in dates),
                f"Incomplete or invalid target calendar for {first} to {last}.")
    counts = Counter(row.target_state for _, row in dates)
    eligible = [(target, row) for target, row in dates if row.target_state in ("A", "A:e")]
    output = {
        "target_candidates": len(dates), "target_A": counts["A"], "target_A_estimated": counts["A:e"],
        "target_M": counts["M"], "target_absent_source_row": counts["absent_source_row"],
    }
    for length in HISTORY_LENGTHS:
        lookback = timedelta(days=length)
        matched = [(target, row) for target, row in eligible if row.history_days >= length]
        output[f"eligible_{length}d"] = len(matched)
        output[f"eligible_A_only_{length}d"] = sum(row.target_state == "A" for _, row in matched)
        output[f"eligible_{length}d_with_weather_before_role"] = sum(
            target - lookback < first for target, _ in matched
        )
    matched_dates = [target for target, row in eligible if row.history_days >= REFERENCE_HISTORY]
    return output, {
        "first_eligible_target_90d": matched_dates[0].isoformat() if matched_dates else None,
        "last_eligible_target_90d": matched_dates[-1].isoformat() if matched_dates else None,
    }


def summarize(rows, count_fields):
    return {
        "gauges": len(rows), "groups": len({row["group_id"] for row in rows}),
        "gauges_with_90d_support": sum(row["eligible_90d"] > 0 for row in rows),
        "gauges_with_90d_A_only_support": sum(row["eligible_A_only_90d"] > 0 for row in rows),
        **{field: sum(row[field] for row in rows) for field in count_fields},
    }


def support_tables(folds, days, eligibility, populations):
    tables = {name: [] for name in ("fold_gauge_support", "fold_support", "fold_stratum_support")}
    windows = {window for fold in folds for window in (fold.training, fold.validation)}
    all_gauges = set().union(*populations.values())
    coverage = {(gauge, window): window_support(days[gauge], window) for gauge in sorted(all_gauges)
                for window in sorted(windows)}
    count_fields = next(iter(coverage.values()))[0].keys()
    strata = sorted({eligibility[g]["stratum"] for g in all_gauges})
    for fold in folds:
        for population, gauges in populations.items():
            groups = {eligibility[g]["group_id"] for g in gauges}
            roles = role_groups(fold, groups)
            if fold.design in ("temporal", "combined"):
                eda.require(fold.training[1] < fold.validation[0], f"Target dates overlap in {fold.name}.")
            for role, window in (("train", fold.training), ("validation", fold.validation)):
                key = {"design": fold.design, "fold": fold.name, "population": population, "role": role,
                       "target_first": window[0].isoformat(), "target_last": window[1].isoformat()}
                rows = []
                for gauge in sorted(gauges):
                    meta = eligibility[gauge]
                    if meta["group_id"] not in roles[role]:
                        continue
                    counts, bounds = coverage[gauge, window]
                    rows.append({**key, "gauge_id": gauge, "group_id": meta["group_id"], "stratum": meta["stratum"],
                                 **counts, **bounds})
                tables["fold_gauge_support"].extend(rows)
                tables["fold_support"].append({**key, **summarize(rows, count_fields)})
                for stratum in strata:
                    filtered = [row for row in rows if row["stratum"] == stratum]
                    tables["fold_stratum_support"].append({**key, "stratum": stratum, **summarize(filtered, count_fields)})
    return tables
