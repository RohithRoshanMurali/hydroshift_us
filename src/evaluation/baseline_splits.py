"""Freeze development roles and predictor-only key coverage for Task 04.6."""

from collections import defaultdict
from datetime import date

from src.data import development_profile as eda
from src.evaluation import development_validation as validation

ROLE_KEY = ("design", "fold", "role", "gauge_id")
MASK_KEY = ("design", "fold", "population", "gauge_id")
ROLE_FIELDS = ("group_id", "stratum", "target_first", "target_last")


def index_unique(rows, fields):
    indexed = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        eda.require(key not in indexed, f"Duplicate development row: {key}.")
        indexed[key] = row
    return indexed


def target_window(row):
    return date.fromisoformat(row["target_first"]), date.fromisoformat(row["target_last"])


def freeze_roles(folds, eligibility, population_a, population_b):
    """Create the approved A assignments. Mark B membership for scoring only."""
    groups = {eligibility[gauge]["group_id"] for gauge in population_a}
    rows = []
    for fold in folds:
        roles = validation.role_groups(fold, groups)
        for role, dates in (("train", fold.training), ("validation", fold.validation)):
            for gauge in sorted(population_a):
                meta = eligibility[gauge]
                if meta["group_id"] in roles[role]:
                    rows.append({
                        "design": fold.design, "fold": fold.name, "role": role, "gauge_id": gauge,
                        "group_id": meta["group_id"], "stratum": meta["stratum"],
                        "target_first": dates[0].isoformat(), "target_last": dates[1].isoformat(),
                        "population_B_scoring_member": gauge in population_b,
                    })
    verify_isolation(rows)
    return rows


def verify_isolation(rows):
    """Check group roles and target-key disjointness within each outer fit."""
    index_unique(rows, ROLE_KEY)
    groups = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        groups[row["design"], row["fold"]][row["role"]][row["gauge_id"]] = row
    for (design, fold), roles in groups.items():
        eda.require(set(roles) == {"train", "validation"}, f"Missing or unexpected role in {fold}.")
        train, test = roles["train"], roles["validation"]
        if design in ("spatial", "combined"):
            train_groups = {row["group_id"] for row in train.values()}
            test_groups = {row["group_id"] for row in test.values()}
            eda.require(train_groups.isdisjoint(test_groups), f"Connectivity groups overlap in {fold}.")
        if design in ("temporal", "combined"):
            eda.require(max(row["target_last"] for row in train.values()) <
                        min(row["target_first"] for row in test.values()),
                        f"Chronological target windows overlap in {fold}.")
        for gauge in train.keys() & test.keys():
            train_first, train_last = target_window(train[gauge])
            test_first, test_last = target_window(test[gauge])
            eda.require(train_last < test_first or test_last < train_first,
                        f"Training and validation target keys overlap in {fold} for {gauge}.")


def verify_prior_roles(roles, prior):
    current = index_unique(roles, ROLE_KEY)
    expected = index_unique((row for row in prior if row["population"] == "population_A"), ROLE_KEY)
    eda.require(current.keys() == expected.keys(), "Frozen A roles differ from the approved design.")
    for key, row in current.items():
        eda.require(all(row[field] == expected[key][field] for field in ROLE_FIELDS),
                    f"Approved group, stratum or target bounds changed in {key}.")


def predictor_range(basin, interval, history):
    """Represent all common predictor-eligible keys as an audited inclusive interval."""
    first, last = interval
    targets = [row.label + eda.DAY for row in basin[:-1] if row.history_days >= history
               and first <= row.label + eda.DAY <= last]
    expected_start = max(first, basin[0].label + history * eda.DAY)
    expected_count = max(0, (last - expected_start).days + 1)
    eda.require(len(targets) == expected_count and
                all(target == expected_start + i * eda.DAY for i, target in enumerate(targets)),
                f"Incomplete paired predictor range from {first} to {last}.")
    return {
        "predictor_target_first": targets[0].isoformat() if targets else None,
        "predictor_target_last": targets[-1].isoformat() if targets else None,
        "predictor_keys": len(targets),
        "earliest_weather_date": (targets[0] - history * eda.DAY).isoformat() if targets else None,
        "latest_weather_date": (targets[-1] - eda.DAY).isoformat() if targets else None,
    }
