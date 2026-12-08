# Stage 03 full-period development dataset

Master Chat accepted the recovered 2000–2004 dataset and authorized 1 January 1999 through 31 December 2014 for the same five development gauges. The expected 5,844 calendar days yield 29,220 basin-days and up to 29,215 within-period next-day pairs. Actual weather coverage and discharge quality determine pair eligibility. [Verified recovered baseline](stage_03_gap_recovery_2000_2004.md)

## Acquisition scope

| Coordinate object | Provider generation | Bytes |
| --- | --- | ---: |
| `time/c/4` | `1793775659862792` | 62,612 |
| `time/c/5` | `1793775659804094` | 62,615 |
| `time/c/6` | `1793775659755588` | 62,612 |
| `time/c/8` | `1793775659797529` | 62,611 |
| `time/c/9` | `1793775659877392` | 62,613 |
| `time/c/10` | `1793775659705207` | 62,609 |
| Hard cumulative cap | | 375,672 |

These were the only new objects retrieved under `gs://pardig_1/LR/zarr_rechunked_as_timeseries/1999_to_2023/predictions.zarr/`. Colab checked all six live generations and sizes before transfer. It pinned each range request to its verified generation, reserved it in the transfer ledger and checked each complete body against its provider MD5 and CRC32C. The 24 completed ranges used exactly 375,672 archive bytes, with zero unconfirmed charges. The five existing coordinate objects and 14 rainfall tiles came from cache. [Completed coordinate inventory](../outputs/tables/stage_03_full_period_1999_2014_coordinate_inventory.json) · [Transfer ledger](../data/interim/stage_03_full_period_1999_2014/transfer/transfer_ledger.json)

## Coverage and source gaps

The run passed with source gaps on 8 December 2026. All 29,220 basin-days are unique, with complete common Daymet weather and all three PARDIG-LR rainfall variants. The 28,975 eligible next-day pairs represent 99.18% of the 29,215 within-period possibilities. All 240 exclusions have missing discharge at the exact successor date. All 40 leap-day joins and all 75 internal year-boundary joins are eligible. The five 31 December 2014 predictor rows have targets outside the period. [Full-period dataset](../data/processed/stage_03_full_period_1999_2014.csv) · [Machine-readable QC](../outputs/tables/stage_03_full_period_1999_2014.json)

| Catchment | 2014 missing discharge dates, inclusive | Missing days | Eligible next-day pairs |
| --- | --- | ---: | ---: |
| `02481510` | 8 October to 31 December | 85 | 5,758 |
| `03049800` | 30 October to 31 December | 63 | 5,780 |
| `06623800` | 1 October to 31 December | 92 | 5,751 |
| `09447800` | None | 0 | 5,843 |
| `12043000` | None | 0 | 5,843 |

The dataset retains the 240 source `M` flags and null discharge values. Eligible targets carry 26,041 `A` and 2,934 `A:e` flags. Preserve these flags for later scoring choices. [Annual coverage](../outputs/tables/stage_03_full_period_1999_2014_annual_coverage.csv) · [Catchment coverage](../outputs/tables/stage_03_full_period_1999_2014_catchment_coverage.csv)

| Continuous common history through predictor day | Eligible within-period pairs |
| --- | ---: |
| 30 days | 28,830 |
| 90 days | 28,530 |
| 180 days | 28,080 |
| 365 days | 27,155 |

## Day-window and integration sensitivity

The fixed local-standard day changed 10,469 of 29,220 daily depths above `1e-9` mm. The mean absolute difference was 1.095 mm. The largest difference was 62.453 mm at `02481510` on 26 March 2009, when the UTC depth was 41.227 mm and the shifted depth was 103.680 mm. UTC right-endpoint and trapezoidal integration differed on 6,452 basin-days, with a maximum absolute difference of 2.952 mm.

The mean absolute day-window difference was 1.054 mm for 1999–2007 and 1.148 mm for 2008–2014. It was 16.044 mm for the 123 basin-days with UTC rainfall at or above 50 mm and 0.109 mm for UTC-dry basin-days. The fixed-bin summaries preserve rainfall extremes and explicitly record missing UTC depths. The analysis also reports catchment, year, and DJF, MAM, JJA and SON results. The era comparison is descriptive. [Stratified sensitivity statistics](../outputs/tables/stage_03_full_period_1999_2014_sensitivity.csv)

## Preservation, processing and restart

Colab verified all ten archive seams and 561,057 padded quarter-hour timestamps from 1 January 1999 00:00 UTC through 1 January 2015 08:00 UTC. It integrated 20,085 new basin-days across 1999 and 2005–2014. All source weather and discharge values in the 9,135-row recovered 2000–2004 core stayed fixed. Derived history counts now include 1999, and five end-of-2004 predictors gain eligibility through their exact 1 January 2005 targets. The separate recovered CSV retained its checksum.

The full run took 81.761 s, including 3.544 s for transfer, with a peak RSS of 301,064,192 bytes. The 11 yearly blocks read 957,537,438 compressed rainfall bytes from cache and decoded 13,499,270,400 bytes across the run. The daily CSV used 7,743,211 bytes and the 55 checkpoints used 4,896,836 bytes. A fresh process reopened all 55 checksummed gauge-year checkpoints. The Mac verified each object, ledger range and checkpoint, reproduced the published table and diagnostics, and matched the discharge values, flags and gaps to their cached CAMELS files. All 43 local tests passed.

Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. The one-day lead is a retrospective calendar-label convention. Gate A remains CONDITIONAL PASS. Gate B remains PENDING.

## Proposed catchment expansion

Request approval for a metadata-only screen of the 671 CAMELS gauge IDs already linked to the cached topography and full-resolution geometry. Aim for 30 development gauges including the five already inspected. Select up to 25 additions from geographic and meteorological descriptors. Balance wet maritime, snow-dominated mountain, semi-arid, humid lowland, and continental or mixed-season regimes. Spread the sample across drainage areas, elevations and regions. Use climate attributes for stratification. Keep discharge values and discharge-derived attributes outside selection. This cohort would support a broader development feasibility check. [CAMELS source and geometry checks](stage_02_feasibility.md#024-five-basin-development-pilot-plan)

Check downstream network connectivity and outlet locations to identify nested catchments. Measure polygon overlap relative to the smaller catchment to flag boundary disagreements and partial overlap. Keep connected groups of materially overlapping or nested basins together through split assignment. A group connected to an already inspected gauge stays on the development side. Record the candidate IDs, group membership, screening rationale, and protected final-test groups before opening additional discharge. Keep final-test outcomes sealed until the evaluation rules and model configurations are frozen. [Draft split rules](stage_01_protocol.md#draft-split-rules)

Verify each candidate's footprint version, projection, area, and 0.1° grid intersections. Use the current equal-area weighting check, with covered area within 0.1% of the basin area before normalization. Report intersected cells and the largest cell weight, particularly for small, steep, or coastal basins. On any later approved pilot, check observed frame validity and valid area separately from geometric coverage. Deduplicate the proposed rainfall tile keys across basins and subtract checksum-verified cached keys. Verify provider generations and sizes before requesting a distinct acquisition cap. Obtain exact CAMELS ZIP member sizes for the selected development gauges in the same preflight.

| Planning quantity for 30 development gauges | Estimate or known requirement |
| --- | ---: |
| Nominal basin-days | 175,320 |
| Unique rainfall tiles using the measured five-gauge density | 84 |
| Additional tiles after the 14 cached tiles | About 70 |
| Additional compressed rainfall transfer at the pilot mean | About 435 MB |
| Cumulative decode for 70 added tiles over 16 annual blocks | About 98 GB |
| Combined daily CSV at the observed size per basin-day | About 46 MB |
| Additional time-coordinate objects for the same period and grid | 0 |

These estimates use 14 unique tiles per five gauges, a measured mean of 6.22 MB compressed per tile and 87,657,600 decoded bytes per tile. Actual tile sharing, catchment area, compressed sizes and CAMELS member costs depend on the approved manifest. Keep the 2000–2004 and 1999–2014 outputs as reference checkpoints. If the metadata screen is approved and accepted, request a separate one-year trial on five new development gauges, ideally one in each stratum. Measure cold transfer, cached rerun, annual reduction time, scratch use, and peak memory before scaling to the remaining development gauges. Process one tile and date block at a time with restartable checkpoints. [Measured pilot sizing basis](stage_02_feasibility.md#028-stage-03-resource-scenarios)
