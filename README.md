# HydroShift-US

Evaluating AI-derived precipitation for streamflow forecasting, extreme-flow prediction, and spatial generalization.

Does changing the rainfall estimate improve next-day streamflow predictions, especially during high flows and in US catchments withheld from training? This independent computational hydrology study will compare Daymet and PARDIG-LR precipitation using CAMELS-US observed daily discharge.

The planned experiment pairs each precipitation source with regional XGBoost and PyTorch LSTM models. A training-derived regional reference and Ridge regression provide baselines. Each rainfall-source comparison uses the same eligible basin-days, targets, splits, and other predictors. Meteorological inputs end on day t. The target is observed discharge depth on day t+1 in mm/day.

## Development status

Framework 3.0 completed Stage 00 with a pass and closed Stage 01 conditionally on 1 December 2026. The Stage 02 pilot is complete and awaiting review. The [feasibility record](docs/stage_02_feasibility.md) documents source access and the five-basin date-label comparison. Gate A remains pending verification of the study-day boundaries and forecast cutoff.

## Start a Colab session

Run this first cell after a restart. It mounts persistent Drive storage, loads the project configuration, reports the current runtime and checks project read/write access. Keep durable work in the project folder. Colab may reclaim files elsewhere under /content when the runtime ends.

```python
from google.colab import drive
drive.mount("/content/drive")

%run /content/drive/MyDrive/My_Projects/Repositories/hydroshift_us/notebooks/colab_startup.py
```

## GitHub Desktop workflow

Git initialization, commits, remote changes and publication require explicit approval. Once approved, use the Mac as the only Git writer. Finish Colab edits and let Drive finish syncing before opening a Git operation. Concurrent edits or partial sync of Git metadata can leave conflicting files. In GitHub Desktop, review the changed files and staged content for data, credentials and private logs before committing. Use a separate approval for publication. Git tracks files, so empty data and output directories will need to be recreated when setting up a future clone.

## Repository guide

Start with PROJECT_STATE.md for verified progress and the next task. DECISIONS.md explains research choices. ARTIFACTS.md points to their evidence. AGENTS.md defines the working protocol.

The configs directory holds shared settings. Data lives under data, analysis code under src, interactive work under notebooks, and checks under tests. Experiments and outputs have separate directories for run records and results. The project runs locally and through a Google Drive mount in Colab.
