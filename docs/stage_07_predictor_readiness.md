# HydroShift-US | Stage 07 predictor preparation and Gate C readiness

Stage 07 predictor preparation is complete and ready for Master Chat review. Recommend 24 catchments for the primary spatial evaluation and 15 for the fixed stricter spatial-support sensitivity. Retain one semi-arid catchment on primary hold in the frozen 25. Stage 06 is CLOSED CONDITIONAL. Gates A and B are CONDITIONAL PASS. Gates C and D are PENDING. [Master Chat decision record](../DECISIONS.md) · [Verified bundle](../data/interim/stage_07_predictors_v1/predictor_bundle_verification.json)

## Cohort and scientific holds

The frozen 25-catchment manifest retains the deterministic seed, ranking implementation, exact basins, group assignments and geometry evidence. The 15- and 35-catchment acquisition alternatives are historical. The predictor-only review identified a second reason to retain the existing hold on the same catchment. The proposed primary cohort retains the other 24 without replacement. The stricter subset applies the frozen spatial-support checks to those 24. [Private frozen scope](../data/interim/stage_07_predictors_v1/freeze.json) · [Population proposal](../data/interim/stage_07_predictors_v1/predictor_bundle/population_proposal.json)

The archived CAMELS station coordinates match the selection topography coordinates for all 25, and the archived station HUCs agree with the approved Daymet entries. The held catchment has a 573 m outlet-to-polygon discrepancy, a native polygon of 1,728.84 km², and a published station, Fabric and GAGES-II area of 1,509.83 km². Its Daymet header area is 737.83 km². The polygon is 134.31% larger than the header area, and both archived published areas are 104.63% larger than the header area. The archived regional component sum is within 0.002% of the native polygon area and shares the same archive lineage. PARDIG-LR covers the native polygon footprint. For the same volumetric flow, the Daymet header divisor would yield approximately 2.05 times the depth obtained with the published station area. This comparison uses area metadata alone. Retain the original normalization and the hold. [Archived spatial metadata](../data/interim/stage_07_predictors_v1/archived_spatial_metadata.json) · [Daymet header and spatial disposition](../data/interim/stage_07_predictors_v1/predictor_bundle/spatial_disposition.json)

| Predictor scope | Catchments and groups | Eligible predictor keys | Unsupported predictor keys |
| --- | ---: | ---: | ---: |
| Frozen cohort | 25 | 143,850 | 0 |
| Primary proposal | 24 | 138,096 | 0 |
| Held separately | 1 | 5,754 | 0 |
| Fixed stricter subset | 15 | 86,310 | 0 |

| Hydroclimatic stratum | Frozen | Primary proposal | Stricter subset |
| --- | ---: | ---: | ---: |
| Continental or mixed | 5 | 5 | 4 |
| Humid lowland | 5 | 5 | 3 |
| Semi-arid | 5 | 4 | 2 |
| Snow-dominated mountain | 5 | 5 | 2 |
| Wet maritime | 5 | 5 | 4 |

Both proposed evaluation scopes cover all seven geographic zones. Among the 24 primary catchments, eight meet or exceed the 0.5 cell-weight screen, six fall below 75 km², four exceed the 10% native-polygon/Daymet-header area threshold and three exceed the 10% Fabric/GAGES-II threshold. These flags overlap across the nine catchments omitted from the stricter subset. Twelve primary catchments have the steep-terrain flag and seven have the coastal proxy flag. Both flags remain descriptive. Complete weather support establishes the predictor inventory. Observed-flow availability and event support are still unknown. [Spatial flags](../data/interim/stage_07_predictors_v1/predictor_bundle/spatial_disposition.json) · [Population proposal](../data/interim/stage_07_predictors_v1/predictor_bundle/population_proposal.json)

## Approved training and scoring

The training-key manifest has 152,431 ordered eligible development keys from 27 Population A gauges. It preserves 143,066 A and 9,365 A:e cases and the 90-day predictor history. The approved final configurations use XGBoost depth 4 and 256 rounds and the frozen 64-unit LSTM for five epochs, both Ridge arms and the weighted median. The seven-slot ceiling governs a later approved execution decision. [Private training keys](../data/interim/stage_07_predictors_v1/development_training_keys.csv) · [Frozen scope and configuration pins](../data/interim/stage_07_predictors_v1/freeze.json)

Independent evaluation is spatial. For all flows and high flows, compare PARDIG-LR against Daymet within each nonlinear model family using equal-basin MAE. Keep the approved (E4−E3)−(E2−E1) interaction, quality masks, stricter spatial sensitivity, event definitions and Q95. Use 2,000 paired group/calendar replicates with 30-day blocks and the fixed 60-day sensitivity. Keep the minima of ten groups, eight supported blocks and 1,900 valid draws. Retain pointwise intervals. Compute thresholds only after prediction lock and replay under the protected scoring authorization. [Accepted independent scoring proposal](stage_07_gate_c_proposal.md#independent-scoring-and-hypotheses)

## Execution status

The Colab run passed 13 synthetic archive policy checks and seven live Linux isolation checks. All 47 rainfall transfers completed with 246,513,818 bytes charged and observed. The Mac verified the ledger, every received object's SHA-256 and the 25 reused rainfall and time objects. The acquisition runtime reported two CPUs, 12.28 GB of available RAM, 109.31 GB of free Drive space and 115.07 GB of free temporary space. It had no visible GPU. These are observations from the predictor acquisition, and final model runtime verification requires a separate preflight. [Transfer ledger](../data/interim/stage_07_predictors_v1/rainfall_acquisition_ledger.json) · [Isolation receipt](../data/interim/stage_07_predictors_v1/access_preflight.json) · [Acquisition environment](../data/interim/stage_07_predictors_v1/acquisition_environment.json)

The predictor run opened the 25 approved Daymet members and decoded the 61 local rainfall tiles in 94.86 seconds. It used 560,928 quarter-hour right endpoints on the common calendar. Each of the 146,075 basin-weather days passed full weighted-area support and 96-endpoint checks. The output contains matched Daymet and PARDIG-LR 28-feature matrices and indexes the same 90-day calendar in the approved 90 × 5 sequence views. The Mac verified all 15 artifacts, every eligible predictor key and 150 tabular row replays. The predictor run used zero new external bytes, opened zero protected discharge members and ran zero fits, inference jobs or outcome statistics. Five local predictor tests passed. [Predictor bundle receipt](../data/interim/stage_07_predictors_v1/predictor_bundle/report.json) · [Independent verification](../data/interim/stage_07_predictors_v1/predictor_bundle_verification.json) · [Predictor tests](../tests/test_stage_07_protected_predictors.py)

## Private evidence for Gate C

| Deliverable | Evidence |
| --- | --- |
| Approved cohort and frozen training configuration | [Freeze](../data/interim/stage_07_predictors_v1/freeze.json) · [Training keys](../data/interim/stage_07_predictors_v1/development_training_keys.csv) |
| Proposed primary, hold, geometric and area flags, and stricter spatial subset | [Population proposal](../data/interim/stage_07_predictors_v1/predictor_bundle/population_proposal.json) · [Spatial disposition](../data/interim/stage_07_predictors_v1/predictor_bundle/spatial_disposition.json) |
| Exact acquisition, verified environment and isolation | [Acquisition ledger](../data/interim/stage_07_predictors_v1/rainfall_acquisition_ledger.json) · [Access preflight](../data/interim/stage_07_predictors_v1/access_preflight.json) · [Daymet extraction receipt](../data/interim/stage_07_predictors_v1/verified_daymet/receipt.json) |
| Predictor bundle, per-day support and eligible case keys | [Bundle receipt and checksums](../data/interim/stage_07_predictors_v1/predictor_bundle/report.json) · [Weather support](../data/interim/stage_07_predictors_v1/predictor_bundle/daily_weather_support.csv) · [Primary keys](../data/interim/stage_07_predictors_v1/predictor_bundle/primary_proposal/eligible_keys.csv) · [Held keys](../data/interim/stage_07_predictors_v1/predictor_bundle/held/eligible_keys.csv) |
| Sealed outcome routing proposal | [Proposed member allowlist](../data/interim/stage_07_predictors_v1/predictor_bundle/protected_outcome_allowlist_proposal.json) |
| Final proposed scoring | [Approved statistical protocol](stage_07_gate_c_proposal.md#independent-scoring-and-hypotheses) · [Updated risk register](stage_07_scientific_risk_register.md) |

## Master Chat decision requested

Approve the 24-catchment primary membership, the 15-catchment stricter subset and the retained hold, then record the Gate C freeze if accepted. Consider authorizing the seven final development-only computations separately after their runtime preflight. Keep protected inference and protected outcome work behind their respective approvals. The private proposed outcome allowlist contains the 24 primary member entries, with one exact entry per proposed catchment. Historical time support remains unresolved and all dates retain the retrospective calendar-label convention.
