# HydroShift-US | Stage 07 final development training handoff

10 December 2026. Colab completed and verified all seven authorized development computations. The Mac independently checked the final report hash, the Gate C and CPU implementation pins, every receipt, all seven slot ledgers and their payload hashes. The Mac also checked the training bindings and matched each recorded replay digest to its fit receipt.

Stage 06 remains CLOSED CONDITIONAL. Gates A, B and C remain CONDITIONAL PASS. Gate D remains PENDING. The next requested decision covers protected predictor-only inference. Outcome access and scoring require a separate decision.

## Frozen evaluation population

| Population | Catchments | Predictor keys | Manifest SHA-256 |
| --- | ---: | ---: | --- |
| Original | 25 | 143,850 | `b99b25ebfe457ffb2beecad830a70e4f839f8372b6913d327a3e51a6850a6cf1` |
| Primary | 24 | 138,096 | `faa8e7b837c977a3807271c3239b52f71db5f7537c175e8bcdcc913ed1d0fc0e` |
| Stricter sensitivity | 15 | 86,310 | `142dfcd30563be87a429ff4ce8d99594e82ff847c5ffb18d962b1e1c3380937e` |
| Retained hold | 1 | 5,754 | `8751e44a061913c40137f9c596037b956726c4bbcf5a9ef224daf3ec229546ab` |

The 24 primary catchments represent 24 distinct connectivity groups. The 15 fixed stricter catchments form a subset of the primary population. Keep the semi-arid catchment with the 573 m outlet discrepancy and material area differences on hold. The inactive allowlist continues to cover exactly the 24 primary outcome members. The target labels span 1999-04-01 through 2014-12-31 with the frozen 90-day antecedent window and retrospective calendar interpretation. Historical observation windows and PARDIG-LR reconstruction dependencies remain unresolved. [Gate C protocol](stage_07_final_development_training.md) · [Population manifests](../data/interim/stage_07_final_development_v1/populations.json)

## Verified inputs and CPU preflight

- Used all 152,431 training keys across 27 development gauges. The shared mask comprised 143,066 A and 9,365 A:e observations. Both precipitation arms had identical cases and shared features. Training-key SHA-256 `78af6ff088a3f4e9ba10273982589d1c186bd377a78d9dd8fb0479aef434e95f`. [Training inputs](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/training_inputs.json)
- Colab passed all 39 scientific and implementation tests. The unprivileged worker verified read-only inputs, writable output and denial of the archive, protected predictor bundle, synthetic outcome canary and launcher filesystem paths. No Drive mount or GPU device nodes were inside the worker. [Tests](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/tests.json) · [Isolation](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/isolation.json)
- The synthetic LSTM benchmark reproduced initialization, losses and predictions exactly at two CPU threads and float32. It measured 4.365 batches/s at peak RSS 1,001,308,160 bytes. The projection was 22.75 min for 5,960 LSTM batches and 33.44 min with the planning allowance against the 90 min budget. It consumed zero scientific slots and loaded zero development or protected cases. [Synthetic benchmark](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/cpu_benchmark.json)
- The verified preflight reported 12,176,519,168 bytes available RAM, 120,601,149,440 bytes free temporary space and 114,571,091,968 bytes free durable space after preparation. The runtime used the Intel Xeon 2.00 GHz host, Linux x86-64 with glibc 2.39, Python 3.13.18, NumPy 2.4.6, XGBoost 3.4.1 and PyTorch 2.14.1+cu130 in CPU mode. [Runtime](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/runtime.json) · [Capacity](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/execution_capacity.json)

## Computations and replay

The ledger records seven completed starts, one weighted regional median and six regressor fits. E3 and E4 used five epochs with 596 batches each. They shared identical initial parameters and identical batch order within each epoch. Their frozen normalization files have the same SHA-256. The total run took 811.6 s. The fresh isolated CPU process loaded all seven artifacts and exactly reproduced raw predictions and zero-floor predictions for 256 development predictor cases per slot. [Ledger](../data/interim/stage_07_final_development_v1/slots) · [LSTM pairing](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/lstm_pair.json) · [Fresh-process replay](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/fresh_process_replay.json)

| Slot | Payload | SHA-256 |
| --- | --- | --- |
| regional_reference (Weighted regional median) | model.json | `53facceabde39313fc3354229517dad8aa49ffa1eb52ce9bce9973565d9eba13` |
| B1 (Daymet Ridge) | model.npz | `0218b51b06ab72b10447c2acb3bbc3d10208edb928ee2bb08c0d3b7841b00aa5` |
| B1 (Daymet Ridge) | normalization.npz | `27400cfa46d0fb55ade429394372096b5db38046d3a128e6e4165d1f9f9db00f` |
| B2 (PARDIG-LR Ridge) | model.npz | `1593967ab1abde87d499f9b06aed3fe6787922190a1f74f330720096366b92d8` |
| B2 (PARDIG-LR Ridge) | normalization.npz | `2a44f0d626b9af6ce69e24f4de190d69eeaa7688323e0e9e7ca2a27a61685189` |
| E1 (Daymet XGBoost) | model.ubj | `8d341b39251cd79df051b63fed186b5d9c8eb33f34db0c052231ab133d5cbc92` |
| E2 (PARDIG-LR XGBoost) | model.ubj | `50760db4227e9008587f8c58f9ccd6e91a8f58be495e29c50186b7d4dc6b6fc5` |
| E3 (Daymet LSTM) | model.pt | `8d909fd5ba769fb62d9d6255da468389ca49acc7ba59ff78ac7d7a1d1a7ffd49` |
| E3 (Daymet LSTM) | normalization.npz | `48e306aa250f2480ad2b6b4d1704d3aa5a24012a216a0523a3b0b922db58083e` |
| E4 (PARDIG-LR LSTM) | model.pt | `251d8dfc9c3af27c6746e35f94bc808e11162ec84d7250e544d3427c60a8ab7b` |
| E4 (PARDIG-LR LSTM) | normalization.npz | `48e306aa250f2480ad2b6b4d1704d3aa5a24012a216a0523a3b0b922db58083e` |

## Receipt pins

| Artifact | SHA-256 |
| --- | --- |
| [Gate C freeze](../data/interim/stage_07_final_development_v1/gate_c_freeze.json) | `dd73dea2b8526389712375692467bf17f9aed59c4282164e590179f87eb81f06` |
| [Final configuration](../data/interim/stage_07_final_development_v1/final_configuration.json) | `372ba40871efdc8b6e16ffaf3e942e2f110f3ca43e1c02d29ccec68421c44311` |
| [CPU implementation](../data/interim/stage_07_final_development_v1/implementation_cpu_v1.json) | `e230690d95b974b5df4a9407bf62609ba2fbc508b04c82b8cb58534696806422` |
| [CPU benchmark](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/cpu_benchmark.json) | `6c81eff9d6d96061a5e28fe485e66429975ba8b26edadbc87e285c824c7767c0` |
| [Test receipt](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/tests.json) | `3b398f3bcd57d6008071c17f45a7f7dc50784ae4a040fc66d66f48d563869387` |
| [Isolation receipt](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/isolation.json) | `0e1f853227f28c45ea64c29638430be943c2ad305c8f736fa64c9b82e91e2fcb` |
| [Fresh CPU replay](../data/interim/stage_07_final_development_v1/preflight_attempts/20261210T135554-e5d651cb/fresh_process_replay.json) | `77fbcfc8fa20583f5c750586acffc8542490c9cb8a0617b80582e025046af41b` |
| [Final training report](../data/interim/stage_07_final_development_v1/report.json) | `6ed2874b34fb708918f52bbc0a6f4363ebac7910aefc2ab0d66aae7935510e8c` |

## Decision requested from Master Chat

Accept the final development training evidence and authorize protected predictor-only inference over the frozen primary population. Use the seven saved artifacts, the same CPU replay environment and the 138,096 expected predictor keys. Keep the fixed 15-catchment subset for the prespecified sensitivity. Verify the model and preprocessing hashes, match all prediction keys across configurations and preserve raw and zero-floor predictions. Lock the predictions with a fresh isolated replay before requesting any outcome access.

The verified training run recorded zero protected predictor reads, protected outcome reads, protected inference runs, extra selection fits and external acquisition bytes. The final E3 and E4 fits used CPU PyTorch. Historical development LSTM fits used CUDA. Exact replay applies to the saved CPU fits. Disclose the backend difference when comparing development and final LSTM configurations. [CPU execution amendment](stage_07_cpu_execution_amendment.md)

The Colab runtime expired after the successful exit. The receipts and payloads are on Drive and verified locally. Mount Drive and validate the project path in the first cell of the next authorized Colab session. The seven training slots are complete.
