# Baseline `pq-orbit` Defect Analysis & Simulation Report

This report analyzes the baseline [`pq-orbit`](../specs/_features/pq_orbit/beacon-chain.md)
executable specification implemented on top of Heze (`EIP-8483` PQ registrations)
using reproducible simulations in
[`simulations/pq_orbit_baseline_sim.py`](../simulations/pq_orbit_baseline_sim.py)
(raw outputs in [`simulations/baseline_results.json`](../simulations/baseline_results.json)).

---

## 1. Executive Summary of Quantitative Findings

Across ~44.4M staked ETH (`CORE_ATTESTER_CAP = 7,168`, `ORBIT_ATTESTER_CAP = 1,024`,
`MAX_EFFECTIVE_BALANCE_PQ_ORBIT = 8,192 ETH`, `PQ_SIGNATURE_SIZE = 2,200` bytes),
baseline `pq-orbit` exhibits **seven major structural defects** for solo stakers
and consensus resilience—including two new spec-level defects uncovered when
implementing the exact state transition on Heze/Gloas:

| # | Defect | Baseline `pq-orbit` Metric (Low Consolidation) | Impact Severity |
| :- | :--- | :--- | :---: |
| **1** | **Finality drop, whale concentration & proposer-boost overpower** | FFG revert cost drops **-39.1%** (`8.82M ETH`); 223k Orbit validators hold **0.296%** of epoch weight; a 25% cartel reaches **41.03% > 40% `PROPOSER_SCORE_BOOST`** | **High** |
| **2** | **Sub-Core consolidation variance paradox** | Merging `4×32 → 128 ETH` inflates reward variance **3.91×**; merging `16×32 → 512 ETH` inflates variance **15.52×** | **High** |
| **3** | **Whale slashing-shelter asymmetry (`aelowsson` defect)** | Splitting `2,048 ETH` into `64×32 ETH` Orbit keys keeps ~100% APR (`0.64%` CV) while cutting 1-epoch fault slashing exposure by **99.54%** (`31.22 ETH → 0.14 ETH`) | **High** |
| **4** | **Lumpy `218×` single-miss penalty & monitoring droughts** | 1 missed duty wipes out **1.57 days** of net yield (`99.7%`-uptime home staker `p01` drops to **87.61%**); **100%** of healthy solo nodes see **≥72h** droughts/yr (median max **146.7h**) | **High** |
| **5** | **Pre-fork preregistration cliff & bricked proposer slots** | If 10% of non-core keys miss pre-fork PQ setup: **2.12%/yr** principal bleed, **102.4** dead Orbit seats/epoch, and **3.92% of all blocks (282.6/day)** bricked on `process_randao` | **Critical** |
| **6** | **Home upload vs. Gloas 3.0s deadline & SSD bloat** | 15 Mbps home upload takes **2.91s** (steady 8k), **5.32s** (steady 16k), and **10.12s** (1,024-sig catch-up) vs. **3.0s** `ATTESTATION_DUE_BPS_GLOAS`; **1.48–2.96 TB/yr** raw sig storage | **Critical** |
| **7** | **256× anti-Orbit proposer inclusion starvation *(New)*** | `8,192 ETH` Core sig pays **299,190 Gwei** vs. **1,168 Gwei** for `32 ETH` Orbit sig (**256.2×/byte**); **0.0%** of solo Orbit sigs included under >1,024-sig backlog congestion | **Critical** |

---

## 2. Detailed Defect Analysis

### Defect 1: Finality Security Haircut, Voting Concentration & LMD-GHOST Reorg Threshold Breach

Because Orbit votes carry only their raw effective balance rather than sampling-scaled
consensus weight, FFG finality and LMD-GHOST fork choice rest >99.5% on the 7,168
Core seats:

| Scenario | Total Validators | Core Stake Share | Non-Core Stake (`ETH`) | Sampled Orbit Weight / Epoch | FFG Revert Cost (`ETH`) | 10% Whale Vote Share | 25% Cartel Vote Share |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Today (Unconsolidated)** | 1,050,850 | 19.34% | 35.81M | 35.1k (**0.408%**) | **2.87M** (19.4% of Gasper) | 51.50% | 128.76% |
| **Low Consolidation** | 230,168 | 60.76% | 17.04M | 78.3k (**0.296%**) | **8.82M** (60.9% of Gasper) | 16.41% | **41.03%** |
| **Medium Consolidation** | 111,168 | 70.08% | 13.29M | 130.8k (**0.419%**) | **10.42M** (70.4% of Gasper) | 14.21% | 35.53% |
| **High Consolidation** | 11,568 | 96.90% | 1.36M | 317.3k (**0.738%**) | **14.33M** (97.6% of Gasper) | 10.24% | 25.61% |

* **Critical LMD-GHOST finding:** In Heze/Gloas, `PROPOSER_SCORE_BOOST` is `40%`
  of a slot committee (`calculate_committee_fraction(state, 40)`). Under standard
  Gasper, a cartel with 25% of total staked ETH controls 25% of slot weight and
  *cannot* unilaterally overpower an honest solo proposer's 40% boost. Under
  baseline `pq-orbit` Low consolidation, that same 25% cartel controls **41.03%**
  of attesting slot weight—crossing the 40% threshold required to execute late-reveal
  reorgs against uncensored solo-staker blocks.

### Defect 2: The Sub-Core Consolidation Variance Paradox

Because baseline Orbit samples non-core validators **uniformly by validator count**
regardless of effective balance, any staker below the `2,048 ETH` Core cutoff who
consolidates multiple `32 ETH` validators reduces their independent random draws
per year from $82,125 \times k$ to $82,125$:

| Staker Size | Scenario | Split `32 ETH` Keys (`CV%` / `p01` Yield) | Consolidated 1 Key (`CV%` / `p01` Yield) | Variance Inflation |
| :--- | :--- | :---: | :---: | :---: |
| **128 ETH** (`k=4`) | Low | **2.54%** / 93.87% | **5.03%** / 88.83% | **3.91× worse** |
| **512 ETH** (`k=16`) | Low | **1.31%** / 97.02% | **5.15%** / 88.30% | **15.52× worse** |
| **128 ETH** (`k=4`) | Medium | **1.77%** / 95.84% | **3.51%** / 92.13% | **3.92× worse** |
| **512 ETH** (`k=16`) | Medium | **0.88%** / 97.97% | **3.54%** / 91.76% | **16.08× worse** |

Every rational operator between `64 ETH` and `2,047 ETH` is actively punished for
consolidating.

### Defect 3: Whale Slashing-Shelter Asymmetry & the "Consolidation Tax" Trap

For a `2,048 ETH` operator comparing `1 × 2,048 ETH` in the Core against keeping
`64 × 32 ETH` validators in the Orbit (Low consolidation, 0.5% concurrent background
slashing):

* **Expected APR:** Identical (`100%`), with negligible annual variance across
  64 independent keys (**0.64% CV**).
* **Single-epoch signer fault exposure:** `2,048.0 ETH` active per epoch in Core
  (**31.22 ETH** expected slash) vs. **9.40 ETH** active per epoch in Orbit
  (**0.143 ETH** expected slash)—a **99.54% reduction** in accidental slashing
  exposure.
* **Why an Orbit APR haircut fails solo stakers:** Attempting to force whale
  consolidation by lowering Orbit APR relative to Core APR imposes an unavoidable
  yield tax on 32 ETH solo stakers who *cannot* self-consolidate to 2,048 ETH.

### Defect 4: Lumpy `218×` Offline Penalty Shock & Multi-Day Monitoring Droughts

* **Honest home-ISP blip shock:** A realistic home staker with **99.70% uptime**
  (246 offline epochs/year across brief ~19-minute ISP/router outages) earns a
  deterministic **99.51%** net yield under full Gasper. Under baseline `pq-orbit`,
  each unlucky overlap between an outage and a sampled Orbit duty wipes out
  **1.57 full days** of net earnings (`217.8×` lost reward + `217.8 × 40/64`
  scaled penalty). Across 3,000 simulated validator-years:
  * **30.7%** of 99.7%-uptime solo stakers suffer ≥2 unlucky misses in a year.
  * 1st-percentile net yield drops to **87.61%** (worst trial: **82.47%**).
* **Monitoring droughts:** Even for a **100.0%-online** healthy solo validator
  in Low consolidation (~23.2h mean interval):
  * **100.0%** experience at least one **≥72-hour** zero-attestation gap per year.
  * **87.9%** experience at least one **≥120-hour (5-day)** gap per year (median
    annual maximum gap: **146.7 hours / 6.1 days**).

### Defect 5: Mandatory Pre-Fork Preregistration Cliff & Network-Wide Bricked Proposals

Baseline `pq-orbit` requires `leanXMSS` keys to be preregistered before the fork
and blocks post-fork registration for already-active validators. Because
unregistered validators remain in `get_active_validator_indices` with an empty
`PQPubkey()`, two severe failures occur simultaneously:

1. **Individual bleed:** Unregistered solo stakers fail every sampled Orbit duty
   and bleed **2.12% of principal per year** with no post-fork recovery path
   short of exiting.
2. **Systemic missed blocks:** Whenever an unregistered validator is sampled as
   slot proposer (`compute_proposer_indices`), `process_randao` and
   `verify_block_signature` reject `PQPubkey()`, **guaranteeing a missed slot**:
   * At **5%** unregistered non-core stake: **1.96%** of all blocks (**141.3 blocks/day**)
     are guaranteed missed slots, plus **51.2** dead Orbit seats/epoch.
   * At **10%** unregistered non-core stake: **3.92%** of all blocks (**282.6 blocks/day**)
     are guaranteed missed slots, plus **102.4** dead Orbit seats/epoch.

### Defect 6: Home Upload Burst vs. Gloas/Heze 3.0s Attestation Deadline & SSD Bloat

Heze inherits Gloas's tightened ePBS attestation deadline:
`ATTESTATION_DUE_BPS_GLOAS = 2500` (**3.00 seconds** into the 12-second slot).
Because `BeaconBlockBody` embeds raw 2,200-byte signatures directly, a proposer
fanning out a block across $D = 8$ GossipSub mesh peers over a **15 Mbps**
asymmetric residential upload link faces severe serialization delay:

* **Steady-state 8k attesters (`563.2 KB` sigs + `120 KB` base):** **2.91s**
  just to finish first-hop upload (**97% of the entire 3.00s budget**), leaving
  <90 ms for multi-hop global propagation and verification.
* **Steady-state 16k attesters (`1,126.4 KB` sigs):** **5.32s** first-hop upload
  (exceeds the 3.00s deadline on *every* home proposal).
* **Catch-up block (`1,024` sigs = `2.25 MB`, routinely triggered by Defect 5's
  missed slots!):** **10.12s** on 15 Mbps home upload vs. **0.152s** on a 1 Gbps
  datacenter link—causing systematic home-proposer block orphaning.
* **NVMe SSD growth:** Unpruned block signatures consume **1.48 TB/year** at
  8,192 attesters/epoch (**2.96 TB/year** at 16,384 attesters/epoch).

### Defect 7 *(New Spec Finding)*: 256.2× Anti-Orbit Proposer Inclusion Starvation

Inspecting `process_attestation` in the compiled Heze/PQ-Orbit state transition
revealed an acute incentive bug:

```python
proposer_reward_numerator += get_base_reward(state, index) * weight
```

While an Orbit attester's *own* epoch reward is scaled by `N_pool / N_orbit`
(`~218×`), **the block proposer's inclusion reward is unscaled** and proportional
only to raw `effective_balance`—even though every unaggregated `leanXMSS`
signature consumes the exact same **2,200 bytes** of the 1,024-signature block cap:

* Including one `8,192 ETH` Core signature pays the proposer **299,190 Gwei**.
* Including one `2,048 ETH` Core signature pays the proposer **74,797 Gwei**.
* Including one `32 ETH` solo Orbit signature pays the proposer **1,168 Gwei**
  (**256.2× less per byte** than an 8,192 ETH Core signature).

Whenever missed slots create a backlog exceeding `MAX_ATTESTATION_SIGNATURES_PER_BLOCK`
(1,024 signatures), a profit-maximizing builder/proposer sorting pending
attestations by `proposer_reward / byte` **evicts 100% of 32 ETH Orbit signatures
first (0.0% inclusion)**, inflicting `218×` scaled missed-duty losses on solo
stakers even when their nodes attested on time.
