# HydroShift-US | Stage 06 closure handoff

Stage 06 development is complete. Request Master Chat record **Stage 06 CLOSED CONDITIONAL**. Gates A and B remain CONDITIONAL PASS. Gates C and D remain PENDING. The verified record covers 19 development folds, 114 fit attempts, 1,604 checkpoints, exact prediction replay and matched scoring. Protected outcomes remained sealed. [Frozen LSTM protocol](stage_06_lstm_protocol.md) · [Stage 06 risk register](stage_06_scientific_risk_register.md)

## Matched development evaluation

The score archive contains 304,365 observed basin-days across designs from 313,146 paired predictor keys. Temporal and combined validation use the same target dates with distinct training roles. Population A uses 27 development gauges and the A/A:e mask. B1 and B2 are the Daymet and PARDIG-LR Ridge arms. E1 and E2 are their XGBoost counterparts. E3 and E4 are the corresponding regional LSTMs. All models use the same cases in each row. Equal-basin MAE is in mm/day. [Scoring receipt](../outputs/tables/stage_06_lstm_v1/consolidated/report.json) · [Full matched score tables](../outputs/tables/stage_06_lstm_v1/consolidated/)

| Design | Flow | Basins | Basin-days | Regional median | B1 | B2 | E1 | E2 | E3 | E4 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Spatial | All | 27 | 152,431 | 2.042 | 1.696 | 1.964 | 1.289 | 1.392 | 1.187 | 1.349 |
| Spatial | High | 27 | 7,560 | 12.590 | 8.469 | 9.298 | 7.722 | 8.130 | 7.292 | 7.877 |
| Temporal | All | 27 | 75,967 | 2.052 | 1.678 | 1.912 | 1.000 | 1.097 | 1.015 | 1.113 |
| Temporal | High | 26 | 3,046 | 12.586 | 8.280 | 9.162 | 6.190 | 6.350 | 6.299 | 6.515 |
| Combined | All | 27 | 75,967 | 2.060 | 1.769 | 2.097 | 1.427 | 1.542 | 1.321 | 1.486 |
| Combined | High | 26 | 3,046 | 12.593 | 8.600 | 9.489 | 7.870 | 8.172 | 7.424 | 8.040 |

Both LSTMs had lower MAE point estimates than matching XGBoost in spatial and combined validation and higher estimates in temporal validation. All 24 primary LSTM-versus-XGBoost MAE intervals include zero. Both LSTM arms improved on matching Ridge and the regional median in every primary slice by point estimate. All of those paired MAE intervals are below zero except for Daymet LSTM versus Ridge on combined high flows, where both lengths include zero. These are configuration comparisons. The LSTMs use full daily weather sequences, while the tree models use engineered summaries. [Paired intervals](../outputs/tables/stage_06_lstm_v1/consolidated/paired_uncertainty.csv) · [Frozen scoring rules](stage_04_scoring_protocol.md)

For spatial high flows, E3 improved MAE in 19 of 27 basins versus E1, with a median basin difference of −0.174 mm/day and an interquartile range of [−0.915, +0.136]. E4 improved in 13 of 27 basins versus E2, with a positive median difference of +0.194 [−0.517, +0.823] despite a lower equal-basin mean MAE. For combined high flows, E3 improved in 13 of 26 basins and E4 in 10 of 26. [Basin-fold scores](../outputs/tables/stage_06_lstm_v1/consolidated/basin_fold_scores.csv) · [Pooled basin contrasts](../outputs/tables/stage_06_lstm_v1/consolidated/basin_pooled_scores.csv)

### Precipitation-source contrast

Daymet LSTM had lower MAE point estimates in all six primary comparisons. The source gap was larger under LSTM in spatial and combined validation than under XGBoost. The following paired intervals describe source differences within each fitted configuration. A direct interval for the change in the gap between configurations was outside the frozen contrasts. An interval spanning zero leaves the contrast unresolved and does not establish product equivalence. [Stage 05 paired intervals](../outputs/tables/stage_05_xgboost_scores_v1/paired_uncertainty.csv) · [Stage 06 paired intervals](../outputs/tables/stage_06_lstm_v1/consolidated/paired_uncertainty.csv)

| Design | Flow | XGBoost E2 − E1 | LSTM E4 − E3 | LSTM 30-day 95% interval | LSTM 60-day 95% interval |
| --- | --- | ---: | ---: | --- | --- |
| Spatial | All | +0.104 | +0.162 | [+0.063, +0.282] | [+0.061, +0.281] |
| Spatial | High | +0.408 | +0.585 | [+0.096, +1.131] | [+0.096, +1.184] |
| Temporal | All | +0.097 | +0.097 | [+0.034, +0.178] | [+0.030, +0.180] |
| Temporal | High | +0.160 | +0.216 | [−0.286, +0.796] | [−0.303, +0.810] |
| Combined | All | +0.115 | +0.165 | [+0.049, +0.314] | [+0.050, +0.313] |
| Combined | High | +0.302 | +0.616 | [+0.092, +1.151] | [+0.086, +1.191] |

Population A A-only scoring preserved the primary spatial and combined source findings at both block lengths. The fixed 21-gauge Population B subset retained the combined high-flow result. Its spatial high-flow intervals include zero at both lengths under each quality mask. In Population B, both temporal high-flow LSTM-versus-XGBoost point contrasts favored LSTM, reversing the corresponding Population A point contrasts. The sensitivity used the same fitted models. [Design summaries](../outputs/tables/stage_06_lstm_v1/consolidated/design_summary.csv) · [Quality and population intervals](../outputs/tables/stage_06_lstm_v1/consolidated/paired_uncertainty.csv)

### Secondary metrics

Values below are all-flow basin means for the primary population and mask. RMSE is in mm/day and PBIAS is in percent. Positive PBIAS indicates overprediction. Low-observation denominators strongly influence means of NSE, KGE and PBIAS. The spatial counts of basins with negative NSE are 16 per Ridge arm, six per XGBoost arm, seven for E3 and eight for E4. Use basin-level values and support alongside those means. [All-model design metrics](../outputs/tables/stage_06_lstm_v1/consolidated/design_summary.csv) · [Fold and temporal-window support](../outputs/tables/stage_06_lstm_v1/consolidated/window_summary.csv)

| Design | LSTM | RMSE | NSE | KGE 2009 | PBIAS |
| --- | --- | ---: | ---: | ---: | ---: |
| Spatial | E3 | 2.780 | −5.482 | −0.504 | +98.455 |
| Spatial | E4 | 3.037 | −5.352 | −0.608 | +98.541 |
| Temporal | E3 | 2.336 | −1.423 | +0.023 | +47.245 |
| Temporal | E4 | 2.522 | −6.970 | −0.513 | +86.849 |
| Combined | E3 | 2.780 | −10.541 | −1.233 | +174.753 |
| Combined | E4 | 3.083 | −19.365 | −1.631 | +198.089 |

## High-flow events

The table shows XGBoost → LSTM point estimates for the same complete windows. Signed peak error is predicted minus observed. Peak magnitude errors are in mm/day and absolute timing errors are in days. The primary analysis used 1,832 complete spatial events and 899 events each in temporal and combined validation. Under the A-only mask the corresponding counts were 1,718, 821 and 821. The event table retains both scoring masks and all seven contrasts. [Complete event data](../outputs/tables/stage_06_lstm_v1/consolidated/peak_event_scores.csv) · [High-flow coverage](../outputs/tables/stage_06_lstm_v1/consolidated/high_flow_coverage.csv)

| Design | Arm | Daily high-flow MAE | Signed peak error | Absolute peak error | Absolute timing error |
| --- | --- | --- | --- | --- | --- |
| Spatial | Daymet | 7.722 → 7.292 | −4.519 → −5.088 | 8.589 → 8.113 | 1.839 → 1.800 |
| Spatial | PARDIG-LR | 8.130 → 7.877 | −6.001 → −5.622 | 9.217 → 9.060 | 1.822 → 1.845 |
| Temporal | Daymet | 6.190 → 6.299 | −3.311 → −4.770 | 6.318 → 6.656 | 1.384 → 1.439 |
| Temporal | PARDIG-LR | 6.350 → 6.515 | −3.463 → −5.039 | 6.593 → 7.017 | 1.202 → 1.236 |
| Combined | Daymet | 7.870 → 7.424 | −4.053 → −4.093 | 8.382 → 8.009 | 1.270 → 1.390 |
| Combined | PARDIG-LR | 8.172 → 8.040 | −4.290 → −4.290 | 9.115 → 8.869 | 1.296 → 1.342 |

Lower daily high-flow MAE coexisted with greater absolute timing error for both LSTMs in combined validation and for PARDIG-LR LSTM in spatial validation. Absolute peak magnitude errors decreased in those comparisons. Daymet LSTM still had more negative signed spatial peak error. The S1 benchmark had greater timing errors and more negative signed peak errors for both arms, and greater absolute magnitude error for PARDIG-LR. The full spatial results preserve some of those patterns. S1 remains descriptive because of group support. [S1 benchmark](stage_06_s1_benchmark_handoff.md)

Of 672 interval rows, 532 are defined, including all 336 MAE rows. The remaining 140 peak-magnitude or timing rows fell short of the frozen 1,900 valid draws out of 2,000. For example, primary Population A temporal and combined event intervals have 1,857 valid 60-day draws, while their 30-day intervals have 1,924. The available primary LSTM-versus-XGBoost magnitude and timing intervals include zero. [Intervals and exact support counts](../outputs/tables/stage_06_lstm_v1/consolidated/paired_uncertainty.csv)

## Prespecified failure analysis

| Gauge | Verified spatial result and relevant support |
| --- | --- |
| 11180500 | All-flow E3 and E4 MAE of 0.510 and 0.685 mm/day exceeded their matching XGBoost values of 0.384 and 0.373 and the regional median's 0.499. LSTM NSE was −0.021 and −0.470. Both daily high-flow MAEs also exceeded their XGBoost counterparts on 287 days. |
| 08198500 | Daymet LSTM lowered daily high-flow MAE from 3.498 to 2.320. PARDIG-LR LSTM lowered it from 1.956 to 1.782. Both remain above the regional median's 1.675 mm/day on 282 days. Mean depth was 0.111 mm/day, with all-flow LSTM PBIAS of +191% and +258%. |
| 09306242 | Mean depth of 0.019 mm/day and an NSE observation sum of squared deviations of 5.322 (mm/day)² amplify relative metrics. E3 and E4 all-flow MAE improved versus matching XGBoost to 0.268 and 0.275 mm/day, and exceeded matching Ridge MAE of 0.220 and 0.109. LSTM NSE remained below −140 in both arms. |
| 10258000 | This area-flagged gauge retained all 5,754 spatial observations. LSTM all-flow MAEs were 1.124 and 1.061 mm/day versus 2.203 and 2.690 for XGBoost and 0.472 for the regional median. LSTM PBIAS remained above +600% in both arms. The observed mean was 0.171 mm/day. |
| 06154410 | LSTM spatial all-flow MAE fell versus XGBoost to 0.203 and 0.206 mm/day. Both LSTMs increased daily high-flow MAE against XGBoost on 188 days and underestimated event peaks. T2 and T3 retain zero observed targets. The later temporal scores remain unavailable. |

The five wet-maritime basins contributed 1,414 spatial high-flow days and 447 complete events. E3 and E4 high-flow MAEs were 19.764 and 21.425 mm/day, versus 19.416 and 21.927 for XGBoost. Mean signed peaks were −15.610 and −16.448 mm/day. In the fixed wet-maritime hydrograph at 11476600, the observed event peak was 40.69 mm/day, compared with 27.91 and 25.25 for XGBoost and 17.47 and 14.19 for LSTM. The four semi-arid basins had spatial LSTM high-flow MAEs of 1.471 and 1.496 mm/day. Population B contains one semi-arid basin, and its held-out spatial fold contains zero semi-arid training basins. The small stratum and basin-specific failures limit transfer conclusions. [Named gauges](../outputs/tables/stage_06_lstm_v1/diagnostics/named_gauge_failures.csv) · [Hydroclimatic tables](../outputs/tables/stage_06_lstm_v1/consolidated/hydroclimatic_summary.csv) · [Matched hydrographs](../outputs/figures/stage_06_lstm_v1/diagnostics/spatial_event_hydrographs.png)

On 155,358 spatial predictor keys, E3 and E4 produced 10,643 (6.85%) and 18,439 (11.87%) raw negatives. E1 and E2 produced 10,519 (6.77%) and 11,588 (7.46%). Among negatives, mean LSTM magnitude was 0.164 and 0.205 mm/day, versus 0.066 and 0.060 for XGBoost. LSTM negative frequencies were lower in temporal and combined validation on all predictor keys, with different behavior on high-flow days. The raw-negative high-flow mask counts all observed Q95 exceedances, including dates in basin-folds below the MAE support minimum. [Raw negative diagnostics](../outputs/tables/stage_06_lstm_v1/consolidated/raw_negative_summary.csv) · [Matched residual summaries](../outputs/tables/stage_06_lstm_v1/diagnostics/residual_summary.csv)

The comparisons measure model errors under fixed predictor, target and scoring definitions. Historical forcing and discharge window alignment, the rainfall and discharge footprint at area-flagged basins, and data gaps remain distinct limitations. Weather sequences and terrain offer partial information about snow, soil moisture, storage and routing. The study lacks direct hydrological-state predictors and leaves the mechanisms behind these errors unresolved. [Scientific risk register](stage_06_scientific_risk_register.md) · [Stage 05 failure evidence](stage_05_xgboost_scoring_evidence.md#prespecified-failure-diagnostics)

## Execution and evidence receipt

The 114 fits comprise 76 inner fits and 38 outer refits, including the six accepted S1 fits. All 19 fresh processes reproduced the paired prediction bytes. The ledger contains one completed attempt per slot, zero failed slots and zero resumed epochs. All inner partitions supported selection. Shared epochs were S1–S4 **5, 3, 18, 11**, T1–T3 **20, 12, 16**, and for combined folds in S1–S4 order **8, 11, 13, 6** at T1, **10, 12, 7, 11** at T2 and **4, 8, 6, 4** at T3. [Fold receipts and selected epochs](../outputs/tables/stage_06_lstm_v1/consolidated/fit_resources.csv) · [Learning curves](../outputs/figures/stage_06_lstm_v1/) · [Approved weather sequence inventory](../outputs/tables/stage_06_lstm_v1/S1/sequence_inventory.json)

On the pinned Tesla T4, the summed fit-process wall time was 3,660.33 s (61.0 min), including 149.54 s of sequence preparation, 2,997.39 s of training, 133.81 s of validation and 8.06 s of prediction. Training processed 419,646 batches at 140.00 batches/s. Host peak RSS was 1,752,309,760 bytes. Peak GPU allocation and reservation were 158,270,976 and 171,966,464 bytes. Checkpoints occupied 419,669,438 bytes and fold predictions 8,576,920 bytes. Separate scoring took 125.686 s and peaked at 563,998,720 bytes RSS. These measured times exclude fresh-process replay and the diagnostics run. [GPU preflight](../outputs/tables/stage_06_lstm_v1/gpu_preflight.json) · [Fit resources](../outputs/tables/stage_06_lstm_v1/consolidated/fit_resources.csv) · [Scoring resources](../outputs/tables/stage_06_lstm_v1/consolidated/report.json)

| Verified evidence | SHA-256 | Scope |
| --- | --- | --- |
| [Fit audit](../outputs/tables/stage_06_lstm_v1/consolidated/fit_audit.json) | 2297869e4262dca929f5d1d952f34790949cb9a988155c83ddc8b09d57d8cc1c | 19 fit and replay receipts, 1,604 checkpoint payloads, 313,146 predictor keys |
| [Scoring receipt](../outputs/tables/stage_06_lstm_v1/consolidated/report.json) | ffe33b1e5833a89037b2fb7b7d652135595cffb236b73051d9af150b22dfb86f | 12 score tables and 19 learning curves. Frozen Stage 04 high-flow coverage is byte-identical. |
| [Scored out-of-fold cases](../outputs/predictions/stage_06_lstm_v1/scored_cases.csv.gz) | 6ac5883e34934ec22e9b1273767c9e0962aea23f4d92aedc2f0876dc634a2c3a | 304,365 matched rows with raw and clipped predictions |
| [Diagnostics receipt](../outputs/tables/stage_06_lstm_v1/diagnostics/report.json) | 99fe84d3e3f405c74859435da07ba9fa303a1e1d2c8f5e2c21df10a06b3cf0df | Four tables and seven figures, including 122 days from the five pinned hydrograph windows |
| [Colab receipt](../outputs/tables/stage_06_lstm_v1/validation/colab_20261210T093729474469Z.json) | 5b8cb453c2202d5ee9135f199ecdb15acdbded45ad45131d950c11fbb0c2ac40 | 168 passed, zero failures and skips |
| [Local receipt](../outputs/tables/stage_06_lstm_v1/validation/local_20261210T081854168000Z.json) | 9f554ee162faab03fa1ebadb2ea512d584c3e780098889b71611ac35fc59a531 | 141 passed and 27 dependency-related skips. All 27 passed in Colab. |

Observed-versus-predicted and residual figures are available for [spatial](../outputs/figures/stage_06_lstm_v1/diagnostics/spatial_observed_vs_predicted.png), [temporal](../outputs/figures/stage_06_lstm_v1/diagnostics/temporal_observed_vs_predicted.png) and [combined validation](../outputs/figures/stage_06_lstm_v1/diagnostics/combined_observed_vs_predicted.png). The [figure manifest](../outputs/tables/stage_06_lstm_v1/diagnostics/report.json) records all seven hashes.

## Proposed Stage 07 and Gate C plan

1. Request separate authorization for an outcome-free Gate C review. Verify the pinned candidate and connectivity assignments, approved geometry and area rules, acquisition feasibility and matched predictor support. Keep the protected discharge outcomes sealed.
2. Before an independent evaluation, submit a separate protocol covering the protected cohort and date windows, all approved training roles, training-only normalizers and shared selection rules, the matched baselines and both LSTM arms, and the exact case and quality masks. Prespecify threshold and event reference windows, metric and interval support, the primary contrasts, and the interpretation of timing limitations. Retain the documented configuration differences and the same retrospective calendar-label interpretation.
3. Seek explicit Gate C and execution approval for the resulting protocol, data access, fit ceiling and compute environment. If approved, fit on authorized development roles, checksum and replay protected predictor-only predictions, then join outcomes in the authorized scoring step. Apply the prespecified high-flow and event diagnostics and document all support failures.
4. Submit the independent evidence for Gate D review with the unchanged scientific limitations and a reproducible decision record.

Stage 07 execution and Gate C closure require separate Master Chat approval. [Stage 04 feasibility and protected assignment audit](stage_04_8_predictive_feasibility.md) · [Stage 06 scientific risks](stage_06_scientific_risk_register.md)
