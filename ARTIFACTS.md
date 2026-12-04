# Artifact registry

| Artifact | Location | Version or verification |
| --- | --- | --- |
| Research and path configuration | configs/project.yaml | Framework 3.0, initial Stage 00 settings |
| Stage 00 inspection record | PROJECT_STATE.md | Local workspace and directory inspection |
| Two-way Drive sync record | PROJECT_STATE.md | Both directions verified on 2026-12-01 |
| Colab startup procedure | notebooks/colab_startup.py and README.md | Passed in Colab on 2026-12-01 |
| Observed runtime, ignore-rule audit and stage handoff | PROJECT_STATE.md | Stage 00 CLOSED PASS on 2026-12-01 |
| Stage 01 scientific protocol | docs/stage_01_protocol.md | CLOSED CONDITIONAL with Master Chat refinements, 2026-12-01 |
| Stage 01 focused literature review | docs/stage_01_literature.md | Source evidence and predictor adequacy review, 2026-12-01 |
| Stage 02 work and CAMELS source record | docs/stage_02_feasibility.md | Task 02.1 public range, ZIP index and first source document verified. |
| Stage 02 Colab notebook | notebooks/stage_02_data_feasibility.ipynb | File and notebook format verified locally. |
| CAMELS source retrieval | notebooks/colab_camels_readme.py | Release documents, development series, topography, Region 05 and standalone full-resolution boundary ZIP verified. |
| Original CAMELS v1.2 release README and provenance | data/raw/camels/basin_dataset_public_v1p2/readme_FIRST.txt and readme_FIRST.txt.provenance.json beside it | Colab retrieval and independent Mac checksum verification passed. |
| Original CAMELS v1.2 dataset summary and provenance | data/raw/camels/basin_dataset_public_v1p2/dataset_summary.txt and dataset_summary.txt.provenance.json beside it | Colab retrieval and independent Mac checksum verification passed. |
| Original CAMELS basin-mean forcing README and provenance | data/raw/camels/basin_dataset_public_v1p2/readme_basin_mean_forcing.txt and readme_basin_mean_forcing.txt.provenance.json beside it | Colab retrieval and independent Mac checksum verification passed. |
| Original Daymet development member and provenance | data/raw/camels/basin_dataset_public_v1p2/basin_mean_forcing/daymet/05/03049800_lump_cida_forcing_leap.txt and adjacent provenance sidecar | Colab retrieval, preview and independent Mac checksum verification passed. |
| Original discharge development member and provenance | data/raw/camels/basin_dataset_public_v1p2/usgs_streamflow/05/03049800_streamflow_qc.txt and adjacent provenance sidecar | Colab retrieval, preview and independent Mac checksum verification passed. |
| CAMELS development time-series audit | notebooks/colab_camels_audit.py and outputs/tables/stage_02_camels_03049800_audit.json | Ran in Colab for gauge `03049800`. Synced schema and counts checked on the Mac. |
| Original CAMELS v2.0 topography and provenance | data/raw/camels/camels_attributes_v2.0/camels_topo.txt and adjacent provenance sidecar | Published MD5 matched in Colab. Mac independently verified MD5, SHA-256 and development gauge row. |
| Original CAMELS Region 05 simplified shapefile and provenance | data/raw/camels/basin_dataset_public_v1p2/shapefiles/merge/Region_05_nhru_simplify_100 with `.shp`, `.shx`, `.dbf`, `.prj` and adjacent sidecars | Shared Colab range and Mac component checksums verified. |
| CAMELS development geometry audit | notebooks/colab_camels_geometry.py and outputs/tables/stage_02_camels_03049800_geometry.json | Synthetic area check and simplified source geometry audit passed in Colab. Synced report and area comparisons checked on the Mac. |
| Original CAMELS full-resolution boundary ZIP and provenance | data/raw/camels/basin_set_full_res.zip and adjacent provenance sidecar | Colab retrieval and independent Mac byte count, published MD5 and SHA-256 verification passed. |
| CAMELS full-resolution gauge ID audit | outputs/tables/stage_02_camels_fullres_id_audit.json | All 671 padded IDs matched topography metadata and `03049800` occurs once. Synced report verified locally. |
| CAMELS simplified versus full-resolution footprint comparison | outputs/tables/stage_02_camels_03049800_geometry_comparison.json | Colab comparison and Mac area reconciliation passed for `03049800`. |
| PARDIG-LR access, timing and source review | docs/stage_02_feasibility.md | Official routes and temporal dependency reviewed, Gate A pending. |
| PARDIG-LR Zarr metadata probe | notebooks/colab_pardig_metadata.py and outputs/tables/stage_02_pardig_metadata_probe.json | Five anonymous HTTP 200 responses and synced checksums verified. Original metadata resides under data/raw/pardig/zarr_metadata. |
| PARDIG-LR first tile access probe | notebooks/colab_pardig_sample.py and outputs/tables/stage_02_pardig_first_tile.json | Actual grid centres, eight sample timestamps, one tile and synced SHA-256 verified. The original tile is under data/raw/pardig/zarr_chunks. |
| CAMELS v2.0 climate table and provenance | data/raw/camels/camels_attributes_v2.0/camels_clim.txt and adjacent provenance sidecar | Colab retrieval and Mac checksum verification passed. |
| PARDIG-LR development pilot plan | notebooks/colab_pardig_pilot_plan.py and outputs/tables/stage_02_pardig_pilot_plan.json | Colab retry selected five valid outlines, checked all ten pairs, and recorded weights and 14 tile HEADs. Synced JSON verified on the Mac. |
| PARDIG-LR anchor integration check | notebooks/colab_pardig_integration.py and outputs/tables/stage_02_pardig_anchor_integration.json | Colab verified 28 complete anchor days in two UTC windows. Both wet intervals checked independently from the synced output. The two original time objects are stored under data/raw/pardig/zarr_chunks with source receipts in the report. |
| PARDIG-LR five-basin extraction | notebooks/colab_pardig_pilot_extract.py and outputs/tables/stage_02_pardig_pilot_extract.json | Colab produced 140 complete retrospective UTC basin-days. The 14 compressed tiles, checksums and generations were verified on the Mac. The report records measured Colab time, storage and request counts. |
| CAMELS five-basin pilot audit | notebooks/colab_camels_pilot_audit.py and outputs/tables/stage_02_camels_pilot_audit.json | Colab audited all five gauges. The Mac verified all ten sources against their receipts. All 140 pilot date labels have a matching Daymet and usable discharge record. |
| Stage 02 rainfall and discharge comparison | notebooks/colab_stage_02_pilot_compare.py, data/processed/stage_02_pilot_published_dates.csv, and outputs/tables/stage_02_pilot_comparison.json | Colab produced 140 complete rows. The Mac verified input and table hashes, recalculated discharge depths and checked the paired totals. |
| Stage 02 rainfall comparison figure | outputs/figures/stage_02_pilot_rainfall.png | Regenerated in Colab and visually checked on the Mac. The PNG checksum matches the comparison report. |
| Stage 03 extraction sizing | docs/stage_02_feasibility.md, Section 02.8 | Pilot measurements, size scenarios, and restart plan recorded. All larger scenarios are estimates. |
| Stage 02 Master Chat handoff | docs/stage_02_feasibility.md, Stage 02 Master Chat handoff | Stage 02 closed conditionally with Master Chat approval. Gate A pending. |
| Stage 02A timing audit | docs/stage_02_timing_audit.md | Timing evidence, cutoff examples, four scientific options and recommendation ready for Master Chat review. |

The comparison artifacts use development catchments. Modeling and final evaluation await later stages.
