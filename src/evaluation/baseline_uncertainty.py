"""Paired group and synchronous calendar-block uncertainty for fixed predictions."""

from collections import defaultdict

from src.data import development_profile as eda


def paired_values(part, metric):
    import numpy as np

    if metric == "delta_MAE":
        error_b2 = np.abs(part.values[:, 3] - part.values[:, 0])
        error_b1 = np.abs(part.values[:, 2] - part.values[:, 0])
        return part.dates, error_b2 - error_b1
    column = {"delta_peak_absolute_error": 0, "delta_timing_absolute_error": 2}[metric]
    return part.peak_dates, part.peaks[:, 2, column] - part.peaks[:, 1, column]


def block_layout(windows, days):
    layout = {}
    offset = 0
    for first, last in sorted(windows):
        count = (last - first).days // days + 1
        layout[first, last] = (offset, count)
        offset += count
    return layout, offset


def paired_interval(parts, metric, days, draws, seed):
    import numpy as np

    basin_group = {}
    entries = defaultdict(list)
    windows = {p.window for p in parts}
    for part in parts:
        if part.support != "supported":
            continue
        labels, values = paired_values(part, metric)
        if not len(labels):
            continue
        gauge, group = part.meta["gauge_id"], part.meta["group_id"]
        eda.require(gauge not in basin_group or basin_group[gauge] == group,
                    f"A basin changed connectivity group inside the bootstrap: {gauge}.")
        basin_group[gauge] = group
        entries[gauge].append((part.window, labels, values))
    gauges = sorted(entries)
    groups = sorted(set(basin_group.values()))
    layout, width = block_layout(windows, days)
    counts = np.zeros((len(gauges), width))
    sums = np.zeros_like(counts)
    for i, gauge in enumerate(gauges):
        for window, labels, values in entries[gauge]:
            offset, n = layout[window]
            index = np.array([(label - window[0]).days // days for label in labels], dtype=int)
            eda.require(all(window[0] <= label <= window[1] for label in labels)
                        and (index < n).all(), "Bootstrap observation falls outside its target window.")
            sums[i, offset:offset + n] += np.bincount(index, weights=values, minlength=n)
            counts[i, offset:offset + n] += np.bincount(index, minlength=n)
    supported_blocks = int(np.count_nonzero(counts.sum(axis=0)))
    point = float(np.mean(sums.sum(axis=1) / counts.sum(axis=1))) if gauges else None
    result = {
        "metric": metric, "block_days": days, "scored_basins": len(gauges), "contributing_groups": len(groups),
        "supported_blocks": supported_blocks, "requested_draws": draws, "valid_draws": 0, "point": point,
        "ci_2_5": None, "ci_97_5": None, "status": "thin_support",
    }
    if len(groups) < 10 or supported_blocks < 8:
        return result
    rng = np.random.default_rng(seed)
    group_mass = rng.multinomial(len(groups), np.repeat(1 / len(groups), len(groups)), size=draws)
    gauge_mass = group_mass[:, [groups.index(basin_group[gauge]) for gauge in gauges]]
    draw_blocks = np.concatenate(
        [rng.multinomial(n, np.repeat(1 / n, n), size=draws) for _, n in layout.values()], axis=1
    )
    n_cases, delta = draw_blocks @ counts.T, draw_blocks @ sums.T
    valid = np.all((n_cases > 0) | (gauge_mass == 0), axis=1)
    per_basin = np.divide(delta, n_cases, out=np.zeros_like(delta), where=n_cases > 0)
    replicates = ((gauge_mass * per_basin).sum(axis=1) / gauge_mass.sum(axis=1))[valid]
    result.update(valid_draws=len(replicates), status="insufficient_valid_draws")
    if len(replicates) >= 1900:
        low, high = np.quantile(replicates, [0.025, 0.975])
        result.update(ci_2_5=float(low), ci_97_5=float(high), status="defined")
    return result


def uncertainty_rows(parts, spec):
    groups = defaultdict(list)
    for part in parts:
        meta = part.meta
        key = (meta["design"], meta["quality"], meta["flow"])
        groups[(*key, "A")].append(part)
        if meta["population_B_scoring_member"]:
            groups[(*key, "B_subset")].append(part)
    rows = []
    for (design, quality, flow, population), group in sorted(groups.items()):
        metrics = ["delta_MAE"]
        if flow == "high_flow":
            metrics.extend(("delta_peak_absolute_error", "delta_timing_absolute_error"))
        for block_days in spec["bootstrap_calendar_block_days"]:
            for metric in metrics:
                row = paired_interval(group, metric, block_days, spec["bootstrap_draws"], spec["bootstrap_seed"])
                rows.append({"design": design, "quality": quality, "flow": flow, "population": population, **row})
    return rows
