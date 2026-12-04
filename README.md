# HydroShift-US

HydroShift-US: Evaluating AI-Derived Precipitation for Retrospective Streamflow Prediction, High-Flow Reliability, and Spatial Generalization.

Does changing the rainfall estimate improve next-day streamflow predictions, especially during high flows and in US catchments withheld from training? This independent computational hydrology study will compare Daymet and PARDIG-LR precipitation using CAMELS-US observed daily discharge.

The planned experiment pairs each precipitation source with regional XGBoost and PyTorch LSTM models. A training-derived regional reference and Ridge regression provide baselines. Each rainfall-source comparison uses the same eligible basin-days, targets, splits, and other predictors. Weather has published study labels through day t. The target is observed discharge depth on label t+1 in mm/day. The actual source observation windows and PARDIG-LR reconstruction dependencies limit interpretation to retrospective prediction.

## Development status

Framework 3.0 completed Stage 00 with a pass and closed Stages 01 and 02 conditionally. The [Stage 02 pilot](docs/stage_02_feasibility.md) verified source access and the five-basin comparison by published date. After the [Stage 02A timing audit](docs/stage_02_timing_audit.md), Master Chat approved Option D and gave Gate A a conditional pass for retrospective research and pilot-scale processing. The [Stage 03 daily alignment contract](docs/stage_03_daily_alignment.md) and [pilot review](docs/stage_03_pilot_review.md) record the verified pilot results. The [cache-only 2004 benchmark](docs/stage_03_benchmark_2004.md) passed on the same five gauges. Gate B remains pending.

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
