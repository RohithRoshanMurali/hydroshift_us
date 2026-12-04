# Stage 03 July 2000 test batch

The approved 23–25 July 2000 batch passed for all five development gauges. The study remains retrospective. The one-day lead is an exact calendar-label join. Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. [Structured QC report](../outputs/tables/stage_03_test_batch_2000.json)

## Transfer and cache evidence

| Object | Pinned generation | Archive bytes | Completed ranges |
| --- | --- | ---: | ---: |
| `time/c/0` | `1793775659859554` | 66,724 | 5 |
| `time/c/1` | `1793775659896701` | 62,611 | 4 |
| Total | | 129,335 | 9 |

The observed and charged bytes matched the approved cumulative cap of 129,335 bytes. All nine ranges were contiguous and completed without retries, partial transfers, or unconfirmed charges. Local verification matched both objects to their saved SHA-256 and provider MD5 and CRC32C. All 14 rainfall tiles and ten CAMELS source files came from the verified cache. Colab measured 0.911 s for transfer, 1.991 s for QC, and 5.005 s end to end. Peak memory was 232.3 MB. [Transfer ledger](../data/interim/stage_03_test_batch_2000/transfer_ledger.json) · [Approved inventory](../outputs/tables/stage_03_tile_inventory.json)

## Timestamp and alignment evidence

Each time object contained 54,786 expected quarter-hour timestamps. The first object ends at 24 July 2000 16:15 UTC. The second starts at 16:30 UTC. The padded batch window covered all 321 expected frames from 23 July 00:00 UTC through 26 July 08:00 UTC inclusive. There were zero missing, duplicate, off-grid or out-of-order timestamps.

All 15 expected daily rows were present. Each UTC day had 96 valid right endpoints. Both the UTC baseline and the fixed local-standard window had full valid-area coverage. The saved UTC right-endpoint, trapezoidal and shifted depths were finite and nonnegative. Local verification matched the published Daymet labels and values and the exact next-day observed discharge values and quality flags to the cached CAMELS source files. All 15 targets carried flag `A`. [Daily table](../data/processed/stage_03_test_batch_2000.csv)

The 15 pairs use predictor labels 23–25 July and target labels 24–26 July. Across the five gauges, 23→24 July and 24→25 July each contribute five pairs, for ten pairs entirely inside the short batch. The five 25→26 July pairs use cached CAMELS discharge on 26 July. Their targets fall outside the short predictor window.

| Development gauge | Expected basin-days | Verified basin-days | Valid common next-day pairs |
| --- | ---: | ---: | ---: |
| `02481510` | 3 | 3 | 3 |
| `03049800` | 3 | 3 | 3 |
| `06623800` | 3 | 3 | 3 |
| `09447800` | 3 | 3 | 3 |
| `12043000` | 3 | 3 | 3 |
| Total | 15 | 15 | 15 |

## Wider extraction proposal

For Master Chat review, keep the first expansion on these same five development gauges. Specify the next date block and its padded UTC endpoints, then derive the exact coordinate-object allowlist from those endpoints. Four of the 11 coordinate chunks for the nominal 1999–2014 period are now verified in cache. The seven remaining objects are `time/c/2`, `time/c/4`, `time/c/5`, `time/c/6`, `time/c/8`, `time/c/9`, and `time/c/10`. Earlier provider metadata lists 438,284 compressed bytes in total. Recheck sizes and generations when setting each new cap.

Use a separate approved manifest and cumulative byte ledger for each batch. Reuse the 14 verified rainfall tiles, process bounded time blocks, and checkpoint the provenance and output hashes so each completed block stays reusable after interruption. Verify cadence across each object boundary, complete basin-area coverage and exact successor-date discharge joins before combining blocks. Use the 2004 and July 2000 runs as regression checks. This proposal awaits Master Chat approval before wider extraction or model training. [Selection and scope](stage_03_tile_inventory.md) · [2004 benchmark](stage_03_benchmark_2004.md)
