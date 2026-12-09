# HydroShift-US | Task 04.6 development baseline protocol v1

Master Chat accepted Tasks 04.1–04.5 and approved Task 04.6 on 9 December 2026. Gate A is CONDITIONAL PASS and Gate B is PENDING. This freeze applies to development baselines. The study uses retrospective weather t and discharge t+1 calendar labels under the documented timing and reconstruction limits. [Accepted handoff](stage_04_master_chat_handoff.md) · [Configuration](../configs/stage_04_baseline_v1.json)

## Development assignments and observation policy

Fit each baseline on Population A. Retain the four whole-group spatial folds S1–S4 and three expanding-window temporal folds with validation target dates in 2007–2009 (T1), 2010–2012 (T2) and 2013–2014 (T3). The 12 combined folds pair these group and time holdouts. Spatial validation supplies the primary generalization and high-flow evidence. The Population B sensitivity scores the subset of predictions for its fixed 21 gauges from the same Population A fits. Report it as subset evaluation. Preserve Stage 03 geometry holds, area flags, source discharge flags and protected assignments.

Assign roles by gauge ID and target date. For each outer fit, training and validation keys are disjoint. Spatial and combined roles also separate whole connectivity groups. Temporal and combined training target dates end before the corresponding validation window. Weather ends on t and may precede its role's first target date. Each baseline case uses the 90 consecutive common weather dates t−89 through t. Weather comes from that case's own gauge.

Construct predictors for every eligible validation key before joining observed discharge. This includes weather-supported dates with missing observations. For training, use finite eligible t+1 discharge depths in mm/day with flag A or A:e. Fit the three arms on identical available training target keys. Score on the shared available observation mask. Missing targets and unsupported chronologies such as the two later windows for `06154410` produce unavailable results with support counts. The pinned exploratory support tables serve as verification references. Fitting uses the role manifest and training data. Evaluation thresholds are generated only by the scorer after predictions are fixed.

## Weather and terrain features

The 28-column inventory is deterministic and ordered. B1 selects `daymet_precip_mm`. B2 selects `pardig_right_mm`, the approved primary PARDIG-LR accumulation. Both arms use the same common weather and static columns, feature order, case keys and window calculations.

| Feature block | Definition | Units |
| --- | --- | --- |
| Issue-day forcings, 5 columns | Selected precipitation, Daymet Tmin, Tmax, shortwave radiation and vapour pressure on t | mm/day, °C, °C, W/m², Pa |
| Precipitation taps, 3 columns | Selected precipitation on t−1, t−2 and t−6 | mm/day |
| Precipitation totals, 6 columns | Sums over the trailing 3, 7, 14, 30 and 90 labels through t, plus a seven-label sum through t−1 | mm per interval |
| Common weather history, 12 columns | Arithmetic means of each of Tmin, Tmax, radiation and vapour pressure over trailing 7, 30 and 90 labels through t | °C, °C, W/m², Pa |
| Terrain, 2 columns | Approved basin-average elevation and slope | m, m/km |

Use Tmin and Tmax as separately named archived inputs, including the 11 verified inverted pairs. Use gauge and group IDs as join and audit metadata. The inventory limits model inputs to the named weather and terrain fields. Complete admitted histories supply all feature values. Deterministic rolling calculations need no fitted statistics.

## Regional reference and regression

- **Reference.** Give each training gauge equal total weight and each available day within that gauge equal weight. With `B` gauges of nonzero training support and `n_g` days at gauge `g`, each day weighs `1/(B × n_g)`. Predict the lowest observed training depth where accumulated sorted training weight reaches half. This weighted median minimizes training MAE under the equal-gauge objective. The reference is one nonnegative constant per outer fit, shared by B1 and B2 comparisons.
- **Ridge B1 and B2.** Use the same training weights, an intercept and a fixed penalty `λ = 0.01`. Minimize the weighted mean squared error plus `λ × sum(β²)` on standardized features, with the sum of weights normalized to 1. The intercept is unpenalized. The value is prespecified before seeing validation scores.
- **Training-only scaling.** Compute each feature's weighted population mean and standard deviation inside the outer training role, separately per arm. Use scale 1 for a constant training feature. Check equality of the fitted shared-column statistics across arms. Keep targets in mm/day. Use double-precision regularized normal equations with an unpenalized weighted-mean intercept. Save fold-specific weights, means, scales, coefficients and training key checksums.
- **Prediction.** Retain raw finite Ridge outputs. For reported scoring, use `max(0, raw prediction)` for both Ridge arms. Record raw negative counts and magnitudes by fold, arm and gauge. Check that the reference and both Ridge configurations supply one finite prediction for each predictor-eligible validation key. Save and checksum the predictions before scoring.

## Frozen scoring decisions

Use the [pinned scoring protocol](stage_04_scoring_protocol.md) with the predeclared Ridge clipping above. Compute MAE and RMSE from absolute and squared errors on matched dates. Use NSE with sum of squared deviations from the observed mean in the denominator, KGE 2009 with Pearson correlation, standard-deviation ratio and mean ratio, and PBIAS as 100 × sum(predicted − observed) / sum(observed). Positive PBIAS denotes overprediction. Keep the proposed 30-date minimum for MAE, RMSE and PBIAS and 90 dates for NSE and KGE, with the stated undefined variance, mean and denominator rules. Negative Delta MAE = MAE(B2) − MAE(B1) favors PARDIG-LR. Compare both Ridge arms against the reference on identical cases. Relative gain is 100 × (reference MAE − model MAE) / reference MAE only when reference MAE is positive. Report basin results and equal-basin summaries. Pool unique supported dates inside each basin before computing pooled chronological and combined summaries.

After predictions are fixed, compute each observed basin-fold Q95 from the matched A or A:e scoring dates in that validation window using type 7 linear interpolation at index `0.95 × (n−1)`. Count only strict exceedances. Require at least 365 reference dates, 20 exceedance days and five complete events. Merge exceedance clusters across one valid non-exceedance day. Complete peak windows include one valid shoulder on each side within the fold. Missing shoulders and fold boundaries censor peak scoring. Retain their matched exceedance days for daily high-flow scores. Compare peaks inside identical observed event windows and pick the earliest maximum on ties. A-only scoring retains the same thresholds, uses only A dates and admits peak windows with A on every included date.

The primary uncertainty summary follows the accepted paired group and synchronous calendar-block bootstrap, 2,000 replicates with seed 20261209 and the 30-day block plus 60-day block sensitivity. Hold the scoring thresholds and admitted cases fixed when resampling. Report the design and basin support with all uncertainty summaries.

## Output and execution sequence

1. Freeze and verify input hashes, earlier mask coverage, development role intervals, predictor windows and feature inventory. The predictor role manifest stores calendar intervals and B membership, with no target values, discharge quality flags, high-flow dates or thresholds.
2. Fit the three baselines per A design fold in Colab and audit fixed held-out predictions in a separate receipt. Record time, peak memory, package versions and training-only preprocessing.
3. Score fixed predictions in Colab. Report model, basin, fold, hydroclimatic and high-flow summaries. Report A-only and B subset coverage. Draw observed-versus-predicted, residual and hydrograph plots. For hydrographs use the lexicographically first eligible spatial-validation gauge in each hydroclimatic stratum with a complete high-flow event, and the earliest complete event with a common display window. Use the same event and dates for all models.
4. Verify artifacts and return the feasibility evidence and a Task 04.7 proposal to Master Chat. The feasibility interpretation compares the Ridge arms individually against the regional reference before interpreting differences between precipitation sources. Gate B awaits scientific review.

An eventual research agent could consume the manifests, paired errors, coverage and runtime to propose a focused sensitivity. The feature arithmetic, folds, fit, prediction checks and scoring remain deterministic. Protocol changes and stage decisions stay with Master Chat.
