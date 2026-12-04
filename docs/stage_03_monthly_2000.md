# Stage 03 July 2000 monthly benchmark

The approved monthly benchmark passed on 5 December 2026 for the five existing development gauges. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. The benchmark used zero new archive bytes. [Structured QC report](../outputs/tables/stage_03_monthly_2000.json) · [Daily table](../data/processed/stage_03_monthly_2000.csv)

## Coverage and pair eligibility

The two verified cached coordinate objects were `time/c/0` and `time/c/1`, with provider sizes of 66,724 and 62,611 bytes. The padded window spanned 1 July 00:00 UTC through 1 August 08:00 UTC inclusive. All 3,009 expected quarter-hour timestamps were present, with zero missing, duplicate, off-grid or out-of-order entries. The chunk boundary advanced from 24 July 16:15 UTC to 16:30 UTC. The 14 rainfall tiles and ten CAMELS files came from verified cache.

| Measure | Expected | Verified |
| --- | ---: | ---: |
| Unique July basin-days | 155 | 155 |
| Common Daymet and UTC PARDIG-LR basin-days | 155 | 155 |
| Basin-days with full shifted-window coverage | 155 | 155 |
| Valid next-day pairs entirely within July | 150 | 150 |
| Valid July 31→August 1 pairs | 5 | 5 |

All five gauges provided 31 daily rows, 30 within-July pairs and one July-to-August pair. The within-July predictors run from 1–30 July and their targets from 2–31 July. The five boundary pairs use rainfall on 31 July and cached observed discharge on 1 August. The month had zero duplicate daily keys. Each July row held 96 valid UTC right endpoints, full valid-area coverage under both day-window conventions, and usable same-day and next-day discharge. The within-July target flags were 139 `A` and 11 `A:e`. All five August 1 targets carried `A`. The Mac matched all rainfall labels, Daymet values and discharge values and flags against the saved CSV, gauge checkpoints and cached CAMELS records.

The monthly result reproduced all 15 rows of the short benchmark. The original predictor labels 23–25 July paired with 24–26 July targets. Ten pairs stayed inside the short July 23–25 window. Five used a 26 July target, one per gauge. All 15 belong to the monthly within-July count. [Short-batch review](stage_03_test_batch_2000.md#timestamp-and-alignment-evidence)

## Day-window sensitivity

Fixed local-standard midnight changed 63 of the 155 matched PARDIG-LR daily depths above the `1e-9` mm comparison tolerance. The mean absolute change was 0.6915 mm and the mean signed change was +0.0050 mm. The largest absolute change was +9.2658 mm at `03049800` on 14 July. The UTC depth was 46.4180 mm and the shifted depth was 55.6838 mm. The comparison used all matched rainfall days in the month. The calendar-label lead remains retrospective. Historical source observation windows and PARDIG-LR reconstruction dependencies remain unresolved. [Daily alignment contract](stage_03_daily_alignment.md)

## Resources and restart verification

The end-to-end runtime was 10.389 s and peak worker RSS was 183,320,576 bytes (183.3 MB). Colab created one gauge checkpoint in 2.981 s, resumed it and completed four gauges in 3.191 s, and independently rebuilt all five in 3.403 s. The resumed checkpoint for `02481510` was reused unchanged. All five final payload SHA-256 values matched the independent rebuild. The Mac verified the published CSV digest, the scope manifest and the five checkpoint digests. The daily CSV used 38,971 bytes and the checkpoints used 136,317 bytes.

Each phase processed 87,048,858 compressed rainfall bytes from local cache and decoded 1,227,206,400 bytes across the 14 tiles. The cumulative decode volume covers data processed across a phase. Peak RSS records worker memory at one time.

## Proposed next step for Master Chat

Review a cache-only January–December 2000 benchmark for the same five development gauges. The verified `time/c/0` and `time/c/1` extent covers the required padded endpoints. The proposed window tests February 29, the July chunk boundary and the December–January target pair in one run with zero new archive bytes. It has up to 1,830 basin-days and 1,825 within-year pairs, plus up to five January 1, 2001 targets reported separately. Reproduce the saved July rows and measure time-block checkpoint costs before considering broader dates. This next scope awaits Master Chat approval.
