# Stage 03 coordinate gap recovery

Master Chat accepted the cache-only consolidation and approved one archive object for the same five development gauges. The provider inventory records the path `gs://pardig_1/LR/zarr_rechunked_as_timeseries/1999_to_2023/predictions.zarr/time/c/2`, generation `1793775659876887`, and size 62,612 bytes. The hard cumulative cap is 62,612 archive bytes, including retries and partial transfers. [Accepted cache-only consolidation](stage_03_multiyear_2000_2004.md)

## Verified transfer and coordinate continuity

Recovery passed on 7 December 2026. The provider confirmed the approved generation and 62,612-byte size before transfer. Four contiguous HTTP ranges transferred 62,612 bytes, with zero unconfirmed charges. The Mac matched the body to the provider MD5 and CRC32C and verified the recorded SHA-256 and transfer ledger. All 14 rainfall tiles came from cache. [Machine-readable QC](../outputs/tables/stage_03_gap_recovery_2000_2004.json)

| Chunk boundary | Last UTC frame on left | First UTC frame on right | Interval |
| --- | --- | --- | ---: |
| `time/c/1` to `time/c/2` | 15 February 2002 08:45 | 15 February 2002 09:00 | 15 min |
| `time/c/2` to `time/c/3` | 9 September 2003 01:15 | 9 September 2003 01:30 | 15 min |

All four required chunks passed their frame-count and ordering checks. The 2000–2004 padded scope has all 175,425 expected quarter-hour frames. Rainfall integration ran only for the 572 affected dates, from 15 February 2002 through 9 September 2003. The padded extraction covered 54,945 frames.

## Recovered coverage and preservation

The recovered table has 9,135 unique basin-days, all with Daymet and all three PARDIG-LR rainfall variants, and 9,130 valid exact next-day pairs within the block. Recovery added 2,860 UTC right-endpoint and trapezoidal depths per variant and 2,855 shifted depths. The five previously verified shifted depths on 9 September 2003 matched exactly. The original consolidation retained its SHA-256. The Mac matched all source and target values outside the gap, including 2,395 rows whose derived common weather histories increased. [Recovered daily table](../data/processed/stage_03_multiyear_2000_2004_recovered.csv) · [Annual coverage](../outputs/tables/stage_03_gap_recovery_2000_2004_annual_coverage.csv)

| Continuous common history through predictor day | Eligible within-block pairs |
| --- | ---: |
| 30 days | 8,985 |
| 90 days | 8,685 |
| 180 days | 8,235 |
| 365 days | 7,310 |

Across the recovered table, the fixed local-standard window changed 3,165 depths above `1e-9` mm. Mean absolute change was 1.0454 mm, and the largest absolute change was 51.1921 mm. UTC right-endpoint and trapezoidal depths differed on 1,932 basin-days, with a maximum absolute difference of 2.0160 mm.

## Processing and restart

The full run took 11.062 s, including 1.249 s for transfer and 5.699 s for targeted extraction. Peak RSS was 322,379,776 bytes. The 14 cached rainfall tiles used 87,048,858 compressed bytes and decoded to 1,227,206,400 bytes. The recovered CSV used 2,376,906 bytes. A fresh Python process reopened all five new gauge checkpoints and matched their SHA-256 values without building replacement shards. The Mac verified the outputs and checkpoint digests and repeated the coverage, preservation and history checks. All 37 local tests passed.

## Master Chat handoff and 1999–2014 inventory

The full candidate period covers 1 January 1999 through 31 December 2014 for the same five gauges. Its padded endpoint is 1 January 2015 at 08:00 UTC. The theoretical coverage is 29,220 basin-days and 29,215 exact successor pairs. Five coordinate objects are verified in cache. The existing 14 rainfall tiles already cover these catchment footprints. [Consolidated extraction inventory](../outputs/tables/stage_03_gap_recovery_2000_2004_inventory_1999_2014.json)

| Missing coordinate key | Provider generation | Provider-reported bytes |
| --- | --- | ---: |
| `time/c/4` | `1793775659862792` | 62,612 |
| `time/c/5` | `1793775659804094` | 62,615 |
| `time/c/6` | `1793775659755588` | 62,612 |
| `time/c/8` | `1793775659797529` | 62,611 |
| `time/c/9` | `1793775659877392` | 62,613 |
| `time/c/10` | `1793775659705207` | 62,609 |
| Total | | 375,672 |

Each key is relative to `gs://pardig_1/LR/zarr_rechunked_as_timeseries/1999_to_2023/predictions.zarr/`. A further transfer requires separate approval. Preserve the recovered 2000–2004 table as the verified core and process any newly authorized intervals in resumable date blocks.

Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. The one-day lead is a retrospective calendar-label convention. Gate A remains CONDITIONAL PASS. Gate B remains PENDING.
