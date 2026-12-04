# Stage 03 bounded rainfall tile inventory

The read-only inventory is complete. Gate A remains CONDITIONAL PASS and Gate B remains PENDING. The inventory retrieved zero archive-body bytes. Master Chat approved the batch separately under D22, and the [verified run](stage_03_test_batch_2000.md) passed. The [machine-readable inventory](../outputs/tables/stage_03_tile_inventory.json) records the original metadata-only decision, cache validation, exact object names, generations and byte limits.

## Development gauges and period

Retain the five gauges already reserved for development under D11. They span the pilot's range of catchment areas and hydroclimates and have verified spatial footprints and a reproducible 2004 benchmark. The batch uses these preassigned gauges and a timestamp chunk boundary chosen from the archive grid. The final test population stays outside the inventory. Locations are gauge coordinates from CAMELS. Areas are the adopted polygon areas used for rainfall weighting. [Pilot geography and dates](stage_03_daily_alignment.md) · [2004 benchmark](stage_03_benchmark_2004.md)

| Gauge | Location | Area (km²) | Selection basis | Native cells | Rainfall tile row/column pairs |
| --- | --- | ---: | --- | ---: | --- |
| `02481510` | Wolf River near Landon, Mississippi, 30.48361° N, 89.27444° W | 801.50 | Humid Southeast lowland, 4.62 mm/day mean precipitation | 18 | `241/540`, `241/541`, `242/540`, `242/541` |
| `03049800` | Little Pine Creek near Etna, Pennsylvania, 40.52035° N, 79.93811° W | 15.96 | Small eastern schema-check basin and benchmark anchor | 2 | `261/560` |
| `06623800` | Encampment River above Hog Park Creek, Wyoming, 41.02358° N, 106.82477° W | 188.70 | Snow-influenced Rocky Mountains, snow fraction proxy 0.754 | 6 | `261/506`, `262/506` |
| `09447800` | Bonita Creek near Morenci, Arizona, 32.95562° N, 109.53119° W | 777.15 | Dry Southwest, aridity 3.04 and 1.07 mm/day mean precipitation | 18 | `245/501`, `246/500`, `246/501` |
| `12043000` | Calawah River near Forks, Washington, 47.96008° N, 124.39299° W | 348.41 | Wet Pacific Northwest, 8.28 mm/day mean precipitation | 12 | `275/471`, `275/472`, `276/471`, `276/472` |

The nominal common label period is 1 January 1999 through 31 December 2014. This is a resource-planning period. Eligible dates depend on verified source coverage and exact next-day target joins. Each time-series rainfall object covers the archive's full 1999–2023 time axis for a 5-by-5 grid tile. Map the 56 intersected cell references to tile row and column by integer division by five. Deduplicate keys first within each gauge and then across gauges. The five gauge tile sets are disjoint. Each pair in the table has the key `precipitation/c/0/<row>/<col>`. [WeatherNext PARDIG guide](https://developers.google.com/weathernext/guides/pardig) · [Verified local pilot plan](../outputs/tables/stage_02_pardig_pilot_plan.json)

## Inventory and sizing

| Measure | Verified result |
| --- | ---: |
| Proposed development gauges | 5 |
| Rainfall tile references before cross-gauge deduplication | 14 |
| Unique required rainfall tiles | 14 |
| Rainfall tiles cached and verified | 14 |
| Rainfall tiles cached and requiring validation | 0 |
| Rainfall tiles missing locally | 0 |
| Rainfall tile reuse by unique object count | 100% |
| Local verified compressed rainfall storage | 87,048,858 bytes |
| Required time-coordinate objects, with final padding | 11 |
| Time-coordinate objects cached and verified | 2 |
| Time-coordinate objects missing locally | 9 |
| Required download objects with unverified remote availability or size | 0 |
| Additional compressed archive storage for the candidate period | 567,619 bytes |

The local rainfall byte counts and SHA-256 hashes matched the benchmark manifest. Time objects `time/c/3` and `time/c/7` matched their saved SHA-256 values and the provider's sizes, generations and MD5 values. The nine locally missing time objects are `time/c/0`, `time/c/1`, `time/c/2`, `time/c/4`, `time/c/5`, `time/c/6`, `time/c/8`, `time/c/9` and `time/c/10`. The provider's public object listing supplied their measured compressed sizes and generations. The 567,619-byte total is their summed compressed size. This excludes derived outputs. A daily CSV at the 2004 benchmark's observed bytes per row would use roughly 7.3 MB for the 29,220 nominal rows. Checkpoint and working storage still need a scaled measurement. [Public object metadata, page 1](https://storage.googleapis.com/storage/v1/b/pardig_1/o?prefix=LR%2Fzarr_rechunked_as_timeseries%2F1999_to_2023%2Fpredictions.zarr%2Ftime%2Fc%2F&maxResults=16&fields=nextPageToken%2Citems%28name%2Csize%2Cgeneration%2Cmd5Hash%2Ccrc32c%2CcontentEncoding%29) · [Public object metadata, page 2](https://storage.googleapis.com/storage/v1/b/pardig_1/o?prefix=LR%2Fzarr_rechunked_as_timeseries%2F1999_to_2023%2Fpredictions.zarr%2Ftime%2Fc%2F&maxResults=16&fields=nextPageToken%2Citems%28name%2Csize%2Cgeneration%2Cmd5Hash%2Ccrc32c%2CcontentEncoding%29&pageToken=CkZMUi96YXJyX3JlY2h1bmtlZF9hc190aW1lc2VyaWVzLzE5OTlfdG9fMjAyMy9wcmVkaWN0aW9ucy56YXJyL3RpbWUvYy84)

## Proposed test batch

Use the five gauges above for predictor labels 23–25 July 2000 and nominal target labels 24–26 July 2000. The batch tests the nominal boundary between time chunks at 24 July 2000 16:30 UTC. It has up to 15 basin-days. Apply the same UTC baseline and fixed local-standard sensitivity as the 2004 benchmark. The earliest sample is 23 July 00:00 UTC, including the starting endpoint for the trapezoidal check. Include the final UTC endpoint on 26 July 00:00 and eight hours of trailing padding for the westernmost fixed local-standard window. The shared padded range ends at 26 July 08:00 UTC inclusive and requires 321 timestamps. The full candidate period also requires a final endpoint through 1 January 2015 08:00 UTC. The padding stays inside the listed time object set.

The two files below are the complete requested archive allowlist. Both resolve under `gs://pardig_1/LR/zarr_rechunked_as_timeseries/1999_to_2023/predictions.zarr/`. Their exact HTTPS object URLs and provider checksums are in the [inventory JSON](../outputs/tables/stage_03_tile_inventory.json). The rainfall tiles and array metadata come from the verified cache.

| Object key | Provider generation | Compressed bytes |
| --- | --- | ---: |
| `time/c/0` | `1793775659859554` | 66,724 |
| `time/c/1` | `1793775659896701` | 62,611 |
| Expected archive payload | | 129,335 |
| Maximum requested archive payload across all attempts | | 129,335 |

The strict cap applies to archive-body bytes, including repeated ranges. HTTP headers are outside the payload count. The inventory authorization permitted zero archive-body bytes. D22 approves these exact objects up to the stated cap. The expected total assumes both objects still match the listed generations and sizes at execution.

## Proposed transfer and restart rules

1. Load the approved manifest as an exact key, generation, size and checksum allowlist. Recheck metadata and cache digests before a body request. Reuse any complete matching object. A missing rainfall tile, changed generation, changed size, unapproved object or inaccessible metadata stops the batch for review.
2. Deduplicate by bucket, object key and generation. Use one writer per object. Pin each data request to the approved generation. Require identity encoding, the expected content length and the exact content range for resumed requests. Check the unsatisfied byte interval and remaining batch balance before opening a payload stream. Read only the permitted range. [Cloud Storage object access and generation checks](https://docs.cloud.google.com/storage/docs/json_api/v1/objects/get)
3. Store partial objects and the byte ledger durably under the manifest. Reserve the requested range against the cap before transfer and log the bytes received. Resume only the unreceived suffix of a verified partial file at the same generation. Count retransmitted bytes toward the cap. If a crash leaves received bytes uncertain, charge the reserved amount until reconciled. Stop when the remaining balance falls short of the required range.
4. Verify the complete object's byte count and provider checksum, record its local SHA-256, and publish it to the cache by atomic rename. Checkpoint extracted results against the manifest and source digests. Verify dates, cadence, both window endpoints, complete basin weight coverage, unique basin-date keys and exact successor joins before accepting the batch.

The metadata listing confirms object sizes and generations. The [batch review](stage_03_test_batch_2000.md) records decoded timestamp coverage, exact target joins and resource measurements. Physical source windows and reconstruction dependencies remain unresolved. Any changes to the gauge population, final test split or wider object scope require separate review.
