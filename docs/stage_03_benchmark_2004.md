# Stage 03 cache-only 2004 benchmark

The approved benchmark passed on 4 December 2026 for five development gauges and used zero new archive bytes. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. The [QC report](../outputs/tables/stage_03_benchmark_2004.json) records the decoded coverage, exact-date joins, per-gauge sensitivity, resources and resume diagnostics. The [daily table](../data/processed/stage_03_benchmark_2004.csv) and manifest-keyed checkpoints matched their saved digests on the Mac.

## Coverage and eligibility

| Check | Expected | Verified |
| --- | ---: | ---: |
| Quarter-hour timestamps in cached `time/c/3` | 54,786 | 54,786 |
| Quarter-hour timestamps in the benchmark and boundary window | 35,361 | 35,361 |
| Unique daily rows dated in 2004 | 1,830 | 1,830 |
| Basin-days with each daily rainfall field available | 1,830 | 1,830 |
| Basin-days with usable discharge | 1,830 | 1,830 |
| Common eligible next-day pairs with both dates in 2004 | 1,825 | 1,825 |
| Common eligible pairs with shifted PARDIG-LR depth also available | 1,825 | 1,825 |
| Leap-day joins, February 28 to 29 and February 29 to March 1 | 10 | 10 |
| Adjacent-year joins, December 31 to January 1 at both year edges | 10 | 10 |

The cached time object runs from 9 September 2003 01:30 UTC to 1 April 2005 17:45 UTC. The benchmark needed 31 December 2003 00:00 UTC through 2 January 2005 08:00 UTC for all integration windows and boundary diagnostics. The required grid had zero missing, duplicate, off-grid or out-of-order timestamps. All published daily rows had 96 valid UTC right endpoints and full planned basin-area support for both day windows. The full-year build reproduced the 70 original July 2004 pilot rows.

Eligible pairs join the same gauge's exact next calendar label. They have 1,643 `A` and 182 `A:e` discharge targets. All five December 31 pairs with January 1, 2005 were usable as boundary diagnostics. They fall outside the within-2004 evaluation count. The synthetic missing-day check confirmed the join drops a pair if its exact target date is absent. The Mac checked every annual CSV row against its checkpoint and every target against the successor date in the verified checkpoint.

The [daily alignment contract](stage_03_daily_alignment.md) governs units and coverage. Native overlap weights passed the spatial check at all five gauges. Quarter-hour PARDIG-LR rates in m/h were converted to mm/h and integrated to daily depth in mm. The run checked the UTC endpoint identity for trapezoidal and right-endpoint depths. Signs and finite values passed for the decoded cell samples. Reported discharge retains the source `ft³/s` and quality flag, with `mm/day` computed using the provisional Daymet header area.

## Sensitivity to the day boundary

Fixed local-standard midnight changed PARDIG-LR depth by more than `1e-9` mm for 683 of 1,825 common eligible pairs (37.4%). The mean absolute change was 1.15 mm and the mean signed change was −0.0021 mm. On 26 April at gauge `02481510`, the depth changed from 53.54 mm under the UTC window to 2.34 mm under the shifted window. The absolute change of 51.19 mm was the largest in the benchmark. The PARDIG-LR peak date shifted at three gauges.

| Gauge | Changed depths out of 365 pairs | UTC peak date | Fixed local-standard peak date |
| --- | ---: | --- | --- |
| `02481510` | 138 | 2004-05-12 | 2004-05-12 |
| `03049800` | 131 | 2004-09-17 | 2004-09-17 |
| `06623800` | 122 | 2004-09-21 | 2004-06-29 |
| `09447800` | 117 | 2004-07-24 | 2004-07-23 |
| `12043000` | 175 | 2004-12-10 | 2004-11-24 |

Keep UTC right endpoints as the reproducible retrospective baseline and fixed local-standard midnight as a sensitivity. Both windows were compared on the same eligible records. Exact physical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. The next-day lead refers to calendar labels. Predictive correlation played no role in choosing the baseline.

## Restart and resource measurements

The first process wrote a checksum-verified checkpoint for `03049800`. A second process reused it unchanged and built four remaining gauges. A third process rebuilt all five from cached input bytes and returned identical payload digests. The Mac matched all five on-disk checkpoint checksums, the manifest and the CSV checksum to the Colab receipts.

| Phase | Wall time (s) | Peak RSS (MB) | Compressed bytes read | Cumulative bytes decoded |
| --- | ---: | ---: | ---: | ---: |
| Checkpoint first gauge | 2.498 | 241.8 | 87,048,858 | 1,227,206,400 |
| Resume remaining gauges | 6.091 | 242.4 | 87,048,858 | 1,227,206,400 |
| Independent rebuild | 4.226 | 241.8 | 87,048,858 | 1,227,206,400 |

End-to-end wall time was 14.794 seconds, including process startup, checks and publication of the benchmark files. The daily table used 455,681 bytes. The QC report used 46,677 bytes. The five checkpoints and manifest used 1,759,650 bytes combined. The phase measurements use decimal MB for memory. Cumulative decode volume describes work over all tiles in a phase.

## Handoff to Master Chat

The five-gauge cache-only 2004 benchmark passed. It verified complete within-year coverage, leap-day and year-boundary handling, and restart reproducibility. The 1,825 common pairs describe retrospective prediction at a nominal one-day lead. The 51.19 mm maximum sensitivity and the three shifted peak dates support carrying both day windows into later diagnostics. Gate A remains CONDITIONAL PASS and Gate B remains PENDING.

For a wider effort, first review a bounded development-only tile inventory and explicit byte budget. Use the measured checkpoint cost to design tile-by-time-block partials with stable manifest keys and retained endpoint and valid-area evidence. This would reduce the repeated full-tile reads observed when resuming by gauge. Validate the new reducer against the 70 pilot rows and the full-year benchmark before considering a larger cache batch. The [pilot review](stage_03_pilot_review.md) records the sizing basis and proposed batch integrity checks. The benchmark marks the end of the current authorization. Wider access, training and Stage 04 await Master Chat review.
