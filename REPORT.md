# Post-Quantum Consensus Fast-Path Report: Upstream `pq-orbit` vs. `pq-orbit-cat`, Solo-Staker Failure Modes, and Function-by-Function Analysis

*Repository context*: Comparative analysis and executable specification review on
branch `pq-orbit-cat`, comparing **Upstream `pq-orbit`**
(`ethereum/consensus-specs:pq-orbit` at `fcf6be687`, implemented in
`specs/_features/pq/` atop Heze + `EIP-8530` / `EIP-8205` / `EIP-8531`) against
**`pq-orbit-cat`** ([`specs/_features/pq_orbit/`](specs/_features/pq_orbit/beacon-chain.md),
implementing Solo-Friendly `pq-orbit` fixes), alongside primary data from
`ethlabs-org:pq-fast/gloas-min`, `jvm-libp2p` unaggregated-signature P2P
simulations, `nakamoto.kyne.eu` mainnet operator attribution data, and the
sibling `dynamic-finality` branch.

- **`pq-orbit-cat` executable specification**:
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md),
  [`fork.md`](specs/_features/pq_orbit/fork.md),
  [`fork-choice.md`](specs/_features/pq_orbit/fork-choice.md),
  [`p2p-interface.md`](specs/_features/pq_orbit/p2p-interface.md),
  [`validator.md`](specs/_features/pq_orbit/validator.md)
  (verified by [`test_pq_orbit.py`](tests/core/pyspec/eth_consensus_specs/test/pq_orbit/test_pq_orbit.py))
- **Quantitative simulations & sub-reports**:
  [`pq_orbit_baseline_sim.py`](simulations/pq_orbit_baseline_sim.py)
  ([`baseline_results.json`](simulations/baseline_results.json),
  [`pq_orbit_baseline_defect_report.md`](reports/pq_orbit_baseline_defect_report.md))
  and [`pq_orbit_improved_sim.py`](simulations/pq_orbit_improved_sim.py)
  ([`improved_results.json`](simulations/improved_results.json),
  [`pq_orbit_improvement_report.md`](reports/pq_orbit_improvement_report.md))
- **Upstream `pq-orbit` reference**: local branch `pq-orbit` tracking
  `upstream/pq-orbit` (`fcf6be687`, `specs/_features/pq/`)

---

## 1. Executive Summary

Replacing Ethereum's 96-byte aggregatable BLS12-381 signatures with
`1,894`-byte unaggregated hash-based `leanXMSS` signatures (~20× larger, with no
native aggregation) on an emergency ~Q1 2027 (`pqai`) timeline—before `leanVM`
recursive STARK aggregation is formally verified, audited, and battle-tested—creates
a sharp three-way trilemma between **(1) shipping without `leanVM`**, **(2)
preserving 12.8-minute finality**, and **(3) maintaining full-stake economic
security and 32 ETH solo-staker viability**.

Comparing **Upstream `pq-orbit`** (`specs/_features/pq/`, `184` classes and
functions) against **`pq-orbit-cat`** (`specs/_features/pq_orbit/`, `59` classes
and functions + Monte Carlo simulations) shows that **the two branches solve
almost completely complementary halves of the problem**:

### What Upstream `pq-orbit` Gets Right (Cryptographic, ePBS & Store Completeness)
1. **End-to-end post-quantum surface (`EIP-8530` + `EIP-8205` + `EIP-8531`)**:
   Backed by real `py-lean-pq` `leanXMSS` (`36`-byte `XMSSPubkey`, `1,894`-byte
   `XMSSSignature` with embedded leaf counter), depth-32 `shake256` Merkle
   `VRFProof` RANDAO (`1,188 B` proof against `Validator.vrf_root`, eliminating
   non-unique XMSS signature RANDAO grinding), complete removal of forgeable BLS
   consensus surfaces (`SyncCommittee` + light client, `BLSToExecutionChange`,
   in-block `voluntary_exits` replaced by EL `VoluntaryExitRequest`, in-block
   `payload_attestations` replaced by wire-only `PTC_SIZE_PQ = 32` +
   `has_payload_vote_margin`), and `EIP-8205` post-fork deposit/builder
   preregistration to prevent deposit front-running.
2. **Core stability & cross-fork store engineering**: Introduces a `3`-epoch
   cached `state.attesting_sets` ring buffer, per-epoch hash tie-breaking
   (`get_core_rank`), a Core entry churn gate
   (`compute_core_indices_and_update_churn`) paired with an updated
   `compute_weak_subjectivity_period`, `retarget_pending_operations` during
   fork-time consolidations, `get_attester_base_reward` proposer-reward scaling,
   a single global attestation subnet (`ATTESTATION_SUBNET_COUNT_PQ = 1`), and
   cross-fork fork-choice state upgrading (`upgrade_store_states`,
   `pre_upgrade_block_states`).

### Eight Major Defects & Newly Uncovered Bugs in Upstream `pq-orbit` (Solved or Mitigated by `pq-orbit-cat`)
1. **`0.000%` Orbit consensus weight, smaller `6,144` Core, & `45.7%` cartel
   `PROPOSER_SCORE_BOOST` breach *(Coupled to consolidation incentives)***:
   Confirming `dschawid`'s forum question in code, upstream
   `process_justification_and_finalization` and `get_fork_choice_indices`
   **explicitly intersect voters with `core` only**, giving the `2,048` Orbit
   attesters **`0.000%` FFG and LMD-GHOST weight** (despite putting `3.88 MB/ep`
   of Orbit signatures on-chain). Combined with cutting `CORE_SIZE` from `7,168`
   to **`6,144`**, Low-consolidation finalizing stake drops to **`24.30M ETH`
   (`54.8%`)** (`8.10M ETH` FFG revert cost, `-45.3%` vs. Gasper; or **`12.58M
   ETH` / `28.3%`** if whales stop at `2,048 ETH`), and a `25%` total-stake
   cartel controls **`45.66% > 40%`** of Core slot weight (`calculate_committee_fraction`
   uses Core only, with unadjusted `PROPOSER_SCORE_BOOST = 40%`). *Note*: As
   shown in Section 5.1, this finality drop only persists if consolidation
   stalls—with real consolidation incentives, `81%–91%` of non-Core stake merges
   into Core (`93%–99%` finality security).
2. **Broken post-fork `>2,048 ETH` `MaxEB` (`EIP-8148` half-implementation bug)
   & negative private incentive to consolidate `>2,048 ETH` *(Critical)***:
   Upstream reads `MaxEB` from `withdrawal_credentials[1:3]`
   (`get_max_effective_balance`, defaulting `0x0000` to **`2,048 ETH`**), *but
   omits `EIP-8148`'s `MaxEBRequest` and leaves `switch_to_compounding_validator`
   writing `0x0000`*. Consequently, **every existing `0x02` validator and every
   post-fork `0x01 → 0x02` validator is permanently locked at `MaxEB = 2,048 ETH`
   post-fork** (top-ups and post-fork `EIP-7251` consolidations above `2,048 ETH`
   are immediately swept back out unless the validator fully exits and
   re-deposits!). Worse, even when `8,192 ETH` *is* set, private incentives to
   merge `4 × 2,048 → 1 × 8,192 ETH` are net **negative** (`0.00 bps` base APR
   gain, **`-4.43 bps/yr`** lost `0x02` auto-compounding when pinned at the
   `8,192 ETH` cap, **`16.0×` higher** quadratic self-correlated slashing, and
   `4.32×` single-key fault blast radius).
3. **`72.8-day` (`16,384`-epoch) forced exit on unregistered validators—and on
   dropped `0x01`-target fork consolidations *(Critical)***: Upstream
   `compute_validators` irreversibly force-exits every unregistered validator at
   `PQ_FORK_EPOCH` with `UNREGISTERED_VALIDATOR_WITHDRAWABILITY_DELAY = 16,384`
   epochs (**`72.82 days`** of zero-yield lockup, plus full deposit-queue
   re-entry, with post-fork `ValidatorPQRegistrationRequest` disabled). Worse,
   if an operator registers `PQ_CONSOLIDATION_PREFIX` pointing to a `0x01` (or
   exited/slashed) target, `merge_consolidation_registrations` silently deletes
   the consolidation entry and **`compute_validators` punishes all those source
   validators as unregistered with the `72.82-day` lockup**! `pq-orbit-cat`
   instead uses **zero-penalty hibernation** with **`32.0-minute` (`+5` epoch)
   post-fork `0x01`/`0x02` wakeup** and auto-upgrades `0x01` merge targets to
   `0x02`.
4. **Inherited `get_total_active_balance` override bug (`1.8×–3.5×` churn
   compression & Core proportional-slashing inflation) *(Critical)***: Because
   upstream overrides `get_active_validator_indices` to return only `core +
   orbit` (`8,192` validators) without overriding `get_total_active_balance`,
   inherited `get_activation_churn_limit`, `get_exit_churn_limit`,
   `get_consolidation_churn_limit`, and `get_core_entry_churn_limit` shrink by
   **`1.8×–3.5×`** (`core_entry_churn` drops to `96–186 ETH/epoch`, requiring
   `45–86` epochs per single `8,192 ETH` Core entrant!), while `process_slashings`
   divides `3 * sum(slashings)` by `core + orbit` stake instead of
   `get_total_active_stake`, **inflating Core proportional slashings `1.8×–3.5×`**.
5. **Sub-Core consolidation variance paradox (`3.9×–16.0×` variance inflation) &
   unscaled `32 ETH` Orbit slashing shelter (`~99%` reduction)**: Upstream
   `compute_orbit_indices` uses uniform-by-validator-count sampling (`ORBIT_SIZE =
   2,048`), still punishing `16 × 32 → 512 ETH` sub-Core merges with `16×` higher
   variance (`0.91% → 3.63%` CV), while unscaled Orbit slashing lets a `2,048 ETH`
   whale split into `64 × 32 ETH` Orbit keys cut 1-epoch accidental fault
   slashing by `~99%`. `pq-orbit-cat` cures both via Madow PPS `Orbit-Proper`
   and duty-scaled slashing parity (`0.00 bps` solo tax).
6. **Unbuffered `109×` single-miss Orbit penalty shock & broken Orbit inactivity
   leak dynamics**: Upstream `get_flag_index_deltas` applies the full `109.4×`
   (`224,024 / 2,048`) penalty on a single unlucky 6.4-minute home-ISP blip,
   while `process_inactivity_updates` advances and recovers non-Core
   `inactivity_scores` `109×` slower than Core. `pq-orbit-cat` reduces isolated
   1-miss home-ISP penalties by **`-99.4%`** via an asymmetric `+2 / -1`
   leaky-bucket streak ramp while still crushing chronic lazy nodes.
7. **Residual anti-Orbit inclusion starvation (`2.4×–119×/byte`), `MAX_ATTESTATIONS_PQ
   = 16` group eviction & slashing budget exhaustion**: Upstream's
   `get_attester_base_reward` scales by `N_pool / N_orbit`, which still leaves a
   `32 ETH` Orbit signature paying **`2.35×` (Low), `5.04×` (Medium), to `119×`
   (High) less proposer reward per byte** than an `8,192 ETH` Core signature;
   `MAX_ATTESTATIONS_PQ = 16` drops minority-view Orbit `AttestationData` groups
   after missed slots; and `2` `AttesterSlashing`s (`1,024` sigs) consume **100%**
   of `compute_block_attestations`'s `signature_budget`, starving all
   attestations. `pq-orbit-cat`'s PPS multiplier achieves exact stake-independent
   per-byte parity (`202,622 Gwei`, `2.71×` a `2,048 ETH` Core sig) plus
   `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128`.
8. **Home-proposer `8.79s` upload cliff vs. Gloas's `3.00s` cutoff (`1.28–5.10
   TB/yr` unpruned disk growth)**: Even though upstream `ATTESTATION_SUBNET_COUNT_PQ
   = 1` already delivers 100% of `SingleAttestation`s (`1,894 B`) to every node
   ahead of block proposal, `SignedBeaconBlock` re-broadcasts up to `1,024 ×
   1,894 B = 1.94 MB` of raw signatures (`2.58s` steady / **`8.79s` catch-up**
   first-hop upload on a `15 Mbps` home uplink across `D = 8` peers, breaching
   Gloas's `3.00s` deadline). Pairing `ATTESTATION_SUBNET_COUNT_PQ = 1` with
   `pq-orbit-cat`'s `SignedCompactBeaconBlock` (`8`-byte digests) shrinks
   in-block signatures by **`-99.6%` (`1.94 MB → 8.2 KB`, `0.57s` upload)** and
   cuts NVMe growth by **`-99.2%` (`12.1 GB/yr`)**.

---

## 2. Hard Constraints, Mainnet Consolidation Wall & `dynamic-finality` Verification

### 2.1 Why `leanXMSS` Ships Months Ahead of `leanVM`
- **`leanXMSS` (`py-lean-pq`)**: Concrete hash-based signature scheme (`36`-byte
  public key, `1,894`-byte signature carrying its `Uint64` leaf index across
  `2^32` leaves). Self-contained cryptographic surface suitable for Q1 2027
  audits.
- **`leanVM`**: Custom recursive STARK proving/merging VM required to aggregate
  tens of thousands of `leanXMSS` signatures per slot. Responsible formal
  verification, Spring 2027 audits, remediation, and multi-client devnets push
  any `leanVM`-dependent fork to mid-2027 or later.

### 2.2 Gloas `3.00s` Deadline & `jvm-libp2p` GossipSub Benchmarks
Heze inherits Gloas's ePBS (`EIP-7732`) slot schedule with a **`3.00-second`**
attestation deadline (`ATTESTATION_DUE_BPS_GLOAS = 2500`). Anton Nashatyrev's
`jvm-libp2p` simulations (1,000 nodes including `50/25 Mbps` home nodes, `1,856 B`
signatures, `500 KiB` EL payload + `21` blobs) show:
- **Monolithic `2,000 KiB` block (~1,000 sigs)**: Arrives at `50/25 Mbps` home
  receivers at **`5.52s p99`** (`13.2` duplicate copies = `43 MB/slot`), missing
  the `3.00s` cutoff.
- **Chunked `125 × 16 KiB` block (`2,000 KiB`)**: Drops receiver arrival to
  **`2.91s p99`** (`3.7` copies) at 32k validators, while `4,000 KiB` saturates
  `50/25 Mbps` links until `7.5s` (**`9.17s p99`**).
- **Unmodeled home-proposer uplink cliff**: Those `jvm-libp2p` runs assumed a
  **10 Gbit pool node** originated every block with `0 ms` verification time. A
  home proposer on `15–25 Mbps` uplink originating `2,000 KiB` across `D = 4–8`
  mesh peers spends **`2.6s–8.8s`** on first-hop upload alone unless signature
  bytes are replaced by compact digests (`Section 4.7`).

### 2.3 Empirical Mainnet Consolidation Limits (`nakamoto.kyne.eu`, Dec 5, 2026)
Across `44,388,944 ETH`, `742,248` active validators, `7,773` operators, and
`32,626` distinct withdrawal addresses (Operator Nakamoto = `8`; top 30
operators = `72.8%`; `24,636` single-validator `32 ETH` addresses holding only
`0.79M ETH` = `1.8%` of stake), non-commingling per-withdrawal-address
consolidation hits a hard floor of **`50,760` validators at `MaxEB = 2,048`**,
**`40,939` at `MaxEB = 4,096`**, and **`36,507` at `MaxEB = 8,192 ETH`**:

| Seat Cap | `MaxEB` | Min Validators (`Per-Address`) | Lowest Kept Balance | Stake Excluded (`Per-Address`) | Small Operators Cut (of `7,252`) | Mid Operators Cut (of `491`) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **8,000** | `2,048 ETH` | `50,760` | `2,048 ETH` *(tie)* | **`28.00M ETH` (`63.1%`)** | **`7,252` (`100%`)** | `478` (`97.4%`) |
| **8,000** | `8,192 ETH` | **`36,507`** | **`801 ETH`** | **`2.58M ETH` (`5.8%`)** | **`6,865` (`94.7%`)** | `40` (`8.1%`) |
| **16,000** | `2,048 ETH` | `50,760` | `2,048 ETH` *(tie)* | **`11.62M ETH` (`26.2%`)** | **`7,252` (`100%`)** | `358` (`72.9%`) |
| **16,000** | `8,192 ETH` | **`36,507`** | **`63 ETH`** | **`0.67M ETH` (`1.5%`)** | **`3,707` (`51.1%`)** | `25` (`5.1%`) |

Thus **(a) `MaxEB >= 8,192 ETH` (unlocked for existing `0x02` validators, not
just new deposits!) is mandatory**, and **(b) 100% of single `32 ETH` solo
stakers remain outside an 8k–16k Core even under maximum per-address
consolidation**.

### 2.4 Why No-`leanVM` Dynamic Finality (`dynamic-finality` Branch) Takes `5–12.5 Hours` at `750k` Validators
In the sibling `dynamic-finality` branch, one full pass through `V` active
validators is `1` dynamic epoch of `L = ceil(V / C)` 12-second slots (`1.0×`
cycle justifies; **`2.0×` cycles** finalizes a checkpoint; **`2.5×` cycles**
finalizes an average transaction). Its default `ATTESTER_CAP_PER_SLOT = 6,250`
(`48 min` ckpt / `60 min` avg at `750k` validators) requires **`leanVM`
aggregation** (`6,250 × 1,894 B = 11.29 MiB/block > 10 MiB MAX_PAYLOAD_SIZE`).
Without `leanVM`, cycling through today's **`~750,000` validators** takes:
- **`C = 256` sigs/block** (`4×` catch-up room): `2,930` slots = **`9.77 h`
  cycle**, **`19.53 h` ckpt finality**, **`24.42 h` avg tx finality**.
- **`C = 500` sigs/block** (`2×` catch-up room under `~2 MiB` ceiling): `1,500`
  slots = **`5.00 h` cycle**, **`10.00 h` ckpt finality**, **`12.50 h` avg tx
  finality** (stretching ePBS builder payment lockups to `5–10 h`, `256`-epoch
  withdrawability delay to `53.3 days`, and dropping per-slot LMD-GHOST weight
  `46.9×` to `29.6k ETH/slot`).
- **`C = 1,000` sigs/block** (`2.91s p99` chunked ceiling, `0%` catch-up room):
  `750` slots = **`2.50 h` cycle**, **`5.00 h` ckpt finality**, **`6.25 h` avg
  tx finality** (only reaching `14.8–29.6 min` ckpt finality if consolidated to
  the `36,507`-validator per-address floor).

---

## 3. High-Level Architectural Matrix: `pq-fast/gloas-min` vs. Upstream `pq-orbit` vs. `pq-orbit-cat`

| Design Dimension | `pq-fast/gloas-min` (`Top-N + Reserve`) | Upstream `pq-orbit` (`specs/_features/pq/`) | `pq-orbit-cat` (`specs/_features/pq_orbit/`) |
| :--- | :--- | :--- | :--- |
| **Core / Orbit Seats (`Total / Epoch`)** | `16,384` Top-N + passive Reserve (`16,384`) | **`6,144` Core (`3/4`) + `2,048` Orbit (`1/4`) (`8,192`)** | **`7,168` Core + `3,072` Orbit (`10,240`, Compact-Block enabled)** |
| **Orbit Sampling Rule** | None (`90%` passive pay, `0` votes) | **Uniform by validator count** (`compute_orbit_indices`) | **Stake-proportional Madow PPS** (`Orbit-Proper`) |
| **Orbit Weight in FFG & LMD-GHOST** | `0.00%` | **`0.000%` (explicitly Core-only in FFG & fork choice!)** | **`5.14%` (`1.43M ETH/ep` in Low; Core + Orbit both count)** |
| **Low-Consolidation FFG Revert Cost** | `~11.8M ETH` *(at `16k` seats)* | **`8.10M ETH`** (`24.30M ETH` Core = `54.8%` of stake) | **`9.27M ETH`** (`27.83M ETH` Core+Orbit; `13.8–14.6M` consolidated) |
| **Min Cartel to Beat `PROPOSER_SCORE_BOOST`** | `~33%` *(at `16k` seats)* | **`21.9%` in Low (`45.7% > 40%` slot share; `11.3%` uncons.)** | **`38.43%` (`> 1/3` BFT via stake-normalized `compute_proposer_score`)** |
| **Core Churn & Tie-Breaking** | `process_seat_updates` (freezes `<= 128 ETH`) | **`compute_core_indices_and_update_churn` + hash `get_core_rank`** *(churn bug: uses `core+orbit` stake)* | Epoch top-`N` sort *(should adopt upstream churn gate fixed to `get_total_active_stake`)* |
| **Unregistered Validator Handling at Fork** | Force-exited (`16,384`-epoch = `72.8d` delay) | **Force-exited for `72.82 days` (`16,384` ep) + full re-deposit** | **Zero-penalty hibernation + `32.0-min` (`+5` ep) post-fork EL wakeup** |
| **Fork-Time Mass Consolidation** | None | `PQ_CONSOLIDATION_PREFIX` + `retarget_pending_operations` *(bug: `0x01` target drops & force-exits sources for `72.8d`!)* | Shared `(withdrawal_address, pq_pubkey)` merge; **auto-upgrades `0x01 → 0x02`** |
| **Post-Fork `MaxEB = 8,192 ETH` Access** | Automatic for all `0x02` | **Broken for existing `0x02` & `0x01→0x02` (`withdrawal_credentials[1:3] == 0` locked at `2,048 ETH`!)** | **Automatic `8,192 ETH` for all `0x02` validators** |
| **Sub-Core (`<2,048 ETH`) Merge Variance** | Frozen EB in Reserve | **`3.9×–16.0×` higher variance** (`512 ETH` merged: `3.63%` vs `0.91%`) | **Cured (`0.91×–0.95×` variance; `512 ETH` merged: `1.10%` CV)** |
| **Isolated 1-Miss Home-ISP Blip Penalty** | N/A in Reserve | **`109.4×` full scaled penalty immediately** | **`1×` base penalty (`-99.42%` shock via `+2/-1` leaky-bucket ramp)** |
| **`32 ETH` Orbit Slashing Shelter** | N/A in Reserve | **Unscaled Orbit slash (`~99%` shelter) + `1.8×` Core slash bug** | **Duty-scaled slashing parity (`1:1` initial, `82.4×` 1-ep deterrence)** |
| **Proposer Inclusion Parity & Congestion** | Core only | `get_attester_base_reward` (`N_pool/N_orb`: **`2.4×–119×/B` gap**, `MAX_ATTESTATIONS_PQ=16`, **0 reserve**) | PPS multiplier (**`202,622 Gwei` exact parity/B**) + `128`-sig Orbit reserve (`100%` inclusion) |
| **Block Gossip Size & Home Upload (`15 Mbps`)** | `~2.0 MB` raw (`8.8s` catch-up) | **`1,894 B` raw in `SignedBeaconBlock` (`2.58s–8.79s`; `1.28 TB/yr`)** despite `1` global subnet! | **`SignedCompactBeaconBlock` (`8 B` digests: `8.2 KB`, `0.53–0.57s` upload; `12.1 GB/yr` pruned)** |
| **PQ Crypto, VRF RANDAO & BLS Removal** | `py-lean-pq` + `VRFProof` + EL exits | **Production-grade `EIP-8530/8205/8531` (`py-lean-pq`, `VRFProof`, wire-only `PTC=32`, EL exits & prereg)** | Self-contained WOTS+-Merkle model *(should adopt upstream `EIP-8530/8205/8531` layer)* |

---

## 4. Function-by-Function Comparison: Upstream `pq-orbit` vs. `pq-orbit-cat`

Every modified or new type, container, and function across Upstream `pq-orbit`
(`specs/_features/pq/{beacon-chain,fork,fork-choice,p2p-interface,validator,builder,weak-subjectivity}.md`
plus `specs/heze/beacon-chain.md` and `specs/gloas/fork-choice.md`) and
`pq-orbit-cat` (`specs/_features/pq_orbit/{beacon-chain,fork,fork-choice,p2p-interface,validator}.md`)
is compared below across seven functional subsystems.

### 4.1 Types, Constants, Presets & SSZ Containers

| Upstream `pq-orbit` (`specs/_features/pq/`) | `pq-orbit-cat` (`specs/_features/pq_orbit/`) | Function-by-Function Technical Comparison & Assessment |
| :--- | :--- | :--- |
| `XMSSPubkey(Bytes36)`, `XMSSSignature(ByteVector[1894])`, `XMSSSignatures(ByteList)` | `PQPubkey(Bytes32)`, `PQSignature(ByteVector[2200])`, `PQAttestationSignatures(ProgressiveList[PQSignature])` | **Upstream wins on real `py-lean-pq` geometry** (`36 B` pubkey, `1,894 B` signature). **`pq-orbit-cat`'s `ProgressiveList[PQSignature]`** gives per-signature Merkleized SSZ roots (`signatures_root`), enabling trustless post-finality witness pruning (`PrunedAttestation`) unlike flat `ByteList`. |
| `VRFRoot(Bytes36)`, `VRFProof(Vector[Bytes36, 33])` (`VRF_TREE_DEPTH = 32`) | *(Not present; `BeaconBlockBody.randao_reveal: PQSignature`)* | **Upstream wins decisively**: `leanXMSS` signatures are stateful/non-unique, so signature-based `randao_reveal` is grindable by varying the leaf index; pre-committed `VRFRoot` + `VRFProof` (`1,188 B`) makes RANDAO ungrindable. |
| `AttestingSet(epoch, core, orbit, orbit_candidate_count)`, `AttestingSets(Vector[AttestingSet, 3])`, `AttestingSetIndices(LIMIT=16384)` | *(Computed deterministically from state + RANDAO lookahead via `get_core_and_orbit_indices`; state adds `OrbitMissedStreaks`, `ValidatorSlashMultipliers`)* | **Complementary**: Upstream's 3-epoch `state.attesting_sets` ring buffer (`ATTESTING_SET_EPOCHS = 3`) is O(1) at slot/gossip lookup and supports stateful Core entry churn (`core_entry_balance: Gwei`). `pq-orbit-cat`'s `OrbitMissedStreaks` (`Uint8`) and `ValidatorSlashMultipliers` (`Uint16`) add `<2.3 MB` at 750k validators to support streak-smoothed penalties and slashing parity. |
| `Validator(pubkey: XMSSPubkey, vrf_root: VRFRoot, ...)` & `Builder(pubkey: XMSSPubkey, ...)` | `Validator` keeps `BLSPubkey`; state stores sidecar `ValidatorPQPubkeys` & `ValidatorPQActivationEpochs` | **Upstream is cleaner for full BLS deprecation** (replacing `pubkey` in-place and migrating `Builder` too), *provided* hibernation is represented via a sentinel/legacy pubkey check rather than forced `72.8-day` exit (`Section 4.3`). |
| `Attestations(LIMIT = MAX_ATTESTATIONS_PQ = 16)`, `MAX_ATTESTATION_SIGNATURES_PER_BLOCK = 1024` | `Attestations(LIMIT = MAX_ATTESTATIONS_PQ_ORBIT = 1024)`, `MAX_ATTESTATION_SIGNATURES_PER_BLOCK = 1024`, `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128` | **Bug/bottleneck in upstream**: Capping `MAX_ATTESTATIONS_PQ = 16` distinct `AttestationData` groups per block (when Gloas has 2 payload-status `data.index` values per slot across 32+ slots) evicts minority/late Orbit votes during missed-slot catch-up, with zero reserved Orbit block space. |
| `BeaconBlockBody`: removes `voluntary_exits`, `sync_aggregate`, `bls_to_execution_changes`, `payload_attestations`; `TIMELY_SOURCE_WEIGHT=15`, `TIMELY_TARGET_WEIGHT=27` (`SYNC_REWARD_WEIGHT=0`) | `BeaconBlockBody`: retains legacy Heze fields alongside PQ `randao_reveal` and `attestations` | **Upstream wins**: Removing all 4 legacy BLS block fields closes post-quantum BLS-forgery DoS vectors and cleanly reallocates `2/64` sync-committee issuance to source (`14→15`) and target (`26→27`) flags. |
| `ExecutionRequests` + `ValidatorPreregistrationRequest` (`0x07`), `BuilderPreregistrationRequest` (`0x08`), `VoluntaryExitRequest` (`0x09`); `DepositRequest`/`WithdrawalRequest`/`ConsolidationRequest`/`Builder*Request` use `XMSS_DEPOSIT_PREFIX (Bytes12()) + XMSSPubkey` | Retains Heze `ExecutionRequests` and reuses `ValidatorPQRegistrationRequest` post-fork | **Upstream wins on post-fork new-entrant & builder plumbing** (`EIP-8205` + `EIP-8531` + `12`-zero-byte prefix in `Bytes48` avoiding BLS collisions), **except** upstream drops `ValidatorPQRegistrationRequest` post-fork instead of keeping it for hibernated validator recovery. |
| `PayloadTimelinessCommittee(LENGTH = PTC_SIZE_PQ = 32)` | Retains Heze `PTC_SIZE = 512` | **Upstream wins**: `32` wire-only XMSS PTC votes/slot (`~60 KB/slot` gossip) vs. `512` (`~1 MB/slot`) cuts intra-slot PTC bandwidth `16×`. |
| *(No compact-block or pruned-witness containers)* | `CompactAttestation`, `CompactBeaconBlockBody`, `CompactBeaconBlock`, `SignedCompactBeaconBlock`, `PrunedAttestation` (`PQSignatureDigests` of `Bytes8`) | **`pq-orbit-cat` wins on P2P & storage**: Shrinks block signature payload `99.6%` (`1.94–2.25 MB → 8.2 KB`) and post-finality disk growth `99.2%`. |

### 4.2 Cryptography, Signing Roots & VRF RANDAO

| Upstream `pq-orbit` Function | `pq-orbit-cat` Equivalent | Technical Comparison |
| :--- | :--- | :--- |
| `shake256(data) -> Bytes36` | `sha256` WOTS+ chains (`compute_pq_wots_digits`, `compute_pq_wots_chain`) | Upstream binds directly to `hashlib.shake_256` (`36`-byte outputs matching `py-lean-pq` field packing). |
| `xmss_sign(privkey, leaf_index, message)`, `xmss_verify(pubkey, message, signature)` + `XMSSLeafCounter` / `get_next_xmss_leaf_index` (`validator.md`) | `verify_pq_signature(pubkey, signing_root, signature)` | Upstream integrates real `py-lean-pq` pruned/full `leanXMSS` verification and explicitly specifies stateful one-time leaf counter persistence starting at leaf `1` (leaf `0` signs the EIP-8483 PoP). |
| `compute_signing_root(ssz_object, domain) -> Bytes36` | Standard `32`-byte `compute_signing_root` | Upstream zero-pads `32`-byte `SigningData` roots with `Bytes4()` to `36` bytes as required by `py-lean-pq`. |
| `compute_vrf_secret`, `compute_vrf_leaf`, `compute_vrf_node`, `compute_vrf_root`, `compute_vrf_proof`, `is_valid_vrf_proof`, `process_randao` | `process_randao` (verifies `PQSignature` over `epoch`, mixes `sha256(body.randao_reveal)`) | **Upstream wins**: `compute_vrf_leaf(secret, slot)` commits to one secret per slot across `2^32` slots (~1,634 years at 12s slots); `process_randao` verifies the 32-level Merkle branch against `validator.vrf_root` and mixes `proof[0]`, eliminating XMSS non-uniqueness RANDAO grinding. |
| `verify_block_signature`, `get_block_signature`, `get_attestation_signature`, `get_payload_attestation_message_signature`, `get_signed_proposer_preferences`, `get_execution_payload_bid_signature`, `get_execution_payload_envelope_signature`, `verify_execution_payload_bid_signature`, `verify_execution_payload_envelope_signature` | `verify_block_signature` (only block, RANDAO, and attestations migrated in prototype) | **Upstream is complete**: Migrates all 7 validator and builder signing domains (`BEACON_PROPOSER`, `BEACON_ATTESTER`, `PTC_ATTESTER`, `PROPOSER_PREFERENCES`, `BEACON_BUILDER` bids & envelopes) to `leanXMSS`. |

### 4.3 Fork Upgrade, Mass Consolidation, Unregistered Validators & `MaxEB`

| Upstream `pq-orbit` Function | `pq-orbit-cat` Equivalent | Technical Comparison & Newly Uncovered Upstream Bugs |
| :--- | :--- | :--- |
| `process_validator_pq_registration_request` (modified in `specs/heze/beacon-chain.md` to check 36B uniqueness or `PQ_CONSOLIDATION_PREFIX + target_bls_pubkey`; **removed post-fork**) | `process_validator_pq_registration_request` (**kept active post-fork** with `+5`-epoch `compute_activation_exit_epoch` wakeup & post-fork shared-key consolidation) | **Major resilience gap in upstream**: Removing PQ registration post-fork makes missing the pre-fork deadline irreversible (forcing a `72.82-day` exit + full re-deposit). Keeping `0x01`/`0x02`-authenticated registration open post-fork costs ~25 lines of spec code and lets late solo stakers wake in `32 minutes`. |
| `get_consolidation_targets`, `apply_upgrade_consolidation`, `settle_consolidation_target`, `retarget_pending_operations`, `merge_consolidation_registrations` (`fork.md`) | Mass-consolidation loop inside `upgrade_to_pq_orbit` (`fork.md`: groups by `(withdrawal_address, pq_pubkey)`, auto-upgrades `0x01 → 0x02`, zeroes source) | **Two critical findings**: (1) **Upstream wins on `retarget_pending_operations`**, which re-points in-flight `pending_consolidations` and `pending_partial_withdrawals` from merged sources to targets (`pq-orbit-cat` did not retarget pending queues). (2) **Critical bug/trap in upstream `get_consolidation_targets` + `merge_consolidation_registrations`**: `get_consolidation_targets` requires `has_compounding_withdrawal_credential(target_validator)` (`0x02`) and drops any `PQ_CONSOLIDATION_PREFIX` entry whose target is still `0x01` (or exited/slashed), *then deletes the entry*—causing `compute_validators` to treat every dropped source validator as **unregistered** and hit it with a **`72.82-day` forced exit**! Auto-upgrading `0x01` targets to `0x02` (as in `pq-orbit-cat`) prevents this cliff. |
| `set_max_effective_balance` (`fork.md`), `bytes_to_uint16`, `get_max_effective_balance` (`beacon-chain.md`), `is_valid_switch_to_compounding_request` | `get_max_effective_balance` (returns `MAX_EFFECTIVE_BALANCE_PQ_ORBIT = 8,192 ETH` for all `0x02` validators), `recompute_fork_effective_balance` | **Critical post-fork `MaxEB` lock-in bug in upstream**: Upstream reads `MaxEB` from `withdrawal_credentials[1:3]` (defaulting `0x0000` to `2,048 ETH`), *only* calls `set_max_effective_balance(..., 8192 ETH)` during `upgrade_to_pq` when a fork-merged target *already* exceeds `2,048 ETH`, omits `EIP-8148`'s `MaxEBRequest`, and leaves `switch_to_compounding_validator` writing `0x0000` (confirmed by upstream's `test_max_effective_balance.py`!). Thus **every existing `<=2,048 ETH` `0x02` validator and every post-fork `0x01 → 0x02` validator is permanently stuck at `MaxEB = 2,048 ETH`**, causing post-fork top-ups and post-fork `EIP-7251` consolidations `>2,048 ETH` to sweep straight out unless the validator fully exits and re-deposits! |
| `compute_legacy_xmss_pubkey`, `compute_legacy_vrf_root`, `is_legacy_pubkey`, `get_validator_pq_registrations`, `get_builder_pq_registrations`, `compute_validators`, `compute_builders` | `is_pq_active_validator` (`validator_pq_pubkeys[i] != PQPubkey()` and `validator_pq_activation_epochs[i] <= epoch`), `get_pq_active_validator_indices` | **Upstream avoids bricked slots** (unlike a naive implementation) by force-exiting unregistered validators with un-signable `shake256(bls_pk + domain)` keys, **but inflicts a punitive `72.82-day` (`UNREGISTERED_VALIDATOR_WITHDRAWABILITY_DELAY = 16,384` epochs) capital lockup** on late home stakers. `pq-orbit-cat`'s zero-penalty hibernation achieves `0` bricked blocks and `0%` bleed with `32-minute` recovery. Upstream's `get_validator_pq_registrations` check against `legacy_pubkeys` and `compute_builders` migration are clean and should be kept. |
| `compute_pending_deposits`, `compute_builder_pending_withdrawals`, `compute_builder_pending_payments`, `initialize_attesting_sets`, `upgrade_to_pq` | `upgrade_to_pq_orbit` | **Upstream is much more thorough on peripheral queues at the fork**: converts in-flight `pending_deposits` for existing validators to `XMSS_DEPOSIT_PREFIX + xmss_pubkey`, refunds pending BLS deposits for non-existent validators via immediate exit in `apply_pending_deposit`, settles quorum-met `builder_pending_payments` of unregistered builders, slices `ptc_window` to `PTC_SIZE_PQ`, and initializes `state.attesting_sets` and `proposer_lookahead`. |
| `process_validator_preregistration_request`, `process_builder_preregistration_request`, `get_validator_preregistration`, `get_builder_preregistration`, `remove_*_preregistration`, `process_preregistration_expiry`, `process_deposit_request`, `apply_pending_deposit`, `queue_excess_active_balance` | `add_validator_to_registry` (extends sidecar PQ lists; relies on Heze deposit flow) | **Upstream wins on post-fork new-validator onboarding (`EIP-8205`)**: Because post-fork `DepositRequest` carries `VRFRoot` in `signature[:36]` without a CL deposit signature, `EIP-8205` contract preregistration prevents mempool front-running of a new validator's `withdrawal_credentials`. |

### 4.4 Attester Selection, Core Entry Churn, Orbit Sampling & Inherited `get_total_active_balance`

| Upstream `pq-orbit` Function | `pq-orbit-cat` Equivalent | Technical Comparison & Newly Uncovered Upstream Bugs |
| :--- | :--- | :--- |
| `get_attesting_candidates`, `get_attesting_set`, `get_active_validator_indices` (**overridden to `core + orbit`!**), `get_total_active_stake`, `get_total_core_balance` | `get_pq_active_validator_indices` (leaves `get_active_validator_indices` intact!), `get_epoch_attester_indices`, `get_committee_count_per_slot`, `get_beacon_committee` | **Critical bug in upstream from overriding `get_active_validator_indices`**: Upstream overrides `get_active_validator_indices` to return only `8,192` `core + orbit` validators, *without* overriding `get_total_active_balance(state)`! As a result, inherited `get_activation_churn_limit`, `get_exit_churn_limit`, `get_consolidation_churn_limit` (`specs/gloas/beacon-chain.md`), and `process_slashings` (`specs/altair/beacon-chain.md`) use `core + orbit` balance (`12.7M–24.5M ETH`) instead of `get_total_active_stake` (`44.4M ETH`)—**slashing all churn limits by `1.8×–3.5×` and inflating Core proportional slashings by `1.8×–3.5×`**! Leaving `get_active_validator_indices` untouched (as `pq-orbit-cat` does) or overriding `get_total_active_balance` to `get_total_active_stake` fixes this immediately. |
| `get_core_rank`, `get_core_entry_churn_limit`, `compute_core_indices_and_update_churn`, `process_attesting_set_update` | Top-`CORE_ATTESTER_CAP` slice in `get_core_and_orbit_indices` (plus deterministic promotion of `EB_i * N_orbit >= S_pool`) | **Upstream's Core entry churn gate is an important weak-subjectivity defense**, preventing sudden Core takeovers and freezing Core entry during an inactivity leak, with fair hash tie-breaking (`get_core_rank`). **Two upstream caveats**: (1) `get_core_entry_churn_limit` inherits the `1.8×–3.5×` `get_total_active_balance` compression (`96–186 ETH/ep`, taking `4.8–9.2 hours` per single `8,192 ETH` Core entrant!), and (2) per-epoch hash re-ranking of tied `2,048 ETH` validators at the cutoff continuously churns tied peers in and out of Core whenever no larger entrant is waiting. |
| `compute_orbit_indices` (`ORBIT_SIZE = 2,048` uniform shuffle over `orbit_candidates`) | Madow systematic PPS Orbit in `get_core_and_orbit_indices` (`ORBIT_ATTESTER_CAP = 3,072` over cumulative `EB_i * N_orbit` intervals) | **`pq-orbit-cat` wins decisively**: Upstream's uniform-by-validator-count Orbit inflicts a **`3.9×–16.0×` variance penalty** on any `<2,048 ETH` operator who consolidates (`16 × 32 → 512 ETH` inflates CV from `0.91%` to `3.63%`) and samples negligible stake when `N_pool` is unconsolidated. Madow PPS (`Orbit-Proper`) samples exact `N_orbit` distinct validators at probability `(EB_i * N_orbit) / S_pool`, making sub-Core consolidation *reduce* or preserve variance (`0.91×–0.95×`) while sampling `18.3×` more Orbit stake. |
| `compute_balance_weighted_selection` (updated threshold `MAX_EFFECTIVE_BALANCE_PQ * random_value`), `get_beacon_proposer_indices`, `compute_ptc` | `get_beacon_proposer_indices` (filters to `get_pq_active_validator_indices`; **note**: `pq-orbit-cat` did not override `compute_balance_weighted_selection`'s Electra `2,048 ETH` threshold!) | **Upstream caught a critical `MaxEB` bug that `pq-orbit-cat` missed!** Upstream updates `compute_balance_weighted_selection` (`beacon-chain.md:1078`) from `MAX_EFFECTIVE_BALANCE_ELECTRA` (`2,048 ETH`) to `MAX_EFFECTIVE_BALANCE_PQ` (`8,192 ETH`). Without that line, any validator with `EB > 2,048 ETH` has `weight >= threshold` capped at `100%` acceptance in rejection sampling, **truncating proposer & PTC selection probability above `2,048 ETH`!** Adopting upstream's `compute_balance_weighted_selection` override is mandatory. |

### 4.5 Justification, Finalization, Fork Choice & Fast Confirmation

| Upstream `pq-orbit` Function | `pq-orbit-cat` Equivalent | Technical Comparison |
| :--- | :--- | :--- |
| `process_justification_and_finalization` (`beacon-chain.md:1830`: **intersects `TIMELY_TARGET` voters with `core` only**, weighed against `get_total_core_balance`) | `process_justification_and_finalization` + `weigh_justification_and_finalization_pq_orbit` (weighs **all selected `Core + Orbit`** target voters against `Core + Orbit` active balance) | **Upstream discards 100% of Orbit FFG weight (`0.000%`)** and shrinks Core to `6,144` seats (`8.10M ETH` FFG revert cost in Low; `4.19M ETH` if whales stop at `2,048 ETH`). `pq-orbit-cat` counts both Core and sampled PPS Orbit (`9.27M ETH` in Low, `+1.17M ETH` higher slashable revert cost). |
| `get_fork_choice_indices` (**returns `core` only**), `get_attestation_score`, `is_head_weak`, `get_slot_committee`, `get_node_support_between_slots`, `compute_committee_weight_between_slots`, `get_equivocation_score`, `get_current_target_score`, `compute_honest_ffg_support_for_current_target`, `will_no_conflicting_checkpoint_be_justified`, `will_current_target_be_justified` | Inherits Heze LMD-GHOST over `Core + Orbit` committees | **Upstream discards 100% of Orbit LMD-GHOST and fast-confirmation weight (`0.000%`)**—`2,048` Orbit validators sign and broadcast attestations every epoch that `get_attestation_score` completely ignores! Note that upstream's explicit updates to fast-confirmation helpers (`get_slot_committee` reading from the slot's ancestor state because `state.attesting_sets` only keeps 3 epochs) are necessary whenever attesting sets are ring-buffered. |
| `calculate_committee_fraction` (`get_total_core_balance // 32 * percent // 100`, with unmodified `compute_proposer_score` = `40%` of Core slot weight) | `calculate_committee_fraction` (`Core + Orbit` slot weight) **+ decoupled `compute_proposer_score`** (normalized to total PQ-active stake, capped at `60%` of selected slot weight) | **Reorg vulnerability in upstream**: In Low consolidation (`24.30M ETH` Core out of `44.39M ETH`), a `25%` total-stake cartel (`11.10M ETH`) controls **`45.66% > 40%`** of Core slot weight (`88.2%` if whales stop at `2,048 ETH`!), allowing unilateral LMD-GHOST timing-game reorgs against solo proposers. `pq-orbit-cat`'s decoupled `compute_proposer_score` raises the required cartel to **`38.43%` (`> 1/3` BFT)** while keeping `20%`/`160%` reorg thresholds calibrated. |
| `Store.pre_upgrade_block_states`, `on_tick_per_slot`, `on_block`, `on_execution_payload_envelope`, `upgrade_state_for_fork_choice`, `upgrade_store_states`, `process_pre_upgrade_block`, `update_checkpoints`, `store_target_checkpoint_state`, `validate_on_attestation` | *(Not modeled in prototype)* | **Upstream wins**: Essential fork-transition plumbing so nodes booted on a Heze anchor state seamlessly upgrade `store.block_states` and `store.checkpoint_states` across `PQ_FORK_EPOCH` and still verify pre-fork ePBS envelopes. |
| `on_payload_attestation_message`, `has_payload_vote_margin`, `should_extend_payload` + `specs/gloas/fork-choice.md` dynamic `len(payload_timeliness_vote)` | *(Retains Heze in-block BLS `payload_attestations`)* | **Upstream wins**: Dropping in-block `payload_attestations` makes PTC equivocation unrecorded on-chain, so requiring `score > PTC_SIZE_PQ * PROPOSER_SCORE_BOOST // 100` (`has_payload_vote_margin`) prevents equivocating PTC members from overruling an honest empty-payload proposer. |

### 4.6 Rewards, Penalties, Inactivity Leak, Slashing & Block Inclusion

| Upstream `pq-orbit` Function | `pq-orbit-cat` Equivalent | Technical Comparison |
| :--- | :--- | :--- |
| `get_base_reward_per_increment` (uses `integer_squareroot(get_total_active_stake(state))`), `get_eligible_validator_indices` (`core + orbit` of `previous_epoch` + slashed) | `get_flag_index_deltas` / `get_inactivity_penalty_deltas` (iterates `get_pq_active_validator_indices`, keeps `get_base_reward_per_increment` on full active stake) | Both preserve today's global issuance curve (`1 / sqrt(total_stake)`) so total network issuance does not inflate when only `8k–10k` validators attest per epoch. |
| `get_flag_index_deltas` (multiplies both `rewards[i]` and `penalties[i]` of Orbit validators by `orbit_candidate_count // len(orbit)`) | `get_flag_index_deltas` + `get_attester_reward_multiplier` (`S_pool // (EB_i * N_orbit)`) + **`process_orbit_streak_updates` & `get_orbit_penalty_multiplier`** (`+2` miss / `-1` hit leaky bucket, `ORBIT_PENALTY_RAMP_DUTIES = 6`) | **`pq-orbit-cat` protects home stakers from lumpy ISP-blip shocks**: Upstream immediately hits an isolated missed Orbit duty with `109.4×` base penalty (`~0.8 days` net wipeout). `pq-orbit-cat` charges **`1×` base penalty (`-99.42%` shock)** on isolated misses (`streak <= 2`) while driving chronic `40%`-uptime lazy nodes down to `2.94%` net yield. |
| Inherited `process_inactivity_updates` & `get_inactivity_penalty_deltas` (unmodified; note `@with_all_phases_from_except(ALTAIR, [PQ])` skipped leaking randomized test!) | `process_inactivity_updates` & `get_inactivity_penalty_deltas` (only updates/charges selected `Core + Orbit` attesters + slashed) | **Subtle leak asymmetry in both, worse in upstream**: Upstream freezes Orbit out of Core during a leak (`compute_core_indices_and_update_churn`) and neither branch scales `INACTIVITY_SCORE_RECOVERY_RATE` for non-sampled Orbit validators, meaning post-leak Orbit `inactivity_scores` take `~109×` longer to decay back to `0` unless `INACTIVITY_SCORE_RECOVERY_RATE` is applied to *all* active validators on leak-free epochs! |
| Inherited `slash_validator` & `process_slashings` (unscaled for Orbit; **`process_slashings` divides by `get_total_active_balance` = `core+orbit` only!**) | `slash_validator` & `process_slashings` (scales initial slash, `state.slashings`, and `validator_slash_multipliers` by Orbit duty multiplier, capped at `EB`, against full `total_balance`) | **`pq-orbit-cat` wins + catches upstream denominator bug**: Upstream leaves the `64 × 32 ETH` Orbit whale slashing shelter intact (`~99%` fault reduction vs. Core) *while* accidentally inflating Core proportional slashings `1.8×–3.5×` via `get_total_active_balance`. |
| `get_attester_base_reward`, `process_attestation`, `get_attestation_signature_count`, `process_operations`, `is_valid_single_attestation_for_block`, `group_single_attestations`, `compute_attestation_from_group`, `compute_block_attestations` | `process_attestation` (uses PPS `get_attester_reward_multiplier`), `process_operations` (enforces `MAX_ATTESTATION_SIGNATURES_PER_BLOCK = 1024` **+ `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128`**) | **Three inclusion flaws remain in upstream**: (1) Uniform scaling `EB_i * N_pool / N_orbit` still leaves a `32 ETH` Orbit sig paying **`2.35×` (Low), `5.04×` (Medium), to `119×` (High) less proposer reward/byte** than an `8,192 ETH` Core sig (whereas `pq-orbit-cat`'s PPS scaling cancels `EB_i`, paying `202,622 Gwei` for *every* Orbit sig); (2) `MAX_ATTESTATIONS_PQ = 16` drops minority `AttestationData` groups; (3) `compute_block_attestations` subtracts `attester_slashings` signatures from `1,024`, allowing 2 slashings (`512` indices) to crowd out **100% of block attestations**. |
| *(Inherits Gloas `get_builder_payment_quorum_threshold` using `get_total_active_balance` = `core + orbit`)* | `get_builder_payment_quorum_threshold` (explicitly sums `get_epoch_attester_indices` `Core + Orbit` balance) | Equivalent outcome: ePBS builder payment quorum (`60%` of slot weight) is calibrated to `Core + Orbit` in both branches (ironically the *only* consensus threshold where upstream counts Orbit!). |

### 4.7 Networking (P2P), Exits, Builder Requests & Weak Subjectivity

| Upstream `pq-orbit` Function | `pq-orbit-cat` Equivalent | Technical Comparison |
| :--- | :--- | :--- |
| `ATTESTATION_SUBNET_COUNT_PQ = 1`, `SUBNETS_PER_NODE_PQ = 1`, `compute_attestation_subnet_prefix_bits`, `compute_subscribed_subnet`, `compute_subscribed_subnets`, `compute_subnet_for_attestation`, `GetMetaData v4` | *(Assumes global subnet visibility for Compact-Block cache)* | **Perfect synergy**: Upstream's single global attestation subnet (`beacon_attestation_0`) ensures every node already receives every `SingleAttestation` (`~256/slot` = `~485 KB/slot`), making `SignedCompactBeaconBlock` (`8`-byte digests) work with near-zero cache misses! |
| `validate_beacon_block_gossip`, `validate_attester_slashing_gossip`, `validate_proposer_slashing_gossip`, `validate_payload_attestation_message_gossip`, `validate_execution_payload_bid_gossip`, `validate_proposer_preferences_gossip`, `validate_beacon_attestation_gossip`, `verify_backfilled_execution_payload_envelope_signature` | `compute_pq_signature_digest`, `compress_signed_beacon_block`, `reconstruct_signed_beacon_block`, `prune_block_attestation_signatures` | **Upstream provides complete gossip validation rules** (including rejecting `AttesterSlashing`s with `> 1,024` sigs and ignoring `proposer_preferences` for `PQ_FORK_EPOCH` whose proposers are redrawn at upgrade), **but transmits raw `1,894 B` signatures inside `SignedBeaconBlock`** (`2.58s–8.79s` upload on `15 Mbps` home uplinks vs. Gloas's `3.00s` cutoff; `1.28–5.10 TB/yr` disk growth). Wrapping `beacon_block` gossip in `pq-orbit-cat`'s `SignedCompactBeaconBlock` drops upload time to **`0.53–0.57s`** and pruned storage to **`12.1 GB/yr`**. |
| `process_voluntary_exit_request` (`EIP-8531`), `process_withdrawal_request`, `process_consolidation_request`, `process_builder_deposit_request`, `process_builder_exit_request`, `get_execution_requests`, `get_execution_requests_list`, `apply_parent_execution_payload`, `process_parent_execution_payload`, `compute_pre_fork_execution_requests_root` | *(Retains Heze execution request pipeline)* | **Upstream wins**: Complete post-quantum EL request pipeline (`XMSS_DEPOSIT_PREFIX + XMSSPubkey` lookup, pre-fork Heze parent payload compatibility across `PQ_FORK_EPOCH`, and `EIP-8531` contract-verified XMSS voluntary exits so node operators without withdrawal-key custody can still self-exit). |
| `compute_weak_subjectivity_period` (`weak-subjectivity.md`: divides `get_total_core_balance` by `exit + activation/3 + consolidation + core_entry` churn) | *(Not modified)* | **Upstream rightly shrinks the weak-subjectivity numerator to `get_total_core_balance`**, since reverting finality only requires `1/3` of Core! *(Once `get_total_active_balance` is fixed so churn limits reflect `44.4M ETH` while `t` is only `24.3M ETH`, WS period shortens proportionally—highlighting why Core stake consolidation matters for weak subjectivity too!)* |

---

## 5. Deep-Dive Analysis of Consolidation Incentives & Security Coupling

### 5.1 Why Point 1 (`54.8%–60.8%` Finality & `41%–45.7%` Cartel Share) Depends Entirely on Consolidation Incentives
In both Caspar's post (`7,168` Core + `1,024` Orbit: `8.82M ETH` FFG revert,
`0.296%` Orbit weight, `41.03%` cartel share) and upstream `pq-orbit` (`6,144`
Core + `2,048` zero-weight Orbit: **`8.10M ETH` FFG revert, `0.000%` Orbit
weight, `45.66%` cartel share**), `17.04–20.09M ETH` sits outside Core **only in
the Low/weak-consolidation regime where `~224k` multi-validator keys remain
unconsolidated**.

Per `nakamoto.kyne.eu` (`24,636` single-validator `32 ETH` addresses hold just
`0.79M ETH` = `1.8%` of all stake), **when effective sub-Core and `>2,048 ETH`
consolidation incentives exist**:
1. **`81%–91%` of non-Core stake merges directly into Core (`100%` voting weight
   every epoch)**: At `nakamoto.kyne.eu`'s strict per-withdrawal-address limit
   (`36,507` total validators at `MaxEB = 8,192 ETH`), Core holds **`~90%–93%`**
   of all stake (`~96%–99%` in High / per-operator consolidation), restoring FFG
   revert cost to **`13.4–14.6M ETH` (`91%–99%` of Gasper)** and dropping a 25%
   cartel's slot share to **`25.3%–27.6%` (`<< 40%`)**.
2. **If Core + Orbit counts in consensus (`pq-orbit-cat`) and sub-Core keys
   consolidate**: Even if `17.79M ETH` stayed outside Core, merging `223k`
   sub-Core keys to `~12k` keys lifts sampled Orbit weight from `0.00%`
   (upstream) / `0.31%` (baseline) to **`14.6%` (`4.55M ETH/ep`)** at `3,072`
   Orbit seats (`33.9%` / `13.66M ETH/ep` at `9,216` Orbit seats).

### 5.2 The `>2,048 ETH` Consolidation Tragedy of the Commons (Made Worse by Upstream's `MaxEB` Lock-In)
If whales stop consolidating at today's `2,048 ETH` limit, upstream `pq-orbit`'s
`6,144` Core seats hold **at most `6,144 × 2,048 = 12.58M ETH` (`28.35%` of
stake, `4.19M ETH` FFG revert cost, `88.2%` slot weight for a 25% cartel!)**.
Yet comparing `4 × 2,048 ETH` vs. `2 × 4,096 ETH` vs. `1 × 8,192 ETH` (`3.00%`
base APR over `82,125` epochs) exposes a **net negative private incentive** to
consolidate `>2,048 ETH`:

| Dimension (`8,192 ETH` Capital) | `4 × 2,048 ETH` | `2 × 4,096 ETH` | `1 × 8,192 ETH` (`8,192` MaxEB) | Net Private Incentive (`2,048 → 8,192 ETH`) |
| :--- | :---: | :---: | :---: | :--- |
| **Base CL + Proposer + MEV APR** | `100.00%` | `100.00%` | `100.00%` | **`0.00 bps`** (Core and Orbit pay identical expected APR) |
| **1-Yr Effective APY (`0x02` Hysteresis + Cap)** | **`3.0443%` (`+4.43 bps`)** *(if cap > 2,048)* | **`3.0449%` (`+4.49 bps`)** | **`3.0000%` (`+0.00 bps`)** | **`-4.43 bps/yr` (`-3.63 ETH/yr` lost compounding when pinned at `8,192` cap!)** |
| **Post-Fork Top-Up / Merge Feasibility (Upstream)** | Locked at `2,048` (`cap=0`) | Requires full exit + new deposit | Requires pre-fork merge or exit+redeposit | **Blocked post-fork on existing `0x02` keys in upstream `pq-orbit`!** |
| **Isolated 1-Key Initial + Self-Correlation Slash** | `0.500 + 0.283 = 0.783 ETH` | `1.000 + 1.134 = 2.134 ETH` | **`2.000 + 4.536 = 6.536 ETH`** | **`16.0×` higher** quadratic self-correlation (`3 * EB^2 / S`) |
| **Isolated 1-Key Total Loss (incl. 36d exit bleed)** | **`10.58 ETH`** *(3 keys earn)* | **`21.73 ETH`** | **`45.72 ETH`** *(all exited)* | **`4.32×` worse** single-host failover blast radius |
| **`leanXMSS` Keygen/Signing Savings vs. `32 ETH`** | `98.44%` already saved (`64×`) | `99.22%` (`+0.78%`) | `99.61%` (**only `+1.17%` extra**) | Negligible CPU savings vs. concentration & liquidity lockup |

### 5.3 Master Quantitative Comparison Across All Three `pq-orbit` Variants
*(Low consolidation, ~44.4M ETH, ~230k validators; `pq-orbit-cat` verified in
[`pq_orbit_improved_sim.py`](simulations/pq_orbit_improved_sim.py)):*

| Metric | Upstream `pq-orbit` (`6,144` Core + `2,048` Orbit) | Forum Baseline (`7,168` Core + `1,024` Orbit) | `pq-orbit-cat` (`7,168` Core + `3,072` PPS Orbit) |
| :--- | :---: | :---: | :---: |
| **Orbit Consensus Weight / Epoch** | **`0.0 ETH` (`0.000%`)** *(excluded!)* | `78.3k ETH` (`0.296%`) | **`1,429.9k ETH` (`5.141%`)** |
| **FFG Slashable Revert Cost (Low → High)** | **`8.10M ETH`** → `14.27M ETH` | `8.82M ETH` → `14.33M ETH` | **`9.27M ETH` → `14.64M ETH`** |
| **Min Total-Stake Cartel to Beat Proposer Boost** | **`21.9%`** *(45.7% slot share)* | `24.4%` *(41.0% slot share)* | **`38.43%` (`> 1/3` BFT)** |
| **`32 ETH` Solo Annual Attestation CV** | **`3.63%`** (`~11.7h` mean gap) | `5.11%` (`23.2h` gap) | **`4.57%`** (`18.5h` gap; `3.23%` if `6,144/4,096`) |
| **`512 ETH` (`16×32` Merged vs. Split) Variance Ratio** | **`16.0×` worse** (`3.63%` vs `0.91%`) | `15.5×` worse (`5.15%` vs `1.31%`) | **`0.91×` (`1.10%` CV — consolidation rewarded!)** |
| **`2,048 ETH` Split (`64×32` Orbit) 1-Ep Fault Slash** | **`~0.15 ETH`** *(+ `1.8×` Core slash bug)* | `0.1434 ETH` | **`11.813 ETH` (`82.4×` deterrence, `0 bps` Orbit tax)** |
| **Isolated 1-Miss Home-ISP Blip Penalty** | **`109.4×` base** (`~0.8d` wipeout) | `218.5×` base (`1.57d` wipeout) | **`1.0×` base (`0.0028d`, `-99.4%` shock; `40%` lazy → `2.94%`)** |
| **Missed Pre-Fork Registration Outcome** | **`72.82-day` forced exit + re-deposit** | `-2.12%/yr` bleed + `282.6` bricked blocks/d | **`0.00%` hibernation bleed + `32.0-min` post-fork EL wakeup** |
| **Dropped `0x01`-Target Fork Consolidation** | **`72.82-day` forced exit on all sources!** | N/A | **Auto-upgrades `0x01` target to `0x02` & merges cleanly** |
| **Post-Fork Consolidation Churn Limit (Low)** | **`373 ETH/ep`** *(`1.8×` bug; `193` uncons.)* | `677 ETH/ep` | **`677 ETH/ep` (`100%` of total active stake)** |
| **`15 Mbps` Home Proposer Upload (`256` / `1,024` sigs)** | **`2.58s` / `8.79s`** *(fails `3.0s` catch-up)* | `2.91s` / `10.12s` | **`0.53s` / `0.57s` (`SignedCompactBeaconBlock`)** |
| **Annual NVMe Signature Storage (`256`–`512` sigs/slot)** | **`1.28–2.55 TB/yr`** | `1.48–2.96 TB/yr` | **`12.1 GB/yr` (`-99.18%` post-finality witness pruning)** |
| **`32 ETH` Orbit Proposer Reward (`Low` / `High`) & Reserve** | `127k` / `2.5k Gwei` (`2.4×–119×` < `8192` Core; `0` reserve) | `1,168 Gwei` (`256×` < Core; `0%` backlog incl.) | **`202,622 Gwei` (`100%` backlog inclusion via `128`-sig reserve)** |

---

## 6. Recommended "Best-of-Both" Synthesis for Mainnet Q1 2027

Upstream `pq-orbit` (`specs/_features/pq/`) already provides the heavy-lifting
cryptographic, ePBS, deposit-preregistration, exit, and cross-fork store
infrastructure needed for a production client release. Applying **nine targeted,
surgical patches from `pq-orbit-cat`** onto upstream `pq-orbit` yields a
complete, bug-free, solo-staker-safe Q1 2027 consensus specification:

1. **Fix `get_total_active_balance` (`specs/_features/pq/beacon-chain.md`)**:
   Override `get_total_active_balance(state)` to return
   `get_total_active_stake(state)` (while keeping `previous_attesting_balance`
   explicit inside `get_flag_index_deltas` and `get_builder_payment_quorum_threshold`),
   immediately restoring full `677 ETH/ep` churn limits, `338 ETH/ep` Core entry
   churn, and uninflated `process_slashings` denominators.
2. **Fix post-fork `MaxEB` lock-in & `0x01` fork-merge cliff (`fork.md` &
   `beacon-chain.md`)**: Auto-upgrade `0x01` targets to `0x02` in
   `get_consolidation_targets` / `apply_upgrade_consolidation` (or keep unmerged
   sources registered instead of force-exiting them for `72.8 days`!), and allow
   `ConsolidationRequest` / `switch_to_compounding_validator` (or default `0x0000`
   `0x02` cap) to unlock `MAX_EFFECTIVE_BALANCE_PQ` (`8,192–16,384 ETH`) post-fork
   without requiring a full validator exit and re-deposit.
3. **Replace `72.82-day` unregistered forced exit with zero-penalty hibernation +
   post-fork `ValidatorPQRegistrationRequest` (`fork.md` & `beacon-chain.md`)**:
   Assign `compute_legacy_xmss_pubkey` as a hibernation sentinel (`exit_epoch`
   unchanged, excluded in `get_attesting_candidates`), and retain
   `process_validator_pq_registration_request` post-fork to swap in a validator's
   `(XMSSPubkey, VRFRoot)` from its `0x01`/`0x02` withdrawal address (`+5`-epoch
   lookahead).
4. **Pair upstream's `ATTESTATION_SUBNET_COUNT_PQ = 1` with
   `SignedCompactBeaconBlock` (`p2p-interface.md`)**: Because every node already
   receives every `SingleAttestation` on `beacon_attestation_0`, gossiping
   `8`-byte `(data_root, sig)` digests on `beacon_block` (plus `16 KiB` chunking
   and post-finality witness pruning) cuts block signature bytes from `1.94 MB`
   to `8.2 KB`—protecting `15–25 Mbps` home proposers under Gloas's `3.00s`
   deadline and unlocking `10,240–12,288` total attesters/epoch.
5. **Replace uniform `compute_orbit_indices` with Madow PPS `Orbit-Proper` &
   count `Core + Orbit` in FFG and LMD-GHOST (`beacon-chain.md` &
   `fork-choice.md`)**: Eliminates the `16×` sub-Core consolidation variance
   penalty, gives every Orbit signature stake-independent proposer inclusion
   reward parity (`S_pool / (EB_i * N_orbit)`), and restores Orbit's slashable
   consensus voice (`+1.17M–4.55M ETH` voting weight).
6. **Raise `MAX_ATTESTATIONS_PQ` (`16 → 128+`), decouple `attester_slashings`
   from attestation budget, and add `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128`**:
   Prevents missed-slot `AttestationData` diversity or two `AttesterSlashing`s
   from starving Orbit and regular attestations.
7. **Decouple `compute_proposer_score` from `calculate_committee_fraction`
   (`fork-choice.md`)**: Normalize `PROPOSER_SCORE_BOOST` (`40%`) to
   `get_total_active_stake` capped at `60%` of selected slot weight so a `25%`
   cartel (`45.7%` of upstream Core) cannot reorg solo proposers.
8. **Add `+2 / -1` leaky-bucket Orbit penalty smoothing & post-leak global
   `inactivity_scores` decay (`beacon-chain.md`)**: Cuts isolated home-ISP blip
   penalties by `99.4%` while decaying `inactivity_scores` across *all* active
   validators on leak-free epochs.
9. **Align both `<2,048 ETH` and `>2,048 ETH` whale consolidation incentives at
   `0.00 bps` solo tax**: Combine duty-scaled Orbit slashing parity (closing the
   `32 ETH` slashing shelter), `MaxEB = 16,384 ETH` auto-compounding headroom
   (removing the `-4.43 bps/yr` `8,192 ETH` cap truncation), self-excluded
   `process_slashings` correlation (removing the `16×` quadratic self-slash on
   isolated 1-key faults), and a Core-only seat congestion rebate so whales
   privately profit from consolidating `4 × 2,048 → 1 × 8,192 ETH`.
