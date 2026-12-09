"""Freeze one-factor Task 04.7 case calendars and audit target availability."""

from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from math import isfinite

from src.data import development_profile as eda
from src.evaluation import baseline_splits as baseline
from src.models.development_baselines import role_keys

PARDIG_VARIANTS = ("pardig_right_mm", "pardig_trapezoid_mm", "pardig_local_standard_mm")
QUALITY = ("A", "A:e")


def read_calendar(rows, gauges, first, last, rainfall_fields):
    """Read date support and quality flags. The prespecified masks use no flow values."""
    calendars = {gauge: [] for gauge in sorted(gauges)}
    for row in rows:
        gauge = row["gauge_id"]
        if gauge not in calendars:
            continue
        index = len(calendars[gauge])
        label = first + index * eda.DAY
        eda.require(label <= last and row["date_label"] == label.isoformat()
                    and row["target_date_label"] == (label + eda.DAY).isoformat(),
                    f"Invalid calendar at {gauge} {label}.")
        eda.require(row["daymet_weather_complete"] == "True"
                    and row["common_all_windows_history_days"] == str(index + 1),
                    f"Cached weather support differs for {gauge} {label}.")
        eda.require(all(row[field] != "" and isfinite(float(row[field])) and float(row[field]) >= 0
                        for field in rainfall_fields), f"Invalid cached rainfall support at {gauge} {label}.")
        flag = row["discharge_qc"]
        present = row["discharge_row_present"]
        eda.require((flag in (*QUALITY, "M") and present == "True") or (flag == "" and present == "False"),
                    f"Unexpected discharge quality or presence at {gauge} {label}.")
        calendars[gauge].append(flag)
    expected = (last - first).days + 1
    eda.require(all(len(record) == expected for record in calendars.values()), "A development weather calendar is incomplete.")
    return calendars


def role_at_history(row, first, history):
    """Use the existing fold target bounds with the required past weather length."""
    start, end = baseline.target_window(row)
    first_target = max(start, first + history * eda.DAY)
    count = max(0, (end - first_target).days + 1)
    return {
        **row, "predictor_target_first": first_target.isoformat() if count else "",
        "predictor_target_last": end.isoformat() if count else "",
        "predictor_keys": str(count),
        "earliest_weather_date": (first_target - history * eda.DAY).isoformat() if count else "",
        "latest_weather_date": (end - eda.DAY).isoformat() if count else "",
    }


def mask_roles(approved, masks, first):
    materialized = {}
    for name, spec in masks.items():
        eda.require(spec["population"] in ("A", "B"), f"Unapproved population in {name}.")
        roles = [role_at_history(row, first, spec["history_days"]) for row in approved
                 if spec["population"] == "A" or row["population_B_scoring_member"] == "True"]
        baseline.verify_isolation(roles)
        materialized[name] = roles
    eda.require(materialized["A90"] == approved, "The regenerated A90 mask changed the frozen role windows.")
    return materialized


def quality_audit(keys, calendar, first, checksums):
    counts = Counter()
    for gauge, target in keys:
        offset = (date.fromisoformat(target) - first).days
        eda.require(0 <= offset < len(calendar[gauge]), "A case date falls outside the audited calendar.")
        flag = calendar[gauge][offset]
        encoded = f"{gauge},{target}\n".encode()
        checksums["predictor"].update(encoded)
        counts[flag] += 1
        if flag in QUALITY:
            checksums["available"].update(encoded)
        if flag == "A":
            checksums["A_only"].update(encoded)
    return {
        "predictor_keys": len(keys), "A_days": counts["A"], "estimated_A_e_days": counts["A:e"],
        "unavailable_days": counts["M"] + counts[""],
    }


def audit_masks(masks, calendar, first):
    by_gauge, by_fold = [], []
    for name, roles in masks.items():
        aggregates = {}
        for row in roles:
            key = row["design"], row["fold"], row["role"]
            counter, hashes = aggregates.setdefault(
                key, (Counter(), {label: sha256() for label in ("predictor", "available", "A_only")})
            )
            counts = quality_audit(role_keys([row]), calendar, first, hashes)
            counter.update(counts)
            counter["gauges_in_role"] += 1
            significant = counts["A_days"] + counts["estimated_A_e_days"] > 0
            counter["gauges_with_available_labels"] += int(significant)
            counter["gauges_with_A_labels"] += int(counts["A_days"] > 0)
            counter["semi_arid_gauges_with_available_labels"] += int(significant and row["stratum"] == "semi_arid")
            by_gauge.append({
                "mask": name, **{f: row[f] for f in ("design", "fold", "role", "gauge_id", "stratum")}, **counts,
            })
        for (design, fold, role), (counter, hashes) in aggregates.items():
            by_fold.append({
                "mask": name, "design": design, "fold": fold, "role": role, **counter,
                **{f"{name}_key_sha256": digest.hexdigest() for name, digest in hashes.items()},
            })
    return by_gauge, by_fold


def verify_baseline_masks(fold_audit, baseline_fits, baseline_case_counts):
    expected = baseline.index_unique(baseline_fits, ("design", "fold"))
    groups = defaultdict(dict)
    for row in fold_audit:
        if row["mask"] == "A90":
            groups[row["design"], row["fold"]][row["role"]] = row
    eda.require(groups.keys() == expected.keys(), "The approved outer fold list changed.")
    scored_cases = Counter()
    for key, roles in groups.items():
        fit = expected[key]
        train, holdout = roles["train"], roles["validation"]
        eda.require(train["available_key_sha256"] == fit["training_key_sha256"]
                    and train["A_days"] + train["estimated_A_e_days"] == int(fit["training_scored_keys"]),
                    f"Baseline training mask differs for {key}.")
        eda.require(holdout["predictor_key_sha256"] == fit["prediction_key_sha256"]
                    and holdout["predictor_keys"] == int(fit["prediction_keys"]),
                    f"Baseline evaluation predictor mask differs for {key}.")
        scored_cases[key[0]] += holdout["A_days"] + holdout["estimated_A_e_days"]
    eda.require(dict(scored_cases) == baseline_case_counts, "Baseline matched evaluation counts changed.")
