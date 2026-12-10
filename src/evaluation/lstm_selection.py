"""Prespecified shared Stage 06 epoch selection."""

from src.data.development_profile import require


def epoch_selection(rows, spec, unsupported):
    if unsupported:
        require(not rows, "Unsupported partition requires zero inner runs.")
        return {"epoch": spec["fallback_epochs"], "method": "fallback", "reason": unsupported}
    if not rows:
        return None
    best = min(rows, key=lambda row: (row["shared_MAE_mm_day"], row["epoch"]))
    last = rows[-1]["epoch"]
    if last == spec["maximum_epochs"] or last - best["epoch"] >= spec["patience"]:
        return {"epoch": best["epoch"], "method": "nested_MAE", "MAE_mm_day": best["shared_MAE_mm_day"],
                "epochs_evaluated": last}
    return None
