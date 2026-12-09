# HydroShift-US | Task 04.8 predictive feasibility and Gate B assessment

**Recommendation: CONDITIONAL PASS for controlled development modelling.** Gate B remains **PENDING** until Master Chat issues the decision. Gate A remains **CONDITIONAL PASS**. The development evidence justifies testing matched XGBoost and regional LSTM configurations. The strongest basis is the gain over a training-only regional median on supported high flows across all three evaluation designs. Aggregate all-flow gains are less consistent across individual basins. The scope is retrospective prediction from weather labels through t to discharge on t+1. Daymet and USGS observation windows and PARDIG-LR reconstruction dependencies remain unresolved.

## Evidence integrity

The audit verified and pinned 221 existing files. The Stage 03 authoritative and derived datasets match their accepted digests `8a3f816a970fb30388fb1c4a56d3eab325a19ded134038ee435c455a9907e056` and `7152a88d665efbf369a71052cc8b89156d752b32a0f1ff78001fc97218f06032`. The static integration manifest, its approved terrain inventory and the 30-gauge join agree with the Stage 03 integrity receipt. The audit verified the 624-group inventory, 443 protected candidate assignments, development group disjointness, Population A and B membership, geometry holds and additional area flags. It inspected protected assignment metadata only.

The Task 04.6 and 04.7 protocol receipts, table hashes, prediction stores, scoring receipts and the Task 04.7 risk register v2 are pinned in the integrity manifest. The 594 frozen role rows retain four spatial, three temporal and 12 combined folds. Reconciled all 19 baseline training and validation key digests and 190 sensitivity fit-fold records with the frozen availability audits, including the B90 membership and A-only training contrast. Verified the linked files and zero protected-outcome access in the recorded scope. Task 04.8 performed an artifact audit and review, with zero additional fits, zero external downloads and zero new evaluation partitions. [Integrity manifest](../outputs/tables/stage_04_8_integrity_v1.json) · [Frozen fold roles](../data/splits/stage_04_baselines_v1/fold_roles.csv) · [Risk register v2](stage_04_7_scientific_risk_register_v2.md)

## Predictive feasibility

Population A with the primary quality mask. MAE is the equal-basin mean in mm/day. Parentheses after each Ridge MAE give basins with lower MAE than the median, out of the supported basins. Remaining basins had higher MAE. The final column is the paired difference between the precipitation arms, B2 minus B1, with a 95% 30-day-block interval. The Ridge-versus-median evidence uses matched case point estimates and basin counts.

| Design and flow | Basins | Scored days | Regional median MAE | Daymet Ridge B1 | PARDIG-LR Ridge B2 | B2−B1 MAE [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Spatial, all flow | 27 | 152,431 | 2.042 | 1.696 (12) | 1.964 (11) | +0.269 [+0.078, +0.465] |
| Spatial, high flow | 27 | 7,560 | 12.590 | 8.469 (23) | 9.298 (22) | +0.830 [+0.225, +1.504] |
| Temporal, all flow | 27 | 75,967 | 2.052 | 1.678 (11) | 1.912 (11) | +0.235 [+0.091, +0.388] |
| Temporal, high flow | 26 | 3,046 | 12.586 | 8.280 (22) | 9.162 (21) | +0.882 [+0.248, +1.670] |
| Combined, all flow | 27 | 75,967 | 2.060 | 1.769 (12) | 2.097 (10) | +0.328 [+0.120, +0.552] |
| Combined, high flow | 26 | 3,046 | 12.593 | 8.600 (22) | 9.489 (19) | +0.890 [+0.272, +1.617] |

- Spatial generalization is the primary result. Both Ridge arms improved the mean in both flow subsets. High-flow gains reached 23 and 22 basins respectively, with the all-flow gains concentrated in 12 and 11 basins.
- Temporal generalization shows both arms improving mean MAE in each of the three chronological windows, in both flow subsets. High-flow coverage falls from 25 to 20 to 18 of 27 basins by window, with 1,337, 1,080 and 629 scored days. Later windows support a narrower conclusion.
- Combined spatial-temporal generalization is the more demanding transfer comparison. Daymet beat the median on mean MAE in all three windows. PARDIG-LR all-flow mean MAE exceeded the median in T1 and T3 and exceeded it by 0.038 mm/day in the pooled result. Both arms improved high-flow MAE on supported combined cases. Temporal and combined observations overlap by design, so these are two fit-transfer tests using the same validation cases.
- High-flow support is complete in spatial evaluation, 27/27 basin-folds in A and 21/21 in B under both quality masks. Temporal and combined each retain 63/81 primary A basin-folds and 60/81 under A-only scoring. The primary omissions are 15 with too few complete events, two with too few reference days and one with too few exceedances. B retains 47/63 and 46/63 under those masks. The pooled A results draw high-flow cases from 26 basins in both chronological designs.
- The B2−B1 source gap stayed positive in the six primary rows at both block lengths. The criterion for advancing to a development comparison is predictive feasibility against reference models. Source gaps describe how the chosen inputs behaved in these particular Ridge runs. Precipitation truth and cross-architecture rankings are unresolved.

[Baseline design summaries](../outputs/tables/stage_04_baseline_scores_v1/design_summary.csv) · [Window summaries](../outputs/tables/stage_04_baseline_scores_v1/window_summary.csv) · [Coverage](../outputs/tables/stage_04_baseline_scores_v1/high_flow_coverage.csv) · [Paired intervals](../outputs/tables/stage_04_baseline_scores_v1/paired_uncertainty.csv)

### Peak magnitude and timing

The median, Daymet Ridge and PARDIG-LR Ridge peak metrics use identical complete observed windows. Magnitudes are mm/day. Timing is absolute error at daily label resolution. A flat regional median selects the first day in each tied event under the frozen rule.

| Design | Events | Absolute magnitude error, median / B1 / B2 | Signed magnitude error, median / B1 / B2 | Absolute timing error in days, median / B1 / B2 |
| --- | ---: | --- | --- | --- |
| Spatial | 1,832 | 15.32 / 9.84 / 11.07 | −15.27 / −6.54 / −7.83 | 3.13 / 1.81 / 1.90 |
| Temporal | 899 | 15.09 / 9.27 / 10.77 | −15.03 / −5.66 / −6.56 | 2.21 / 1.31 / 1.50 |
| Combined | 899 | 15.09 / 9.69 / 11.10 | −15.03 / −6.08 / −6.68 | 2.21 / 1.31 / 1.48 |

Both Ridge arms reduced the point estimates of magnitude and timing errors relative to the reference. Peaks remained materially underpredicted. The spatial B2−B1 absolute magnitude gap was +1.24 mm/day [0.44, 2.17]. The timing gap was +0.09 days [−0.37, 0.67], with both block lengths spanning zero. [Peak scores](../outputs/tables/stage_04_baseline_scores_v1/peak_event_scores.csv) · [Paired peak intervals](../outputs/tables/stage_04_baseline_scores_v1/paired_uncertainty.csv)

### Hydroclimatic transfer

Mean spatial high-flow MAE in mm/day. Each stratum has four to six represented basins, so its support and basin-level dispersion are part of the result.

| Stratum | Basins | Median | B1 | B2 |
| --- | ---: | ---: | ---: | ---: |
| Continental or mixed | 6 | 8.76 | 5.44 | 6.34 |
| Humid lowland | 6 | 8.32 | 5.22 | 5.24 |
| Semi-arid | 4 | 1.46 | 1.58 | 2.14 |
| Snow-dominated mountain | 6 | 13.50 | 8.34 | 8.96 |
| Wet-maritime | 5 | 30.11 | 21.67 | 23.84 |

All-flow means beat the median in continental/mixed, snow-dominated mountain and wet-maritime basins. Both arms had higher all-flow errors than the median in humid lowland and semi-arid basins. The semi-arid stratum also had higher high-flow error. Absolute wet-maritime errors remained large despite gains from the reference. The strata support a targeted analysis of error variation. Their small and imbalanced samples constrain regime-specific conclusions. [Hydroclimatic summaries](../outputs/tables/stage_04_baseline_scores_v1/hydroclimatic_summary.csv)

## Consolidated sensitivity findings

| Contrast | Finding carried into the recommendation |
| --- | --- |
| S1 · Accumulation and boundary | Trapezoidal and local-standard-day contrasts versus right-endpoint have intervals spanning zero. The local-standard high-flow estimate was 0.136 mm/day lower, while timing remains unresolved. Retain the accepted UTC right-endpoint assumption. |
| S2 · Weather history | A 30-day Daymet history worsened matched spatial all-flow and high-flow MAE by 0.088 and 0.204 mm/day. The 180- and 365-day intervals overlap zero, and both longer histories cost support on matched spatial dates. Keep the prespecified 90 days. |
| S3 · Terrain | Jointly removing terrain increased the PARDIG-LR spatial high-flow MAE by 0.602 mm/day and widened its gap from Daymet by 0.473 [0.162, 0.819]. Retain both approved terrain variables. |
| S4 · Population | Independent B refits retain source contrast evidence for high flows. Their paired Ridge refit intervals include zero. B remains a spatial-support sensitivity, with weak evidence for transfer to its sole semi-arid basin. |
| S5 · Quality | A-only training changed Daymet high-flow MAE by −0.040 mm/day under both evaluation masks. The PARDIG-LR contrast includes zero. Preserve A/A:e training and the prespecified A-only scoring sensitivity. |
| S6 · Historical product eras | Spatial Daymet error remained lower in both broad eras. The March–December 2014 high-flow subset admitted only three basins, and January–February admitted zero. Dates relative to March and overlapping weather histories describe calendar support. Product changes and training overlap remain unresolved. |

[Verified sensitivity evidence, uncertainty and resource receipts](stage_04_7_sensitivity_evidence.md) · [Task 04.7 handoff](stage_04_7_sensitivity_handoff.md)

## Gate B decision matrix and scientific limitations

| Disposition | Evaluation |
| --- | --- |
| PASS | The artifact chain and matched results support the next experiment. A full pass would understate the limits from unresolved temporal provenance, restricted hydroclimatic support, wide variation in per-basin skill and poor peak reproduction. |
| CONDITIONAL PASS | Recommended. The baseline signal warrants development-only testing of nonlinear alternatives. Proceed subject to verified split isolation and matched inputs, prespecified diagnostic coverage, and retrospective interpretation. Scope conclusions around timing, catchment support, and failures. Keep protected labels outside the work. |
| FAIL | Appropriate if verified useful predictive signal were absent or the matched design could not be maintained. Here both arms reduce high-flow mean MAE in every design and improve in a majority of supported basins, with documented, auditable controls. The remaining limitations constrain inference and transfer. Controlled development fitting remains feasible. |

| Limitation and verified evidence | Scientific consequence | Existing mitigation and remaining uncertainty | Prevents development fitting |
| --- | --- | --- | --- |
| Raw negatives and clipping. B1 produced 74,286 raw negatives and B2 73,735 across 313,146 keys (23.7% and 23.5%). S3 reduced B2 raw negatives on scored spatial days from 25.72% to 17.97%, while its high-flow MAE rose. | Many model outputs depend on the zero floor. For nonnegative observed discharge, replacing a negative prediction with zero reduces its absolute error by the magnitude clipped. Relative advantages may vary with tail behavior. | Score the frozen nonnegative outputs and retain raw estimates. Inspect low-flow and peak diagnostics separately. Nonlinear models could change the output distribution. Their effect on clipping reliance remains untested. | No, with raw and scored outputs retained. |
| Peak suppression. Spatial mean signed peak error was −6.54 and −7.83 mm/day in the two arms despite better peaks than the median. | The baseline evidence supports detecting some high-flow variation while leaving substantial peak magnitude errors. | Keep common Q95 windows, event support and signed/absolute errors. Architecture may help represent nonlinear response. The approved daily inputs leave within-day rainfall intensity and routing unresolved. | No. Limits high-flow reliability claims. |
| Negative efficiency and low denominators. Spatial NSE is negative for 16/27 basins in both arms, and KGE for 10/27 and 17/27. At 09306242, mean depth was about 0.0192 mm/day and NSE was −363 and −140, with KGE −19.08 and −10.40. Its absolute MAEs were 0.220 and 0.109 mm/day. | Small observed variance and mean ratios amplify relative metrics. Poor scores persist at an absolute-error scale that differs across basins. | Keep absolute MAE primary and report denominators and undefined cases. Retain 09306242 under frozen masks, including its unsupported chronological high-flow scores. The model’s ability to resolve low-variance runoff remains uncertain. | No. Limits metric interpretation and local skill claims. |
| Area-flagged 10258000. Fabric area is 75.71 km² versus GAGES-II 43.69 km² and a Daymet header of 43.75 km². B2 PBIAS is +1,993%, with MAE 3.420 versus 0.472 for the median. | A mean observed depth of about 0.171 mm/day amplifies PBIAS. Large absolute errors and footprint/depth support differences remain plausible. | Preserve its flag and A membership and report fixed B sensitivity. Resolving footprint or denominator provenance needs separate scientific evidence. | No, under the existing population and flag. |
| Incomplete chronological support. 06154410 contributes 3,836 spatial and 1,004 T1 cases, with zero observed evaluation cases in T2 or T3. | Later chronological transfer is unassessed for this gauge. Sparse event support also narrows the chronological inference elsewhere. | Preserve all target masks and unavailable cases. Model architecture cannot supply missing validation evidence. | No, within supported strata and windows. |
| Wet-maritime and semi-arid transfer. Wet-maritime high-flow MAE exceeded 21 mm/day in both arms. B has one semi-arid gauge, 09447800, with zero semi-arid training gauges in its spatial holdout. Its two B refits increased high-flow MAE by 0.144 and 0.192 mm/day. | Absolute errors remain large in wet-maritime basins. A single semi-arid gauge limits regional extrapolation. Population composition changes several regimes together. | Report by basin and stratum. Keep A primary and B sensitivity. More representative independent cases would be needed for stronger regime claims. | No, with explicit representation limits. |
| Unobserved hydrologic states. The approved features represent weather and terrain, with no direct snow storage, soil moisture, groundwater storage or routing. The archived SWE diagnostic had no development variation. | Lag summaries and sequences give proxies for memory and response. They cannot directly observe initial storage, phase partitioning or runoff routing. | Test both architectures using the same allowed predictors. Process attribution or added inputs need separate evidence and scope approval. | No. Limits mechanistic interpretation. |
| Historical timing, release provenance and vintage. Observation windows and the latest PARDIG-LR upstream data are unresolved. S6 had three supported March–December 2014 spatial high-flow basins and weather histories overlapping the marker. | Operational availability, leakage-free issuance and causal product-era effects remain unresolved. Retrospective nonlinearity cannot resolve timing provenance. | Use nominal weather t and discharge t+1 calendar labels and the fixed UTC right-endpoint. Preserve training-vintage and support caveats. Resolve observation and production provenance before stronger claims. | No for retrospective development. Blocks an operational interpretation. |

## Configuration carried forward

| Control | Proposed Stage 05 and 06 reference |
| --- | --- |
| Cohorts and folds | Population A is primary (27 gauges). Population B is the fixed 21-gauge spatial-support sensitivity scored on A fits, with the independent Task 04.7 B refit retained as historical sensitivity evidence. Keep the four whole-group spatial folds, three chronological folds and 12 combined folds. Existing geometry holds, area flags and protected assignments carry forward. |
| Predictors | 90 consecutive common weather labels, Daymet or UTC right-endpoint PARDIG-LR precipitation, shared Daymet Tmin, Tmax, shortwave radiation and vapour pressure, plus shared elevation and slope. Stage 05 uses the frozen 28-column deterministic summary. Stage 06 uses the full 90×5 sequence with terrain as static context. |
| Target and masks | Discharge depth on label t+1 in mm/day. Training and primary scoring use A/A:e. Keep A-only secondary scoring, common predictor keys and observed masks, disjoint fitting and validation roles, and the fixed baseline comparator files. |
| Scoring and uncertainty | Equal-basin MAE is primary. Use unaltered support and secondary metrics, including type-7 observed basin-fold Q95, strict exceedance, at least 365 reference dates, 20 exceedance days and five complete events. Preserve complete shoulders, the one-valid-day gap rule, earliest peak ties and A-only event eligibility. Keep 2,000 paired connectivity-group and calendar-block draws with the existing 30- and 60-day block widths and seed. |
| Model and scope controls | Preserve variants as sensitivity evidence. Fit transformations, choose hyperparameters and stop training inside approved inner roles. Require identical held-out keys and raw plus scored predictions for both arms. Model execution, protected outcome access and a final-evaluation freeze are outside this assessment. |

The evidence supports the proposed comparison without an added numeric pass threshold. Require the predeclared controls and readable support diagnostics before treating either Stage 05 or Stage 06 outputs as evaluation evidence. [Stage 05 proposal](stage_05_xgboost_proposal.md) · [Stage 06 proposal](stage_06_lstm_proposal.md) · [Stage 04 closure handoff](stage_04_closure_handoff.md)
