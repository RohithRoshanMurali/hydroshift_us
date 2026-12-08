# HydroShift-US | Stage 03 final integrity assessment

## Proposed disposition

The development data and static join passed their integrity checks. Request conditional Stage 03 closure from Master Chat with the three provisional spatial-support holds and the timing limits below. Gate A remains CONDITIONAL PASS. Gate B remains PENDING. The one-day lead is a retrospective calendar-label convention. Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. [Machine-readable final QC](../outputs/tables/stage_03_final_integrity.json)

## Static integration and preserved data

Static version v1 contains exactly `gauge_id`, `elev_mean` (metres above sea level) and `slope_mean` (metres per kilometre). The 30 eight-character gauge keys match the frozen development set, including leading zeroes. The cached CAMELS-US v2.0 topography file matches its receipt and provider MD5. Elevation and slope are finite for every gauge. Exact source DEM acquisition dates, resolution, vertical datum and upstream slope operator remain unresolved. [Static table](../data/processed/stage_03_development_static_v1.csv) · [Static integration manifest](../outputs/tables/stage_03_static_integration_manifest_v1.json) · [Static provenance audit](stage_03_static_predictor_audit.md)

| Artifact | Verified SHA-256 |
| --- | --- |
| Authoritative daily dataset | `8a3f816a970fb30388fb1c4a56d3eab325a19ded134038ee435c455a9907e056` |
| Derived v1 daily dataset | `7152a88d665efbf369a71052cc8b89156d752b32a0f1ff78001fc97218f06032` |
| Static v1 table | `e28de51e57b00e56c1325e0139bf81c13bf627313e1d1a1689d25bb60fbc395f` |

All 175,320 original daily records and their original CSV fields match byte-for-byte before the two appended fields. The derived table covers 30 gauges with no duplicate, unmatched or expanded keys. Every precipitation and weather value, target value, date, flag, missing record and eligibility field was preserved. The source-eligible inventory still contains 172,289 pairs. Matching hashes verify identical case keys, four shared weather variables and two statics across the Daymet and PARDIG-LR arms. Only daily precipitation switches between the arms. The same schemas apply to XGBoost and regional LSTM. The source and derived tables preserve all rainfall windows, day length, SWE and scoring metadata. The predictor allow-list contains the selected rain input, shared radiation, temperature and vapour pressure, and the two statics. It excludes discharge signatures, calibrated PET, dependent aridity, released Daymet climatology, conditional static fields, IDs and grouping metadata. [Derived daily dataset](../data/processed/stage_03_development_1999_2014_static_v1.csv) · [Static integration manifest](../outputs/tables/stage_03_static_integration_manifest_v1.json)

## Spatial-support audit

The audit linked all 30 exact IDs across v2.0 topography, the original v1.2 station metadata, the paired Daymet and USGS member names, and the accepted polygons. The archived station and topography outlet coordinates agree for all 30. The archived station areas match the GAGES-II values to published precision. Archived physical-characteristics areas match the Fabric values. The existing discharge-depth conversion uses the area recorded in the Daymet forcing header. That field is a directly observed header value with unverified spatial support. The release describes its first header field as gauge latitude, yet 28 of the 30 header latitudes differ from the station latitude by more than the reported two-decimal rounding allowance. This limits use of the header as an outlet-identity check. Exact archived gauge IDs and station metadata provide the identity check. [Per-gauge spatial evidence](../outputs/tables/stage_03_final_spatial_support.csv) · [Cached source instructions](../data/raw/camels/basin_dataset_public_v1p2/readme_basin_mean_forcing.txt)

The local CAMELS archive contains a regional HRU layer for every audited gauge. Signed-ring calculations in the native metre Albers projection show that the archived regional component area sums are within 0.61% of the corresponding accepted PARDIG polygon areas across the 30 gauges. These are component sums and may count overlapping parts. They corroborate common archive lineage and gross size. An area comparison cannot establish a matching outline or the Daymet grid weights used in production. PARDIG uses the frozen full-resolution Fabric-derived polygons for 29 gauges and the accepted simplified Region 05 footprint for `03049800`. All 30 have the previously verified geometric grid coverage and retained full valid weighted area on published dates. Station-area metadata and the original discharge record establish gauge identity and a reported drainage area. They leave the contributing boundary and any distinct effective contributing area unresolved. The prior independent NLDI search supplied zero usable corroborations. [Native and regional metadata inventory](../outputs/tables/stage_03_final_integrity.json) · [Frozen PARDIG spatial results](../outputs/tables/stage_03_development_1999_2014_spatial.json) · [Independent geometry outcome](../outputs/tables/stage_03_nldi_geometry_comparison/comparison.json)

| Provisional primary hold | Verified evidence | Remaining evidence required |
| --- | --- | --- |
| `10166430`, West Canyon Creek near Cedar Fort | Station area 70.17 km² and Daymet header 69.38 km². The published regional HRUs labelled for the gauge total 2,534.10 km². The accepted PARDIG polygon is 2,534.54 km² and contains the published outlet. | Locate the exact Daymet aggregation footprint or versioned weights. Verify the station reach and contributing catchment independently. The evidence is compatible with a Fabric support mismatch, but does not establish the cause or which grid cells contributed to Daymet. |
| `05057200`, Baldhill Creek near Dazey | Station area 1,897.33 km², regional HRUs 1,900.39 km² and PARDIG polygon 1,900.43 km². The Daymet header is 908.70 km². The published outlet falls inside the polygon. | Obtain forcing grid weights or source footprint, and resolve the reported and effective USGS drainage-area definitions. A header metadata issue or a smaller modeled support remain hypotheses. |
| `14137000`, Sandy River near Marmot | The published outlet agrees across station metadata sources and lies 331.04 m outside the accepted polygon. The station area is 674.24 km², regional HRUs total 676.21 km², and the accepted polygon is 676.46 km². | Verify the historical outlet coordinate and snapped stream reach against an independently attributed contributing boundary. Similar areas leave both cartographic displacement and a support mismatch plausible. |

These three cases could confound a precipitation-source comparison with differences in the represented catchment or its discharge-depth scale. Hold them provisionally for primary modelling. Their records and source eligibility remain in both datasets. Preserve the approved geometry and groups until independent evidence supports a decision. Verify any prospective alternate footprint, its area, overlap and topology, the Daymet grid weights and the discharge support before changing this disposition under separate approval.

### GAGES-II and Fabric area review

The 10% threshold compares the absolute Fabric-minus-GAGES-II difference relative to GAGES-II. It is a diagnostic. For all seven gauges below, gauge IDs and published station coordinates matched, the Daymet header was close to GAGES-II, and the native PARDIG polygon and archived regional component area supported the larger Fabric area. The six gauges without a new named hold retain an open support flag for Stage 04 review. `05057200` is a hold from the separate forcing-header discrepancy. Its GAGES-II and Fabric areas are close.

| Gauge | GAGES-II (km²) | Fabric (km²) | Forcing header (km²) | Fabric minus GAGES-II |
| --- | ---: | ---: | ---: | ---: |
| `02300700` | 73.84 | 85.85 | 75.34 | +16.26% |
| `06154410` | 33.41 | 47.72 | 33.66 | +42.83% |
| `10166430` | 70.17 | 2,534.49 | 69.38 | +3,511.93% |
| `10258000` | 43.69 | 75.71 | 43.75 | +73.29% |
| `11180500` | 24.32 | 27.03 | 24.31 | +11.14% |
| `11299600` | 37.32 | 41.12 | 37.28 | +10.18% |
| `12147600` | 14.13 | 16.07 | 13.82 | +13.73% |

Treat non-held area flags as explicit development sensitivity strata. Review paired differences with and without the flags within development only after protocol approval. Any resulting eligibility change needs a scientific disposition. [All 30 gauge diagnostics](../outputs/tables/stage_03_final_spatial_support.csv)

## Calendar, discharge, eligibility and reproducibility

Each gauge spans 5,844 consecutive Gregorian dates from 1999 through 2014 with 120 leap-day rows total and 450 within-period year transitions. The fresh audit matched all Daymet weather values to the 30 cached forcing members. It verified all three PARDIG rainfall variants and area support against the 395 reopened checkpoint payloads and 31,050 accepted reference rows. The prior independent coordinate decode established all 561,057 required quarter-hour timestamps across ten boundaries. This step rechecked coordinate object hashes and recorded contiguous bounds. It reused the accepted raw-frame integrations. [Final QC](../outputs/tables/stage_03_final_integrity.json) · [Expansion verification](stage_03_development_1999_2014.md)

All 172,319 nonmissing same-day discharges and 172,289 nonmissing target discharges reproduce the recorded flow-depth conversion from the matching USGS discharge member using `Q(ft³/s) × 0.3048³ × 86,400 × 1,000 ÷ original Daymet header area(m²)`. The checks preserve zero flow, `A` and `A:e` and distinguish missing flags from missing source rows. Common eligibility uses the exact next calendar target. Of 175,290 within-period candidates, 3,001 lack targets. The 172,289 source-eligible pairs include 158,872 `A` and 13,417 `A:e`. Gauge `06154410` retains 3,925 eligible pairs through the 30 September 2009 target. Its 1,918 later missing targets stay unfilled. [Exact coverage flags](../outputs/tables/stage_03_static_predictors_discharge_coverage.csv)

The separate modelling manifest assigns 17,455 source-eligible pairs to the three held gauges. After applying only those holds, 154,834 candidate pairs remain across 27 development gauges and 27 frozen groups. The candidate strata include six humid lowland, six continental or mixed, six snow-dominated mountain, four semi-arid and five wet maritime gauges. Counts below precede any fold-specific boundary or preprocessing rule.

| Complete consecutive weather days ending at t | Source-eligible pairs, all 30 | Pairs after provisional holds |
| --- | ---: | ---: |
| 30 | 171,419 | 154,051 |
| 90 | 169,619 | 152,431 |
| 180 | 166,919 | 150,001 |
| 365 | 161,369 | 145,006 |

The 624-group baseline, protected assignments and original geometry hashes were verified. The audit opened only the 60 authorized development time-series files and local archive metadata and regional geometry members. The acquisition review rehashed 82 cached rainfall records and 11 coordinate objects, reconciled the prior 57 expansion downloads to 272,930,886 charged and observed bytes, and checked the earlier CAMELS acquisition ledger, archival index and used metadata members. This audit used zero external downloads. The completed tests cover byte-preserving integration, gauge ID filtering and polygon accounting with a hole, in addition to the earlier join tests. All 93 tests passed. [Modelling eligibility manifest](../outputs/tables/stage_03_modelling_eligibility_v1.csv) · [Risk register](../configs/stage_03_scientific_risks.json)

## Stage 04 proposal for Master Chat

1. Accept or revise the conditional closure and provisional spatial disposition. Pin the two dataset hashes, static version, group baseline, allowed inputs, eligibility manifest, and risk register. Assign resolution requirements to the three holds and area-monitor flags. Any new geometry, changed target normalization, new acquisition or protected access requires separate approval.
2. Design development-only spatial validation with whole connectivity groups. Assess matched sample support by gauge, stratum, calendar season and lookback length among eligible candidates. Design temporal validation separately with chronological partitions, target-date boundary rules and past-only weather context. Record prospective rules and counts before choosing splits or fitting any model. Fit all preprocessing and reference baselines solely within each eventual training fold.
3. Specify the paired case mask and comparison protocol for all four experiments and the two baselines. Evaluate MAE in mm/day as the primary metric. Define NSE, KGE variant, RMSE and PBIAS sign and undefined-score rules. Treat the existing 95th-percentile high-flow rule as a scoring proposal. Freeze its reference window, tie handling, event support and basin-level paired uncertainty using development evidence.
4. Prespecify optional development checks for UTC-versus-local rainfall windows, trapezoidal integration, estimated discharge (`A:e`), weather-only versus shared terrain, area flags, and the historical PARDIG product shift and training vintage. Report those analyses separately from the primary comparison. Preserve identical weather, statics, targets and evaluation keys within each paired analysis.
5. Return the development feasibility, split design and outstanding scientific risks to Master Chat for Gate B and stage-transition review. Formal splits, model fitting and access to protected outcomes remain separate approvals.

The scientific risk register covers timing, spatial support, target normalization, coverage, predictor leakage, grouping, temporal leakage, product vintage, high-flow interpretation, representativeness and acquisition reproducibility. [Stage 03 scientific risk register](../configs/stage_03_scientific_risks.json)
