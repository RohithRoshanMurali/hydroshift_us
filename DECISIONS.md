# Decisions

These decisions come from the approved framework 3.0 brief. Append the reason and approval when revising an entry.

| ID | Decision | Reason and status |
| --- | --- | --- |
| D01 | Use the existing Drive-backed hydroshift_us project from Mac and Colab. | Approved. Two-way sync passed on 2026-12-01. See PROJECT_STATE.md for the checksum and reply evidence. |
| D02 | Predict observed streamflow depth on day t+1 using weather through day t. | Approved. Defines the forecast horizon and prevents future weather entering the inputs. |
| D03 | Vary rainfall source within each model while holding other inputs, targets and evaluation cases fixed. | Approved. Supports paired source comparisons. The minimum scientific deliverable uses XGBoost and evaluates unseen basins and high flows. |
| D04 | Treat dates, basin counts, split assignments and tuning choices as provisional. | Approved. Coverage, leakage and feasibility require evidence first. |
| D05 | Keep Git operations under explicit human approval. | Approved. Current workspace checks and ignore rules prepare for later version control. |
