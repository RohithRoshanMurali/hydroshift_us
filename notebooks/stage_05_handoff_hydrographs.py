"""Render the verified hydrograph windows with a dedicated legend panel."""

import argparse
import csv
import gzip
import json
import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from colab_stage_04_eda import PROJECT_CONFIG, file_digest, write_atomic
from colab_stage_05_xgboost_freeze import checked_file
from src.data.development_profile import read_csv, require
from stage_04_baseline_figures import STRATA, finish
from stage_05_xgboost_figures import MODELS

VERSION = "stage_05_xgboost_diagnostics_v1"
DIAGNOSTIC_SHA = "f3e5be040fca8b44194ba5ef073ecd95f042c0a32d1b814fdcb5c10a8e04452c"
SCORES = "stage_05_xgboost_scores_v1"


def run(root, outputs):
    tables = outputs / "tables" / VERSION
    receipt = tables / "report.json"
    checked_file(root, str(receipt.relative_to(root)), DIAGNOSTIC_SHA)
    report = json.loads(receipt.read_bytes())
    score_dir = outputs / "tables" / SCORES
    score_receipt = score_dir / "report.json"
    checked_file(root, str(score_receipt.relative_to(root)), report["score_sha256"])
    score = json.loads(score_receipt.read_bytes())
    require(report["scored_case_sha256"] == score["scored_case_sha256"], "The diagnostic and scored cases differ.")
    case_file = root / score["scored_case_file"]
    checked_file(root, score["scored_case_file"], score["scored_case_sha256"])
    windows_file = tables / "hydrograph_windows.csv"
    checked_file(root, str(windows_file.relative_to(root)), report["tables"][windows_file.name]["sha256"])
    windows = list(read_csv(windows_file))
    coverage_file = score_dir / "high_flow_coverage.csv"
    checked_file(root, str(coverage_file.relative_to(root)), score["tables"][coverage_file.name]["sha256"])
    thresholds = {row["gauge_id"]: float(row["observed_Q95_mm_day"]) for row in read_csv(coverage_file)
                  if row["design"] == "spatial"}
    selected, cases = {}, {}
    for row in windows:
        first, last = map(date.fromisoformat, (row["display_first"], row["display_last"]))
        selected[row["gauge_id"]] = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    require(len(windows) == len(selected) == len(STRATA), "Expected one distinct representative gauge per stratum.")
    wanted = {(gauge, label) for gauge, labels in selected.items() for label in labels}
    fields = ("observed_mm_day", *(row[0] for row in MODELS))
    with gzip.open(case_file, "rt", newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            key = row["gauge_id"], row["target_date_label"]
            if row["design"] == "spatial" and key in wanted:
                require(key not in cases, f"Repeated scored display case {key}.")
                cases[key] = [float(row[field]) for field in fields]
    require(cases.keys() == wanted, "The scored cases do not contain all registered hydrograph dates.")

    with TemporaryDirectory(prefix="hydroshift_handoff_figure_") as temporary:
        staging = Path(temporary)
        os.environ.setdefault("MPLCONFIGDIR", str(staging / "mplconfig"))
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt

        with plt.rc_context({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False}):
            fig, axes = plt.subplots(3, 2, figsize=(12, 8.6), layout="constrained")
            styles = [("Observed", "#1b232d", "-"), *((name, color, style) for _, _, name, color, style in MODELS)]
            for axis, event in zip(axes.flat[:5], windows, strict=True):
                gauge = event["gauge_id"]
                labels = list(map(date.fromisoformat, selected[gauge]))
                values = [cases[gauge, label] for label in selected[gauge]]
                peak = cases[gauge, event["observed_peak_date"]][0]
                require(peak == float(event["observed_peak_mm_day"]), f"Archived observed peak differs for {gauge}.")
                first, last = map(date.fromisoformat, (event["event_first"], event["event_last"]))
                for column, (name, color, style) in zip(zip(*values), styles, strict=True):
                    axis.plot(labels, column, label=name, color=color, linestyle=style, linewidth=1.35)
                axis.axhline(thresholds[gauge], color="#677484", lw=0.85, ls=":", label="Observed Q95")
                axis.axvspan(first, last, color="#e2ebf2", zorder=0, label="Complete event")
                axis.set_title(f"{STRATA[event['stratum']]} · {gauge} · {first.year}", loc="left", fontweight="bold")
                axis.set(xlim=(labels[0], labels[-1]), ylim=(0, None))
                axis.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=5))
                axis.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
                axis.grid(axis="y", alpha=0.2)
            legend = axes[-1, -1]
            legend.set_axis_off()
            handles, labels = axes[0, 0].get_legend_handles_labels()
            legend.legend(handles, labels, loc="center", ncol=2, frameon=False)
            fig.suptitle("Representative high-flow events · Spatial validation", fontweight="bold")
            fig.supylabel("Daily discharge (mm/day)")
            finish(fig, staging, "spatial_event_hydrographs")
        target = outputs / "figures" / "stage_05_xgboost_handoff_v1" / "spatial_event_hydrographs.png"
        rendered = staging / target.name
        digest = file_digest(rendered)
        if not target.exists():
            write_atomic(target, rendered.read_bytes())
        relative = str(target.relative_to(root))
        checked_file(root, relative, digest)
    result = {"status": "passed", "figure": relative, "figure_sha256": digest, "diagnostic_sha256": DIAGNOSTIC_SHA,
              "scored_case_sha256": score["scored_case_sha256"], "windows": len(windows), "plotted_cases": len(cases),
              "renderer_sha256": file_digest(Path(__file__).resolve()), "matplotlib": matplotlib.__version__}
    report_path = target.parent / "report.json"
    payload = (json.dumps(result, indent=2, sort_keys=True) + "\n").encode()
    if report_path.exists():
        require(report_path.read_bytes() == payload, "The handoff figure receipt differs from the rerender.")
    else:
        write_atomic(report_path, payload)
    return {**result, "report_sha256": file_digest(report_path)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    root = parser.parse_args().project_root.resolve()
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, root / project["paths"]["outputs"]), indent=2))
