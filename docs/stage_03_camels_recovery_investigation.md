# Stage 03 CAMELS recovery investigation

## Retained index search

No verified ZIP central directory, complete member index or retained archive tail was recovered. The search covered the authorized workspace, ignored raw and interim paths, tracked history, Stage 02 and Stage 03 notebook outputs, archive receipts and pilot extraction artifacts. Stage 02 notebook cell 1 retained the tail in runtime memory. Its saved output records the exact range and a count of 17,518 non-directory members. It carries neither the directory bytes nor the full entry metadata. The separate cached `basin_set_full_res.zip` contains basin geometries.

The Stage 02 pilot receipt and 13 member receipts remain usable as independent checks. The pilot receipt names the same Zenodo release, file and range. Its SHA-256 is `c963bdeef7982afe3188e26099d841ebd973a4056ca90ed53968aeea7466d699`. The 13 member receipts cover the five established Daymet and USGS pairs and three documentation entries. They cannot establish membership or offsets for the 25 additions. The two accepted development dataset checksums and the stopped transfer ledger checksum matched their recorded values. [Stage 02 receipt](../outputs/tables/stage_02_camels_pilot_audit.json) · [Transfer ledger](../data/interim/stage_03_camels_index/transfer_ledger.json)

## Official routes and version evidence

NSF NCAR directs users to DOI `10.5065/D6MW2F4D`. The DOI redirected to published Zenodo record `15529996`. The record API reported revision 6. The file metadata API reported `basin_timeseries_v1p2_metForcing_obsFlow.zip`, exactly **3,406,626,583 bytes**, with the published MD5 `8e9a466710e8270b58f01d332a87184f`. The file ID is `c0e9d42c-1e36-40a5-b8c3-78c444f26526`. The file version ID is `35cd9aed-7587-44b2-aad1-157e3296a5ec`. The bucket ID is `e8610151-2ad9-4dba-8484-020f574deebe`. These values establish the catalog identity. The inquiry did not verify how the serving route binds a ranged representation to that file version. [NSF NCAR dataset downloads](https://ral.ucar.edu/dataset/camels-catchment-attributes-and-meteorology-large-sample-studies-dataset-downloads) · [Zenodo release](https://zenodo.org/records/15529996) · [File metadata](https://zenodo.org/api/records/15529996/files/basin_timeseries_v1p2_metForcing_obsFlow.zip)

| Route | Metadata-only result | Effect on recovery |
| --- | --- | --- |
| Zenodo record download | HEAD returned 200, exact total size and `Last-Modified: Mon, 30 Nov 2026 22:46:25 GMT`. It omitted ETag. The previous authorized ranged GET returned the exact 206 and omitted both Last-Modified and ETag. | Range delivery was demonstrated. Version continuity across HEAD and ranged GET remains unverified. |
| Zenodo file API `links.content` | HEAD returned 200 at the listed origin without redirect. Size and Last-Modified agreed with the record download. It omitted ETag. | Candidate official endpoint. Its ranged GET behavior remains unverified. |
| Zenodo bucket API `/api/files/<bucket>/<filename>` | HEAD returned 200 at the listed origin without redirect. Valid and nonexistent UUID values supplied as `versionId` both returned 200 with the same archive headers. | Invenio documents version selection for GET. The HEAD controls do not establish version selection on this deployment. |
| Zenodo archive `/container` metadata | HEAD returned 403. Stage 02 recorded 403 for the member-list request. | Member listing unavailable through the observed route. |
| UCAR legacy CAMELS file link | HEAD returned 404. The current NCAR resource links to the DOI and the DOI redirects to Zenodo. | No independent NCAR mirror of this exact ZIP was verified. |

The tested Zenodo download, file content and bucket routes each returned 200 to HEAD with a deliberately stale `If-Unmodified-Since` and a deliberately nonmatching `If-Match`. They also returned 200 with the current modification date. These controls establish the observed HEAD behavior. Conditional ranged GET on the alternative routes remains unverified. Zenodo documents file versioning and published checksums. Keep the file and version IDs pinned with the checksum because the catalog and content response serve different roles. [Invenio-Files-REST version retrieval](https://invenio-files-rest.readthedocs.io/en/latest/usage.html) · [Zenodo preservation policy](https://about.zenodo.org/policies/) · [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110.html) · [Observed metadata and headers](../outputs/tables/stage_03_camels_recovery_investigation.json)

## Verification contract and requested budget

1. Require independent evidence from an official route that it serves the pinned version. Prefer a strong ETag consistent across HEAD and partial delivery and a verified `If-Match` precondition. An equivalent provider-documented version binding must identify the exact immutable object on the serving route and demonstrate that a nonexistent version is rejected. Record the full approved origin and any allowed final URL. The existing HEAD probes do not qualify either route.
2. Immediately before an approved attempt, recheck the published record, exact name, published MD5, archive length and provider file/version IDs. Keep the existing Last-Modified check wherever that validator is part of the route contract. Reject conflicting or missing required version evidence and unapproved redirects before reading bytes.
3. If Master Chat grants fresh authorization and the route qualifies, reserve the exact **4,194,304 archive bytes** in a new authorization ledger. Request **one** inclusive range, **3,402,432,279–3,406,626,582**. This is the previously demonstrated sufficient range. Read only after HTTP 206 confirms the exact Content-Range and total archive size, the expected length or bounded framing, identity encoding and the required version evidence. If any condition, framing or integrity check fails, stop. This ceiling provides zero bytes for retries or other ranges.
4. Verify ZIP directory and EOCD structure, 17,518 non-directory entries, 13 independent member receipts, CRC values and offset bounds. Save the directory and complete metadata index with SHA-256 digests and the response provenance. The published MD5 identifies the archive in the provider catalog. A tail-only receipt does not reproduce that full-file digest. Resolve the 25 additions and produce the five-gauge 2004 range and storage proposal only after index verification.

The previous authorization remains exhausted at 4,194,304 charged bytes and zero observed bytes. The current archive-body budget is zero. The requested 4,194,304 bytes are conditional on both a qualified route and fresh approval. The 11 verified PARDIG trial tiles total 46,472,968 bytes. CAMELS member pairs, exact CAMELS trial ranges, the combined cap and persistent storage remain pending. No trial or protected outcomes were accessed.

## Native geometry exclusions

The audit covers all 671 linked catchments. Denominators below include every gauge in the named category. Area comes from the `area_geospa_fabric` metadata field. The area bands are descriptive, with the lower bound included and the upper bound excluded. Existing proxy-only grouping, eligibility and protection remain in force.

| Geographic zone | Failures / catchments | Failure rate |
| --- | ---: | ---: |
| Atlantic East | 17 / 86 | 19.8% |
| Central East North | 30 / 108 | 27.8% |
| Central East South | 15 / 100 | 15.0% |
| Central Plains | 65 / 154 | 42.2% |
| Intermountain North | 14 / 93 | 15.1% |
| Intermountain South | 6 / 34 | 17.6% |
| Pacific West | 16 / 96 | 16.7% |

| Hydroclimatic stratum | Failures / catchments | Failure rate |
| --- | ---: | ---: |
| Wet maritime | 10 / 55 | 18.2% |
| Snow-dominated mountain | 8 / 85 | 9.4% |
| Semi-arid | 41 / 89 | 46.1% |
| Humid lowland | 19 / 70 | 27.1% |
| Continental or mixed-season | 85 / 372 | 22.8% |

| Drainage area (km²) | Failures / catchments | Failure rate |
| --- | ---: | ---: |
| Under 100 | 10 / 135 | 7.4% |
| 100 to under 500 | 37 / 285 | 13.0% |
| 500 to under 1,000 | 50 / 114 | 43.9% |
| 1,000 and above | 66 / 137 | 48.2% |

Ring self-intersections affected **163 of 671 gauges (24.3%)** across **151 groups**. Eighteen gauges with valid native geometry also remain held through group membership. Median drainage area was 831.39 km² for the failed footprints and 249.85 km² for valid footprints. The exclusions reduce representation of larger, semi-arid and Central Plains catchments in the eligible pool. The proportions are descriptive. Area, climate and geography overlap, so separate effects and impacts on model performance remain unresolved. Any repair or admission requires separate scientific review. [Structured geometry summary](../outputs/tables/stage_03_camels_geometry_exclusions.json)

Gate A remains CONDITIONAL PASS. Gate B remains PENDING. The study retains the retrospective calendar-label one-day lead and the unresolved historical observation windows and reconstruction dependencies.
