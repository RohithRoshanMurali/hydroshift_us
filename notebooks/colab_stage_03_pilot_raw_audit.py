"""Rebuild the five-basin pilot from verified cached bytes without downloads."""

import csv
import hashlib
import io
import json
from datetime import timedelta
from math import isclose
from pathlib import Path
from time import perf_counter

from colab_pardig_integration import ORIGIN_UTC, inspect_days
from colab_pardig_pilot_extract import PILOT_GAUGES, load_tile_plan, pilot_windows, process_peak_rss_bytes, write_report
from colab_stage_03_alignment_check import check_synthetic_alignment, read_verified
from src.data.pilot_processing import compare_rows, discharge_depth, index_basin_dates, merge_basin, verify_cell_weights


def cached_pardig(raw, tables, plan, extraction, report, *, window_loader=pilot_windows):
    from colab_pardig_sample import LAYOUT, STORE, TILE_LIMIT, chunk_shape, decode_chunk

    planned_cells, heads = load_tile_plan(plan, STORE, TILE_LIMIT)
    tile_receipts = {tile["url"]: tile for tile in extraction["tiles"]}
    if len(tile_receipts) != len(extraction["tiles"]) or tile_receipts.keys() != {item["url"] for item in heads.values()}:
        raise ValueError("Saved extraction receipts differ from the development tile plan.")
    time_receipt = json.loads((tables / "stage_02_pardig_metadata_probe.json").read_bytes())["zarr/time"]
    read_verified(raw / "zarr_metadata/zarr/time/zarr.json", time_receipt["sha256"])
    metadata_bytes = read_verified(
        raw / f"zarr_metadata/{LAYOUT}/precipitation/zarr.json", extraction["precipitation_metadata_sha256"],
    )
    metadata = json.loads(metadata_bytes)
    if metadata["attributes"].get("units") != "m h**-1" or metadata["attributes"].get("step_type") != "instant":
        raise ValueError("Expected instantaneous PARDIG rates in m/h.")
    windows = window_loader(raw, STORE, LAYOUT, extraction, chunk_shape, decode_chunk)
    report["time_windows"] = [
        {"first_utc": (ORIGIN_UTC + timedelta(minutes=minutes[0])).isoformat(),
         "last_utc": (ORIGIN_UTC + timedelta(minutes=minutes[-1])).isoformat(), "source_timestamps": len(minutes)}
        for _, minutes, _ in windows
    ]
    series = {}
    for key, cells in sorted(planned_cells.items()):
        tile_row, tile_col = key
        head = heads[key]
        tile = tile_receipts[head["url"]]
        relative = f"zarr_chunks/{LAYOUT}/precipitation/c/0/{tile_row}/{tile_col}"
        if tile["local_path"] != relative or tile["generation"] != head["generation"]:
            raise ValueError(f"Cached precipitation path or generation changed for {key}.")
        payload = read_verified(raw / relative, tile["sha256"])
        if len(payload) != head["compressed_bytes"] or len(payload) != tile["compressed_bytes"]:
            raise ValueError(f"Unexpected compressed size for {key}.")
        decoded = decode_chunk(payload, metadata)
        if decoded.nbytes != tile["decoded_bytes"]:
            raise ValueError(f"Unexpected decoded size for {key}.")
        for j, i in cells:
            series[j, i] = [(decoded[slots, j % 5, i % 5].astype("float64") * 1000).tolist()
                            for _, _, slots in windows]
        report["tiles"].append({"path": relative, "generation": tile["generation"], "sha256": tile["sha256"],
                                "compressed_bytes": len(payload), "decoded_bytes": decoded.nbytes})
        del payload, decoded
    return windows, series


def audit_pilot(root, paths, report):
    from colab_camels_pilot_audit import verified_series
    from colab_stage_02_pilot_compare import indexed_camels

    tables = root / paths["outputs"] / "tables"
    alignment_path = tables / "stage_03_alignment_check.json"
    alignment_bytes = alignment_path.read_bytes()
    alignment = json.loads(alignment_bytes)
    if alignment["status"] != "passed":
        raise ValueError("The saved Stage 03 alignment check must pass before the raw audit.")
    report["alignment_report_sha256"] = hashlib.sha256(alignment_bytes).hexdigest()
    comparison_path = tables / "stage_02_pilot_comparison.json"
    comparison_sha = alignment["inputs_sha256"][str(comparison_path.relative_to(root))]
    comparison = json.loads(read_verified(comparison_path, comparison_sha))
    source_hashes = comparison["source_reports_sha256"]
    plan = json.loads(read_verified(tables / "stage_02_pardig_pilot_plan.json", source_hashes["pardig_pilot_plan"]))
    extraction = json.loads(read_verified(tables / "stage_02_pardig_pilot_extract.json", source_hashes["pardig_pilot_extract"]))
    camels = json.loads(read_verified(tables / "stage_02_camels_pilot_audit.json", source_hashes["camels_pilot_audit"]))
    if source_hashes["pardig_pilot_plan"] != extraction["plan_sha256"]:
        raise ValueError("Saved Stage 02 pilot plan and extraction are inconsistent.")
    payload = read_verified(root / comparison["table"], comparison["table_sha256"])
    saved = index_basin_dates(
        csv.DictReader(io.StringIO(payload.decode("utf-8"), newline="")), "date_label", PILOT_GAUGES,
    )

    check_synthetic_alignment()
    if not isclose(discharge_depth(1, 1_000_000), 2.4465755455488, rel_tol=0, abs_tol=1e-12):
        raise ValueError("One cfs over one square kilometre should give 2.4465755455488 mm/day.")
    report["synthetic_checks"] = "passed"
    windows, cell_series = cached_pardig(root / paths["pardig_raw"], tables, plan, extraction, report)
    camels_receipts = {(item["gauge_id"], item["kind"]): item for item in camels["series_sources"]}

    all_rows = []
    for basin in plan["basins"]:
        gauge = basin["gauge_id"]
        coverage = verify_cell_weights(basin)
        inputs = {}
        for kind in ("daymet", "discharge"):
            member, size = basin["source_members"][kind]
            known = camels_receipts[gauge, kind]
            if member != known["member"]:
                raise ValueError(f"CAMELS member differs from the Stage 02 audit for {gauge} {kind}.")
            inputs[kind], receipt = verified_series(root / paths["camels_raw"], member, size, None)
            if receipt["sha256"] != known["sha256"]:
                raise ValueError(f"CAMELS checksum changed for {gauge} {kind}.")
            report["camels_series"].append({"gauge_id": gauge, "kind": kind, **receipt})

        area, daymet, flow = indexed_camels(inputs["daymet"], inputs["discharge"], gauge)
        indices = [(cell["latitude_index"], cell["longitude_index"]) for cell in basin["cell_weights"]]
        weights = [cell["weight"] for cell in basin["cell_weights"]]
        reconstructed = []
        for slot, (start, minutes, _) in enumerate(windows):
            daily = inspect_days(start, minutes, [cell_series[key][slot] for key in indices], weights)
            reconstructed.append({"start_date_utc": start.isoformat(), **daily})
        rows = merge_basin(gauge, reconstructed, daymet, flow, area)
        all_rows.extend(rows)
        report["basins"].append({
            "gauge_id": gauge, "footprint": basin["footprint"], "grid_coverage_fraction": coverage,
            "cells": len(indices), "days": len(rows), "daymet_zero_days": sum(row["daymet_precip_mm"] == 0 for row in rows),
            "pardig_zero_days": sum(row["pardig_right_mm"] == 0 for row in rows),
            "missing_daymet_days": sum(row["daymet_precip_mm"] is None for row in rows),
            "missing_discharge_days": sum(row["discharge_ft3_s"] is None for row in rows),
            "missing_pardig_right_days": sum(row["pardig_right_mm"] is None for row in rows),
            "missing_pardig_trapezoid_days": sum(row["pardig_trapezoid_mm"] is None for row in rows),
            "rate_limits_by_window": {window["start_date_utc"]: window["rate_limits"] for window in reconstructed},
        })
    comparison_check = compare_rows(index_basin_dates(all_rows, "date_label", PILOT_GAUGES), saved)
    report["counts"] = {"cached_pardig_tiles": len(report["tiles"]), "cached_camels_files": len(report["camels_series"]),
                        "reproduced_basin_dates": comparison_check["matched_basin_dates"], "archive_download_bytes": 0}


def main():
    import yaml

    root = Path(__file__).resolve().parents[1]
    paths = yaml.safe_load((root / "configs/project.yaml").read_text())["paths"]
    report = {"operation": "stage_03_pilot_raw_audit", "schema_version": 1, "status": "passed",
              "tiles": [], "camels_series": [], "basins": []}
    started = perf_counter()
    peak_before = process_peak_rss_bytes()
    try:
        audit_pilot(root, paths, report)
    except Exception as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        report["resources"] = {
            "wall_seconds": round(perf_counter() - started, 3),
            "peak_rss_bytes_before": peak_before, "peak_rss_bytes_after": process_peak_rss_bytes(),
            "compressed_pardig_bytes_read": sum(tile["compressed_bytes"] for tile in report["tiles"]),
            "total_pardig_bytes_decoded": sum(tile["decoded_bytes"] for tile in report["tiles"]),
        }
        suffix = "_failure" if report["status"] == "failed" else ""
        output = root / paths["outputs"] / "tables" / f"stage_03_pilot_raw_audit{suffix}.json"
        write_report(output, report)
        print("Saved", output)
    print(json.dumps({"status": report["status"], **report["counts"], **report["resources"]}, indent=2))


if __name__ == "__main__":
    main()
