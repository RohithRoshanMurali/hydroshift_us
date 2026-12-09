"""Prespecified training-derived residual bins for the spatial XGBoost folds."""

from src.data.development_profile import require

FEATURES = (
    "precipitation_t", "precipitation_prior_7d_excluding_t", "daymet_tmin_c_mean_30d", "elev_mean", "slope_mean",
)
QUANTILES = (0.25, 0.50, 0.75)


def training_bins(training, validation):
    """Use linear empirical quantiles and put values equal to a cut in the lower bin."""
    import numpy as np

    train = np.asarray(training, dtype=np.float64)
    held_out = np.asarray(validation, dtype=np.float64)
    require(train.ndim == held_out.ndim == 1 and train.size > 0 and np.isfinite(train).all()
            and np.isfinite(held_out).all(), "Residual bins require finite predictor rows and a nonempty training role.")
    cuts = np.unique(np.quantile(train, QUANTILES, method="linear"))
    return cuts, np.searchsorted(cuts, train, side="left"), np.searchsorted(cuts, held_out, side="left")


def bin_limits(cuts, index):
    return {"bin": index + 1, "lower_exclusive": float(cuts[index - 1]) if index else None,
            "upper_inclusive": float(cuts[index]) if index < len(cuts) else None}


def residual_summary(training, held_out, residual, train_gauges, held_out_gauges):
    selected = residual[held_out]
    return {"training_cases": int(training.sum()), "training_basins": len(set(train_gauges[training])),
            "held_out_cases": len(selected), "held_out_basins": len(set(held_out_gauges[held_out])),
            "mean_signed_error_mm_day": float(selected.mean()) if len(selected) else None,
            "MAE_mm_day": float(abs(selected).mean()) if len(selected) else None}


def residual_tables(fold, arm, inventory, train, held_out, train_keys, held_out_keys, residual):
    import numpy as np

    names = {row["feature"]: i for i, row in enumerate(inventory)}
    train_gauges = np.array([gauge for gauge, _ in train_keys])
    held_out_gauges = np.array([gauge for gauge, _ in held_out_keys])
    require(len(train_gauges) == len(train) and len(held_out_gauges) == len(held_out) == len(residual)
            and np.isfinite(residual).all(), "Residuals, keys and feature rows are misaligned.")
    binned, single, paired = {}, [], []
    meta = {"design": "spatial", "fold": fold, "arm": arm}
    for feature in FEATURES:
        column = names[feature]
        cuts, train_bin, validation_bin = training_bins(train[:, column], held_out[:, column])
        binned[feature] = cuts, train_bin, validation_bin
        rows = [{**meta, "feature": feature, "unit": inventory[column]["unit"], **bin_limits(cuts, index),
                 **residual_summary(train_bin == index, validation_bin == index, residual, train_gauges, held_out_gauges)}
                for index in range(len(cuts) + 1)]
        require(sum(row["training_cases"] for row in rows) == len(train)
                and sum(row["held_out_cases"] for row in rows) == len(held_out), "A residual bin dropped predictor rows.")
        single.extend(rows)
    issue_cuts, issue_train, issue_validation = binned[FEATURES[0]]
    prior_cuts, prior_train, prior_validation = binned[FEATURES[1]]
    for i in range(len(issue_cuts) + 1):
        for j in range(len(prior_cuts) + 1):
            issue = {f"issue_{field}": value for field, value in bin_limits(issue_cuts, i).items()}
            prior = {f"prior_7d_{field}": value for field, value in bin_limits(prior_cuts, j).items()}
            paired.append({**meta, **issue, **prior, **residual_summary(
                (issue_train == i) & (prior_train == j), (issue_validation == i) & (prior_validation == j),
                residual, train_gauges, held_out_gauges)})
    require(sum(row["training_cases"] for row in paired) == len(train)
            and sum(row["held_out_cases"] for row in paired) == len(held_out), "Rainfall bin pairs dropped predictor rows.")
    return single, paired
