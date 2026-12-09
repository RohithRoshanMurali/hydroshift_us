"""Run Task 04.1 against the pinned 30-gauge development bundle in Colab."""

import argparse
import json
import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from colab_pardig_pilot_extract import write_atomic
from colab_stage_03_static_predictor_audit import csv_payload, file_digest
from src.data import development_profile as eda

CONTRACT_PATH = "configs/stage_04_inputs_v1.json"
PROJECT_CONFIG = "configs/project.yaml"


def verify_inputs(root, contract):
    paths, verified = {}, {}
    for name, (relative, digest) in contract["inputs"].items():
        path = root / relative
        if not path.is_file():
            raise FileNotFoundError(f"Pinned Stage 04 input is missing: {relative}. Check Drive sync.")
        eda.require(path.resolve().is_relative_to(root.resolve()), f"Pinned path leaves the project: {relative}.")
        actual = file_digest(path)
        eda.require(actual == digest, f"SHA-256 mismatch for {relative}. Expected {digest}, found {actual}.")
        paths[name] = path
        verified[relative] = {"sha256": actual, "bytes": path.stat().st_size}
    return paths, verified


def save_bundle(directory, tables, report):
    payloads = {f"{name}.csv": csv_payload(rows) for name, rows in tables.items()}
    report["tables"] = {
        name: {"sha256": sha256(payload).hexdigest(), "rows": len(tables[Path(name).stem])}
        for name, payload in payloads.items()
    }
    payloads["report.json"] = (json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    for name, payload in payloads.items():
        path = directory / name
        if path.exists():
            eda.require(path.read_bytes() == payload, f"Existing Stage 04 output differs: {path}.")
    for name, payload in payloads.items():
        path = directory / name
        if not path.exists():
            write_atomic(path, payload)


def run(root, project):
    contract = json.loads((root / CONTRACT_PATH).read_bytes())
    paths, verified = verify_inputs(root, contract)
    eda.require(all(paths[key].is_relative_to(root / project["paths"]["processed"])
                    for key in ("authoritative_daily", "derived_daily", "static_table")),
                "Pinned daily and static files must be in the configured processed directory.")
    eligibility, spatial, static, scopes = eda.load_cohort(paths, contract)
    first, last = map(date.fromisoformat, contract["period"])
    days = eda.load_days(paths["derived_daily"], eligibility, static, first, last)
    tables = eda.profile(days, eligibility, spatial, static, scopes)
    summary = {row["population"]: row for row in tables["cohort_support"] if row["stratum"] == "all_strata"}
    eda.require(summary["all_30"]["basin_days"] == contract["basin_days"]
                and summary["all_30"]["source_eligible_pairs"] == contract["source_eligible_pairs"]
                and summary["population_A"]["source_eligible_pairs"] == contract["population_a_pairs"],
                "Counts disagree with the accepted daily and eligibility inventory.")
    risk_register = json.loads(paths["risk_register"].read_bytes())
    report = {
        "task": "04.1",
        "status": "passed",
        "period": contract["period"],
        "date_basis": "Retrospective nominal calendar labels.",
        "rain_comparison": {"Daymet": eda.RAIN[0], "PARDIG-LR": eda.RAIN[1], "wet_day_min_mm": eda.WET_DAY_MM},
        "descriptive_extremes": {"quantile_method": "Hyndman–Fan type 7 (linear)", "quantile": 0.95,
                                 "exceedance": "strictly greater", "reference": "valid study days per gauge and variable"},
        "provenance": {str(path.relative_to(root)): file_digest(path) for path in
                       (root / PROJECT_CONFIG, root / CONTRACT_PATH, Path(__file__).resolve(),
                        Path(eda.__file__).resolve())},
        "pinned_inputs": verified,
        "population_summary": summary,
        "scope": {"protected_groups": contract["protected_groups"], "baseline_groups": contract["connectivity_groups"],
                  "protected_outcome_files_opened": 0, "external_data_downloads": 0, "models_fitted": 0,
                  "formal_splits_written": 0},
        "risks_carried_forward": {risk["id"]: risk["status"] for risk in risk_register["risks"]},
    }
    directory = root / project["paths"]["outputs"] / "tables/stage_04_eda_v1"
    save_bundle(directory, tables, report)
    return {"status": report["status"], "report": str((directory / "report.json").relative_to(root)),
            "verified_inputs": len(verified), "population_summary": summary, "scope": report["scope"]}


def main():
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.project_root.resolve()
    project = yaml.safe_load((root / PROJECT_CONFIG).read_text(encoding="utf-8"))
    eda.require(project["forecast"]["mode"] == "retrospective"
                and project["forecast"]["time_basis"] == "nominal_calendar_labels"
                and project["forecast"]["lead_days"] == 1,
                "Task 04.1 expects the approved retrospective calendar-label convention.")
    print(json.dumps(run(root, project), indent=2))


if __name__ == "__main__":
    main()
