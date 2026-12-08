"""Outcome-free catchment labeling, group construction and deterministic sampling."""

from collections import Counter, defaultdict
from hashlib import sha256
from math import fsum, isfinite


SEED = 20261208
STRATA = ("wet_maritime", "snow_dominated_mountain", "semi_arid", "humid_lowland", "continental_or_mixed")
FIELDS = ("gauge_lat", "gauge_lon", "elev_mean", "slope_mean", "area_geospa_fabric", "area_gages2",
          "p_mean", "p_seasonality", "frac_snow", "low_prec_freq")
RANK_FIELDS = ("area_geospa_fabric", "elev_mean", "p_mean", "frac_snow", "p_seasonality",
               "low_prec_freq", "gauge_lat", "gauge_lon")
MATERIAL_OVERLAP = 0.05
NESTING_OVERLAP = 0.95


def metadata_errors(row):
    if any(row[key] is None or not isfinite(row[key]) for key in FIELDS):
        return ["missing_or_nonfinite_selection_metadata"]
    errors = []
    if not (24 <= row["gauge_lat"] <= 50 and -126 <= row["gauge_lon"] <= -65):
        errors.append("outlet_outside_contiguous_us_geometry_envelope")
    if min(row["area_gages2"], row["area_geospa_fabric"], row["p_mean"]) <= 0 or row["slope_mean"] < 0:
        errors.append("invalid_area_precipitation_or_slope")
    if not 0 <= row["frac_snow"] <= 1 or not 0 <= row["low_prec_freq"] <= 366:
        errors.append("invalid_snow_or_dry_frequency")
    return errors


def classify(row):
    if metadata_errors(row):
        return None
    lon, lat, elevation = (row[key] for key in ("gauge_lon", "gauge_lat", "elev_mean"))
    rain, phase, snow, dry = (row[key] for key in ("p_mean", "p_seasonality", "frac_snow", "low_prec_freq"))
    if snow >= 0.45 and elevation >= 1200:
        return "snow_dominated_mountain"
    if lon <= -120 and lat >= 40 and rain >= 3.5 and phase <= -0.20 and snow < 0.35:
        return "wet_maritime"
    if rain <= 2 and dry >= 270 and snow < 0.35:
        return "semi_arid"
    if elevation <= 250 and rain >= 3.4 and snow < 0.10 and lon >= -100 and lat <= 39:
        return "humid_lowland"
    return "continental_or_mixed"


def region(row):
    lat, lon = row["gauge_lat"], row["gauge_lon"]
    if lat is None or lon is None:
        return "location_unavailable"
    if lon < -120:
        return "pacific_west"
    if lon < -102:
        return "intermountain_north" if lat >= 37 else "intermountain_south"
    if lon < -90:
        return "central_plains"
    if lon < -78:
        return "central_east_north" if lat >= 37 else "central_east_south"
    return "atlantic_east"


def components(ids, edges):
    links = {key: set() for key in ids}
    for a, b in edges:
        links[a].add(b)
        links[b].add(a)
    groups = {}
    remaining = set(links)
    for station in sorted(links):
        if station not in remaining:
            continue
        remaining.remove(station)
        stack = [station]
        members = []
        while stack:
            gauge = stack.pop()
            members.append(gauge)
            neighbors = links[gauge] & remaining
            remaining.difference_update(neighbors)
            stack.extend(neighbors)
        groups[f"camels_{min(members)}"] = sorted(members)
    return groups


def edges_at(pairs, threshold=MATERIAL_OVERLAP):
    return [tuple(row["gauges"]) for row in pairs
            if row["smaller_overlap_fraction"] >= threshold or row["outlet_overlap_link"]
            or row["network_directions"]]


def rank_vectors(rows):
    ranks = defaultdict(list)
    for field in RANK_FIELDS:
        ordered = sorted((row[field], gauge) for gauge, row in rows.items() if not metadata_errors(row))
        positions = defaultdict(list)
        for i, (value, _) in enumerate(ordered):
            positions[value].append(i)
        for value, gauge in ordered:
            ranks[gauge].append(fsum(positions[value]) / len(positions[value]) / max(1, len(ordered) - 1))
    return dict(ranks)


def choose_development(rows, groups, eligible, existing, *, goal=30, per_stratum=6, seed=SEED):
    by_gauge = {gauge: key for key, members in groups.items() for gauge in members}
    vectors = rank_vectors(rows)
    selected = sorted(existing)
    used = {by_gauge[gauge] for gauge in existing}
    eligible_groups = defaultdict(set)
    for gauge in sorted(eligible):
        eligible_groups[rows[gauge]["stratum"]].add(by_gauge[gauge])
    reserved = {label: min(per_stratum, len(eligible_groups[label] - used)) for label in STRATA}
    counts = Counter(rows[gauge]["stratum"] for gauge in selected)
    rationale = [{"gauge_id": gauge, "stratum": rows[gauge]["stratum"], "reason": "existing_development_gauge",
                  "group_id": by_gauge[gauge]} for gauge in selected]
    remaining = set(eligible) - set(existing)

    def valid(gauge):
        group = by_gauge[gauge]
        if group in used:
            return False
        return all(len(eligible_groups[label] - used - {group}) >= reserved[label] for label in STRATA)

    def candidate(label):
        options = [gauge for gauge in remaining if rows[gauge]["stratum"] == label and valid(gauge)]
        if not options:
            return None
        reference = [gauge for gauge in selected if rows[gauge]["stratum"] == label and gauge in vectors] or selected

        def score(gauge):
            distances = [fsum((a - b) ** 2 for a, b in zip(vectors[gauge], vectors[other], strict=True))
                         for other in reference if other in vectors]
            tie = sha256(f"{seed}:{gauge}".encode()).hexdigest()
            return min(distances, default=0), tie

        gauge = max(options, key=score)
        return gauge, score(gauge)[0]

    while len(selected) < goal:
        underrepresented = sorted(STRATA, key=lambda label: (counts[label] >= per_stratum, counts[label], STRATA.index(label)))
        available = [(label, result) for label in underrepresented if (result := candidate(label)) is not None]
        if not available:
            break
        label, (gauge, distance) = available[0]
        counts[label] += 1
        selected.append(gauge)
        remaining.remove(gauge)
        used.add(by_gauge[gauge])
        rationale.append({"gauge_id": gauge, "stratum": label, "reason": "stratified_maximin_metadata",
                          "group_id": by_gauge[gauge], "nearest_selected_squared_rank_distance": distance})
    return rationale, used, reserved


def choose_trial(rationale, existing, size=5):
    additions = [entry for entry in rationale if entry["gauge_id"] not in existing]
    selected = []
    for label in STRATA:
        entry = next((value for value in additions if value["stratum"] == label), None)
        if entry is not None:
            selected.append(entry["gauge_id"])
    remainder = [entry["gauge_id"] for entry in additions if entry["gauge_id"] not in selected]
    return (selected + remainder)[:size]
