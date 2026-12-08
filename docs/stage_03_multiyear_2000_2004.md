# Stage 03 cache-only 2000–2004 extension

Master Chat accepted the 2000 annual benchmark and approved cache-only assembly for the same five development gauges. The scope contains 1,827 Gregorian dates, 9,135 basin-days, and 9,130 possible same-gauge successor pairs entirely within the block. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. [Annual 2000 benchmark](stage_03_annual_2000.md)

## Verified coverage

The cache-only consolidation passed with coverage gaps on 7 December 2026. All 9,135 unique basin-day rows have Daymet weather and usable discharge. The UTC right-endpoint and trapezoidal variants each cover 6,275 basin-days. The fixed local-standard variant covers 6,280. There are 6,270 common next-day pairs inside the block. [Daily table](../data/processed/stage_03_multiyear_2000_2004.csv) · [Machine-readable QC](../outputs/tables/stage_03_multiyear_2000_2004.json)

| Predictor year | Basin-days | All rainfall variants present | Eligible pairs within the five-year block |
| --- | ---: | ---: | ---: |
| 2000 | 1,830 | 1,830 | 1,830 |
| 2001 | 1,825 | 1,825 | 1,825 |
| 2002 | 1,825 | 225 | 225 |
| 2003 | 1,825 | 565 | 565 |
| 2004 | 1,830 | 1,830 | 1,825 |
| Total | 9,135 | 6,275 | 6,270 |

Full-window coverage runs from 1 January 2000 through 14 February 2002 and from 10 September 2003 through 31 December 2004. The five rows labeled 9 September 2003 have shifted rainfall only. The other 2,855 basin-days in the gap have blank PARDIG depths for every variant. The five 14 February 2002 predictors pair with usable 15 February discharge despite missing 15 February PARDIG rainfall. Both labels are exactly one day apart. [Annual coverage CSV](../outputs/tables/stage_03_multiyear_2000_2004_annual_coverage.csv)

All 20 leap-day joins across 2000 and 2004 passed. Three internal year transitions had five eligible pairs each. The 2002–2003 transition had none because PARDIG predictor rainfall was unavailable. Five 31 December 2004 targets on 1 January 2005 remain in the table as boundary diagnostics outside the pair count. The 9,135 discharge observations carried 8,242 `A` and 893 `A:e` flags. The eligible targets carried 5,623 `A` and 647 `A:e` flags.

## Rainfall sensitivity and history coverage

The fixed local-standard window changed 2,152 of 6,275 matched depths above the `1e-9` mm tolerance. Mean absolute change was 1.0092 mm, and mean signed change was −0.00138 mm. The maximum absolute change was 51.1921 mm at gauge `02481510` on 26 April 2004, from 53.5353 mm UTC to 2.3433 mm shifted. UTC right-endpoint and trapezoidal integration differed on 1,279 basin-days, with a maximum absolute difference of 2.0160 mm. Sensitivity summaries group records by basin, calendar year, and meteorological season. DJF uses December from the labeled year. [Basin–year–season sensitivity CSV](../outputs/tables/stage_03_multiyear_2000_2004_sensitivity.csv)

| Continuous days through predictor label | Basin-days with common weather history | Eligible pairs with that history |
| --- | ---: | ---: |
| 30 | 5,985 | 5,980 |
| 90 | 5,385 | 5,380 |
| 180 | 4,485 | 4,480 |
| 365 | 2,635 | 2,630 |

Histories use the candidate shared Daymet fields and all rainfall variants within the five-year block. The counts reset across the uncovered period and agree with the UTC baseline history counts. No lagged values or model features were constructed.

## Cache, resources and restart

The cached coordinate objects `time/c/0`, `time/c/1`, and `time/c/3` matched provider sizes and saved checksums and total 191,950 compressed bytes. Colab checked all 54,786 timestamps in each cached object and verified the 15-minute `time/c/0` to `time/c/1` seam. The padded scope has 120,639 cached coordinate frames out of 175,425 expected. The other two seams remain pending.

The run reused 25 verified 2000 and 2004 checkpoint payloads for 3,665 basin-days, including 31 December 2003 from the 2004 boundary check. It extracted 2,615 additional basin-days, including the five shifted-only rows. The run decoded 1,227,206,400 rainfall bytes from 14 cached tiles totaling 87,048,858 compressed bytes. A fresh process reopened all ten new shards and matched their payload hashes. It built zero replacement shards. [Consolidated extraction inventory](../outputs/tables/stage_03_multiyear_2000_2004_inventory.json)

End-to-end wall time was 10.965 s and peak process RSS was 295,419,904 bytes. The daily CSV used 2,276,765 bytes and new checkpoints used 633,846 bytes. The Mac matched the output, manifest and checkpoint digests, checked exact source joins against the ten cached CAMELS files, and reproduced coverage and sensitivity totals. All 31 local tests passed. The run downloaded zero archive bytes.

## Missing coordinate object and requested limit

| Object | Provider generation | Provider-reported bytes |
| --- | --- | ---: |
| `time/c/2` | `1793775659876887` | 62,612 |

Exact object path: `gs://pardig_1/LR/zarr_rechunked_as_timeseries/1999_to_2023/predictions.zarr/time/c/2`.

The provider listing reports 62,612 missing archive bytes for this extension. The proposed later hard cap is 62,612 cumulative archive-body bytes, including any retries or partial transfers. Both adjacent chunk joins require this object for verification. The current approved budget is zero. [Provider size and checksum evidence](stage_03_tile_inventory.md#inventory-and-sizing)

## Master Chat handoff

The cache-supported work is complete. Request approval to acquire only the listed object. Pin the provider generation and checksum, record each reserved byte range in the transfer ledger, and enforce the single-object cumulative cap. Verify the two blocked seams, then fill the unavailable PARDIG intervals and preserve the rainfall values already verified. Recompute coverage, nominal pairs, and common history counts across the repaired span.

The current provider inventory shows 438,284 remaining coordinate bytes for 1999–2014 on the same five gauges, including this request. Completing the five-year block would leave six objects totaling 375,672 bytes for separate review. Process those intervals in resumable date blocks with endpoint padding and verify each seam. The current five footprints already have all 14 rainfall tiles. Before catchment expansion, define the development population and protected holdout, audit geometry and overlaps, deduplicate tile keys, and request a separate bounded acquisition based on verified object sizes.

Historical source observation windows and PARDIG-LR reconstruction dependencies remain unresolved. The one-day lead is a retrospective calendar-label convention. Gate A remains CONDITIONAL PASS. Gate B remains PENDING.
