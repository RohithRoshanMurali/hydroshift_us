# HydroShift-US

### Evaluating AI-Derived Precipitation for Retrospective Streamflow Prediction, High-Flow Reliability, and Spatial Generalization

The independent spatial evaluation scored 135,388 basin-days across 24 previously unseen catchments. Daymet yielded lower all-flow error with both XGBoost and LSTM. The high-flow comparisons remain inconclusive. A conditional Gate D pass is recommended and awaits Master Chat review. [Stage 07 closure handoff](docs/stage_07_closure_handoff.md)

## About the project

Does changing the source of rainfall estimates improve our ability to predict river streamflow, especially during high-flow events and in catchments a model has never seen before?

HydroShift-US is an independent computational hydrology research project investigating whether AI-derived precipitation provides useful information for machine learning-based streamflow prediction.

The study compares two precipitation products:

- **Daymet:** Conventional gridded meteorological estimates.
- **PARDIG-LR:** AI-derived historical precipitation estimates from Google DeepMind.

Both precipitation sources are evaluated against observed streamflow from the CAMELS-US dataset.

The project brings together hydrology, geospatial analysis, machine learning, deep learning and reproducible scientific computing.

## Research objectives

1. Compare Daymet and PARDIG-LR as precipitation inputs for streamflow prediction.
2. Evaluate predictive reliability during high-flow events.
3. Investigate model generalization across previously unseen catchments.
4. Assess the influence of rainfall aggregation, antecedent weather and catchment characteristics.
5. Develop a reproducible environmental machine learning workflow with automated scientific validation.

## Dataset

The development dataset covers 30 catchments across five hydroclimatic regimes in the United States.

| Parameter | Details |
|---|---|
| Study period | 1999–2014 |
| Development catchments | 30 |
| Hydroclimatic regimes | 5 |
| Daily basin records | 175,320 |
| Source-eligible prediction pairs | 172,289 |
| Primary modelling population (A) | 27 catchments |
| Spatial-support sensitivity population (B) | 21 catchments |
| Population A candidate prediction pairs | 154,834 |
| Meteorological coverage | 100% |
| PARDIG-LR temporal resolution | 15 minutes |
| PARDIG-LR spatial resolution | Approximately 0.1° |
| Verified rainfall tiles | 82 |
| Static predictors | 2 |

Three catchments remain on provisional primary-modelling hold because of unresolved spatial-support discrepancies. All original records are preserved.

The independent spatial evaluation covers 24 catchments in 24 connectivity groups across the same five hydroclimatic regimes. Its primary observation mask retained 135,388 of 138,096 locked basin-days from 1 April 1999 through 31 December 2014. A fixed 15-catchment subset tests sensitivity to stricter spatial-support requirements. [Independent cohort and coverage](docs/stage_07_closure_handoff.md#execution-and-coverage)

### Data sources

| Dataset | Purpose |
|---|---|
| [CAMELS-US](https://doi.org/10.5065/D6MW2F4D) | Observed streamflow, meteorological forcing and catchment geometry |
| Daymet | Reference precipitation and shared meteorological variables |
| PARDIG-LR | AI-derived precipitation |
| [CAMELS-US Attributes](https://doi.org/10.5065/D6G73C3Q) | Physical catchment characteristics |

### Hydroclimatic representation

The development population includes catchments representing:

- Wet maritime environments.
- Snow-dominated mountain environments.
- Semi-arid environments.
- Humid lowland environments.
- Continental and mixed-season environments.

The development cohort spans these regimes to study different hydrological responses. Representation varies by regime.

## Methodology

```mermaid
flowchart TD
    A[CAMELS-US] --> B[Observed Streamflow]
    A --> C[Daymet Meteorology]
    A --> D[Catchment Characteristics]
    E[PARDIG-LR Precipitation] --> F[Temporal Integration]
    F --> G[Spatial Aggregation]
    C --> H[Daily Data Alignment]
    G --> H
    B --> H
    D --> H
    H --> I[Scientific Quality Control]
    I --> J[Development Dataset]
    J --> K[Matched Development Folds]
    K --> L[Paired Ridge models]
    K --> M[Paired XGBoost models]
    K --> N[Training-only regional median]
    K --> P[Paired regional LSTMs]
    L --> O[All-Flow and High-Flow Evaluation]
    M --> O
    N --> O
    P --> O
    O --> R[Paired uncertainty and failure diagnostics]
    J --> S[Final training on development catchments]
    S --> T[Lock predictions for unseen catchments]
    T --> U[Independent spatial scoring]
    V[Authorized streamflow observations] --> U
```

### Input variables

The primary experiments use a conservative set of meteorological and physical catchment predictors.

| Predictor | Type |
|---|---|
| Precipitation | Dynamic |
| Minimum temperature | Dynamic |
| Maximum temperature | Dynamic |
| Solar radiation | Dynamic |
| Vapour pressure | Dynamic |
| Basin-mean elevation | Static |
| Basin-mean slope | Static |

Only the precipitation input changes between the Daymet and PARDIG-LR experiments within each model family.

Observed discharge history, discharge-derived catchment signatures, calibrated potential evapotranspiration and dependent aridity estimates are excluded from the model inputs.

Released long-term Daymet climate summaries are withheld from the primary feature set because of temporal provenance and precipitation-source fairness concerns.

### Prediction target

The models estimate observed discharge depth in mm/day on study-day label `t+1`, using 90 consecutive daily weather labels through day `t`. The reference PARDIG-LR input uses UTC right-endpoint accumulation. Training and primary scoring use discharge flags A and A:e. A-only scoring provides a sensitivity check.

The one-day lead refers to retrospective calendar labels. The actual observation windows and latest contributing observations remain unresolved.

## Machine learning experiments

| Experiment | Model | Precipitation source | Status |
|---|---|---|---|
| E1 | Regional XGBoost | Daymet | Independently evaluated |
| E2 | Regional XGBoost | PARDIG-LR | Independently evaluated |
| E3 | Regional PyTorch LSTM | Daymet | Independently evaluated |
| E4 | Regional PyTorch LSTM | PARDIG-LR | Independently evaluated |

The baselines are a basin-balanced regional median computed from training targets and two Ridge regressions. Ridge and XGBoost use the same 28 weather and terrain features. The single-layer regional LSTM uses the full 90-day sequence of five weather variables and two terrain attributes. It has 20,569 trainable parameters. The feature representations differ by model family, so the scores compare complete model configurations. [Baseline protocol](docs/stage_04_baseline_protocol.md) · [XGBoost protocol](docs/stage_05_xgboost_protocol.md) · [LSTM protocol](docs/stage_06_lstm_protocol.md)

The two precipitation arms share evaluation cases, streamflow targets, non-precipitation inputs and folds. Within each outer fold, two inner partitions select a shared tree depth and boosting-round count for XGBoost or a shared epoch count for LSTM. Fitted preprocessing uses only the corresponding training partition.

## Evaluation strategy

The development evaluation uses 19 frozen folds across three designs.

### Spatial generalization

Four folds hold out whole connectivity groups to assess prediction in unseen watersheds. Nested and materially overlapping catchments stay together.

### Temporal generalization

Three expanding-window folds train on earlier target dates and evaluate on later periods.

### Combined spatial and temporal generalization

Twelve folds pair the group and chronological holdouts to assess transfer to unseen catchments in later periods. Temporal and combined validation share observed evaluation cases with different training roles.

### Independent spatial evaluation

The final models and baselines used only the 27 development catchments for training. Predictions for the 24 independent catchments were locked and replayed exactly before the approved streamflow observations were accessed. The evaluation compares spatial transfer within the historical study period. [Independent evaluation protocol](docs/stage_07_independent_evaluation_protocol.md)

### Performance metrics

| Metric | Purpose |
|---|---|
| MAE | Primary error metric in mm/day, with equal weight per basin |
| RMSE | Sensitivity to larger prediction errors |
| NSE | Hydrological predictive efficiency |
| KGE | Agreement in correlation, variability and bias |
| PBIAS | Systematic overprediction or underprediction |

High-flow scoring uses observed discharge strictly above the 95th percentile for each basin's evaluation period. Peak magnitude and timing use matched complete event windows. Paired uncertainty uses connectivity groups and calendar blocks. [Development scoring protocol](docs/stage_04_scoring_protocol.md) · [Independent scoring protocol](docs/stage_07_independent_evaluation_protocol.md)

## Current results

### Independent spatial results

The primary evaluation includes 135,388 matched basin-days, of which 6,709 were high-flow days. It identified 1,798 complete high-flow events. Daymet LSTM had the lowest all-flow MAE at **0.989 mm/day**. Daymet XGBoost had the lowest high-flow MAE point estimate at **6.494 mm/day**. [Stage 07 results](docs/stage_07_closure_handoff.md#primary-results)

| Configuration | All-flow MAE (mm/day) | High-flow MAE (mm/day) |
|---|---:|---:|
| Regional median | 1.860 | 11.994 |
| Daymet Ridge | 1.492 | 7.525 |
| PARDIG-LR Ridge | 1.801 | 7.914 |
| Daymet XGBoost | 1.094 | 6.494 |
| PARDIG-LR XGBoost | 1.342 | 7.096 |
| Daymet LSTM | 0.989 | 6.642 |
| PARDIG-LR LSTM | 1.159 | 6.807 |

The primary contrasts subtract Daymet MAE from PARDIG-LR MAE within each model configuration. Positive values favor Daymet. The 95% pointwise intervals use 2,000 paired resamples of connectivity groups and 30-day calendar blocks.

| Flow subset | Model | Equal-basin MAE difference (mm/day) | 95% pointwise interval |
|---|---|---:|---|
| All flows | XGBoost | +0.248 | [0.097, 0.450] |
| All flows | LSTM | +0.170 | [0.073, 0.281] |
| High flows | XGBoost | +0.602 | [−0.306, 1.815] |
| High flows | LSTM | +0.165 | [−0.438, 0.955] |

Both all-flow intervals favor Daymet. Both high-flow intervals include zero. The A-only discharge mask, the stricter 15-catchment subset and 60-day blocks preserved these conclusions. Each nonlinear configuration underpredicted high flows on average in 17–19 of the 24 catchments. [Primary and secondary evidence](docs/stage_07_closure_handoff.md)

### Ridge, XGBoost and LSTM on matched development cases

Both XGBoost arms reduced all-flow mean absolute error (MAE) against their matching Ridge models in all three validation designs. The paired 95% intervals support those improvements at both 30-day and 60-day block lengths. The table shows equal-basin MAE in mm/day for the primary development population and discharge quality mask. [Stage 05 scoring evidence](docs/stage_05_xgboost_scoring_evidence.md) · [Stage 06 results](docs/stage_06_closure_handoff.md)

| Validation design | Flow subset | Scored basin-days | Regional median | Daymet Ridge | PARDIG-LR Ridge | Daymet XGBoost | PARDIG-LR XGBoost | Daymet LSTM | PARDIG-LR LSTM |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Spatial | All flows | 152,431 | 2.042 | 1.696 | 1.964 | 1.289 | 1.392 | 1.187 | 1.349 |
| Spatial | High flows | 7,560 | 12.590 | 8.469 | 9.298 | 7.722 | 8.130 | 7.292 | 7.877 |
| Temporal | All flows | 75,967 | 2.052 | 1.678 | 1.912 | 1.000 | 1.097 | 1.015 | 1.113 |
| Temporal | High flows | 3,046 | 12.586 | 8.280 | 9.162 | 6.190 | 6.350 | 6.299 | 6.515 |
| Combined | All flows | 75,967 | 2.060 | 1.769 | 2.097 | 1.427 | 1.542 | 1.321 | 1.486 |
| Combined | High flows | 3,046 | 12.593 | 8.600 | 9.489 | 7.870 | 8.172 | 7.424 | 8.040 |

Both LSTM arms had lower spatial and combined MAE point estimates and higher temporal MAE estimates than their matching XGBoost arms. The paired MAE intervals include zero at both block lengths for all of those configuration contrasts. In combined validation, both LSTMs had lower daily high-flow MAE and greater peak timing errors. [Stage 06 paired intervals](outputs/tables/stage_06_lstm_v1/consolidated/paired_uncertainty.csv) · [Event scores](outputs/tables/stage_06_lstm_v1/consolidated/peak_event_scores.csv)

Daymet LSTM had lower all-flow MAE than PARDIG-LR LSTM in all three designs, with paired intervals excluding zero at both block lengths. The spatial high-flow gap was 0.585 mm/day for LSTM and 0.408 mm/day for XGBoost. Both block-length intervals excluded zero for the LSTM gap and included zero for the XGBoost gap. The Stage 05 and 06 intervals estimate the source gap within each configuration. [Stage 05 source contrasts](outputs/tables/stage_05_xgboost_scores_v1/paired_uncertainty.csv) · [Stage 06 source contrasts](docs/stage_06_closure_handoff.md#precipitation-source-contrast)

All four configurations still underestimated spatial event peaks on average. In the fixed wet-maritime example below, the observed peak was 40.69 mm/day. XGBoost predicted peaks of 27.91 and 25.25 mm/day, and LSTM predicted 17.47 and 14.19 mm/day for Daymet and PARDIG-LR, respectively. [Matched event data](outputs/tables/stage_06_lstm_v1/diagnostics/matched_hydrographs.csv) · [Failure diagnostics](docs/stage_06_closure_handoff.md#prespecified-failure-analysis)

![Observed streamflow and four model predictions around five fixed high-flow events, one per hydroclimatic regime](outputs/figures/stage_06_lstm_v1/diagnostics/spatial_event_hydrographs.png)

[Spatial observed-versus-predicted comparison](outputs/figures/stage_06_lstm_v1/diagnostics/spatial_observed_vs_predicted.png) · [Spatial residuals](outputs/figures/stage_06_lstm_v1/diagnostics/spatial_residuals.png) · [Stage 05 diagnostics](docs/stage_05_xgboost_scoring_evidence.md#prespecified-failure-diagnostics) · [Stage 04 baseline results](docs/stage_04_6_baseline_handoff.md)

### Sensitivity experiments

Six controlled analyses examined precipitation accumulation and day boundaries, weather history length, terrain, spatial support, discharge quality and product era. Daymet retained lower spatial Ridge MAE in the primary point comparisons. The evidence supports carrying forward the 90-day history, UTC right-endpoint accumulation and both terrain features. High-flow support around the March 2014 product-vintage marker was too thin for a strong era-specific conclusion. [Sensitivity results and uncertainty](docs/stage_04_7_sensitivity_evidence.md) · [Scientific risk register](docs/stage_04_7_scientific_risk_register_v2.md)

### Verified data engineering achievements

- Processed 16 years of meteorological and discharge records.
- Constructed 175,320 unique daily basin records.
- Identified 172,289 source-eligible next-day prediction pairs.
- Achieved complete meteorological coverage across all 30 development catchments.
- Verified temporal integration, spatial aggregation and calendar alignment.
- Verified 395 processing checkpoints.
- Reconciled 31,050 records against previously accepted reference datasets.
- Integrated elevation and slope without modifying original daily records.
- The Stage 04 evidence audit verified 221 artifact hashes. The Stage 04 test suite passed all 146 tests. [Integrity manifest](outputs/tables/stage_04_8_integrity_v1.json)

### Missing discharge observations

Of the 175,290 theoretical within-period prediction pairs, 3,001 were excluded because observed target discharge was unavailable.

These source gaps are preserved rather than interpolated.

### Rainfall aggregation sensitivity

Three PARDIG-LR precipitation representations are retained:

- UTC right-endpoint integration.
- UTC trapezoidal integration.
- Fixed local-standard day aggregation.

In the initial five-catchment, 16-year dataset, changing the daily aggregation window affected approximately 35.83% of rainfall depths.

The largest absolute daily difference was 62.45 mm.

In the matched Stage 04 Ridge comparison, the spatial MAE intervals for both alternative conventions crossed zero against UTC right-endpoint. The accepted reference stays in place. [Aggregation sensitivity](docs/stage_04_7_sensitivity_evidence.md)

### Available weather histories

After applying the three provisional spatial-support holds:

| Continuous weather history | Candidate prediction pairs |
|---|---:|
| No additional history filter | 154,834 |
| 30 days | 154,051 |
| 90 days | 152,431 |
| 180 days | 150,001 |
| 365 days | 145,006 |

These counts precede validation-specific eligibility rules.

## Scientific limitations

HydroShift-US explicitly retains the following unresolved scientific issues:

- Historical observation windows of the meteorological and discharge products.
- PARDIG-LR reconstruction dependencies and potential future-information exposure.
- Spatial-support differences between selected catchment polygons and meteorological products.
- Uncertainty in discharge-depth normalization areas.
- Temporal provenance of static catchment attributes.
- Uneven discharge availability across catchments.
- Catchment representation limitations arising from geometry validation requirements.

Three development catchments remain on provisional primary-modelling hold.

The study evaluates retrospective prediction. Operational availability requires separate timing and provenance evidence. The independent results support spatial generalization within the historical study period. The weather and terrain predictors provide indirect information about snow, soil moisture, groundwater and routing. The models still show peak underestimation and uneven performance across catchments. [Scientific risk register](docs/stage_07_scientific_risk_register.md)

## Project development status

| Stage | Description | Status |
|---|---|---|
| 00 | Workspace initialization | Completed |
| 01 | Scientific protocol | Closed conditional |
| 02 | Data-access feasibility | Closed conditional |
| 02A | Scientific timing audit | Completed |
| 03 | Data engineering and quality assurance | Closed conditional |
| 04 | Exploratory data analysis and predictive feasibility | Closed conditional |
| 05 | XGBoost experiments | Closed conditional |
| 06 | LSTM experiments | Closed conditional |
| 07 | Independent spatial evaluation | Complete and verified, Gate D review pending |
| 08 | Research reporting and reproducibility audit | Awaiting authorization |

### Scientific review gates

| Gate | Purpose | Status |
|---|---|---|
| A | Scientific and data feasibility | Conditional pass |
| B | Predictive feasibility | Conditional pass |
| C | Final experiment and evaluation protocol freeze | Conditional pass |
| D | Final scientific evidence review | Pending, conditional pass recommended |

## Reproducibility and agentic AI

The Stage 05 audit verified 228 inner fits and 38 outer refits with zero failures or repeats. Both XGBoost arms used the same 313,146 held-out prediction keys. A fresh-process restart reused the S1 benchmark checkpoint without refitting, and all 162 local tests passed at the Stage 05 handoff. [Fit audit](outputs/tables/stage_05_xgboost_fit_audit_v1/report.json) · [S1 benchmark receipt](outputs/tables/stage_05_xgboost_v1/S1/report.json)

Stage 06 verified 114 fits, 1,604 checkpoints and exact prediction replay for all 19 folds on a pinned Tesla T4. The matched evaluation covered 304,365 observed basin-days across designs. All 168 Colab tests passed, including 27 tests skipped locally for missing dependencies. The local suite recorded 141 passes. [Stage 06 fit audit](outputs/tables/stage_06_lstm_v1/consolidated/fit_audit.json) · [Colab test receipt](outputs/tables/stage_06_lstm_v1/validation/colab_20261210T093729474469Z.json) · [Local test receipt](outputs/tables/stage_06_lstm_v1/validation/local_20261210T081854168000Z.json)

Stage 07 passed all 15 live preflight tests before accessing the approved outcomes. The independent run scored the locked predictions with zero new fits, predictions or external acquisitions. The local audit verified all 24 authorized discharge files, 48 access receipts, 33 evaluation artifacts and the unchanged read-only prediction lock. [Prediction lock handoff](docs/stage_07_prediction_lock_handoff.md) · [Independent evaluation verification](docs/stage_07_closure_handoff.md#execution-and-coverage)

HydroShift-US also serves as a practical exploration of AI-assisted environmental research workflows.

The project uses deterministic scientific tools for:

- Data acquisition and cache management.
- Transfer budgeting and integrity verification.
- Temporal and spatial data processing.
- Dataset validation.
- Checkpoint recovery.
- Provenance tracking.
- Scientific quality-control reporting.

AI-assisted planning supports task decomposition, diagnostic interpretation, failure recovery and research decisions.

Scientific calculations remain deterministic and independently verifiable. Human approval is required for major scientific decisions, additional data acquisition and protected evaluation access.

The project is developing towards a research-agent framework rather than claiming a fully autonomous scientific system.

## Technology stack

| Category | Tools |
|---|---|
| Programming | Python |
| Data processing | NumPy, pandas |
| Geospatial analysis | GeoPandas, Shapely, PyProj |
| Scientific data formats | Zarr, CSV, JSON |
| Machine learning | scikit-learn, XGBoost |
| Deep learning | PyTorch |
| Computing environment | Google Colab |
| Persistent storage | Google Drive |
| Version control | Git, GitHub |
| Validation | Automated tests, checksums and structured QC reports |

## Repository structure

```text
hydroshift_us/
├── agents/          # Research agent development
├── agent_state/     # Persistent agent workflow state
├── app/             # Future application components
├── configs/         # Project and scientific configurations
├── data/
│   ├── raw/         # Original source data
│   ├── interim/     # Processing artifacts and checkpoints
│   ├── processed/   # Verified datasets
│   ├── splits/      # Evaluation partition definitions
│   └── external/    # External reference data
├── docs/            # Scientific documentation
├── experiments/     # Experiment configurations and records
├── models/          # Model artifacts
├── notebooks/       # Interactive Colab workflows
├── outputs/
│   ├── figures/
│   ├── logs/
│   ├── metrics/
│   ├── predictions/
│   └── tables/
├── src/
│   ├── data/
│   ├── evaluation/
│   ├── features/
│   ├── models/
│   └── visualization/
├── tests/           # Automated scientific and technical checks
├── AGENTS.md
├── ARTIFACTS.md
├── DECISIONS.md
├── PROJECT_STATE.md
├── requirements.txt
└── README.md
```

## Project documentation

| Document | Description |
|---|---|
| [PROJECT_STATE.md](PROJECT_STATE.md) | Current verified progress and next task |
| [DECISIONS.md](DECISIONS.md) | Scientific and engineering decisions |
| [ARTIFACTS.md](ARTIFACTS.md) | Register of verified research artifacts |
| [AGENTS.md](AGENTS.md) | AI-assisted development and working protocol |
| [Stage 02 feasibility](docs/stage_02_feasibility.md) | Initial data feasibility |
| [Stage 02A timing audit](docs/stage_02_timing_audit.md) | Observation timing limitations |
| [Stage 03 daily alignment](docs/stage_03_daily_alignment.md) | Daily integration and alignment rules |
| [Stage 03 development dataset](docs/stage_03_development_1999_2014.md) | Full 30-catchment dataset construction |
| [Static predictor audit](docs/stage_03_static_predictor_audit.md) | Predictor eligibility and provenance |
| [Stage 04 baseline protocol](docs/stage_04_baseline_protocol.md) | Feature representation, split roles and matched scoring |
| [Stage 04 baseline results](docs/stage_04_6_baseline_handoff.md) | Development metrics, paired uncertainty and failure analysis |
| [Stage 04 sensitivity evidence](docs/stage_04_7_sensitivity_evidence.md) | Results from all six controlled sensitivity analyses |
| [Stage 04 feasibility assessment](docs/stage_04_8_predictive_feasibility.md) | Gate B recommendation and decision matrix |
| [Stage 05 XGBoost protocol](docs/stage_05_xgboost_protocol.md) | Authorized regional experiments, nested selection and controls |
| [Stage 05 scoring evidence](docs/stage_05_xgboost_scoring_evidence.md) | Matched scores, paired uncertainty and failure diagnostics |
| [Stage 05 closure handoff](docs/stage_05_closure_handoff.md) | Verified results and Stage 06 authorization request |
| [Stage 06 LSTM protocol](docs/stage_06_lstm_protocol.md) | Frozen inputs, model, training controls and scoring rules |
| [Stage 06 closure handoff](docs/stage_06_closure_handoff.md) | Matched development results, verified receipts and proposed Gate C review |
| [Stage 06 risk register](docs/stage_06_scientific_risk_register.md) | Open timing, geometry, support and transfer limits |
| [Stage 07 independent evaluation protocol](docs/stage_07_independent_evaluation_protocol.md) | Frozen scoring, protected outcome access and diagnostic rules |
| [Stage 07 closure handoff](docs/stage_07_closure_handoff.md) | Verified independent results, uncertainty and Gate D recommendation |
| [Stage 07 risk register](docs/stage_07_scientific_risk_register.md) | Scientific limits after independent scoring |

## Getting started

### Google Colab

The project uses Google Drive for persistent storage and Colab for scientific computation.

Run the following cell after starting or restarting a Colab session:

```python
from google.colab import drive

drive.mount("/content/drive")

%run /content/drive/MyDrive/My_Projects/Repositories/hydroshift_us/notebooks/colab_startup.py
```

The startup script loads the project configuration, reports available computational resources and verifies project read/write access.

Update the project path if your repository is stored in a different location.

Keep durable research artifacts in persistent storage. Temporary Colab runtime files may be removed when the session ends.

### Version control

The Mac serves as the designated Git writer.

Finish Colab modifications and allow Google Drive synchronization to complete before committing repository changes.

Raw datasets, credentials, private logs and large generated artifacts should not be committed.

Git initialization, commits, remote changes and publication follow the project's approval protocol.

## Research references

- Newman et al. (2015). Development of a large-sample watershed-scale hydrometeorological dataset for the contiguous USA. [Hydrology and Earth System Sciences](https://doi.org/10.5194/hess-19-209-2015).
- Addor et al. (2017). The CAMELS data set: catchment attributes and meteorology for large-sample studies. [Hydrology and Earth System Sciences](https://doi.org/10.5194/hess-21-5293-2017).
- [CAMELS-US time-series dataset](https://doi.org/10.5065/D6MW2F4D).
- [CAMELS-US catchment attributes](https://doi.org/10.5065/D6G73C3Q).
