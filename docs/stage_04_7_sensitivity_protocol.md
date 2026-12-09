# HydroShift-US | Task 04.7 controlled sensitivity protocol v1

Master Chat accepted Task 04.6 and authorized Task 04.7 on 9 December 2026. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. Use the 19 frozen development folds, the unchanged A and B membership, and the exact retrospective weather-label t to discharge-label t+1 convention. The Stage 04.6 results and checksums are permanent comparators. Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. [Task 04.6 handoff](stage_04_6_baseline_handoff.md) · [Sensitivity configuration](../configs/stage_04_sensitivity_v1.json)

## Common fitting and scoring controls

Keep normalized Ridge penalty 0.01, the basin-balanced training weights, fold-training weighted scaling, the unpenalized intercept and zero-floor prediction postprocessing. Retain raw predictions. Score with matched held-out keys, equal basin weights, both frozen quality masks and the same 30- and 60-day block uncertainty procedure. The regional median uses the same frozen training weighting procedure wherever the comparison calls for fitting it on a different admitted training set. The scientific calculations run in Colab.

Freeze each predictor calendar and train/evaluation key audit before fitting. The predictor role windows only contain keys, catchment metadata and time support. The separate key-audit records case counts, quality availability and checksums. Fitting admits discharge values through each outer fold's training keys. Fixed held-out predictions precede joining outcomes and estimating high-flow thresholds.

## Contrasts

| ID | Change | Matched reference and analysis |
| --- | --- | --- |
| S1 | Replace the PARDIG-LR precipitation column by the cached UTC trapezoidal or fixed local-standard day column. | Verify full variant support on the frozen A90 calendars. Keep the Task 04.6 Daymet, regional median and UTC right-endpoint predictions fixed on the same held-out keys. Fit each alternate PARDIG arm with all other columns and procedures fixed. Report overall and high-flow MAE, paired differences, event peak magnitude and timing, basin performance and raw negative frequency. |
| S2 | Compare history lengths of 30, 180 and 365 days to 90 days. | Use the longest history required by each pair for both training and held-out eligibility. Fit both rain arms at 90 and at the alternative length on the identical keys for that comparison. For the 30-day comparison, the Task 04.6 predictions provide a reproducibility check on the 90-day refit. |
| S3 | Remove both elevation and slope. | Fit weather-only B1 and B2 on the exact A90 training keys and compare with their respective frozen weather-plus-terrain predictions. Use the frozen regional median on the same cases. |
| S4 | Refit in the fixed Population B. | Restrict each existing fold role to the 21 B gauges and independently fit the B median, B1 and B2. Compare with Population A fits scored on exactly the same B validation keys. Report train and validation support and identify the folds where the sole semi-arid B gauge is held out. |
| S5 | Restrict Ridge training outcomes to flag A. | Compare the A-only Ridge fits to the frozen A plus A:e Ridge fits on A90 predictor and held-out keys. Use the unchanged regional reference as a common comparator. Report days and gauges available for fitting under each rule. Also report A-only evaluation as a separate scoring contrast applied identically to both fits. |
| S6 | Partition the fixed baseline scores and precipitation inputs by historical era. | Use existing scores, predictions and matched precipitation. Report 1999–2007 and 2008–2014, with 2014 January–February and March–December as descriptive vintage strata. Report metrics and support by each design, including any absent era. Additional fitting requires separate approval. |

For S2, start from the 28-column Task 04.6 inventory. Retain current forcing, rain lags, the seven-day rain sum excluding t, existing trailing windows shorter than or equal to the requested history, and both statics. Change the longest rain sum and the longest means of Tmin, Tmax, radiation and vapour pressure from 90 days to the requested length. At 30 days these five columns duplicate existing 30-day summaries. Represent them once, producing 23 distinct columns and avoiding an unintended change in effective Ridge regularization through duplicated columns. The 90-, 180- and 365-day representations have 28 columns. Apply the same inventory to both precipitation arms.

For each S2 comparison, report the difference between the alternative and the matched 90-day refit, native versus matched case availability, and the frozen 90-day score recomputed on the restricted held-out keys. This separates the history comparison from evaluation composition. Compare the matched 90-day refit with the original 90-day predictions on the same restricted evaluation keys to assess the change from restricting training, using the control's common scoring thresholds for each same-mask comparison.

## High flows, temporal labels and uncertainty

Retain the frozen basin-fold Q95 type-7 rule and its strict exceedance. Keep the 365-reference-day, 20-exceedance-day and five-complete-event requirements. When a sensitivity changes predictor eligibility, rebuild the threshold and event inventory once on matched available observed cases after saving predictions. Apply this same threshold, original event rule and common evaluation window to both arms. Enforce threshold and event eligibility independently for the A-only scoring subset using the same primary-QC thresholds. Include basin-fold support counts and reasons for omissions.

For S6, retain the original baseline basin-fold Q95 definitions and event windows. Assign days by target label and include an event in an era's peak summary only when the complete window falls in that era. Show reference, exceedance and complete-event counts and apply the frozen support minima. The precipitation distribution for an era uses matched prediction issue labels t. Report the extent and count of 90-day histories that begin before the target-era boundary. The 1 March 2014 cutoff is a calendar marker for the documented March 2014 vintage concern. Exact scene membership and training dates are unavailable. Treat contrasts as descriptive and maintain the accepted right-endpoint convention as the primary reference.

Compute paired differences inside their frozen comparison keys. Preserve raw negative predictions, peak underprediction, poor NSE/KGE and extreme PBIAS. Inspect gauges 09306242, 10258000 and 06154410 plus wet-maritime and semi-arid strata without altering memberships. Use the [risk update](stage_04_7_scientific_risk_register.md) to separate observations from possible hydrological explanations.

## Execution order

1. Verify the Task 04.6 pins, audit cached precipitation variants and write all predictor-role manifests, support records and feature inventories.
2. Use the frozen manifests to fit the S1 contrasts. Verify saved predictions before scoring. Continue S2 through S5 with the same preservation and receipt checks.
3. Compute S6 descriptive comparisons using the verified baseline files. Summarize failures, paired intervals and sensitivity across designs. Return recommendations for later candidate models and propose Task 04.8 assessment without advancing Gate B.
