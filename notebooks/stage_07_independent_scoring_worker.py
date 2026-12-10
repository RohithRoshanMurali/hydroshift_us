"""Unprivileged Stage 07 scoring from a read-only locked CSV and date-window projection."""

import json
import os
import platform
import resource
import shutil
import sys
import unittest
from datetime import date
from hashlib import file_digest
from pathlib import Path
from time import perf_counter

from stage_07_training_isolation import prove_denial, restrict, verify, verify_worker

CODE = Path(__file__).resolve().parents[1]
STAGE = CODE.parent
INPUT, OUTPUT = STAGE / "input", STAGE / "output"
sys.path.insert(0, str(CODE))


def plot_results(output, dates, predictions, observed, population, peaks):
    import matplotlib.pyplot as plt
    import numpy as np

    from src.evaluation.independent_scoring import SLOTS, write_csv

    positions = {d: i for i, d in enumerate(dates)}
    joined = [(g, d, obs.depth) for g in sorted(observed) for d, obs in sorted(observed[g].items())]
    labels = ("Regional median", "Daymet Ridge", "PARDIG-LR Ridge", "Daymet XGBoost",
              "PARDIG-LR XGBoost", "Daymet LSTM", "PARDIG-LR LSTM")
    if joined:
        actual = np.log1p([depth for _, _, depth in joined])
        predicted = np.log1p([predictions[g][positions[d], :, 1] for g, d, _ in joined])
        bound = max(actual.max(), predicted.max(), 1e-9)
        residual = predicted - actual[:, None]
        residual_bound = max(np.abs(residual).max(), 1e-9)
        for mode, filename in (("pair", "observed_vs_predicted.png"), ("residual", "residuals.png")):
            figure, axes = plt.subplots(2, 4, figsize=(14, 7), sharex=True, sharey=True, layout="constrained")
            panels = []
            for j, ax in enumerate(list(axes.flat)[:len(SLOTS)]):
                ordinate = predicted[:, j] if mode == "pair" else residual[:, j]
                vertical = (0, bound) if mode == "pair" else (-residual_bound, residual_bound)
                collection = ax.hexbin(actual, ordinate, gridsize=38, extent=(0, bound, *vertical),
                                       mincnt=1, bins="log", cmap="viridis", linewidths=0)
                panels.append(collection)
                if mode == "pair":
                    ax.plot([0, bound], [0, bound], color="black", linewidth=0.8, linestyle="--")
                else:
                    ax.axhline(0, linestyle="--", color="black", linewidth=0.8)
                ax.set_title(labels[j])
            high = max([2, *(float(p.get_array().max()) for p in panels if len(p.get_array()))])
            for panel in panels:
                panel.set_clim(1, high)
            axes.flat[-1].set_axis_off()
            figure.colorbar(panels[0], ax=list(axes.flat), label="Matched basin-days per bin", shrink=.82)
            figure.supxlabel("log(1 + observed discharge depth in mm/day)")
            figure.supylabel("log(1 + predicted depth)" if mode == "pair" else "log(1 + predicted depth) minus log(1 + observed depth)")
            figure.suptitle(f"Independent spatial evaluation · {len(joined):,} primary matched basin-days")
            figure.savefig(output / filename, dpi=160)
            plt.close(figure)
    else:
        for filename in ("observed_vs_predicted.png", "residuals.png"):
            figure, ax = plt.subplots(figsize=(7, 2))
            ax.text(.5, .5, "No eligible observations", ha="center", va="center")
            ax.set_axis_off()
            figure.savefig(output / filename, dpi=160)
            plt.close(figure)

    # Every ranking and its tie-break is declared in the outcome evaluation protocol.
    primary = [r for r in peaks if r["quality"] == "primary" and r["score_support"] == "supported"]
    tie = lambda row: (row["gauge_id"], row["event_first"], SLOTS.index(row["slot"]))
    chosen = []
    for stratum in sorted({meta["stratum"] for meta in population.values()}):
        subset = [r for r in primary if r["stratum"] == stratum and r["slot"] == SLOTS[0]]
        if subset:
            chosen.append((f"largest_observed_peak_{stratum}",
                           min(subset, key=lambda r: (-r["observed_peak_mm_day"], *tie(r)))))
    nonlinear = [r for r in primary if r["slot"] in SLOTS[3:]]
    if nonlinear:
        under = [r for r in nonlinear if r["peak_signed_error_mm_day"] < 0]
        if under:
            chosen.append(("largest_nonlinear_peak_underprediction",
                           min(under, key=lambda r: (r["peak_signed_error_mm_day"], *tie(r)))))
        chosen.append(("largest_nonlinear_absolute_timing_error",
                       min(nonlinear, key=lambda r: (-r["peak_timing_abs_days"], *tie(r)))))
    windows = {}
    for reason, row in chosen:
        key = row["gauge_id"], row["event_first"], row["event_last"]
        windows.setdefault(key, []).append((reason, row["slot"]))
    write_csv(output / "figure_event_selection.csv",
              [{"gauge_id": g, "event_first": a, "event_last": b, "selection_rule": rule, "slot_trigger": arm}
               for (g, a, b), choices in windows.items() for rule, arm in choices],
              ("gauge_id", "event_first", "event_last", "selection_rule", "slot_trigger"))
    count = max(1, len(windows))
    figure, axis = plt.subplots(count, 1, figsize=(11, 2.6 * count), squeeze=False, layout="constrained")
    for ax, ((g, first, last), selections) in zip(axis.flat, windows.items()):
        labels_days = dates[positions[date.fromisoformat(first)]:positions[date.fromisoformat(last)] + 1]
        ax.plot(labels_days, [observed[g][d].depth for d in labels_days], color="black", linewidth=2, label="Observed")
        colors = ("#777777", "#65a5c9", "#e9926d", "#26739f", "#cc5a26", "#16485f", "#8b3715")
        for j, label in enumerate(labels):
            ax.plot(labels_days, [predictions[g][positions[d], j, 1] for d in labels_days],
                    linewidth=1.15, color=colors[j], linestyle="--" if j <= 2 else "-", label=label)
        ax.set_title(f"{g} · {population[g]['stratum'].replace('_', ' ')} · {first}")
        ax.set_ylabel("mm/day")
    if windows:
        axis.flat[0].legend(ncols=4, fontsize=8)
    else:
        axis.flat[0].text(.5, .5, "No supported complete events", ha="center", va="center")
        axis.flat[0].set_axis_off()
    figure.savefig(output / "matched_event_hydrographs.png", dpi=160)
    plt.close(figure)


def main(mode):
    started = perf_counter()
    boundary = restrict(STAGE, Path(os.environ["HYDROSHIFT_WORKER_ROOT"]))
    verify_worker(STAGE, boundary)
    from stage_07_outcome_broker import no_external_requests

    network = no_external_requests()
    check = json.loads((INPUT / "permission_challenge.json").read_bytes())
    isolation = verify(STAGE, check)
    isolation["private_mount_namespace"] = True
    isolation["native_and_external_archive_access"] = "outside_staged_readable_filesystem"
    isolation["network"] = network
    if mode == "score":
        for name in ("predictions.csv", "windowed_observations.csv"):
            isolation["denials"][f"{name}_write"] = prove_denial(INPUT / name, os.O_WRONLY)
    isolation["only_windowed_protected_observations_staged"] = mode == "score"
    isolation["protected_series_payload_reads"] = 0  # full original members are outside this role
    (OUTPUT / "isolation.json").write_text(json.dumps(isolation, indent=2, sort_keys=True) + "\n")

    import matplotlib
    import numpy as np

    from src.evaluation import independent_scoring as scoring

    matplotlib.use("Agg")
    threads = {key: os.environ.get(key) for key in ("MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS")}
    memory = next(int(line.split()[1]) * 1024 for line in Path("/proc/meminfo").read_text().splitlines()
                  if line.startswith("MemAvailable:"))
    scoring.require(set(threads.values()) == {"2"} and memory >= 1024**3
                    and shutil.disk_usage(OUTPUT).free >= 1_000_000_000,
                    "CPU scoring runtime lacks the configured threads, available memory or temporary disk.")
    runtime = {"platform": platform.platform(), "python": platform.python_version(), "numpy": np.__version__,
               "matplotlib": matplotlib.__version__, "threads": threads, "available_memory_bytes": memory,
               "temporary_free_bytes": shutil.disk_usage(OUTPUT).free}
    (OUTPUT / "runtime.json").write_text(json.dumps(runtime, indent=2, sort_keys=True) + "\n")

    if mode == "preflight":
        suite = unittest.TestSuite()
        for source in ("test_stage_04_scoring_support.py", "test_stage_04_baseline_scores.py",
                       "test_stage_07_independent_scoring.py"):
            suite.addTests(unittest.defaultTestLoader.discover(str(CODE / "tests"), pattern=source))
        results = unittest.TextTestRunner(verbosity=2).run(suite)
        checked = {"tests": results.testsRun, "errors": len(results.errors), "failures": len(results.failures),
                   "skipped": len(results.skipped), "scientific_outcomes_read": 0}
        (OUTPUT / "tests.json").write_text(json.dumps(checked, sort_keys=True) + "\n")
        scoring.require(results.wasSuccessful() and results.testsRun > 0 and not results.skipped,
                        "A required live scientific test failed or was skipped.")
        return

    config = json.loads((INPUT / "scope.json").read_bytes())
    for name in ("predictions.csv", "windowed_observations.csv"):
        with (INPUT / name).open("rb") as source:
            scoring.require(file_digest(source, "sha256").hexdigest() == config["files"][name], "Staged scoring bytes differ.")
    population, stricter = config["primary"], config["stricter"]
    pred = scoring.load_predictions(INPUT / "predictions.csv", population, stricter)
    obs = scoring.load_observations(INPUT / "windowed_observations.csv", population)
    result = scoring.score(pred, obs, population, set(stricter), OUTPUT, figures=plot_results)
    scoring.require((result["locked_keys"], result["basins"], result["stricter_basins"]) == (138096, 24, 15),
                    "Scoring population differs from the locked cohort.")
    (OUTPUT / "scoring_result.json").write_text(json.dumps({
        **result, "windowed_observation_rows": sum(map(len, obs.values())),
        "worker_wall_seconds": perf_counter() - started, "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
        "model_fits": 0, "new_predictions": 0, "external_acquisition_bytes": 0,
    }, indent=2, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("preflight", "score"):
        raise SystemExit("Select one isolated worker role.")
    main(sys.argv[1])
