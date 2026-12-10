# HydroShift-US | Stage 07 protected prediction lock handoff

Protected predictor-only inference and exact replay are verified. Colab locked 138,096 rows across 24 approved primary catchments. A fresh isolated CPU process reproduced the complete snapshot byte-for-byte. The Mac verified the canonical report, all 22 receipt hashes, the locked bytes, and all ordered keys and values. Gates A, B and C remain CONDITIONAL PASS. Gate D remains PENDING. [Final report](../data/interim/stage_07_prediction_lock_v1/report.json) · [Local verification](../data/interim/stage_07_prediction_lock_v1/local_prediction_lock_verification.json)

## Compatibility and isolation

All seven scientific tests passed. The independent reconstruction of normalization on 152,431 development keys matched exactly. The two LSTM rainfall channels retained separate statistics and shared the original meteorological and terrain statistics. All seven parameter digests matched. The amended runtime kept the Xeon 2.20 GHz host, Linux x86-64, glibc 2.39, Python 3.13.18, NumPy 2.4.6, XGBoost 3.4.1 and PyTorch 2.14.1+cpu, with two compute threads, one inter-op thread and deterministic float32. [Tests](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/preflight/tests.json) · [Normalization](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/audit/normalization.json) · [Inference isolation](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/predict/isolation.json) · [Runtime](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/predict/runtime_observed.json)

The regional median, both Ridge models and both XGBoost models matched the original development fixture exactly. Each E3 and E4 raw and zero-floor difference fit the 1e-5 mm/day absolute bound. There were zero sign or clipping changes. The original exact cross-runtime comparison remains failed. Two fresh audits in the amended runtime matched byte-for-byte across all seven configurations at zero tolerance. [Original exact replay failure](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T182708-34459af8/audit/compatibility.json) · [Accepted bounded comparison](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/audit/compatibility.json) · [Exact two-process development replay](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/within_runtime_replay.json)

| Slot | Nonidentical of 256, in each output | Over bound | Max absolute (mm/day) | Mean absolute (mm/day) | RMS (mm/day) |
| --- | ---: | ---: | ---: | ---: | ---: |
| E3 | 185 | 0 | 1.90734863e-06 | 6.66768756e-08 | 1.98225726e-07 |
| E4 | 80 | 0 | 4.76837158e-07 | 1.76660251e-08 | 5.08978651e-08 |

## Locked predictor inventory

The snapshot holds 138,096 rows and 16 columns. It covers 1999-04-01 through 2014-12-31 and contains 966,672 finite raw plus 966,672 finite zero-floor values. The fixed 15-catchment subset contains 86,310 keys. The held catchment contributed zero predictions. The lock binds all seven model and preprocessing hashes, the predictor bundle, eligible key file, population manifests and numerical libraries.

Colab locked the 38,625,789-byte file at 00:13:49 IST on 11 December 2026 and verified the full replay at 00:15:22 IST. Drive sync returned owner-write permissions on the two local snapshot files. The Mac verified their hashes before reinstating owner-only read access, then reverified the complete lock with unchanged hashes. [Prediction CSV](../data/interim/stage_07_prediction_lock_v1/snapshot/predictions.csv) · [Lock receipt](../data/interim/stage_07_prediction_lock_v1/snapshot/lock.json) · [Exact protected replay](../data/interim/stage_07_prediction_lock_v1/attempts/20261210T184118-ea669b17/exact_replay.json)

| Item | SHA-256 |
| --- | --- |
| Prediction CSV | 058b7861d16e17aa90dea9c7d174b84f7b435d73d717f8a4e91963c7228d7517 |
| Canonical prediction key stream | 43fcbbd49aa0faae691b2205b1500bd81a48462fbc1270b4707869fd5a95ae16 |
| Eligible predictor key file | 42b81d88bd815e90545d36126da367fec0052c51ee0ea7d288e1490eca5cc48d |
| Frozen predictor bundle report | af602e2df12c0a295637fca5617ec7f487430b7fc899389ca2abcf7518ef5b61 |
| Lock receipt | 071d711d653a3f07c5fc273e8f03b57d6fc3b2bbaf1391771d21f9771d5d118a |
| Exact protected replay receipt | 74a1dfc6b715dd9816002d97946bd861ce13580b5a6dc69d384f6917f74d87e1 |
| Final report | 862bf19869569f9091686ec7aa13ca122112ea1a126629e9d0af26acb4580968 |

Inference and canonical output took 78.50 s. The fresh replay worker took 92.15 s, including launch and receipt persistence. Prediction and replay peak RSS were 632,692,736 and 633,139,200 bytes. The complete run took 247.17 s.

## Negative raw outputs

| Slot | Negative raw values | Largest negative magnitude (mm/day) | Mean negative magnitude (mm/day) |
| --- | ---: | ---: | ---: |
| regional_reference | 0 | 0.000000 | N/A |
| B1 | 33,996 | 4.274081 | 0.786096 |
| B2 | 28,303 | 4.805377 | 0.942343 |
| E1 | 13,948 | 2.360933 | 0.131710 |
| E2 | 14,148 | 1.581913 | 0.120259 |
| E3 | 4,833 | 1.374247 | 0.039632 |
| E4 | 10,179 | 0.448624 | 0.041897 |

[Full negative-value and clipping diagnostics](../data/interim/stage_07_prediction_lock_v1/prediction_metrics.json)

## Master Chat decision requested

Accept the verified prediction lock. Consider a separate authorization to extract the exact 24 protected discharge members and score the locked predictions under the frozen Gate C protocol. The inactive exact allowlist identifies each approved member path, compressed range and checksum. It excludes the held semi-arid catchment. Its SHA-256 is be2ffe06064a1908b850cd89edb846b756a975aedb80c603792a011af39f8d2f. Verify the archive and member hashes before authorized extraction. Preserve raw flows and quality flags, join outcomes only to the locked keys, and retain the primary A/A:e mask, A-only sensitivity and fixed stricter subset. Apply the frozen scoring support rules and account for all excluded keys. [Inactive exact outcome allowlist](../data/interim/stage_07_predictors_v1/predictor_bundle/protected_outcome_allowlist_proposal.json) · [Frozen Gate C protocol](stage_07_final_development_training.md)

The completed run recorded zero protected discharge reads, outcome statistics, independent scoring, new fits and external acquisition bytes. Historical development LSTMs used CUDA. The final LSTMs were trained on CPU with PyTorch 2.14.1+cu130 and ran protected inference on CPU with PyTorch 2.14.1+cpu. The bounded comparison covers the original development fixture. The locked protected output reproduced exactly within the approved inference runtime. Historical Daymet and USGS observation windows and PARDIG-LR reconstruction dependencies remain unresolved. Preserve the retrospective calendar-label interpretation.
