# HydroShift-US | Task 04.7 verified sensitivity handoff

Task 04.7 completed on 9 December 2026. Gate A remains **CONDITIONAL PASS** and Gate B remains **PENDING**. Request authorization for Task 04.8 only, a development feasibility assessment of the verified evidence. The comparisons use retrospective nominal calendar labels through t to predict discharge on t+1. Historical observation windows and the PARDIG-LR reconstruction dependencies remain unresolved.

## Decision evidence

Daymet had lower equal-basin Ridge MAE in the primary spatial point comparisons across the tested accumulation windows, history lengths, terrain ablation, label-quality restriction and broad historical eras. The spatial high-flow advantage persisted on the Population B refit. The all-flow interval on the B refit included zero. The small 2014 high-flow subset is descriptive. These results characterize streamflow prediction in the evaluated Ridge configurations. Precipitation measurement accuracy and performance with XGBoost or LSTM remain open.

The unchanged Task 04.6 primary spatial reference is 2.042 mm/day overall and 12.590 at high flow for the regional median. Daymet Ridge scored 1.696 and 8.469. PARDIG-LR Ridge scored 1.964 and 9.298. Daymet improved on the median across all six design and flow summaries. PARDIG-LR improved in five, with combined all-flow error 0.038 mm/day higher than the median. Improvement varied substantially among basins. [Task 04.6 evidence](stage_04_6_baseline_handoff.md)

## Controlled contrasts

Spatial summaries are primary. MAE and changes are in mm/day. Intervals cited here use the paired connectivity-group and 30-day calendar-block procedure. The 60-day sensitivity, basin and hydroclimatic summaries, complete event counts, peak errors and raw-negative diagnostics are included in the underlying tables.

| Contrast | Verified result |
| --- | --- |
| S1 · Integration and day boundary | UTC trapezoidal accumulation changed overall and high-flow MAE by +0.00018 and +0.00252 versus UTC right-endpoint. Local-standard day changed them by −0.00647 and −0.136. All four intervals included zero at both block lengths. Daymet retained its lower spatial MAE. The accepted UTC right-endpoint remains the comparison reference. |
| S2 · Antecedent history | Shortening Daymet to 30 days increased all-flow MAE by 0.088 [0.028, 0.164] and high-flow MAE by 0.204 [0.064, 0.352]. The other history intervals included zero. The matched spatial cases declined from 152,431 at 30 versus 90 days to 150,001 at 180 and 145,006 at 365. The support analysis separates training and evaluation date changes from history length. |
| S3 · Terrain | Removing elevation and slope increased spatial high-flow MAE by 0.129 for Daymet and 0.602 for PARDIG-LR. The gap widened by 0.473 [0.162, 0.819]. The all-flow gap change included zero. Terrain removal reduced raw negatives and introduced a separate high-flow penalty for PARDIG-LR. |
| S4 · Population B | A fits on B and independent B refits used the same 119,916 spatial days, 5,955 exceedance days and 1,434 complete events. The Ridge refit intervals included zero. B refit high-flow MAE was 7.727 for Daymet and 8.468 for PARDIG-LR, a gap of 0.741 [0.131, 1.376]. Both fits deteriorated at the sole semi-arid B gauge. |
| S5 · Discharge quality | A-only training lowered Daymet high-flow MAE by 0.040 on both scoring masks. The primary-mask interval was [−0.081, −0.003]. PARDIG-LR high-flow and both all-flow training contrasts had intervals including zero. Both evaluation masks supported all 27 spatial basins. |
| S6 · Historical eras | Spatial source gaps were +0.230 overall and +0.831 at high flow in 1999–2007, and +0.320 and +0.940 in 2008–2014. Both broad eras had positive intervals at both block lengths. January–February 2014 supported zero high-flow basins. March–December supported three, with 68 days and 31 events. Of 6,947 March–December targets, 2,314 weather histories crossed the March marker, 26 were wholly before it, and 4,607 started on or after it. Exact PARDIG-LR training dates and scenes remain unresolved. |

Local-standard day, longer history, terrain removal, B-only training and quality filtering affect scores in different ways. The evidence supports carrying forward the prespecified 90-day reference, shared elevation and slope, and the original population and quality rules. Later sequence and tabular models still warrant a matched assessment of how they use antecedent information. [Detailed S1–S6 results and intervals](stage_04_7_sensitivity_evidence.md)

## Failure diagnostics for review

| Finding | Evidence and open interpretation |
| --- | --- |
| Raw negative estimates and peaks | The baseline yielded 74,286 Daymet and 73,735 PARDIG-LR raw negative predictions across 313,146 held-out keys. In 1,832 matched spatial high-flow windows, mean signed peak error was −6.54 and −7.83 mm/day. The baseline absolute peak error gap was +1.24 [0.44, 2.17] mm/day. Terrain removal lowered PARDIG-LR raw negatives on scored spatial days from 25.72% to 17.97% while high-flow MAE increased. Clipping and peak reproduction require separate diagnostics. |
| Low variance and negative efficiency at 09306242 | Mean observed depth was 0.0192 mm/day across 5,727 scored spatial dates. The observed variance within each broad era was about 0.0009 (mm/day)². NSE was −363.0 for Daymet and −140.2 for PARDIG-LR. KGE was −19.08 and −10.40. Absolute MAE remained 0.220 and 0.109 mm/day. Low observed variance helps explain the magnitude of NSE, and the positive bias remains meaningful. This gauge lacks supported pooled temporal and combined high-flow scores. |
| Area and relative bias at 10258000 | This retained area-flagged gauge had mean observed depth of 0.171 mm/day and PARDIG-LR spatial PBIAS of +1,993%. Its PARDIG-LR MAE was 3.420 mm/day against a 0.472 regional reference. The small denominator amplifies relative bias, and absolute error is also large. The existing area discrepancy and limited terrain coverage remain possible contributors alongside other model limitations. |
| Incomplete support at 06154410 | The gauge contributes 3,836 spatial cases and 1,004 cases in temporal window T1. Later chronological windows have no observed evaluation cases. The reference masks and area flag remain part of the evidence. |
| Transfer across hydroclimatic regimes | Wet-maritime high-flow MAE was 21.67 and 23.84 mm/day across five gauges. Mean signed peak errors were −22.96 and −25.96 mm/day. The sole B semi-arid gauge, 09447800, had no semi-arid B training counterpart in its spatial fold. Its two refitted all-flow errors increased by 0.183 and 0.121 mm/day. This is a single-gauge result and population composition changed across regimes. |
| Hydrologic state representation | Approved features omit direct snow storage, melt, soil moisture, groundwater and event-scale routing information. Temperature, radiation and precipitation history offer partial proxies. The archived development SWE diagnostic showed zero variation. Storage or routing errors remain hypotheses and require separate process evidence. |

The profile reports numerical performance and known data limitations independently of hypotheses about hydrologic causes. [Updated scientific risk register](stage_04_7_scientific_risk_register_v2.md) · [Observed storage and process evidence](stage_04_predictor_adequacy.md) · [Area audit](stage_03_final_integrity.md)

## Proposed Task 04.8 review

1. Assess whether the absolute MAE gains against the training-only regional median and the matched source differences justify testing nonlinear models. Review intervals, basin-level losses, peak errors and split isolation alongside the mean scores. Record feasibility by design and flow regime without adding an arbitrary performance cutoff.
2. Review the unsupported windows, low-denominator scores, area flags and product timing limitations before recommending any Gate B disposition. The 624-group inventory, 443 protected groups, source eligibility and independent evaluation remain under their existing holds.
3. If Master Chat authorizes later modelling, compare matched regional XGBoost and LSTM configurations with the same frozen split roles, discharge masks and approved inputs. Start XGBoost with deterministic 90-day weather summaries and the two shared terrain attributes. Start the regional LSTM with the same five daily weather variables over 90 consecutive issue-aligned days, with terrain as static context. Preserve training-only scaling, fixed quality rules and an agreed nonnegative output rule with raw-value diagnostics where applicable. Compare all-flow MAE, paired basin deltas, high-flow coverage and peak magnitude and timing against the verified baseline. Test additional configurations individually under separate authorization.

An eventual research agent should read verified manifests, fit receipts, support tables, paired scores and the risk register. It should first check exact key, fold, provenance and quality agreement, then flag unsupported windows, extreme denominators and conflicting metrics with artifact references. It can suggest one controlled follow-up with its expected diagnostic evidence and request authority for any design change. Python supplies feature construction, fits, reference thresholds, scores, intervals and checksums. The agent interprets those records and proposes next actions. Master Chat authorizes changes and gate decisions.

## Reproducibility and Colab resources

The scientific runs used only verified development artifacts. The Mac checked the fit and score receipts, full prediction keys where fits were performed and the score tables. All 146 local tests passed. There were 380 development Ridge fits in S1–S5. Scientific fit and score runners reported zero external downloads and zero protected outcome access. S6 used the frozen baseline predictions and did zero fits or Q95 re-estimation. Peak memory below is resident set size, in MiB, by process.

| Step | Fit seconds | Score seconds | Fit peak MiB | Score peak MiB |
| --- | ---: | ---: | ---: | ---: |
| S1 | 88.099 | 40.602 | 331.0 | 297.1 |
| S2 | 303.642 | 198.255 | 462.1 | 804.6 |
| S3 | 90.246 | 44.279 | 339.5 | 265.4 |
| S4 | 85.886 | 47.196 | 290.5 | 283.7 |
| S5 | 85.002 | 54.506 | 335.3 | 297.7 |
| S6 | — | 24.543 | — | 226.0 |

The runners took 1,062.256 seconds in aggregate, excluding the initial freeze and local verification. Every receipt pins its configuration, table outputs and input or prediction hashes as applicable.

| Evidence | Receipt locations |
| --- | --- |
| Configuration and matched cases | [Protocol](stage_04_7_sensitivity_protocol.md) · [Configuration](../configs/stage_04_sensitivity_v1.json) · [Frozen masks](../data/splits/stage_04_sensitivity_v1/report.json) |
| S1 | [Fit](../outputs/tables/stage_04_s1_fit_v1/report.json) · [Score](../outputs/tables/stage_04_s1_scores_v1/report.json) |
| S2 | [Fit](../outputs/tables/stage_04_s2_fit_v1/report.json) · [Score](../outputs/tables/stage_04_s2_scores_v1/report.json) |
| S3 | [Fit](../outputs/tables/stage_04_s3_fit_v1/report.json) · [Score](../outputs/tables/stage_04_s3_scores_v1/report.json) |
| S4 | [Fit](../outputs/tables/stage_04_s4_fit_v1/report.json) · [Score](../outputs/tables/stage_04_s4_scores_v1/report.json) |
| S5 | [Fit](../outputs/tables/stage_04_s5_fit_v1/report.json) · [Score](../outputs/tables/stage_04_s5_scores_v1/report.json) |
| S6 | [Era score](../outputs/tables/stage_04_s6_era_v1/report.json), SHA-256 `2752164d05cbf7f4d73d8368f46519dd4f13b5f08bd2cbc9240112cc2edad685` |

**Master Chat decision requested.** Review Task 04.7 evidence and authorize the Task 04.8 assessment. Gate B remains pending that decision.
