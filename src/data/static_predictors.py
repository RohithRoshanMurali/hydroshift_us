"""A strict, side-effect-free contract for a proposed many-to-one static join."""

import re
from itertools import zip_longest


def gauge_key(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{8}", value) is None:
        raise ValueError(f"Expected an eight-character gauge ID, got {value!r}.")
    return value


def index_static(rows, feature_names, expected_gauges):
    """Require one row per authorized gauge and an exact feature schema."""
    fields = {"gauge_id", *feature_names}
    expected = {gauge_key(gauge) for gauge in expected_gauges}
    indexed = {}
    for row in rows:
        if set(row) != fields:
            raise ValueError("Static schema differs from the approved feature list.")
        gauge = gauge_key(row["gauge_id"])
        if gauge in indexed:
            raise ValueError(f"Duplicate static gauge ID: {gauge}.")
        indexed[gauge] = {name: row[name] for name in feature_names}
    if indexed.keys() != expected:
        raise ValueError(f"Unmatched static gauge IDs, missing={sorted(expected - indexed.keys())}, "
                         f"unexpected={sorted(indexed.keys() - expected)}.")
    return indexed


def attach_static(daily_rows, static_rows, feature_names, expected_gauges):
    """Return derived rows in input order and preserve null values."""
    features = tuple(feature_names)
    if len(set(features)) != len(features) or {"gauge_id", "date_label"} & set(features):
        raise ValueError("Static feature names must be unique and cannot contain join keys.")
    indexed = index_static(static_rows, features, expected_gauges)
    daily_keys = set()
    daily_gauges = set()
    derived = []
    for original in daily_rows:
        gauge = gauge_key(original["gauge_id"])
        key = gauge, original["date_label"]
        if key in daily_keys or gauge not in indexed:
            raise ValueError(f"Duplicate or unmatched daily key: {key}.")
        if original.keys() & indexed[gauge].keys():
            raise ValueError(f"Static field collides with the daily schema at {key}.")
        daily_keys.add(key)
        daily_gauges.add(gauge)
        derived.append({**original, **indexed[gauge]})
    if daily_gauges != indexed.keys():
        raise ValueError("The derived table would omit approved gauges.")
    return derived


def assert_same_static(left_rows, right_rows, feature_names):
    """Check ordered case keys and approved static fields across two source arms."""
    fields = ("gauge_id", "date_label", *feature_names)
    for left, right in zip_longest(left_rows, right_rows):
        if left is None or right is None or any(
            key not in left or key not in right or left[key] != right[key] for key in fields
        ):
            raise ValueError("The two precipitation arms differ in case keys or static inputs.")
