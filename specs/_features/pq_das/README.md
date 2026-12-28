# PQ-DAS -- Consensus Specification Overview

*Note*: This document summarizes the executable **PQ-DAS (Post-Quantum
Distributed Attestation Sampling)** consensus specification on top of **Gloas**,
including its file layout, technical deltas, Beacon API validator-client
submission model, adversarial test suite, and audit fixes.

## Specification layout

| Document | Scope |
| --- | --- |
| [`beacon-chain.md`](./beacon-chain.md) | Core STF: dual BLS/`leanXMSS` + depth-32 VRF crypto, dynamic `S` secret VRF auditing, cumulative Casper FFG, 3-clause slashing, `(1 - p^4) / 2` PQ rewards, live EIP-8483 EL requests |
| [`fork.md`](./fork.md) | Single-fork `upgrade_to_pq_das` directly from Gloas (`PQ_DAS_FORK_VERSION = 0xda500000`, zero forced exits) |
| [`fork-choice.md`](./fork-choice.md) | `S`-scaled `PROPOSER_SCORE_BOOST`, multi-epoch FFG/FCR, gossip-only PTC margin defense, conservative sampled block abandonment, supernode FFG confirmation |
| [`fast-confirmation.md`](./fast-confirmation.md) | Unsampled 128-subnet supernode FCR (`SupernodeFastConfirmationStore`, `on_supernode_single_attestation`, `on_supernode_fast_confirmation`, $\sqrt{k}$ sampling margin, rolling slashing evidence) |
| [`p2p-interface.md`](./p2p-interface.md) | Static 128-subnet pool, slot-epoch gossip deduplication, dual-crypto global topic and Req/Resp verification |
| [`validator.md`](./validator.md) | Dual signing helpers, VRF tree construction, PQ-prioritized block packing, honest attester/PTC duties, Beacon API dual-signature submission |
| [`builder.md`](./builder.md) | Dual BLS/`leanXMSS` builder bid and execution payload envelope signing |
| [`presets/mainnet/pq_das.yaml`](../../../presets/mainnet/pq_das.yaml) / [`presets/minimal/pq_das.yaml`](../../../presets/minimal/pq_das.yaml) | Mainnet and minimal presets (paired with [`configs/mainnet.yaml`](../../../configs/mainnet.yaml), [`configs/minimal.yaml`](../../../configs/minimal.yaml), and [`pysetup/spec_builders/pq_das.py`](../../../pysetup/spec_builders/pq_das.py)) |

## Technical architecture (diff from Gloas)

### Execution layer registration (EIP-8483)

Deployed live at the PQ-DAS fork block following the EIP-8483 predeploy +
EIP-7685 execution request pattern ([`specs/heze/beacon-chain.md`](../../heze/beacon-chain.md)):

- **Validator PQ Registration (`0x05`, max 1,024 per payload, 0 ETH fee):**
  Calldata (2,392 bytes) carries `validator_pubkey (48 B) || xmss_pubkey (40 B) || vrf_root (40 B) || pop_signature (2,264 B)`.
  Verifies on-chain `leanXMSS` Proof of Possession over
  `Bytes40(keccak256(b"PQ_DAS_VAL_POP" || chain_id || msg.sender || validator_pubkey || vrf_root) || Bytes8())`
  and emits `ValidatorPQRegistrationRequest(source_address, validator_pubkey, pq_data: Bytes80)`.
- **Builder PQ Registration (`0x06`, max 1,024 per payload, 0 ETH fee):**
  Calldata (2,352 bytes) carries `builder_pubkey (48 B) || xmss_pubkey (40 B) || pop_signature (2,264 B)`.
  Verifies on-chain `leanXMSS` PoP over
  `Bytes40(keccak256(b"PQ_DAS_BLD_POP" || chain_id || msg.sender || builder_pubkey) || Bytes8())`
  and emits `BuilderPQRegistrationRequest(source_address, builder_pubkey, pq_data: Bytes40)`.
- **CL activation (`beacon-chain.md`):**
  `process_validator_pq_registration_request` and
  `process_builder_pq_registration_request` verify withdrawal-credential
  ownership, reject zero/duplicate PQ keys and re-registrations, and set
  `pq_activation_epoch = current_epoch + PQ_ACTIVATION_DELAY_EPOCHS`
  (`current_epoch + 2`). `add_builder_to_registry` clears stale PQ material
  when reusing an exited builder index; `apply_pending_deposit` rejects new
  `0x00` BLS-credential validators (EIP-8365) and accepts direct PQ-native
  deposits (`deposit.pubkey[:8] == XMSS_DEPOSIT_PREFIX`).

### Dual BLS / `leanXMSS` crypto and containers

- **Primitives (EIP-8530):** 160-bit single-tree stateful `leanXMSS`
  (`XMSSPubkey` = 40 bytes, `XMSSSignature` = 2,264 bytes, `2**32` leaves) and
  depth-32 SHAKE256 hash-based VRF (`VRFRoot` = 40 bytes, `VRFProof` = 1,320
  bytes).
- **Unified unaggregated types (no SSZ `Union`):**
  - `ConsensusSignature(ByteList)` (`LIMIT = 2264`): 96 bytes (BLS) before
    `pq_activation_epoch`, 2,264 bytes (`leanXMSS`) at or after it, or 0 bytes
    for self-built ePBS bids.
  - `ConsensusSignatures(ProgressiveList[ConsensusSignature])`: one
    unaggregated signature per set bit in ascending validator index order.
  - `RandaoReveal(ByteList)` (`LIMIT = 1320`): 96-byte BLS epoch reveal or
    1,320-byte SSZ-serialized `VRFProof`.
  - All 10 signed containers (`Attestation`, `IndexedAttestation`,
    `SingleAttestation`, `PayloadAttestationMessage`, `SignedBeaconBlock`,
    `SignedBeaconBlockHeader`, `SignedVoluntaryExit`,
    `SignedExecutionPayloadBid`, `SignedExecutionPayloadEnvelope`,
    `SignedProposerPreferences`) use `ConsensusSignature` or
    `ConsensusSignatures`.
- **State-dispatched verification:** `verify_validator_signature`,
  `verify_builder_signature`, and `verify_voluntary_exit_signature` enforce
  exact byte lengths per scheme (blocking BLS downgrade attacks). PQ-active
  voluntary exits sign under `PQ_DAS_FORK_VERSION`, while legacy BLS exits
  retain EIP-7044 `CAPELLA_FORK_VERSION` compatibility.
- **State and block layout:**
  - `BeaconBlockBody`: `ACTIVE_FIELDS = active_fields(width=13, gaps=(8, 11))`
    (removes `sync_aggregate` and `payload_attestations`).
  - `BeaconState`: `ACTIVE_FIELDS = active_fields(width=57, gaps=(22, 23))`
    (removes `current_sync_committee` and `next_sync_committee`, appends 11
    PQ-DAS audit and cumulative-FFG fields: `audited_slots`,
    `previous_round_target_votes`, `current_round_target_votes`,
    `current_ffg_round`, `previous_round_start_epoch`,
    `current_round_start_epoch`, `previous_round_target_root`,
    `current_round_target_root`, `previous_justified_round`,
    `current_justified_round`, `finalized_round`).
  - `CommitteeBits(BitVector)` has `LENGTH = MAX_COMMITTEES_PER_SLOT_PQ_DAS`
    (256); `RoundTargetVotes(ProgressiveBitList)` has `LIMIT = None`.

### Dynamic `S` auditing, cumulative FFG, and 3-clause slashing

- **Dynamic audit committees (`beacon-chain.md`):**
  `get_committee_count_per_slot` partitions active validators into
  `S = clamp(1, MAX_COMMITTEES_PER_SLOT_PQ_DAS, ceil(active_count / TARGET_AUDITED_ATTESTERS_PER_EPOCH))`
  committees per slot (`TARGET_AUDITED_ATTESTERS_PER_EPOCH = 8,192`, averaging
  ~256 validators per committee and shrinking automatically to `S = 1`).
- **Secret proposer audit (strict single-slot, no rollover):**
  `get_proposer_audit_seed` derives an ungrindable 32-byte seed from the
  verified `randao_reveal` (VRF slot secret `proof[0]` for PQ proposers; BLS
  reveal + slot for legacy BLS proposers) under `DOMAIN_PQ_DAS_AUDIT`.
  `record_audited_slots` records `compute_audited_committee_index` for
  `get_block_audited_slot_range(state, parent_slot)` (strictly `[state.slot - 1]`
  with `MAX_AUDITED_SLOTS_PER_BLOCK = 1` — no missed-slot rollover, keeping
  block size constant and removing multi-slot reorg bounties). Later blocks
  cannot include attestations for already-audited slots, preventing
  wait-until-revealed shirking.
- **3-clause `is_slashable_attestation_data`:**
  1. Same-epoch equivocation (`compute_epoch_at_slot(data_1.slot) == compute_epoch_at_slot(data_2.slot) and data_1 != data_2`),
  2. FFG double vote (`data_1.target.epoch == data_2.target.epoch` with differing `target.root` or `source`),
  3. FFG surround vote (`data_1.source.epoch < data_2.source.epoch and data_2.target.epoch < data_1.target.epoch`).
  Allows honest validators to vote for the same `(source, target)` across all
  epochs of a multi-epoch FFG round while keeping same-epoch equivocations and
  conflicting branches instantly slashable.
- **Cumulative FFG rounds and inactivity leak:**
  `process_justification_and_finalization` closes a round when cumulative
  audited `TIMELY_TARGET` votes reach `>= 2/3` of total active balance or
  when elapsed epochs reach `get_max_ffg_round_epochs` (`1` if `S == 1`, else
  `3 * S`). `is_in_inactivity_leak` counts FFG rounds against
  `MIN_ROUNDS_TO_INACTIVITY_PENALTY = 4`.
- **Rewards, `(1 - p^4) / 2` PQ incentive curve, and builder settlement:**
  `get_flag_index_deltas` and `process_attestation` scale audited rewards and
  penalties by `entry.committee_count` (`S`), boosting PQ attester and proposer
  rewards by `bonus(p) = (1 - p^4) / 2` (`get_pq_reward_bonus_bps`,
  `PQ_BONUS_SCALE = 10,000`, peaking extra issuance at `p = 5^(-1/4) ~ 66.87%`)
  while leaving penalties unboosted and slashed validators at 1x per epoch.
  `process_builder_pending_payments` uses Gloas's per-slot quorum for unsettled
  pre-fork payments (`previous_epoch < PQ_DAS_FORK_EPOCH`) and 60% of the
  audited committee balance post-fork.

### Fork choice, P2P, and Beacon API notes

- **Fork choice (`fork-choice.md`):**
  - `calculate_committee_fraction` scales `PROPOSER_SCORE_BOOST` and reorg
    thresholds to one audited committee's unslashed balance.
  - `on_attestation` resolves committees and keys at
    `compute_epoch_at_slot(data.slot)`; `on_attester_slashing` verifies against
    `get_head_state(store)`; `get_checkpoint_state` populates missing round
    checkpoint states; `is_head_weak` normalizes equivocator stake by `S` and
    bounds-checks newly deposited mid-round validators; `get_current_target` /
    `get_current_target_score` track `state.current_round_start_epoch`.
  - Gossip-only 32-member PTC with `has_payload_vote_margin`, conservative
    high-margin sampled block abandonment
    (`should_abandon_block_from_sampled_subnets`: `>= 80%` observed, `>= 70%`
    against), and supernode FFG confirmation (`is_supernode_ffg_confirmed`).
- **Fast confirmation (`fast-confirmation.md`):**
  `SupernodeFastConfirmationStore` ingests unsampled `SingleAttestation`
  broadcasts across all 128 subnets via `on_supernode_single_attestation`
  without mutating canonical `store.latest_messages`, immediately constructs
  on-chain `AttesterSlashing` proofs on any 3-clause violation, tracks
  1-epoch `>= 2/3` off-chain FFG justification (`supernode_justified_checkpoint`),
  and runs `on_supernode_fast_confirmation` continuously across multi-epoch
  on-chain FFG rounds using full-slot proposer boost plus a `sqrt(num_slots)`
  finite-sample concentration margin (`0` when `S == 1`).
- **Networking (`p2p-interface.md`):**
  Static pool of `PQ_DAS_SUBNET_COUNT = 128` attestation subnets
  (`SUBNETS_PER_NODE_PQ_DAS = 4`, `LEAN_NODE_DECOY_SUBNETS = 2`), removal of
  `beacon_aggregate_and_proof` and sync-committee topics, and
  `validate_beacon_attestation_gossip` deduplication by
  `(compute_epoch_at_slot(data.slot), attester_index)`.
- **Beacon API VC-to-BN dual-signature submission (`validator.md`):**
  To keep validator clients stateless with respect to on-chain
  `pq_activation_epoch` and immune to reorgs across the `epoch + 2` activation
  boundary, a PQ-capable VC submits **both** a BLS and a `leanXMSS` signature
  for the same `AttestationData` to the beacon node, and the CL selects the
  single consensus-active signature from `BeaconState` for P2P broadcast. See
  [Ethereum Beacon APIs in `validator.md`](./validator.md#ethereum-beacon-apis).

## Building and running tests

```bash
make build
pytest tests/core/pyspec/eth_consensus_specs/test/pq_das/ -v
```

### Adversarial and red-team test suite (63 tests)

All tests live under
[`tests/core/pyspec/eth_consensus_specs/test/pq_das/`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/)
and exercise real BLS12-381, real 160-bit `leanXMSS` (`py-lean-pq`), and
per-validator distinct depth-32 SHAKE256 VRF trees (63/63 passing alongside
Gloas non-regression tests and full `minimal` + `mainnet` pyspec builds):

| Test module | Tests | Coverage |
| --- | ---: | --- |
| [`test_fork_upgrade.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_fork_upgrade.py) | 6 | Gloas-to-PQ-DAS upgrade invariants, zero forced exits, `proposer_lookahead` preservation, PTC truncation |
| [`test_pq_registration_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_pq_registration_adversarial.py) | 6 | EIP-8483 `0x05`/`0x06` registration attacks, key collisions, `epoch + 2` boundary, direct PQ deposits, `0x00` rejection |
| [`test_dual_crypto_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_dual_crypto_adversarial.py) | 7 | BLS downgrade prevention, mixed BLS+XMSS attestations, VRF proof forgery, voluntary exit domain separation |
| [`test_audit_anti_shirking_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_audit_anti_shirking_adversarial.py) | 7 | Strict `inclusion_delay == 1` anti-shirking, wrong-committee rejection, single-slot cap (no missed-slot rollover), signature caps |
| [`test_ffg_and_slashing_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_ffg_and_slashing_adversarial.py) | 7 | 3-clause slashing (honest multi-epoch vs. equivocation/double/surround), cross-transition BLS+XMSS slashing, cumulative FFG and inactivity leak |
| [`test_rewards_curve_b_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_rewards_curve_b_adversarial.py) | 4 | `(1 - p^4) / 2` PQ curve anchor points, >66% issuance peak, and overflow safety, `S`-scaled attester/proposer rewards vs. unboosted penalties, slashed 1x rule |
| [`test_fork_choice_and_gossip_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_fork_choice_and_gossip_adversarial.py) | 7 | `S`-scaled proposer boost, gossip-only PTC margin, sampled block abandonment thresholds, supernode 2/3 confirmation, gossip validation |
| [`test_fast_confirmation_adversarial.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_fast_confirmation_adversarial.py) | 7 | Unsampled 128-subnet 12s FCR, zero lean-store mutation, continuous multi-epoch round confirmation, 3-clause slashing evidence generation, sampling margin, synchrony-loss revert |
| [`test_red_team_spec_gaps.py`](../../../tests/core/pyspec/eth_consensus_specs/test/pq_das/test_red_team_spec_gaps.py) | 12 | Regression proofs for discovered protocol bugs plus empty-epoch resilience, reused builder slot clearing, backfilled envelopes, randomized chaos chain |

### Protocol bugs and spec gaps caught during adversarial auditing

1. **Pre-fork Gloas builder payment drop:** Added a `previous_epoch < PQ_DAS_FORK_EPOCH` branch in `process_builder_pending_payments` using Gloas's per-slot quorum so unsettled pre-fork payments are not dropped when `audited == False`.
2. **Quantum-forged BLS voluntary exits against PQ validators:** Enforced `leanXMSS` under `PQ_DAS_FORK_VERSION` in `verify_voluntary_exit_signature` once PQ-active while preserving `CAPELLA_FORK_VERSION` for legacy BLS validators.
3. **Multi-epoch FFG gossip silencing:** Changed `validate_beacon_attestation_gossip` deduplication from `target.epoch` to `(compute_epoch_at_slot(data.slot), attester_index)`.
4. **Multi-epoch `on_attestation` committee and key lookup:** Updated `on_attestation` to resolve committees and dual BLS/PQ keys at `compute_epoch_at_slot(data.slot)`.
5. **Mid-round `on_attester_slashing` PQ key lookup:** Verified slashings against `get_head_state(store)` so newly PQ-activated equivocators remain slashable mid-round.
6. **`get_checkpoint_state` `KeyError` across FFG rounds:** Populated missing round checkpoint states via `store_target_checkpoint_state`.
7. **`is_head_weak` `S`-times equivocator inflation and `IndexError`:** Normalized equivocating stake by `committees_per_slot` (`S`) and bounds-checked newly deposited mid-round validators absent from `justified_state`.
8. **FCR round target mismatch:** Updated `get_current_target` and `get_current_target_score` to track `state.current_round_start_epoch`.
9. **Missing Gloas `execution_payload_availability` reset in `process_slot`:** Restored `state.execution_payload_availability[(state.slot + 1) % SLOTS_PER_HISTORICAL_ROOT] = Boolean(False)` prior to capturing `current_round_target_root`.
10. **`BeaconState` `ACTIVE_FIELDS` width off-by-one:** Corrected `width=56` to `width=57` for the 11 appended PQ-DAS fields.
11. **Out-of-range `ValidatorIndex` bounds checks:** Added explicit bounds checks in `is_valid_indexed_attestation` and `compute_block_attestations`.
12. **Stale pre-outage re-confirmation after FCR synchrony loss:** Gated `find_supernode_latest_confirmed_descendant` in `get_supernode_latest_confirmed` on `get_block_epoch(store, confirmed_root) + 1 >= current_epoch` (with safe full-epoch reconfirmation restart for multi-epoch round recovery) so a broken-synchrony revert to `finalized_checkpoint` never immediately re-confirms stale pre-outage blocks.
