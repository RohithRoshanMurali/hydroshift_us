# Stage 03 metadata-only catchment population screen

Authorization covers the 671 linked CAMELS IDs, a proposed 30-gauge development population with the five existing gauges, and a proposed one-year trial on five additions. The archive-body budget for this screen is zero. The four primary experiments, retained precipitation variants and retrospective interpretation remain in force. Day-window sensitivity is a secondary analysis. Gate A remains CONDITIONAL PASS. Gate B remains PENDING.

The 8 December 2026 run completed the metadata screen with pending CAMELS ZIP directory evidence. It read zero archive-body bytes. The Mac verified the eight output file digests, reproduced the selection from the saved candidate and group records, checked the 30 grid summaries and tile budgets, and verified the two accepted dataset checksums. The screen took 45.455 s and reached 838,316,032 bytes peak RSS. All 48 local tests passed. [Machine-readable verification summary](../outputs/tables/stage_03_catchment_screen.json)

## Rules set before screening

1. Join the 671 published gauge IDs across CAMELS v2.0 topography, climate, and the full-resolution HCDN geometry. Require finite, physically admissible values for the selection descriptors and valid native and equal-area basin geometry. Require matching Daymet and USGS member names from the v1.2 ZIP index when the cached index is available. Without it, proposed new sites remain provisional. The existing five are retained. Record the reason for each failed screen. Small, steep, and coastal or near-shore candidates stay eligible if coverage and geometry pass.
2. Classify with the first matching rule in the table. These thresholds define strata for this screen. The semi-arid class is a dry-climate proxy. It uses no calibrated PET. The residual class includes continental climates and mixed seasonal regimes.

| Precedence | Stratum | Quantitative rule |
| --- | --- | --- |
| 1 | Snow-dominated mountain | Snow fraction at least 0.45 and mean elevation at least 1,200 m |
| 2 | Wet maritime | Outlet at or west of 120° W and at or north of 40° N, mean rain at least 3.5 mm/day, precipitation seasonality at most −0.20, snow fraction below 0.35 |
| 3 | Semi-arid | Mean rain at most 2 mm/day, at least 270 dry days/year, snow fraction below 0.35 |
| 4 | Humid lowland | Mean elevation at most 250 m, mean rain at least 3.4 mm/day, snow fraction below 0.10, outlet east of or at 100° W and at or south of 39° N |
| 5 | Continental or mixed-season | Remaining complete eligible descriptor records |

3. Use one connected group per new gauge. Count the five existing gauges toward the six-per-stratum target and keep their groups out of the protected pool. Within each stratum choose the candidate that maximizes its minimum distance to retained gauges in that stratum. Quantile ranks across valid descriptor records give the same scale to log drainage area, elevation, mean rain, snow fraction, seasonality, dry frequency, latitude and longitude. Break ties with SHA-256 of seed `20261208` and the gauge ID. If a stratum cannot reach six, allocate remaining slots to underrepresented strata with eligible unrepresented groups and report any shortfall. Keep at least six eligible groups per available stratum in the provisional protected pool where six exist initially. The trial takes the first new selection in each stratum, with deterministic replacements only when a stratum has no addition.

## Grouping rule set before screening

Use CAMELS full-resolution boundaries in EPSG:5070 for comparisons. An edge joins two basins when their intersection covers at least 5% of the smaller footprint. Using the smaller footprint captures nesting even when the shared area is small relative to the larger basin. The 5% rule retains meaningful shared area while reducing links from digitizing slivers. An overlap of at least 95% of the smaller basin is labeled geometric nesting. Keep evidence below 5% in the connectivity report. A smaller basin whose outlet lies in the larger footprint and whose geometry shares positive area also gets a precautionary edge. Keep documented downstream connectivity as an edge. Report results under 1% and 10% overlap as diagnostics while leaving the 5% rule fixed.

Query USGS NLDI downstream mainstem site metadata for the five existing gauges and likely upstream gauges identified by the geometry scan. Use the gauge identifier and retain only links between the 671 catalog IDs. Record response status, queried distance and unresolved matches. NLDI results are indexed to NHDPlusV2 catchments. They support connectivity at the indexed location, with imperfect outlet alignment and limited coverage of diversions. A missing or unsuccessful lookup leaves network evidence unresolved. Invalid native boundaries stay in the inventory. Use a repaired polygon only as a conservative grouping proxy, and hold the affected groups for review if they would otherwise enter the protected pool. Connected components are formed before selection. All groups connected to a development gauge are excluded from the prospective final spatial test. Other eligible groups enter a protected candidate pool. Stage 04 split assignments await later review. [USGS NLDI navigation](https://api.water.usgs.gov/docs/nldi/navigation/)

## Descriptor provenance

CAMELS climate summaries in the cached v2.0 attribute product use Daymet from 1 October 1989 to 30 September 2009. They overlap the retrospective experiment and are used for descriptive population stratification. Their dates and dependence on Daymet require a separate review before predictor use. The CAMELS PET coefficient was fitted during hydrologic model calibration against observed streamflow. CAMELS `pet_mean` and `aridity` are therefore excluded from screening and ranking along with all discharge signatures. Mean rain, dry-day frequency, seasonal phase and the temperature-based snow fraction are meteorological descriptors. Topography and polygon dates and provenance still require a predictor eligibility review. [Addor et al. (2017), section 4 and table 2](https://doi.org/10.5194/hess-21-5293-2017) · [Newman et al. (2015), sections 3–4](https://doi.org/10.5194/hess-19-209-2015)

## Extraction and trial scope

Reuse the prior pilot's area-weighted 0.1° grid intersection and all retained precipitation conventions. Verify the existing coordinate cache through 1 January 2015 08:00 UTC and verify cached rainfall SHA-256 values. Obtain tile generations and compressed sizes with metadata-only HEAD requests. Read ZIP central-directory entries only from a previously cached archive index or archive tail. The Zenodo record and preview do not provide the required compressed entry sizes and offsets in the available evidence, and a new ZIP tail range would consume archive-body bytes. Retain exact member sizes and bounded range estimates when the original index is available. Otherwise report the missing evidence and keep the combined acquisition cap provisional.

Flag a potentially under-resolved basin below 75 km² or with a single grid weight of at least 0.5. Flag high mean slope at 75 m/km. Flag near-shore exposure by broad Pacific, Gulf and Atlantic coordinate bands. These bands are a geographic proxy for review and need a shoreline check before any coastal inference. The geometry coverage result applies to static intersections. Observed rainfall frame validity remains untested for proposed additions.

Propose 1 January through 31 December 2004. The existing benchmark supplies checked endpoints and a leap-day reference. The date choice uses no discharge values. At a later approved trial, measure cold transfer and processing, compare a warm-cache run with zero archive bytes, and interrupt after a checkpoint to verify exact resume. Recheck source identity, bytes, units, 15-minute cadence, endpoints, complete area, all precipitation variants, leap day, exact target date linkage and baseline cache preservation. Record elapsed time, actual peak RSS, storage and digest parity.

## Research agent learning track

Metadata screening takes versioned fields and locked rules and returns gauge-level eligibility and ranks. Grouping takes footprints and network metadata and returns edges, connected groups and unresolved links. Cache inspection checks pinned hashes and returns exact cache hits, coordinate coverage and missing keys. Budgeting deduplicates keys and sums verified body sizes and bounded ZIP ranges. These functions produce inspectable evidence without planning or changing approvals. An eventual research agent would orchestrate the functions, explain missing evidence and present a proposed scope. Master Chat approves any new acquisition or evaluation split.

## Verified population and group results

| Stratum | Catalog | Proposed development | Protected metadata candidates | Proposed trial |
| --- | ---: | ---: | ---: | ---: |
| Wet maritime | 55 | 6 | 38 | 1 |
| Snow-dominated mountain | 85 | 6 | 68 | 1 |
| Semi-arid | 89 | 6 | 36 | 1 |
| Humid lowland | 70 | 6 | 44 | 1 |
| Continental or mixed-season | 372 | 6 | 271 | 1 |
| Total | 671 | 30 | 457 | 5 |

All five existing gauges are retained. The 25 proposed additions remain provisional until the Daymet and discharge ZIP member pairs are verified. The native geometry check flagged 163 footprints as invalid or nonpolygon for selection. A further 18 gauges share groups held for metadata review. The grouping graph contains 79 positive polygon intersections, including 51 geometric nesting pairs. All 52 targeted NLDI requests returned readable metadata, reporting 45 connected gauge pairs. The requests used a 250 km downstream mainstem search. The unqueried portion of the inventory and flow paths outside that scope remain unresolved. [Candidate inventory](../outputs/tables/stage_03_catchment_screen_candidates.csv) · [Development manifest](../outputs/tables/stage_03_catchment_screen_development_manifest.json) · [Representation summary](../outputs/tables/stage_03_catchment_screen_representation.json)

The 5% rule yielded 624 groups. The size distribution was 584 singletons, 35 pairs, three groups of three and two groups of four. The 1% and 10% sensitivity thresholds yielded the same size distribution. The two four-member groups, rooted at `06350000` and `06447000`, lie in the northern Intermountain and Central Plains zones and are held for metadata review. The 30 development-linked groups cover 33 gauges. The 443 protected groups cover 457 metadata candidates across all five strata and share no group with a development gauge. The other 151 groups cover 181 gauges held for metadata review. Stage 04 evaluation splits remain open. [Connectivity and geography](../outputs/tables/stage_03_catchment_screen_connectivity.json) · [Protected candidate groups](../outputs/tables/stage_03_catchment_screen_protected_groups.json)

All 30 proposed footprints passed the 0.1% area coverage check. Fourteen have a small basin or dominant grid-cell flag, 13 have the steep-slope flag and nine fall in the near-shore screening bands. `11180500` is a trial case with 98.0% of its weighted area in one cell. The grid report records individual weights and coverage. Frame validity for the proposed additions awaits a later trial. [Spatial grid coverage](../outputs/tables/stage_03_catchment_screen_grid_coverage.json)

## Verified acquisition inventory

The 30-gauge proposal deduplicates to 82 rainfall tiles. Fourteen match the verified cache and 68 have current provider HEAD metadata totaling 319,403,854 compressed bytes. All 11 time-coordinate objects were checksum-verified and cover the full planned timeline through 1 January 2015 at 08:00 UTC. The existing cached time objects cover the trial's 2004 leap day and padded endpoint through 1 January 2005 at 08:00 UTC. [Deduplicated acquisition manifest](../outputs/tables/stage_03_catchment_screen_acquisition.json)

| Resource | Proposed 30-gauge expansion | Proposed five-gauge trial |
| --- | ---: | ---: |
| Rainfall-only archive-body cap requested for future review | 319,403,854 bytes | 46,472,968 bytes |
| Persistent compressed rainfall, including applicable cache | 406,452,712 bytes | 46,472,968 bytes |
| Estimated new CAMELS range transfer based on existing development receipts | 7,071,265 bytes | 1,414,253 bytes |
| Estimated cumulative decoded rainfall | 95.37 GB | 964.23 MB |
| Estimated daily CSV and checkpoint storage | 46.46 MB and 42.74 MB | 0.485 MB and 0.446 MB |
| Estimated extraction peak memory for one year of candidate cells | 914.4 MB | 332.0 MB |
| Estimated warm processing time | 577.6 s | 5.8 s |

Transfer and storage numbers for PARDIG are provider-reported object sizes. The CAMELS estimates use the average range sizes observed for the five existing development gauges and leave member offsets, compressed sizes, and persistent raw storage unresolved. Decoded volume assumes yearly processing of the new catchment tiles. Warm timing extrapolates the verified full-period run by tile reads. Prior cold tile handling suggests roughly 30.9 s for 68 new tiles and 5.0 s for 11 trial tiles, including some processing. These are planning estimates for benchmark design. The combined hard cap remains unset.

## Proposed five-gauge trial for Master Chat

Use 1 January through 31 December 2004, with 1,830 basin-days and up to 1,825 within-year next-day pairs. The five gauges span the provisional strata. Three have Pacific West outlets, so the trial exercises varied hydroclimate and grid resolution with concentrated geography. [Trial proposal and validation checks](../outputs/tables/stage_03_catchment_screen_trial_proposal.json)

| Gauge | Stratum | Area (km²) | Intersected cells | Largest cell weight |
| --- | --- | ---: | ---: | ---: |
| `11528700` | Wet maritime | 1,982.58 | 35 | 4.8% |
| `08271000` | Snow-dominated mountain | 46.39 | 3 | 60.3% |
| `11180500` | Semi-arid | 27.03 | 2 | 98.0% |
| `03237280` | Humid lowland | 33.22 | 3 | 53.3% |
| `11473900` | Continental or mixed-season | 1,930.44 | 35 | 4.9% |

All object paths in this table are relative to the verified PARDIG time-series store. The shared keys appear once. The proposed rainfall-only cap includes partial transfers and retries.

| Tile key | Provider generation | Compressed bytes |
| --- | --- | ---: |
| `precipitation/c/0/253/508` | `1793778947898820` | 3,026,891 |
| `precipitation/c/0/253/509` | `1793778950862932` | 3,371,708 |
| `precipitation/c/0/255/476` | `1793779077219543` | 2,764,269 |
| `precipitation/c/0/257/553` | `1793778187048150` | 6,317,849 |
| `precipitation/c/0/259/473` | `1793778695529884` | 4,612,127 |
| `precipitation/c/0/259/474` | `1793778697844788` | 3,433,250 |
| `precipitation/c/0/260/473` | `1793778450493917` | 4,501,118 |
| `precipitation/c/0/260/474` | `1793778452308869` | 3,586,029 |
| `precipitation/c/0/261/472` | `1793778487532579` | 5,779,090 |
| `precipitation/c/0/261/473` | `1793778490710158` | 4,765,627 |
| `precipitation/c/0/261/474` | `1793778494881371` | 4,315,010 |
| Total | | 46,472,968 |

The immediate review decision is how to recover the CAMELS ZIP directory. Reuse the retained Stage 02 index if available. Otherwise, request separate approval for the previously validated 4,194,304-byte ZIP tail range, bytes `3402432279–3406626582` inclusive, to recover member metadata. Verify the index against existing source receipts and identify exact trial member ranges and the combined acquisition cap before requesting trial execution. The acquisition budget remains zero for the metadata screen. Gate A remains CONDITIONAL PASS. Gate B remains PENDING.
