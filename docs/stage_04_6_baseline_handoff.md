# HydroShift-US | Task 04.6 verified baseline handoff

Task 04.6 completed on 9 December 2026. Gate A remains **CONDITIONAL PASS**. Gate B remains **PENDING**. Request Master Chat review of the development results and separate authorization for Task 04.7. The findings concern retrospective weather through label t and discharge on label t+1. Historical observation windows and the PARDIG-LR reconstruction dependencies remain unresolved.

## Verified scope and execution

Task 04.6 used the frozen 27-gauge Population A, 90 consecutive weather labels, four spatial folds, three chronological windows and 12 combined folds. Population B is the fixed 21-gauge scoring subset of the A fits. The 624 connectivity groups, 443 protected groups, source quality flags and existing geometry holds are preserved.

Colab fitted 19 basin-balanced regional medians and 38 Ridge regressions. Both Ridge arms have 28 columns, a prespecified normalized penalty of 0.01 and training-only weighted scaling. B1 uses Daymet precipitation. B2 uses the accepted PARDIG-LR right-endpoint accumulation. Both use the prescribed zero-floor postprocessing and retain raw values. The Mac verified 313,146 held-out predictor keys before the scorer joined discharge. There were 152,431 matched spatial cases and 75,967 matched cases in each chronological design. The chronological and combined designs reuse the same validation basin-windows with different training roles.

Fitting took 107.789 seconds at 373,334,016 bytes peak RSS. Scoring took 27.842 seconds. The receipts record zero external downloads and zero protected outcome files opened. The predictor-only fit receipt recorded zero validation targets joined and zero evaluation thresholds computed. The score receipt verifies fixed predictions before joining observations or estimating Q95.

## Primary results

Population A, primary A plus A:e observed discharge. Each MAE is an equal-basin mean, in mm/day. Delta is B2 minus B1. Positive values favor Daymet in this fixed Ridge comparison. Intervals use 2,000 paired resamples of connectivity groups and synchronous 30-day calendar blocks.

| Design and flow subset | Basins | Scored days | Regional median MAE | B1 MAE | B2 MAE | Delta MAE | 95% paired interval |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Spatial, all flow | 27 | 152,431 | 2.042 | 1.696 | 1.964 | +0.269 | +0.078 to +0.465 |
| Spatial, high flow | 27 | 7,560 | 12.590 | 8.469 | 9.298 | +0.830 | +0.225 to +1.504 |
| Temporal, all flow | 27 | 75,967 | 2.052 | 1.678 | 1.912 | +0.235 | +0.091 to +0.388 |
| Temporal, high flow | 26 | 3,046 | 12.586 | 8.280 | 9.162 | +0.882 | +0.248 to +1.670 |
| Combined, all flow | 27 | 75,967 | 2.060 | 1.769 | 2.097 | +0.328 | +0.120 to +0.552 |
| Combined, high flow | 26 | 3,046 | 12.593 | 8.600 | 9.489 | +0.890 | +0.272 to +1.617 |

- **Performance against the reference.** B1 reduced equal-basin mean MAE against the median in all six summaries. B2 reduced it in five. In combined all-flow evaluation, B2 was 0.0375 mm/day worse than the median. The spatial all-flow improvements were 0.347 mm/day for B1 and 0.078 mm/day for B2. Only 12 of 27 basins improved for B1 and 11 of 27 for B2. Average MAE gains and per-basin relative gains answer different questions. The mean per-basin relative gain was −12.6% for B1 and −44.5% for B2, with large relative losses where the reference MAE was small. Retain the absolute MAE comparison as primary.
- **Precipitation-source comparison.** B2 had lower spatial all-flow MAE in 10 basins and higher MAE in 17. For spatial high flows the counts were nine and 18. Both comparisons had zero ties. The spatial median paired differences were +0.123 mm/day overall and +0.639 mm/day for high flows. The 60-day block intervals remained positive, +0.070 to +0.477 mm/day overall and +0.236 to +1.491 mm/day for high flows. This supports lower Daymet-based Ridge error within the frozen setup. Precipitation accuracy and source timing require separate evidence.
- **Subset and coverage.** Spatial deltas are +0.224 mm/day overall and +0.700 mm/day for high flow on the B subset. With the A-only discharge mask in Population A, they are +0.282 and +0.829 mm/day. Every spatial basin-fold supports high-flow scoring. Temporal and combined support is 63/81 basin-folds in A and 47/63 in B, falling to 60/81 and 46/63 respectively under the A-only mask. Gauge `06154410` contributes 3,836 spatial scored dates and 1,004 dates in T1. Its later temporal windows remain unavailable. Gauge `09306242` lacks complete event support across the temporal windows and is absent only from the pooled temporal and combined high-flow summaries.

## Failure analysis and figures

- **Flow extremes and clipping.** Across all held-out predictor keys B1 produced 74,286 raw negatives (23.7%) and B2 produced 73,735 (23.5%). The spatial counts are 36,739 (23.6%) and 40,140 (25.8%) respectively. Clipping was prespecified. The spatial residual figures show overprediction among many lower-flow days and pronounced underprediction at the largest observed discharges. For 1,832 admitted spatial peak windows, the mean signed peak errors were −6.54 mm/day for B1 and −7.83 for B2. Absolute peak magnitude error was 9.84 versus 11.07 mm/day. The paired peak-error difference was +1.24 mm/day with interval +0.44 to +2.17. Absolute peak timing error was 1.81 versus 1.90 days. The associated paired timing interval spans zero, −0.37 to +0.67 days.
- **Basin and regime differences.** Mean spatial all-flow NSE and KGE are negative for both arms. Each has positive NSE at 11 of 27 basins. Median NSE is −0.041 for B1 and −0.134 for B2. Gauge `09306242` has particularly low spatial NSE, −363.0 and −140.2, respectively. B2 spatial PBIAS reaches approximately +1,993% at area-flagged `10258000`. Flag dependence and denominator sensitivity merit review. Spatial high-flow mean delta was largest in wet-maritime basins (+2.170 mm/day, five gauges) and small in humid lowland basins (+0.020 mm/day, six gauges). These are descriptive stratum summaries.
- **Scientific limits.** Daymet and PARDIG-LR timing, differing spatial support and header-area normalization, source history shifts, and limited proxies for storage and routing can affect results. Snow water equivalent lacks variation in the verified development diagnostics. The fixed Ridge features and zero-floor clipping can affect the source contrast. The current evidence supports proceeding to a focused sensitivity review and limits generalization to the evaluated setup.

The figures render the fixed scored cases. The two density plots use nonlinear spacing to preserve zeros and show the upper tail. The hydrographs use the first eligible gauge by ID per stratum and its earliest complete event with seven shared observed days available on each side. This selection is independent of model scores. [Observed versus predicted](../outputs/figures/stage_04_baseline_v1/spatial_observed_vs_predicted.png) · [Ridge residuals](../outputs/figures/stage_04_baseline_v1/spatial_ridge_residuals.png) · [Five hydrographs](../outputs/figures/stage_04_baseline_v1/spatial_event_hydrographs.png) · [Selection audit](../outputs/figures/stage_04_baseline_v1/hydrograph_windows.csv)

## Proposed Task 04.7 plan for approval

1. **Precipitation definitions.** Compare cached alternative PARDIG integration and day-boundary variants to the accepted right-endpoint accumulation if authorized. Preserve matched weather support, date masks and splits. Use timing metadata and sensitivity results to characterize dependence. Retain the accepted baseline convention as the comparison point.
2. **History and terrain.** Test 30-, 180- and 365-day histories against 90 days using matched dates. In a separate contrast, remove the approved elevation and slope features from both arms. Hold the same fitting and paired scoring procedure for each contrast.
3. **Spatial support, quality and product era.** Distinguish a separate Population B refit from the existing B scoring subset. If approved, test training-label quality separately from the existing A-only score mask. Examine the historical PARDIG input shifts and 2014 training-vintage overlap in prespecified development windows. Retain the geometry holds and protected assignments.
4. **Decision.** Return paired changes, coverage, implementation checks and failure examples to Master Chat. Review meaningful model feasibility and transfer limits in Task 04.8 under separate approval. Gate B remains pending.

An eventual research agent would read the verified preparation and scoring receipts, identify heavy clipping, large basin-level errors and thin strata, and recommend one controlled test at a time. The Python pipeline supplies the facts and reproducible masks. Master Chat controls design changes and gates.

## Evidence registry

| Artifact | SHA-256 |
| --- | --- |
| [Development freeze receipt](../data/splits/stage_04_baselines_v1/report.json) | `2ea30fad6d13e1f732ca175e616d28cbc2e91c0102c4d7d1d6bace7bfb96b997` |
| [Baseline fit receipt](../outputs/tables/stage_04_baseline_fit_v1/report.json) | `b8261a044fa5b0e247e604b19a7121ff3f4f864fe01b17db9d975d6f68c14bc8` |
| [Fixed held-out predictions](../outputs/predictions/stage_04_baselines_v1/held_out_predictions.csv.gz) | `7d72728e1d85b66679deb748cfcf00964628e97b04bb4abd0ec1af9e3a2b3d59` |
| [Score receipt with nine table hashes](../outputs/tables/stage_04_baseline_scores_v1/report.json) | `62e4dcd8e7d77eb5cbaa11ddb442d04e1054c33f0f920c5e83a1b315ef7afc35` |
| [Matched scored cases](../outputs/predictions/stage_04_baseline_scores_v1/scored_cases.csv.gz) | `8669808d130b6e38bb9acccce133c4dd3406c9adc08169f5d1f401aaa14172d8` |

The score bundle contains all basin and window metrics, high-flow coverage, peak events, hydroclimatic summaries and paired intervals. The complete method remains in the [frozen baseline protocol](stage_04_baseline_protocol.md). See also [design summary](../outputs/tables/stage_04_baseline_scores_v1/design_summary.csv), [hydroclimatic summary](../outputs/tables/stage_04_baseline_scores_v1/hydroclimatic_summary.csv), [uncertainty](../outputs/tables/stage_04_baseline_scores_v1/paired_uncertainty.csv) and [figure receipt](../outputs/figures/stage_04_baseline_v1/report.json).
