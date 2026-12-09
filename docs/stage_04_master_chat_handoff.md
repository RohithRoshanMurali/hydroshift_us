# HydroShift-US | Master Chat handoff for Tasks 04.1–04.5

9 December 2026. The authorized Stage 04 development diagnostics, predictor review, validation proposal and scoring support audit are complete. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. Stage 04 remains open for Master Chat review. This is a retrospective comparison by published date label, t to t+1. The historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved.

## Verified evidence and population

The Mac reverified nine input checksums, the four Colab receipts and all 17 diagnostic tables. All 110 local tests passed. The scope receipts record zero model fits, formal splits, external downloads and protected outcome files opened. The 624-group baseline and 443-group protected candidate pool are preserved. Use the [pinned input manifest](../configs/stage_04_inputs_v1.json) for dataset and metadata identities.

| Scope | Gauges | Source-eligible basin-day pairs | Eligible pairs with 90 weather days |
| --- | ---: | ---: | ---: |
| All development records, 1999–2014 | 30 | 172,289 | 169,619 |
| Population A, primary development | 27 | 154,834 | 152,431 |
| Population B, spatial-support sensitivity | 21 | 121,785 | 119,916 |

Retain all 175,320 basin-days. Population A keeps the holds for `05057200`, `10166430` and `14137000`. Population B also excludes the six additional drainage-area flags. Its semi-arid representation is one gauge. Gauge `06154410` remains in A where discharge is available, with zero eligible targets in the 2010–2012 and 2013–2014 validation windows. Preserve the 163 invalid-geometry and 18 held-valid cases on hold.

## Data and process findings

- Across all development gauge-days, mean precipitation was 3.56 mm/day (Daymet) and 2.00 mm/day (PARDIG-LR). The mean signed difference was −1.56 mm/day and the mean absolute difference was 2.68 mm/day. PARDIG-LR had a lower mean at 26 of 30 gauges. The EDA retained 9,432 recorded zero-flow days and distinguished 3,001 missing next-day targets from valid zeros. [EDA and source support](stage_04_development_workflow.md#task-041-verified-results)
- Task 04.2 retained 171,419 matched targets with 30 days of weather. In A, 2,615 of 7,589 descriptive high-flow days had less than 1 mm of issue-day rain in both arms. Longer accumulation windows showed higher median within-gauge rank associations than issue-day rain. The typical paired source difference varied by catchment and season. These are associations under the same accepted date conventions. [Hydrological diagnostics](stage_04_development_workflow.md#task-042-verified-results)
- Archived Daymet SWE was zero on both diagnostic labels throughout the matched series. It supplies no evidence about actual snow storage or snowmelt. The original Colab diagnostic stopped on a source-reproduced inverted temperature record. The retry flagged 11 days at three gauges. All flagged dates remain in the shared rainfall and streamflow analysis. The temperature summaries use valid-order days. Preserve the audit trail and assess any future order-dependent features under a shared rule. [Temperature and SWE evidence](../outputs/tables/stage_04_hydrology_v1/report.json)
- Keep the selected precipitation series, minimum and maximum temperature, radiation, vapour pressure, elevation and slope. Direct information about soil or groundwater storage, evapotranspiration, snowmelt and routing remains limited to proxies in these inputs. Retain 90 consecutive weather days as the provisional common starting history. Use daily values and trailing summaries for XGBoost, and chronological daily vectors for LSTM. Keep 30, 180 and 365 days as matched development alternatives for later review. [Process-to-predictor matrix](stage_04_predictor_adequacy.md)

## Validation and scoring proposal

Four spatial folds keep whole connectivity groups together. The same group assignments serve A and B. Chronological candidate windows are 2007–2009, 2010–2012 and 2013–2014, with expanding earlier training windows. The combined check crosses the spatial folds and time windows. All group and date isolation checks passed. Sample support for the 90-day mask was 34,331–40,068 per spatial fold and 17,971–29,500 per temporal fold for A. For B it was 28,528–34,160 per spatial fold and 14,412–23,016 per temporal fold. The proposed assignments remain design diagnostics. [Validation coverage](stage_04_development_workflow.md#task-044-verified-results)

Use MAE in mm/day on matched cases as the primary metric. Pair by basin and fold and report PARDIG-LR minus Daymet MAE with equal basin weight. Retain NSE, 2009 KGE, RMSE and PBIAS, with positive PBIAS meaning overprediction. Require the same weather history, target dates and scoring conditions in every arm. Fit the reference, preprocessing and models within training. The proposal includes undefined-score rules, peak-error matching and a paired bootstrap of connectivity groups and synchronous 30-day calendar blocks. [Full scoring proposal](stage_04_scoring_protocol.md)

Define a high-flow date by strict exceedance of the observed type 7 Q95 among matched validation dates in each basin-fold. Apply a minimum of 365 reference dates, 20 exceedance dates and five complete events. Keep thresholds for scoring only. The A-only sensitivity uses the same thresholds and primary event windows and restricts complete peak windows to all-A days.

| Validation design | A primary | A-only in A | B primary | A-only in B |
| --- | ---: | ---: | ---: | ---: |
| Spatial | 27/27 | 27/27 | 21/21 | 21/21 |
| Temporal | 63/81 | 60/81 | 47/63 | 46/63 |
| Combined | 63/81 | 60/81 | 47/63 | 46/63 |

The temporal and combined designs score the same development basin-windows with different proposed training roles. In A, 15 of 18 unsupported temporal basin-folds fall below the event minimum, two lack the reference minimum and one falls below the day minimum. The latest window has the lowest support, 18/27 in A and 13/21 in B. Part of 2014 overlaps the documented LR training vintage that begins in March 2014. Keep basin-fold omissions and their reasons visible, and give priority to the spatial high-flow estimate for the primary conclusion. [Scoring support report](../outputs/tables/stage_04_scoring_proposal_v1/report.json)

## Reproducible receipts

| Task | Report | SHA-256 |
| --- | --- | --- |
| 04.1 | [EDA receipt](../outputs/tables/stage_04_eda_v1/report.json) | `38daba8bc44b7b3ef17933879037de72d467708b650cf3150ed634ad59d61f0a` |
| 04.2 | [Hydrological diagnostics receipt](../outputs/tables/stage_04_hydrology_v1/report.json) | `b6ca1e133c57e87976a0aa57bdde196849f289204e8825541b4c876f5a7e3df1` |
| 04.4 | [Validation support receipt](../outputs/tables/stage_04_validation_proposal_v1/report.json) | `d5899e312446d2ca523451de65db900df5dcb8ae32bedbe9f9b74c392381951a` |
| 04.5 | [Scoring support receipt](../outputs/tables/stage_04_scoring_proposal_v1/report.json) | `3cbd65b0db93c50008d59368747aa4d21cddfffb8e9fecd0509e7d48568fb9e4` |

The checks use deterministic Python to verify inputs, labels, group isolation, common scoring support and event counts. A research agent could read the receipts and scientific risk register, flag thin high-flow windows or suspect inputs and propose the next check. The Master Chat retains decisions on scope, eligibility and gates. [Scientific risk register](../configs/stage_03_scientific_risks.json)

## Decision requested

Review the evidence and approve or revise the provisional validation and scoring choices. If acceptable, authorize Task 04.6 only for development baselines: a training-only regional reference and Ridge regression on the shared eligible cases. Fit all transformations within each train fold, preserve the weather-source pairing and continue protecting independent outcomes. Tasks 04.7 and 04.8, formal evaluation splits and any Gate B advancement await their own decisions.
