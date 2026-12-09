# HydroShift-US | Task 04.7 verified sensitivity evidence

## S1 | Accumulation and day boundaries

Population A spatial results use equal-basin MAE in mm/day. All models share 152,431 scored days across 27 basins. High-flow scores use 7,560 strict Q95 exceedances and 1,832 complete events. The intervals use 2,000 paired connectivity-group and 30-day calendar-block bootstrap draws.

| Model or convention | All-flow MAE | High-flow MAE | Δ all-flow MAE vs UTC right-endpoint (95% interval) | Δ high-flow MAE vs UTC right-endpoint (95% interval) |
| --- | ---: | ---: | ---: | ---: |
| Daymet | 1.696 | 8.469 | — | — |
| PARDIG-LR UTC right-endpoint | 1.964 | 9.298 | — | — |
| PARDIG-LR UTC trapezoid | 1.965 | 9.301 | +0.00018 [−0.00011, +0.00047] | +0.00252 [−0.00044, +0.00556] |
| PARDIG-LR local standard | 1.958 | 9.163 | −0.00647 [−0.02214, +0.00957] | −0.13584 [−0.28873, +0.00718] |

Both alternative PARDIG-LR fits had higher MAE than Daymet over all scored days and on high-flow days. Their paired intervals against Daymet excluded zero for both block lengths in the primary spatial analysis. Both intervals against UTC right-endpoint included zero at each block length. These comparisons stay within the frozen retrospective Ridge configuration. The accepted UTC right-endpoint convention remains the reference.

Local-standard day high-flow MAE improved in 16 basins and deteriorated in 11 relative to UTC right-endpoint. Mean signed peak error was −7.24 mm/day with local-standard day, −7.84 with trapezoid and −7.83 with UTC right-endpoint. Mean absolute peak timing errors were 1.78, 1.92 and 1.90 days, respectively. Local-standard day gave the highest raw negative rate on scored spatial keys at 26.64%, versus 25.70% for trapezoid, 25.72% for UTC right-endpoint and 23.19% for Daymet. The prediction-floor and peak underprediction risks persist. The experiment leaves the historical observation windows and PARDIG-LR reconstruction dependencies unresolved.

The Colab score run took 40.602 seconds and used 311,488,512 bytes peak RSS. The Mac matched 11 table hashes and row counts, the fixed scored-case file and both prediction and fit pins. [S1 receipt](../outputs/tables/stage_04_s1_scores_v1/report.json) · [Paired intervals](../outputs/tables/stage_04_s1_scores_v1/paired_uncertainty.csv) · [Basin-fold scores](../outputs/tables/stage_04_s1_scores_v1/basin_fold_scores.csv) · [Peak events](../outputs/tables/stage_04_s1_scores_v1/peak_event_scores.csv)

## S2 | Antecedent weather history

The table shows the change in Population A spatial MAE from each matched 90-day refit, in mm/day. Positive changes mean larger error for the alternative. The 95% intervals use paired connectivity-group and 30-day calendar-block draws.

| Alternative history | Daymet all flows | Daymet high flows | PARDIG-LR all flows | PARDIG-LR high flows |
| --- | ---: | ---: | ---: | ---: |
| 30 days | +0.088 [+0.028, +0.164] | +0.204 [+0.064, +0.352] | +0.025 [−0.030, +0.076] | +0.056 [−0.015, +0.129] |
| 180 days | −0.028 [−0.093, +0.035] | +0.011 [−0.120, +0.156] | +0.007 [−0.032, +0.046] | +0.070 [−0.031, +0.217] |
| 365 days | −0.011 [−0.120, +0.101] | +0.060 [−0.142, +0.280] | +0.036 [−0.058, +0.136] | +0.085 [−0.076, +0.268] |

Shortening the history increased Daymet error over all scored days and on high-flow days. Its intervals excluded zero with both block lengths. All other history intervals in the table included zero with both block lengths. Daymet had lower spatial MAE than PARDIG-LR for all three alternatives in both flow sets. The paired precipitation-source gaps remained positive at both block lengths. The history contrasts refer to Ridge summaries and do not establish a preferred XGBoost or LSTM history.

The 30-, 180- and 365-day comparisons retained 152,431, 150,001 and 145,006 observed spatial cases, respectively, across the same 27 basins. High-flow support fell from 7,560 days at 30 days to 7,427 and 7,172 as the required history grew. The native 30-day calendar offered 1,620 additional spatial cases that were outside the matched 90-day comparison. Temporal and combined evaluation counts stayed at 75,967 each.

On the restricted 365-day spatial dates, changing only the training support of the 90-day fit changed MAE by −0.013 mm/day for Daymet and −0.022 for PARDIG-LR over all flows. High-flow MAE changed by +0.020 and +0.026 mm/day. The separate evaluation-support table applies the original 90-day predictions to the restricted held-out dates. In that comparison, changes in high-flow error also reflect reapplying Q95 and event support on the restricted reference dates.

The Colab score run took 198.255 seconds and used 843,730,944 bytes peak RSS. The Mac verified the score receipt, all 11 tables and the baseline and fit pins. [S2 receipt](../outputs/tables/stage_04_s2_scores_v1/report.json) · [Paired intervals](../outputs/tables/stage_04_s2_scores_v1/paired_uncertainty.csv) · [Evaluation support](../outputs/tables/stage_04_s2_scores_v1/evaluation_support_effect.csv) · [High-flow coverage](../outputs/tables/stage_04_s2_scores_v1/high_flow_coverage.csv)

## S3 | Joint removal of elevation and slope

Population A spatial comparisons use the same 27 basins, 152,431 observed days, 7,560 strict-Q95 days and 1,832 complete events. The paired 95% intervals use connectivity-group and 30-day calendar-block resampling. MAE and changes are in mm/day.

| Precipitation input | Flow | With terrain | Weather only | Change from removing terrain (95% interval) |
| --- | --- | ---: | ---: | ---: |
| Daymet | All days | 1.696 | 1.736 | +0.040 [−0.090, +0.167] |
| Daymet | High flows | 8.469 | 8.598 | +0.129 [−0.129, +0.388] |
| PARDIG-LR | All days | 1.964 | 2.119 | +0.155 [−0.206, +0.449] |
| PARDIG-LR | High flows | 9.298 | 9.901 | +0.602 [+0.104, +1.158] |

Removing terrain widened the high-flow PARDIG-LR minus Daymet MAE gap by 0.473 mm/day. Its paired 95% interval was +0.162 to +0.819 mm/day with 30-day blocks and +0.164 to +0.822 with 60-day blocks. On all days, the gap widened by 0.114 mm/day with intervals spanning zero. Daymet had lower weather-only MAE for both flow sets. The comparison estimates the joint contribution of the two terrain predictors in these Ridge fits. Individual contributions and physical mechanisms remain unresolved.

On scored spatial days, the raw negative rate fell from 23.19% to 21.76% for Daymet and from 25.72% to 17.97% for PARDIG-LR. Mean signed peak error after terrain removal remained negative at −6.45 and −8.02 mm/day, respectively. PARDIG-LR had fewer negative raw predictions alongside higher high-flow MAE and larger mean peak underprediction. These diagnostics capture different aspects of model error.

The Colab score run took 44.279 seconds at 278,282,240 bytes peak RSS. The Mac verified the receipt, all 12 tables and the identical Task 04.6 high-flow coverage bytes. [S3 receipt](../outputs/tables/stage_04_s3_scores_v1/report.json) · [Paired intervals](../outputs/tables/stage_04_s3_scores_v1/paired_uncertainty.csv) · [Source gap](../outputs/tables/stage_04_s3_scores_v1/terrain_source_interaction.csv) · [Raw negatives](../outputs/tables/stage_04_s3_scores_v1/raw_negative_summary.csv)

## S4 | Population B refit

The A fits and B refits share all 119,916 observed spatial days across the same 21 B basins. High-flow scoring uses the same 5,955 strict-Q95 days and 1,434 complete events. The paired 95% intervals use connectivity-group and 30-day calendar-block resampling. MAE and changes are in mm/day.

| Model | Flow | A fit on B | B refit on B | Change from refitting on B (95% interval) |
| --- | --- | ---: | ---: | ---: |
| Regional median | All days | 2.016 | 2.010 | −0.006 [−0.040, +0.028] |
| Regional median | High flows | 12.111 | 12.004 | −0.107 [−0.141, −0.067] |
| Daymet Ridge | All days | 1.657 | 1.645 | −0.011 [−0.066, +0.046] |
| Daymet Ridge | High flows | 7.641 | 7.727 | +0.086 [−0.117, +0.316] |
| PARDIG-LR Ridge | All days | 1.881 | 1.799 | −0.082 [−0.192, +0.005] |
| PARDIG-LR Ridge | High flows | 8.341 | 8.468 | +0.127 [−0.086, +0.386] |

All Ridge refit intervals included zero at both block lengths. The regional median refit lowered high-flow MAE with intervals below zero, and both Ridge arms still had lower high-flow MAE than their respective regional medians. Daymet had lower MAE on the B refit. Its high-flow advantage was 0.741 mm/day with a 30-day block interval of +0.131 to +1.376 mm/day for PARDIG-LR minus Daymet. Its all-flow advantage was 0.154 mm/day with an interval spanning zero.

Population B contains one semi-arid gauge, 09447800. The spatial fold holding it out has three semi-arid training gauges in A and zero in B. Its all-flow spatial MAE increased by 0.183 mm/day for Daymet and 0.121 mm/day for PARDIG-LR when refitting on B. Its high-flow MAE increased by 0.144 and 0.192 mm/day, respectively. These are single-gauge diagnostics. The refit simultaneously changed the available training basins across multiple strata.

The Colab score run took 47.196 seconds at 297,476,096 bytes peak RSS. The Mac verified all 12 score tables, exact A-fit-on-B MAE agreement with Task 04.6, and coverage for 147 B basin-folds. [S4 receipt](../outputs/tables/stage_04_s4_scores_v1/report.json) · [Paired intervals](../outputs/tables/stage_04_s4_scores_v1/paired_uncertainty.csv) · [Semi-arid diagnostic](../outputs/tables/stage_04_s4_scores_v1/semi_arid_diagnostics.csv)

## S5 | Discharge quality

All 19 folds kept their original training gauges under the A-only restriction. The four spatial refits kept 429,198 training-label occurrences and excluded 28,095 estimated observations appearing in the training folds. Evaluation uses both quality masks separately. All 27 basins meet the high-flow support rule in the spatial design under both masks. The primary mask contains 152,431 days and 1,832 complete events. The A-only mask contains 143,066 days and 1,718 events with the original Q95 thresholds.

| Model | Evaluation mask | All-flow MAE change (95% interval) | High-flow MAE change (95% interval) |
| --- | --- | ---: | ---: |
| Daymet Ridge | Primary | +0.008 [−0.005, +0.021] | −0.040 [−0.081, −0.003] |
| Daymet Ridge | A only | +0.006 [−0.006, +0.019] | −0.040 [−0.080, −0.003] |
| PARDIG-LR Ridge | Primary | +0.005 [−0.007, +0.018] | −0.016 [−0.047, +0.009] |
| PARDIG-LR Ridge | A only | +0.003 [−0.009, +0.016] | −0.015 [−0.046, +0.010] |

Changes are in mm/day and compare the A-only training fit with the fixed Task 04.6 fit on identical cases. Intervals use the 30-day paired block procedure. The Daymet high-flow decrease excluded zero under both scoring masks and both block lengths. The remaining training contrasts included zero. Daymet retained a high-flow MAE advantage of 0.854 mm/day under A-only training on either scoring mask. Contrasts between the evaluation masks hold each fit fixed and describe changes in eligible observations and events.

The Mac verified all 13 scoring tables and identical high-flow coverage to Task 04.6. Colab scoring took 54.506 seconds at 312,180,736 bytes peak RSS. [S5 receipt](../outputs/tables/stage_04_s5_scores_v1/report.json) · [Paired intervals](../outputs/tables/stage_04_s5_scores_v1/paired_uncertainty.csv) · [Quality inventory](../outputs/tables/stage_04_s5_scores_v1/quality_inventory.csv) · [Evaluation-mask sensitivity](../outputs/tables/stage_04_s5_scores_v1/evaluation_quality_sensitivity.csv)

## S6 | Historical eras and March 2014 marker

The fixed predictions were grouped by target label. The primary spatial results use Population A and equal basin weights. Rainfall summaries refer to matched issue labels t. High-flow scores retain the original basin-fold Q95 and require at least 20 exceedances and five complete original event windows within the era. Intervals use the paired 30-day block procedure.

| Target era | Flow | Scored basins | Scored days | Complete events scored | Daymet MAE | PARDIG-LR MAE | PARDIG-LR minus Daymet MAE (95% interval) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1999–2007 | All days | 27 | 86,319 | — | 1.640 | 1.869 | +0.230 [+0.045, +0.427] |
| 1999–2007 | High flows | 27 | 4,374 | 1,006 | 8.803 | 9.634 | +0.831 [+0.176, +1.605] |
| 2008–2014 | All days | 27 | 66,112 | — | 1.769 | 2.089 | +0.320 [+0.102, +0.548] |
| 2008–2014 | High flows | 25 | 3,108 | 819 | 8.462 | 9.402 | +0.940 [+0.291, +1.644] |
| Jan–Feb 2014 | All days | 26 | 1,534 | — | 1.731 | 2.114 | +0.384 [thin support] |
| Jan–Feb 2014 | High flows | 0 | 0 | 0 | — | — | Unavailable |
| Mar–Dec 2014 | All days | 26 | 6,947 | — | 1.874 | 2.286 | +0.411 [+0.161, +0.712] |
| Mar–Dec 2014 | High flows | 3 | 68 | 31 | 23.892 | 27.026 | +3.134 [thin support] |

MAE is in mm/day. Both broad eras retained positive intervals at both block lengths. The March–December all-flow interval was defined at 30 days with thin support at 60 days. January–February had 38 spatial Q95 exceedances across the basin-folds but each basin-fold failed at least one high-flow requirement. Temporal and combined evaluation use 9,855 observed days each in 1999–2007 and 66,112 each in 2008–2014, with different fitted roles. Their March–December high-flow scores admit only two basin-folds per design.

Matched issue-day Daymet/PARDIG-LR rainfall means were 3.500/1.937 mm/day in 1999–2007 and 3.727/2.199 mm/day in 2008–2014. Their 95th percentiles were 19.61/11.35 and 20.40/12.79 mm/day, respectively. Precipitation, catchment response, seasons and dates vary across eras. Product mechanism and measurement accuracy remain unresolved. [Precipitation distributions](../outputs/tables/stage_04_s6_era_v1/precipitation_summary.csv)

All 1,534 January–February spatial cases had histories entirely before 1 March. Among 6,947 March–December targets, 26 histories were wholly before the marker, 2,314 crossed it, and 4,607 started on or after it. These counts locate calendar labels relative to the documented vintage marker. Exact PARDIG-LR training dates, scenes and upstream observation support remain unresolved.

Colab took 24.543 seconds at 237,006,848 bytes peak RSS. The Mac verified the 12 tables and the frozen input hashes. [S6 receipt](../outputs/tables/stage_04_s6_era_v1/report.json) · [Paired intervals](../outputs/tables/stage_04_s6_era_v1/paired_uncertainty.csv) · [Era coverage](../outputs/tables/stage_04_s6_era_v1/era_coverage_summary.csv) · [History timing](../outputs/tables/stage_04_s6_era_v1/weather_history_timing.csv)
