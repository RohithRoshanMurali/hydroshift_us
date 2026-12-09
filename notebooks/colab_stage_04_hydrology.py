"""Run Task 04.2 on verified development data and the Task 04.1 receipt."""

import argparse
import json
import sys
from datetime import date
from math import isfinite
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_stage_04_eda import CONTRACT_PATH, PROJECT_CONFIG, file_digest, save_bundle, verify_inputs
from src.data import development_profile as eda
from src.data import hydrological_diagnostics as hydro

EDA_RECEIPT_SHA = "38daba8bc44b7b3ef17933879037de72d467708b650cf3150ed634ad59d61f0a"


def verified_eda_reference(directory, input_receipts, expected_gauges):
    path = directory / "report.json"
    eda.require(file_digest(path) == EDA_RECEIPT_SHA, "Task 04.1 report differs from the verified receipt.")
    report = json.loads(path.read_bytes())
    eda.require(report["status"] == "passed" and report["task"] == "04.1"
                and report["pinned_inputs"] == input_receipts,
                "The Task 04.1 receipt and current input bundle disagree.")
    extremes = directory / "extremes.csv"
    eda.require(file_digest(extremes) == report["tables"][extremes.name]["sha256"],
                "Task 04.1 extremes differ from the verified table.")
    flow_rows = eda.gauge_rows(r for r in eda.read_csv(extremes) if r["variable"] == eda.FLOW)
    thresholds = {gauge: float(row["p95"]) for gauge, row in flow_rows.items()}
    eda.require(thresholds.keys() == expected_gauges and all(isfinite(v) and v >= 0 for v in thresholds.values()),
                "EDA flow percentiles differ from the expected development gauges or units.")
    return report, thresholds


def summarize(tables, scopes, eda_support):
    support = {}
    for scope, gauges in scopes.items():
        contexts = [r for r in tables["high_flow_context"] if r["gauge_id"] in gauges
                    and r["target_season"] == "all_seasons"]
        target_days = sum(r["target_days"] for r in contexts)
        source_counts = ("high_days_both_wet", "high_days_daymet_only_wet", "high_days_pardig_only_wet",
                         "high_days_neither_wet")
        wet = {key: sum(r[key] for r in contexts) for key in source_counts}
        high = sum(r["high_flow_days"] for r in contexts)
        flagged = sum(r["issue_temperature_order_flag_days"] for r in contexts)
        eda.require(len(contexts) == len(gauges) and target_days == eda_support[scope]["eligible_pairs_with_30d_history"]
                    and sum(wet.values()) == high,
                    f"Common hydro diagnostics counts disagree with Task 04.1 or high-flow totals for {scope}.")
        support[scope] = {
            "gauges": len(gauges), "target_days": target_days, "high_flow_days": high,
            "target_days_with_issue_temperature_order_flag": flagged,
            "target_days_with_valid_issue_temperature_order": target_days - flagged, **wet,
        }
    return support


def run(root, project):
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    paths, verified = verify_inputs(root, contract)
    eligibility, _, static, scopes = eda.load_cohort(paths, contract)
    outputs = root / project["paths"]["outputs"] / "tables"
    receipt, thresholds = verified_eda_reference(outputs / "stage_04_eda_v1", verified, eligibility.keys())
    first, last = map(date.fromisoformat, contract["period"])
    days = eda.load_days(paths["derived_daily"], eligibility, static, first, last)
    swe = hydro.load_swe(paths["derived_daily"], days)
    tables, flagged = hydro.diagnose(days, swe, eligibility, scopes, thresholds)
    support = summarize(tables, scopes, receipt["population_summary"])
    for scope, gauges in scopes.items():
        eda.require(sum(r["matched_target"] for r in flagged if r["gauge_id"] in gauges)
                    == support[scope]["target_days_with_issue_temperature_order_flag"],
                    f"Temperature-order flags do not reconcile with the matched cases for {scope}.")
    temperature_qc = {"flagged_weather_days": len(flagged),
                      "gauges_with_flags": len({row["gauge_id"] for row in flagged})}
    report = {
        "task": "04.2",
        "status": "passed",
        "period": contract["period"],
        "date_basis": "Retrospective nominal calendar labels.",
        "input_receipt_sha256": EDA_RECEIPT_SHA,
        "eda_extremes_sha256": receipt["tables"]["extremes.csv"]["sha256"],
        "pinned_inputs": verified,
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in
                       (root / PROJECT_CONFIG, root / CONTRACT_PATH, Path(__file__).resolve(),
                        Path(eda.__file__).resolve(), Path(hydro.__file__).resolve())},
        "rain_comparison": receipt["rain_comparison"],
        "methods": {
            "feature_offsets_back_from_target_inclusive": hydro.FEATURE_WINDOWS,
            "matched_history_days_through_issue": hydro.HISTORY_DAYS,
            "rank_correlation": "Spearman, average ranks for ties, undefined for either constant input.",
            "minimum_correlation_target_days": hydro.MIN_CORRELATION_DAYS,
            "season_basis": "Target date label.",
            "temperature_basis": "Issue-day Daymet temperature relative to 0 °C.",
            "temperature_order_rule": "Tmin > Tmax is unclassifiable for temperature regimes. Keep raw values and matched cases.",
            "swe_basis": "Daymet diagnostic SWE from issue-1 to issue. No predictor change.",
            "high_flow_basis": "Strict exceedance of the descriptive Task 04.1 gauge-wise observed P95.",
        },
        "population_support": support,
        "temperature_order_qc": {**temperature_qc, "flagged_records": flagged},
        "scope": receipt["scope"],
        "risks_carried_forward": receipt["risks_carried_forward"],
    }
    directory = outputs / "stage_04_hydrology_v1"
    save_bundle(directory, tables, report)
    return {"status": report["status"], "report": str((directory / "report.json").relative_to(root)),
            "population_support": support, "temperature_order_qc": temperature_qc, "scope": report["scope"]}


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    root = parser.parse_args().project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    eda.require(project["forecast"]["mode"] == "retrospective"
                and project["forecast"]["time_basis"] == "nominal_calendar_labels"
                and project["forecast"]["lead_days"] == 1,
                "Task 04.2 expects the approved retrospective calendar-label convention.")
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
