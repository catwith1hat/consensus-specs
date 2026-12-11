# Solo-Friendly `pq-orbit` Protocol Fixes & Improvement Simulation Report

This report documents the protocol upgrades implemented across
[`specs/_features/pq_orbit/`](../specs/_features/pq_orbit/beacon-chain.md) and
quantifies their impact via side-by-side simulations in
[`simulations/pq_orbit_improved_sim.py`](../simulations/pq_orbit_improved_sim.py)
(raw outputs in [`simulations/improved_results.json`](../simulations/improved_results.json),
compared directly against [`simulations/baseline_results.json`](../simulations/baseline_results.json)).

---

## 1. Master Before-vs-After Comparison (Low Consolidation, ~44.4M ETH)

| Defect / Metric | Baseline `pq-orbit` | Solo-Friendly `pq-orbit` | Improvement |
| :--- | :---: | :---: | :--- |
| **1a. Sampled Orbit consensus stake / epoch** | `78.3k ETH` (`0.296%`) | **`1,429.9k ETH` (`5.141%`)** | **18.3× higher Orbit weight** (`+450.5k ETH` FFG revert cost) |
| **1b. Min total-stake cartel to overpower `PROPOSER_SCORE_BOOST`** | `24.4%` *(25% cartel = 41.0% > 40%)* | **`38.43%`** *(60% normalized boost > 39.0%)* | **Restores >1/3 BFT reorg protection** for solo proposers |
| **2a. Single `32 ETH` solo staker annual reward CV (`mean gap`)** | `5.11%` (`23.2h`) | **`4.57%` (`18.5h`)** | **Lower variance & more frequent duties** |
| **2b. `128 ETH` (`4×32` merged) consolidation variance ratio (`CV`)** | `3.91×` worse (`5.03%`) | **`0.95×` (`2.22%`, `4.6h` gap)** | **100% eliminates consolidation penalty** |
| **2c. `512 ETH` (`16×32` merged) consolidation variance ratio (`CV`)** | `15.52×` worse (`5.15%`) | **`0.91×` (`1.10%`, `1.2h` gap)** | **17× lower variance when consolidated** |
| **3a. `2,048 ETH` whale split (`64×32` Orbit) initial slash (`ETH`)** | `0.0023 ETH` *(vs `0.5000` Core)* | **`0.5000 ETH`** *(vs `0.5000` Core)* | **Exact 1:1 initial slashing parity** |
| **3b. `2,048 ETH` whale split 1-epoch correlated fault slash (`ETH`)** | `0.1434 ETH` *(99.54% shelter)* | **`11.813 ETH`** | **82.4× stronger slashing deterrence, `0.00 bps` Orbit APR tax** |
| **4a. Isolated missed Orbit duty penalty (`equiv days`)** | `~0.60 days` *(+`0.97d` lost reward)* | **`0.0028 days`** *(1× base penalty)* | **-99.42% isolated ISP-blip penalty** |
| **4b. `99.7%`-uptime home staker (`mean` / `p01` net yield) vs `40%` lazy** | `99.47%` / `87.61%` *(lazy: `2.50%`)* | **`99.63%` / `89.09%`** *(lazy: `2.94%`)* | **Protects home blips while keeping lazy nodes unprofitable** |
| **5a. `10%` late/unregistered non-core annual principal bleed** | `-2.12% / yr` *(permanent lockout)* | **`0.00% / yr`** *(32-min EL wakeup)* | **Zero principal bleed + post-fork `0x01`/`0x02` recovery** |
| **5b. Bricked proposer blocks/day & wasted Orbit seats/epoch** | `282.6 blocks/day` & `102.4 seats` | **`0.0 blocks/day` & `0.0 seats`** | **100% eliminates bricked slots & dead committees** |
| **6a. `15 Mbps` home proposer upload (`256` / `512` / `1,024` sigs vs `3.0s`)** | `2.91s` / `5.32s` / `10.12s` | **`0.53s` / `0.54s` / `0.57s`** | **Up to 94.4% faster; 2.4s+ margin inside 3.0s Gloas deadline** |
| **6b. Annual beacon signature NVMe storage growth (`8k` attesters)** | `1.48 TB / yr` | **`0.0121 TB / yr` (`12.1 GB/yr`)** | **-99.18% historical SSD storage footprint** |
| **7a. Proposer inclusion reward for `32 ETH` Orbit sig (`Gwei`)** | `1,168 Gwei` *(256× below 8192 Core)* | **`202,622 Gwei`** *(2.7× above 2048 Core)* | **173.5× higher proposer reward/byte + `128`-sig Orbit reserve** |
| **7b. `32 ETH` Orbit sig inclusion under >1,024-sig backlog** | `0.0%` | **`100.0%`** | **Eliminates post-missed-slot Orbit starvation** |

---

## 2. Protocol Fixes Implemented in Executable Spec

### Fix 1: Zero-Penalty Hibernation & Post-Fork `0x01`/`0x02` Execution Activation
* **Spec functions:** `is_pq_active_validator`, `get_pq_active_validator_indices`,
  `get_beacon_proposer_indices`, `process_validator_pq_registration_request`
  ([`beacon-chain.md`](../specs/_features/pq_orbit/beacon-chain.md)), and
  `upgrade_to_pq_orbit` ([`fork.md`](../specs/_features/pq_orbit/fork.md)).
* **Mechanism:** Validators missing pre-fork EIP-8483 registration enter a
  zero-reward, zero-penalty hibernated state (`validator_pq_pubkeys[i] == PQPubkey()`).
  Because `get_pq_active_validator_indices` filters both committee selection and
  `get_beacon_proposer_indices`, hibernated validators never consume Orbit seats
  and never brick slots on `process_randao`. Post-fork
  `process_validator_pq_registration_request` (authenticated strictly by the
  validator's `0x01`/`0x02` execution withdrawal address, with zero reliance on
  BLS) schedules activation at `compute_activation_exit_epoch(current_epoch)`
  (`+5` epochs = `32.0 minutes`), preserving full `MAX_SEED_LOOKAHEAD` shuffling
  immutability. Registering an existing active key from the same withdrawal
  address post-fork also initiates in-protocol consolidation.

### Fix 2: Smooth Stake-Proportional Systematic Orbit (`Orbit-Proper`) + Compact-Block Headroom (`ORBIT_ATTESTER_CAP = 3,072`)
* **Spec functions:** `get_core_and_orbit_indices`, `get_attester_reward_multiplier`,
  `get_flag_index_deltas` ([`beacon-chain.md`](../specs/_features/pq_orbit/beacon-chain.md)).
* **Mechanism:** Replaces uniform-by-validator-count Orbit sampling with Madow
  systematic probability-proportional-to-size (`PPS`) sampling without replacement:
  1. Any non-core validator with $\text{EB}_i \cdot N_{\text{orbit}} \ge S_{\text{pool}}$
     is deterministically promoted to every-epoch duty so all remaining pool
     validators satisfy $p_i = \frac{\text{EB}_i \cdot N_{\text{orbit}}}{S_{\text{pool}}} < 1$.
  2. Cumulative `EB_i * N_orbit` intervals across the RANDAO-shuffled pool are
     intersected with uniform grid points `offset + k * S_pool`, selecting
     *exact* `N_orbit` distinct validators with exact inclusion probability $p_i$
     and single-division `Uint256` inverse-probability reward multiplier
     `S_pool / (EB_i * N_orbit)`.
  3. Because Compact Blocks (Fix 6) eliminate the early-slot upload burst,
     `ORBIT_ATTESTER_CAP` safely scales from `1,024` to `3,072` (`10,240` total
     attesters/epoch, well inside the 8k–16k design envelope), simultaneously
     cutting single `32 ETH` solo-staker variance (`5.11% -> 4.57%`), completely
     curing the `3.91×–15.52×` sub-Core consolidation penalty (`0.91×–0.95×`),
     and boosting sampled Orbit consensus weight **18.3×** (`1.43M ETH/epoch`).

### Fix 3: Proposer Inclusion Reward Parity & Protocol-Reserved Orbit Block Space
* **Spec functions:** `process_attestation`, `process_operations`
  ([`beacon-chain.md`](../specs/_features/pq_orbit/beacon-chain.md)).
* **Mechanism:** `process_attestation` multiplies each Orbit attester's proposer
  reward contribution by `get_attester_reward_multiplier` (`S_pool / (EB_i * N_orbit)`).
  Because `get_base_reward` scales with `EB_i`, `EB_i` cancels out: every 2,200-byte
  Orbit signature represents `~5,548 ETH`-epochs of economic duty in Low
  consolidation and pays **202,622 Gwei** to the proposer (**2.71× more** than a
  `2,048 ETH` Core signature). In addition, `process_operations` enforces
  `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128`, preventing Core signatures from
  occupying more than `896` of a block's `1,024` signature slots even under
  adversarial builders.

### Fix 4: Leaky-Bucket Streak-Smoothed Offline Penalties
* **Spec functions:** `process_orbit_streak_updates`, `get_orbit_penalty_multiplier`,
  `get_flag_index_deltas`, `get_inactivity_penalty_deltas`
  ([`beacon-chain.md`](../specs/_features/pq_orbit/beacon-chain.md)).
* **Mechanism:** `orbit_missed_streaks[index]` implements an asymmetric leaky
  bucket (`+2` per missed sampled Orbit duty, `-1` per timely target hit, floor `0`).
  An isolated miss from a healthy home staker (`streak == 2`) forfeits the scaled
  reward and pays only a **`1×` unscaled base penalty** (**99.42% reduction**),
  recovering to `0` after two normal duties. By contrast, a chronic `40%`-uptime
  lazy validator experiences positive expected drift (`0.60 * 2 - 0.40 * 1 = +0.80/duty`),
  saturating `streak >= ORBIT_PENALTY_RAMP_DUTIES` (`6`) and paying the full
  scaled penalty (`2.94%` net yield vs. `25.75%` under naive instant-reset).

### Fix 5: Duty-Scaled Slashing Parity (Zero "Consolidation Tax" on Solo Stakers)
* **Spec functions:** `slash_validator`, `process_slashings`
  ([`beacon-chain.md`](../specs/_features/pq_orbit/beacon-chain.md)).
* **Mechanism:** Scales initial slashing penalty, recorded `state.slashings`
  weight, and `validator_slash_multipliers[index]` proportional slashing by the
  validator's duty multiplier at slash time (capped at `validator.effective_balance`).
  A `2,048 ETH` whale split across `64 × 32 ETH` Orbit validators now faces the
  **exact same expected initial slash (`0.5000 ETH`)** as a consolidated Core
  validator and **82.4× higher** correlated single-epoch fault loss (`11.81 ETH`
  vs. `0.14 ETH`), closing the slashing shelter without cutting Orbit APR by a
  single basis point.

### Fix 6: Compact-Block Gossip Reconstruction & Finalized Witness Pruning
* **Spec functions:** `compute_pq_signature_digest`, `compress_signed_beacon_block`,
  `reconstruct_signed_beacon_block`, `prune_block_attestation_signatures`
  ([`p2p-interface.md`](../specs/_features/pq_orbit/p2p-interface.md)).
* **Mechanism:** Replaces duplicated 2,200-byte `PQSignature` payloads on the
  early-slot block gossip topic with 8-byte domain-bound digests (`Bytes8`)
  reconstructed against peers' pre-gossiped attestation caches (`2.25 MB -> 8.19 KB`
  for a 1,024-signature catch-up block, cutting 15 Mbps home first-hop upload
  from `10.12s` to **`0.57s`** against Gloas's `3.00s` deadline). Post-finality
  `PrunedAttestation` strips raw 2,200-byte witnesses while retaining
  `signatures_root = hash_tree_root(att.signatures)`, cutting annual SSD storage
  from `1.48 TB/yr` to **`12.1 GB/yr` (-99.18%)**.

### Fix 7: Stake-Normalized Proposer Score Boost
* **Spec function:** `compute_proposer_score`
  ([`fork-choice.md`](../specs/_features/pq_orbit/fork-choice.md)).
* **Mechanism:** Computes `PROPOSER_SCORE_BOOST` relative to total PQ-active
  stake per slot (capped at `MAX_PROPOSER_BOOST_COMMITTEE_PERCENT = 60%` of
  selected slot committee weight), preventing a 25%-total-stake Core cartel
  (`39.03%` of selected slot weight) from overpowering an honest solo proposer's
  boost via LMD-GHOST timing games.
