# Stage 01 scientific protocol

Conditionally closed by the Master Chat on 1 December 2026. The study design remains provisional until the Stage 04 protocol freeze. There is no fixed project completion deadline.

On 4 December 2026, Master Chat approved Option D after the timing audit. This protocol retains the paired experiments and nominal next-day design. Interpret weather through t and discharge on t+1 as published date-label rules. The original issue-time checks remain relevant to assessing source timing limits. Gate A passed conditionally for retrospective research and pilot-scale processing. The [Stage 03 alignment contract](stage_03_daily_alignment.md) records current implementation rules and unresolved dependencies.

## Research question

When predicting day t+1 streamflow in CAMELS-US catchments withheld from model development, how does using PARDIG-LR precipitation instead of Daymet precipitation affect prediction accuracy? How does the comparison look on days with high observed streamflow?

The target is observed daily streamflow depth in mm/day. Weather inputs describe conditions through day t. The experiment uses historical products for retrospective next-day prediction. Check both the valid time of the precipitation estimate and the times of its underlying inputs against the issue cutoff. Archive availability and operational latency require separate evidence. See the [focused literature review](stage_01_literature.md) for the evidence behind these checks.

## Draft hypotheses

- H1. The precipitation source affects next-day streamflow accuracy across eligible days in withheld catchments.
- H2. The precipitation source affects next-day streamflow accuracy on high-flow days in those catchments.

Both hypotheses leave the direction open. Report which source performs better and how the paired differences vary across catchments. Use the same observed-discharge criterion to select high-flow days for both source runs. Define the criterion before final evaluation.

## Matched comparison

Compare Daymet and PARDIG-LR within each model family. The four primary configurations are XGBoost with Daymet, XGBoost with PARDIG-LR, regional PyTorch LSTM with Daymet, and regional PyTorch LSTM with PARDIG-LR. Hold the eligible basin-days, discharge targets, non-precipitation predictors, data splits, and model development procedure fixed across the paired runs. Summarize the difference for each withheld catchment before reporting the overall result. The training-derived regional reference and Ridge regression serve as baselines.

## Draft predictor availability

| Input | Role and valid time | Availability and check |
| --- | --- | --- |
| CAMELS Daymet precipitation | Candidate rainfall input in the Daymet arm. Basin daily total through day t. | Retrospective forcing. Confirm the specific Daymet version, day boundary, calendar, and units in CAMELS. |
| PARDIG-LR precipitation | Candidate rainfall input in the PARDIG-LR arm. Integrate UTC instantaneous rates into the same study-day windows and aggregate over catchment areas. | Historical archive. Verify timestamps, conversion to daily depth, coverage, and whether upstream inputs near a day boundary extend beyond the issue cutoff. |
| CAMELS Daymet minimum and maximum temperature, surface radiation, and vapor pressure | Candidate common weather inputs in both arms through day t. | Retrospective forcing. Confirm columns, units, and daily time convention from the exact files. |
| Physical catchment attributes | Candidate common inputs, such as area, elevation, soil, and geology. | Verify provenance and reference dates. Audit climate or land-cover attributes before inclusion. Exclude discharge-derived features. |
| Calendar features | Candidate common inputs calculated from the issue date. | Available when the issue date is known. Verify calendar alignment across the source files before deriving features. |
| CAMELS observed discharge | Day t+1 target for both arms and evaluation data for high-flow scoring. | Excluded from predictors, including lagged discharge, for the unseen-catchment comparison. Confirm daily date convention and quality flags. |

### Predictor adequacy and scientific risks

- Precipitation supplies the water input, and antecedent weather history can help represent catchment wetness and snow storage. Temperature helps describe rain–snow partitioning and melt conditions. Radiation and vapor pressure help describe atmospheric evaporative demand. Catchment properties help represent spatial differences in storage and runoff response. A CAMELS study used these five weather variables for daily rainfall–runoff modelling. Their adequacy for next-day transfer, high flows, and snowmelt or fast-response regimes remains an empirical question. Examine seasonality and antecedent-window coverage using development data before freezing the predictor set. [Kratzert et al. (2018)](https://doi.org/10.5194/hess-22-6005-2018)
- Hold the source and processing of common weather variables fixed. Daymet radiation and vapor pressure are derived weather fields, and the published radiation method uses precipitation among its inputs. Interpret the swap as the effect of replacing the explicit precipitation predictor while retaining these common fields. Review candidate climate summaries for dependence on Daymet rainfall and on periods after a temporal cutoff. Audit the vintages of other physical attributes. Keep discharge-derived signatures and lagged discharge out of the unseen-catchment inputs. Choose any additional predictors from development evidence and apply them equally across both arms. [ORNL Daymet V2 guide](https://daac.ornl.gov/DAYMET/guides/Daymet_mosaics.html)
- Track possible confounding from day-boundary and leap-day conventions, unequal precipitation footprints and grid coverage, dry-day and missing-value treatment, and changes in the historical PARDIG input system. Use short development-only checks to establish what the paired comparison represents. Daymet and PARDIG-LR each have estimation error. [Kratzert et al. (2021)](https://doi.org/10.5194/hess-25-2685-2021)

## Draft split rules

- Use whole catchments as the unit of holdout. Review boundaries and drainage connections first. Keep groups of nested or materially overlapping catchments together when assigning development and final test sets.
- Validate and tune within the development catchments using whole catchment groups as folds. Fit preprocessing and the regional reference on the training groups for each fold. Keep final test discharge out of model selection, preprocessing, and fitting.
- Use the same split assignments and prediction keys in both precipitation arms. For each key, the target is on day t+1 and all required weather history ends by day t. Define candidate keys from the common predictor coverage and lookback requirements. Apply one observation quality and availability rule to both arms at scoring. Check that both arms supply one prediction per required key and record any failure before reporting scores.
- Record basin IDs, group assignments, split rules, and date bounds before fitting models for final evaluation. Temporal generalization remains a planned objective. Define a chronological cutoff and report temporal transfer separately from the primary unseen-catchment test. Fit temporal preprocessing on the allowed earlier period and audit feature reference dates against the cutoff.

## Draft scoring rules

- Overall accuracy. Calculate mean absolute error (MAE, mm/day) on all eligible common dates in each test catchment.
- Complementary metrics. Report Nash–Sutcliffe efficiency (NSE), Kling–Gupta efficiency (KGE), root mean square error (RMSE, mm/day), and percent bias (PBIAS) on common eligible dates for each catchment. Specify the KGE variant, PBIAS sign convention, and support rules for undefined metrics during the protocol freeze. MAE remains the primary paired metric.
- High-flow accuracy. The proposed main rule flags dates where observed discharge exceeds the 95th percentile of that catchment's observed discharge over its eligible evaluation dates. The 98th percentile is a candidate sensitivity check. Compute numeric thresholds only for scoring after both prediction sets are fixed. Apply the same date mask to both runs. The threshold is a retrospective scoring rule for this experiment.
- Sample support. Use development catchments to check the number of eligible dates and exceedances at each candidate percentile. Before final evaluation, fix the percentile estimator, reference window, tie rule, and minimum number of high-flow dates per catchment. Report exceedance counts and any catchments omitted from high-flow summaries under that rule. Retain their overall scores when eligible.
- Paired comparison. For each catchment and scoring set, subtract Daymet MAE from PARDIG-LR MAE. A negative difference favors PARDIG-LR. Report the median and spread of the basin-level differences and the number of catchments favoring each source, including ties. Give each catchment equal weight in this summary.
- High-flow diagnostics. Retain peak magnitude error, peak timing error at daily resolution, and high-flow bias. Use development data to define event windows, peak matching, ties, and sample support before scoring. Keep a flow-duration bias diagnostic distinct from errors on matched event dates.
- Sensitivity and failure analysis. Retain hydroclimatic failure analysis and a sensitivity comparison across the documented PARDIG-LR historical shift. Use development-only evidence to define regime and time strata and assess support. Record coverage, geometry and timing limitations when interpreting differences.

## Stage 02 handoff

- Verify access to the exact CAMELS forcing, observed-discharge, attribute, and boundary releases and to a small PARDIG-LR subset. Record versions, units, quality flags, and nominal versus usable coverage. Use development-only discharge examples for inspection.
- Confirm the study-day definition and issue cutoff against the exact source releases. Check PARDIG-LR's rate-to-depth conversion, basin aggregation feasibility, and upstream input timing near the cutoff. Record any mismatch between historical archives and real-time availability.
- Basin counts, date bounds, preprocessing rules, and final metric settings remain provisional. Stage 04 development evidence will inform the protocol freeze before final testing.
- Continue the parallel agentic AI track. Stage 02 uses deterministic inspection and validation functions, structured diagnostics, and a documented failure investigation. See the [Stage 02 work and source record](stage_02_feasibility.md).
