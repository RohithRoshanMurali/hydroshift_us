# HydroShift-US | Stage 06 S1 benchmark handoff

The authorized regional LSTM benchmark passed on spatial fold S1. All six approved fits, fresh-process replay and matched scoring are complete. The other 18 development folds and up to 108 fits await Master Chat approval. Gates A and B are CONDITIONAL PASS. Gates C and D are PENDING. [Frozen Stage 06 protocol](stage_06_lstm_protocol.md)

## Matched S1 results

Primary Population A includes 39,914 observed basin-days across seven unseen development basins, of which 1,995 exceed their frozen basin-fold Q95. The matched peak analysis covers 414 complete primary events. The A-only and fixed Population B sensitivities preserve the direction of each LSTM-versus-XGBoost MAE contrast and of both direct LSTM precipitation contrasts. Each model's MAE gives equal weight to each eligible basin. [Fold scores](../outputs/tables/stage_06_lstm_v1/S1/scores/fold_summary.csv) · [Frozen support](../outputs/tables/stage_06_lstm_v1/S1/scores/high_flow_coverage.csv)

| Model | All-flow MAE (mm/day) | High-flow MAE (mm/day) |
| --- | ---: | ---: |
| Daymet LSTM (E3) | 1.174 | 5.552 |
| PARDIG-LR LSTM (E4) | 1.402 | 5.468 |
| Daymet XGBoost (E1) | 1.344 | 6.275 |
| PARDIG-LR XGBoost (E2) | 1.267 | 5.637 |
| Daymet Ridge (B1) | 1.685 | 7.377 |
| PARDIG-LR Ridge (B2) | 1.710 | 8.583 |
| Training-derived regional median | 2.384 | 12.538 |

- E3 reduced mean MAE by 0.170 mm/day overall and 0.724 mm/day at high flow versus Daymet XGBoost. MAE improved in five of seven basins overall and four of seven at high flow. E4 increased all-flow mean MAE by 0.136 mm/day and reduced high-flow mean MAE by 0.169 mm/day versus PARDIG-LR XGBoost. E4 improved on its XGBoost counterpart in three of seven basins for each flow subset. Both LSTM arms reduced mean MAE versus the matching Ridge and the regional median in both subsets. [Fold scores](../outputs/tables/stage_06_lstm_v1/S1/scores/fold_summary.csv)
- Within the LSTM pair, PARDIG-LR minus Daymet MAE was +0.228 mm/day overall and −0.083 mm/day at high flow. The S1 uncertainty tables preserve point estimates across the frozen contrasts and masks. All 224 interval rows have thin support because the contributing group count is six or seven, below the protocol minimum of ten. Interpret these as descriptive findings from one spatial development fold. [Paired uncertainty](../outputs/tables/stage_06_lstm_v1/S1/scores/paired_uncertainty.csv)
- Peak timing error increased from 1.22 to 1.40 days with Daymet and from 1.21 to 1.44 days with PARDIG-LR when moving from XGBoost to LSTM. Mean signed peak errors became more negative in both arms, reaching −3.45 and −4.34 mm/day. Mean absolute peak magnitude error went from 6.89 to 6.24 mm/day with Daymet and from 6.31 to 6.46 with PARDIG-LR. High-flow daily MAE and event timing show different aspects of model performance. [Fold scores](../outputs/tables/stage_06_lstm_v1/S1/scores/fold_summary.csv) · [Matched peak events](../outputs/tables/stage_06_lstm_v1/S1/scores/peak_event_scores.csv)
- E3 and E4 produced 490 and 286 negative raw predictions, respectively, among the 39,914 primary scored days. Both had zero on the 1,995 high-flow days. Each LSTM had negative NSE in one basin and negative KGE in two. Semi-arid gauge `11180500` had negative NSE and KGE in both arms. Gauge `08198500` also had negative KGE and positive bias in both arms. [Raw-negative diagnostics](../outputs/tables/stage_06_lstm_v1/S1/scores/raw_negative_diagnostics.csv) · [Basin scores](../outputs/tables/stage_06_lstm_v1/S1/scores/basin_fold_scores.csv)

## Execution and provenance

S1 selected epoch 5 with shared inner validation MAE of 0.942283 mm/day. Patience stopped inner evaluation after epoch 10. The two final fits used epoch 5. The fit process took 255.92 s on one Tesla T4, with 125.34 s of training at 141.06 batches/s. The GPU peak allocation was 150.94 MiB and host peak RSS was 1.56 GiB. The 19-fold compute projection is 32.3 min at S1 epoch counts and 120.4 min at the ceiling. These point estimates exclude additional setup, checkpointing, replay and scoring. [CUDA preflight](../outputs/tables/stage_06_lstm_v1/gpu_preflight.json) · [Fit and compute receipt](../outputs/tables/stage_06_lstm_v1/S1/fit_report.json) · [Learning curves](../outputs/figures/stage_06_lstm_v1/S1/learning_curves.png)

| Evidence | Verified result |
| --- | --- |
| [Fit report](../outputs/tables/stage_06_lstm_v1/S1/fit_report.json) | `98de85836d7c65927f0f0ea385fbd06304ef14816e81c4ae48c467620b0a5e31`. Six fits and 56 checkpoint receipts. |
| [Replay receipt](../outputs/tables/stage_06_lstm_v1/S1/replay.json) | `066d7db781614912137e39fdf6126082f628ef2e8b15531b17188fbb958debff`. All six final checkpoints reopened. Replay used zero fits and exactly reproduced the paired predictor-only file with 40,278 rows. |
| [Matched score report](../outputs/tables/stage_06_lstm_v1/S1/scores/report.json) | `5032690c3aab74333a616529702277d504d5df4f32e4327d7ed539a07a029b79`. All nine score table hashes and row counts and the learning-curve hash matched. The seven high-flow coverage rows match frozen Stage 04 support. |

The first scoring attempt failed while exporting an empty temporal-window table. The spatial scorer now records that table as inapplicable. The Colab rerun passed using the saved predictions and zero new fits. All four original Stage 06 tests passed in Colab. The local suite recorded 141 passes and 26 dependency-related skips, including a passing regression test for the export fix. S1 fit, replay and scoring records show zero protected outcome access. [Scorer](../notebooks/colab_stage_06_lstm_score.py) · [Tests](../tests/test_stage_06_lstm.py)

## Master Chat decision

Record S1 as passed and assess authorization for the other 18 development folds under the frozen E3/E4 protocol and the remaining 108-fit ceiling. If approved, retain S1, select one shared epoch count independently for each remaining fold, and keep the matched population, score masks, peak definitions and uncertainty rules. The next-day lead continues to use retrospective calendar labels. Historical timing and reconstruction dependencies remain open. [Frozen protocol](stage_06_lstm_protocol.md) · [Scientific risk register](stage_04_7_scientific_risk_register_v2.md)
