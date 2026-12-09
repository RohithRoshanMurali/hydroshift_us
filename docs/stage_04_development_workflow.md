# HydroShift-US | Stage 04 development workflow

Master Chat closed Stage 03 conditionally and authorized Tasks 04.1–04.5 on 9 December 2026. Gate A is CONDITIONAL PASS and Gate B is PENDING. Weather through day t and observed streamflow on day t+1 refer to retrospective calendar labels. Historical source windows and the latest observations contributing to PARDIG-LR reconstruction remain unresolved.

## Scope and verified inputs

The [input contract](../configs/stage_04_inputs_v1.json) pins both daily tables, the static v1 table, the modelling eligibility manifest, spatial-support metadata, the 624-group connectivity baseline, protected assignments, the approved 30-gauge manifest and the scientific risk register. The Mac matched all nine hashes to the accepted checksums and verified development membership against the group metadata. The EDA runner repeats the input checks in Colab before computing any diagnostic. Its only time-series input is the pinned development derivative.

| Development scope | Gauges and groups | Source-eligible pairs before lookback or folds | Stratum counts |
| --- | ---: | ---: | --- |
| All development records | 30 | 172,289 | Six per stratum |
| Population A | 27 | 154,834 | Six continental or mixed, six humid lowland, four semi-arid, six snow-dominated mountain, five wet maritime |
| Population B | 21 | 121,785 | Five continental or mixed, five humid lowland, one semi-arid, six snow-dominated mountain, four wet maritime |

Population A keeps the holds for `05057200`, `10166430` and `14137000`. Population B also excludes `02300700`, `06154410`, `10258000`, `11180500`, `11299600` and `12147600` for the area-support sensitivity. Retain all records in the authoritative daily table. Keep `06154410` in Population A with its date-specific target gaps. Retain all 163 invalid-geometry and 18 held-valid cases on hold. The 443 protected metadata groups remain sealed for outcomes. The single semi-arid gauge in Population B sets a limit on what spatial folds with that population can represent.

## Tasks and evidence sequence

| Task | Scientific purpose | Evidence for review |
| --- | --- | --- |
| 04.1 Data profile | Measure how rain occurrence, upper tails, seasonality and observed-flow support differ across catchments. | Pinned-input receipt and development diagnostics with separate A and B summaries. |
| 04.2 Process diagnostics | Check how discharge associations vary with nominal rainfall lag, antecedent totals, season, temperature and basin. | Matched-label results with sample counts, snow-season interpretation and the same accepted rainfall windows as 04.1. |
| 04.3 Predictor adequacy | Map the approved variables to physical processes and evaluate what weather history might represent. | Process-to-predictor matrix, regional and high-flow limitations, and comparable XGBoost and LSTM history proposals. Start LSTM planning at 90 days and review 30, 180 and 365 days as development alternatives. |
| 04.4 Validation design | Test whether proposed spatial group and chronological designs have sufficient support. | Group isolation checks and target-date, history and quality coverage by gauge and fold in A and B. Review combined spatial-temporal feasibility before any split freeze. |
| 04.5 Scoring proposal | Define a reproducible paired comparison, including all-flow and high-flow cases. | Common case-mask contract, MAE and complementary metrics, high-flow and event rules, and dependence-aware paired uncertainty. |

Run one Colab cell at a time and review its saved evidence before dependent computation. Return Tasks 04.1–04.5 to Master Chat for approval before development baselines, sensitivity experiments or Gate B assessment. Eligibility is fixed by the accepted population rules. Preserve all approved data and earlier artifacts.

## Task 04.1 diagnostic methods

Use Daymet and the accepted UTC right-endpoint PARDIG-LR series on the same calendar labels. Summarize daily depth in mm/day, minimum and maximum temperature in °C, radiation in W/m² and vapour pressure in Pa. Summarize discharge depth in mm/day using the accepted header-area normalization. Site, group and stratum values serve as diagnostic metadata. The output retains original values, zero-flow counts and all finite extremes.

- Match exactly by gauge and calendar label for rain agreement. Report signed PARDIG-LR minus Daymet differences, absolute differences and paired occurrence with a descriptive wet-day threshold of at least 1 mm/day. Distribution tables retain exact-zero counts. Pooled rows weight valid basin-days equally. Per-gauge rows show basin variation.
- Report annual and seasonal summaries by gauge. The seasonal summaries pool months across the study period (DJF, MAM, JJA, SON). Each available-flow mean or quantile carries a denominator. Use target dates in the target-year coverage table.
- Distinguish `A`, `A:e`, a present source row marked `M`, an absent row and an outside-period target. A zero flow with an accepted flag is available discharge. Complete weather history counts consecutive labels through t, independently of discharge availability.
- For each gauge and each rain source or observed flow series, report the type 7 linear empirical 95th percentile of all valid study days, strict exceedance counts, ties, maxima and their first observed label. These full-development summaries are descriptive. Task 04.5 will specify a separate scoring reference and event rules.
- Include drainage area, area discrepancy, intersected cell count, dominant grid-cell weight and outlet and geometry flags next to coverage and cohort membership. The flags describe available spatial evidence. Retain the Stage 03 spatial and terrain provenance limits.

## Task 04.1 verified results

Colab completed the [profiling runner](../notebooks/colab_stage_04_eda.py) on 9 December 2026. The Mac matched the input and code digests, all seven CSV digests and row counts, and the per-gauge and target-year sums. The [receipt](../outputs/tables/stage_04_eda_v1/report.json) has SHA-256 `38daba8bc44b7b3ef17933879037de72d467708b650cf3150ed634ad59d61f0a`. The report covers 175,320 daily records. It records zero protected outcome files opened, new external downloads, models fitted and formal splits written.

- Across the 30 development gauges, mean precipitation was 3.56 mm/day from Daymet and 2.00 mm/day from PARDIG-LR. Mean PARDIG-LR minus Daymet was −1.56 mm/day and the mean absolute paired difference was 2.68 mm/day. The mean difference was negative at 26 gauges. At the 1 mm/day wet threshold, 52,581 Daymet and 39,660 PARDIG-LR basin-days qualified, with 31,437 in both. Exact zeros were more common for Daymet (116,998 vs 112,431). Wet-day agreement depends on the magnitude cutoff. [Paired rain](../outputs/tables/stage_04_eda_v1/paired_rain.csv)
- The pooled 95th-percentile precipitation was 19.76 mm/day for Daymet and 11.63 mm/day for PARDIG-LR. The largest recorded rainfall values were 200.00 mm/day on 16 September 1999 at `02108000` for Daymet and 196.30 mm/day on 1 April 2005 at `02481510` for PARDIG-LR. The maximum discharge depth was 265.46 mm/day on 18 January 2005 at area-flagged `12147600`. The median pooled observed flow was 0.455 mm/day. [Distributions](../outputs/tables/stage_04_eda_v1/distributions.csv) · [Extremes](../outputs/tables/stage_04_eda_v1/extremes.csv)
- The median across gauges of seasonal mean flow was 1.49 mm/day in spring (MAM) and 0.45 mm/day in autumn (SON). The gauge-level annual and seasonal tables retain temperature, radiation, vapour pressure and the denominator for each flow summary. Seasonal labels are based on the dated records. Differences in seasonal means combine hydroclimatic variation and differences in which discharge days are available. [Period profiles](../outputs/tables/stage_04_eda_v1/period_profiles.csv)
- Among 172,319 available same-day flow observations, 9,432 were exact zeros. Three gauges (`11180500`, `11299600` and `10258000`) contributed 8,185 of these. All three carry area flags and fall outside Population B. Population B retains 1,238 exact zeros. Among within-period targets, 158,872 have flag `A` and 13,417 have `A:e`. Of the 3,001 missing targets, 987 carry `M` and 2,014 lack a source row. Gauge `06154410` accounts for 1,918 of the latter. [Gauge coverage](../outputs/tables/stage_04_eda_v1/gauge_coverage.csv) · [Target-year coverage](../outputs/tables/stage_04_eda_v1/target_year_coverage.csv)
- Fourteen gauges carry the Stage 03 small-basin or dominant-cell diagnostic. Area-supported sensitivity changes the mix of gauges as well as the number of observations. Interpret Population B in that context, including its single semi-arid gauge. [Cohort support](../outputs/tables/stage_04_eda_v1/cohort_support.csv)

| Development scope | Eligible pairs | 30-day history | 90-day history | 180-day history | 365-day history |
| --- | ---: | ---: | ---: | ---: | ---: |
| All 30 | 172,289 | 171,419 | 169,619 | 166,919 | 161,369 |
| Population A | 154,834 | 154,051 | 152,431 | 150,001 | 145,006 |
| Population B | 121,785 | 121,176 | 119,916 | 118,026 | 114,141 |

## Task 04.2 diagnostic methods

Compare rainfall and discharge within gauges on identical target labels across both rain sources and every rainfall window. Use the same weather history and available `A` or `A:e` discharge. Require 30 consecutive weather labels ending on the issue label t and observe discharge on t+1. The expected supports are the 30-day counts above.

- Report daily rain at lags 1, 2, 3, 5, 7 and 14 days before the target. Lag 1 refers to issue-day rain. Include 3-, 7-, 14- and 30-day accumulations through issue day, plus a seven-day antecedent total through t−1. Retain the accepted rainfall aggregation in both arms throughout.
- Compute Spearman associations with average ranks for ties. Leave coefficients blank for fewer than 30 matched dates or a constant input. Report all prescribed windows by gauge and target season. Population summaries give each eligible gauge equal weight and use the same gauges for both source coefficients and their paired differences.
- Use issue-day temperatures to classify days with maximum at or below freezing, temperatures spanning freezing, or minimum above freezing. A reported minimum above the maximum makes the day unclassifiable for these categories. Report the rainfall associations on each supported temperature subset using identical cases for both sources. Record the flagged gauge, issue date, source temperatures and matched target status in the receipt.
- Compare the archived Daymet SWE on t−1 and t to distinguish zero SWE on both labels, a decline, and positive SWE without decline. SWE supplies a descriptive snow proxy from the existing forcing bundle. Use it to characterize seasonal flow context. The approved predictor schema stays at five weather variables and two statics. Basin-average temperature and changes in Daymet SWE provide indirect evidence about phase and melt, with unresolved observation-window and source-model dependence.
- Use the descriptive Task 04.1 gauge-specific observed Q95 for high-flow context. Report the occurrence of rain on t and rainfall totals on matched high-flow and all-flow dates. Event and threshold rules for evaluation belong to Task 04.5. Interpret the associations in light of seasonality, runoff storage, catchment support and unresolved timing. Raw associations give no basis for selecting a day-window convention.

The [Task 04.2 Colab runner](../notebooks/colab_stage_04_hydrology.py) pins the Task 04.1 receipt and saves five diagnostic CSVs and a report to `outputs/tables/stage_04_hydrology_v1/`.

The first Colab run on 9 December 2026 exited before saving with `ValueError: Inconsistent minimum and maximum temperature.`. A bounded local trace matched the first failing case at `11237500` to the original CAMELS forcing. On 19 May 2011, the source reports Tmin 1.10 °C and Tmax −0.13 °C. The target on 20 May carries flag `A`. The [Stage 02 forcing audit](../outputs/tables/stage_02_camels_pilot_audit.json) also recorded inverted source temperatures at other development gauges. The revised runner retains these records in the common rainfall, flow and SWE analyses and reports a denominator for temperature-based context. The original values stay in the pinned inputs.

## Task 04.2 verified results

The Colab retry passed on 9 December 2026. The Mac matched the [hydrology receipt](../outputs/tables/stage_04_hydrology_v1/report.json) and five CSV digests and row counts. The receipt SHA-256 is `b6ca1e133c57e87976a0aa57bdde196849f289204e8825541b4c876f5a7e3df1`. Matched support reconciles with the 04.1 30-day totals for all 30 gauges and for A and B. The temperature table omits 11 cases at three gauges from the valid regime counts. All 11 remain in both development populations. SWE context covers all 171,419 matched cases and both diagnostic SWE values equal zero in every case. The SWE field provides no useful variation for snowmelt assessment. [Temperature response](../outputs/tables/stage_04_hydrology_v1/temperature_response.csv) · [SWE context](../outputs/tables/stage_04_hydrology_v1/snow_context.csv)

| Scope | Matched targets | Observed high-flow days | Both wet on issue day | Daymet only wet | PARDIG-LR only wet | Both below the wet threshold |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| All 30 | 171,419 | 8,430 | 4,096 | 825 | 520 | 2,989 |
| A | 154,051 | 7,589 | 3,743 | 757 | 474 | 2,615 |
| B | 121,176 | 5,980 | 2,867 | 601 | 395 | 2,117 |

The high-flow threshold is the descriptive full-development gauge Q95. The table uses a wet-day cutoff of at least 1 mm/day and the issue-day rain label. See the [Task 04.3 matrix](stage_04_predictor_adequacy.md) for the associations, limitations and history proposals.

## Task 04.4 validation support proposal

Use both populations under three design checks. Preserve the proposed design status for all generated tables.

| Design | Provisional rule | Reason and limitation |
| --- | --- | --- |
| Spatial | Four complete connectivity-group folds. Each group falls in one validation fold. Train on the other groups across the full accepted calendar. Build the assignment once from A and retain it for B. | Four permits representation of A's smallest stratum where feasible. B has just one semi-arid gauge, so validation lacks that stratum in three folds. The fold validating on it has no semi-arid training gauge in B. |
| Temporal | Expanding training from the first target label to the day before validation. Three validation windows are 2007–2009, 2010–2012 and 2013–2014, inclusive by target date. Include all gauges in each population. | Begin with roughly eight years of training and validate on consecutive full years. Gauge `06154410` remains in A and its disjoint target coverage is reported in each fold. The last window contains 2014, which overlaps the documented GPM-era PARDIG-LR training regime starting in March. Treat scores from this period as time-transfer evidence conditional on that product vintage. |
| Combined | Cross the four spatial folds with the three target-date windows. Train on other groups up to each cutoff and validate on held groups within the window. | Tests transfer across group and time together. Each proposed combined fit has less training support than the corresponding single-axis fit. |

The group allocation uses metadata. Place larger groups first, then prefer groups with more B gauges, using group ID to break ties. For each group, prioritize the fold with least same-stratum occupancy in A and then B, then fewest total A and B gauges. Break any remaining tie by fold number. A group stays assigned as a unit. Membership is fixed before counting target support. Future predictive performance has no role in determining eligibility.

The first target in the development window is 2 January 1999, following the first weather label. Use observed flag `A` or `A:e` and count the A-only scoring sensitivity separately. Weather for a validation target on 1 January may include December labels from the same catchment. The last allowed feature label for that target is 31 December. Calendar history is allowed before a validation window. Fit all transformations and model choices only on the training role. For nested tuning, use the corresponding group or chronology rules within training. Report case counts with 1, 30, 90, 180 and 365 days of common history and gauge-specific gaps by role. Gauge IDs and group assignments serve as audit keys.

The [Task 04.4 Colab runner](../notebooks/colab_stage_04_validation.py) uses the verified 04.1 and 04.2 receipts. It will count train and validation support by gauge and by stratum, test group and target-date isolation and reconcile the counts with Task 04.1. Output goes to `outputs/tables/stage_04_validation_proposal_v1/`. Use the report to decide which proposed designs have adequate support before freezing formal splits.

## Task 04.4 verified results

Colab passed the provisional support audit. The Mac verified the [receipt](../outputs/tables/stage_04_validation_proposal_v1/report.json) and three CSV digests and row counts. It confirmed group disjointness for spatial and combined designs and target-date separation for temporal and combined designs across all 38 population-fold combinations. The receipt SHA-256 is `d5899e312446d2ca523451de65db900df5dcb8ae32bedbe9f9b74c392381951a`. Validation covers all five metadata strata in every spatial fold for A and four or five per spatial fold for B.

| Design | A validation pairs with 90 days, per fold | A gauges with 90-day support | B validation pairs with 90 days, per fold | B gauges with 90-day support |
| --- | ---: | ---: | ---: | ---: |
| Spatial, four folds | 34,331–40,068 | 6–7 | 28,528–34,160 | 5–6 |
| Temporal, three folds | 17,971–29,500 | 26–27 | 14,412–23,016 | 21 |
| Combined, twelve folds | 4,138–7,672 | 6–7 | 3,408–6,576 | 5–6 |

Gauge `06154410` has no eligible target dates in T2 or T3 and their combined counterparts S3_T2 and S3_T3. It retains its Population A eligibility and support in earlier windows. In T1, T2 and T3, respectively, 2,430, 2,340 and 2,340 matched A cases use some earlier weather context than the validation window start. This context ends by each case's issue label. Model fitting and formal split assignments remain pending review. [Per-gauge support](../outputs/tables/stage_04_validation_proposal_v1/fold_gauge_support.csv) · [Fold support](../outputs/tables/stage_04_validation_proposal_v1/fold_support.csv)

## Task 04.5 scoring proposal and support audit

The [proposed scoring protocol](stage_04_scoring_protocol.md) defines the prediction coverage check, scoring mask, metrics, Q95 reference, event matching, A-only sensitivity and paired uncertainty. The [Colab support audit](../notebooks/colab_stage_04_scoring_support.py) pins the Task 04.4 receipt and gauge support table. It reconstructs the observed scoring cases using the provisional 90-day common history, checks counts against Task 04.4, and reports support for the proposed high-flow rules and A-only sensitivity. Development thresholds are used for scoring support only.

## Task 04.5 verified results

Colab passed the [scoring support audit](../outputs/tables/stage_04_scoring_proposal_v1/report.json). The Mac verified both CSV digests and the receipt SHA-256 `3cbd65b0db93c50008d59368747aa4d21cddfffb8e9fecd0509e7d48568fb9e4`. It reconciled the eligible and A-only date counts for all 336 basin-folds with Task 04.4 and checked the recorded scoring support classification.

| Design | A primary supported | A-only in A | B primary supported | A-only in B |
| --- | ---: | ---: | ---: | ---: |
| Spatial | 27/27 | 27/27 | 21/21 | 21/21 |
| Temporal | 63/81 | 60/81 | 47/63 | 46/63 |
| Combined | 63/81 | 60/81 | 47/63 | 46/63 |

The 20-day, five-event and 365-reference-date controls leave full spatial high-flow support. For A, the primary temporal support drops from 25/27 in T1 to 20/27 in T2 and 18/27 in T3. For B it drops from 19/21 to 15/21 and 13/21. Insufficient complete events explain 15 of the 18 temporal exclusions in A and 15 of the 16 in B. The combined design has the same validation basin-date windows as the temporal design, yielding the same observed scoring support. Use the [Master Chat handoff](stage_04_master_chat_handoff.md) for protocol review and the Task 04.6 authorization decision.

## Agentic AI learning track

Python verifies the hashes and calendars, counts valid records and computes the diagnostics. Given identical inputs and settings, it produces identical output. An eventual research agent would read the receipt and tables, link a coverage or support problem to the risk register, and recommend an evidence-based action for review. For example, the single semi-arid gauge in Population B calls for a fold-support check and a qualified interpretation of any semi-arid result. Missing targets at `06154410` call for a coverage explanation by validation period. Those recommendations leave the population and protocol decisions with the researcher and Master Chat. No agent runner is needed for these checks.
