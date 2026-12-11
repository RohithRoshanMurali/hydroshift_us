# HydroShift-US

**Evaluating AI-Derived Precipitation for Retrospective Streamflow Prediction Across Unseen Catchments: Evidence from CAMELS-US**

HydroShift-US tests how replacing Daymet precipitation with PARDIG-LR changes daily streamflow error in catchments withheld from development. Within each model family, both arms use the same dates, discharge targets, four common weather fields and two terrain attributes. Weather labels d−90 through d−1 predict the observed discharge depth on calendar label d.

## Independent spatial results

The 24 independent catchments belong to 24 withheld connectivity groups. The shared A/A:e scoring mask retained 135,388 of 138,096 locked basin-days. These include 6,709 high-flow days above the frozen basin-specific observed Q95 and 1,798 complete events.

| Configuration | All-flow MAE (mm/day) | High-flow MAE (mm/day) |
| --- | ---: | ---: |
| Regional median | 1.860 | 11.994 |
| Daymet Ridge | 1.492 | 7.525 |
| PARDIG-LR Ridge | 1.801 | 7.914 |
| Daymet XGBoost | 1.094 | 6.494 |
| PARDIG-LR XGBoost | 1.342 | 7.096 |
| Daymet LSTM | 0.989 | 6.642 |
| PARDIG-LR LSTM | 1.159 | 6.807 |

| Primary comparison | PARDIG-LR minus Daymet MAE (mm/day) | 95% pointwise interval |
| --- | ---: | ---: |
| XGBoost, all flow | +0.248 | [0.097, 0.450] |
| LSTM, all flow | +0.170 | [0.073, 0.281] |
| XGBoost, high flow | +0.602 | [−0.306, 1.815] |
| LSTM, high flow | +0.165 | [−0.438, 0.955] |

Daymet yielded lower all-flow MAE in both primary nonlinear comparisons. High-flow direction remains unresolved. Both findings persisted with 60-day blocks, A-only discharge and the fixed stricter 15-catchment subset. Within-source all-flow differences favored the LSTM configurations. Both source-by-configuration interaction intervals span zero. High-flow PBIAS shows underprediction in 17–19 basins for each nonlinear configuration. [Verified independent evidence](docs/stage_07_closure_handoff.md)

## Study design and scope

- **Data.** CAMELS-US v1.2 provides basin-mean Daymet and daily USGS discharge. v2.0 provides elevation and slope. A frozen 0.1° PARDIG-LR grid and native basin intersections supply the alternative daily rainfall depth. [CAMELS-US data](https://doi.org/10.5065/D6MW2F4D) · [CAMELS attributes](https://doi.org/10.5065/D6G73C3Q) · [PARDIG-LR documentation](https://developers.google.com/weathernext/guides/pardig)
- **Development and independent evaluation.** The model development population has 27 primary catchments. The independent spatial scoring population contains 24 selected catchments, including the fixed stricter 15. One protected catchment was held for unresolved outlet and drainage-area support. Temporal and combined evaluation used development observations. [Gate C freeze](docs/stage_07_final_development_training.md) · [Protected predictor readiness](docs/stage_07_predictor_readiness.md)
- **Timing and transfer.** Historical Daymet and USGS observation windows and PARDIG-LR per-frame reconstruction dependencies remain unresolved. The study uses a retrospective calendar-label lead. Issue-time eligibility, operational capability, equivalence and precipitation measurement rankings remain unestablished. The estimates apply to the selected cohorts. [Timing audit](docs/stage_02_timing_audit.md) · [Scientific risks](docs/stage_07_scientific_risk_register.md)
- **Reproducibility.** Development LSTMs used CUDA. Final training and protected inference used CPU in different PyTorch builds. Exact cross-runtime comparison failed for two development fixtures. The approved bounded check applied to those fixtures, and the complete protected prediction replay matched byte-for-byte within the approved runtime. [Numerical amendment](docs/stage_07_bounded_cpu_compatibility_amendment.md) · [Prediction lock](docs/stage_07_prediction_lock_handoff.md)

## Repository and verification

| Path | Role |
| --- | --- |
| `configs/`, `data/splits/` | Frozen settings, folds and feature inventories |
| `src/`, `notebooks/`, `tests/` | Scientific modules, orchestration and checks |
| `docs/`, `ARTIFACTS.md`, `DECISIONS.md` | Protocols, amended decisions and provenance |
| `outputs/tables/`, `outputs/figures/` | Recorded development summaries and diagnostics |
| `data/interim/`, `models/`, `outputs/predictions/` | Private evidence, data and model payloads |
| `outputs/stage_08_publication_v1/` | Internal manuscript, six main figures, tables and audit package |

In the existing workspace with saved evidence mounted, run `python3 notebooks/stage_07_independent_evaluation.py --verify-lock-only` to check the lock. Run `python3.12 notebooks/stage_08_publication_displays.py` with the recorded reporting environment to regenerate figures and tables from verified artifacts. These checks read archived evidence. The package documents the limits of clean-environment and cross-runtime reproduction.

[Reproducibility guide](outputs/stage_08_publication_v1/reproducibility_guide.md) · [Licensing and release audit](outputs/stage_08_publication_v1/licensing_and_release_audit.md) · [Artifact registry](ARTIFACTS.md)

## Status

Stages 07 and 08 are CLOSED CONDITIONAL. HydroShift-US is INTERNAL RESEARCH COMPLETE. Gates A, B, C and D are CONDITIONAL PASS. The accepted internal package is frozen by checksum. Public release requires separate approval. [Project state](PROJECT_STATE.md) · [Final archive inventory](outputs/stage_08_publication_v1/final_archive/final_archive_inventory.json)
