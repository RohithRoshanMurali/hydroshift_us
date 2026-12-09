"""Derive the two approved inner partitions within each frozen outer-training role."""

from collections import Counter, defaultdict
from datetime import date

from src.data import development_profile as eda
from src.evaluation import baseline_splits as splits
from src.models.development_baselines import role_keys


def spatial_buckets(rows, count):
    by_group = defaultdict(list)
    for row in rows:
        by_group[row["group_id"]].append(row)
    strata = {group: min(members, key=lambda row: row["gauge_id"])["stratum"]
              for group, members in by_group.items()}
    stratum_sizes = [Counter() for _ in range(count)]
    sizes = [0] * count
    buckets = {}
    for group in sorted(by_group, key=lambda group: (strata[group], group)):
        stratum = strata[group]
        bucket = min(range(count), key=lambda i: (stratum_sizes[i][stratum], sizes[i], i))
        size = len(by_group[group])
        stratum_sizes[bucket][stratum] += size
        sizes[bucket] += size
        buckets[group] = bucket
    return buckets


def clipped_role(row, first, last, role, inner, bucket, history):
    """Intersect a requested inner interval with its parent's role and predictor support."""
    outer_first, outer_last = splits.target_window(row)
    first, last = max(first, outer_first), min(last, outer_last)
    if first > last:
        return None
    predictor_first = predictor_last = None
    count = 0
    if int(row["predictor_keys"]):
        start = max(first, date.fromisoformat(row["predictor_target_first"]))
        end = min(last, date.fromisoformat(row["predictor_target_last"]))
        if start <= end:
            predictor_first, predictor_last = start.isoformat(), end.isoformat()
            count = (end - start).days + 1
    return {
        **row, "inner": inner, "role": role, "spatial_bucket": bucket,
        "target_first": first.isoformat(), "target_last": last.isoformat(),
        "predictor_target_first": predictor_first, "predictor_target_last": predictor_last,
        "predictor_keys": count,
        "earliest_weather_date": (start - history * eda.DAY).isoformat() if count else None,
        "latest_weather_date": (end - eda.DAY).isoformat() if count else None,
    }


def inner_partitions(outer_training, eligible_gauges, rule, history):
    """Use the frozen group algorithm and last two outer-training years."""
    eda.require(bool(outer_training), "An outer fold has no training role.")
    parents = sorted(outer_training, key=lambda row: row["gauge_id"])
    design = parents[0]["design"]
    spatial = design in ("spatial", "combined")
    temporal = design in ("temporal", "combined")
    eligible = [row for row in parents if row["gauge_id"] in eligible_gauges]
    buckets = spatial_buckets(eligible, rule["spatial_buckets"]) if spatial else {}
    outer_last = max(splits.target_window(row)[1] for row in parents)
    eda.require(not temporal or (outer_last.month, outer_last.day) == (12, 31),
                "A chronological outer training role must end on 31 December.")
    partitions = {}
    for index, (held_bucket, offset) in enumerate(zip(rule["held_buckets"], rule["validation_year_offsets"],
                                                     strict=True), start=1):
        inner = f"I{index}"
        year = outer_last.year + offset
        roles = {"train": [], "validation": []}
        for row in eligible:
            first, last = splits.target_window(row)
            bucket = buckets.get(row["group_id"])
            if not spatial or bucket != held_bucket:
                train_last = date(year - 1, 12, 31) if temporal else last
                train = clipped_role(row, first, train_last, "train", inner, bucket, history)
                if train:
                    roles["train"].append(train)
            if not spatial or bucket == held_bucket:
                val_first, val_last = (date(year, 1, 1), date(year, 12, 31)) if temporal else (first, last)
                validation = clipped_role(row, val_first, val_last, "validation", inner, bucket, history)
                if validation:
                    roles["validation"].append(validation)
        partitions[inner] = roles
    return partitions


def verify_partition(roles, outer_training, outer_validation, protected, history):
    """Check membership per fit. Inner training folds may legitimately overlap."""
    by_gauge = {row["gauge_id"]: row for row in outer_training}
    outer_keys, holdout_keys = set(role_keys(outer_training)), set(role_keys(outer_validation))
    train, validation = roles["train"], roles["validation"]
    eda.require(all(row["role"] == role for role, rows in roles.items() for row in rows),
                "An inner role row is filed under the wrong assignment.")
    for row in (*train, *validation):
        gauge = row["gauge_id"]
        parent = by_gauge.get(gauge)
        eda.require(parent is not None and row["group_id"] not in protected
                    and all(row[field] == parent[field] for field in ("group_id", "stratum", "design", "fold"))
                    and parent["target_first"] <= row["target_first"] <= row["target_last"] <= parent["target_last"],
                    f"Inner assignment leaves the outer training role for {gauge}.")
        if int(row["predictor_keys"]):
            p_first = date.fromisoformat(row["predictor_target_first"])
            p_last = date.fromisoformat(row["predictor_target_last"])
            eda.require(row["earliest_weather_date"] == (p_first - history * eda.DAY).isoformat()
                        and row["latest_weather_date"] == (p_last - eda.DAY).isoformat(),
                        f"Inner weather cutoff differs from the frozen 90 labels for {gauge}.")
    train_keys, validation_keys = role_keys(train), role_keys(validation)
    train_set, validation_set = set(train_keys), set(validation_keys)
    inside = train_set | validation_set
    eda.require(train_set.isdisjoint(validation_set) and inside <= outer_keys and inside.isdisjoint(holdout_keys),
                "Nested train/validation keys overlap or escape the outer-training mask.")
    design = outer_training[0]["design"]
    if design in ("spatial", "combined"):
        eda.require({row["group_id"] for row in train}.isdisjoint(row["group_id"] for row in validation),
                    "A nested training and validation connectivity group overlaps.")
    if design in ("temporal", "combined") and train and validation:
        eda.require(max(row["target_last"] for row in train) < min(row["target_first"] for row in validation),
                    "Nested training target dates do not precede validation.")
    return train_keys, validation_keys


def partition_support(keys, observations, minimum):
    train_keys, validation_keys = keys
    train_cases = [key for key in train_keys if key in observations]
    val_gauges = Counter(key[0] for key in validation_keys if key in observations)
    admitted = [key for key in validation_keys if key in observations and val_gauges[key[0]] >= minimum]
    return train_cases, admitted, val_gauges
