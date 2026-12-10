"""Compare fixed development and independent scores without pooling populations."""

import csv
import json
from collections import defaultdict

import numpy as np

from stage_07_outcome_broker import frozen_file
from src.data.development_profile import require
from src.evaluation.independent_scoring import CONTRASTS, DAILY_METRICS, PEAK_METRICS, SLOTS, write_csv

FAMILIES = {
    "stage_04_baseline_scores_v1": {
        "pair": None, "slots": {"reference": "regional_reference", "B1": "B1", "B2": "B2"}},
    "stage_05_xgboost_scores_v1": {"pair": ("E2", "E1"), "slots": {"comparator": "E1", "candidate": "E2"}},
    "stage_06_lstm_v1/consolidated": {"pair": ("E4", "E3"), "slots": {"comparator": "E3", "candidate": "E4"}},
}


def read_table(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def qualified(rows):
    return [r for r in rows if (r["population"], r["quality"]) == ("primary", "primary")]


def average(values):
    return float(np.mean(values)) if values else None


def number(value):
    return float(value) if value not in (None, "") else None


def development_rows(root, pins):
    for family in pins:
        config = FAMILIES[family]
        rows = read_table(root / "outputs/tables" / family / "basin_pooled_scores.csv")
        seen = set()
        for row in rows:
            if (row["design"], row["quality"]) != ("spatial", "primary") or (
                    config["pair"] and (row["candidate"], row["comparator"]) != config["pair"]):
                continue
            base = {key: row[key] for key in ("gauge_id", "group_id", "stratum", "flow")}
            for prefix, arm in config["slots"].items():
                key = row["gauge_id"], row["flow"], arm
                require(key not in seen, "Development comparison has duplicate basin, flow and slot.")
                seen.add(key)
                yield {**base, "slot": arm, "available_basin_days": row["scored_days"],
                       **{metric: row[f"{prefix}_{metric}"] for metric in (*DAILY_METRICS, *PEAK_METRICS)}}


def development_comparison(development, independent):
    for label, records in (("development_spatial_validation", development), ("independent_spatial_evaluation", independent)):
        groups = defaultdict(list)
        for row in records:
            groups[row["flow"], row["slot"], "all_strata"].append(row)
            groups[row["flow"], row["slot"], row["stratum"]].append(row)
        for (flow, slot, stratum), rows in sorted(groups.items()):
            for metric in (*DAILY_METRICS, *PEAK_METRICS):
                supported = [row for row in rows if number(row[metric]) is not None]
                x = [float(row[metric]) for row in supported]
                yield {"design": label, "flow": flow, "slot": slot, "stratum": stratum, "metric": metric,
                       "available_basins": len(rows), "contributing_basins": len(x),
                       "observed_basin_days": sum(int(row["available_basin_days"]) for row in supported),
                       "equal_basin_mean": average(x), "basin_q25": float(np.quantile(x, .25)) if x else None,
                       "basin_q50": float(np.quantile(x, .50)) if x else None,
                       "basin_q75": float(np.quantile(x, .75)) if x else None}


def gap_comparison(development, independent, primary):
    indexed = defaultdict(dict)
    for row in development:
        indexed[row["flow"], row["gauge_id"]][row["slot"]] = number(row["MAE"])
    dev_pairs = defaultdict(list)
    for (flow, _), rows in indexed.items():
        for first, second in (("E2", "E1"), ("E4", "E3")):
            if rows.get(first) is not None and rows.get(second) is not None:
                dev_pairs[flow, f"{first}-{second}"].append(rows[first] - rows[second])
    intervals = {(r["flow"], r["contrast"]): r for r in primary}
    for (flow, contrast), values in sorted(dev_pairs.items()):
        ind = [float(r["MAE_difference_mm_day"]) for r in independent
               if (r["flow"], r["contrast"]) == (flow, contrast) and r["MAE_difference_mm_day"]]
        prior, point = average(values), average(ind)
        ci = intervals[flow, contrast]
        if point is None or prior is None:
            direction = "unsupported"
        elif point * prior < 0:
            direction = "reversed_point_estimate"
        elif abs(point) < abs(prior):
            direction = "weaker_point_estimate"
        else:
            direction = "persisted_point_estimate"
        yield {"flow": flow, "contrast": contrast, "development_equal_basin_delta": prior,
               "development_contributing_basins": len(values), "independent_equal_basin_delta": point,
               "independent_contributing_basins": len(ind), "independent_ci_2_5": ci["ci_2_5"],
               "independent_ci_97_5": ci["ci_97_5"], "independent_interval_status": ci["status"],
               "point_estimate_comparison": direction}


def hydroclimatic_gaps(basin_contrasts):
    grouped = defaultdict(list)
    for row in basin_contrasts:
        key = tuple(row[k] for k in ("population", "quality", "flow", "stratum", "contrast"))
        grouped[key].append(row)
    for key, rows in sorted(grouped.items()):
        contributing = [r for r in rows if r["MAE_difference_mm_day"]]
        values = [float(row["MAE_difference_mm_day"]) for row in contributing]
        yield {**dict(zip(("population", "quality", "flow", "stratum", "contrast"), key, strict=True)),
               "equal_basin_delta_MAE": average(values), "basins": len(values),
               "groups": len({r["group_id"] for r in contributing}),
               "observed_basin_days": sum(int(r["observed_basin_days"]) for r in contributing),
               "interpretation": "descriptive"}


def failures(independent, coverage, negatives):
    meta = {r["gauge_id"]: r for r in coverage}
    raw = {(r["gauge_id"], r["slot"], r["flow"]): r for r in qualified(negatives)}
    fields = ("daymet_header_area_m2", "polygon_km2", "fabric_km2", "gages2_km2",
              "fabric_minus_gages2_fraction", "native_polygon_minus_daymet_fraction", "outlet_distance_m",
              "largest_cell_weight", "small_or_dominant_cell", "steep_mean_slope",
              "potential_coastal_region_geographic_proxy", "unobserved_aggregation_footprint", "strict_subset_exclusions")
    for row in independent:
        details = meta[row["gauge_id"]]
        clip = raw[row["gauge_id"], row["slot"], row["flow"]]
        yield {**row, **{k: details[k] for k in fields},
               "negative_NSE": row["NSE"] != "" and float(row["NSE"]) < 0,
               "negative_KGE2009": row["KGE2009"] != "" and float(row["KGE2009"]) < 0,
               "high_flow_negative_PBIAS": row["flow"] == "high_flow" and row["PBIAS"] != "" and float(row["PBIAS"]) < 0,
               "peak_magnitude_underprediction": row["peak_signed_error_mm_day"] != "" and float(row["peak_signed_error_mm_day"]) < 0,
               **{k: clip[k] for k in ("raw_negative_count", "raw_negative_fraction", "raw_MAE_mm_day",
                                       "MAE_decrease_due_to_clipping_mm_day")}}


def fmt(value):
    value = number(value)
    return f"{value:.3f}" if value is not None else "NA"


def close_handoff(result, scores, gaps, diagnosis, comparison, handoff):
    primary = read_table(scores / "primary_contrasts.csv")
    uncertain = read_table(scores / "paired_uncertainty_and_sensitivity.csv")
    summaries = qualified(read_table(scores / "seven_configuration_comparison.csv"))
    metrics = {(r["slot"], r["flow"]): r for r in summaries if r["metric"] == "MAE"}
    supported = all(r["status"] == "defined" for r in primary) and len(primary) == 4
    recommendation = ("Recommend a conditional Gate D pass for the prespecified retrospective independent spatial evaluation. "
                      "Master Chat must review the scope and limitations before closing Gate D."
                      if supported else "Keep Gate D pending for review of unsupported primary intervals. Preserve all point estimates and support rules.")
    lines = [
        "# HydroShift-US | Stage 07 independent spatial evaluation",
        "",
        f"{result['matched_observations']:,} observed basin-days met the primary criteria out of {result['locked_keys']:,} locked keys across 24 protected catchments and 24 groups. The independent stricter sensitivity retains 15 catchments and 86,310 predictor keys. The held semi-arid catchment remained outside extraction and scoring.",
        "",
        "## Primary contrasts",
        "",
        "| Flow | Contrast | Equal-basin ΔMAE (mm/day) | 95% pointwise interval | Basins | Basin-days | Valid draws |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: |",
    ]
    for r in primary:
        interval = f"[{fmt(r['ci_2_5'])}, {fmt(r['ci_97_5'])}]" if r["status"] == "defined" else r["status"]
        lines.append(f"| {r['flow']} | {r['contrast']} | {fmt(r['point'])} | {interval} | {r['scored_basins']} | {r['observed_cases']} | {r['valid_draws']} |")
    lines.extend(["", "Negative differences favor PARDIG-LR. Intervals are pointwise under the specified group and block resampling. An interval crossing zero leaves the direction unresolved.",
                  "", "## Seven-configuration comparison", "",
                  "| Configuration | All-flow MAE (mm/day) | High-flow MAE (mm/day) |",
                  "| --- | ---: | ---: |"])
    for slot in SLOTS:
        lines.append(f"| {slot} | {fmt(metrics[slot, 'all_flow']['equal_basin_mean'])} | {fmt(metrics[slot, 'high_flow']['equal_basin_mean'])} |")
    lines.extend(["", "## Development and independent evidence", "",
                  "Development scores come from held-out spatial folds over 27 development catchments. The independent results come from fixed final fits and spatially unseen catchments. The two evaluation populations were kept separate.", "",
                  "| Flow | Contrast | Development ΔMAE | Independent ΔMAE | Point estimate comparison |",
                  "| --- | --- | ---: | ---: | --- |"])
    for row in gaps:
        lines.append(f"| {row['flow']} | {row['contrast']} | {fmt(row['development_equal_basin_delta'])} | {fmt(row['independent_equal_basin_delta'])} | {row['point_estimate_comparison'].replace('_', ' ')} |")
    rank = defaultdict(list)
    for row in comparison:
        if row["stratum"] == "all_strata" and row["metric"] == "MAE" and row["equal_basin_mean"] is not None:
            rank[row["design"], row["flow"]].append((row["equal_basin_mean"], row["slot"]))
    for (design, flow), entries in sorted(rank.items()):
        order = ", ".join(slot for _, slot in sorted(entries))
        lines.append(f"- {design.replace('_', ' ')} {flow.replace('_', ' ')} MAE order from lowest to highest is {order}.")
    lines.extend(["", "## Secondary contrasts", "",
                  "| Flow | Contrast | Equal-basin ΔMAE (mm/day) | 95% pointwise interval |",
                  "| --- | --- | ---: | --- |"])
    for row in read_table(scores / "secondary_contrasts.csv"):
        if row["metric"] == "MAE":
            interval = f"[{fmt(row['ci_2_5'])}, {fmt(row['ci_97_5'])}]" if row["status"] == "defined" else row["status"]
            lines.append(f"| {row['flow']} | {row['contrast']} | {fmt(row['point'])} | {interval} |")
    lines.extend(["", "The interaction tracks how the precipitation-source error gap changes between configurations. "
                  "Architecture, predictor representation and fit procedures differ across the LSTM and XGBoost configurations.",
                  "", "## Sensitivities and failures", ""])

    for row in uncertain:
        if row["metric"] == "MAE" and row["contrast"] in CONTRASTS[:2] and (
                (row["block_days"] == "30" and (row["population"], row["quality"]) != ("primary", "primary"))
                or (row["block_days"] == "60" and (row["population"], row["quality"]) == ("primary", "primary"))):
            interval = f"[{fmt(row['ci_2_5'])}, {fmt(row['ci_97_5'])}]" if row["status"] == "defined" else row["status"].replace("_", " ")
            lines.append(f"- {row['population']}, {row['quality']}, {row['flow']}, {row['contrast']}, {row['block_days']}-day blocks. ΔMAE {fmt(row['point'])} mm/day with interval {interval}.")
    for row in summaries:
        if row["metric"] in ("NSE", "KGE2009") and row["flow"] == "all_flow":
            lines.append(f"- {row['slot']} had {row['negative_basins']} negative {row['metric']} scores across {row['basins']} basins where the metric was defined.")
    for slot in SLOTS:
        all_flow = [r for r in diagnosis if r["slot"] == slot and r["flow"] == "all_flow" and r["MAE"]]
        high_flow = [r for r in diagnosis if r["slot"] == slot and r["flow"] == "high_flow" and r["MAE"]]
        if all_flow:
            worst = min(all_flow, key=lambda r: (-float(r["MAE"]), r["gauge_id"]))
            lines.append(f"- {slot} had its largest all-flow MAE at {worst['gauge_id']} ({fmt(worst['MAE'])} mm/day).")
        if high_flow:
            under = sum(row["high_flow_negative_PBIAS"] for row in high_flow)
            late = sum(float(row["peak_timing_signed_days"]) > 0 for row in high_flow if row["peak_timing_signed_days"])
            lines.append(f"- {slot} had high-flow underprediction by PBIAS in {under}/{len(high_flow)} basins and positive mean signed peak timing error in {late}/{len(high_flow)} basins.")
    for metric in ("observed_variance", "observed_sum_mm_day"):
        low_support = [r for r in diagnosis if r["slot"] == "regional_reference" and r["flow"] == "all_flow"
                       and number(r[metric]) is not None]
        if low_support:
            lowest = min(low_support, key=lambda r: (float(r[metric]), r["gauge_id"]))
            lines.append(f"- The lowest independent {metric.replace('_', ' ')} was {float(lowest[metric]):.6g} at {lowest['gauge_id']}.")
    lines.extend(["", "The basin diagnostics preserve observed variance and discharge sums alongside efficiency metrics and undefined reasons. They include clipping changes, area and grid support, steep terrain and coastal flags. The wet-maritime and semi-arid results describe the selected catchments. Small stratum sizes limit precision. Missing hydrological state, including snow storage, soil moisture and antecedent discharge, remains a possible explanation for errors. The evaluation does not identify causes.",
                  "", "Historical development LSTMs used CUDA. Final LSTMs were trained on CPU with PyTorch 2.14.1+cu130 and inferred on CPU with PyTorch 2.14.1+cpu. Original exact cross-runtime E3/E4 replay failed. The approved absolute 1e-5 mm/day bound applied only to development fixtures. The final locked prediction file reproduced byte-for-byte within the inference environment.",
                  "", "Daymet and USGS observation windows and PARDIG-LR reconstruction dependencies remain unresolved. This is a retrospective calendar-label comparison. Operational flood forecasting, precipitation measurement superiority, equivalence and independent temporal generalization remain unestablished.",
                  "", "## Gate D recommendation", "", recommendation, "",
                  "Retain all output tables and unfavorable examples. Further research based on the independent outcomes is post-test exploratory. Gate D and Stage 08 require Master Chat review.", ""])
    frozen_file(handoff, "\n".join(lines).encode())


def compare_development(root, scores, output, dev_pins):
    development = list(development_rows(root, dev_pins))
    require(len({r["gauge_id"] for r in development}) == 27, "Development comparison population changed.")
    basins = qualified(read_table(scores / "basin_metrics.csv"))
    require(not ({r["gauge_id"] for r in development} & {r["gauge_id"] for r in basins}),
            "Development and independent reporting populations overlap.")
    deltas = read_table(scores / "basin_MAE_contrasts.csv")
    comparison = list(development_comparison(development, basins))
    gaps = list(gap_comparison(development, qualified(deltas), read_table(scores / "primary_contrasts.csv")))
    diagnosis = list(failures(basins, read_table(scores / "high_flow_support.csv"), read_table(scores / "raw_negative_and_clipping.csv")))
    for name, rows in (("development_vs_independent", comparison), ("development_vs_independent_source_gaps", gaps),
                       ("independent_failure_diagnostics", diagnosis), ("hydroclimatic_paired_descriptives", hydroclimatic_gaps(deltas))):
        path = output / f"{name}.csv"
        write_csv(path, rows)
        path.chmod(0o400)
    result = json.loads((scores / "scoring_result.json").read_bytes())
    close_handoff(result, scores, gaps, diagnosis, comparison, output / "stage_07_closure_handoff.md")
