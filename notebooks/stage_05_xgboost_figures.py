"""Render the fixed spatial XGBoost and Ridge comparisons."""

from datetime import date

from stage_04_baseline_figures import STRATA, finish, flow_ticks, hydrograph_examples
from src.data.development_profile import require

MODELS = (
    ("regional_reference_mm_day", "reference", "Regional median", "#78828c", ":"),
    ("B1_mm_day", "B1", "Daymet Ridge", "#1e568c", "--"),
    ("B2_mm_day", "B2", "PARDIG-LR Ridge", "#a04625", "--"),
    ("E1_mm_day", "E1", "Daymet XGBoost", "#1e568c", "-"),
    ("E2_mm_day", "E2", "PARDIG-LR XGBoost", "#a04625", "-"),
)


def density_figure(data, metrics, staging, residuals):
    import matplotlib.colors as colors
    import matplotlib.pyplot as plt
    import numpy as np

    indices = (1, 2, 3, 4) if residuals else (1, 2, 3, 4, 0)
    figure, axes = plt.subplots(2, 2 if residuals else 3, figsize=(9.6 if residuals else 12.4, 7.5),
                                sharex=True, sharey=True, layout="constrained")
    observed = data[:, 0]
    limit = float(observed.max()) if residuals else float(data.max())
    edges_x = np.linspace(0, np.log1p(limit), 51)
    predicted = [data[:, index + 1] for index in indices]
    if residuals:
        series = [value - observed for value in predicted]
        bounds = max(float(np.abs(value).max()) for value in series)
        upper = np.log1p(bounds)
        edges_y = np.linspace(-upper, upper, 55)
        transformed = [np.sign(value) * np.log1p(np.abs(value)) for value in series]
    else:
        edges_y = edges_x
        transformed = [np.log1p(value) for value in predicted]
    histograms = [np.histogram2d(np.log1p(observed), values, bins=(edges_x, edges_y))[0] for values in transformed]
    require(all(hist.sum() == len(observed) for hist in histograms), "A spatial figure omitted matched cases.")
    norm = colors.LogNorm(1, max(hist.max() for hist in histograms))
    active = axes.flat[:len(indices)]
    for axis, hist, index in zip(active, histograms, indices, strict=True):
        _, arm, title, _, _ = MODELS[index]
        mesh = axis.pcolormesh(edges_x, edges_y, np.ma.masked_equal(hist.T, 0), norm=norm, cmap="viridis")
        axis.set_title(title, loc="left", fontweight="bold")
        flow_ticks(axis.xaxis, np.log1p, limit)
        if residuals:
            axis.axhline(0, color="#59636d", lw=0.9, ls="--")
            ticks = [value for value in (-300, -100, -30, -10, -3, -1, 0, 1, 3, 10, 30, 100, 300) if abs(value) <= bounds]
            axis.set_yticks([np.sign(value) * np.log1p(abs(value)) for value in ticks], labels=[str(v) for v in ticks])
        else:
            axis.plot([0, edges_x[-1]], [0, edges_x[-1]], color="#59636d", lw=0.9, ls="--")
            flow_ticks(axis.yaxis, np.log1p, limit)
            axis.set_aspect("equal", adjustable="box")
            axis.text(0.04, 0.94, f"Equal-basin MAE {metrics[arm]:.2f}", va="top", transform=axis.transAxes,
                      bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.90, "pad": 2})
    for axis in axes.flat[len(indices):]:
        axis.set_visible(False)
    figure.colorbar(mesh, ax=list(active), label="Days per bin", shrink=0.81)
    figure.suptitle(f"{'Residuals' if residuals else 'Observed versus predicted flow'} · Spatial validation · {len(data):,} matched days",
                    fontweight="bold")
    figure.supxlabel("Observed discharge (mm/day)")
    figure.supylabel("Predicted − observed (mm/day, signed log spacing)" if residuals else "Predicted discharge (mm/day)")
    finish(figure, staging, "spatial_residuals" if residuals else "spatial_observed_vs_predicted")


def representative_hydrographs(cases, events, thresholds, staging):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    import numpy as np

    examples = hydrograph_examples(cases, events)
    figure, axes = plt.subplots(3, 2, figsize=(12, 8.5))
    figure.subplots_adjust(left=0.09, right=0.98, bottom=0.10, top=0.91, hspace=0.48, wspace=0.20)
    styles = [("Observed", "#1b232d", "-"), *((name, color, style) for _, _, name, color, style in MODELS)]
    selections = []
    for axis, (event, labels, values) in zip(axes.flat, examples):
        gauge = event["gauge_id"]
        start, end = (date.fromisoformat(event[key]) for key in ("event_first", "event_last"))
        axis.axvspan(start, end, color="#e2ebf2", zorder=0, label="Complete event")
        axis.axhline(thresholds[gauge], color="#677484", lw=0.85, ls=":", label="Observed Q95")
        for column, (name, color, style) in zip(np.asarray(values).T, styles, strict=True):
            axis.plot(labels, column, c=color, ls=style, lw=1.45, label=name)
        axis.set_title(f"{STRATA[event['stratum']]} · {gauge} · {start.year}", loc="left", fontweight="bold")
        axis.set_ylim(bottom=0)
        axis.set_xlim(labels[0], labels[-1])
        axis.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=5))
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        axis.grid(axis="y", alpha=0.2)
        fields = ("stratum", "gauge_id", "fold", "event_first", "event_last", "observed_peak_date", "observed_peak_mm_day")
        selections.append({**{key: event[key] for key in fields},
                           "display_first": labels[0].isoformat(), "display_last": labels[-1].isoformat()})
    axes[-1, -1].set_visible(False)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    order = list(range(2, len(labels))) + [1, 0]
    figure.legend([handles[i] for i in order], [labels[i] for i in order], loc="lower center",
                  bbox_to_anchor=(0.5, 0.035), ncol=4, frameon=False)
    figure.suptitle("Representative high-flow events · Spatial validation", fontweight="bold")
    figure.supylabel("Daily discharge (mm/day)", x=0.023)
    finish(figure, staging, "spatial_event_hydrographs")
    return selections
