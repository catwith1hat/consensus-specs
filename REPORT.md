# Post-Quantum Consensus Fast-Path Design Report: `pq-orbit`, Core-Dev Alternatives, Solo-Staker Failure Modes, and Protocol Improvements

*Repository context*: Analysis and executable specification work built atop
Heze (`EIP-7732` ePBS + `EIP-8483` Post-Quantum Material Registration) on branch
`pq-orbit`, incorporating primary data from the `ethlabs-org:pq-fast/gloas-min`
prototype specification, `jvm-libp2p` unaggregated-signature network
simulations, `nakamoto.kyne.eu` mainnet operator attribution data, and the
sibling `dynamic-finality` branch.

- **Executable specification**: [`specs/_features/pq_orbit/`](specs/_features/pq_orbit/beacon-chain.md)
  ([`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md),
  [`fork.md`](specs/_features/pq_orbit/fork.md),
  [`fork-choice.md`](specs/_features/pq_orbit/fork-choice.md),
  [`p2p-interface.md`](specs/_features/pq_orbit/p2p-interface.md),
  [`validator.md`](specs/_features/pq_orbit/validator.md))
- **Pyspec verification suite**: [`test_pq_orbit.py`](tests/core/pyspec/eth_consensus_specs/test/pq_orbit/test_pq_orbit.py)
- **Quantitative simulations**:
  [`pq_orbit_baseline_sim.py`](simulations/pq_orbit_baseline_sim.py)
  ([`baseline_results.json`](simulations/baseline_results.json)) and
  [`pq_orbit_improved_sim.py`](simulations/pq_orbit_improved_sim.py)
  ([`improved_results.json`](simulations/improved_results.json))

---

## 1. Executive Summary

Transitioning Ethereum's consensus layer from 96-byte aggregatable BLS12-381
signatures to ~1,856–2,200-byte hash-based `leanXMSS` signatures (~20–23×
larger, with no native cryptographic aggregation) on an emergency ~Q1 2027
(`pqai`) timeline—before `leanVM` recursive STARK aggregation is audited and
battle-tested—forces Ethereum into a three-way engineering trilemma:

1. **Cryptographic minimalism & schedule certainty**: Deploying pure hash-based
   `leanXMSS` without blocking on `leanVM` (which requires formal verification,
   audits expected around Spring 2027, and multi-month post-audit testnets,
   pushing a `leanVM`-dependent fork to June 2027 or later).
2. **Finality latency**: Preserving Gasper's fixed 32-slot epochs and
   12.8-minute finality.
3. **Full-stake participation & solo-staker parity**: Keeping permissionless
   32 ETH validator entry, full economic finality, and equal operational
   viability for home operators.

Two rapid core-dev iterations emerged between December 8 and December 10, 2026:
- **`pq-fast/gloas-min` ("Top-N + Reserve", Dec 8)**: Caps the attesting set at
  `MAX_ACTIVE_VALIDATORS = 16,384` ranked strictly by effective balance
  (`MaxEB = 8,192 ETH`), freezes out new deposits that cannot displace a Top-N
  seat (`exit_unseated_entrants`), and places all smaller existing validators
  into a non-attesting **Reserve** paid 90% of attestation rewards
  (`RESERVE_REWARD_QUOTIENT = 10`) while retaining block proposal duties.
- **Baseline `pq-orbit` ("Orbit-lite", Dec 10)**: Replaces the static Top-N
  reserve cutoff with `7,168` **Core** seats (`7/8`, top by stake) plus `1,024`
  **Orbit** seats (`1/8`, sampled uniformly by validator count from the
  remaining validator set), scaling Orbit rewards and penalties inversely to
  sampling probability while preserving permissionless 32 ETH entry and 100%
  expected APR parity.

Compared to `Top-N + Reserve`, `pq-orbit` avoids turning solo stakers into
passive second-class pensioners and keeps 32 ETH entry open. **However,
implementing and simulating baseline `pq-orbit` atop Heze/Gloas reveals eight
coupled defects**:

1. **Unconsolidated finality security drop (`-39.1%`), `0.3%` Orbit weight & a
   25%-cartel `PROPOSER_SCORE_BOOST` dilemma *(Directly implied by the Ethlabs
   post when consolidation stalls + fork-choice translation)***: As directly
   implied—and numerically stated—in the `pq-orbit` post (*"reverting finality
   would cost about 8.8M ETH, down from about 14.3M ETH today"* and *"a top
   staker [with] 10% of the stake ... would own 16.6% of the attesting stake"*),
   Orbit votes count only at their raw balance. **When consolidation incentives
   are weak or missing** (Low scenario: `223,000` unconsolidated non-core
   validators holding `17.04M ETH`), non-core stake collapses to **`0.296%`**
   (`~78–83k ETH/epoch`) of voting weight and a 25% total-stake cartel reaches
   **`41.03%`** of slot weight—exceeding `PROPOSER_SCORE_BOOST = 40%` if
   `calculate_committee_fraction` tracks selected attesters (whereas leaving it
   on total active stake makes boost explode past `138%+` of a slot).
   Conversely, **when consolidation incentives work**, `81%–91%` of that
   `17.04M ETH` merges into Core (and/or higher-weight PPS Orbit seats),
   restoring **`93.4%–98.9%`** epoch voting stake (`13.83–14.64M ETH` FFG revert
   cost) and dropping a 25% cartel back to **`25.3%–26.8%` (`<< 40%`)**.
2. **Sub-Core consolidation variance paradox (`3.91×–16.08×` variance
   inflation)**: Uniform-by-validator-count Orbit sampling actively punishes any
   operator below `2,048 ETH` who consolidates (`4 × 32 → 128 ETH` quadruples
   reward variance; `16 × 32 → 512 ETH` multiplies variance `16×`).
3. **Whale `32 ETH` slashing-shelter asymmetry (`99.54%` fault reduction)**: A
   `2,048 ETH` operator staying split across `64 × 32 ETH` Orbit validators
   earns ~100% expected APR (`0.64%` annual CV) while cutting 1-epoch accidental
   signer fault slashing exposure from `31.22 ETH` to **`0.143 ETH`**—tempting
   designers to impose an Orbit APR "consolidation tax" that would directly
   penalize 32 ETH solo stakers.
4. **Negative private incentive to consolidate `>2,048 ETH` (capping Core at
   `33.1%` of stake if whales stop at `2,048 ETH`)**: Merging `4 × 2,048 ETH →
   1 × 8,192 ETH` yields **`0.00 bps`** base APR gain and **`0.00%`** Core
   variance gain, *loses* **`-4.43 bps/yr`** of `0x02` auto-compounding by
   pinning at the `8,192 ETH` `MaxEB` ceiling on Day 1, and suffers a **`16.0×`
   higher** quadratic self-correlated slashing penalty (`4.54 ETH` vs. `0.28 ETH`)
   and **`4.32×` larger** single-key fault loss (`45.72 ETH` vs. `10.58 ETH`).
5. **Lumpy `218×` single-miss penalty shock & 6-day monitoring droughts**: A
   single 6.4-minute overlap between a brief residential ISP blip and a sampled
   Orbit duty wipes out **`1.57` full days** of net earnings (`99.7%`-uptime
   home staker `p01` net yield drops to **`87.61%`**), while **100%** of
   100%-online healthy solo nodes experience **≥72-hour** zero-attestation
   droughts every year (median annual max drought: **`146.7 hours` / `6.1
   days`**).
6. **Pre-fork preregistration cliff & systemic bricked proposer slots
   *(Critical)***: Blocking post-fork registration while leaving unregistered
   validators active with an empty `PQPubkey()` inflicts `-2.12%/yr` principal
   bleed, wastes `10%` of Orbit seats, and **bricks `3.92%` of all Ethereum
   blocks (`282.6 blocks/day` at 10% missed registrations)** on `process_randao`.
7. **Home proposer upload cliff vs. Gloas's 3.0s deadline & NVMe bloat
   *(Critical)***: Against Gloas/Heze's **`3.00s`** attestation deadline
   (`ATTESTATION_DUE_BPS_GLOAS = 2500`), even `125 × 16 KiB` message chunking
   (`jvm-libp2p` simulations: `2.91s p99` receive time on `50/25 Mbps` home
   nodes *when a 10 Gbit pool proposes*) fails when a **home staker on `15–25
   Mbps` uplink is the block proposer** (`2.91s–10.12s` first-hop serialization
   alone), while raw signatures write **`1.48–2.96 TB/year`** to SSDs.
8. **`256.2×` anti-Orbit proposer inclusion starvation *(Critical)***: Unscaled
   `get_base_reward` in `process_attestation` pays **`1,168 Gwei`** to include a
   2,200-byte `32 ETH` Orbit signature vs. **`299,190 Gwei`** for an `8,192 ETH`
   Core signature (`256.2×/byte`), causing rational builders to drop **100%
   (`0.0%` inclusion)** of solo Orbit signatures during post-missed-slot
   backlogs.

**Key conclusion**: Baking seven targeted fixes (**Solo-Friendly `pq-orbit`**)
plus cryptographic hardening lessons from `pq-fast/gloas-min` (pre-committed
`VRFProof` RANDAO trees and removal of forgeable BLS operations) into the fork
resolves these failure modes without delaying Q1 2027 delivery or requiring
`leanVM`.

---

## 2. Hard Constraints & Mainnet Stake Reality

### 2.1 Why `leanXMSS` Ships Months Before `leanVM`
- **`leanXMSS` (base signature scheme)**: Pure hash-based stateful/slot-indexed
  Winternitz-Merkle signatures (~1,856–2,200 bytes per signature, 32–36 byte
  public keys). Small, self-contained cryptographic surface amenable to rapid
  formal specification and Q1 2027 audits.
- **`leanVM` (recursive STARK aggregator)**: Full custom zkVM and recursive
  proof-merging pipeline that every consensus client must embed as a consensus-
  critical dependency. Even if code-complete for audit by March/April 2027,
  responsible 2–3 month audits, remediation, and multi-client devnet/testnet
  cycles push a `leanVM`-gated hard fork to mid-2027 at earliest—with high
  tail-risk of further slippage if audits uncover soundness issues.

### 2.2 Tightened Gloas/Heze Slot Deadlines & `jvm-libp2p` Findings
Heze inherits Gloas's ePBS (`EIP-7732`) intra-slot schedule, tightening the
attestation cutoff from Phase0's `4.00s` to **`3.00 seconds`**
(`ATTESTATION_DUE_BPS_GLOAS = 2500`).

Anton Nashatyrev's `jvm-libp2p` network simulations (1,000 nodes across 10 Gbit
pools, 500 Mbit VPS, and `50/25 Mbps` home nodes; `1,856 B` signatures; `500 KiB`
payload + `21` blobs; all nodes subscribed to all 16 attestation subnets)
demonstrate two critical physical limits for raw concatenated signatures in
blocks:
- **Monolithic `2,000 KiB` block (~1,000 signatures)**: Arrives at `50/25 Mbps`
  home nodes at **`5.52s p99`** (`> 3.00s` deadline!) with **`13.2` duplicate
  copies** (`43 MB` inbound in a single slot), because peers begin streaming the
  0.33s download concurrently before GossipSub `IDONTWANT` can suppress
  duplicates.
- **Chunked `125 × 16 KiB` block (`2,000 KiB`)**: Per-chunk `IDONTWANT` cuts
  duplicates to `3.7` copies and lowers `50/25 Mbps` receiver arrival to
  **`2.91s p99`** at 32k validators (`2.85s` block / `6.22s` votes at 64k
  validators)—while a **`4,000 KiB` block (`250 × 16 KiB`) saturates `50/25
  Mbps` downlinks until 7.5s (`9.17s p99` arrival)**, breaking home nodes.
- **The unmodeled home-proposer & CPU gap**: Nashatyrev's `2.91s p99` result
  explicitly assumes **(a) a 10 Gbit pool node originates the block at `t = 0s`**
  and **(b) `0 ms` CPU time for verifying ~1,000 `leanXMSS` signatures**. When a
  home staker on `15–25 Mbps` *uplink* originates `2,000 KiB` across `D = 4–8`
  mesh peers, uplink serialization alone consumes `2.6s–10.1s`—guaranteeing
  missed/orphaned proposals unless redundant signature bytes are stripped from
  early-slot block gossip (Section 5.3).

### 2.3 Empirical Mainnet Consolidation Limits (`nakamoto.kyne.eu`, Dec 5, 2026)
Real-world operator attribution data from `nakamoto.kyne.eu` (Epoch `493,875`,
`44,388,944 ETH` across `742,248` active validators and `7,773` operators)
exposes a hard ceiling on how far voluntary or even forced consolidations can
shrink the validator set:

- **Current Nakamoto fragility**: Just **7–8 node operators already run ~50% of
  all staked ETH** (down from 16–19 in Feb 2024), and the **top 30 operators run
  `32.34M ETH` (`72.8%` of all stake)**.
- **The Per-Withdrawal-Address Consolidation Wall (`36,507` validators at
  `MaxEB = 8,192 ETH`)**: Institutional operators cannot merge all stake into
  `stake / MaxEB` validators because separate customers use separate `0x01`/`0x02`
  withdrawal addresses (`Figment`: `2,541` addresses; `Allnodes`: `2,405`;
  `Coinbase`: `1,899`; `Kiln`: `1,215`; `P2P`: `1,164`; `Consensys`: `1,070`).
  Because `EIP-7251` consolidation transfers funds to the target's withdrawal
  address, merging across addresses commingles distinct owners' principal.

| Seat Cap | `MaxEB` | Minimum Validators (`Per-Address` Max Consolidation) | Lowest Balance Keeping a Seat (`Per-Address`) | Stake Excluded from Seats (`Per-Address`) | Small Operators Excluded (of `7,252`) | Mid Operators Excluded (of `491`) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **8,000** | `2,048 ETH` | 50,760 | `2,048 ETH` *(tie-cut)* | **28.00M ETH** (`63.1%`) | **7,252 (`100%`)** | 478 (`97.4%`) |
| **8,000** | `4,096 ETH` | 40,939 | `4,096 ETH` *(tie-cut)* | **11.62M ETH** (`26.2%`) | **7,252 (`100%`)** | 342 (`69.7%`) |
| **8,000** | `8,192 ETH` | **36,507** | **`801 ETH`** | **2.58M ETH** (`5.8%`) | **6,865 (`94.7%`)** | 40 (`8.1%`) |
| **16,000** | `2,048 ETH` | 50,760 | `2,048 ETH` *(tie-cut)* | **11.62M ETH** (`26.2%`) | **7,252 (`100%`)** | 358 (`72.9%`) |
| **16,000** | `4,096 ETH` | 40,939 | `192 ETH` | **1.12M ETH** (`2.5%`) | **5,487 (`75.7%`)** | 29 (`5.9%`) |
| **16,000** | `8,192 ETH` | **36,507** | **`63 ETH`** | **0.67M ETH** (`1.5%`) | **3,707 (`51.1%`)** | 25 (`5.1%`) |

*(Source: `nakamoto.kyne.eu/data/seats.json`, Dec 5, 2026; asymptotic floor of
distinct withdrawal addresses = `32,626`.)*

**Two foundational takeaways follow immediately:**
1. **`MaxEB = 8,192 ETH` is indispensable**: Keeping `MaxEB = 2,048 ETH` at an
   8k–16k cap excludes `11.6M–28.0M ETH` and wipes out up to 97% of mid-sized
   operators alongside 100% of small operators.
2. **Even *perfect* per-address consolidation at `MaxEB = 8,192 ETH` leaves
   `36,507` validators—still excluding 100% of single-validator 32 ETH solo
   stakers (`lowest_kept = 63 ETH` at 16k seats, `801 ETH` at 8k seats)**. Any
   8k–16k cap *always* places 32 ETH solo stakers outside the top seats, making
   the treatment of non-Core validators the central design question for Ethereum's
   decentralization.

---

## 3. Macro-Design Space & Core-Dev Proposals

Seven distinct proposals have been floated or prototyped across core-dev
discussions and branches:

```mermaid
flowchart TD
    Root["PQ Consensus Fast Path (No Mandatory leanVM)"]
    Root --> CapSet["Cap Per-Epoch Attesters (Keep 12.8-min Finality)"]
    Root --> AllVote["Keep 100% Attester Set (Amortize Across Time or Keys)"]

    CapSet --> TopN["1. pq-fast/gloas-min: Top-N (16k) + 90%-Pay Passive Reserve"]
    CapSet --> BaseOrbit["2. Baseline pq-orbit: 7,168 Core + 1,024 Uniform Orbit"]
    CapSet --> SoloOrbit["3. Solo-Friendly pq-orbit: 7,168 Core + 3,072 Smooth PPS Orbit + Compact Blocks"]
    CapSet --> ForceMerge["4. Forced Per-Address Consolidation (N >= 100) + Small-Staker Skip"]

    AllVote --> DynFin["5. Dynamic Finality / Long-Epoch Gasper (dynamic-finality branch)"]
    AllVote --> RollFin["6. Fast LMD-GHOST + Rolling Multi-Epoch FFG Finality"]
    AllVote --> OpRole["7. In-Protocol Node Operator Key Delegation (1 PQ Key / Operator)"]
```

### 3.1 `pq-fast/gloas-min` (`Top-N` + 90%-Pay Reserve) vs. `pq-orbit`
Inspecting the `ethlabs-org:pq-fast/gloas-min` executable specification
(`MAX_ACTIVE_VALIDATORS = 16,384`, `RESERVE_REWARD_QUOTIENT = 10`) clarifies why
Ethlabs subsequently pivoted toward `pq-orbit`—and what `pq-fast/gloas-min` got
right on cryptography:
- **Structural drawbacks of `Top-N + Reserve` (`pq-fast/gloas-min`)**:
  1. *Halts permissionless 32 ETH entry*: `exit_unseated_entrants` immediately
     force-exits any new deposit whose balance does not beat the Top-16,384 bar,
     closing Ethereum validator entry to solo stakers until `leanVM` ships.
  2. *In-protocol second-class status & 10% APR penalty*: Non-seated validators
     earn 90% of attestation yield (`reward - reward // 10`) for doing zero
     attestation work, while their effective balance is frozen (`get_effective_balance_cap`).
  3. *Untested PQ signing stack across solo operators*: Passive reserve
     validators almost never exercise their `leanXMSS` signing pipelines (only
     on ~1.8 proposals/year), risking mass operational failures when `leanVM`
     later re-enables full-set attestations.
  4. *Shared exit-churn bottleneck & low-stake seat freeze*: Reserve exits
     consume the attesting set's exit churn (a reserve exit wave stalls Core
     exits), and `process_seat_updates` freezes completely whenever attesting
     stake averages `<= 128 ETH/seat`.
- **Major cryptographic & fork-choice strengths in `pq-fast/gloas-min` that
  `pq-orbit` should adopt** *(detailed in Section 5.8)*:
  - Pre-committed Merkle `VRFProof` RANDAO reveals (`36B XMSSPubkey + 36B
    VRFRoot` in `Bytes72` registration) to prevent non-unique XMSS signature
    RANDAO grinding.
  - Complete removal of forgeable BLS consensus surfaces (`VoluntaryExit` moved
    to EL-contract-verified XMSS `VoluntaryExitRequest`; `BLSToExecutionChange`
    and BLS `SyncCommittee` removed; `PTC_SIZE_PQ = 128` moved wire-only with
    `has_payload_vote_margin`).

### 3.2 Evaluating Other Core-Dev Suggestions (Dec 8 Discussion)
- **Forced in-protocol consolidation of withdrawal addresses with `N >= 100`
  validators (`Luca | Vero`)**: Would merge ~670k institutional validators down
  to ~20k without relying on voluntary coordination, *but* (a) still hits the
  `~36.5k–50k` per-address floor (still over an 8k–16k budget without excluding
  32 ETH solo stakers), (b) breaks accounting for protocols where distinct
  node operators share one withdrawal vault (e.g., Lido's withdrawal vault
  spanning 30+ independent operators, shuffling stake across operators!), and
  (c) becomes unnecessary if fork-time opt-in mass consolidation (`same
  withdrawal_address + same pq_pubkey`) is paired with Smooth Orbit.
- **In-protocol Node Operator Role with 1 shared `leanXMSS` signing key across
  many validators (`Potuz` / `fradamt`)**: Because there are only `~7,773`
  distinct operators on mainnet (`nakamoto.kyne.eu`), letting an operator sign
  once per slot on behalf of all its validators across different customer
  withdrawal addresses could fit 100% of stake into `<10,000` signatures/epoch
  *without* commingling withdrawal addresses. However, designing, auditing, and
  integrating delegated operator-key registries, revocation, and cross-validator
  slashing attribution is substantially heavier for a Q1 2027 emergency fork
  than `pq-orbit`.
- **Increasing global `PROPOSER_WEIGHT` (`Anders Elowsson`)**: Shifting consensus
  issuance from attestations to block proposals lets small validators earn more
  from active work and reduces attester-vs-proposer griefing ratios, *but*
  severely inflates annual yield variance for 32 ETH solo stakers (who propose
  only ~1.8 blocks/year, `CV > 70%`). Scaling **only the proposer's inclusion
  reward for Orbit attestations** by the Orbit duty multiplier (Section 5.4)
  eliminates the `256×` inclusion-reward asymmetry *without* shifting solo-staker
  income onto rare block proposals.
### 3.3 Dynamic Finality (`dynamic-finality` Branch): Verified Cycle & Finality Estimates

Because scaling a 32 ETH validator's single-epoch FFG vote to `~17,000 ETH`
violates Casper accountable safety (only `32 ETH` is slashable), preserving
**100% (`~14.8M ETH`) slashable finality** requires cycling through the entire
active validator set. In the sibling `dynamic-finality` branch, one full cycle
is **1 dynamic epoch** of `L = ceil(V / C)` slots (`T_cycle = 12s * L`);
standard Casper FFG `process_justification_and_finalization` justifies a
checkpoint after **`1.0×` cycle (`1` epoch)**, finalizes a checkpoint after
**`2.0×` cycles (`2` epochs)**, and finalizes an average mid-epoch transaction
after **`2.5×` cycles (`2.5` epochs)** (`3.0×` worst-case).

Crucially, the `dynamic-finality` prototype's `ATTESTER_CAP_PER_SLOT = 6,250`
(`48–64 min` checkpoint finality at `750k–1M` validators) **implicitly assumes
`leanVM` aggregation**: without `leanVM`, `6,250` raw `leanXMSS` signatures per
12-second block would be **`11.06–13.11 MiB` (`11.6–13.8 MB`) of signatures per
block** (`> MAX_PAYLOAD_SIZE = 10 MiB`) and ~45–50 MB/slot of GossipSub vote
traffic. Under realistic **unaggregated** `leanXMSS` carrying capacities, cycling
through today's **`~750,000` validators** (`742,248` active on Dec 5, 2026)
stretches finality into **many hours**:

| Steady Carrying Capacity `C` (`sigs / 12s block`) | Raw Signature Payload / Block (`1,856–2,200 B`) | Network / Missed-Slot Regime (`jvm-libp2p` & Gloas `3.0s` cutoff) | **1 Full Cycle (`1` Epoch)** at `750k` Validators | **Checkpoint Finality (`2` Epochs)** | **Average Tx Finality (`2.5` Epochs)** | **Worst-Case Tx Finality (`3` Epochs)** |
| :---: | :---: | :--- | :---: | :---: | :---: | :---: |
| **`256`** | `0.45–0.54 MiB` | Conservative (`pq-orbit` 8k rate; `4×` catch-up room under `1,024` cap) | `2,930` slots = **`9.77 h`** | **`19.53 h`** | **`24.42 h`** *(>1 day)* | **`29.30 h`** |
| **`500`** | `0.89–1.05 MiB` | **Realistic unaggregated sweet spot** (`2×` catch-up room under `~2 MiB` block ceiling) | `1,500` slots = **`5.00 h`** | **`10.00 h`** | **`12.50 h`** | **`15.00 h`** |
| **`1,000`** | `1.77–2.10 MiB` | **Hard chunked ceiling** (`125 × 16 KiB` = `2.91s p99`; **0% catch-up room** after missed slot) | `750` slots = **`2.50 h`** | **`5.00 h`** | **`6.25 h`** | **`7.50 h`** |
| **`2,000`** | `3.54–4.20 MiB` | **Fails P2P** (`9.17s p99` block; subnet vote gossip hits `6.22s p99` even with Compact Blocks) | `375` slots = **`1.25 h`** | **`2.50 h`** | **`3.13 h`** | **`3.75 h`** |
| **`6,250`** *(branch default)* | `11.06–13.11 MiB` | **Requires `leanVM` aggregation** (`>10 MiB` `MAX_PAYLOAD_SIZE` unaggregated) | `120` slots = **`24.0 m`** | **`48.0 m`** | **`60.0 m`** | **`72.0 m`** |

Even with `MaxEB = 8,192 ETH` consolidation, unaggregated `dynamic-finality` only
approaches sub-hour finality after heavy stake merging:
- **Low consolidation (`230,168` validators)**: **`3.07 h` ckpt / `3.84 h` avg**
  at `C = 500` (`1.54 h` ckpt / `1.93 h` avg at `C = 1,000`).
- **Medium consolidation (`111,168` validators)**: **`1.49 h` ckpt / `1.86 h` avg**
  at `C = 500` (`44.8 m` ckpt / `56.0 m` avg at `C = 1,000`).
- **Per-address consolidation floor (`36,507` validators @ `8,192` MaxEB)**:
  **`29.6 m` ckpt / `37.0 m` avg** at `C = 500` (`14.8 m` ckpt / `18.5 m` avg at
  `C = 1,000`).

Moreover, running `5.0-hour` (`1,500`-slot) epochs at `750k` unconsolidated
validators (`C = 500`, **`46.9×` longer** than a 32-slot epoch) triggers severe
protocol side effects unless re-parameterized:
1. **Per-slot LMD-GHOST weight drops `46.9×`** (`~29.6k ETH/slot` vs. `~1.39M
   ETH/slot` today, weakening single-slot fork-choice reorg resistance).
2. **ePBS builder payment lockup (`5–10 hours`)**: `builder_pending_payments`
   settles once per `process_epoch` for the previous epoch, locking builder
   liquidity for hours instead of `6.4–12.8 minutes`.
3. **Epoch-denominated queues slow `46.9×`**: `MIN_VALIDATOR_WITHDRAWABILITY_DELAY`
   (`256` epochs) stretches from `27.3 hours` to **`53.3 days`** (`104 days` at
   `C = 256`), and per-epoch activation/exit/consolidation churn slows `46.9×`.
4. **State & ring-buffer limits**: `ptc_window` (~4 epochs = `~6,000` slots)
   adds `~24.6 MB` to `BeaconState`, and for `C <= 183` sigs/slot (`2 * L >=
   8,192 = SLOTS_PER_HISTORICAL_ROOT`), early `previous_epoch`
   attestations fail `state.slot - data.slot < SLOTS_PER_HISTORICAL_ROOT`.

### 3.4 Cross-Architecture Tradeoff Matrix

| Architecture | Ships Q1 2027 (No `leanVM`)? | Finality Latency (No `leanVM` @ `750k` → Consolidated) | FFG Slashable Revert Cost | Solo Staker Finality Voice | 32 ETH Entry & APR Parity | Sub-Core Consolidation Incentive | Home Proposer 3.0s Upload Safety | Spec & Fork-Choice Complexity |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`pq-fast/gloas-min` (`Top-16k` + 90% Reserve)** | Yes | **12.8 min** *(ckpt)* / 16.0 min *(avg)* | ~85–98% *(with `8192` MaxEB)* | **0%** (excluded) | **Closed entry; -10% CL APR** | Strong (`+10%` cliff at seat bar) | Needs chunking + compact blocks | Medium *(seat churn + reserve)* |
| **Baseline `pq-orbit` (`7,168` Core + `1,024` Orbit)** | Yes | **12.8 min** *(ckpt)* / 16.0 min *(avg)* | 60.9–70.4% (`8.8–10.4M ETH`) | **0.30%** (sidelined) | Open; 100% APR *(threatened by tax)* | **Broken (`3.9×–16×` worse variance)** | **Fails (`2.9–10.1s` > `3.0s`)** | **Low** |
| **Solo-Friendly `pq-orbit` (`7,168` Core + `3,072` PPS Orbit)** | **Yes** | **12.8 min** *(ckpt)* / 16.0 min *(avg)* | **62.6–72.8% (`9.3–10.9M ETH`)** | **5.14%** (`18.3×` baseline) | **Open; exact 100% APR (`0 bps` tax)** | **Aligned (`0.91×–0.95×` variance)** | **Safe (`0.53–0.57s` < `3.0s`)** | **Low-Medium** |
| **Dynamic Finality (`dynamic-finality`, no `leanVM`, `C=500–1k`)** | Yes | **`5.0–10.0 h` ckpt (`6.25–12.5 h` avg)** @ 750k → `0.5–3.1 h` consolidated *(~48–64 m only **with** `leanVM`)* | **100% (`~14.8M ETH`)** | **100% preserved** | **Open; exact 100% APR** | Shortens epoch globally | Safe *with* compact blocks | **Medium-High** *(branch schedules + queue re-scaling)* |
| **Rolling Multi-Epoch FFG Finality (no `leanVM`, `C=500–1k`)** | Yes | **`5.0–10.0 h`** @ 750k → `0.5–3.1 h` consolidated | **~95–100%** | **100% preserved** | Open; exact 100% APR | Shortens finality window | Safe *with* compact blocks | Medium |
| **Operator-Key Delegation (`1` PQ Key / Operator)** | Tight / H1 2027 | **12.8 min** *(ckpt)* / 16.0 min *(avg)* | **~98–100%** | **100% preserved** | Open; exact 100% APR | Per-operator key grouping | Safe *with* compact blocks | **High** *(delegation + slashing)* |

---

## 4. Quantitative Defect Analysis of Baseline `pq-orbit`

Simulations in [`pq_orbit_baseline_sim.py`](simulations/pq_orbit_baseline_sim.py)
evaluate ~44.4M staked ETH across four validator distributions: **Today
(Unconsolidated)**, **Low Consolidation (~230k validators)**, **Medium
Consolidation (~111k validators)**, and **High Consolidation (~11.6k
validators)**, with `CORE_ATTESTER_CAP = 7,168`, `ORBIT_ATTESTER_CAP = 1,024`,
and `MaxEB = 8,192 ETH`.

### 4.1 Defect 1: Finality Haircut, Whale Amplification & the `PROPOSER_SCORE_BOOST` Dilemma

| Scenario | Total Validators | Core Stake Share | Non-Core Stake | Sampled Orbit Weight / Epoch | FFG Revert Cost (`ETH`) | 10% Whale Vote Share | 25% Cartel Slot Share |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Today (Unconsolidated)** | 1,050,850 | 19.34% | 35.81M ETH | 35.1k ETH (**0.408%**) | **2.87M** *(19.4% of Gasper)* | 51.50% | **128.76%** |
| **Low Consolidation** | 230,168 | 60.76% | 17.04M ETH | 78.3k ETH (**0.296%**) | **8.82M** *(60.9% of Gasper)* | 16.41% | **41.03%** |
| **Medium Consolidation** | 111,168 | 70.08% | 13.29M ETH | 130.8k ETH (**0.419%**) | **10.42M** *(70.4% of Gasper)* | 14.21% | 35.53% |
| **High Consolidation** | 11,568 | 96.90% | 1.36M ETH | 317.3k ETH (**0.738%**) | **14.33M** *(97.6% of Gasper)* | 10.24% | 25.61% |

- **Directly implied by the Ethlabs post**: The `8.82M ETH` FFG reversion cost,
  the `~0.3%` Orbit voting share, and the `1.66×` amplification of Core operators
  follow directly from the post's own figures (`26.6M ETH` Core + `83k ETH`
  Orbit → `(1/3) × 26.68M = 8.89M ETH` and
  `4.44M / 26.68M = 16.64%` for a 10% staker, which linearly
  maps a 25% total-stake cartel to **`41.6%`** of attesting stake). Orbit
  consensus weight *had* to be left unscaled because single-epoch virtual FFG
  weights are unbacked by slashable collateral and inject high random-sample
  variance into LMD-GHOST.
- **The `fork-choice.md` `PROPOSER_SCORE_BOOST` dilemma**: Upstream Heze uses a
  single helper `calculate_committee_fraction(state, percent)` for both
  `PROPOSER_SCORE_BOOST` (`40%`) and proposer-reorg thresholds (`20%` head
  weakness, `160%` parent strength).
  - If `calculate_committee_fraction` measures the *selected* attesters (as in
    `pq-fast/gloas-min` and our baseline `pq-orbit`), reorg thresholds stay
    calibrated, **but** a 25% total-stake cartel (`41.03% > 40%`) overpowers
    proposer boost and can unilaterally reorg solo proposers via timing games.
  - Conversely, if `calculate_committee_fraction` is left on *all* active stake
    (including non-attesting stake), proposer boost explodes to `40% / 29% =`
    **`138%` of an entire slot's votes** at today's consolidation levels (and
    `REORG_PARENT_WEIGHT_THRESHOLD` hits **`552%`**, breaking late-block reorgs).
  Decoupling `compute_proposer_score` from `calculate_committee_fraction`
  (Section 5.7) is required to avoid both failure modes.
- **Causal coupling to consolidation incentives (`17.04M ETH` only collapses
  when consolidation stalls)**: Per `nakamoto.kyne.eu` (`32,626` distinct
  withdrawal addresses, of which `24,636` single-validator `32 ETH` addresses
  hold just `~0.79M ETH` = `1.8%` of all stake), almost all of the `17.04–17.79M
  ETH` outside Core in Low consolidation belongs to multi-validator entities.
  When effective `>2,048 ETH` and sub-Core consolidation incentives exist:
  1. **`81%–91%` (`~13.8–15.5M ETH`) moves directly into Core (`100%` voting
     weight every epoch)**: At `nakamoto.kyne.eu`'s strict per-address limit
     (`36,507` total validators at `MaxEB = 8,192 ETH`), `7,168` Core seats hold
     `~41.14M ETH` (`92.7%` of all stake) and only `~3.25M ETH` remains outside
     Core (`1.59M ETH` in High), restoring **`93.4%–98.9%`** epoch voting stake
     (`13.83–14.64M ETH` FFG revert cost) and cutting a 25% cartel's slot share
     to **`25.3%–26.8%` (`<< 40%`)**.
  2. **Even if all `17.79M ETH` remained outside Core**, consolidating `223k`
     sub-Core keys down to `~12k` keys raises sampled Orbit weight from
     `81.7k ETH` (`0.31%`) to **`1.52M ETH` (`5.4%`)** at `1,024` Orbit seats
     and **`4.55M ETH` (`14.6%`)** at `3,072` Orbit seats (`13.66M ETH` /
     `33.9%` at `9,216` Orbit seats). Defect 1 is therefore an urgent warning
     that `pq-orbit` *must* get consolidation incentives right (Defects 2–4).

### 4.2 Defect 2: The Sub-Core Consolidation Variance Paradox
Under Uniform Orbit, every non-core validator is sampled at `p = N_orbit / N_pool`
regardless of balance (`0.459%/epoch` in Low). Merging `k` `32 ETH` keys into
one `32k ETH` validator below the `2,048 ETH` Core cutoff reduces annual
random draws `k`-fold while scaling per-duty stake `k`-fold:

| Operator Stake | Consolidation Scenario | Split `32 ETH` Keys (`CV%` / `p01` Yield) | Consolidated 1 Key (`CV%` / `p01` Yield) | Variance Inflation When Consolidated |
| :--- | :--- | :---: | :---: | :---: |
| **128 ETH** (`k = 4`) | Low | **2.54%** / 93.87% | **5.03%** / 88.83% | **3.91× higher variance** |
| **512 ETH** (`k = 16`) | Low | **1.31%** / 97.02% | **5.15%** / 88.30% | **15.52× higher variance** |
| **128 ETH** (`k = 4`) | Medium | **1.77%** / 95.84% | **3.51%** / 92.13% | **3.92× higher variance** |
| **512 ETH** (`k = 16`) | Medium | **0.88%** / 97.97% | **3.54%** / 91.76% | **16.08× higher variance** |

### 4.3 Defect 3: Whale `32 ETH` Slashing-Shelter Asymmetry & the "Consolidation Tax" Trap
A `2,048 ETH` operator keeping `64 × 32 ETH` validators in the Orbit earns 100%
expected APR (`0.64%` annual CV across 64 keys) while exposing only `9.40 ETH`
per epoch instead of `2,048 ETH`—cutting expected 1-epoch accidental signer
fault slashing (at 0.5% concurrent background slash) by **`99.54%`**
(`31.22 ETH → 0.1434 ETH`), and also creating what Barnabé noted as a **free
deconsolidation griefing vector** to bloat the non-core pool. Trying to counter
this by lowering Orbit APR taxes every 32 ETH solo staker who *cannot*
self-consolidate to 2,048 ETH.

### 4.4 Defect 4: The `>2,048 ETH` Consolidation Tragedy of the Commons
`pq-orbit` relies on large operators consolidating above today's `2,048 ETH`
limit into `8,192 ETH` validators: if whales stop at `2,048 ETH`, `7,168` Core
seats hold **at most `7,168 × 2,048 = 14.68M ETH` (`33.1%` of `44.39M ETH`)**,
capping FFG revert cost near `~4.9M ETH`. Yet comparing `4 × 2,048 ETH` vs.
`2 × 4,096 ETH` vs. `1 × 8,192 ETH` (`0x02` credentials, `3.00%` base APR over
`82,125` epochs) reveals a **net negative private incentive** to merge `>2,048 ETH`:

| Dimension (`8,192 ETH` Total Capital) | `4 × 2,048 ETH` | `2 × 4,096 ETH` | `1 × 8,192 ETH` (`8,192` MaxEB) | Private Incentive (`2,048 → 8,192 ETH`) |
| :--- | :---: | :---: | :---: | :--- |
| **Base CL + Proposer + MEV APR** | `100.00%` | `100.00%` | `100.00%` | **`0.00 bps`** (strictly linear in `EB`) |
| **1-Yr Effective APY (`0x02` Hysteresis + Cap)** | **`3.0443%` (`+4.43 bps`)** | **`3.0449%` (`+4.49 bps`)** | **`3.0000%` (`+0.00 bps`)** | **`-4.43 bps/yr` (`-3.63 ETH/yr` lost compounding at cap!)** |
| **Core Attestation Variance** | `0.00%` | `0.00%` | `0.00%` | **`0.00%`** (merely donates 3 Core seats to rivals) |
| **Isolated 1-Key Initial Slash (`EB / 4096`)** | `0.500 ETH` | `1.000 ETH` | **`2.000 ETH`** | **`4.0×` worse** single-key initial penalty |
| **Isolated 1-Key Self-Correlation (`3 * EB^2 / S`)** | `0.283 ETH` | `1.134 ETH` | **`4.536 ETH`** | **`16.0×` worse** quadratic self-correlation penalty |
| **Isolated 1-Key Total Loss (incl. 36d exit bleed)** | **`10.58 ETH`** *(3 keys earn)* | **`21.73 ETH`** | **`45.72 ETH`** *(all exited)* | **`4.32×` worse** single-host failover blast radius |
| **Operator-Initiated `VoluntaryExit` Size** | `2,048 ETH` (`8` churn ep) | `4,096 ETH` (`16` ep) | **`8,192 ETH`** (`32` ep) | **`4×` chunkier** exits & partial-withdrawal full-exit lockups |

- **Zero seat-competition APR spread (`0.00 bps`)**: Under `pq-orbit`, Core and
  Orbit pay identical expected APR (and even if spilled into Orbit, large
  custodians with `20k–5M ETH` experience `<0.2%–0.5%` portfolio attestation CV
  vs. `3–6%` irreducible MEV variance, while gaining zero-penalty maintenance
  windows). Even under `pq-fast/gloas-min` (`-10%` Reserve cliff), mainnet can
  form only `~16,001` `2,048 ETH` validators (`32.77M ETH`), so at `N = 16,384`
  seats *every* `2,048 ETH` validator already fits without merging `>2,048 ETH`.
- **`MaxEB` ceiling auto-compounding loss (`-4.43 bps/yr`)**: Raising `MaxEB` to
  `8,192 ETH` lets `2,048 ETH` `0x02` validators auto-compound (`2,048 → 2,110
  ETH` in Year 1; `4,096 ETH` adds only `+0.06 bps` faster hysteresis stepping),
  whereas consolidating to `8,192 ETH` pins the validator at the cap on Day 1
  and sweeps all rewards out uncompounded.
- **Quadratic self-slashing & liquidity friction**: `process_slashings` includes
  the validator's own `EB` inside `3 * sum(state.slashings)`, creating a `16×`
  quadratic self-correlation jump (`0.283 → 4.536 ETH`) on isolated single-key
  faults; pending partial withdrawals block full exits (`pending_balance_to_withdraw
  == 0`); and `32 → 2,048 ETH` (`64×`) already captures **`98.44%`** of
  `leanXMSS` keygen/state/signing savings (`2,048 → 8,192 ETH` saves only the
  final `1.17%`).

### 4.5 Defect 5: Lumpy `218×` Offline Penalty Shock & Multi-Day Monitoring Droughts
- **99.70%-uptime home staker shock**: Across 246 offline epochs/year (brief
  ~19-minute ISP/power blips), standard Gasper delivers a deterministic
  `99.51%` net yield. Under baseline `pq-orbit`, each unlucky overlap wipes out
  **`1.57` full days** of net earnings; **`30.7%`** of 99.7%-uptime solo stakers
  suffer ≥2 misses/year, dropping `p01` net yield to **`87.61%`** (worst trial:
  **`82.47%`**).
- **Monitoring droughts**: **100.0%** of 100%-online healthy solo nodes in Low
  consolidation experience ≥1 **≥72-hour** zero-attestation drought per year,
  and **87.9%** experience ≥1 **≥120-hour (5-day)** drought (median annual max
  gap: **`146.7 hours` / `6.1 days`**).

### 4.6 Defect 6: Pre-Fork Preregistration Cliff & Bricked Proposer Slots
Leaving unregistered post-fork validators active with empty `PQPubkey()` while
blocking post-fork registration causes `-2.12%/yr` principal bleed, turns `10%`
of Orbit seats into dead weight (at 10% unregistered non-core stake), and
**bricks `3.92%` of all Ethereum blocks (`282.6 blocks/day`)** whenever an
unregistered validator is drawn as proposer and fails `process_randao`.

### 4.7 Defect 7: Home Proposer Upload Cliff & Historical NVMe Storage Bloat
On a `15 Mbps` home uplink (`D = 8` mesh peers), transmitting raw 2,200-byte
signatures inside `SignedBeaconBlock` takes **`2.91s`** (steady 8k),
**`5.32s`** (steady 16k), and **`10.12s`** (1,024-sig catch-up block) against
Gloas's **`3.00s`** attestation deadline (`0.152s` on 1 Gbps datacenter links),
while writing **`1.48–2.96 TB/year`** of raw signature witnesses to disk.

### 4.8 Defect 8: `256.2×` Anti-Orbit Proposer Inclusion Starvation
Unscaled `get_base_reward` in `process_attestation` pays **`1,168 Gwei`** for a
2,200-byte `32 ETH` Orbit signature vs. **`299,190 Gwei`** for an `8,192 ETH`
Core signature (`256.2×/byte`), causing rational builders to evict **100%
(`0.0%` included)** of solo Orbit signatures whenever missed slots push pending
signatures past `MAX_ATTESTATION_SIGNATURES_PER_BLOCK = 1,024`.

---

## 5. Suggested Protocol Improvements ("Solo-Friendly `pq-orbit`")

The upgraded specification on branch `pq-orbit` implements seven targeted fixes
(verified in [`test_pq_orbit.py`](tests/core/pyspec/eth_consensus_specs/test/pq_orbit/test_pq_orbit.py)),
complemented by cryptographic hardening recommendations from `pq-fast/gloas-min`.

### 5.1 Zero-Penalty Hibernation & Lookahead-Safe Post-Fork `0x01`/`0x02` Activation
- **Mechanism** ([`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md),
  [`fork.md`](specs/_features/pq_orbit/fork.md)): Unregistered validators enter
  zero-reward, zero-penalty hibernation (`PQPubkey() == 0x00..00`), filtered out
  of both `get_core_and_orbit_indices` and `get_beacon_proposer_indices`
  (`0.0` bricked blocks/day, `0.0` dead Orbit seats, `0.00%` principal bleed).
- **Lookahead-safe wakeup**: Post-fork `process_validator_pq_registration_request`
  (authenticated by the `0x01`/`0x02` withdrawal address, zero BLS reliance)
  activates the key at `compute_activation_exit_epoch(current_epoch)` (`+5`
  epochs = `32.0 min`) so `get_beacon_committee` never mutates mid-epoch while
  validating prior-slot attestations in the same block. Registering an existing
  active PQ key from the same withdrawal address post-fork triggers in-protocol
  consolidation.

### 5.2 Smooth Stake-Proportional Systematic Orbit (`Orbit-Proper` via Madow PPS)
- **Mechanism** (`get_core_and_orbit_indices` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)): After seating
  `CORE_ATTESTER_CAP`, any remaining validator with
  `EB_i * N_orbit >= S_pool` is promoted to
  deterministic Core duty so all Orbit pool members satisfy
  `p_i = (EB_i * N_orbit) / S_pool < 1`.
  Intersecting cumulative `EB_i * N_orbit` intervals across the RANDAO-shuffled
  pool with uniform grid points `offset + k * S_pool` selects *exact*
  `N_orbit` distinct validators without replacement at exact inclusion
  probability `p_i`, paid single-division `Uint256` multiplier
  `S_pool / (EB_i * N_orbit)`.
- **Impact**: Completely eliminates the `3.91×–16.08×` sub-Core consolidation
  variance penalty (`0.91×–0.95×`) while preserving 100.00% APR parity.

### 5.3 Compact-Block Gossip Reconstruction & Witness Pruning — Unlocking `3,072` Orbit Seats
- **Mechanism** ([`p2p-interface.md`](specs/_features/pq_orbit/p2p-interface.md)):
  Because nodes already receive individual `leanXMSS` attestations across the 16
  attestation subnets during the preceding slot, `compress_signed_beacon_block`
  replaces each 2,200-byte in-block signature with an 8-byte domain-bound digest
  `Bytes8(sha256(hash_tree_root(att.data) + sig)[:8])`, shrinking a
  1,024-signature block payload from **`2.25 MB` to `8.19 KB` (`-99.6%`)** (so
  the entire compact block fits in `<8–10` 16 KiB GossipSub chunks instead of
  `125` chunks!). Post-finality `prune_block_attestation_signatures` strips raw
  2,200-byte witnesses while retaining `signatures_root = hash_tree_root(att.signatures)`.
- **Impact & Cross-Layer Synergy**: Cuts `15 Mbps` home-proposer first-hop
  upload on a 1,024-sig catch-up block from **`10.12s` to `0.57s` (`-94.4%`)**,
  cuts annual NVMe growth from **`1.48 TB/yr` to `12.1 GB/yr` (`-99.18%`)**, and
  unlocks raising `ORBIT_ATTESTER_CAP` from `1,024` to **`3,072`** (`10,240`
  total attesters/epoch)—improving single `32 ETH` solo variance (`5.11% →
  4.57%`) and multiplying sampled Orbit consensus stake **18.3×**
  (`78.3k → 1,429.9k ETH/epoch`).

### 5.4 Proposer Inclusion Reward Parity & Dedicated Orbit Block-Space Reserve
- **Mechanism** (`process_attestation` and `process_operations` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)): Scales each
  attester's proposer reward contribution by `get_attester_reward_multiplier`
  (raising a 32 ETH Orbit signature's proposer reward **`173.5×`**, from
  `1,168 Gwei` to **`202,622 Gwei`**—`2.71×` higher than a `2,048 ETH` Core
  signature) and reserves `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128` signature
  slots exclusively for Orbit attestations (`100.0%` Orbit inclusion under
  congestion).

### 5.5 Asymmetric Leaky-Bucket Streak-Smoothed Offline Penalties
- **Mechanism** (`process_orbit_streak_updates` and `get_orbit_penalty_multiplier`
  in [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)): Increments
  `orbit_missed_streaks[i]` by **`+2`** on a missed sampled Orbit duty and
  decrements by **`-1`** on a timely target hit (`ORBIT_PENALTY_RAMP_DUTIES = 6`).
  An isolated home-ISP blip (`0 → 2`) incurs only a **`1×` unscaled base
  penalty (`-99.42%` penalty shock)**, whereas a chronic 40%-uptime lazy
  validator has positive drift (`+0.80/duty`), saturating `streak >= 6` (`2.94%`
  net yield vs. `25.75%` under naive instant-reset).

### 5.6 Duty-Scaled Slashing Parity (Closing the Whale Shelter & Griefing Vector at `0.00 bps` Tax)
- **Mechanism** (`slash_validator` and `process_slashings` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)): Scales initial
  slashing, `state.slashings`, and `validator_slash_multipliers[index]`
  proportional slashing by the validator's duty multiplier (capped at
  `effective_balance`). A `2,048 ETH` whale split into `64 × 32 ETH` Orbit keys
  faces **exact 1:1 initial slashing parity (`0.5000 ETH`)** with Core and
  **`82.4×` stronger** correlated 1-epoch fault slashing (`11.813 ETH` vs.
  `0.1434 ETH`)—eliminating the slashing shelter without cutting Orbit APR.

### 5.7 Stake-Normalized Proposer Score Boost
- **Mechanism** (`compute_proposer_score` in
  [`fork-choice.md`](specs/_features/pq_orbit/fork-choice.md)): Normalizes
  `PROPOSER_SCORE_BOOST` (`40%`) against total PQ-active stake per slot, capped
  at `MAX_PROPOSER_BOOST_COMMITTEE_PERCENT = 60%` of selected slot weight,
  keeping `calculate_committee_fraction` (`20%` / `160%` reorg thresholds)
  properly calibrated while raising the total-stake cartel needed to overpower a
  solo proposer from **`24.4%` back to `38.43%` (`> 1/3` BFT)**.

### 5.8 Additional Post-Quantum Hardening Adopted from `pq-fast/gloas-min`
For a production mainnet Q1 2027 deployment, Solo-Friendly `pq-orbit` should
also incorporate four orthogonal cryptographic cleanups prototyped in
`ethlabs-org:pq-fast/gloas-min`:
1. **Pre-committed Merkle `VRFProof` RANDAO (`Bytes72 = 36B XMSSPubkey + 36B
   VRFRoot`)**: Because stateful/randomized `leanXMSS` signatures are not
   unique, signature-based `randao_reveal` allows proposer RANDAO grinding;
   committing to a per-slot secret Merkle root (`VRFRoot`) at registration time
   makes RANDAO ungrindable.
2. **Elimination of all forgeable BLS operations**: Replace CL BLS
   `SignedVoluntaryExit` with EL-contract-verified XMSS `VoluntaryExitRequest`
   (alongside EIP-7002 withdrawal-address exits), remove `BLSToExecutionChange`,
   and suspend BLS `SyncCommittee` until `leanVM` restores succinct light-client
   proofs.
3. **Wire-only PQ Payload Timeliness Committee (`PTC_SIZE_PQ = 128` +
   `has_payload_vote_margin`)**: Transition ePBS builder bids, payload
   envelopes, and PTC votes to `leanXMSS`, dropping in-block BLS
   `payload_attestations` and adding `has_payload_vote_margin` to protect
   empty-payload proposers against PTC equivocation.
4. **Fork-boundary checkpoint seat stability**: Freeze PQ registration seat
   promotions `2` epochs prior to `PQ_FORK_EPOCH` (or finalize before
   activating) so `store.justified_checkpoint` and `PQ_FORK_EPOCH` agree on the
   attesting set across the fork boundary.

### 5.9 Aligning `>2,048 ETH` Whale Consolidation Incentives at `0.00 bps` Solo Cost
To ensure the network actually converges from Low (`60%` Core stake) to the
per-address/High consolidation equilibrium (`93.4%–98.9%` voting stake,
`13.83–14.64M ETH` FFG revert cost) without relying on custodian altruism or
taxing `32 ETH` Orbit solo stakers:
1. **Decouple `MaxEB` auto-compounding headroom (`MaxEB = 16,384 ETH` for
   `8,192 ETH` consolidations, or target `~7,000 ETH` merges under `8,192 ETH`)**:
   Eliminates the `-4.43 bps/yr` `0x02` cap-truncation penalty on `8,192 ETH`
   validators.
2. **Exclude self-balance from `process_slashings` correlation
   (`max(0, sum(state.slashings) - validator_eb)`)**: Removes the `16.0×`
   quadratic self-correlation surcharge (`4.536 ETH` vs. `0.283 ETH`) on
   isolated single-key operational faults while keeping 100% of correlated BFT
   attack slashing intact.
3. **Continuous `Orbit-Proper` duty scaling up to `MaxEB`
   (`p_i = min(1, EB_i / EB_full)` with `EB_full ≈ 6,000–8,192 ETH`)**: Requires
   consolidating near `8,192 ETH` (rather than `2,048 ETH`) to earn a
   deterministic `p = 1.0`, `0%`-variance seat.
4. **Core-only seat congestion rebate (`0.00 bps` impact on Orbit)**: Inside
   Core *only*, assess a small per-seat congestion fee proportional to unused
   seat capacity `(MaxEB - EB_i)` and rebate it pro-rata to Core stake (clamped
   so Core APR `>=` Orbit APR at the cutoff), directly rewarding `4 × 2,048 →
   1 × 8,192 ETH` merges for freeing 3 Core seats while leaving `32 ETH` Orbit
   solo stakers untouched.

---

## 6. Master Before-vs-After Simulation Summary

Reproduced via `python simulations/pq_orbit_baseline_sim.py` and
`python simulations/pq_orbit_improved_sim.py` (Low consolidation, ~44.4M ETH):

| Dimension | Metric | Baseline `pq-orbit` | Solo-Friendly `pq-orbit` | Net Improvement |
| :--- | :--- | :---: | :---: | :--- |
| **Consensus & Reorg Safety** | Sampled Orbit stake / epoch (`% weight`) | `78.3k ETH` (`0.296%`) | **`1,429.9k ETH` (`5.141%`)** | **18.3× Orbit weight** (`+450.5k ETH` FFG revert cost) |
| | Min total-stake cartel to overpower boost | `24.4%` | **`38.43%`** | **Restores >1/3 BFT solo-proposer reorg resistance** |
| **Consolidation & Variance** | `32 ETH` solo annual reward CV (`mean gap`) | `5.11%` (`23.2h`) | **`4.57%` (`18.5h`)** | **Lower variance & 20% shorter duty intervals** |
| | `128 ETH` (`4×32` merged) variance ratio (`CV`) | `3.91×` worse (`5.03%`) | **`0.95×` (`2.22%`, `4.6h`)** | **Cures sub-Core consolidation penalty** |
| | `512 ETH` (`16×32` merged) variance ratio (`CV`) | `15.52×` worse (`5.15%`) | **`0.91×` (`1.10%`, `1.2h`)** | **17× lower variance when consolidated** |
| **Slashing Game Theory** | `2,048 ETH` split (`64×32` Orbit) initial slash | `0.0023 ETH` | **`0.5000 ETH`** *(= Core)* | **Exact 1:1 initial fault parity** |
| | `2,048 ETH` split 1-epoch correlated slash | `0.1434 ETH` | **`11.813 ETH`** | **82.4× deterrence; `0.00 bps` Orbit APR tax** |
| **Uptime & Operations** | Isolated missed Orbit duty penalty | `~0.60 days` | **`0.0028 days`** *(1× base)* | **-99.42% home ISP-blip penalty** |
| | `99.7%`-uptime home `p01` net yield *(vs `40%` lazy)* | `87.61%` *(lazy: `2.50%`)* | **`89.09%`** *(lazy: `2.94%`)* | **Protects home blips; crushes chronic lazy nodes** |
| **Migration Resilience** | `10%` late non-core principal bleed / yr | `-2.12% / yr` *(locked out)* | **`0.00% / yr`** *(32-min EL wakeup)* | **Zero principal bleed + post-fork `0x01`/`0x02` recovery** |
| | Bricked blocks / day & dead Orbit seats / epoch | `282.6 / day` & `102.4` | **`0.0 / day` & `0.0`** | **100% eliminates bricked slots & dead committees** |
| **Networking & Storage** | `15 Mbps` home upload (`256` / `512` / `1,024` sigs) | `2.91s` / `5.32s` / `10.12s` | **`0.53s` / `0.54s` / `0.57s`** | **Up to 94.4% faster; safe under 3.0s Gloas cutoff** |
| | Annual NVMe signature storage growth | `1.48 TB / yr` | **`12.1 GB / yr`** | **-99.18% historical witness storage** |
| **Builder Inclusion** | `32 ETH` Orbit proposer reward & backlog inclusion | `1,168 Gwei` / `0.0%` | **`202,622 Gwei` / `100.0%`** | **173.5× reward/byte + `128`-sig Orbit block reserve** |

---

## 7. Strategic Recommendations

1. **Choose Solo-Friendly `pq-orbit` over `Top-N + Reserve` (`pq-fast/gloas-min`),
   while merging `pq-fast/gloas-min`'s cryptographic cleanups.** Because real
   mainnet withdrawal-address fragmentation (`36,507` validators even at
   `MaxEB = 8,192 ETH` per `nakamoto.kyne.eu`) excludes 100% of 32 ETH solo
   stakers from an 8k–16k Top-N set, Solo-Friendly `pq-orbit` is strictly
   healthier for Ethereum's already-strained Operator Nakamoto coefficient (`8`)
   —keeping 32 ETH entry open, 100% APR parity, and active `leanXMSS` signing
   across all node tiers while merging `pq-fast/gloas-min`'s `VRFProof` RANDAO
   and BLS-forgery removals.
2. **Pair `SignedCompactBeaconBlock` (8-byte signature digests) with `16 KiB`
   GossipSub chunking.** Chunking alone (`jvm-libp2p`: `2.91s p99` from a 10
   Gbit pool proposer) leaves `<90 ms` margin under Gloas's `3.00s` deadline and
   still breaks when a `15–25 Mbps` home staker is the block proposer.
   Transmitting 8-byte digests for pre-gossiped `SingleAttestation` signatures
   cuts block signature bytes by `99.6%` (`2.25 MB → 8.2 KB`), protecting home
   proposers and comfortably unlocking `10,240–16,384` attesters/epoch.
3. **Use Madow Stake-Proportional Orbit (`Orbit-Proper`), Duty-Scaled Slashing
   Parity, and `>2,048 ETH` Whale Consolidation Alignment instead of an Orbit
   APR "consolidation tax".** Combining PPS Orbit and duty-scaled slashing with
   `MaxEB` compounding headroom (`16,384 ETH` or `~7,000 ETH` target merges),
   self-excluded slashing correlation, and a Core-only seat congestion rebate
   aligns consolidation incentives from `32 ETH` all the way to `8,192 ETH`—lifting
   voting stake to `93.4%–98.9%` without taxing 32 ETH solo stakers.
4. **Ship Orbit-aware validator tooling before testnet launch:**
   - Lookahead-checked zero-downtime maintenance (`drain-for-maintenance` during
     the >98% of epochs where an Orbit validator has no duty).
   - Duty-based health alerts (`orbit_missed_streaks` + p2p sync status rather
     than "no attestation in `N` hours") so 2–5 day Poisson sampling intervals
     never trigger false alarms.
