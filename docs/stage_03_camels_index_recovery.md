# Stage 03 CAMELS ZIP index recovery

## Approved scope and current evidence

Master Chat provisionally accepted the 30-gauge development proposal and protected candidate pool. It approved recovery of the CAMELS-US v1.2 central directory. Keep the trial limited to 1 January through 31 December 2004 for gauges `11528700`, `08271000`, `11180500`, `03237280`, and `11473900`. The trial requires separate approval.

The local search found the Stage 02 notebook and source receipts. It found no complete saved CAMELS timeseries ZIP directory or archive tail. Check for verified cached recovery artifacts and the original in-memory Colab tail before contacting the provider. A valid retained copy costs zero archive bytes. The local check matched the accepted dataset checksums, the approved trial manifest, ten existing source member receipts, and three CAMELS documentation receipts. The recovered central directory and the 25 new member pairs await Colab execution.

## Archive recovery

The release is Zenodo record `15529996`, file `basin_timeseries_v1p2_metForcing_obsFlow.zip`. The expected archive size is 3,406,626,583 bytes. The published full-archive MD5 is `8e9a466710e8270b58f01d332a87184f`. The authorized tail is bytes 3,402,432,279 through 3,406,626,582 inclusive. [Zenodo release](https://zenodo.org/records/15529996)

Before a body request, confirm the catalog file identity, exact archive size, range support and available version validators. Reserve all 4,194,304 bytes in the persistent transfer ledger before sending the only authorized archive GET. Require HTTP 206, the exact Content-Range, identity encoding and agreement with the available HEAD validators before reading. Stop at the first rejected or incomplete transfer. The full-tail request uses the entire allowance and leaves zero bytes for a retry. Record observed body bytes separately from the conservative charge.

The initial Colab preflight verified the live catalog MD5 and byte count. Zenodo HEAD returned HTTP 200 with the expected size and Last-Modified but omitted Accept-Ranges. The run stopped with zero charged bytes. The revised check uses the pinned Stage 02 receipt for the same exact range and endpoint when the live catalog and HEAD still match the archive and expose a validator. Range handling is defined for GET. The current GET still has to prove exact partial delivery in its headers before the runner reads any body. [Stage 02 receipt](../outputs/tables/stage_02_camels_pilot_audit.json) · [RFC 9110, section 14](https://www.rfc-editor.org/rfc/rfc9110.html#section-14)

Parse ZIP headers without opening any members. Check directory boundaries, entry counts, physical header offsets, unique paths and the Stage 02 count of 17,518 non-directory members. Match three documentation entries and all ten prior gauge receipts by size, CRC and the historical padded ranges. Save the binary directory, complete structured index, source evidence and SHA-256 hashes. Reopen the saved directory and reproduce the parsed metadata.

## Trial acquisition proposal

Require one CAMELS Daymet and one USGS discharge entry for each gauge, with matching HUC02 labels. Report missing and ambiguous pairs explicitly. Each planned range starts at the verified absolute ZIP local-header offset. The following physical header or the central directory provides one upper bound. The fixed 30-byte header, two unsigned 16-bit length fields, exact compressed size and any data descriptor provide a second bound. Use the smaller bound. Record exact compressed and uncompressed member sizes separately from planned range bytes. Verify local filename and extra-field lengths during any later approved member retrieval.

The 11 PARDIG objects have provider-reported compressed sizes totaling 46,472,968 bytes. The existing time-coordinate cache covers the trial through 1 January 2005 at 08:00 UTC. The combined trial cap is the sum of the bounded CAMELS ranges and the verified PARDIG object sizes. The persistent storage estimate includes extracted CAMELS members, compressed rainfall tiles, the estimated daily CSV and date-block checkpoints. The temporary index recovery transfer is accounted for separately. Exact CAMELS totals and the combined cap await the verified index.

- Cold cache. Check object identity and response headers before reading. Reserve every request against its cap. Verify hashes, CAMELS local headers, uncompressed sizes, CRC values and source schemas. Measure body bytes, wall time, peak RSS, decoded volume and persisted size.
- Warm cache. Require zero archive-body bytes and reuse verified raw data. Compare deterministic outputs and source receipts with the cold run.
- Restart. Interrupt after a verified transfer or checkpoint. Reopen by checksum and require identical final artifacts. Stop when the charged bytes leave inadequate budget. Validate 15-minute cadence, daily endpoints, area-weighted coverage, all precipitation variants, leap day and exact next-day matches.

## Scientific boundaries

The Colab geometry audit reopened the versioned native geometry at EPSG:4269. It found ring self-intersections in all 163 flagged native geometries across 151 groups. The Mac verified the report digest and matched each gauge and group to the approved screen. Keep the existing proxy-only grouping rule and provisional selection. The 52 targeted NLDI queries established 45 links within a 250 km downstream mainstem search. Unqueried pathways, pathways outside the search distance and diversions still require review. Protect the final-test candidates and their outcomes. [Native geometry audit](../outputs/tables/stage_03_camels_index_native_geometry.json)

The full-record CAMELS climate summaries are descriptors for population stratification. Predictor eligibility needs a separate temporal provenance review. All four primary experiments and all retained precipitation variants stay in scope. Gate A is CONDITIONAL PASS. Gate B is PENDING. Day t to day t+1 is a retrospective calendar-label convention. Historical observation windows and the PARDIG-LR reconstruction dependencies remain unresolved.

## Artifacts

- `data/interim/stage_03_camels_index/transfer_ledger.json` records the charged request. The binary directory, JSON index and provenance are pending.
- `outputs/tables/stage_03_camels_index_stopped.json` records the initial HEAD failure. `stage_03_camels_index_stopped_2.json` records the rejected ranged response.
- `outputs/tables/stage_03_camels_index_native_geometry.json` records the verified native validity findings. The CAMELS member inventory and exact trial proposal await index recovery.
- The recovery runner passed 58 local tests before the revised Colab attempt.

## Master Chat handoff

The initial HEAD-only preflight stopped with zero archive bytes charged. In the revised run, Colab matched the live catalog identity and size with the Stage 02 receipt. The request sent `If-Unmodified-Since: Mon, 30 Nov 2026 22:46:25 GMT` from the live HEAD validator. Zenodo replied HTTP 206, `Content-Range: bytes 3402432279-3406626582/3406626583` and `Content-Length: 4194304`. The response included `Accept-Ranges: bytes` and omitted Last-Modified and ETag. The runner closed the response before reading the body. This establishes range support and leaves version continuity between HEAD and GET unverified.

The ledger records zero observed archive body bytes, 4,194,304 bytes charged and zero authorized bytes remaining. The Mac verified the synced report and ledger checksums, and matched both accepted development dataset SHA-256 values. No archive members were opened. The protected candidates remain sealed. The native audit confirmed 163 ring self-intersections across 151 groups. Network and predictor provenance review remain pending.

The full central directory was never recovered. The required member pairs for the 25 additions, exact CAMELS trial ranges, CAMELS cap, combined cap and total persistent storage estimate remain pending. The five-gauge 2004 scope and the verified PARDIG rainfall cap of 46,472,968 bytes stand. The cold, warm and restart validation plan is retained. Resume index recovery from a verifiable retained copy or obtain a new Master Chat decision for a transfer with usable version evidence. Gate A stays CONDITIONAL PASS and Gate B stays PENDING. [Stopped report](../outputs/tables/stage_03_camels_index_stopped_2.json)
