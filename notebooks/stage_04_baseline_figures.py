"""Render spatial-validation figures directly from verified Task 04.6 scores."""

import argparse
import csv
import gzip
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import csv_payload, file_digest, write_atomic
from src.data.development_profile import read_csv, require

SCORE_SHA = "62e4dcd8e7d77eb5cbaa11ddb442d04e1054c33f0f920c5e83a1b315ef7afc35"
ARMS = (
    ("regional_reference_mm_day", "Regional median", "#616973"),
    ("B1_mm_day", "Ridge + Daymet", "#215e9a"),
    ("B2_mm_day", "Ridge + PARDIG-LR", "#aa481c"),
)
STRATA = {
    "continental_or_mixed": "Continental or mixed", "humid_lowland": "Humid lowland", "semi_arid": "Semi-arid",
    "snow_dominated_mountain": "Snow-dominated mountain", "wet_maritime": "Wet maritime",
}
FLOW_TICKS = (0, 1, 3, 10, 30, 100, 300)


def verified_data(root):
    folder = root / "outputs/tables/stage_04_baseline_scores_v1"
    path = folder / "report.json"
    require(file_digest(path) == SCORE_SHA, "The fixed scoring receipt differs from the verified run.")
    report = json.loads(path.read_bytes())
    cases = root / report["scored_case_file"]
    require(file_digest(cases) == report["scored_case_sha256"], "The scored case file changed.")
    for name in ("peak_event_scores.csv", "design_summary.csv", "high_flow_coverage.csv"):
        require(file_digest(folder / name) == report["tables"][name]["sha256"], f"Scoring table changed: {name}.")
    scores = next(r for r in read_csv(folder / "design_summary.csv")
                  if (r["design"], r["population"], r["quality"], r["flow"]) == ("spatial", "A", "primary", "all_flow"))
    events = [r for r in read_csv(folder / "peak_event_scores.csv")
              if r["design"] == "spatial" and r["quality"] == "primary"]
    thresholds = {r["gauge_id"]: float(r["observed_Q95_mm_day"])
                  for r in read_csv(folder / "high_flow_coverage.csv") if r["design"] == "spatial"}
    return report, cases, scores, events, thresholds


def spatial_cases(path):
    cases = defaultdict(dict)
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["design"] != "spatial":
                continue
            gauge, label = row["gauge_id"], date.fromisoformat(row["target_date_label"])
            require(label not in cases[gauge], f"Repeated spatial validation date for {gauge}: {label}.")
            cases[gauge][label] = tuple(float(row[k]) for k in ("observed_mm_day", *(arm[0] for arm in ARMS)))
    return cases


def hydrograph_examples(cases, events, padding=7):
    by_stratum = defaultdict(list)
    for event in events:
        by_stratum[event["stratum"]].append(event)
    require(by_stratum.keys() == STRATA.keys(), "Expected a complete spatial event in every stratum.")
    examples = []
    for stratum in STRATA:
        ordered = sorted(by_stratum[stratum], key=lambda event: (event["gauge_id"], event["event_first"]))
        first_gauge = ordered[0]["gauge_id"]
        for event in ordered:
            if event["gauge_id"] != first_gauge:
                break
            start = date.fromisoformat(event["event_first"]) - timedelta(days=padding)
            end = date.fromisoformat(event["event_last"]) + timedelta(days=padding)
            labels = [start + timedelta(days=i) for i in range((end - start).days + 1)]
            data = cases[first_gauge]
            if all(label in data for label in labels):
                peak_label = date.fromisoformat(event["observed_peak_date"])
                require(data[peak_label][0] == float(event["observed_peak_mm_day"]),
                        "Selected hydrograph peak differs from the score table.")
                examples.append((event, labels, [data[label] for label in labels]))
                break
        require(len(examples) and examples[-1][0]["stratum"] == stratum,
                f"No padded complete window for the first gauge in {stratum}.")
    return examples


def flow_ticks(axis, transform, limit):
    values = [v for v in FLOW_TICKS if v <= limit]
    axis.set_ticks([transform(v) for v in values], labels=[f"{v:g}" for v in values])


def finish(figure, staging, name):
    import matplotlib.pyplot as plt

    figure.savefig(staging / f"{name}.png", dpi=180, facecolor="white")
    plt.close(figure)


def density_panels(data, scores, staging):
    import matplotlib.colors as colors
    import matplotlib.pyplot as plt
    import numpy as np

    figure, axes = plt.subplots(1, 3, figsize=(11.3, 3.95), sharex=True, sharey=True, layout="constrained")
    observed = np.log1p(data[:, 0])
    upper = float(data.max())
    edges = np.linspace(0, np.log1p(upper), 50)
    distributions = [np.histogram2d(observed, np.log1p(data[:, i]), bins=(edges, edges))[0] for i in range(1, 4)]
    require(all(hist.sum() == len(observed) for hist in distributions), "Observed versus predicted grid lost cases.")
    norm = colors.LogNorm(1, max(hist.max() for hist in distributions))
    for i, (axis, hist) in enumerate(zip(axes, distributions, strict=True)):
        mesh = axis.pcolormesh(edges, edges, np.ma.masked_equal(hist.T, 0), cmap="viridis", norm=norm)
        axis.plot([0, edges[-1]], [0, edges[-1]], color="#616973", lw=0.9, ls="--")
        axis.set_title(ARMS[i][1], loc="left", fontweight="bold")
        metric = float(scores[f"{('reference', 'B1', 'B2')[i]}_MAE_mean"])
        axis.text(0.04, 0.94, f"Equal-basin MAE {metric:.2f}", va="top", transform=axis.transAxes,
                  bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.87, "pad": 2})
        axis.set_aspect("equal", adjustable="box")
        flow_ticks(axis.xaxis, np.log1p, upper)
        flow_ticks(axis.yaxis, np.log1p, upper)
    figure.colorbar(mesh, ax=axes, label="Days per bin", shrink=0.79, pad=0.025)
    figure.suptitle(f"Observed versus predicted flow  |  Spatial validation, Population A ({len(data):,} matched days)",
                    x=0.025, ha="left", fontweight="bold")
    figure.supxlabel("Observed discharge (mm/day)")
    figure.supylabel("Predicted discharge (mm/day)")
    finish(figure, staging, "spatial_observed_vs_predicted")


def residual_panels(data, staging):
    import matplotlib.colors as colors
    import matplotlib.pyplot as plt
    import numpy as np

    figure, axes = plt.subplots(1, 2, figsize=(10.3, 4.08), sharex=True, sharey=True, layout="constrained")
    observed = data[:, 0]
    residuals = (data[:, 2] - observed, data[:, 3] - observed)
    def signed_log(value):
        return np.sign(value) * np.log1p(np.abs(value))
    bound = max(float(np.abs(values).max()) for values in residuals)
    limit = float(observed.max())
    edges_x = np.linspace(0, np.log1p(limit), 53)
    edges_y = np.linspace(-np.log1p(bound), np.log1p(bound), 56)
    histograms = [np.histogram2d(np.log1p(observed), signed_log(values), bins=(edges_x, edges_y))[0]
                  for values in residuals]
    require(all(hist.sum() == len(observed) for hist in histograms), "Residual grid lost cases.")
    norm = colors.LogNorm(1, max(hist.max() for hist in histograms))
    residual_ticks = [v for v in (-300, -100, -30, -10, -3, -1, 0, 1, 3, 10, 30, 100, 300) if abs(v) <= bound]
    for (axis, hist, arm) in zip(axes, histograms, ARMS[1:], strict=True):
        mesh = axis.pcolormesh(edges_x, edges_y, np.ma.masked_equal(hist.T, 0), cmap="viridis", norm=norm)
        axis.axhline(0, lw=0.9, color="#616973", ls="--")
        axis.set_title(arm[1], loc="left", fontweight="bold")
        flow_ticks(axis.xaxis, np.log1p, limit)
        axis.set_yticks([signed_log(v) for v in residual_ticks], labels=[f"{v:g}" for v in residual_ticks])
    figure.colorbar(mesh, ax=axes, label="Days per bin", shrink=0.82, pad=0.025)
    figure.suptitle("Ridge residuals by observed flow  |  Spatial validation, Population A",
                    x=0.025, ha="left", fontweight="bold")
    figure.supxlabel("Observed discharge (mm/day)")
    figure.supylabel("Predicted − observed (mm/day, signed log spacing)")
    finish(figure, staging, "spatial_ridge_residuals")


def hydrograph_panels(examples, thresholds, staging):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    import numpy as np

    figure, axes = plt.subplots(3, 2, figsize=(11.8, 8.2))
    figure.subplots_adjust(left=0.08, right=0.985, bottom=0.085, top=0.90, hspace=0.48, wspace=0.20)
    styles = (("Observed", "#151b22", "-"), (ARMS[0][1], ARMS[0][2], "--"),
              (ARMS[1][1], ARMS[1][2], "-"), (ARMS[2][1], ARMS[2][2], "-"))
    for axis, (event, labels, values) in zip(axes.flat, examples):
        gauge = event["gauge_id"]
        first, last = (date.fromisoformat(event[k]) for k in ("event_first", "event_last"))
        axis.axvspan(first, last, color="#dce6ed", label="Complete event", zorder=0)
        axis.axhline(thresholds[gauge], color="#7f8791", lw=0.8, ls=":", label="Observed Q95")
        for values_i, (name, color, linestyle) in zip(np.asarray(values).T, styles, strict=True):
            axis.plot(labels, values_i, label=name, c=color, linestyle=linestyle, lw=1.45)
        axis.set_title(f"{STRATA[event['stratum']]}  |  {gauge}  |  {first.year}", loc="left", fontweight="bold")
        axis.set_ylim(bottom=0)
        axis.set_xlim(labels[0], labels[-1])
        axis.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=5))
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        axis.grid(axis="y", alpha=0.2)
    axes[-1, -1].set_visible(False)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    order = (2, 3, 4, 5, 1, 0)
    figure.legend([handles[i] for i in order], [labels[i] for i in order], loc="lower center",
                  bbox_to_anchor=(0.51, 0.017), ncol=6, frameon=False)
    figure.suptitle("Representative high-flow events  |  Spatial validation, Population A",
                    x=0.08, y=0.97, ha="left", fontweight="bold")
    figure.supylabel("Daily discharge (mm/day)", x=0.020)
    finish(figure, staging, "spatial_event_hydrographs")


def run(root):
    report, case_file, scores, events, thresholds = verified_data(root)
    cases = spatial_cases(case_file)
    require(len(cases) == int(scores["scored_basins"]) and sum(map(len, cases.values())) == int(scores["scored_days"]),
            "The spatial figure cases differ from the verified design summary.")
    examples = hydrograph_examples(cases, events)
    destination = root / "outputs/figures/stage_04_baseline_v1"
    with TemporaryDirectory(prefix="hydroshift_figures_") as tmp:
        staging = Path(tmp)
        os.environ.setdefault("MPLCONFIGDIR", str(staging / "mplconfig"))
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        with plt.rc_context({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False}):
            data = np.asarray([value for gauge in cases.values() for value in gauge.values()])
            density_panels(data, scores, staging)
            residual_panels(data, staging)
            hydrograph_panels(examples, thresholds, staging)
        audit = [
            {**{k: event[k] for k in ("stratum", "gauge_id", "fold", "event_first", "event_last",
                                     "observed_peak_date", "observed_peak_mm_day")},
             "display_first": labels[0].isoformat(), "display_last": labels[-1].isoformat()}
            for event, labels, _ in examples
        ]
        (staging / "hydrograph_windows.csv").write_bytes(csv_payload(audit))
        files = {path.name: file_digest(path) for path in sorted(staging.iterdir()) if path.is_file()}
        receipt = {
            "status": "passed", "score_sha256": SCORE_SHA, "scored_case_sha256": report["scored_case_sha256"],
            "spatial_days": len(data), "spatial_gauges": len(cases), "hydrographs": audit,
            "files": files, "matplotlib": matplotlib.__version__,
            "source_script_sha256": file_digest(Path(__file__).resolve()),
        }
        (staging / "report.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        for name in (*files, "report.json"):
            path = destination / name
            content = (staging / name).read_bytes()
            if path.exists():
                require(path.read_bytes() == content, f"Existing figure artifact differs: {path}.")
            else:
                write_atomic(path, content)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(run(args.project_root.resolve()), indent=2))
