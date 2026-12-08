# Stage 03 five-gauge calendar-year 2004 expansion trial

## Scope and acquisition controls

The five authorized development gauges are 11528700, 08271000, 11180500, 03237280 and 11473900. The daily table covers the 366 calendar labels in 2004. Its theoretical counts are 1,830 basin-days and 1,825 nominal next-day pairs within the year. The exact 11 PARDIG keys and ten CAMELS members are pinned through the verified trial proposal and screened geometry records. [Verified trial proposal](../data/interim/stage_03_camels_full_archive_attempt_2/trial_proposal.json)

The transfer runner requires a generation-pinned provider HEAD with the expected compressed size, MD5 and CRC32C before reading an uncached body. It reserves the full object size before the GET and records observed bytes. It rejects unexpected generations, framing, encodings, redirects and checksums. Existing bodies are reused only after verifying both provider checksums. The total archive-body cap is 46,472,968 bytes. An incomplete reserved transfer cannot be retried if its remaining authorized budget is insufficient. The only relevant coordinate chunk is the previously verified `time/c/3`. The runner decodes and compares every value of that cached chunk with the expected grid and checks the 35,169 required quarter-hour frames from 1 January 2004 00:00 UTC through 1 January 2005 08:00 UTC.

CAMELS member paths and ZIP headers must match the approved index. The runner checks the promoted archive checksum, opens only the ten listed members, checks their decoded sizes and CRC32, records SHA-256 digests and saves verbatim source bytes. It verifies read-back and preserves the previously accepted daily tables, manifests and transfer receipts. The complete archive is opened read-only and its size, modification time and inode are checked after processing.

## Scientific checks

The runner reopens only the five authorized native CAMELS footprints, validates their identities and geometry and recomputes the frozen PARDIG grid intersections. It reports outlet containment and distance to the CAMELS polygon as geometric evidence. Independent outlet reach and geometry corroboration remain unresolved. It preserves the screened weights, reports geometric grid coverage separately and records daily minimum observed valid rainfall area and complete UTC right-endpoint frames. The dominant-cell comparison is diagnostic only and has no bearing on convention selection or population. [Screened geometry](../outputs/tables/stage_03_catchment_screen_grid_coverage.json)

The station-label sensitivity uses fixed UTC−8 for the three California sites, UTC−7 for the New Mexico site and UTC−5 for the Ohio site. The runner checks the standard offsets using the January and July 2004 IANA zone rules and removes daylight saving offsets. This defines PARDIG sensitivity windows without resolving the CAMELS publication windows. [South Fork Trinity](https://waterdata.usgs.gov/monitoring-location/USGS-11528700/) · [Rio Lucero](https://waterdata.usgs.gov/monitoring-location/USGS-08271000/) · [Dry Creek](https://waterdata.usgs.gov/monitoring-location/USGS-11180500/) · [Upper Twin Creek](https://waterqualitydata.us/beta/provider/NWIS/USGS-OH/USGS-03237280/) · [Middle Fork Eel](https://waterdata.usgs.gov/monitoring-location/USGS-11473900/)

The three PARDIG depth variants retain the established UTC right-endpoint and trapezoidal integrations and the right-endpoint fixed local-standard window. Source instantaneous rates are converted from metres per hour to millimetres per hour before integration. The runner records complete weather inputs, source Daymet hours, discharge flags and missingness, and strict eligible pairs separately for each variant and their common subset. Target dates are exactly the next calendar label and only within 2004. Missing targets never jump to a later observation. The report includes per-gauge boundary and integration sensitivities, per-field Daymet coverage and spatial-resolution diagnostics.

## Benchmark and handoff

A fresh worker commits the first gauge, validates the checkpoint and exits with the expected interruption code. A second process reopens that checkpoint and completes the other four gauges. A third process independently rebuilds every gauge from verified cached source bytes in a separate checkpoint directory. The resumed and warm CSV bytes and every checkpoint digest must match before publication. The report records cold acquisition, local extraction, phase wall times, peak RSS, actual body bytes, compressed and decoded input volumes, benchmark working storage, staging size, persistent cache storage and artifact digests.

The consolidated expansion proposal reuses the five accepted full-period development tables and the five trial gauge-years. It would extend the original 25 additions to the 1999–2014 period under a separate approval. If the trial caches all eleven tiles, the remaining external plan consists of 57 rainfall objects totaling 272,930,886 bytes and zero external CAMELS or coordinate bytes. Forty further CAMELS members are available from the verified local archive and total 22,803,520 decoded bytes. The pinned grid inventory implies 1,077 remaining tile-year decompressions when batching missing years and excluding the five approved trial gauge-years. The run will derive timing and storage projections from measured trial benchmarks.

Gate A is CONDITIONAL PASS. Gate B is PENDING. All four primary experiments and retrospective timing limitations remain in force. The 624-group baseline and 181 geometry holds remain frozen following the NLDI HTTP failures. Trial scope contains no new NLDI work, protected outcomes or model training.

## Verified results

The trial passed for all five gauges. Daymet supplied all seven reported fields on all 1,830 basin-days. The discharge records included 1,652 `A` and 178 `A:e` flags, with complete daily availability. All 1,825 within-year next-day pairs were eligible individually and jointly under the three rainfall conventions. The five leap-day rows were retained. The December 31 rows have no within-year successor. [Daily CSV](../data/processed/stage_03_expansion_trial_2004.csv) · [Full report](../outputs/tables/stage_03_expansion_trial_2004.json)

| Gauge | Complete Daymet days | Discharge days | A / A:e | Eligible pairs | PARDIG cells | Largest cell weight | Dominant-cell maximum daily difference from basin-weighted UTC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 11528700 | 366 | 366 | 366 / 0 | 365 | 35 | 4.75% | 4.220 mm |
| 08271000 | 366 | 366 | 238 / 128 | 365 | 3 | 60.29% | 0.988 mm |
| 11180500 | 366 | 366 | 336 / 30 | 365 | 2 | 98.02% | 0.070 mm |
| 03237280 | 366 | 366 | 351 / 15 | 365 | 3 | 53.33% | 2.143 mm |
| 11473900 | 366 | 366 | 361 / 5 | 365 | 35 | 4.94% | 8.039 mm |

The five published outlet coordinates fell inside their native footprints. Geometric intersections covered each polygon to numerical precision. All selected cell observations across the 35,169 padded quarter-hour frames were valid. Observed daily minimum valid rainfall area was 100% in both UTC and local windows for all five gauges. At gauge 11180500, two cells intersect a 27.03 km² basin and one cell supplies 98.02% of the weight. The effective weighted cell count is 1.04. The resulting basin series has limited information about within-basin rainfall variability.

Fixed local-standard versus UTC right-endpoint integration changed 477 of 1,830 depths above the 10⁻⁹ mm tolerance. Mean absolute change was 0.700 mm. The largest absolute daily change was 30.942 mm at 03237280 on 5 March 2004. UTC right-endpoint versus trapezoidal integration changed 280 depths with a maximum difference of 1.962 mm. These diagnostics do not select an aggregation convention or establish operational timing.

The cold transfer and checksum checks took 85.76 s for 46,472,968 external bytes. The measured cold path through the interrupted and resumed phases took 94.75 s. The full verification elapsed time was 128.22 s, including archive verification and the independent warm rebuild. The warm rebuild took 4.85 s, used zero external bytes and decoded 964,233,600 rainfall bytes from 46,472,968 compressed bytes. The peak process RSS was 901,648,384 bytes. The largest staged file was 6,317,849 bytes and the benchmark working directory occupied 5,957,901 bytes. Persistent inputs include 46,472,968 rainfall bytes and 5,743,353 decoded CAMELS bytes. The principal CSV is 504,668 bytes. Both sets of saved gauge checkpoints together use 4,919,216 bytes.

The interrupted worker committed 11528700 and exited with code 75. The resumed worker reused that checkpoint and built the other four. The independent warm worker rebuilt all five. The Mac matched the digests of the two CSVs, the published CSV and the five checkpoint pairs, then rebuilt the published CSV, coverage and sensitivity from the saved checkpoints. It also verified the ten local CAMELS source bytes and all eleven received tile checksums against their recorded receipts. The display raised a key error after the dataset and report were saved. The formatter now uses the report's aggregate coverage field. All 77 local tests passed. The saved run was not repeated.

| Artifact | SHA-256 |
| --- | --- |
| Published daily CSV | `1a3871fc6219848ed493861d615f29a36ce27bfc530c251dfa94d47b48151b21` |
| Full report | `8cdf38e27d0b04e86b50a7bdbc090efe9e08816444c9dfd167b7dcdb5e4bf876` |
| Transfer ledger | `f29cb0ea8cfc2e18c52e4fa56bd9212c869dfc03876e2cd899d39d071335a45e` |

### Updated 30-gauge proposal

The 1999–2014 plan would build 144,270 remaining basin-days out of a 175,320-basin-day calendar. It reuses 25 rainfall tiles and proposes 57 external rainfall objects totaling 272,930,886 bytes. Forty further CAMELS members already reside in the verified local archive and total 22,803,520 decoded bytes. The plan needs no new coordinate objects. Its 1,077 remaining tile-year decompressions imply 94,407,235,200 decoded rainfall bytes of processing. Scaling the measured trial by volume estimates 503.6 s for acquisition and 474.9 s for a warm rebuild. These estimates omit runtime variability and differences in basin size and tile overlap. Estimated remaining daily tables and checkpoints are 39,786,040 and 193,905,818 bytes, respectively. The full report contains the proposed keys and processing order. No wider expansion is authorized.
