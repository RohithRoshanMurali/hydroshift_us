"""Render matched Stage 06 development figures and inspect prespecified basin failures."""

import json
import os
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from math import fsum
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import PROJECT_CONFIG, file_digest, save_bundle, write_atomic
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_05_xgboost_diagnostics import BASELINE_FIGURE_SHA
from colab_stage_05_xgboost_fit import read_json
from colab_stage_06_lstm_consolidated import CASE_COLUMNS
from src.data import development_profile as eda
from src.evaluation.baseline_splits import index_unique
from stage_04_baseline_figures import STRATA, finish, flow_ticks
from stage_06_lstm_startup import TABLES, VERSION

GAUGES = {"11180500", "08198500", "09306242", "10258000", "06154410"}
KEY_FIELDS = ("design", "fold", "gauge_id")
MODELS = ("reference", "B1", "B2", "E1", "E2", "E3", "E4")
NAMES = {"reference": "Regional median", "B1": "Daymet Ridge", "B2": "PARDIG-LR Ridge",
         "E1": "Daymet XGBoost", "E2": "PARDIG-LR XGBoost", "E3": "Daymet LSTM", "E4": "PARDIG-LR LSTM"}
DESIGNS = ("spatial", "temporal", "combined")
ARMS = ("E1", "E2", "E3", "E4")


def load_cases(path, expected):
    import numpy as np

    grouped, spatial, named = defaultdict(list), defaultdict(dict), defaultdict(list)
    counts = Counter()
    fields = ("observed_mm_day", "regional_reference_mm_day", *(f"{arm}_mm_day" for arm in MODELS[1:]))
    with ExitStack() as stack:
        for row in read_gzip_csv(stack, path, CASE_COLUMNS):
            key = tuple(row[name] for name in KEY_FIELDS)
            design, _, gauge = key
            counts[design] += 1
            values = tuple(float(row[field]) for field in fields)
            quality, high = row["discharge_qc"], row["above_Q95"] == "True"
            grouped[key].append((values, quality, high))
            if design == "spatial":
                day = date.fromisoformat(row["target_date_label"])
                eda.require(day not in spatial[gauge], f"Repeated spatial holdout day: {gauge}/{day}.")
                spatial[gauge][day] = values
            if gauge in GAUGES:
                named[key].append((values[0], quality, high))
    eda.require(dict(counts) == expected, "Diagnostic case counts differ from the verified matched scores.")
    for key, rows in grouped.items():
        values, quality, high = zip(*rows, strict=True)
        grouped[key] = (np.asarray(values, dtype=np.float64), np.asarray(quality), np.asarray(high))
    return grouped, spatial, named


def named_failures(named, coverage, scores):
    import numpy as np

    output = []
    for row in scores:
        gauge = row["gauge_id"]
        if gauge not in GAUGES:
            continue
        key = tuple(row[field] for field in KEY_FIELDS)
        fixed = coverage[key]
        primary = row["quality"] == "primary"
        high = row["flow"] == "high_flow"
        days = [depth for depth, quality, is_high in named.get(key, ())
                if (primary or quality == "A") and (not high or is_high)]
        eda.require(len(days) == int(row["available_days"]), f"Named basin denominator changed: {key}.")
        mean = fsum(days) / len(days) if days else None
        metrics = {field: value for field, value in row.items()
                   if field.startswith(("candidate_", "comparator_", "reference_"))}
        output.append({**{field: row[field] for field in (*KEY_FIELDS, "stratum", "candidate", "comparator", "quality", "flow",
                                                          "available_days", "scored_days", "complete_events_scored", "support_status")},
                       "predictor_keys": int(fixed["predictor_keys"]), "observed_Q95_mm_day": fixed["observed_Q95_mm_day"],
                       "mean_observed_mm_day": mean, "sum_observed_depth_mm": fsum(days) if days else None,
                       "nse_observation_sum_squared_deviation": float(np.sum((np.asarray(days) - mean) ** 2)) if days else None,
                       "observed_zero_days": days.count(0.0), **metrics})
    eda.require({row["gauge_id"] for row in output} == GAUGES, "A prespecified basin is missing from the failure audit.")
    return output


def residual_summary(grouped, coverage):
    import numpy as np

    pooled = defaultdict(list)
    for key, (data, quality, high) in grouped.items():
        fixed = coverage[key]
        for mask, allowed in (("primary", np.ones(len(data), dtype=bool)), ("A_only", quality == "A")):
            for flow, subset in (("all_flow", allowed), ("high_flow", allowed & high)):
                if flow == "high_flow" and fixed[f"{mask}_high_flow_support"] != "supported":
                    continue
                if flow == "all_flow" and fixed["overall_MAE_RMSE_supported" if mask == "primary"
                                                 else "A_only_overall_MAE_RMSE_supported"] != "True":
                    continue
                pooled[key[0], mask, flow, key[2]].append(data[subset, 1:] - data[subset, :1])
    result = defaultdict(list)
    for (design, mask, flow, gauge), arrays in pooled.items():
        predictions = np.concatenate(arrays, axis=0)
        for arm, values in zip(MODELS, predictions.T, strict=True):
            result[design, mask, flow, arm].append((gauge, values))
    rows = []
    for (design, mask, flow, arm), values in sorted(result.items()):
        errors = np.concatenate([v for _, v in values])
        q05, median, q95 = np.quantile(errors, (0.05, 0.50, 0.95))
        rows.append({"design": design, "quality": mask, "flow": flow, "arm": arm, "basins": len(values),
                     "scored_days": len(errors), "mean_signed_error_equal_basin_mm_day": fsum(float(v.mean()) for _, v in values) / len(values),
                     "residual_day_q05_mm_day": float(q05), "residual_day_median_mm_day": float(median),
                     "residual_day_q95_mm_day": float(q95)})
    return rows


def density_figure(data, design, staging, residuals):
    import matplotlib.colors as colors
    import matplotlib.pyplot as plt
    import numpy as np

    figure, axes = plt.subplots(2, 2, sharex=True, sharey=True, layout="constrained", figsize=(9, 7))
    observed = data[:, 0]
    predicted = [data[:, MODELS.index(arm) + 1] for arm in ARMS]
    bound = max(1.0, float(data.max()))
    xedges = np.linspace(0, np.log1p(bound), 52)
    if residuals:
        raw = [values - observed for values in predicted]
        ybound = max(1.0, *(float(np.abs(values).max()) for values in raw))
        yedges = np.linspace(-np.log1p(ybound), np.log1p(ybound), 56)
        transformed = [np.sign(values) * np.log1p(np.abs(values)) for values in raw]
    else:
        yedges = xedges
        transformed = [np.log1p(values) for values in predicted]
    histograms = [np.histogram2d(np.log1p(observed), values, bins=(xedges, yedges))[0] for values in transformed]
    eda.require(all(hist.sum() == len(data) for hist in histograms), "A matched case fell outside the figure bins.")
    norm = colors.LogNorm(1, max(hist.max() for hist in histograms))
    for axis, hist, arm in zip(axes.flat, histograms, ARMS, strict=True):
        mesh = axis.pcolormesh(xedges, yedges, np.ma.masked_equal(hist.T, 0), cmap="viridis", norm=norm)
        axis.set_title(NAMES[arm], loc="left")
        flow_ticks(axis.xaxis, np.log1p, bound)
        if residuals:
            axis.axhline(0, color="#59636d", lw=0.9, ls="--")
            ticks = [x for x in (-300, -100, -30, -10, -3, -1, 0, 1, 3, 10, 30, 100, 300) if abs(x) <= ybound]
            axis.set_yticks([np.sign(x) * np.log1p(abs(x)) for x in ticks], labels=[str(x) for x in ticks])
        else:
            axis.plot([0, xedges[-1]], [0, xedges[-1]], color="#59636d", lw=0.9, ls="--")
            flow_ticks(axis.yaxis, np.log1p, bound)
            axis.set_aspect("equal", adjustable="box")
    figure.colorbar(mesh, ax=list(axes.flat), label="Matched days per bin", shrink=0.82)
    title = "Residuals" if residuals else "Observed versus predicted discharge"
    figure.suptitle(f"{title} | {design.capitalize()} | {len(data):,} matched days")
    figure.supxlabel("Observed discharge (mm/day)")
    figure.supylabel("Predicted minus observed discharge (mm/day)" if residuals else "Predicted discharge (mm/day)")
    finish(figure, staging, f"{design}_{'residuals' if residuals else 'observed_vs_predicted'}")


def hydrographs(spatial, coverage, windows, staging):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    import numpy as np

    figure, axes = plt.subplots(3, 2, figsize=(12, 9))
    figure.subplots_adjust(left=0.09, right=0.97, bottom=0.11, top=0.91, hspace=0.56, wspace=0.25)
    styles = (("Observed", "#121a26", "-"), ("E1", "#1e568c", "--"), ("E2", "#a04625", "--"),
              ("E3", "#1e568c", "-"), ("E4", "#a04625", "-"))
    columns = {name: index for index, name in enumerate(("Observed", *MODELS))}
    rows = []
    eda.require(len(windows) == 5 and {row["stratum"] for row in windows} == set(STRATA), "Pinned hydrograph examples differ.")
    for axis, window in zip(axes.flat, windows):
        gauge, fold = window["gauge_id"], window["fold"]
        first, last, start, end, peak = (date.fromisoformat(window[k]) for k in
                                       ("display_first", "display_last", "event_first", "event_last", "observed_peak_date"))
        labels = [first + step * eda.DAY for step in range((last - first).days + 1)]
        data = np.asarray([spatial[gauge][day] for day in labels])
        eda.require(spatial[gauge][peak][0] == float(window["observed_peak_mm_day"]), "Pinned observed hydrograph peak differs.")
        for day, values in zip(labels, data, strict=True):
            rows.append({"gauge_id": gauge, "fold": fold, "stratum": window["stratum"], "target_date_label": day.isoformat(),
                         "in_event": start <= day <= end, "observed_mm_day": float(values[0]),
                         **{f"{arm}_mm_day": float(value) for arm, value in zip(MODELS, values[1:], strict=True)}})
        axis.axvspan(start, end, color="#e3ecf3", zorder=0, label="Complete event")
        axis.axhline(float(coverage["spatial", fold, gauge]["observed_Q95_mm_day"]), color="#677484", ls=":", lw=0.8, label="Observed Q95")
        for name, color, line in styles:
            axis.plot(labels, data[:, columns[name]], c=color, ls=line, lw=1.4, label=NAMES.get(name, name))
        axis.set_title(f"{STRATA[window['stratum']]} | {gauge} | {start.year}", loc="left")
        axis.set_ylim(bottom=0)
        axis.set_xlim(first, last)
        axis.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=4))
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    axes[-1, -1].set_visible(False)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="lower center", ncol=4, frameon=False, bbox_to_anchor=(0.5, 0.025))
    figure.suptitle("Matched high-flow events | Spatial validation")
    figure.supylabel("Daily discharge (mm/day)", x=0.025)
    finish(figure, staging, "spatial_event_hydrographs")
    return rows


def run(root, project):
    import numpy as np

    outputs = root / project["paths"]["outputs"]
    scores = root / TABLES / "consolidated"
    score_path = scores / "report.json"
    score = read_json(score_path)
    eda.require(score["status"] == "passed" and not any(score["scope"].values()), "The score scope differs.")
    for name, info in score["tables"].items():
        eda.require(file_digest(scores / name) == info["sha256"], f"Verified score table changed: {name}.")
    cases = root / score["scored_case_file"]
    eda.require(file_digest(cases) == score["scored_case_sha256"], "Verified scored cases changed.")
    grouped, spatial, named = load_cases(cases, score["scorable_cases"])
    coverage = index_unique(eda.read_csv(scores / "high_flow_coverage.csv"), KEY_FIELDS)
    baseline_figures = outputs / "figures/stage_04_baseline_v1"
    baseline_report = baseline_figures / "report.json"
    windows_path = baseline_figures / "hydrograph_windows.csv"
    eda.require(file_digest(baseline_report) == BASELINE_FIGURE_SHA and file_digest(windows_path)
                == read_json(baseline_report)["files"][windows_path.name], "The Stage 04 matched hydrograph windows changed.")
    diagnostics = outputs / "tables" / VERSION / "diagnostics"
    figure_dir = outputs / "figures" / VERSION / "diagnostics"
    tables = {"named_gauge_failures": named_failures(named, coverage, eda.read_csv(scores / "basin_fold_scores.csv")),
              "residual_summary": residual_summary(grouped, coverage),
              "wet_maritime_and_semi_arid": [row for row in eda.read_csv(scores / "hydroclimatic_summary.csv")
                                            if row["stratum"] in ("wet_maritime", "semi_arid")]}
    denominators = {(row["design"], row["quality"], row["flow"]): (int(row["scored_basins"]), int(row["scored_days"]))
                    for row in eda.read_csv(scores / "design_summary.csv") if row["population"] == "A"}
    eda.require(all((row["basins"], row["scored_days"]) == denominators[row["design"], row["quality"], row["flow"]]
                    for row in tables["residual_summary"]), "Residual support differs from the matched scores.")
    with TemporaryDirectory(prefix="hydroshift_lstm_diagnostics_") as tmp:
        staging = Path(tmp)
        os.environ.setdefault("MPLCONFIGDIR", str(staging / "mplconfig"))
        import matplotlib

        matplotlib.use("Agg")
        for design in DESIGNS:
            data = np.concatenate([values[0] for key, values in grouped.items() if key[0] == design])
            density_figure(data, design, staging, residuals=False)
            density_figure(data, design, staging, residuals=True)
        tables["matched_hydrographs"] = hydrographs(spatial, coverage, list(eda.read_csv(windows_path)), staging)
        figures = {}
        for path in sorted(staging.glob("*.png")):
            target = figure_dir / path.name
            if not target.exists():
                write_atomic(target, path.read_bytes())
            eda.require(file_digest(path) == file_digest(target), f"A diagnostic figure already exists with different bytes: {path.name}.")
            figures[str(target.relative_to(root))] = file_digest(target)
    report = {"status": "passed", "score_sha256": file_digest(score_path), "scored_case_sha256": file_digest(cases),
              "scorable_cases": score["scorable_cases"], "figures": figures,
              "hydrograph_window_sha256": file_digest(windows_path),
              "scope": {"fit_attempts": 0, "new_outcome_accesses": 0, "protected_outcome_files_opened": 0}}
    save_bundle(diagnostics, tables, report)
    path = diagnostics / "report.json"
    return {"status": "passed", "report": str(path.relative_to(root)), "report_sha256": file_digest(path),
            "tables": {name: item["rows"] for name, item in report["tables"].items()}, "figures": list(figures)}


if __name__ == "__main__":
    import yaml

    project_config = yaml.safe_load((ROOT / PROJECT_CONFIG).read_bytes())
    print(json.dumps(run(ROOT, project_config), indent=2))
