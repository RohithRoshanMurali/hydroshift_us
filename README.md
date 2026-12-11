# HydroShift-US

**Does AI-reconstructed rainfall help predict how much water will flow through a river on the following day?**

A rainfall product estimates how much rain fell. HydroShift-US asks what happens when you use that estimate to predict **streamflow**, the amount of water passing a point in a river. I used historical records from the CAMELS-US dataset to compare two rainfall sources on catchments the models had never seen during training. A catchment is the area that drains to a river outlet.

**Daymet gave lower average error across all days** in both XGBoost and the regional LSTM. On high-flow days, the evidence was too uncertain to tell which rainfall source performed better.

![Daymet and PARDIG-LR each feed a matched XGBoost and regional LSTM model. The predictions are compared with observed river flow in the same 24 withheld catchments, for all days and high-flow days separately.](docs/assets/hydroshift-workflow.png)

## Why the rainfall comparison was hard

![The same river valley under two rainfall grids, with weather stations on the Daymet side and a satellite on the PARDIG-LR side.](docs/assets/hydroshift-us-precipitation.jpg)

*Conceptual illustration of the two rainfall sources. PARDIG-LR uses atmospheric data alongside the satellite observations shown here.*

**Daymet** estimates daily rainfall on a grid from weather station observations. **PARDIG-LR** reconstructs historical rainfall at 15-minute intervals using AI. Before comparing them, I had to turn the PARDIG-LR rates into daily rainfall totals for each catchment, check how the rainfall grid overlapped the catchment boundaries, and align the rainfall and river records by their published dates. The boundary checks also exposed a mismatch between the river outlet and drainage area for one candidate catchment. I left it out of the independent evaluation. [Data and spatial checks](docs/stage_07_predictor_readiness.md)

The timing audit changed how I framed the study. A date on a historical record labels the estimate. The exact hours covered by the Daymet and discharge records remain uncertain, as does the timing of observations used to reconstruct individual PARDIG-LR estimates. I therefore tested **retrospective next-day prediction by calendar date**. The models used 90 days of historical weather labels to predict flow on the following date. [Timing audit](docs/stage_02_timing_audit.md)

## How I tested it

I developed the models on **27 catchments** and reserved **24 independent catchments** for the final test. For each model, I changed only the rainfall source. The two runs shared the same other weather inputs, terrain attributes, dates, and river observations. I locked the predictions before opening the withheld streamflow records for scoring. [Study design](docs/stage_07_final_development_training.md) · [Prediction lock](docs/stage_07_prediction_lock_handoff.md)

The final test covered **135,388 matched catchment-days** from 1999 to 2014. I scored **6,709 high-flow days** separately because one average across the full record could hide errors on the days when rivers ran highest. A high-flow day was one when observed flow exceeded the catchment’s historical 95th-percentile threshold in the evaluation record. [Evaluation and coverage](docs/stage_07_closure_handoff.md)

## What the results mean

### Across all days

Mean absolute error is the average size of the prediction error, measured here as a water depth across the catchment. Shorter bars mean smaller errors. The dashed line shows the regional median baseline, which uses a single reference value for streamflow.

![All-day streamflow error on 24 withheld catchments. Daymet scored lower than PARDIG-LR with Ridge, XGBoost, and the regional LSTM. The Daymet LSTM had the lowest error, 0.989 mm/day.](docs/assets/hydroshift-all-day-mae.png)

Using Daymet lowered the average error by **0.248 mm/day with XGBoost** and **0.170 mm/day with the regional LSTM**.

### On high-flow days

Each dot shows the estimated error difference between the two rainfall inputs. The horizontal lines show the 95% pointwise uncertainty intervals. The dashed line marks zero difference.

![Paired error differences for XGBoost and the regional LSTM. Both all-day intervals lie above zero and favor Daymet. Both high-flow intervals cross zero, leaving the direction uncertain.](docs/assets/hydroshift-source-differences.png)

Both high-flow intervals cross zero, so the evidence leaves room for either source to perform better on those days. The conclusions held with longer resampling blocks, with estimated discharge records excluded, and on the stricter 15-catchment subset. [Independent results and sensitivity checks](docs/stage_07_closure_handoff.md)

**The takeaway** is that your choice of rainfall input changed average streamflow error in these catchments. The all-day result gives limited guidance about the best input for high flows. The experiment assessed streamflow predictions under a specific historical setup, with rainfall measurement accuracy and real-time flood forecasting outside its scope.

<details>
<summary>Full model scores and uncertainty intervals</summary>

| Configuration | All-flow MAE (mm/day) | High-flow MAE (mm/day) |
| --- | ---: | ---: |
| Regional median | 1.860 | 11.994 |
| Daymet Ridge | 1.492 | 7.525 |
| PARDIG-LR Ridge | 1.801 | 7.914 |
| Daymet XGBoost | 1.094 | 6.494 |
| PARDIG-LR XGBoost | 1.342 | 7.096 |
| Daymet LSTM | 0.989 | 6.642 |
| PARDIG-LR LSTM | 1.159 | 6.807 |

Each difference below is PARDIG-LR minus Daymet, calculated from unrounded scores. Positive values indicate higher error with PARDIG-LR.

| Comparison | Difference (mm/day) | 95% pointwise interval |
| --- | ---: | ---: |
| XGBoost, all days | +0.248 | [0.097, 0.450] |
| LSTM, all days | +0.170 | [0.073, 0.281] |
| XGBoost, high-flow days | +0.602 | [−0.306, 1.815] |
| LSTM, high-flow days | +0.165 | [−0.438, 0.955] |

</details>

## Explore the repository

- **Data and methods.** CAMELS-US provides the Daymet forcing, USGS discharge, and terrain attributes. PARDIG-LR provides the alternative rainfall input. [CAMELS-US data](https://doi.org/10.5065/D6MW2F4D) · [CAMELS attributes](https://doi.org/10.5065/D6G73C3Q) · [PARDIG-LR documentation](https://developers.google.com/weathernext/guides/pardig)
- **Code and experiment settings.** `src/` contains the scientific code, `notebooks/` contains the runners, and `configs/` and `data/splits/` record the settings and data splits. [Artifact registry](ARTIFACTS.md) · [Decision record](DECISIONS.md)
- **Verification.** The protected predictions replayed byte-for-byte in the pinned inference runtime. The numerical amendment records the limits of reproducing results across different runtime builds. In the authorized workspace, `python3 notebooks/stage_07_independent_evaluation.py --verify-lock-only` checks the existing lock. [Prediction lock](docs/stage_07_prediction_lock_handoff.md) · [Numerical amendment](docs/stage_07_bounded_cpu_compatibility_amendment.md)

**Internal research is complete.** Stages 07 and 08 closed conditional. The accepted internal package is frozen by checksum, and public release requires separate approval. [Project state](PROJECT_STATE.md)
