"""Build matched daily predictors without accessing streamflow fields."""

from collections import Counter, defaultdict, deque
from datetime import date, timedelta
from math import fsum, isfinite

from colab_stage_03_multiyear_2000_2004 import DAYMET_FIELDS as MET_FIELDS
from stage_07_evidence_audit import require
from stage_07_metadata_plan import TARGET_FIRST, TARGET_LAST
from src.data import development_profile as eda
from src.data.multiyear_coverage import calendar_labels
from src.data.pilot_processing import CADENCE_MINUTES, MINUTES_PER_DAY, ORIGIN_DATE

DAYS = calendar_labels(ORIGIN_DATE, TARGET_LAST)
FRAME_COUNT = MINUTES_PER_DAY // CADENCE_MINUTES
DAYMET = (eda.RAIN[0], *eda.WEATHER)
DAYMET_FIELDS = ("Year", "Mnth", "Day", "Hr", "dayl(s)", "prcp(mm/day)", "srad(W/m2)", "swe(mm)",
                 "tmax(C)", "tmin(C)", "vp(Pa)")
WEATHER_FIELDS = (*eda.RAIN, *eda.WEATHER)
DAILY_FIELDS = ("gauge_id", "weather_date_label", *WEATHER_FIELDS, *eda.STATICS)
KEY_FIELDS = ("gauge_id", "target_date_label", "first_weather_date_label", "last_weather_date_label", "weather_row_start")
EXCLUSION_FIELDS = ("gauge_id", "target_date_label", "target_year", "target_season", "population",
                    "reason", "first_affected_weather_label", "last_affected_weather_label", "affected_days")
QUALITY_FIELDS = ("gauge_id", "weather_date_label", "weather_year", "weather_season", "daymet_source_hour",
                  "pardig_valid_right_frames", "pardig_minimum_valid_area_fraction", "missing_weather_fields")
HISTORY_DAYS = 90


def season(label):
    return ("DJF", "MAM", "JJA", "SON")[(label.month % 12) // 3]


def daymet_from_payload(data, days):
    """Check the archived field names and retain the five approved Daymet values."""
    lines = data.decode("ascii").splitlines()
    require(len(lines) >= 4 and tuple(lines[3].split()) == DAYMET_FIELDS, "Unrecognized Daymet forcing units.")
    area_m2 = float(lines[2])
    header = {"daymet_header_latitude": float(lines[0]), "daymet_header_elevation_m": float(lines[1]),
              "daymet_header_area_km2": area_m2 / 1e6 if isfinite(area_m2) and area_m2 > 0 else None}
    for name in ("daymet_header_latitude", "daymet_header_elevation_m"):
        if not isfinite(header[name]):
            header[name] = None
    keep = set(days)
    result = {}
    for line in lines[4:]:
        if not line.strip():
            continue
        year, month, day, hour, *fields = line.split()
        label = date(int(year), int(month), int(day))
        if label not in keep:
            continue
        require(label not in result and 0 <= int(hour) < 24, "Duplicate Daymet date or invalid source hour.")
        values = {}
        for field, value in zip(MET_FIELDS, map(float, fields), strict=True):
            if field in DAYMET:
                valid = isfinite(value) and value not in (-999, -9999) and (field.endswith("_c") or value >= 0)
                values[field] = value if valid else None
        result[label] = (int(hour), values)
    return header, result


def rainfall_products(geometry, keys, load_tile, days):
    """Aggregate each approved tile once and integrate the verified right endpoints."""
    import numpy as np

    requested = defaultdict(lambda: defaultdict(list))
    gauges = sorted(geometry)
    endpoint_count = len(days) * FRAME_COUNT
    for row, gauge in enumerate(gauges):
        feature = geometry[gauge]
        cells = feature["cell_weights"]
        coords = [(cell["latitude_index"], cell["longitude_index"]) for cell in cells]
        weights = [cell["weight"] for cell in cells]
        require(cells and len(set(coords)) == len(coords) and all(isfinite(w) and w > 0 for w in weights)
                and abs(fsum(weights) - 1) <= 1e-9 and abs(feature["coverage_fraction"] - 1) <= .001,
                "Frozen catchment weights or grid coverage differ.")
        for (lat, lon), weight in zip(coords, weights, strict=True):
            require(0 <= lat < 1801 and 0 <= lon < 3600, "Rainfall cell falls outside the source grid.")
            requested[f"precipitation/c/0/{lat//5}/{lon//5}"][lat % 5, lon % 5].append((row, weight))
    require(set(requested) == set(keys), "Requested rainfall tiles differ from the frozen scope.")
    shape = (len(gauges), endpoint_count)
    depth = np.zeros(shape, dtype=np.float64)
    invalid_area = np.zeros(shape, dtype=np.float64)
    complete = np.ones(shape, dtype=bool)
    decoded_bytes = 0
    for key, indices in sorted(requested.items()):
        tile = load_tile(key)
        require(tile.ndim == 3 and tile.shape[0] > endpoint_count and tile.shape[1:] == (5, 5),
                "Decoded rainfall shape is incompatible with the right-endpoint clock.")
        decoded_bytes += tile.nbytes
        for (lat, lon), destinations in sorted(indices.items()):
            # Archive index zero is the left endpoint. Each retained rate represents 15 minutes.
            rates = tile[1:endpoint_count + 1, lat, lon].astype(np.float64)
            good = np.isfinite(rates) & (rates >= 0)
            support = np.where(good, rates * (1000 * CADENCE_MINUTES / 60), 0)
            for row, weight in destinations:
                depth[row] += support * weight
                invalid_area[row] += (~good) * weight
                complete[row] &= good
        del tile
    calendar_shape = (len(gauges), len(days), FRAME_COUNT)
    count = complete.reshape(calendar_shape).sum(axis=2)
    area = np.clip(1 - invalid_area.reshape(calendar_shape).max(axis=2), 0, 1)
    daily = depth.reshape(calendar_shape).sum(axis=2)
    daily[count != FRAME_COUNT] = np.nan
    eligible = count == FRAME_COUNT
    require(np.isfinite(daily[eligible]).all() and (daily[eligible] >= 0).all()
            and (area[eligible] == 1).all(), "Complete rainfall intervals yielded invalid daily depths.")
    result = {
        gauge: [(None if not valid else float(value), int(n), float(fraction))
                for value, n, fraction, valid in zip(daily[i], count[i], area[i], eligible[i], strict=True)]
        for i, gauge in enumerate(gauges)
    }
    return result, {"tile_decodes": len(requested), "uncompressed_bytes": decoded_bytes,
                    "frames_per_weather_day": FRAME_COUNT, "verified_endpoints_used": endpoint_count}


def spatial_disposition(archived, header, geometry, previous_hold):
    polygon, gages2, fabric = (archived[name] for name in ("polygon_km2", "gages2_km2", "fabric_km2"))
    area = header["daymet_header_area_km2"]
    if area is None:
        polygon_gap = station_gap = physical_gap = None
    else:
        polygon_gap = (polygon - area) / area
        station_gap = (archived["archive_station_area_km2"] - area) / area
        physical_gap = (archived["archive_physical_area_km2"] - area) / area
    gages_gap = (fabric - gages2) / gages2
    reasons = []
    if previous_hold:
        reasons.append(previous_hold)
    if archived["outlet_outside_native_polygon"] and not previous_hold:
        reasons.append("outlet_outside_unresolved")
    if not archived["archived_huc_matches_daymet_entry"] or not archived["outlet_coordinates_match_topography"]:
        reasons.append("archive_station_identity_disagreement")
    if area is None:
        reasons.append("invalid_daymet_header_divisor")
    elif all(abs(gap) > .10 for gap in (polygon_gap, station_gap, physical_gap)):
        reasons.append("daymet_header_divisor_disagrees_with_polygon_and_both_archived_areas")
    flags = []
    if polygon < 75:
        flags.append("native_area_below_75_km2")
    if geometry["largest_cell_weight"] >= .5:
        flags.append("maximum_cell_weight_at_least_half")
    if abs(gages_gap) > .10:
        flags.append("fabric_gages2_area_disagreement")
    if polygon_gap is None or abs(polygon_gap) > .10:
        flags.append("native_daymet_area_disagreement_or_unavailable")
    return {**archived, **header, "native_polygon_minus_daymet_fraction": polygon_gap,
            "archived_station_minus_daymet_fraction": station_gap, "archived_physical_minus_daymet_fraction": physical_gap,
            "fabric_minus_gages2_fraction": gages_gap, "steep_mean_slope": geometry["steep_mean_slope"],
            "potential_coastal_region_geographic_proxy": geometry["potential_coastal_region_geographic_proxy"],
            "strict_subset_exclusions": flags, "primary_hold_reasons": reasons,
            "primary_proposed": not reasons, "stricter_spatial_subset": not reasons and not flags
            and archived["native_geometry_valid"] and not archived["outlet_outside_native_polygon"]}


def basin_calendar(gauge, daymet, rain, statics, days):
    rows, support, blockers = [], [], []
    for label, (depth, count, coverage) in zip(days, rain, strict=True):
        hour, daymet_values = daymet.get(label, (None, dict.fromkeys(DAYMET)))
        weather = {**daymet_values, eda.RAIN[1]: depth}
        missing = [name for name in WEATHER_FIELDS if weather[name] is None]
        blocked = tuple(f"missing_or_invalid_{name}" for name in missing)
        rows.append({"gauge_id": gauge, "weather_date_label": label.isoformat(), **weather, **statics})
        support.append({"gauge_id": gauge, "weather_date_label": label.isoformat(), "weather_year": label.year,
                        "weather_season": season(label), "daymet_source_hour": hour, "pardig_valid_right_frames": count,
                        "pardig_minimum_valid_area_fraction": coverage, "missing_weather_fields": "|".join(missing)})
        blockers.append(blocked)
    return rows, support, blockers


def target_windows(gauge, daily, blockers, dates, population, base_row):
    """Return calendar indices for complete 90-day windows and reasons for excluded windows."""
    eligible, excluded, summaries = [], [], Counter()
    reasons = defaultdict(deque)
    require(len(daily) == len(blockers) == len(dates) and
            all(current - previous == timedelta(days=1) for previous, current in zip(dates, dates[1:])),
            "Predictor window requires a continuous labelled calendar.")
    for end, (label, blocks) in enumerate(zip(dates, blockers, strict=True), 1):
        for reason in blocks:
            reasons[reason].append(end - 1)
        start = end - HISTORY_DAYS
        if start < 0:
            continue
        for queue in reasons.values():
            if queue and queue[0] < start:
                queue.popleft()
        target = label + timedelta(days=1)
        require(TARGET_FIRST <= target <= TARGET_LAST, "Weather calendar generated a target label outside approval.")
        active = {reason: queue for reason, queue in reasons.items() if queue}
        label_str = target.isoformat()
        if not active:
            eligible.append(({"gauge_id": gauge, "target_date_label": label_str,
                              "first_weather_date_label": dates[start].isoformat(),
                              "last_weather_date_label": label.isoformat(),
                              "weather_row_start": base_row + start}, start, end))
            continue
        for reason, queue in sorted(active.items()):
            excluded.append({"gauge_id": gauge, "target_date_label": label_str, "target_year": target.year,
                             "target_season": season(target), "population": population, "reason": reason,
                             "first_affected_weather_label": dates[queue[0]].isoformat(),
                             "last_affected_weather_label": dates[queue[-1]].isoformat(), "affected_days": len(queue)})
            summaries[reason] += 1
    require(len(eligible) + len({row["target_date_label"] for row in excluded}) == len(dates) - HISTORY_DAYS + 1,
            "The target inventory contains unexplained attrition.")
    return eligible, excluded, summaries
