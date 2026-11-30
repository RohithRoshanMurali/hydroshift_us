# HydroShift-US working instructions

Framework 3.0 studies whether Daymet versus PARDIG-LR precipitation changes next-day streamflow accuracy, especially for high flows and unseen catchments. The repository holds the authoritative record. The Master Chat manages scientific strategy and stage transitions.

## Start each session

Read this file, PROJECT_STATE.md, DECISIONS.md, and the relevant ARTIFACTS.md entries. Inspect existing files and the active workspace before editing. Use configs/project.yaml for paths relative to the project root. Consult README.md for the directory guide. A chat prompt gives the current task. Record verified progress in the repository so a new session can resume.

## Research stages

00 foundation → 01 protocol, literature, predictors → 02 data-access feasibility → 03 data engineering and QA → 04 exploration, validation design, early feasibility → 05 classical models → 06 regional LSTM → 07 independent evaluation → 08 reporting and reproducibility audit.

The scientific gates cover suitability and access (A), integrity and development-only feasibility (B), protocol freeze (C), and final validity and evidence (D). Investigate a failed gate and record the outcome before proceeding.

## Scientific checks

- Verify schemas, units, provenance, temporal alignment, precipitation accumulation and basin averaging before scaling up. Preserve plausible extremes and distinguish missing precipitation from zero.
- Check catchment relationships before splitting. Audit static features for leakage, including construction dates and discharge-derived attributes. Exclude discharge-derived static features from unseen-basin predictors.
- Predict day t+1 using weather through day t. Fit transformations on training data. Protect final test labels. Freeze evaluation rules and model configurations before final testing.
- Match eligible basin-days, non-rain inputs, targets and splits across precipitation sources. Report paired basin-level results. Record limitations, including historical product changes. Treat feature attribution as descriptive.
- Ground every claim in records or reproducible outputs. Preserve failures and negative findings. Keep planned values distinct from verified observations.

## Execution and permissions

Use the existing hydroshift_us workspace. Inspect, make small reversible changes, and verify through the normal entry point. Put reusable calculations and scientific assertions in Python. Test changes that affect data integrity, forecast timing, units or split isolation. On failure, record the actual error and investigate before marking progress.

Use one Colab cell at a time. Wait for Roshan's output before dependent work. Store durable work in Drive. Keep temporary runtime files and private execution records out of Git.

Ask before destructive actions, access outside the authorized workspace, paid services, large downloads, expensive experiments, major methodology changes, changes to frozen specifications, or Git initialization, commits, remote changes and publication. Respect protected directories. Stage 00 excludes scientific downloads, training, background agents and paid APIs.

## Handoff

Update PROJECT_STATE.md and the relevant decisions and artifact records after meaningful verification. Close Stage 00 as CLOSED PASS, CLOSED CONDITIONAL or BLOCKED based on evidence. Give the Master Chat a handoff with verified paths, changes, outputs, remaining actions and the recommended next task. Await a stage transition before starting Stage 01.
