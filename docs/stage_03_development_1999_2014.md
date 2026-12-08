# Stage 03 | Thirty-gauge development expansion

## Authorization and expected calendar

Master Chat approved the frozen 30-gauge manifest, with six gauges in each hydroclimatic stratum, for retrospective prediction over 1999–2014. The calendar contains 5,844 labels per gauge, 175,320 basin-days and 175,290 possible next-day pairs. All four leap years contribute 120 basin-days across the population. The run reports actual source coverage and eligible samples independently of these calendar counts. The 624-group baseline and 181 geometry holds remain in force. [Frozen development manifest](../outputs/tables/stage_03_catchment_screen_development_manifest.json)

The approved acquisition plan contains 82 unique rainfall tiles. Reuse 14 from the original five gauges and 11 from the trial. Acquire only the remaining 57 generation-pinned objects under a hard 272,930,886-byte body cap. Verify key, size, generation, MD5 and CRC32C. The runner checks all pending HEADs before the first transfer, reserves each object's whole body length before reading and charges reservations against the cumulative cap. Incomplete attempts stay charged. The runner stops on an unfunded request, new or changed metadata, or failed integrity. Use one Colab runtime for the operation and retain its ledger on restart. The 11 cached time-coordinate objects and complete verified CAMELS archive cover the approved scope. [Accepted trial plan](stage_03_expansion_trial_2004.md#updated-30-gauge-proposal)

The run checks the complete CAMELS archive against its accepted size, MD5 and SHA-256. It reuses the 20 verified original and trial members and locally extracts only the 40 approved remaining members. Each retained file has CRC-32 and SHA-256 evidence. External acquisition for CAMELS, time coordinates and geometry is zero.

## Processing and validation

Check the authorized CAMELS footprints against the frozen grid intersections and weights in EPSG:5070. Preserve the original simplified footprint for 03049800. Outlet containment and polygon distance use published CAMELS outlet coordinates. They provide geometric diagnostics. The existing population and geometry are fixed. Independent reach and footprint corroboration remains unresolved.

Integrate instantaneous rates in mm/h at 15-minute cadence. Retain UTC right-endpoint, UTC trapezoidal and fixed outlet-local-standard right-endpoint depths. The alternative window uses UTC−5, UTC−6, UTC−7 or UTC−8 at the frozen outlet coordinates. The first ten windows reuse approved offsets. The remaining twenty use the published CAMELS location and U.S. standard time zone boundaries. Daylight saving does not shift this research window. Actual historical source observation windows and PARDIG-LR reconstruction dependencies remain unresolved. [U.S. Department of Transportation standard-time boundaries](https://www.govinfo.gov/content/pkg/CFR-2025-title49-vol1/xhtml/CFR-2025-title49-vol1-part71.html)

Reuse all 29,220 accepted five-gauge full-period rows and all 1,830 accepted trial basin-days as rainfall references. Reopen the authoritative CSVs and regenerate the Daymet, discharge and exact next-label fields from the checksummed local daily records. Require exact equality for accepted source values and reused depths. The former trial edge at 31 December 2004 now admits the exact 1 January 2005 target when available. Recompute continuous history and eligibility on the complete calendar. The matched pair inventory uses the same keys, targets, quality flags and common non-rainfall inputs for every retained precipitation variable. A missing target never advances the join beyond its nominal next date.

Process one calendar year at a time and commit each new gauge-year independently. Hold one decoded tile and the selected annual cells in memory during loading. Reopen all 395 new checkpoints in a fresh process, verify the exact calendars and bind payload hashes to the verified input bundle. The fresh process assembles the dataset and scope summaries. Local tests cover checksum corruption, dates with no exact successor, matched-sample exclusions, leap day and both summary formatters. The accepted 2004 trial is reused directly.

The input plan implies 1,077 tile-year decodes, about 94.4 GB of cumulative decoded rainfall volume. The trial-derived estimates were about 504 seconds for cold transfer and 475 seconds for warm processing. These are estimates. The runner checks available memory and free space before transfer. The QC report records observed body bytes, measured runtime, worker RSS, compressed and decoded data volume and output storage.

## Outputs and status

The primary table is `data/processed/stage_03_development_1999_2014.csv`. QC and coverage tables use the `stage_03_development_1999_2014` prefix in `outputs/tables/`. The output set includes matched eligible keys, missingness and exclusions, subgroup sensitivity, spatial and daily observed rainfall-area diagnostics, source inventory, transfer ledger, and checkpoint and artifact digests. The QC report separates aggregate from per-variant eligibility. The archive-body ledger and restart files reside in `data/interim/stage_03_development_1999_2014/`.

Gate A is CONDITIONAL PASS. Gate B is PENDING. The one-day lead is a retrospective calendar-label convention. The four primary XGBoost and LSTM experiments remain in the research plan.

## Verified results

Colab returned `passed_with_source_gaps`. The Mac verified 12 output and receipt digests, all 395 checkpoint file digests, the 31,050 preserved reference rows and every output date and target join. It reconciled 82 rainfall objects, 11 coordinate objects and 60 authorized local CAMELS members. The decoded time-coordinate coverage includes 561,057 required 15-minute frames across ten chunk boundaries. The five trial year-end predictors now have exact targets for 1 January 2005. [Primary dataset](../data/processed/stage_03_development_1999_2014.csv) · [QC report](../outputs/tables/stage_03_development_1999_2014.json)

| Measure | Verified result |
| --- | ---: |
| Gauges | 30, six per stratum |
| Unique basin-days | 175,320 |
| Complete common weather and all four precipitation inputs | 175,320 |
| Available same-label discharge values | 172,319 |
| Within-period next-day candidates | 175,290 |
| Matched next-day pairs | 172,289 |
| Excluded within-period pairs | 3,001 |
| Matched targets with `A` / `A:e` quality flags | 158,872 / 13,417 |
| Leap-day basin rows | 120 |

Missing target discharge accounts for all 3,001 exclusions. Gauge `06154410` accounts for 1,918. It remains in the approved population. The number of matched pairs with 30, 90, 180 and 365 continuous weather days is 171,419, 169,619, 166,919 and 161,369, respectively. [Matched pair inventory](../outputs/tables/stage_03_development_1999_2014_eligible_pairs.csv) · [Missingness and exclusions](../outputs/tables/stage_03_development_1999_2014_missing_and_excluded.csv)

The fixed local-standard window changed 57,005 daily depths above `1e-9` mm. Mean absolute change was 0.962 mm. The largest absolute change was 98.780 mm at `08198500` on 20 March 2012. UTC right-endpoint and trapezoidal depths differed on 34,557 days above the same tolerance, with a maximum difference of 3.881 mm. All published basin-days had complete UTC right-endpoint frames and full weighted valid area for both day windows. Fourteen gauges met the small-basin or dominant-cell diagnostic. The published outlet for `14137000` was 331 m outside its polygon in the equal-area diagnostic. Keep this case visible in the static geometry review. [Rainfall sensitivity](../outputs/tables/stage_03_development_1999_2014_rainfall_sensitivity.csv) · [Spatial diagnostics](../outputs/tables/stage_03_development_1999_2014_spatial.json)

Acquisition transferred and charged exactly 272,930,886 bytes for the 57 approved tiles. All transfers completed. The 25 verified cached tiles were reused. The transfer took 101.96 s and the full run took 543.57 s. The fresh-process checkpoint verification ran for 52.94 s with zero archive transfers. Peak RSS for the run was 901,648,384 bytes. Colab processed 94,407,235,200 decoded rainfall bytes in 1,077 tile reads. The published daily CSV occupies 49,183,682 bytes. [Acquisition ledger](../data/interim/stage_03_development_1999_2014/transfer/transfer_ledger.json)

| Artifact | Verified SHA-256 |
| --- | --- |
| Development basin-day CSV | `8a3f816a970fb30388fb1c4a56d3eab325a19ded134038ee435c455a9907e056` |
| QC report | `6d7b62f34bdef6f6895a75d6819585219be250839aa9d01400170f61c7bd55b7` |
| Transfer ledger | `5584fc7b5ec66e72c151373f8c5bb8c2996c41d9abd79f6107351d8c773b1a50` |

## Proposed next review

1. Build a field-level eligibility register for the candidate static attributes. Record each source version, units, spatial basis, observation period, publication date, calculation dependencies, and development missingness. Classify each attribute as eligible, descriptive only, or held for evidence. Flag time-varying land cover and regulation attributes for a vintage check. Hold full-record hydroclimate summaries until their dates and cumulative dependencies are cleared. Exclude discharge-derived attributes from unseen-basin predictors.
2. After approval of the register, join the eligible static attributes to the 30 development gauge IDs. Require exactly one attribute row per gauge and verify preservation of all daily rows, matched labels and geometry group assignments. Record missing metadata and defer any learned imputation or scaling to training partitions under an approved protocol.
3. Re-audit the joined table before Gate B review. Reconcile matched cases and continuous histories, review target gaps and high-flow support by gauge, revisit the documented outlet discrepancy and report feature exclusions and timing limitations. Freeze the approved source versions, schema and checksums for the next stage. Keep final split assignment, protected discharge access and model training for their respective approvals.
