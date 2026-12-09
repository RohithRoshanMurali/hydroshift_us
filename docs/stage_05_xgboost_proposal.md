# HydroShift-US | Proposed Stage 05 regional XGBoost experiment

Status is **PROPOSED**. This plan is part of Task 04.8 for Master Chat review. Gate B remains PENDING. E1 uses Daymet precipitation and E2 uses PARDIG-LR UTC right-endpoint precipitation. A common regional model is fitted across the training basins of each outer fold. Both arms use the same inputs apart from the selected precipitation channel, and the same keys, target, weights, hyperparameter candidates, selection procedure and evaluation rules. [Task 04.8 assessment](stage_04_8_predictive_feasibility.md) · [Frozen baseline protocol](stage_04_baseline_protocol.md)

## E1 and E2 feature inventory

Rows end on issue label t. The target is the observed discharge depth on t+1 in mm/day, with training and primary scoring flags A or A:e. The target mask, static values and past weather history are common to both arms. E1 maps all precipitation features to `daymet_precip_mm`. E2 maps them to `pardig_right_mm`. The order, source-column mappings, units, aggregation and inclusive offsets are preserved in the frozen 28-row inventory. [Feature manifest](../data/splits/stage_04_baselines_v1/feature_inventory.csv)

| Ordered columns | Exact features | Operation and unit |
| --- | --- | --- |
| 1–5 | `precipitation_t`, `daymet_tmin_c_t`, `daymet_tmax_c_t`, `daymet_srad_w_m2_t`, `daymet_vp_pa_t` | Values at t in mm/day, °C, °C, W/m² and Pa respectively |
| 6–8 | `precipitation_t_minus_1d`, `precipitation_t_minus_2d`, `precipitation_t_minus_6d` | Daily values at t−1, t−2 and t−6 in mm/day |
| 9–13 | `precipitation_sum_3d`, `precipitation_sum_7d`, `precipitation_sum_14d`, `precipitation_sum_30d`, `precipitation_sum_90d` | Trailing sums in mm, including t |
| 14 | `precipitation_prior_7d_excluding_t` | Sum over t−7 through t−1 in mm |
| 15–17 | `daymet_tmin_c_mean_7d`, `daymet_tmin_c_mean_30d`, `daymet_tmin_c_mean_90d` | Trailing means including t in °C |
| 18–20 | `daymet_tmax_c_mean_7d`, `daymet_tmax_c_mean_30d`, `daymet_tmax_c_mean_90d` | Trailing means including t in °C |
| 21–23 | `daymet_srad_w_m2_mean_7d`, `daymet_srad_w_m2_mean_30d`, `daymet_srad_w_m2_mean_90d` | Trailing means including t in W/m² |
| 24–26 | `daymet_vp_pa_mean_7d`, `daymet_vp_pa_mean_30d`, `daymet_vp_pa_mean_90d` | Trailing means including t in Pa |
| 27–28 | `elev_mean`, `slope_mean` | Shared basin-mean elevation in m and slope in m/km |

Use the physical feature units and identity target scale. Require finite features on every verified predictor-eligible key. Store the common feature order and a hash before model input conversion. Gauge IDs, group IDs, dates, strata, geometry, discharge history and quality flags have no predictor columns.

## Training and bounded selection

Use CPU histogram boosting with squared-error regression. Give each eligible training case from basin g weight `N / (G × n_g)`, with N eligible training cases, G represented training basins and n_g cases in that basin. This gives each basin equal total mass and a mean case weight of one, stabilizing the interpretation of child-weight and regularization settings. Derive the base prediction as the weighted training target mean. Recompute weights and base prediction inside each fit, including inner fits.

| Setting | Proposed value |
| --- | --- |
| Booster and objective | `gbtree`, `reg:squarederror` |
| Tree method and device | `hist`, CPU, two threads |
| Initial candidate | `max_depth=4`, learning rate `0.05`, 256 rounds |
| Allowed depth alternatives | 2, 4 and 6 |
| Allowed round checkpoints | 128, 256 and 512, from one fit per depth and inner split |
| Fixed capacity and regularization | `max_bin=256`, `min_child_weight=10`, `lambda=1`, `alpha=0`, `gamma=0` |
| Fixed sampling | `subsample=1`, `colsample_bytree=1`, `colsample_bylevel=1`, `colsample_bynode=1` |
| Reproducibility | Seed 20261209, canonical gauge/target row order, fixed CPU and thread count, record Python and XGBoost versions with platform, input hashes, exact booster configuration and fit receipts |

For each outer fold, pick one shared depth and round count by averaging the clipped equal-basin MAE of both arms over the two inner validation partitions with equal weight. Compute each inner MAE using the same common available cases and the frozen minimum of 30 observed dates per basin. Break exact ties by fewer rounds, then shallower depth. A missing inner partition makes tuning unavailable for that outer fold. In that case use the initial candidate for both arms and record the missing support before scoring. Refit each arm once on all eligible outer-training rows using the chosen shared configuration.

## Development-only inner validation

Derive both inner roles strictly inside each frozen outer-training role. Assign target dates, keep the 90 labels of weather through t for each eligible key, and use discharge targets only in the appropriate inner fit or validation role. Materialize and verify inner roles only after Stage 05 authorization. This same proposal applies to Stage 06.

| Outer design | Two proposed inner validation partitions |
| --- | --- |
| Spatial | Build four whole-group buckets from the eligible outer-training groups. Assign strata using the lexicographically first training gauge ID per group. In sorted stratum and group-ID order assign each group to the bucket with the fewest gauges in that stratum, then fewest total gauges, then lowest bucket index. Hold out bucket 0 and bucket 1 in the two inner splits respectively, across the existing outer-training target interval. Train on the other buckets. |
| Temporal | With outer-training ending on 31 December of year Y, validate on calendar years Y−1 and Y respectively. Each inner training role uses only allowed target dates strictly before its inner validation year. Keep eligible gauges in the existing role. |
| Combined | Build the spatial buckets from the outer-training groups. Pair bucket 0 with Y−1 and bucket 1 with Y. Exclude the corresponding inner validation groups from all inner training and restrict inner training target dates to before the validation year. |

Nested role checks cover unique gauge/target-date keys, group separation where required, strict chronological ordering where required, identical arms, weather cutoffs, training-only preprocessing and disjoint inner/outer validation targets. The precipitation source, seed and configuration use identical deterministic ordering between arms. The outer validation scorer sees targets only after predictions are saved and checksummed. Future test groups and labels stay sealed. The use of prior weather across a role boundary follows the existing calendar-label rule.

## Comparison, interpretation and resources

Retain raw booster outputs in mm/day. Apply `max(0, raw)` identically to both arms for inner selection and scoring. Report raw negative counts and magnitudes alongside held-out MAE, high-flow errors and peak magnitude/timing. Compare E1 to Daymet Ridge and E2 to PARDIG-LR Ridge, and compare both to the same training-only regional median on the exact scored keys. Report paired basin differences with the frozen 30-day block interval and 60-day sensitivity, the three development designs, Population B as a fixed A-fit subset, primary A/A:e scoring and the A-only sensitivity. Retain the existing Q95 and complete-event rules. [Scoring protocol](stage_04_scoring_protocol.md)

Inspect fitted responses to precipitation lags and sums, antecedent temperature and terrain using within-support accumulated local effects or grouped residual summaries on the registered development cases. Use predictor bins defined from the corresponding fold's training data and show case and basin support for interactions such as antecedent rainfall by issue-day rainfall. Treat these as descriptions of model responses. Use the same approved columns and prespecify any diagnostic before reviewing its result.

The largest verified outer training role has 134,460 observed rows. Its 28-column float32 matrix is about 14.4 MiB per arm. Use one fold and arm at a time with a two-vCPU CPU environment, 2–4 GiB RAM and about 1 GiB free working disk for matrices, caches and receipts. The maximum is 228 inner fits plus 38 outer fits. At an assumed 10–60 seconds per fit, allow approximately 1–5 hours of elapsed time on that worker, including overhead, and checkpoint at each completed fold. These are planning estimates. Record measured wall time and peak RSS on the first authorized fold before scheduling the full run. GPU acceleration is optional and would require a separately recorded execution configuration.
