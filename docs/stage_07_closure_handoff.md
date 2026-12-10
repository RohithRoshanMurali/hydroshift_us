# HydroShift-US | Stage 07 closure handoff

The prespecified independent spatial evaluation completed on 11 December 2026 IST. Recommend a **conditional Gate D pass** for retrospective spatial evaluation. Gates A, B and C remain conditional passes. Gate D remains pending Master Chat review, and Stage 08 requires separate authorization.

## Execution and coverage

- Colab passed all 15 live preflight tests before the broker accessed any protected outcomes. The broker released exactly the 24 authorized USGS members from the pinned local archive. The held semi-arid catchment and all unapproved members remained outside extraction and scoring. The worker received date-window observations and read-only predictions in an isolated filesystem.
- The prediction CSV, canonical key stream and lock receipt matched their frozen hashes before and after scoring. The local audit verified the read-only snapshot, exact replay, 22 prediction-lock receipts, 33 evaluation artifacts, 48 member access receipts and the SHA-256 and CRC32 of all 24 saved discharge members. Execution performed zero new model fits, predictions, external acquisitions or post-test optimization.
- The primary cohort covers 24 connectivity groups and target labels from 1 April 1999 through 31 December 2014. Of 138,096 locked basin-days, 135,388 met the primary observation mask, including 123,746 A observations, 11,642 A:e observations and 13,700 valid zero flows. The shared mask excluded 1,553 absent observation dates and 1,155 records with missing discharge. All 24 catchments met high-flow support under both quality masks. [Evaluation report](../data/interim/stage_07_independent_v1/report.json) · [Local verification](../data/interim/stage_07_independent_v1/local_verification.json)

| Fixed cohort and quality mask | Eligible basin-days | Strict Q95 exceedance days | Complete events |
| --- | ---: | ---: | ---: |
| Primary cohort, A/A:e | 135,388 | 6,709 | 1,798 |
| Primary cohort, A only | 123,746 | 6,534 | 1,700 |
| Stricter 15-catchment cohort, A/A:e | 85,542 | 4,263 | 1,143 |
| Stricter 15-catchment cohort, A only | 77,583 | 4,176 | 1,092 |

One event was censored in the primary cohort. The stricter cohort had 86,310 locked basin-days. A-only scoring reused the frozen thresholds and event windows. [Coverage and event evidence](../data/interim/stage_07_independent_v1/attempts/2026-12-10T191311-606696+0000_2ab4fc79/scores/high_flow_support.csv)

## Primary results

Each contrast is PARDIG-LR minus Daymet with the same model configuration. Positive values indicate higher error with PARDIG-LR. All four 95% pointwise intervals used 2,000 valid paired draws with 30-day calendar blocks and group resampling.

| Flow | Configuration | Equal-basin ΔMAE (mm/day) | 95% pointwise interval | Basins with higher PARDIG-LR MAE |
| --- | --- | ---: | --- | ---: |
| All flow | XGBoost | +0.248 | [0.097, 0.450] | 19/24 |
| All flow | LSTM | +0.170 | [0.073, 0.281] | 18/24 |
| High flow | XGBoost | +0.602 | [−0.306, 1.815] | 14/24 |
| High flow | LSTM | +0.165 | [−0.438, 0.955] | 11/24 |

Daymet yielded lower all-flow MAE in both prespecified comparisons. The high-flow intervals leave the direction unresolved. The 60-day blocks, A-only mask and stricter 15-catchment cohort preserved those conclusions. The development-to-independent all-flow configuration rankings were unchanged. Daymet LSTM had the lowest independent all-flow MAE. Daymet XGBoost had the lowest independent high-flow MAE point estimate. [Primary contrasts](../data/interim/stage_07_independent_v1/attempts/2026-12-10T191311-606696+0000_2ab4fc79/scores/primary_contrasts.csv) · [Uncertainty and sensitivity](../data/interim/stage_07_independent_v1/attempts/2026-12-10T191311-606696+0000_2ab4fc79/scores/paired_uncertainty_and_sensitivity.csv)

| Configuration | All-flow MAE (mm/day) | High-flow MAE (mm/day) |
| --- | ---: | ---: |
| Regional median | 1.860 | 11.994 |
| Daymet Ridge | 1.492 | 7.525 |
| PARDIG-LR Ridge | 1.801 | 7.914 |
| Daymet XGBoost | 1.094 | 6.494 |
| PARDIG-LR XGBoost | 1.342 | 7.096 |
| Daymet LSTM | 0.989 | 6.642 |
| PARDIG-LR LSTM | 1.159 | 6.807 |

## Secondary evidence and limits

- Both within-source LSTM versus XGBoost all-flow comparisons favored the LSTM configurations. Both high-flow intervals included zero. The source-by-configuration interaction was −0.078 mm/day [−0.200, 0.023] for all flow and −0.437 mm/day [−1.157, 0.181] for high flow. Model architecture, predictor representation and fitting differ across configurations. [Secondary contrasts](../data/interim/stage_07_independent_v1/attempts/2026-12-10T191311-606696+0000_2ab4fc79/scores/secondary_contrasts.csv)
- High-flow underprediction by PBIAS affected 17–19 of 24 catchments for each nonlinear configuration. Negative NSE and KGE persisted, and KGE for the constant regional median was undefined. Zero-floor clipping reduced equal-basin all-flow MAE by 0.194 mm/day for each Ridge arm and at most 0.014 mm/day for any nonlinear arm. Wet-maritime high-flow point gaps favored Daymet in both comparisons. The four semi-arid catchments showed mixed high-flow directions. Stratum estimates are descriptive. [Private detailed handoff](../data/interim/stage_07_independent_v1/attempts/2026-12-10T191311-606696+0000_2ab4fc79/stage_07_closure_handoff.md)
- Historical development LSTMs used CUDA. Final LSTM training and protected inference used different CPU builds. The original exact cross-runtime E3/E4 fixture mismatch remains documented. The approved 1e-5 mm/day comparison bound applied only to historical development fixtures. The protected prediction lock replay matched exactly in its approved runtime. [Prediction lock handoff](stage_07_prediction_lock_handoff.md)
- Historical Daymet and USGS observation windows and PARDIG-LR reconstruction dependencies remain unresolved. The nominal one-day label lead supports a retrospective comparison. Operational flood forecasting, independent temporal generalization, precipitation measurement superiority and equivalence remain unestablished. Missing hydrological states and small stratum sizes limit the interpretation of failures. [Stage 07 risk register](stage_07_scientific_risk_register.md)

Master Chat can review the conditional Gate D recommendation and decide whether to authorize Stage 08 reporting and reproducibility work. The private evaluation report indexes the verified access and lock records, matched coverage, score tables, failure diagnostics and three figures. Keep the frozen estimates and label any subsequent outcome-guided research as exploratory. [Artifact registry](../ARTIFACTS.md)
