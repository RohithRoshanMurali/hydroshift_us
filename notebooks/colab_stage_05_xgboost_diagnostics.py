"""Run the prespecified Stage 05 failure diagnostics and spatial figures."""

import argparse
import json
import os
import resource
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, csv_payload, file_digest, save_bundle, write_atomic
from colab_stage_04_s2_score import read_gzip_csv
from colab_stage_05_xgboost_fit import FREEZE_SHA, build_features, feature_rows, keys_digest, load_frozen, read_json
from colab_stage_05_xgboost_freeze import audit_outer_keys, checked_file
from colab_stage_05_xgboost_score import CASE_COLUMNS, SCORE_TABLES
from src.data import development_profile as eda
from src.evaluation import xgboost_diagnostics as diagnostics
from src.evaluation.baseline_splits import index_unique
from src.models.development_baselines import role_keys, training_observations
from stage_04_baseline_figures import hydrograph_examples
from stage_05_xgboost_fit_audit import MANIFEST
from stage_05_xgboost_figures import MODELS, density_figure, representative_hydrographs

SCORE_SHA = "a38b1274c6c0d621a95c13771ec786efaa792784f9d33ec463c77e8e75189a6d"
FIT_AUDIT_SHA = "dadbe6a62ae554d16627feff5f36c1dbbb50eac708f69c31802030cfd4c496d6"
BASELINE_FIGURE_SHA = "c94c8c6bd2e697820c6ec444629f3a1c7bcec2f489d2586f615f7bb6608fcba3"
VERSION = "stage_05_xgboost_diagnostics_v1"
GAUGES = {"09306242", "10258000", "06154410"}


def verified_scores(root, outputs):
    score_dir = outputs / "tables" / SCORE_TABLES
    score_path = score_dir / "report.json"
    checked_file(root, str(score_path.relative_to(root)), SCORE_SHA)
    report = read_json(score_path)
    eda.require(report["status"] == "passed" and report["fit_manifest_sha256"] == FIT_AUDIT_SHA
                and not any(report["scope"].values()), "Stage 05 scoring provenance or scope differs.")
    fit_path = outputs / "tables" / MANIFEST / "report.json"
    checked_file(root, str(fit_path.relative_to(root)), FIT_AUDIT_SHA)
    for name, info in report["tables"].items():
        checked_file(root, str((score_dir / name).relative_to(root)), info["sha256"])
    for relative, digest in report["provenance"].items():
        checked_file(root, relative, digest)
    checked_file(root, report["scored_case_file"], report["scored_case_sha256"])
    return score_dir, report


def load_cases(path, expected):
    """Read the frozen scored cases for the spatial diagnostics and the three named gauges."""
    spatial, by_fold, gauges = defaultdict(dict), defaultdict(list), defaultdict(list)
    counts = Counter()
    with ExitStack() as stack:
        for row in read_gzip_csv(stack, path, CASE_COLUMNS):
            counts[row["design"]] += 1
            gauge = row["gauge_id"]
            if row["design"] == "spatial":
                target = date.fromisoformat(row["target_date_label"])
                eda.require(target not in spatial[gauge], f"Repeated spatial prediction for {gauge} {target}.")
                spatial[gauge][target] = tuple(float(row[name]) for name in ("observed_mm_day", *(m[0] for m in MODELS)))
                by_fold[row["fold"]].append((gauge, row["target_date_label"]))
            if gauge in GAUGES:
                gauges[row["design"], row["fold"], gauge].append((float(row["observed_mm_day"]), row["discharge_qc"]))
    eda.require(dict(counts) == expected, "The diagnostic observation counts differ from the verified score receipt.")
    return spatial, by_fold, gauges


def gauge_failures(gauges, score_dir, coverage):
    import numpy as np

    rows = []
    for row in eda.read_csv(score_dir / "basin_fold_scores.csv"):
        if row["gauge_id"] not in GAUGES or row["flow"] != "all_flow" or row["comparator"] not in ("B1", "B2"):
            continue
        key = row["design"], row["fold"], row["gauge_id"]
        original = coverage[key]
        pairs = gauges.get(key, ())
        primary = row["quality"] == "primary"
        value = np.asarray([depth for depth, qc in pairs if primary or qc == "A"], dtype=np.float64)
        count = int(original["reference_days" if primary else "A_only_days"])
        eda.require(len(value) == int(row["available_days"]) == count,
                    f"Frozen observation denominator changed for {key} {row['quality']}.")
        mean = float(value.mean()) if count else None
        metric_names = ("MAE", "RMSE", "PBIAS", "NSE", "KGE2009")
        metrics = {f"{role}_{metric}{suffix}": row[f"{role}_{metric}{suffix}"]
                   for role in ("candidate", "comparator") for metric in metric_names for suffix in ("", "_status")}
        rows.append({**{field: row[field] for field in ("design", "fold", "gauge_id", "stratum", "quality",
                                                       "candidate", "comparator", "support_status")},
                     "predictor_keys": int(original["predictor_keys"]), "available_observed_days": count,
                     "scored_days": int(row["scored_days"]), "mean_observed_mm_day": mean,
                     "sum_observed_depth_mm": float(value.sum()) if count else None,
                     "nse_observation_sum_squared_deviation": float(np.sum((value - mean)**2)) if count else None,
                     "observed_zero_days": int(np.count_nonzero(value == 0)), **metrics,
                     "high_flow_support": original[f"{row['quality']}_high_flow_support"]})
    eda.require({row["gauge_id"] for row in rows} == GAUGES, "A prespecified failure-analysis gauge is missing.")
    return rows


def spatial_residuals(outer, frozen_directory, source, flags, features, inventory, cases, by_fold):
    import numpy as np

    audit = index_unique(eda.read_csv(frozen_directory / "outer_key_audit.csv"), ("design", "fold"))
    single, pairs, supports = [], [], []
    for key, roles in outer.items():
        if key[0] != "spatial":
            continue
        fold = key[1]
        train = role_keys(roles["train"])
        candidates = set(train)
        eligible = set(training_observations(eda.read_csv(source), candidates, flags))
        train_keys = [case for case in train if case in eligible]
        holdout_keys = role_keys(roles["validation"])
        audit_outer_keys(train, train_keys, holdout_keys, audit[key])
        test_keys = by_fold[fold]
        eda.require(set(test_keys) <= set(holdout_keys) and set(test_keys).isdisjoint(candidates),
                    f"Matched residual cases leave the held-out roles in {fold}.")
        scored_values = np.asarray([cases[gauge][date.fromisoformat(label)] for gauge, label in test_keys])
        supports.append({"fold": fold, "training_rows": len(train_keys), "training_sha256": keys_digest(train_keys),
                         "held_out_rows": len(test_keys), "held_out_sha256": keys_digest(test_keys)})
        for arm in ("E1", "E2"):
            arm_index = next(i + 1 for i, item in enumerate(MODELS) if item[1] == arm)
            fitted = feature_rows(features, roles["train"], train_keys, arm, len(train_keys), len(inventory))
            held_out = feature_rows(features, roles["validation"], test_keys, arm, len(test_keys), len(inventory))
            residuals = scored_values[:, arm_index] - scored_values[:, 0]
            bins, crossed = diagnostics.residual_tables(fold, arm, inventory, fitted, held_out, train_keys, test_keys, residuals)
            single.extend(bins)
            pairs.extend(crossed)
    return single, pairs, supports


def spatial_figures(root, outputs, score_dir, cases, coverage, score):
    import numpy as np

    events = [row for row in eda.read_csv(score_dir / "peak_event_scores.csv")
              if (row["design"], row["quality"], row["candidate"], row["comparator"]) == ("spatial", "primary", "E2", "E1")]
    thresholds = {key[2]: float(value["observed_Q95_mm_day"]) for key, value in coverage.items() if key[0] == "spatial"}
    expected = next(row for row in score["primary_scores"] if (row["design"], row["flow"]) == ("spatial", "all_flow"))
    metrics = {arm: expected[f"{arm}_MAE_mm_day"] for _, arm, *_ in MODELS}
    data = np.asarray([values for gauge in cases.values() for values in gauge.values()], dtype=np.float64)
    eda.require(len(data) == expected["scored_days"] and len(cases) == expected["scored_basins"] and np.isfinite(data).all(),
                "The spatial plots differ from the matched scoring population.")
    baseline_dir = outputs / "figures" / "stage_04_baseline_v1"
    checked_file(root, str((baseline_dir / "report.json").relative_to(root)), BASELINE_FIGURE_SHA)
    baseline_report = read_json(baseline_dir / "report.json")
    checked_file(root, str((baseline_dir / "hydrograph_windows.csv").relative_to(root)),
                 baseline_report["files"]["hydrograph_windows.csv"])
    with TemporaryDirectory(prefix="hydroshift_stage05_figures_") as tmp:
        staging = Path(tmp)
        os.environ.setdefault("MPLCONFIGDIR", str(staging / "mplconfig"))
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        with plt.rc_context({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False}):
            density_figure(data, metrics, staging, residuals=False)
            density_figure(data, metrics, staging, residuals=True)
            windows = representative_hydrographs(cases, events, thresholds, staging)
        eda.require(csv_payload(windows) == (baseline_dir / "hydrograph_windows.csv").read_bytes(),
                    "The representative windows differ from the Stage 04 selection.")
        destination = outputs / "figures" / VERSION
        files = {}
        for path in sorted(staging.glob("*.png")):
            output = destination / path.name
            digest = file_digest(path)
            if not output.exists():
                write_atomic(output, path.read_bytes())
            relative = str(output.relative_to(root))
            checked_file(root, relative, digest)
            files[relative] = digest
    return windows, files, matplotlib.__version__


def run(root, project):
    start = perf_counter()
    outputs = root / project["paths"]["outputs"]
    score_dir, score = verified_scores(root, outputs)
    _, freeze_dir, freeze, baseline_spec, source, outer, inventory, statics, _ = load_frozen(root, project)
    provenance = {str(path.relative_to(root)): file_digest(path) for path in (
        Path(__file__).resolve(), Path(diagnostics.__file__), ROOT / "notebooks" / "stage_05_xgboost_figures.py",
        Path(hydrograph_examples.__code__.co_filename).resolve(),
    )}
    destination = outputs / "tables" / VERSION
    receipt = destination / "report.json"
    if receipt.exists():
        report = read_json(receipt)
        eda.require(report["status"] == "passed" and report["score_sha256"] == SCORE_SHA
                    and report["provenance"] == provenance, "Existing Stage 05 diagnostic receipt differs.")
        for name, info in report["tables"].items():
            checked_file(root, str((destination / name).relative_to(root)), info["sha256"])
        for relative, digest in report["figures"].items():
            checked_file(root, relative, digest)
    else:
        cases, by_fold, gauges = load_cases(root / score["scored_case_file"], score["scorable_cases"])
        coverage = index_unique(eda.read_csv(score_dir / "high_flow_coverage.csv"), ("design", "fold", "gauge_id"))
        contract = read_json(root / CONTRACT_PATH)
        features = build_features(source, statics, contract["period"], baseline_spec["arms"], inventory, freeze["features"])
        single, pairs, supports = spatial_residuals(outer, freeze_dir, source, baseline_spec["training"]["target_quality"],
                                                   features, inventory, cases, by_fold)
        eda.require(sum(row["held_out_rows"] for row in supports) == score["scorable_cases"]["spatial"],
                    "Spatial residual support differs from the frozen score receipt.")
        gauge_rows = gauge_failures(gauges, score_dir, coverage)
        windows, figures, matplotlib_version = spatial_figures(root, outputs, score_dir, cases, coverage, score)
        report = {"task": "05.7", "status": "passed", "score_sha256": SCORE_SHA, "fit_audit_sha256": FIT_AUDIT_SHA,
                  "freeze_sha256": FREEZE_SHA, "scored_case_sha256": score["scored_case_sha256"], "provenance": provenance,
                  "spatial_days": sum(row["held_out_rows"] for row in supports), "spatial_gauges": len(cases),
                  "training_quantiles": list(diagnostics.QUANTILES), "diagnostic_features": list(diagnostics.FEATURES),
                  "figures": figures, "matplotlib": matplotlib_version, "runtime_seconds": round(perf_counter() - start, 3),
                  "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                  "scope": {"model_fits": 0, "protected_outcome_files_opened": 0, "external_data_downloads": 0}}
        tables = {"residuals_by_predictor_bin": single, "residuals_by_rainfall_bin_pair": pairs,
                  "residual_fit_support": supports, "named_gauge_failures": gauge_rows, "hydrograph_windows": windows}
        save_bundle(destination, tables, report)
    return {"status": report["status"], "report": str(receipt.relative_to(root)), "report_sha256": file_digest(receipt),
            "table_rows": {name: info["rows"] for name, info in report["tables"].items()},
            "figures": list(report["figures"]), "spatial_days": report["spatial_days"],
            "spatial_gauges": report["spatial_gauges"], "runtime_seconds": report["runtime_seconds"], "scope": report["scope"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[name] = "1"
    import yaml

    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    print(json.dumps(run(root, project), indent=2))
