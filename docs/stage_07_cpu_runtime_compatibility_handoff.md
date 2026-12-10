# HydroShift-US | Stage 07 CPU runtime compatibility handoff

Decision required. The amended Colab runtime passed isolation, numerical library verification, five implementation tests and the independent training-only normalization audit. It failed exact replay for both final LSTM configurations. The runner stopped before protected predictor staging as required by D127. Gates A, B and C remain CONDITIONAL PASS. Gate D remains PENDING. [Runtime amendment](stage_07_cpu_runtime_compatibility_amendment.md)

## Original development fixture

The audit used the same 256 approved development predictor cases per slot. The Mac matched all seven parameter digests to the accepted replay receipt. The weighted median, both Ridge models and both XGBoost models reproduced every raw and zero-floor value exactly.

| LSTM slot | Raw differences | Zero-floor differences | Maximum absolute difference in either output (mm/day) |
| --- | ---: | ---: | ---: |
| E3 | 185 / 256 | 185 / 256 | 1.90734863e-06 |
| E4 | 80 / 256 | 80 / 256 | 4.76837158e-07 |

The independent reconstruction used all 152,431 development training keys across 27 catchments. Both saved LSTM normalizers matched exactly in float32. E3 used the separate Daymet rainfall statistics and E4 used the PARDIG-LR statistics. The four shared meteorological channels and both terrain channels matched exactly. The observed differences occurred across the CPU host and PyTorch build change. This audit establishes a replay mismatch.

The amended Intel Xeon 2.20 GHz host with PyTorch 2.14.1+cpu used two compute threads and deterministic float32. The original replay recorded Intel Xeon 2.00 GHz and PyTorch 2.14.1+cu130 in CPU mode. The live runtime receipt preserves the exact CPU and build differences and numerical library hashes.

## Verified evidence

| Receipt | SHA-256 |
| --- | --- |
| [Normalization](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/audit/normalization.json) | `763a1ce79656d0cee26da944363c021e4e92942e6d8ee3d0c482ef1e425c3e42` |
| [Compatibility](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/audit/compatibility.json) | `24d7f7aab2222153805ea9f833533b0d9b551bcf7a1dc37f85f8d8076aab2da7` |
| [Preflight runtime](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/preflight/runtime_observed.json) | `92f590d3b6268e1aeac0a26fe0e18986afd4faf0300ebbc9ade3df530c373852` |
| [Preflight isolation](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/preflight/isolation.json) | `be402e463bea631b46be7acea1d79af7b10f0272760706b4184521cc3b15a530` |
| [Audit isolation](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/audit/isolation.json) | `cc3638fe256b48b0f993390071d6a05a3c421a41282e9c7cae6e208449c931ee` |
| [Preflight tests](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/preflight/tests.json) | `31e9a4c4808f7a17df061322c78d428aa21f17fb48d56eef9ab09ba41efe65b5` |
| [Original development replay](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/fresh_process_replay.json) | `77fbcfc8fa20583f5c750586acffc8542490c9cb8a0617b80582e025046af41b` |

The audit recorded zero model fits, zero protected predictor reads and zero outcome reads. The synced attempt contains no protected inference or replay stage. There is no prediction snapshot. The exact 24-member outcome allowlist remains inactive. Await Master Chat disposition of the failed runtime compatibility gate before protected inference.
