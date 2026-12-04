# Decisions

These decisions come from the approved framework 3.0 brief. Append the reason and approval when revising an entry.

| ID | Decision | Reason and status |
| --- | --- | --- |
| D01 | Use the existing Drive-backed hydroshift_us project from Mac and Colab. | Approved. Two-way sync passed on 2026-12-01. See PROJECT_STATE.md for the checksum and reply evidence. |
| D02 | Predict observed streamflow depth on day t+1 using weather through day t. | Approved. Defines the forecast horizon and prevents future weather entering the inputs. |
| D03 | Vary rainfall source within each model while holding other inputs, targets and evaluation cases fixed. | Approved. Supports paired source comparisons. The minimum scientific deliverable uses XGBoost and evaluates unseen basins and high flows. |
| D04 | Treat dates, basin counts, split assignments and tuning choices as provisional. | Approved. Coverage, leakage and feasibility require evidence first. |
| D05 | Keep Git operations under explicit human approval. | Approved. Current workspace checks and ignore rules prepare for later version control. |
| D06 | Close Stage 01 conditionally and begin Stage 02. | Master Chat authorization relayed on 2026-12-01. There is no fixed project deadline. Gate A remains pending empirical feasibility. |
| D07 | Retain all four primary model and precipitation configurations, temporal generalization, hydroclimatic failure analysis, historical PARDIG sensitivity, and the parallel agentic AI track. | Master Chat refinement. See the updated Stage 01 protocol for paired design and provisional evaluation rules. |
| D08 | Use paired MAE as primary and retain NSE, KGE, RMSE, PBIAS, peak magnitude, peak timing and high-flow bias. | Master Chat refinement. The within-basin 95th percentile remains provisional. Assess alternative thresholds on development data before freezing. |
| D09 | Start with the original bundled CAMELS-US v1.2 Daymet and observed discharge and the v2.0 catchment attributes. Audit both CAMELS boundary variants. | Stage 02 source choice. Retrieve a small subset first. Confirm exact archive members, time windows, geometry footprints, and observations before making a feasibility claim. |
| D10 | Escalate PARDIG-LR's future-input dependency before deciding the issue-time protocol. Continue access and physical harmonization checks for a retrospective pilot. | The retrospective pilot is complete. The centered inference window and ERA5 assimilation can use source information after a nominal valid timestamp. Exact release-specific boundaries, the daily cutoff, and Master Chat review remain open. Gate A is pending. |
| D11 | Reserve `03049800`, `12043000`, `06623800`, `09447800`, and `02481510` for development and exclude them from the untouched final test. | Stage 02 pilot selection. The first Southeast candidate, `02479560`, had a native ring self-intersection. The ranked selection used the next valid outline in the stratum. The final research population is open. |
| D12 | For the retrospective pilot, test right-endpoint integration on UTC days and compute trapezoidal depth as a sensitivity. | The PARDIG paper uses right-labeled accumulation in hourly evaluation and also discusses trapezoidal weights. This is a pilot convention. The CAMELS day definition and issue-time eligibility remain open under D10. |
| D13 | For the Stage 02 diagnostic, pair published dates and include a provisional discharge depth using the Daymet header area for both rainfall sources. | Retain source discharge and flags. The Daymet area follows the NeuralHydrology CAMELS loader convention. Shared date labels support a coverage and rainfall check. The daily timing, footprint sensitivity and final depth denominator are open. |
