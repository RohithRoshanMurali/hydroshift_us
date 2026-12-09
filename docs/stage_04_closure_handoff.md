# HydroShift-US | Stage 04 closure and Stage 05 authorization handoff

Task 04.8 is complete. Request Master Chat review of Stage 04 closure, the Gate B recommendation of **CONDITIONAL PASS**, and separate authorization for **Stage 05 regional XGBoost development only**. Gate A remains CONDITIONAL PASS. Gate B remains PENDING until Master Chat records its decision. The Stage 06 LSTM protocol is available for later review under separate authorization.

## Evidence for the decision

Both Ridge arms beat the training-only median at high flows across all three designs. On 7,560 spatial high-flow days across 27 basins, the median scored 12.590 mm/day, Daymet Ridge scored 8.469, and PARDIG-LR Ridge scored 9.298. The Ridge arms improved on the median in 23 and 22 basins respectively. Both arms also improved the spatial all-flow mean, with gains in 12 and 11 basins. PARDIG-LR's combined all-flow mean MAE exceeded the median by 0.038 mm/day. Both arms reduced absolute peak magnitude and daily timing errors relative to the median, while their spatial peaks remained underpredicted by 6.54 and 7.83 mm/day on average. [Full feasibility assessment and Gate B matrix](stage_04_8_predictive_feasibility.md)

The six authorized sensitivities support carrying forward the original reference recipe. Daymet's lower primary spatial Ridge error persisted across the tested cases. Baseline gains over the median support a controlled test of nonlinear models. Hydroclimatic and individual-basin results vary. The end-to-end timing of the two inputs, future-information risk and the causal meaning of historical product differences remain unresolved. Development scope is retrospective calendar-label prediction. [Consolidated sensitivity results](stage_04_7_sensitivity_evidence.md) · [Scientific risk register v2](stage_04_7_scientific_risk_register_v2.md)

## Proposed next work

| Decision item | Proposal |
| --- | --- |
| Stage 05 | E1 Daymet and E2 PARDIG-LR regional XGBoost, using the frozen 28-feature representation and common 90-day support. Select shared depth and training rounds inside two inner partitions per outer fold. Benchmark both against the corresponding Ridge fit and training-only median. Plan for at most 266 fits in a comparable two-vCPU environment and verify resources on the first authorized fold. [XGBoost protocol](stage_05_xgboost_proposal.md) |
| Stage 06 | E3 Daymet and E4 PARDIG-LR regional PyTorch LSTM with 90×5 inputs and two shared terrain features. Select an epoch jointly using inner roles only. The proposed ceiling is 114 fits. Prefer a CUDA GPU and verify throughput before a full run. [LSTM protocol](stage_06_lstm_proposal.md) |
| Shared controls | Retain A primary, B spatial-support sensitivity, 19 frozen outer folds, A/A:e targets, A-only scoring, equal-basin MAE, fixed event support and paired uncertainty, the geometry holds and area flags, and sealed protected labels. |

## Verification record

The Mac verified and pinned 221 files, all 19 baseline fit-fold records and 190 sensitivity fit-fold records. All 146 tests passed. Task 04.8 ran zero model fits and accessed zero protected outcomes. The decision and any execution authorization remain with Master Chat. [Evidence manifest with SHA-256 pins](../outputs/tables/stage_04_8_integrity_v1.json)
