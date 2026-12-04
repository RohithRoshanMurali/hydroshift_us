"""Build the retrospective pilot table and rainfall figure by published date."""

import csv
import hashlib
import io
import json
from collections import Counter
from datetime import date, timedelta
from math import fsum, isfinite
from pathlib import Path

import yaml

from colab_camels_audit import DAYMET_FIELDS, KNOWN_FLOW_FLAGS, source_rows
from colab_camels_pilot_audit import verified_series
from colab_pardig_integration import WINDOW_DAYS, WINDOW_STARTS
from colab_pardig_pilot_extract import PILOT_GAUGES, write_atomic, write_report


ALIGNMENT = "Published date label comparison only. PARDIG uses UTC days. CAMELS daily boundaries and forecast availability remain unresolved."
METRES_PER_FOOT = 0.3048
SECONDS_PER_DAY = 86_400


def discharge_depth(flow_ft3_s, area_m2):
    return flow_ft3_s * METRES_PER_FOOT**3 * SECONDS_PER_DAY * 1000 / area_m2


def indexed_camels(daymet, discharge, gauge):
    forcing_lines = daymet.splitlines()
    if tuple(forcing_lines[3].split()) != DAYMET_FIELDS:
        raise ValueError(f"Unexpected Daymet header for {gauge}.")
    area_m2 = float(forcing_lines[2])
    if not isfinite(area_m2) or area_m2 <= 0:
        raise ValueError(f"Invalid Daymet header area for {gauge}.")

    forcing = {}
    for year, month, day, hour, _, raw_rain, *_ in source_rows(forcing_lines[4:], len(DAYMET_FIELDS), 5):
        label = date(int(year), int(month), int(day))
        if label in forcing:
            raise ValueError(f"Duplicate Daymet key {gauge} {label}.")
        rain = float(raw_rain)
        forcing[label] = (int(hour), rain if isfinite(rain) and rain >= 0 else None)

    flows = {}
    for source_id, year, month, day, raw_flow, flag in source_rows(discharge.splitlines(), 6, 1):
        label = date(int(year), int(month), int(day))
        if source_id != gauge or label in flows:
            raise ValueError(f"Unexpected gauge ID or duplicate discharge key {gauge} {label}.")
        flow = float(raw_flow)
        if flag not in KNOWN_FLOW_FLAGS or (flag == "M") != (flow == -999):
            raise ValueError(f"Unexpected discharge flag or sentinel {gauge} {label}.")
        flows[label] = (flow if flag != "M" and isfinite(flow) and flow >= 0 else None, flag)
    return area_m2, forcing, flows


def merge_basin(gauge, windows, daymet, discharge, area_m2):
    if [window["start_date_utc"] for window in windows] != [start.isoformat() for start in WINDOW_STARTS]:
        raise ValueError(f"Unexpected PARDIG window labels for {gauge}.")
    rows = []
    for window, window_start in zip(windows, WINDOW_STARTS):
        labels = [date.fromisoformat(pardig["date_utc"]) for pardig in window["days"]]
        if labels != [window_start + timedelta(days=offset) for offset in range(WINDOW_DAYS)]:
            raise ValueError(f"Duplicate, missing, or out-of-order PARDIG dates for {gauge} in {window_start}.")
        for label, pardig in zip(labels, window["days"]):
            hour, rain = daymet.get(label, (None, None))
            flow, flag = discharge.get(label, (None, None))
            rows.append({
                "gauge_id": gauge,
                "date_label": label.isoformat(),
                "window_start": window_start.isoformat(),
                "pardig_right_mm": pardig["pardig_right_mm"],
                "pardig_trapezoid_mm": pardig["pardig_trapezoid_mm"],
                "pardig_valid_right_frames_of_96": pardig["valid_right_frames_of_96"],
                "pardig_minimum_valid_area_fraction": pardig["minimum_valid_area_fraction_at_right_endpoints"],
                "daymet_precip_mm": rain,
                "daymet_source_hour": hour,
                "daymet_row_present": label in daymet,
                "discharge_ft3_s": flow,
                "discharge_qc": flag,
                "discharge_row_present": label in discharge,
                "flow_depth_mm_day_using_daymet_area": None if flow is None else discharge_depth(flow, area_m2),
                "daymet_area_m2": area_m2,
            })
    return rows


def window_summary(rows):
    right = [row["pardig_right_mm"] for row in rows]
    trapezoid = [row["pardig_trapezoid_mm"] for row in rows]
    daymet = [row["daymet_precip_mm"] for row in rows]
    pairs = [(p, d) for p, d in zip(right, daymet) if p is not None and d is not None]
    departures = [abs(p - t) for p, t in zip(right, trapezoid) if p is not None and t is not None]
    return {
        "gauge_id": rows[0]["gauge_id"], "window_start": rows[0]["window_start"],
        "days": len(rows), "paired_valid_rain_days": len(pairs),
        "pardig_right_paired_total_mm": fsum(p for p, _ in pairs) if pairs else None,
        "daymet_paired_total_mm": fsum(d for _, d in pairs) if pairs else None,
        "largest_right_vs_trapezoid_daily_difference_mm": max(departures, default=None),
        "discharge_flags": dict(Counter(row["discharge_qc"] or "missing row" for row in rows)),
    }


def rainfall_axis_max(rows):
    amounts = (
        row[field] for row in rows for field in ("daymet_precip_mm", "pardig_right_mm")
        if row[field] is not None
    )
    maximum = max(amounts, default=0)
    return maximum * 1.08 if maximum > 0 else 1


def rainfall_figure(rows, captions, output):
    import matplotlib.pyplot as plt
    import numpy as np

    fig, axes = plt.subplots(len(captions), len(WINDOW_STARTS), figsize=(11, 10), sharey="row")
    try:
        for i, (gauge, name) in enumerate(captions.items()):
            basin_rows = [row for row in rows if row["gauge_id"] == gauge]
            for j, start in enumerate(WINDOW_STARTS):
                ax = axes[i, j]
                sample = [row for row in basin_rows if row["window_start"] == start.isoformat()]
                x = np.arange(1, len(sample) + 1)
                ax.bar(x - .19, [np.nan if row["daymet_precip_mm"] is None else row["daymet_precip_mm"]
                                  for row in sample], .38, label="CAMELS Daymet", color="#47758b")
                ax.bar(x + .19, [np.nan if row["pardig_right_mm"] is None else row["pardig_right_mm"]
                                  for row in sample], .38, label="PARDIG-LR", color="#c36b35")
                ax.set_title(f"{gauge} · {name}" if j == 0 else gauge, loc="left", fontsize=9)
                ax.set_xticks([1, 4, 7, 10, 14])
                ax.grid(axis="y", alpha=.25)
                if i == len(captions) - 1:
                    ax.set_xlabel(f"Published day label · July {start.year}")
            axes[i, 0].set_ylim(0, rainfall_axis_max(basin_rows))
        fig.suptitle("Daily precipitation in five development basins", y=.99, fontsize=15)
        fig.supylabel("Precipitation depth (mm)")
        fig.text(.5, .04, "PARDIG-LR uses UTC days. CAMELS daily accumulation boundaries are unresolved.",
                 ha="center", fontsize=9)
        handles, labels = axes[0, 0].get_legend_handles_labels()
        fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(.5, .96), ncol=2, frameon=False)
        fig.tight_layout(rect=(.02, .06, 1, .92))
        buffer = io.BytesIO()
        fig.savefig(buffer, format="png", dpi=180)
        write_atomic(output, buffer.getvalue())
    finally:
        plt.close(fig)


def main():
    root = Path(__file__).resolve().parents[1]
    paths = yaml.safe_load((root / "configs/project.yaml").read_text())["paths"]
    raw, outputs = root / paths["camels_raw"], root / paths["outputs"]
    tables = outputs / "tables"
    inputs = {}
    hashes = {}
    for name in ("pardig_pilot_plan", "pardig_pilot_extract", "camels_pilot_audit"):
        payload = (tables / f"stage_02_{name}.json").read_bytes()
        inputs[name] = json.loads(payload)
        hashes[name] = hashlib.sha256(payload).hexdigest()
    plan, pardig, camels = (inputs[key] for key in ("pardig_pilot_plan", "pardig_pilot_extract", "camels_pilot_audit"))
    if pardig["plan_sha256"] != hashes["pardig_pilot_plan"]:
        raise ValueError("PARDIG extraction uses a different pilot plan.")
    if (
        len(plan["basins"]) != 5 or len(camels["basins"]) != 5 or len(pardig["basins"]) != 5
        or any({b["gauge_id"] for b in result["basins"]} != PILOT_GAUGES for result in (plan, pardig, camels))
    ):
        raise ValueError("Expected exactly five development gauges in every input.")
    windows = {basin["gauge_id"]: basin["windows"] for basin in pardig["basins"]}
    receipts = {(source["gauge_id"], source["kind"]): source for source in camels["series_sources"]}
    areas = {basin["gauge_id"]: basin["daymet"]["basin_area_m2"] for basin in camels["basins"]}
    rows, captions = [], {}
    for basin in plan["basins"]:
        gauge = basin["gauge_id"]
        if basin["population"] != "development only":
            raise ValueError(f"Gauge {gauge} is outside the development pilot.")
        series = {}
        for kind in ("daymet", "discharge"):
            member, size = basin["source_members"][kind]
            series[kind], receipt = verified_series(raw, member, size, None)
            if receipt["sha256"] != receipts[gauge, kind]["sha256"]:
                raise ValueError(f"Source checksum changed since audit for {gauge} {kind}.")
        area, daymet, discharge = indexed_camels(series["daymet"], series["discharge"], gauge)
        if area != areas[gauge]:
            raise ValueError(f"Daymet area changed since audit for {gauge}.")
        rows.extend(merge_basin(gauge, windows[gauge], daymet, discharge, area))
        captions[gauge] = basin["rationale"]

    unique_keys = {(row["gauge_id"], row["date_label"]) for row in rows}
    if len(unique_keys) != len(rows) or len(rows) != len(PILOT_GAUGES) * len(WINDOW_STARTS) * WINDOW_DAYS:
        raise ValueError("The join did not retain exactly one row per expected gauge and date.")
    summaries = [
        window_summary([row for row in rows if row["gauge_id"] == gauge and row["window_start"] == start.isoformat()])
        for gauge in captions for start in WINDOW_STARTS
    ]
    counts = {
        "rows": len(rows),
        "unique_gauge_dates": len(unique_keys),
        "missing_daymet_rows": sum(not row["daymet_row_present"] for row in rows),
        "missing_discharge_rows": sum(not row["discharge_row_present"] for row in rows),
        "rows_with_both_rainfall_sources": sum(item["paired_valid_rain_days"] for item in summaries),
        "rows_with_both_rainfall_sources_and_usable_discharge": sum(
            row["daymet_precip_mm"] is not None and row["pardig_right_mm"] is not None and row["discharge_ft3_s"] is not None
            for row in rows
        ),
        "discharge_flags": dict(Counter(row["discharge_qc"] or "missing row" for row in rows)),
    }
    csv_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    csv_payload = csv_buffer.getvalue().encode("utf-8")
    csv_path = root / paths["processed"] / "stage_02_pilot_published_dates.csv"
    figure_path = outputs / "figures/stage_02_pilot_rainfall.png"
    rainfall_figure(rows, captions, figure_path)
    write_atomic(csv_path, csv_payload)
    summary_path = tables / "stage_02_pilot_comparison.json"
    write_report(summary_path, {
        "time_alignment": ALIGNMENT,
        "population": "development only",
        "join": "Retain the 140 PARDIG pilot keys, join CAMELS records by gauge and published date, preserve missing values.",
        "rainfall_units": "mm of precipitation per source day",
        "discharge": "Keep ft³/s and source QC. Calculate a provisional mm/day using fixed Daymet header area for both rainfall sources.",
        "source_reports_sha256": hashes, "counts": counts, "windows": summaries,
        "table": str(csv_path.relative_to(root)), "table_sha256": hashlib.sha256(csv_payload).hexdigest(),
        "figure": str(figure_path.relative_to(root)),
        "figure_sha256": hashlib.sha256(figure_path.read_bytes()).hexdigest(),
    })
    print("Saved", csv_path, figure_path, summary_path)
    print("Counts", counts)
    for summary in summaries:
        print(summary["gauge_id"], summary["window_start"], "paired totals in mm (PARDIG, Daymet)",
              summary["pardig_right_paired_total_mm"], summary["daymet_paired_total_mm"])


if __name__ == "__main__":
    main()
