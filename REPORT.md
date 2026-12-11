# Post-Quantum Consensus Fast-Path Design Report: `pq-orbit`, Solo-Staker Failure Modes, and Protocol Improvements

*Repository context*: Analysis and executable specification work built atop
Heze (`EIP-7732` ePBS + `EIP-8483` Post-Quantum Material Registration) on branch
`pq-orbit` (with cross-comparison to the variable-epoch `dynamic-finality`
experiment).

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
signatures to ~2,200-byte hash-based `leanXMSS` signatures (~23× larger, with no
native cryptographic aggregation) on an accelerated ~Q1 2027 (`pqai`) schedule
forces Ethereum to confront a three-way engineering trilemma before `leanVM`
recursive STARK aggregation is production-ready:

1. **Cryptographic minimalism**: Jumping directly to pure hash-based `leanXMSS`
   without waiting on a single-implementation zkVM (`leanVM`) formal
   verification and audit bottleneck.
2. **Finality latency**: Preserving Gasper's fixed 32-slot epochs and
   12.8-minute finality.
3. **Full-stake participation & solo-staker parity**: Allowing every validator
   (from 32 ETH solo stakers to 8,192 ETH custodians) to attest every epoch with
   full economic security and low operational friction.

**Baseline `pq-orbit`** ("Orbit-lite") resolves this trilemma by sacrificing
every-epoch full-set participation: it raises `MaxEB` from `2,048 ETH` to
`8,192 ETH`, assigns `7,168` seats/epoch (`7/8`) to the largest validators by
effective balance (**Core**), and samples `1,024` seats/epoch (`1/8`) uniformly
by validator count from the remaining active validator set (**Orbit**), scaling
Orbit rewards and penalties inversely to sampling frequency while preserving
full-set block proposals.

Compared to a **`Top-N` + passive reserve** cutoff—which would close
permissionless 32 ETH entry and demote solo stakers into non-attesting reserve
recipients taking a 10–20% APR haircut—`pq-orbit` is a major philosophical win
for decentralization. **However, implementing and simulating baseline `pq-orbit`
atop the actual Heze/Gloas specification reveals seven serious defects**, three
of which are acute spec-level failure modes not visible in high-level sketches:

1. **Finality security drop (`-39.1%`) & a 25%-cartel `PROPOSER_SCORE_BOOST`
   breach**: Because Orbit votes carry unscaled balance weight, `223,000`
   non-core validators (`17.04M ETH`) collapse to **`0.296%`** of epoch voting
   weight in Low consolidation, FFG reversion cost drops from `14.80M ETH` to
   **`8.82M ETH`**, and a **25% total-stake cartel reaches `41.03% > 40%` of
   slot committee weight**—enabling unilateral LMD-GHOST timing-game reorgs
   against uncensored solo-staker blocks.
2. **Sub-Core consolidation variance paradox (`3.91×–16.08×` variance
   inflation)**: Uniform-by-validator-count Orbit sampling actively punishes any
   operator below `2,048 ETH` who consolidates (`4 × 32 → 128 ETH` quadruples
   variance; `16 × 32 → 512 ETH` multiplies variance `16×`).
3. **Whale slashing-shelter asymmetry (`99.54%` single-epoch fault reduction)**:
   A `2,048 ETH` operator staying split across `64 × 32 ETH` Orbit validators
   earns ~100% expected APR (`0.64%` annual CV) while cutting 1-epoch accidental
   signer fault slashing exposure from `31.22 ETH` to **`0.143 ETH`**—creating
   pressure to impose an Orbit APR "consolidation tax" that would directly harm
   32 ETH solo stakers.
4. **Lumpy `218×` single-miss penalty shock & 6-day monitoring droughts**: A
   single 6.4-minute overlap between a home ISP reboot and a sampled Orbit duty
   wipes out **`1.57` full days** of net earnings (`99.7%`-uptime home staker
   1st-percentile net yield drops to **`87.61%`**), while **100%** of healthy
   100%-online solo nodes experience **≥72-hour** zero-attestation gaps every
   year (median annual max drought: **`146.7 hours` / `6.1 days`**).
5. **Pre-fork preregistration cliff & systemic bricked proposer slots
   *(Critical)***: Blocking post-fork registration while leaving unregistered
   validators active with an empty `PQPubkey()` inflicts `-2.12%/yr` principal
   bleed, wastes `10%` of Orbit seats as dead weight, and **bricks `3.92%` of
   all Ethereum blocks (`282.6 blocks/day` at 10% missed registrations)** on
   `process_randao`.
6. **Home upload serialization vs. Gloas's 3.0s attestation deadline & NVMe
   bloat *(Critical)***: Heze inherits Gloas's tightened
   `ATTESTATION_DUE_BPS_GLOAS = 2500` (**`3.00s`**) deadline. Over a `15 Mbps`
   residential upload link ($D = 8$ GossipSub peers), propagating raw in-block
   `leanXMSS` signatures takes **`2.91s`** (steady 8k), **`5.32s`** (steady
   16k), and **`10.12s`** (1,024-sig catch-up block)—orphaning home proposers
   while appending **`1.48–2.96 TB/year`** of raw signature bytes to SSDs.
7. **`256.2×` anti-Orbit proposer inclusion starvation *(Critical)***: Unscaled
   `get_base_reward` in `process_attestation` pays a proposer **`1,168 Gwei`**
   to include a 2,200-byte `32 ETH` Orbit signature vs. **`299,190 Gwei`** for
   an `8,192 ETH` Core signature (`256.2×/byte`), causing rational builders to
   drop **100% (`0.0%` inclusion)** of solo Orbit signatures during
   post-missed-slot congestion.

**Key conclusion**: `pq-orbit` *can* be made safe and fair for solo stakers
without delaying Q1 2027 delivery, **provided seven targeted protocol fixes
("Solo-Friendly `pq-orbit`") are baked into the initial fork specification**.
Alternatively, if Ethereum is willing to accept ~50–65 minute finality during
the interim quarters before `leanVM`, **Dynamic Finality (Long-Epoch
PQ-Gasper)**—paired with our Compact-Block gossip, witness pruning, and
zero-penalty hibernation fixes—preserves 100% economic finality (~14.8M ETH) and
eliminates the Core/Orbit split altogether.

---

## 2. Hard Constraints on Heze/Gloas

Any viable Q1 2027 post-quantum consensus upgrade must respect three physical
and protocol boundaries present in the current `consensus-specs` codebase:

### 2.1 Signature Size & Non-Aggregatability (`leanXMSS`)
- **BLS12-381 today**: 48-byte public keys, 96-byte signatures, native algebraic
  aggregation across entire slot committees (`FastAggregateVerify`), yielding
  ~12 KB/block of attestation signature data.
- **`leanXMSS` without `leanVM`**: 32-byte Merkle root public keys (`PQPubkey`),
  ~2,200-byte Winternitz-Merkle hash-based signatures (`PQSignature`), zero
  native aggregation. Every participating attester in a block requires a
  distinct 2,200-byte witness and ~80–150 SHA-256 evaluations for verification.

### 2.2 Tightened Intra-Slot Deadlines in Gloas/Heze (`EIP-7732`)
In Phase0 through Fulu, attesters voted at 4.0 seconds (`1/3` of a 12-second
slot). In **Gloas/Heze**, enshrined Proposer-Builder Separation (`EIP-7732`)
compresses the beacon block propagation budget to **`3.00 seconds`**
(`ATTESTATION_DUE_BPS_GLOAS = 2500`, followed by payload reveal at `5000 bps`
and PTC voting at `7500 bps`).

When a solo staker on an asymmetric residential connection (e.g., `300 Mbps`
down / `15 Mbps` up) proposes a block and fans it out to $D = 8$ GossipSub mesh
peers, every extra megabyte embedded directly in `SignedBeaconBlock` costs:

$$\Delta t_{\text{first-hop}} = \frac{1\text{ MB} \times 8\text{ bits/B} \times 8\text{ peers}}{15\text{ Mbit/s}} \approx 4.27\text{ seconds} > 3.00\text{ seconds}$$

Embedding 0.56–2.25 MB of raw `leanXMSS` signatures directly inside gossiped
blocks is therefore fundamentally incompatible with residential block proposals
under Gloas/Heze slot timings unless block gossip is decoupled from raw
signature transmission.

### 2.3 Active Key Migration (`EIP-8483`)
Heze introduces `ValidatorPQRegistrationRequest` (`0x05` execution-layer request
authenticated by a validator's `0x01` or `0x02` withdrawal address, carrying
`pq_data: Bytes64`). Because `leanXMSS` secret trees can only be generated by
each validator operator, passive binary-only node upgrades cannot migrate keys.
Protocol rules governing *late* or *dormant* operators determine whether solo
stakers face catastrophic principal loss and whether the network suffers
chronic missed proposals post-fork.

---

## 3. Macro-Design Space Comparison

Before optimizing `pq-orbit` internally, it is instructive to map the broader
space of post-quantum consensus bridges that avoid a hard liveness dependency on
`leanVM`:

```mermaid
flowchart TD
    Root["PQ Consensus Fast Path (No Mandatory leanVM)"]
    Root --> FixedEpoch["Keep 12.8-min Finality (32-Slot Epochs)"]
    Root --> FlexFinality["Relax Finality Latency (~25-65 min)"]
    Root --> HybridCrypto["Change Crypto or Optional Provers"]

    FixedEpoch --> TopN["Top-N + Passive Reserve"]
    FixedEpoch --> BaseOrbit["Baseline pq-orbit (Uniform Raw-Weight Orbit)"]
    FixedEpoch --> SoloOrbit["Solo-Friendly pq-orbit (Smooth PPS + Compact Blocks + Hibernation)"]

    FlexFinality --> DynFin["Dynamic Finality / Long-Epoch Gasper (dynamic-finality branch)"]
    FlexFinality --> RollFin["Fast LMD-GHOST + Rolling Multi-Epoch FFG Finality"]

    HybridCrypto --> HybridStark["Raw pq-orbit Fallback + Optional Builder STARK Proofs"]
    HybridCrypto --> Lattice["Compact Stateless Lattice Interim (e.g., Falcon ~666 B)"]
```

### 3.1 Why Single-Epoch Orbit Votes Cannot Carry Scaled FFG Weight
A natural question raised in community review (`dschawid`) is: *why not scale
each sampled Orbit validator's Casper FFG and LMD-GHOST weight by $1 / p_i$
(e.g., `32 ETH × 218 ≈ 6,976 ETH`) so the Orbit stands in for all `17.04M ETH`
outside the Core?*

Doing so within a **single** epoch breaks **accountable safety**:
- If two conflicting checkpoints finalize using virtual scaled weights, 1/3 of
  *weighted votes* equivocated—**not** 1/3 of actual slashable collateral. An
  adversary bribing or compromising 350 sampled 32 ETH Orbit validators could
  cast `~6M ETH` of virtual FFG weight while risking at most
  `350 × 32 = 11,200 ETH` of real slashable stake.
- In LMD-GHOST, concentrating `~7,000–17,000 ETH` of fork-choice weight onto
  randomly drawn 32 ETH keys introduces high per-slot sample variance and bribery
  leverage.

Consequently, restoring ~100% slashable finality weight without `leanVM`
requires *accumulating distinct real validators across more slots*—either via
**Dynamic Finality (`dynamic-finality` branch)** or **Rolling Multi-Epoch FFG
Finality**.

### 3.2 Cross-Architecture Tradeoff Matrix

| Architecture | Ships Q1 2027 (No `leanVM`)? | Finality Latency | FFG Slashable Revert Cost | Solo Staker Finality Voice | 32 ETH Entry & APR Parity | Sub-Core Consolidation Incentive | Home Proposer 3.0s Upload Safety | Spec & Fork-Choice Complexity |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Top-N` + Passive Reserve** | Yes | 12.8 min | ~65–95% | **0%** (excluded) | **Closed entry; -10% to -20% APR** | Forced pay gap | Poor without compact blocks | Low-Medium |
| **Baseline `pq-orbit`** | Yes | 12.8 min | 60.9–70.4% (`8.8–10.4M ETH`) | **0.30%** (sidelined) | Open; 100% APR *(threatened by tax)* | **Broken (`3.9×–16×` worse variance)** | **Fails (`2.9–10.1s` > `3.0s`)** | **Low** |
| **Solo-Friendly `pq-orbit`** *(Implemented on `pq-orbit`)* | **Yes** | **12.8 min** | **62.6–72.8% (`9.3–10.9M ETH`)** | **5.14%** (`18.3×` baseline) | **Open; exact 100% APR (`0 bps` tax)** | **Aligned (`0.91×–0.95×` variance)** | **Safe (`0.53–0.57s` < `3.0s`)** | **Low-Medium** |
| **Dynamic Finality / Long-Epoch Gasper** *(`dynamic-finality` + Compact Blocks)* | **Yes** | ~50–64 min *(shrinks with consolidation)* | **100% (`~14.8M ETH`)** | **100% preserved** | **Open; exact 100% APR** | Neutral / shortens epoch | **Safe *only* with compact blocks** *(raw = `13.8 MB/slot` at 6,250 cap!)* | **Medium-High** *(branch-dependent epoch schedules)* |
| **Rolling Multi-Epoch FFG Finality** | Yes | ~25–51 min | **~95–100%** | **100% preserved** | Open; exact 100% APR | Neutral | Safe with compact blocks | Medium |
| **Hybrid Raw + Optional Builder STARKs** | Yes | 12.8 min | 63% $\to$ **100%** as provers activate | 5% $\to$ **100%** | Open; exact 100% APR | Aligned | Safe | Medium *(dual witness path)* |

> **Important cross-branch observation on `dynamic-finality`**: The sibling
> `dynamic-finality` branch sets `ATTESTER_CAP_PER_SLOT = 6,250` (giving 160-slot
> / 32-minute epochs at 1M validators, or ~50–64 min finality). At 2,200 bytes
> per unaggregated `leanXMSS` signature, 6,250 raw signatures per slot equals
> **`13.75 MB/slot`** (`MAX_PAYLOAD_SIZE` is 10 MB!). Even reducing
> `ATTESTER_CAP_PER_SLOT` to `512–1,024` (yielding ~100–200 slot epochs under
> Medium consolidation) still requires **Compact-Block signature reconstruction,
> witness pruning, and zero-penalty hibernation** developed in Section 5. Those
> three improvements are universal prerequisites for *any* non-`leanVM` PQ fork.

---

## 4. Quantitative Defect Analysis of Baseline `pq-orbit`

Simulations in [`pq_orbit_baseline_sim.py`](simulations/pq_orbit_baseline_sim.py)
evaluate ~44.4M staked ETH across four validator distributions: **Today
(Unconsolidated, ~1.05M validators)**, **Low Consolidation (~230k validators)**,
**Medium Consolidation (~111k validators)**, and **High Consolidation (~11.6k
validators)**, with `CORE_ATTESTER_CAP = 7,168`, `ORBIT_ATTESTER_CAP = 1,024`,
and `MaxEB = 8,192 ETH`.

### 4.1 Defect 1: Finality Haircut, Whale Amplification & the 25%-Cartel Boost Breach

| Scenario | Total Validators | Core Stake Share | Non-Core Stake | Sampled Orbit Weight / Epoch | FFG Revert Cost (`ETH`) | 10% Whale Vote Share | 25% Cartel Slot Share |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Today (Unconsolidated)** | 1,050,850 | 19.34% | 35.81M ETH | 35.1k ETH (**0.408%**) | **2.87M** *(19.4% of Gasper)* | 51.50% | **128.76%** |
| **Low Consolidation** | 230,168 | 60.76% | 17.04M ETH | 78.3k ETH (**0.296%**) | **8.82M** *(60.9% of Gasper)* | 16.41% | **41.03%** |
| **Medium Consolidation** | 111,168 | 70.08% | 13.29M ETH | 130.8k ETH (**0.419%**) | **10.42M** *(70.4% of Gasper)* | 14.21% | 35.53% |
| **High Consolidation** | 11,568 | 96.90% | 1.36M ETH | 317.3k ETH (**0.738%**) | **14.33M** *(97.6% of Gasper)* | 10.24% | 25.61% |

Two acute risks stand out:
1. **Dependency on pre-fork consolidation**: If `pq-orbit` activates before
   large operators consolidate (`Today`), FFG economic security collapses to
   **`2.87M ETH`** (19.4% of today's security) and a single 10% staker commands
   **51.5%** of all fork-choice weight. Mass consolidation at the fork is not an
   optimization—it is load-bearing for basic BFT safety.
2. **Proposer-boost reorg threshold breach**: In Heze/Gloas, honest block
   proposers receive `PROPOSER_SCORE_BOOST = 40%` of a slot committee's weight.
   Under full Gasper, a 25%-stake cartel holds 25% of slot weight (`< 40%`) and
   cannot unilaterally reorg an honest solo proposer via late attestation
   reveals. Under baseline `pq-orbit` Low consolidation, that same 25% cartel
   controls **`41.03% > 40%`** of slot weight—allowing a sub-BFT cartel to
   systematically reorg uncensored blocks proposed by solo stakers.

### 4.2 Defect 2: The Sub-Core Consolidation Variance Paradox
Under baseline Uniform Orbit, every validator outside the Core has equal
per-epoch selection probability $p = N_{\text{orbit}} / N_{\text{pool}}$
regardless of balance (`0.459%/epoch` in Low, `0.985%/epoch` in Medium). An
independent staker below the `2,048 ETH` Core cutoff who consolidates $k$
`32 ETH` validators into one $32k\text{ ETH}$ validator reduces their annual
binomial trials from $82,125 \cdot k$ to $82,125$ while multiplying per-duty
stake by $k$:

| Operator Stake | Consolidation Scenario | Split `32 ETH` Keys (`CV%` / `p01` Yield) | Consolidated 1 Key (`CV%` / `p01` Yield) | Variance Inflation When Consolidated |
| :--- | :--- | :---: | :---: | :---: |
| **128 ETH** (`k = 4`) | Low | **2.54%** / 93.87% | **5.03%** / 88.83% | **3.91× higher variance** |
| **512 ETH** (`k = 16`) | Low | **1.31%** / 97.02% | **5.15%** / 88.30% | **15.52× higher variance** |
| **128 ETH** (`k = 4`) | Medium | **1.77%** / 95.84% | **3.51%** / 92.13% | **3.92× higher variance** |
| **512 ETH** (`k = 16`) | Medium | **0.88%** / 97.97% | **3.54%** / 91.76% | **16.08× higher variance** |

Uniform Orbit creates a strict **anti-consolidation incentive** across the entire
`64–2,047 ETH` segment—directly undermining the Orbit consolidation needed to
reach the Medium and High scenarios.

### 4.3 Defect 3: Whale Slashing-Shelter Asymmetry & the "Consolidation Tax" Trap
As noted by Anders Elowsson (`aelowsson`), even a `2,048 ETH` Core-eligible
operator has a strong risk-management incentive to remain split into
`64 × 32 ETH` Orbit validators:
- **Identical expected APR (`100%`)** with negligible annual variance across 64
  independent keys (**`0.64% CV`** in Low consolidation).
- **`99.54%` reduction in single-epoch fault slashing exposure**: If an
  accidental signer/failover bug double-signs during 1 epoch alongside 0.5%
  background slashings, a consolidated `2,048 ETH` Core validator exposes all
  `2,048 ETH` (`0.50 ETH` initial + `30.72 ETH` correlation = **`31.22 ETH`
  slashed**), whereas `64 × 32 ETH` Orbit validators expose only
  `64 × 0.00459 × 32 = 9.40 ETH` in expectation (**`0.1434 ETH` slashed**).

If core developers attempt to force whale consolidation by reducing Orbit APR
relative to Core APR, **every 32 ETH solo staker—who cannot reach 2,048 ETH
without surrendering custody to a pool or megapool—pays a permanent yield tax**.

### 4.4 Defect 4: Lumpy `218×` Offline Penalty Shock & Multi-Day Monitoring Droughts
- **Fat-tailed downside for 99.7%-uptime home stakers**: Simulating 3,000
  validator-years at **99.70% uptime** (246 offline epochs/year from brief
  ~19-minute residential ISP/power/router interruptions):
  - Under standard Gasper, net consensus yield is a rock-solid **`99.51%`**.
  - Under baseline `pq-orbit` (Low), each unlucky overlap between a brief outage
    and a sampled Orbit duty wipes out **`1.57` full days** of net earnings
    (`217.8×` forfeited reward + `217.8 × 40/64` scaled penalty). **`30.7%`** of
    99.7%-uptime solo stakers suffer ≥2 unlucky misses in a year, pulling
    1st-percentile net yield down to **`87.61%`** (worst trial: **`82.47%`**).
- **Universal false-positive liveness alerts**: Even for a **100.0%-online**
  healthy solo validator in Low consolidation (`23.2h` mean gap), **100.0%** of
  validators experience at least one **≥72-hour** zero-attestation gap per year,
  and **87.9%** experience at least one **≥120-hour (5-day)** drought (median
  annual maximum gap: **`146.7 hours` / `6.1 days`**).

### 4.5 Defect 5: Pre-Fork Preregistration Cliff & Systemic Bricked Blocks *(New Spec Finding)*
Under baseline `pq-orbit`, validators that miss the pre-fork `EIP-8483`
registration window enter the post-fork active set with `PQPubkey() == 0x00..00`
and are blocked from post-fork registration:

| Missed Non-Core Registrations | Unregistered Validators | Unregistered Stake | Wasted Dead Orbit Seats / Epoch | Bricked Proposer Slots (% of All Blocks) | Guaranteed Missed Blocks / Day | Unregistered Solo Principal Bleed / Yr |
| :---: | ---: | ---: | ---: | :---: | ---: | :---: |
| **5%** | 11,150 | 852,160 ETH | 51.2 / 1,024 | **1.96%** | **141.3 / day** | -2.12% / yr |
| **10%** | 22,300 | 1,704,320 ETH | 102.4 / 1,024 | **3.92%** | **282.6 / day** | -2.12% / yr |
| **15%** | 33,450 | 2,556,480 ETH | 153.6 / 1,024 | **5.89%** | **423.8 / day** | -2.12% / yr |

Whenever `compute_proposer_indices` selects an unregistered active validator,
`process_randao` and `verify_block_signature` reject `PQPubkey()`, **turning
every assigned proposal into a guaranteed missed slot** and triggering multi-slot
attestation backlogs that compound Defects 6 and 7.

### 4.6 Defect 6: Home Proposer Upload Cliff & Historical NVMe Storage Bloat
Against Heze/Gloas's **`3.00s`** attestation deadline ($D = 8$ GossipSub mesh
fanout, `120 KB` base block overhead + `2,200 B` per raw signature):
- **Steady-state 8k (`256` sigs = `563.2 KB` sigs)**: **`2.91s`** first-hop
  upload on `15 Mbps` residential broadband—consuming **97% of the entire 3.00s
  slot propagation budget** before multi-hop traversal or verification even
  begins.
- **Steady-state 16k (`512` sigs = `1,126.4 KB` sigs)**: **`5.32s`** (`> 3.00s`,
  systematically late/orphaned for home proposers).
- **Catch-up block (`1,024` sigs = `2,252.8 KB` sigs)**: **`10.12s`** on `15 Mbps`
  home upload vs. **`0.152s`** on `1 Gbps` datacenter fiber.
- **Unpruned SSD storage**: **`1.48 TB/year`** at 8k attesters/epoch
  (**`2.96 TB/year`** at 16k attesters/epoch) of historical signature bytes
  alone.

### 4.7 Defect 7: `256.2×` Anti-Orbit Proposer Inclusion Starvation *(New Spec Finding)*
In Heze/Electra's `process_attestation`, proposer inclusion rewards are
computed from unscaled `get_base_reward(state, index)`:
- Including one 2,200-byte `8,192 ETH` Core signature pays **`299,190 Gwei`**.
- Including one 2,200-byte `2,048 ETH` Core signature pays **`74,797 Gwei`**.
- Including one 2,200-byte `32 ETH` solo Orbit signature pays **`1,168 Gwei`**
  (**`256.2×` less reward per byte**).

Whenever missed slots (such as those caused by Defect 5 or 6) push pending
signatures past `MAX_ATTESTATION_SIGNATURES_PER_BLOCK = 1,024`, a
profit-maximizing builder sorting by `proposer_reward / byte` **evicts 100% of
32 ETH Orbit signatures first (`0.0%` included)**—inflicting `218×` scaled
penalties on solo stakers whose nodes attested honestly and on time.

---

## 5. Suggested Protocol Improvements ("Solo-Friendly `pq-orbit`")

All seven defects are resolved in the upgraded executable specification under
[`specs/_features/pq_orbit/`](specs/_features/pq_orbit/beacon-chain.md) with
minimal consensus complexity and zero `leanVM` dependency.

### 5.1 Zero-Penalty Hibernation & Lookahead-Safe Post-Fork `0x01`/`0x02` Activation
- **Spec mechanics** ([`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md),
  [`fork.md`](specs/_features/pq_orbit/fork.md)):
  - Adds `validator_pq_pubkeys: ProgressiveList[PQPubkey]` and
    `validator_pq_activation_epochs: ProgressiveList[Epoch]`.
  - Validators without a pre-fork registration enter **hibernation**
    (`PQPubkey() == 0x00..00`, `activation_epoch = FAR_FUTURE_EPOCH`).
    `is_pq_active_validator(state, index, epoch)` excludes hibernated validators
    from **both** `get_core_and_orbit_indices` and
    `get_beacon_proposer_indices`, while `get_flag_index_deltas` assigns `0`
    reward and `0` penalty to non-selected validators.
  - Post-fork `process_validator_pq_registration_request` remains enabled for
    all active/hibernated validators authenticated by their `0x01` or `0x02`
    execution withdrawal address (`request.source_address`).
- **Critical lookahead invariant**: Activating a PQ key immediately mid-epoch
  during `apply_parent_execution_payload` would mutate
  `get_pq_active_validator_indices` before `process_operations` validates
  prior-slot attestations in the *same* block, shifting `get_beacon_committee`!
  Scheduling post-fork wakeup at
  `compute_activation_exit_epoch(get_current_epoch(state))` (`+5` epochs =
  `32.0 minutes`) while initializing pre-fork registrations to `GENESIS_EPOCH`
  keeps committee shufflings, `proposer_lookahead`, and `ptc_window` 100%
  immutable across `MAX_SEED_LOOKAHEAD`.
- **Bonus post-fork consolidation**: Submitting a `ValidatorPQRegistrationRequest`
  with the same `pq_pubkey` as an already-active validator sharing the same
  `source_address` automatically triggers in-protocol consolidation.

### 5.2 Smooth Stake-Proportional Systematic Orbit (`Orbit-Proper` via Madow PPS)
- **Spec mechanics** (`get_core_and_orbit_indices` and
  `get_attester_reward_multiplier` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)):
  1. Rank RANDAO-shuffled PQ-active validators descending by
     `effective_balance`; assign the top `CORE_ATTESTER_CAP` to the Core.
  2. Iteratively promote any remaining pool validator satisfying
     $\text{EB}_i \cdot N_{\text{orbit}} \ge S_{\text{pool}}$ into deterministic
     every-epoch Core selection (`orbit_rem -= 1`, `S_pool -= EB_i`) until every
     remaining pool validator strictly satisfies
     $p_i = \frac{\text{EB}_i \cdot N_{\text{orbit}}}{S_{\text{pool}}} < 1$.
  3. Shuffle the remaining pool with `orbit_seed`, draw a single uniform integer
     phase `offset = int.from_bytes(sha256(orbit_seed + b"pps_offset"), "little") % S_pool`,
     and select validator $i$ whenever its cumulative interval
     `[cum, cum + EB_i * orbit_rem)` crosses `offset + k * S_pool` for
     $k \in \{0, \dots, N_{\text{orbit}} - 1\}$.
- **Mathematical guarantees**:
  - **Strictly without replacement**: Because $\text{EB}_i \cdot N_{\text{orbit}} < S_{\text{pool}}$,
    no validator's interval has width $\ge S_{\text{pool}}$, so no validator can
    ever cross two grid points.
  - **Exact sample count & inclusion probability**: Exactly $N_{\text{orbit}}$
    grid points span $[0, S_{\text{pool}} \cdot N_{\text{orbit}})$, selecting
    exactly $N_{\text{orbit}}$ distinct validators with exact probability $p_i$.
  - **Exact reward parity & consolidation neutrality**: Single-division `Uint256`
    scaling by `(S_pool, EB_i * N_orbit)` gives 100.00% expected APR parity across
    all stake sizes while completely eliminating the `3.91×–16.08×` sub-Core
    consolidation variance penalty (`0.91×–0.95×`).

### 5.3 Compact-Block Gossip Reconstruction & Witness Pruning — Unlocking `3,072` Orbit Seats
- **Spec mechanics** ([`p2p-interface.md`](specs/_features/pq_orbit/p2p-interface.md)):
  - Because individual 2,200-byte `leanXMSS` attestations propagate steadily
    across attestation subnets over the preceding 12 seconds (~47 KB/s average),
    peers already hold >98% of signatures in memory when the next block is
    proposed.
  - `compress_signed_beacon_block` replaces each 2,200-byte signature in
    `CompactAttestation` with an 8-byte domain-bound digest
    `Bytes8(sha256(hash_tree_root(att.data) + sig)[:8])`, shrinking a
    1,024-signature block payload from **`2.25 MB` to `8.19 KB` (`-99.6%`)**.
    Peers call `reconstruct_signed_beacon_block` against their local cache and
    fetch only the 1–3 missing signatures via single-roundtrip `Req/Resp`.
  - After finalization and weak-subjectivity expiry,
    `prune_block_attestation_signatures` replaces raw signature lists with
    `signatures_root = hash_tree_root(att.signatures)` (`PrunedAttestation`),
    cutting annual SSD growth by **`99.18%`** (`1.48 TB/yr -> 12.1 GB/yr`) while
    preserving verifiable `BeaconBlockBody` Merkle roots.
- **Cross-layer synergy (`ORBIT_ATTESTER_CAP: 1,024 → 3,072`)**: Eliminating the
  early-slot block upload burst (`10.12s -> 0.57s` on 15 Mbps upload) allows
  `ORBIT_ATTESTER_CAP` to expand safely from `1,024` to **`3,072`** (`10,240`
  total attesters/epoch, well inside the 8k–16k envelope)—simultaneously
  improving *single 32 ETH* solo-staker variance (`5.11% -> 4.57%`) and
  increasing sampled Orbit consensus stake **18.3×** (`78.3k -> 1,429.9k ETH`).

### 5.4 Proposer Inclusion Reward Parity & Dedicated Orbit Block-Space Reserve
- **Spec mechanics** (`process_attestation` and `process_operations` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)):
  - Multiplies each attester's proposer reward contribution by
    `get_attester_reward_multiplier(state, data.target.epoch, index)`. Because
    `get_base_reward` scales with $\text{EB}_i$ and the Orbit multiplier scales
    with $S_{\text{pool}} / (\text{EB}_i \cdot N_{\text{orbit}})$, $\text{EB}_i$
    cancels out: every 32 ETH solo Orbit signature represents `~5,548 ETH`-epochs
    of economic duty (at `3,072` Orbit seats, Low consolidation) and pays
    **`202,622 Gwei`** to the proposer (**`2.71×` higher** than a `2,048 ETH`
    Core signature!).
  - Enforces `ORBIT_SIGNATURE_RESERVE_PER_BLOCK = 128` (`core_signatures <= 896`
    out of `1,024`), preventing even an adversarial Core builder from crowding
    out Orbit votes.

### 5.5 Asymmetric Leaky-Bucket Streak-Smoothed Offline Penalties
- **Spec mechanics** (`process_orbit_streak_updates` and
  `get_orbit_penalty_multiplier` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)):
  - **Simulation-driven refinement**: Our initial resimulation tested resetting
    `orbit_missed_streaks[i] = 0` upon a single successful Orbit attestation.
    Simulations exposed a subtle loophole: a chronic **40%-uptime** lazy
    validator reset its streak on 40% of duties and earned **`+25.75%`** net
    yield (vs. `2.50%` in Gasper)!
  - **Leaky-bucket fix**: `orbit_missed_streaks[i]` increments by **`+2`** on a
    missed sampled Orbit duty and decrements by **`-1`** (floor `0`) on a timely
    target hit, with `ORBIT_PENALTY_RAMP_DUTIES = 6`:
    - An isolated home-ISP blip from a healthy node (`0 -> 2`) pays **only a
      `1×` unscaled base penalty** (**`-99.42%` penalty reduction**, `0.0028`
      days vs. `~0.60` days) and decays `2 -> 1 -> 0` over the next two duties.
    - A chronic 40%-uptime lazy validator has positive drift per duty
      ($0.60 \times (+2) + 0.40 \times (-1) = +0.80 > 0$), saturating
      `streak >= 6` and paying the full scaled penalty (**`2.94%`** net yield,
      matching full Gasper).

### 5.6 Duty-Scaled Slashing Parity (Closing the Whale Shelter at `0.00 bps` Tax)
- **Spec mechanics** (`slash_validator` and `process_slashings` in
  [`beacon-chain.md`](specs/_features/pq_orbit/beacon-chain.md)):
  - Scales initial slashing penalty, `state.slashings` epoch weight, and
    recorded `validator_slash_multipliers[index]` proportional slashing by the
    validator's duty multiplier at slash time (capped at `effective_balance`).
  - For a `2,048 ETH` operator split into `64 × 32 ETH` Orbit keys, expected
    initial slashing loss on a 1-epoch signer fault matches a consolidated
    `2,048 ETH` Core validator **1-to-1 (`0.5000 ETH` vs. `0.5000 ETH`)**, and
    expected correlated 1-epoch fault slashing increases **`82.4×`**
    (`0.1434 ETH -> 11.813 ETH`)—eliminating the slashing shelter with **`0.00
    bps` Orbit APR tax**.

### 5.7 Stake-Normalized Proposer Score Boost
- **Spec mechanics** (`compute_proposer_score` in
  [`fork-choice.md`](specs/_features/pq_orbit/fork-choice.md)):
  - Computes `PROPOSER_SCORE_BOOST` (`40%`) against total PQ-active stake per
    slot, capped at `MAX_PROPOSER_BOOST_COMMITTEE_PERCENT = 60%` of selected
    slot committee weight. In Low consolidation, boost rises to `60.0%` of
    selected slot weight (vs. `39.03%` for a 25% total-stake cartel), raising
    the cartel stake required to overpower an honest solo proposer from
    **`24.4%` back to `38.43%` (`> 1/3` BFT threshold)**.

---

## 6. Master Before-vs-After Simulation Summary

All values below are reproduced by running
`python simulations/pq_orbit_baseline_sim.py` and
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

1. **Do not ship raw baseline `pq-orbit` without the p2p, hibernation, and
   incentive fixes.** At minimum, **Compact-Block signature reconstruction**,
   **post-finality witness pruning**, **zero-penalty hibernation with post-fork
   `0x01`/`0x02` activation**, and **duty-scaled proposer inclusion rewards**
   are mandatory to prevent residential proposer orphaning, systemic missed
   blocks from late key migrations, and post-missed-slot Orbit starvation.
2. **Adopt Madow Stake-Proportional Orbit (`Orbit-Proper`) + Duty-Scaled
   Slashing Parity instead of any Orbit APR haircut.** Together they align
   consolidation incentives across both mid-sized operators (`64–2,047 ETH`) and
   whales (`≥ 2,048 ETH`) while keeping **100.00% APR parity** for 32 ETH solo
   stakers.
3. **Standardize client UX for Orbit operations before testnet launch:**
   - *Lookahead-aware maintenance*: Ship a `validator-client drain-for-maintenance`
     command that checks `get_epoch_attester_indices` across the current and
     next epoch (>98% of epochs are duty-free for a 32 ETH validator), turning
     infrequent Orbit sampling into a zero-downtime maintenance advantage for
     home stakers.
   - *Duty-aware monitoring*: Replace "attestations in last $N$ epochs" health
     alerts in Beacon APIs, Grafana dashboards, and explorers with
     **"assigned duties missed (`orbit_missed_streaks`)"** + p2p peer/sync
     liveness, preventing false-positive alarms during normal 2–6 day Poisson
     sampling gaps.
4. **Choosing between Solo-Friendly `pq-orbit` and `dynamic-finality`:**
   - Choose **Solo-Friendly `pq-orbit`** if preserving fixed 32-slot epochs,
     12.8-minute finality, and fixed-epoch dApp/bridge/client invariants is the
     top priority for a Q1 2027 release.
   - Choose **Dynamic Finality (`dynamic-finality` branch) + Section 5.1 & 5.3
     (Hibernation + Compact Blocks + Witness Pruning, with
     `ATTESTER_CAP_PER_SLOT ≈ 512–1,024`)** if core developers prefer ~50–65
     minute interim finality in exchange for **100% slashable economic security
     (`~14.8M ETH`)** and full every-epoch solo-staker participation from day
     one.
