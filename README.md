
# HydroShift-US

### Evaluating AI-Derived Precipitation for Retrospective Streamflow Prediction, High-Flow Reliability, and Spatial Generalization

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
| Primary modelling candidate catchments | 27 |
| Candidate prediction pairs | 154,834 |
| Meteorological coverage | 100% |
| PARDIG-LR temporal resolution | 15 minutes |
| PARDIG-LR spatial resolution | Approximately 0.1° |
| Verified rainfall tiles | 82 |
| Static predictors | 2 |

Three catchments remain on provisional primary-modelling hold because of unresolved spatial-support discrepancies. All original records are preserved.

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

The population is designed to investigate diverse hydrological responses. It is not intended to represent the statistical distribution of every US catchment.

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
    J --> K[Spatial and Temporal Validation]
    K --> L[Daymet Experiments]
    K --> M[PARDIG-LR Experiments]
    L --> N[XGBoost and LSTM]
    M --> N
    N --> O[Streamflow Evaluation]
    O --> P[High-Flow Reliability]
    O --> Q[Spatial Generalization]
    O --> R[Scientific Interpretation]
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

The models estimate observed discharge depth in mm/day on study-day label `t+1`, using meteorological information labelled through day `t`.

This is a retrospective prediction design. The nominal one-day lead does not establish a verified operational forecast horizon.

## Planned machine learning experiments

| Experiment | Model | Precipitation source |
|---|---|---|
| E1 | Regional XGBoost | Daymet |
| E2 | Regional XGBoost | PARDIG-LR |
| E3 | Regional PyTorch LSTM | Daymet |
| E4 | Regional PyTorch LSTM | PARDIG-LR |

Two additional development baselines will be evaluated:

- Training-derived regional reference.
- Ridge regression with meteorological history features.

Each paired precipitation-source comparison will use identical evaluation cases, streamflow targets, shared weather variables, static predictors and data splits.

All fitted preprocessing will be restricted to the corresponding training partition.

## Evaluation strategy

The project investigates two forms of generalization.

### Spatial generalization

Entire catchment groups will be withheld from training to evaluate prediction performance in unseen watersheds.

Nested and materially overlapping catchments will be grouped to reduce spatial information leakage.

### Temporal generalization

Chronological validation will evaluate prediction performance across different historical periods while respecting target-date boundaries and available weather histories.

### Performance metrics

| Metric | Purpose |
|---|---|
| MAE | Primary prediction error metric |
| RMSE | Sensitivity to larger prediction errors |
| NSE | Hydrological predictive efficiency |
| KGE | Agreement in correlation, variability and bias |
| PBIAS | Systematic overprediction or underprediction |

High-flow evaluation will additionally investigate event-specific prediction errors, peak magnitude and timing.

Final scoring rules and evaluation configurations will be established before accessing protected test outcomes.

## Current results

As of December 8, 2026, the data engineering phase has been conditionally completed.

### Verified data engineering achievements

- Processed 16 years of meteorological and discharge records.
- Constructed 175,320 unique daily basin records.
- Identified 172,289 source-eligible next-day prediction pairs.
- Achieved complete meteorological coverage across all 30 development catchments.
- Verified temporal integration, spatial aggregation and calendar alignment.
- Verified 395 processing checkpoints.
- Reconciled 31,050 records against previously accepted reference datasets.
- Integrated elevation and slope without modifying original daily records.
- Passed all 93 repository tests.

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

These findings demonstrate the importance of temporal aggregation conventions. Their effect on streamflow prediction performance remains to be evaluated.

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

**No final machine learning performance results are available yet.**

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

The study evaluates retrospective prediction and does not currently claim operational forecasting capability.

## Project development status

| Stage | Description | Status |
|---|---|---|
| 00 | Workspace initialization | Completed |
| 01 | Scientific protocol | Closed conditional |
| 02 | Data-access feasibility | Closed conditional |
| 02A | Scientific timing audit | Completed |
| 03 | Data engineering and quality assurance | Closed conditional |
| 04 | Exploratory data analysis and predictive feasibility | In progress |
| 05 | XGBoost experiments | Pending |
| 06 | LSTM experiments | Pending |
| 07 | Scientific evaluation and interpretation | Pending |
| 08 | Research reporting and publication | Pending |

### Scientific review gates

| Gate | Purpose | Status |
|---|---|---|
| A | Scientific and data feasibility | Conditional pass |
| B | Predictive feasibility | Pending |
| C | Final experiment and evaluation protocol freeze | Pending |
| D | Final scientific evidence review | Pending |

The current focus is development-only exploratory analysis, hydrological process understanding, predictor adequacy and validation design.

## Reproducibility and agentic AI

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

## Project status

Active independent research.

Data engineering is conditionally complete. Exploratory analysis and development predictive feasibility are the next research milestones.
