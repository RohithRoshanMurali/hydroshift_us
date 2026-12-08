# Stage 03 calendar-year 2000 benchmark

The approved cache-only benchmark passed on 7 December 2026 for development gauges `02481510`, `03049800`, `06623800`, `09447800`, and `12043000`. Colab used zero archive downloads. [QC report](../outputs/tables/stage_03_annual_2000.json) · [Daily table](../data/processed/stage_03_annual_2000.csv)

## Coverage and exact-date joins

| Check | Expected | Verified |
| --- | ---: | ---: |
| Quarter-hour timestamps in the padded window | 35,265 | 35,265 |
| Unique basin-days labeled in 2000 | 1,830 | 1,830 |
| Basin-days with Daymet, all three PARDIG-LR depths and observed discharge | 1,830 | 1,830 |
| Common next-day pairs entirely within 2000, including shifted rainfall coverage | 1,825 | 1,825 |
| 31 December 1999 to 1 January 2000 pairs | 5 | 5 |
| 31 December 2000 to 1 January 2001 pairs | 5 | 5 |
| February 29 basin-days | 5 | 5 |
| 28 February to 29 February and 29 February to 1 March pairs | 10 | 10 |
| Reproduced July monthly basin-days | 155 | 155 |

The padded window ran from 31 December 1999 00:00 UTC through 1 January 2001 08:00 UTC. The verified `time/c/0` and `time/c/1` chunks joined at 24 July 2000, from 16:15 to 16:30 UTC. Colab found zero missing, duplicate, unexpected, or out-of-order timestamps and zero duplicate daily keys. Each gauge contributed 366 published basin-days and 365 within-year pairs. The incoming pair uses 31 December 1999 as a separate boundary diagnostic. Each outgoing pair uses the exact 1 January 2001 discharge record.

The Mac matched all Daymet and discharge values and flags to the cached source files, including each exact same-gauge successor. Annual observations carried 1,612 `A` and 218 `A:e` flags. Within-year targets carried 1,609 `A` and 216 `A:e` flags. Each year edge had three `A` and two `A:e` targets. All ten leap-day joins had `A` targets.

## Rainfall sensitivity

Fixed local-standard midnight changed 602 of 1,830 PARDIG-LR daily depths above the `1e-9` mm tolerance. The mean absolute change was 1.0014 mm. The mean signed change was −0.00065 mm. The largest absolute change was 29.9123 mm at gauge `12043000` on 12 June, from 38.9932 mm on the UTC day to 9.0809 mm on the shifted day. UTC right-endpoint and trapezoidal integration differed on 328 basin-days, with a maximum absolute difference of 1.9141 mm.

The UTC right-endpoint baseline and fixed local-standard sensitivity follow the Stage 03 daily alignment contract. Prediction uses retrospective calendar labels at a nominal one-day lead. Historical source observation windows and PARDIG-LR reconstruction dependencies remain unresolved. [Daily alignment contract](stage_03_daily_alignment.md)

## Resources and restart

| Phase | Wall time (s) | Checkpoint result |
| --- | ---: | --- |
| Initial checkpoint | 23.686 | Wrote five gauge shards for the first date block |
| Resume | 5.605 | Reused five shards and wrote 15 |
| Independent rebuild | 8.087 | Matched all 20 payload SHA-256 values |
| End to end | 52.130 | Published the annual table and QC report |

Peak worker RSS was 255,217,664 bytes. Per phase, Colab reused 14 rainfall tiles, two time-coordinate objects, and ten CAMELS files. Each phase read 87,048,858 compressed rainfall bytes for decoding and decoded 1,227,206,400 bytes. The timing table reflects one run with separate worker processes.

The annual CSV used 447,166 bytes and the 20 checkpoints used 1,579,389 bytes. The Mac matched the CSV, source manifest, and all checkpoint digests to the Colab receipts. All 26 local tests passed.

## Master Chat handoff

The bounded calendar-year 2000 benchmark is complete. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. Review the 2000 and 2004 evidence and decide whether to authorize a multi-year extension for the same five gauges. Bring an exact coordinate-object list and a byte cap to that decision. Wider extraction, modeling, final test access, and Stage 04 require separate approval. [2004 benchmark](stage_03_benchmark_2004.md)
