# PQ-DAS -- The Beacon Chain

*Note*: This document specifies **PQ-DAS (Post-Quantum Distributed Attestation
Sampling)** directly on top of **Gloas**.

## Introduction

PQ-DAS transitions Ethereum's Beacon Chain to post-quantum security
(`leanXMSS` + hash-based VRF) in a single hard fork on top of Gloas, applying
PeerDAS-style subnet sampling to unaggregated post-quantum attestations:

- Live EIP-8483 execution-layer PQ key registration (`0x05` validators, `0x06`
  builders) with per-validator and per-builder PQ activation after
  `PQ_ACTIVATION_DELAY_EPOCHS` (= 2 epochs).
- Immediate end of BLS attestation aggregation (`beacon_aggregate_and_proof`
  removed; BLS and `leanXMSS` share identical unaggregated containers).
- Dynamic audit committees (`S` committees per slot, targeting
  `TARGET_AUDITED_ATTESTERS_PER_EPOCH = 8,192` audited attesters/epoch) with
  secret ungrindable proposer VRF audit selection and strict
  `inclusion_delay == 1` rollover (max `MAX_AUDITED_SLOTS_PER_BLOCK = 3`).
- Cumulative on-chain Casper FFG rounds over 100% of active stake with a
  3-clause `is_slashable_attestation_data` predicate and `3 * S` timeout.
- Curve B stake-weighted PQ onboarding incentive (`+100%` -> `+29.6%` at 66% ->
  `+10.7%` at 80% -> `0%` at 100%) for both PQ attesters and block proposers.
- Sync committees (EIP-8390) and in-block `payload_attestations` removed;
  `voluntary_exits` and `bls_to_execution_changes` preserved (zero forced exits).

## Types

### New `XMSSPubkey`

```python
class XMSSPubkey(Bytes40):
    """
    A leanXMSS public key: public parameter followed by Merkle root.
    """
```

### New `XMSSSignature`

```python
class XMSSSignature(ByteVector):
    """
    A 2,264-byte leanXMSS signature.
    """

    LENGTH = XMSS_SIGNATURE_SIZE
```

### New `VRFRoot`

```python
class VRFRoot(Bytes40):
    """
    The 40-byte root of a validator's depth-32 SHAKE256 VRF tree.
    """
```

### New `VRFProof`

```python
class VRFProof(Vector[Bytes40]):
    """
    A slot secret (40 bytes) followed by its 32-node Merkle authentication branch.
    """

    LENGTH = VRF_TREE_DEPTH + 1
```

### New `ConsensusSignature`

```python
class ConsensusSignature(ByteList):
    """
    A single unaggregated consensus signature: 96 bytes (BLS) before
    ``pq_activation_epoch``, 2,264 bytes (leanXMSS) at or after it, or 0 bytes
    for self-built ePBS bids.
    """

    LIMIT = XMSS_SIGNATURE_SIZE
```

### New `ConsensusSignatures`

```python
class ConsensusSignatures(ProgressiveList[ConsensusSignature]):
    """
    Individual unaggregated signatures of an attestation, in ascending validator
    index order.
    """

    LIMIT = MAX_VALIDATORS_PER_COMMITTEE * MAX_COMMITTEES_PER_SLOT_PQ_DAS
```

### New `RandaoReveal`

```python
class RandaoReveal(ByteList):
    """
    Proposer RANDAO reveal: 96 bytes (BLS signature) before
    ``pq_activation_epoch``, or 1,320 bytes (SSZ-encoded ``VRFProof``) at or
    after it.
    """

    LIMIT = VRF_PROOF_SIZE
```

### Modified `CommitteeBits`

```python
class CommitteeBits(BitVector):
    """
    Committee participation bits supporting up to
    ``MAX_COMMITTEES_PER_SLOT_PQ_DAS`` audit committees per slot.
    """

    LENGTH = MAX_COMMITTEES_PER_SLOT_PQ_DAS
```

### Modified `AggregationBits`

```python
class AggregationBits(ProgressiveBitList):
    """
    The participation bits of the audited committee in an attestation.
    """

    LIMIT = MAX_VALIDATORS_PER_COMMITTEE * MAX_COMMITTEES_PER_SLOT_PQ_DAS
```

### Modified `AttestingIndices`

```python
class AttestingIndices(ProgressiveList[ValidatorIndex]):
    """
    The indices of the validators participating in an attestation.
    """

    LIMIT = MAX_VALIDATORS_PER_COMMITTEE * MAX_COMMITTEES_PER_SLOT_PQ_DAS
```

### Modified `Attestations`

```python
class Attestations(ProgressiveList[Attestation]):
    """
    The attestations included in a beacon block.
    """

    LIMIT = MAX_ATTESTATIONS_PQ_DAS
```

### Modified `AttesterSlashings`

```python
class AttesterSlashings(ProgressiveList[AttesterSlashing]):
    """
    The attester slashings included in a beacon block.
    """

    LIMIT = MAX_ATTESTER_SLASHINGS_PQ_DAS
```

### Modified `PayloadTimelinessCommittee`

```python
class PayloadTimelinessCommittee(Vector[ValidatorIndex]):
    """
    The payload timeliness committee of a slot.
    """

    LENGTH = PTC_SIZE_PQ_DAS
```

### New `AuditedSlots`

```python
class AuditedSlots(Vector[AuditedSlot]):
    """
    Two-epoch rolling buffer of secret-audited slots: ``[:SLOTS_PER_EPOCH]``
    for ``previous_epoch`` and ``[SLOTS_PER_EPOCH:]`` for ``current_epoch``.
    """

    LENGTH = 2 * SLOTS_PER_EPOCH
```

### New `RoundTargetVotes`

```python
class RoundTargetVotes(ProgressiveBitList):
    """
    Bitlist recording distinct active validators that cast an audited
    ``TIMELY_TARGET`` vote during an FFG round.
    """

    LIMIT = None
```

### New `ValidatorPQRegistrationRequests`

```python
class ValidatorPQRegistrationRequests(ProgressiveList[ValidatorPQRegistrationRequest]):
    """
    The validator PQ registration requests pertaining to a single execution payload.
    """

    LIMIT = MAX_VALIDATOR_PQ_REGISTRATION_REQUESTS_PER_PAYLOAD
```

### New `BuilderPQRegistrationRequests`

```python
class BuilderPQRegistrationRequests(ProgressiveList[BuilderPQRegistrationRequest]):
    """
    The builder PQ registration requests pertaining to a single execution payload.
    """

    LIMIT = MAX_BUILDER_PQ_REGISTRATION_REQUESTS_PER_PAYLOAD
```

## Constants

### Crypto

| Name                  | Value          |
| --------------------- | -------------- |
| `BLS_SIGNATURE_SIZE`  | `Uint64(96)`   |
| `XMSS_SIGNATURE_SIZE` | `Uint64(2264)` |
| `VRF_TREE_DEPTH`      | `Uint64(32)`   |
| `VRF_PROOF_SIZE`      | `Uint64(1320)` |
| `VRF_LEAF_DOMAIN`     | `b"VRF_LEAF"`  |

### Deposits

| Name                  | Value      |
| --------------------- | ---------- |
| `XMSS_DEPOSIT_PREFIX` | `Bytes8()` |

### Domains

| Name                  | Value                      |
| --------------------- | -------------------------- |
| `DOMAIN_PQ_DAS_AUDIT` | `DomainType("0x14000000")` |

### Execution-layer triggered requests

| Name                                     | Value            |
| ---------------------------------------- | ---------------- |
| `VALIDATOR_PQ_REGISTRATION_REQUEST_TYPE` | `Bytes1("0x05")` |
| `BUILDER_PQ_REGISTRATION_REQUEST_TYPE`   | `Bytes1("0x06")` |

### Incentivization weights

| Name                          | Value                                                                              |
| ----------------------------- | ---------------------------------------------------------------------------------- |
| `TIMELY_SOURCE_WEIGHT_PQ_DAS` | `Uint64(15)`                                                                       |
| `TIMELY_HEAD_WEIGHT_PQ_DAS`   | `Uint64(15)`                                                                       |
| `PARTICIPATION_FLAG_WEIGHTS_PQ_DAS` | `[TIMELY_SOURCE_WEIGHT_PQ_DAS, TIMELY_TARGET_WEIGHT, TIMELY_HEAD_WEIGHT_PQ_DAS]` |
| `PQ_BONUS_SCALE`              | `Uint64(10000)`                                                                    |
| `PQ_BONUS_NUMERATOR_COEFF`    | `Uint64(12)`                                                                       |
| `PQ_BONUS_DENOMINATOR_COEFF`  | `Uint64(5)`                                                                        |

## Presets

### Misc

| Name                                | Value                     |
| ----------------------------------- | ------------------------- |
| `PTC_SIZE_PQ_DAS`                   | `Uint64(2**5)` (= 32)     |
| `TARGET_AUDITED_ATTESTERS_PER_EPOCH`| `Uint64(2**13)` (= 8,192) |
| `MAX_COMMITTEES_PER_SLOT_PQ_DAS`    | `Uint64(2**8)` (= 256)    |
| `MAX_AUDITED_SLOTS_PER_BLOCK`       | `Uint64(3)`               |
| `FFG_ROUND_TIMEOUT_MULTIPLIER`      | `Uint64(3)`               |
| `MIN_ROUNDS_TO_INACTIVITY_PENALTY`  | `Uint64(4)`               |

### Max operations per block

| Name                                         | Value                     |
| -------------------------------------------- | ------------------------- |
| `MAX_ATTESTATIONS_PQ_DAS`                    | `Uint64(2**4)` (= 16)     |
| `MAX_ATTESTATION_SIGNATURES_PER_BLOCK`       | `Uint64(2**10)` (= 1,024) |
| `MAX_ATTESTER_SLASHING_SIGNATURES_PER_BLOCK` | `Uint64(2**7)` (= 128)    |
| `MAX_ATTESTER_SLASHINGS_PQ_DAS`              | `Uint64(2**6)` (= 64)     |

### Execution

| Name                                                 | Value                     |
| ---------------------------------------------------- | ------------------------- |
| `MAX_VALIDATOR_PQ_REGISTRATION_REQUESTS_PER_PAYLOAD` | `Uint64(2**10)` (= 1,024) |
| `MAX_BUILDER_PQ_REGISTRATION_REQUESTS_PER_PAYLOAD`   | `Uint64(2**10)` (= 1,024) |

## Configs

### Time parameters

| Name                         | Value       |
| ---------------------------- | ----------- |
| `PQ_ACTIVATION_DELAY_EPOCHS` | `Uint64(2)` |

## Containers

### New containers

#### `AuditedSlot`

```python
class AuditedSlot(Container):
    slot: Slot
    committee_index: CommitteeIndex
    committee_count: Uint64
    audited: Boolean
```

#### `ValidatorPQRegistrationRequest`

```python
class ValidatorPQRegistrationRequest(Container):
    source_address: ExecutionAddress
    validator_pubkey: BLSPubkey
    pq_data: Bytes80
```

#### `BuilderPQRegistrationRequest`

```python
class BuilderPQRegistrationRequest(Container):
    source_address: ExecutionAddress
    builder_pubkey: BLSPubkey
    pq_data: Bytes40
```

### Modified containers

#### `Validator`

```python
class Validator(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=11)

    pubkey: BLSPubkey
    withdrawal_credentials: Bytes32
    effective_balance: Gwei
    slashed: Boolean
    activation_eligibility_epoch: Epoch
    activation_epoch: Epoch
    exit_epoch: Epoch
    withdrawable_epoch: Epoch
    pq_pubkey: XMSSPubkey
    vrf_root: VRFRoot
    pq_activation_epoch: Epoch
```

#### `Builder`

```python
class Builder(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=8)

    pubkey: BLSPubkey
    version: Uint8
    execution_address: ExecutionAddress
    balance: Gwei
    deposit_epoch: Epoch
    withdrawable_epoch: Epoch
    pq_pubkey: XMSSPubkey
    pq_activation_epoch: Epoch
```

#### `Attestation`

```python
class Attestation(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=4)

    aggregation_bits: AggregationBits
    data: AttestationData
    signature: ConsensusSignatures
    committee_bits: CommitteeBits
```

#### `IndexedAttestation`

```python
class IndexedAttestation(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=3)

    attesting_indices: AttestingIndices
    data: AttestationData
    signature: ConsensusSignatures
```

#### `SingleAttestation`

```python
class SingleAttestation(Container):
    committee_index: CommitteeIndex
    attester_index: ValidatorIndex
    data: AttestationData
    signature: ConsensusSignature
```

#### `PayloadAttestationMessage`

```python
class PayloadAttestationMessage(Container):
    validator_index: ValidatorIndex
    data: PayloadAttestationData
    signature: ConsensusSignature
```

#### `SignedBeaconBlock`

```python
class SignedBeaconBlock(Container):
    message: BeaconBlock
    signature: ConsensusSignature
```

#### `SignedBeaconBlockHeader`

```python
class SignedBeaconBlockHeader(Container):
    message: BeaconBlockHeader
    signature: ConsensusSignature
```

#### `SignedVoluntaryExit`

```python
class SignedVoluntaryExit(Container):
    message: VoluntaryExit
    signature: ConsensusSignature
```

#### `SignedExecutionPayloadBid`

```python
class SignedExecutionPayloadBid(Container):
    message: ExecutionPayloadBid
    signature: ConsensusSignature
```

#### `SignedExecutionPayloadEnvelope`

```python
class SignedExecutionPayloadEnvelope(Container):
    message: ExecutionPayloadEnvelope
    signature: ConsensusSignature
```

#### `ExecutionRequests`

```python
class ExecutionRequests(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=7)

    deposits: DepositRequests
    withdrawals: WithdrawalRequests
    consolidations: ConsolidationRequests
    builder_deposits: BuilderDepositRequests
    builder_exits: BuilderExitRequests
    validator_pq_registrations: ValidatorPQRegistrationRequests
    builder_pq_registrations: BuilderPQRegistrationRequests
```

#### `BeaconBlockBody`

```python
class BeaconBlockBody(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=13, gaps=(8, 11))

    randao_reveal: RandaoReveal
    eth1_data: Eth1Data
    graffiti: Bytes32
    proposer_slashings: ProposerSlashings
    attester_slashings: AttesterSlashings
    attestations: Attestations
    deposits: Deposits
    voluntary_exits: VoluntaryExits
    bls_to_execution_changes: BLSToExecutionChanges
    signed_execution_payload_bid: SignedExecutionPayloadBid
    parent_execution_requests: ExecutionRequests
```

#### `BeaconState`

```python
class BeaconState(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=57, gaps=(22, 23))

    genesis_time: Uint64
    genesis_validators_root: Root
    slot: Slot
    fork: Fork
    latest_block_header: BeaconBlockHeader
    block_roots: BlockRoots
    state_roots: StateRoots
    historical_roots: HistoricalRoots
    eth1_data: Eth1Data
    eth1_data_votes: Eth1DataVotes
    eth1_deposit_index: Uint64
    validators: Validators
    balances: Balances
    randao_mixes: RandaoMixes
    slashings: Slashings
    previous_epoch_participation: EpochParticipation
    current_epoch_participation: EpochParticipation
    justification_bits: JustificationBits
    previous_justified_checkpoint: Checkpoint
    current_justified_checkpoint: Checkpoint
    finalized_checkpoint: Checkpoint
    inactivity_scores: InactivityScores
    latest_block_hash: Hash32
    next_withdrawal_index: WithdrawalIndex
    next_withdrawal_validator_index: ValidatorIndex
    historical_summaries: HistoricalSummaries
    deposit_requests_start_index: Uint64
    deposit_balance_to_consume: Gwei
    exit_balance_to_consume: Gwei
    earliest_exit_epoch: Epoch
    consolidation_balance_to_consume: Gwei
    earliest_consolidation_epoch: Epoch
    pending_deposits: PendingDeposits
    pending_partial_withdrawals: PendingPartialWithdrawals
    pending_consolidations: PendingConsolidations
    proposer_lookahead: ProposerLookahead
    builders: Builders
    next_withdrawal_builder_index: BuilderIndex
    execution_payload_availability: ExecutionPayloadAvailability
    builder_pending_payments: BuilderPendingPayments
    builder_pending_withdrawals: BuilderPendingWithdrawals
    latest_execution_payload_bid: ExecutionPayloadBid
    payload_expected_withdrawals: Withdrawals
    ptc_window: PayloadTimelinessCommitteeWindow
    audited_slots: AuditedSlots
    previous_round_target_votes: RoundTargetVotes
    current_round_target_votes: RoundTargetVotes
    current_ffg_round: Uint64
    previous_round_start_epoch: Epoch
    current_round_start_epoch: Epoch
    previous_round_target_root: Root
    current_round_target_root: Root
    previous_justified_round: Uint64
    current_justified_round: Uint64
    finalized_round: Uint64
```

## Helpers

### Crypto

#### New `shake256`

```python
def shake256(data: bytes) -> Bytes40:
    """
    Return the first 40 bytes of the SHAKE256 output of ``data``.
    """
    return Bytes40(shake256_hash(data).digest(40))
```

#### New `xmss_sign`

```python
def xmss_sign(privkey: Bytes32, leaf_index: Uint64, message: Bytes40) -> XMSSSignature:
    """
    Return the leanXMSS signature of ``message`` at ``leaf_index``.
    """
    return XMSSSignature(xmss.Sign(privkey, leaf_index, message))
```

#### New `xmss_verify`

```python
def xmss_verify(pubkey: XMSSPubkey, message: Bytes40, signature: XMSSSignature) -> bool:
    """
    Return ``True`` only if ``signature`` is a valid leanXMSS signature of
    ``message`` by ``pubkey``.
    """
    return xmss.Verify(pubkey, message, signature)
```

#### New `compute_xmss_signing_root`

```python
def compute_xmss_signing_root(ssz_object: SSZObject, domain: Domain) -> Bytes40:
    """
    Return the 40-byte leanXMSS signing root (32-byte SSZ signing root padded
    with 8 zero bytes).
    """
    return Bytes40(compute_signing_root(ssz_object, domain) + Bytes8())
```

#### New `compute_vrf_leaf`

```python
def compute_vrf_leaf(secret: Bytes40, index: Uint64) -> Bytes40:
    """
    Return the leaf at ``index`` of a VRF tree, which commits to ``secret``.
    """
    return shake256(VRF_LEAF_DOMAIN + secret + uint_to_bytes(index))
```

### Predicates

#### New `is_pq_validator`

```python
def is_pq_validator(validator: Validator, epoch: Epoch) -> bool:
    """
    Check if ``validator`` operates in post-quantum mode at ``epoch``.
    """
    return validator.pq_activation_epoch <= epoch
```

#### New `is_pq_builder`

```python
def is_pq_builder(builder: Builder, epoch: Epoch) -> bool:
    """
    Check if ``builder`` operates in post-quantum mode at ``epoch``.
    """
    return builder.pq_activation_epoch <= epoch
```

#### New `is_valid_vrf_proof`

```python
def is_valid_vrf_proof(
    state: BeaconState,
    validator_index: ValidatorIndex,
    slot: Slot,
    proof: VRFProof,
) -> bool:
    """
    Check that ``proof`` reveals the secret committed to by the leaf at index
    ``slot`` under ``state.validators[validator_index].vrf_root``.
    """
    value = compute_vrf_leaf(proof[0], Uint64(slot))
    for height in range(VRF_TREE_DEPTH):
        if slot // (2**height) % 2:
            value = shake256(proof[height + 1] + value)
        else:
            value = shake256(value + proof[height + 1])
    return value == state.validators[validator_index].vrf_root
```

#### New `verify_validator_signature`

```python
def verify_validator_signature(
    state: BeaconState,
    validator_index: ValidatorIndex,
    epoch: Epoch,
    ssz_object: SSZObject,
    domain_type: DomainType,
    signature: ConsensusSignature,
) -> bool:
    """
    Verify ``signature`` for ``validator_index`` at ``epoch`` using leanXMSS
    if PQ-active, or BLS otherwise. Strictly enforces the expected byte length.
    """
    validator = state.validators[validator_index]
    domain = get_domain(state, domain_type, epoch)
    if is_pq_validator(validator, epoch):
        if len(signature) != XMSS_SIGNATURE_SIZE:
            return False
        return xmss_verify(
            validator.pq_pubkey,
            compute_xmss_signing_root(ssz_object, domain),
            XMSSSignature(bytes(signature)),
        )
    if len(signature) != BLS_SIGNATURE_SIZE:
        return False
    return bls.Verify(
        validator.pubkey,
        compute_signing_root(ssz_object, domain),
        BLSSignature(bytes(signature)),
    )
```

#### New `verify_builder_signature`

```python
def verify_builder_signature(
    state: BeaconState,
    builder_index: BuilderIndex,
    epoch: Epoch,
    ssz_object: SSZObject,
    domain_type: DomainType,
    signature: ConsensusSignature,
) -> bool:
    """
    Verify ``signature`` for ``builder_index`` at ``epoch`` using leanXMSS if
    PQ-active, or BLS otherwise. Strictly enforces the expected byte length.
    """
    builder = state.builders[builder_index]
    domain = get_domain(state, domain_type, epoch)
    if is_pq_builder(builder, epoch):
        if len(signature) != XMSS_SIGNATURE_SIZE:
            return False
        return xmss_verify(
            builder.pq_pubkey,
            compute_xmss_signing_root(ssz_object, domain),
            XMSSSignature(bytes(signature)),
        )
    if len(signature) != BLS_SIGNATURE_SIZE:
        return False
    return bls.Verify(
        builder.pubkey,
        compute_signing_root(ssz_object, domain),
        BLSSignature(bytes(signature)),
    )
```

#### New `verify_voluntary_exit_signature`

```python
def verify_voluntary_exit_signature(
    state: BeaconState,
    signed_voluntary_exit: SignedVoluntaryExit,
) -> bool:
    """
    Verify a voluntary exit signature. PQ-active validators sign with leanXMSS
    under ``PQ_DAS_FORK_VERSION`` (preventing forged BLS exits); legacy BLS
    validators preserve EIP-7044 ``CAPELLA_FORK_VERSION`` compatibility.
    """
    voluntary_exit = signed_voluntary_exit.message
    validator = state.validators[voluntary_exit.validator_index]
    signature = signed_voluntary_exit.signature
    if is_pq_validator(validator, get_current_epoch(state)):
        if len(signature) != XMSS_SIGNATURE_SIZE:
            return False
        domain = compute_domain(
            DOMAIN_VOLUNTARY_EXIT, PQ_DAS_FORK_VERSION, state.genesis_validators_root
        )
        return xmss_verify(
            validator.pq_pubkey,
            compute_xmss_signing_root(voluntary_exit, domain),
            XMSSSignature(bytes(signature)),
        )
    if len(signature) != BLS_SIGNATURE_SIZE:
        return False
    domain = compute_domain(
        DOMAIN_VOLUNTARY_EXIT, CAPELLA_FORK_VERSION, state.genesis_validators_root
    )
    return bls.Verify(
        validator.pubkey,
        compute_signing_root(voluntary_exit, domain),
        BLSSignature(bytes(signature)),
    )
```

#### Modified `is_slashable_attestation_data`

```python
def is_slashable_attestation_data(
    data_1: AttestationData, data_2: AttestationData
) -> bool:
    """
    Check if ``data_1`` and ``data_2`` are slashable under 3-clause PQ-DAS rules:
      1. Same-epoch equivocation (distinct attestations in the same epoch)
      2. FFG double vote (same target.epoch with conflicting target.root or source)
      3. FFG surround vote (strictly nested source..target spans)
    Allows honest validators to re-vote for the same (source, target) across
    multiple epochs of a multi-epoch FFG round.
    """
    same_epoch_equivocation = (
        compute_epoch_at_slot(data_1.slot) == compute_epoch_at_slot(data_2.slot)
        and data_1 != data_2
    )
    ffg_double_vote = (
        data_1.target.epoch == data_2.target.epoch
        and (data_1.target.root != data_2.target.root or data_1.source != data_2.source)
    )
    ffg_surround_vote = (
        data_1.source.epoch < data_2.source.epoch
        and data_2.target.epoch < data_1.target.epoch
    )
    return same_epoch_equivocation or ffg_double_vote or ffg_surround_vote
```

#### Modified `is_valid_indexed_attestation`

```python
def is_valid_indexed_attestation(
    state: BeaconState,
    indexed_attestation: IndexedAttestation,
) -> bool:
    """
    Verify sorted unique indices, 1:1 unaggregated signatures, and per-validator
    BLS or leanXMSS verification dispatched at the attestation's slot epoch.
    """
    indices = indexed_attestation.attesting_indices
    if len(indices) == 0 or list(indices) != sorted(set(indices)):
        return False
    if any(index >= len(state.validators) for index in indices):
        return False
    if len(indexed_attestation.signature) != len(indices):
        return False
    att_epoch = compute_epoch_at_slot(indexed_attestation.data.slot)
    for index, signature in zip(indices, indexed_attestation.signature, strict=True):
        if not verify_validator_signature(
            state,
            index,
            att_epoch,
            indexed_attestation.data,
            DOMAIN_BEACON_ATTESTER,
            signature,
        ):
            return False
    return True
```

#### New `is_attestation_payload_status_matching`

```python
def is_attestation_payload_status_matching(
    state: BeaconState,
    data: AttestationData,
    parent_slot: Slot,
) -> bool:
    """
    Check if ``data.index`` is consistent with payload availability at ``parent_slot``.
    Same-slot attestations MUST assert ``data.index == 0``.
    """
    if is_attestation_same_slot(state, data):
        assert data.index == 0
        return True
    slot_index = parent_slot % SLOTS_PER_HISTORICAL_ROOT
    payload_index = state.execution_payload_availability[slot_index]
    return Uint64(data.index) == Uint64(payload_index)
```

### Misc

#### Modified `compute_ptc`

```python
def compute_ptc(state: BeaconState, slot: Slot) -> PayloadTimelinessCommittee:
    """
    Get the payload timeliness committee, with possible duplicates, for ``slot``.
    """
    epoch = compute_epoch_at_slot(slot)
    seed = sha256(get_seed(state, epoch, DOMAIN_PTC_ATTESTER) + uint_to_bytes(slot))
    indices: list[ValidatorIndex] = []
    committees_per_slot = get_committee_count_per_slot(state, epoch)
    for i in range(committees_per_slot):
        committee = get_beacon_committee(state, slot, CommitteeIndex(i))
        indices.extend(committee)
    return PayloadTimelinessCommittee(
        data=compute_balance_weighted_selection(
            state,
            indices,
            seed,
            size=PTC_SIZE_PQ_DAS,
            shuffle_indices=False,
        )
    )
```

#### New `get_proposer_audit_seed`

```python
def get_proposer_audit_seed(state: BeaconState, body: BeaconBlockBody) -> Bytes32:
    """
    Return the deterministic, ungrindable 32-byte audit seed derived from the
    current block proposer's verified RANDAO reveal (VRF slot secret for PQ
    proposers; BLS reveal + slot for legacy BLS proposers).
    """
    proposer = state.validators[get_beacon_proposer_index(state)]
    if is_pq_validator(proposer, get_current_epoch(state)):
        proof = ssz_deserialize(VRFProof, bytes(body.randao_reveal))
        return sha256(DOMAIN_PQ_DAS_AUDIT + proof[0])
    return sha256(DOMAIN_PQ_DAS_AUDIT + bytes(body.randao_reveal) + uint_to_bytes(state.slot))
```

#### New `compute_audited_committee_index`

```python
def compute_audited_committee_index(
    audit_seed: Bytes32,
    audited_slot: Slot,
    committee_count: Uint64,
) -> CommitteeIndex:
    """
    Return the single secret-audited committee index for ``audited_slot``.
    """
    digest = sha256(audit_seed + uint_to_bytes(audited_slot))
    return CommitteeIndex(bytes_to_uint64(digest[:8]) % committee_count)
```

#### New `get_block_audited_slot_range`

```python
def get_block_audited_slot_range(state: BeaconState, parent_slot: Slot) -> Sequence[Slot]:
    """
    Return the prior un-audited slots that a block at ``state.slot`` audits
    (normally just ``[state.slot - 1]``, or up to ``MAX_AUDITED_SLOTS_PER_BLOCK``
    consecutive slots after missed blocks). Never audits pre-fork slots or
    already-audited slots below ``parent_slot``.
    """
    fork_slot = compute_start_slot_at_epoch(PQ_DAS_FORK_EPOCH)
    start_slot = max(
        fork_slot,
        parent_slot,
        saturating_sub(state.slot, MAX_AUDITED_SLOTS_PER_BLOCK),
    )
    return [Slot(s) for s in range(start_slot, state.slot)]
```

#### New `get_pq_reward_bonus_bps`

```python
def get_pq_reward_bonus_bps(state: BeaconState, epoch: Epoch) -> Uint64:
    """
    Return the Curve B relative PQ reward boost in basis points (0..10,000):
        bonus(p) = 12 * (1 - p)^2 / (12 * (1 - p)^2 + 5 * p)
    where p is the active effective balance share of PQ validators at ``epoch``.
    """
    total_increments = get_total_active_balance(state) // EFFECTIVE_BALANCE_INCREMENT
    pq_balance = Gwei(
        sum(
            validator.effective_balance
            for validator in state.validators
            if is_active_validator(validator, epoch) and is_pq_validator(validator, epoch)
        )
    )
    pq_increments = min(Uint64(pq_balance // EFFECTIVE_BALANCE_INCREMENT), total_increments)
    q = pq_increments * PQ_BONUS_SCALE // total_increments
    b = PQ_BONUS_SCALE - q
    numerator = PQ_BONUS_NUMERATOR_COEFF * b * b
    denominator = numerator + PQ_BONUS_DENOMINATOR_COEFF * q * PQ_BONUS_SCALE
    if denominator == 0:
        return Uint64(0)
    return Uint64(PQ_BONUS_SCALE * numerator // denominator)
```

#### New `apply_pq_bonus`

```python
def apply_pq_bonus(amount: Gwei, bonus_bps: Uint64) -> Gwei:
    """
    Apply a Curve B basis-point boost to ``amount``.
    """
    return Gwei(amount + amount * bonus_bps // PQ_BONUS_SCALE)
```

### Beacon state accessors

#### Modified `get_committee_count_per_slot`

```python
def get_committee_count_per_slot(state: BeaconState, epoch: Epoch) -> Uint64:
    """
    Partition all active validators of ``epoch`` into ``S`` audit committees
    per slot so each audited committee averages ~256 validators
    (``TARGET_AUDITED_ATTESTERS_PER_EPOCH`` per epoch). Shrinks smoothly to
    ``S = 1`` once active validators <= ``TARGET_AUDITED_ATTESTERS_PER_EPOCH``.
    """
    active_count = Uint64(len(get_active_validator_indices(state, epoch)))
    groups = (
        active_count + TARGET_AUDITED_ATTESTERS_PER_EPOCH - 1
    ) // TARGET_AUDITED_ATTESTERS_PER_EPOCH
    return max(Uint64(1), min(MAX_COMMITTEES_PER_SLOT_PQ_DAS, groups))
```

#### New `get_max_ffg_round_epochs`

```python
def get_max_ffg_round_epochs(state: BeaconState) -> Uint64:
    """
    Return the maximum number of epochs before an FFG round times out:
    1 epoch when ``S == 1``, or ``FFG_ROUND_TIMEOUT_MULTIPLIER * S`` otherwise.
    """
    s = get_committee_count_per_slot(state, get_current_epoch(state))
    if s == 1:
        return Uint64(1)
    return Uint64(FFG_ROUND_TIMEOUT_MULTIPLIER * s)
```

#### Modified `is_in_inactivity_leak`

```python
def is_in_inactivity_leak(state: BeaconState) -> bool:
    """
    Measure finality delay in FFG rounds so multi-epoch rounds do not trigger
    false inactivity leaks.
    """
    if state.current_ffg_round <= 1:
        return False
    return (
        state.current_ffg_round - 1 - state.finalized_round
    ) > MIN_ROUNDS_TO_INACTIVITY_PENALTY
```

#### New `get_round_target_balance`

```python
def get_round_target_balance(state: BeaconState, votes: RoundTargetVotes) -> Gwei:
    """
    Return the combined effective balance of active, unslashed validators that
    recorded a distinct audited ``TIMELY_TARGET`` vote in ``votes``.
    """
    epoch = get_current_epoch(state)
    indices = {
        ValidatorIndex(i)
        for i in get_active_validator_indices(state, epoch)
        if i < len(votes) and votes[i] and not state.validators[i].slashed
    }
    if len(indices) == 0:
        return Gwei(0)
    return get_total_balance(state, indices)
```

#### New `get_attester_slashing_signature_count`

```python
def get_attester_slashing_signature_count(body: BeaconBlockBody) -> Uint64:
    """
    Return the total number of signatures carried by ``body.attester_slashings``.
    """
    return Uint64(
        sum(
            len(attester_slashing.attestation_1.attesting_indices)
            + len(attester_slashing.attestation_2.attesting_indices)
            for attester_slashing in body.attester_slashings
        )
    )
```

#### New `get_attestation_signature_count`

```python
def get_attestation_signature_count(body: BeaconBlockBody) -> Uint64:
    """
    Return the total number of attestation and attester-slashing signatures in ``body``.
    """
    return Uint64(
        sum(get_set_bit_count(attestation.aggregation_bits) for attestation in body.attestations)
        + get_attester_slashing_signature_count(body)
    )
```

#### New `has_valid_signature_counts`

```python
def has_valid_signature_counts(body: BeaconBlockBody) -> bool:
    """
    Check that ``body`` respects per-block attestation and slashing signature caps.
    """
    return (
        get_attestation_signature_count(body) <= MAX_ATTESTATION_SIGNATURES_PER_BLOCK
        and get_attester_slashing_signature_count(body)
        <= MAX_ATTESTER_SLASHING_SIGNATURES_PER_BLOCK
    )
```

#### Modified `get_attestation_participation_flag_indices`

```python
def get_attestation_participation_flag_indices(
    state: BeaconState,
    data: AttestationData,
    inclusion_delay: Uint64,
    parent_slot: Slot,
) -> Sequence[int]:
    """
    Return the participation flag indices satisfied by ``data`` within its FFG
    round context.
    """
    att_epoch = compute_epoch_at_slot(data.slot)
    if att_epoch >= state.current_round_start_epoch:
        assert data.target.epoch == state.current_round_start_epoch
        justified_checkpoint = state.current_justified_checkpoint
        round_target_root = state.current_round_target_root
    else:
        assert state.current_ffg_round > 1
        assert data.target.epoch == state.previous_round_start_epoch
        justified_checkpoint = state.previous_justified_checkpoint
        round_target_root = state.previous_round_target_root

    is_matching_source = data.source == justified_checkpoint
    assert is_matching_source
    is_matching_target = is_matching_source and data.target.root == round_target_root
    payload_matches = is_attestation_payload_status_matching(state, data, parent_slot)
    is_matching_head = (
        is_matching_target
        and data.beacon_block_root == get_block_root_at_slot(state, data.slot)
        and payload_matches
    )

    participation_flag_indices: list[int] = []
    if is_matching_source and inclusion_delay <= integer_squareroot(SLOTS_PER_EPOCH):
        participation_flag_indices.append(TIMELY_SOURCE_FLAG_INDEX)
    if is_matching_target:
        participation_flag_indices.append(TIMELY_TARGET_FLAG_INDEX)
    if is_matching_head and inclusion_delay == MIN_ATTESTATION_INCLUSION_DELAY:
        participation_flag_indices.append(TIMELY_HEAD_FLAG_INDEX)

    return participation_flag_indices
```

#### Modified `get_flag_index_deltas`

```python
def get_flag_index_deltas(
    state: BeaconState,
    flag_index: int,
) -> tuple[Sequence[Gwei], Sequence[Gwei]]:
    """
    Reward and penalize ONLY validators whose ``(slot, committee_index)`` was
    audited in ``previous_epoch``, scaled by ``S`` (``entry.committee_count``)
    and boosted by Curve B for PQ validators (rewards only; penalties stay 1x).
    Slashed validators pay standard 1x per-epoch flag penalty (never S-multiplied).
    """
    rewards = [Gwei(0)] * len(state.validators)
    penalties = [Gwei(0)] * len(state.validators)
    previous_epoch = get_previous_epoch(state)
    if previous_epoch < PQ_DAS_FORK_EPOCH:
        return rewards, penalties

    audited_indices: dict[ValidatorIndex, Uint64] = {}
    for entry in state.audited_slots[:SLOTS_PER_EPOCH]:
        if not entry.audited:
            continue
        for index in get_beacon_committee(state, entry.slot, entry.committee_index):
            audited_indices[index] = entry.committee_count

    weight = PARTICIPATION_FLAG_WEIGHTS_PQ_DAS[flag_index]
    pq_bonus_bps = get_pq_reward_bonus_bps(state, previous_epoch)

    if len(audited_indices) > 0:
        unslashed_participating = {
            index
            for index in audited_indices
            if has_flag(state.previous_epoch_participation[index], flag_index)
            and not state.validators[index].slashed
        }
        audited_increments = (
            get_total_balance(state, set(audited_indices.keys())) // EFFECTIVE_BALANCE_INCREMENT
        )
        participating_increments = (
            get_total_balance(state, unslashed_participating) // EFFECTIVE_BALANCE_INCREMENT
        )

        for index, s_mult in audited_indices.items():
            if state.validators[index].slashed:
                continue
            base_reward = get_base_reward(state, index)
            if index in unslashed_participating:
                if not is_in_inactivity_leak(state):
                    flag_reward = Gwei(
                        (base_reward * weight * participating_increments // audited_increments)
                        * s_mult
                        // WEIGHT_DENOMINATOR
                    )
                    if is_pq_validator(state.validators[index], previous_epoch):
                        flag_reward = apply_pq_bonus(flag_reward, pq_bonus_bps)
                    rewards[index] += flag_reward
            elif flag_index != TIMELY_HEAD_FLAG_INDEX:
                penalties[index] += Gwei(base_reward * weight * s_mult // WEIGHT_DENOMINATOR)

    if flag_index != TIMELY_HEAD_FLAG_INDEX:
        for index, validator in enumerate(state.validators):
            if validator.slashed and previous_epoch + 1 < validator.withdrawable_epoch:
                base_reward = get_base_reward(state, ValidatorIndex(index))
                penalties[index] += Gwei(base_reward * weight // WEIGHT_DENOMINATOR)

    return rewards, penalties
```

#### Modified `get_inactivity_penalty_deltas`

```python
def get_inactivity_penalty_deltas(state: BeaconState) -> tuple[Sequence[Gwei], Sequence[Gwei]]:
    """
    Apply inactivity penalties ONLY to validators audited in ``previous_epoch``
    that missed ``TIMELY_TARGET``, scaled by ``entry.committee_count``.
    """
    rewards = [Gwei(0)] * len(state.validators)
    penalties = [Gwei(0)] * len(state.validators)
    previous_epoch = get_previous_epoch(state)
    if previous_epoch < PQ_DAS_FORK_EPOCH:
        return rewards, penalties

    penalty_denominator = INACTIVITY_SCORE_BIAS * INACTIVITY_PENALTY_QUOTIENT_BELLATRIX
    for entry in state.audited_slots[:SLOTS_PER_EPOCH]:
        if not entry.audited:
            continue
        for index in get_beacon_committee(state, entry.slot, entry.committee_index):
            if (
                has_flag(state.previous_epoch_participation[index], TIMELY_TARGET_FLAG_INDEX)
                and not state.validators[index].slashed
            ):
                continue
            penalty_numerator = (
                state.validators[index].effective_balance
                * state.inactivity_scores[index]
                * entry.committee_count
            )
            penalties[index] += Gwei(penalty_numerator // penalty_denominator)

    return rewards, penalties
```

### Beacon state mutators

#### New `record_audited_slots`

```python
def record_audited_slots(
    state: BeaconState,
    parent_slot: Slot,
    audit_seed: Bytes32,
) -> None:
    """
    Record the secret VRF-audited committee for every prior slot audited by the
    current block. Called immediately after ``process_randao``.
    """
    current_epoch = get_current_epoch(state)
    for audited_slot in get_block_audited_slot_range(state, parent_slot):
        att_epoch = compute_epoch_at_slot(audited_slot)
        committee_count = get_committee_count_per_slot(state, att_epoch)
        committee_index = compute_audited_committee_index(
            audit_seed, audited_slot, committee_count
        )
        buf_index = (
            SLOTS_PER_EPOCH + audited_slot % SLOTS_PER_EPOCH
            if att_epoch == current_epoch
            else audited_slot % SLOTS_PER_EPOCH
        )
        state.audited_slots[buf_index] = AuditedSlot(
            slot=audited_slot,
            committee_index=committee_index,
            committee_count=committee_count,
            audited=Boolean(True),
        )
```

## Beacon chain state transition function

### Modified `verify_block_signature`

```python
def verify_block_signature(state: BeaconState, signed_block: SignedBeaconBlock) -> bool:
    return verify_validator_signature(
        state,
        signed_block.message.proposer_index,
        compute_epoch_at_slot(signed_block.message.slot),
        signed_block.message,
        DOMAIN_BEACON_PROPOSER,
        signed_block.signature,
    )
```

### Modified `process_slot`

```python
def process_slot(state: BeaconState) -> None:
    slot_index = state.slot % SLOTS_PER_HISTORICAL_ROOT
    # Cache state root
    previous_state_root = hash_tree_root(state)
    state.state_roots[slot_index] = previous_state_root
    # Cache latest block header state root
    if state.latest_block_header.state_root == Bytes32():
        state.latest_block_header.state_root = previous_state_root
    # Cache block root
    previous_block_root = hash_tree_root(state.latest_block_header)
    state.block_roots[slot_index] = previous_block_root
    # Unset the next payload availability (Gloas)
    next_slot_index = (state.slot + 1) % SLOTS_PER_HISTORICAL_ROOT
    state.execution_payload_availability[next_slot_index] = Boolean(False)
    # Capture the canonical FFG round target root right after slot 0 of the round completes
    if state.slot == compute_start_slot_at_epoch(state.current_round_start_epoch):
        state.current_round_target_root = previous_block_root
```

### Epoch processing

#### Modified `process_epoch`

```python
def process_epoch(state: BeaconState) -> None:
    process_justification_and_finalization(state)
    process_inactivity_updates(state)
    process_rewards_and_penalties(state)
    process_registry_updates(state)
    process_slashings(state)
    process_eth1_data_reset(state)
    process_pending_deposits(state)
    process_pending_consolidations(state)
    process_builder_pending_payments(state)
    process_effective_balance_updates(state)
    process_slashings_reset(state)
    process_randao_mixes_reset(state)
    process_historical_summaries_update(state)
    process_participation_flag_updates(state)
    process_audited_slots_reset(state)
    process_proposer_lookahead(state)
    process_ptc_window(state)
```

#### Modified `process_justification_and_finalization`

```python
def process_justification_and_finalization(state: BeaconState) -> None:
    """
    Close the current FFG round as soon as cumulative audited target votes reach
    >= 2/3 of total active stake, OR when the round hits its ``3 * S`` epoch
    timeout (1 epoch when ``S == 1``).
    """
    current_epoch = get_current_epoch(state)
    total_active_balance = get_total_active_balance(state)
    current_target_balance = get_round_target_balance(state, state.current_round_target_votes)
    epochs_elapsed = Uint64(current_epoch - state.current_round_start_epoch + 1)

    reached_supermajority = current_target_balance * 3 >= total_active_balance * 2
    timed_out = epochs_elapsed >= get_max_ffg_round_epochs(state)
    if not (reached_supermajority or timed_out):
        return

    current_round = state.current_ffg_round
    previous_target_balance = get_round_target_balance(state, state.previous_round_target_votes)

    old_prev_cp = state.previous_justified_checkpoint
    old_curr_cp = state.current_justified_checkpoint
    old_prev_round = state.previous_justified_round
    old_curr_round = state.current_justified_round

    # Shift justification window
    state.previous_justified_checkpoint = state.current_justified_checkpoint
    state.previous_justified_round = state.current_justified_round
    state.justification_bits[1:] = state.justification_bits[: JUSTIFICATION_BITS_LENGTH - 1]
    state.justification_bits[0] = Boolean(False)

    if current_round > 1 and previous_target_balance * 3 >= total_active_balance * 2:
        state.current_justified_checkpoint = Checkpoint(
            epoch=state.previous_round_start_epoch,
            root=state.previous_round_target_root,
        )
        state.current_justified_round = Uint64(current_round - 1)
        state.justification_bits[1] = Boolean(True)

    if reached_supermajority:
        state.current_justified_checkpoint = Checkpoint(
            epoch=state.current_round_start_epoch,
            root=state.current_round_target_root,
        )
        state.current_justified_round = current_round
        state.justification_bits[0] = Boolean(True)

    # Standard 4-case Casper FFG finalization on round numbers
    bits = state.justification_bits
    if all(bits[1:4]) and old_prev_round > 0 and old_prev_round + 3 == current_round:
        state.finalized_checkpoint = old_prev_cp
        state.finalized_round = old_prev_round
    if all(bits[1:3]) and old_prev_round > 0 and old_prev_round + 2 == current_round:
        state.finalized_checkpoint = old_prev_cp
        state.finalized_round = old_prev_round
    if all(bits[0:3]) and old_curr_round > 0 and old_curr_round + 2 == current_round:
        state.finalized_checkpoint = old_curr_cp
        state.finalized_round = old_curr_round
    if all(bits[0:2]) and old_curr_round > 0 and old_curr_round + 1 == current_round:
        state.finalized_checkpoint = old_curr_cp
        state.finalized_round = old_curr_round

    # Rotate FFG round state for next_epoch = current_epoch + 1
    state.previous_round_target_votes = state.current_round_target_votes
    state.current_round_target_votes = RoundTargetVotes(
        data=[Boolean(False) for _ in range(len(state.validators))]
    )
    state.previous_round_start_epoch = state.current_round_start_epoch
    state.previous_round_target_root = state.current_round_target_root
    state.current_ffg_round = Uint64(current_round + 1)
    state.current_round_start_epoch = Epoch(current_epoch + 1)
    state.current_round_target_root = Root()
```

#### Modified `process_inactivity_updates`

```python
def process_inactivity_updates(state: BeaconState) -> None:
    """
    Update inactivity scores ONLY for validators audited in ``previous_epoch``.
    """
    previous_epoch = get_previous_epoch(state)
    if previous_epoch < PQ_DAS_FORK_EPOCH:
        return
    for entry in state.audited_slots[:SLOTS_PER_EPOCH]:
        if not entry.audited:
            continue
        for index in get_beacon_committee(state, entry.slot, entry.committee_index):
            if (
                has_flag(state.previous_epoch_participation[index], TIMELY_TARGET_FLAG_INDEX)
                and not state.validators[index].slashed
            ):
                state.inactivity_scores[index] = saturating_sub(state.inactivity_scores[index], 1)
            else:
                state.inactivity_scores[index] += INACTIVITY_SCORE_BIAS
            if not is_in_inactivity_leak(state):
                state.inactivity_scores[index] = saturating_sub(
                    state.inactivity_scores[index], INACTIVITY_SCORE_RECOVERY_RATE
                )
```

#### Modified `process_rewards_and_penalties`

```python
def process_rewards_and_penalties(state: BeaconState) -> None:
    if get_current_epoch(state) == GENESIS_EPOCH:
        return

    flag_deltas = [
        get_flag_index_deltas(state, flag_index)
        for flag_index in range(len(PARTICIPATION_FLAG_WEIGHTS_PQ_DAS))
    ]
    deltas = flag_deltas + [get_inactivity_penalty_deltas(state)]
    for rewards, penalties in deltas:
        for index in range(len(state.validators)):
            increase_balance(state, ValidatorIndex(index), rewards[index])
            decrease_balance(state, ValidatorIndex(index), penalties[index])
```

#### New `process_audited_slots_reset`

```python
def process_audited_slots_reset(state: BeaconState) -> None:
    """
    Rotate the two-epoch ``audited_slots`` ring buffer at the epoch boundary.
    """
    state.audited_slots[:SLOTS_PER_EPOCH] = state.audited_slots[SLOTS_PER_EPOCH:]
    state.audited_slots[SLOTS_PER_EPOCH:] = [
        AuditedSlot(
            slot=Slot(0),
            committee_index=CommitteeIndex(0),
            committee_count=Uint64(1),
            audited=Boolean(False),
        )
        for _ in range(SLOTS_PER_EPOCH)
    ]
```

#### Modified `process_builder_pending_payments`

```python
def process_builder_pending_payments(state: BeaconState) -> None:
    """
    Settle ePBS builder pending payments from ``previous_epoch``. Pre-fork
    Gloas payments use the Gloas per-slot quorum; post-fork payments use 60%
    of the slot's secret-audited committee balance.
    """
    previous_epoch = get_previous_epoch(state)
    if previous_epoch < PQ_DAS_FORK_EPOCH:
        per_slot_balance = get_total_active_balance(state) // Uint64(SLOTS_PER_EPOCH)
        gloas_quorum = Gwei(
            per_slot_balance
            * BUILDER_PAYMENT_THRESHOLD_NUMERATOR
            // BUILDER_PAYMENT_THRESHOLD_DENOMINATOR
        )
        for payment in state.builder_pending_payments[:SLOTS_PER_EPOCH]:
            if payment.withdrawal.amount > 0 and payment.weight >= gloas_quorum:
                state.builder_pending_withdrawals.append(payment.withdrawal)
    else:
        for slot_offset in range(SLOTS_PER_EPOCH):
            payment = state.builder_pending_payments[slot_offset]
            entry = state.audited_slots[slot_offset]
            if payment.withdrawal.amount > 0 and entry.audited:
                committee_balance = get_total_balance(
                    state, set(get_beacon_committee(state, entry.slot, entry.committee_index))
                )
                quorum = Gwei(
                    committee_balance
                    * BUILDER_PAYMENT_THRESHOLD_NUMERATOR
                    // BUILDER_PAYMENT_THRESHOLD_DENOMINATOR
                )
                if payment.weight >= quorum:
                    state.builder_pending_withdrawals.append(payment.withdrawal)

    state.builder_pending_payments[:SLOTS_PER_EPOCH] = state.builder_pending_payments[
        SLOTS_PER_EPOCH:
    ]
    state.builder_pending_payments[SLOTS_PER_EPOCH:] = [
        BuilderPendingPayment.empty() for _ in range(SLOTS_PER_EPOCH)
    ]
```

#### Modified `apply_pending_deposit`

```python
def apply_pending_deposit(state: BeaconState, deposit: PendingDeposit) -> None:
    """
    Apply ``deposit`` without creating new ``0x00`` BLS-credential validators
    (EIP-8365). Supports both standard BLS deposits and direct PQ-native
    deposits (``deposit.pubkey[:8] == XMSS_DEPOSIT_PREFIX``).
    """
    validator_pubkeys = [validator.pubkey for validator in state.validators]
    if deposit.pubkey not in validator_pubkeys:
        if deposit.withdrawal_credentials[:1] == BLS_WITHDRAWAL_PREFIX:
            return
        if deposit.pubkey[:8] == XMSS_DEPOSIT_PREFIX:
            xmss_pubkey = XMSSPubkey(deposit.pubkey[8:])
            vrf_root = VRFRoot(deposit.signature[:40])
            if xmss_pubkey == XMSSPubkey() or vrf_root == VRFRoot():
                return
            if any(validator.pq_pubkey == xmss_pubkey for validator in state.validators):
                return
            add_validator_to_registry(
                state,
                deposit.pubkey,
                deposit.withdrawal_credentials,
                deposit.amount,
                pq_pubkey=xmss_pubkey,
                vrf_root=vrf_root,
                pq_activation_epoch=GENESIS_EPOCH,
            )
        elif is_valid_deposit_signature(
            deposit.pubkey, deposit.withdrawal_credentials, deposit.amount, deposit.signature
        ):
            add_validator_to_registry(
                state,
                deposit.pubkey,
                deposit.withdrawal_credentials,
                deposit.amount,
            )
    else:
        validator_index = ValidatorIndex(validator_pubkeys.index(deposit.pubkey))
        increase_balance(state, validator_index, deposit.amount)
```

### Block processing

#### Modified `process_block`

```python
def process_block(state: BeaconState, block: BeaconBlock) -> None:
    parent_slot = state.latest_block_header.slot

    process_parent_execution_payload(state, block)
    process_block_header(state, block)
    process_withdrawals(state)
    process_execution_payload_bid(state, block.body.signed_execution_payload_bid)
    process_randao(state, block.body)
    audit_seed = get_proposer_audit_seed(state, block.body)
    record_audited_slots(state, parent_slot, audit_seed)
    process_eth1_data(state, block.body)
    process_operations(state, block.body, parent_slot)
```

#### Modified `process_randao`

```python
def process_randao(state: BeaconState, body: BeaconBlockBody) -> None:
    epoch = get_current_epoch(state)
    proposer_index = get_beacon_proposer_index(state)
    proposer = state.validators[proposer_index]
    if is_pq_validator(proposer, epoch):
        assert len(body.randao_reveal) == VRF_PROOF_SIZE
        proof = ssz_deserialize(VRFProof, bytes(body.randao_reveal))
        assert is_valid_vrf_proof(state, proposer_index, state.slot, proof)
        mix = sha256(get_randao_mix(state, epoch) + proof[0] + DOMAIN_RANDAO)
    else:
        assert len(body.randao_reveal) == BLS_SIGNATURE_SIZE
        signing_root = compute_signing_root(epoch, get_domain(state, DOMAIN_RANDAO))
        assert bls.Verify(proposer.pubkey, signing_root, BLSSignature(bytes(body.randao_reveal)))
        mix = xor(get_randao_mix(state, epoch), sha256(bytes(body.randao_reveal)))
    state.randao_mixes[epoch % EPOCHS_PER_HISTORICAL_VECTOR] = mix
```

#### Parent execution payload

##### Modified `apply_parent_execution_payload`

```python
def apply_parent_execution_payload(
    state: BeaconState,
    requests: ExecutionRequests,
) -> None:
    parent_bid = state.latest_execution_payload_bid
    parent_slot = state.latest_block_header.slot
    parent_epoch = compute_epoch_at_slot(parent_slot)

    if parent_epoch == get_current_epoch(state):
        payment_index = SLOTS_PER_EPOCH + parent_slot % SLOTS_PER_EPOCH
        settle_builder_payment(state, payment_index)
    elif parent_epoch == get_previous_epoch(state):
        payment_index = parent_slot % SLOTS_PER_EPOCH
        settle_builder_payment(state, payment_index)
    elif parent_bid.value > 0:
        state.builder_pending_withdrawals.append(
            BuilderPendingWithdrawal(
                fee_recipient=parent_bid.fee_recipient,
                amount=parent_bid.value,
                builder_index=parent_bid.builder_index,
            )
        )

    def for_ops(operations: Sequence[Any], fn: Callable[[BeaconState, Any], None]) -> None:
        for operation in operations:
            fn(state, operation)

    for_ops(requests.deposits, process_deposit_request)
    for_ops(requests.withdrawals, process_withdrawal_request)
    for_ops(requests.consolidations, process_consolidation_request)
    for_ops(requests.builder_deposits, process_builder_deposit_request)
    for_ops(requests.builder_exits, process_builder_exit_request)
    for_ops(requests.validator_pq_registrations, process_validator_pq_registration_request)
    for_ops(requests.builder_pq_registrations, process_builder_pq_registration_request)

    state.execution_payload_availability[parent_slot % SLOTS_PER_HISTORICAL_ROOT] = Boolean(True)
    state.latest_block_hash = parent_bid.block_hash
```

##### Modified `process_parent_execution_payload`

```python
def process_parent_execution_payload(state: BeaconState, block: BeaconBlock) -> None:
    bid = block.body.signed_execution_payload_bid.message
    parent_bid = state.latest_execution_payload_bid
    requests = block.body.parent_execution_requests

    if bid.parent_block_hash != parent_bid.block_hash:
        assert requests == ExecutionRequests.empty()
        return

    if compute_epoch_at_slot(parent_bid.slot) < PQ_DAS_FORK_EPOCH:
        assert len(requests.validator_pq_registrations) == 0
        assert len(requests.builder_pq_registrations) == 0
        requests_root = hash_tree_root(
            gloas.ExecutionRequests(
                deposits=requests.deposits,
                withdrawals=requests.withdrawals,
                consolidations=requests.consolidations,
                builder_deposits=requests.builder_deposits,
                builder_exits=requests.builder_exits,
            )
        )
    else:
        requests_root = hash_tree_root(requests)

    assert requests_root == parent_bid.execution_requests_root
    apply_parent_execution_payload(state, requests)
```

#### Execution payload

##### Modified `verify_execution_payload_envelope_signature`

```python
def verify_execution_payload_envelope_signature(
    state: BeaconState, signed_envelope: SignedExecutionPayloadEnvelope
) -> bool:
    epoch = get_current_epoch(state)
    builder_index = signed_envelope.message.builder_index
    if builder_index == BUILDER_INDEX_SELF_BUILD:
        validator_index = state.latest_block_header.proposer_index
        return verify_validator_signature(
            state,
            validator_index,
            epoch,
            signed_envelope.message,
            DOMAIN_BEACON_BUILDER,
            signed_envelope.signature,
        )
    return verify_builder_signature(
        state,
        builder_index,
        epoch,
        signed_envelope.message,
        DOMAIN_BEACON_BUILDER,
        signed_envelope.signature,
    )
```

##### Modified `get_execution_requests_list`

```python
def get_execution_requests_list(execution_requests: ExecutionRequests) -> Sequence[bytes]:
    requests: Sequence[tuple[Bytes1, ProgressiveList]] = [
        (DEPOSIT_REQUEST_TYPE, execution_requests.deposits),
        (WITHDRAWAL_REQUEST_TYPE, execution_requests.withdrawals),
        (CONSOLIDATION_REQUEST_TYPE, execution_requests.consolidations),
        (BUILDER_DEPOSIT_REQUEST_TYPE, execution_requests.builder_deposits),
        (BUILDER_EXIT_REQUEST_TYPE, execution_requests.builder_exits),
        (VALIDATOR_PQ_REGISTRATION_REQUEST_TYPE, execution_requests.validator_pq_registrations),
        (BUILDER_PQ_REGISTRATION_REQUEST_TYPE, execution_requests.builder_pq_registrations),
    ]

    return [
        request_type + ssz_serialize(request_data)
        for request_type, request_data in requests
        if len(request_data) != 0
    ]
```

#### Execution payload bid

##### Modified `verify_execution_payload_bid_signature`

```python
def verify_execution_payload_bid_signature(
    state: BeaconState, signed_bid: SignedExecutionPayloadBid
) -> bool:
    return verify_builder_signature(
        state,
        signed_bid.message.builder_index,
        get_current_epoch(state),
        signed_bid.message,
        DOMAIN_BEACON_BUILDER,
        signed_bid.signature,
    )
```

##### Modified `process_execution_payload_bid`

```python
def process_execution_payload_bid(
    state: BeaconState, signed_bid: SignedExecutionPayloadBid
) -> None:
    bid = signed_bid.message
    builder_index = bid.builder_index
    amount = bid.value

    if builder_index == BUILDER_INDEX_SELF_BUILD:
        assert amount == 0
        assert signed_bid.signature == ConsensusSignature()
    else:
        assert is_active_builder(state, builder_index)
        assert state.builders[builder_index].version == PAYLOAD_BUILDER_VERSION
        assert can_builder_cover_bid(state, builder_index, amount)
        assert verify_execution_payload_bid_signature(state, signed_bid)

    assert (
        len(bid.blob_kzg_commitments)
        <= get_blob_parameters(get_current_epoch(state)).max_blobs_per_block
    )

    assert bid.slot == state.slot
    assert state.slot > GENESIS_SLOT
    assert bid.parent_block_hash == state.latest_block_hash
    assert bid.block_hash != bid.parent_block_hash
    assert bid.parent_block_root == get_block_root_at_slot(state, state.slot - 1)
    assert bid.prev_randao == get_randao_mix(state, get_current_epoch(state))

    if amount > 0:
        pending_payment = BuilderPendingPayment(
            weight=Gwei(0),
            withdrawal=BuilderPendingWithdrawal(
                fee_recipient=bid.fee_recipient,
                amount=amount,
                builder_index=builder_index,
            ),
            proposer_index=get_beacon_proposer_index(state),
        )
        state.builder_pending_payments[SLOTS_PER_EPOCH + bid.slot % SLOTS_PER_EPOCH] = (
            pending_payment
        )

    state.latest_execution_payload_bid = bid
```

#### Operations

##### Modified `process_operations`

```python
def process_operations(
    state: BeaconState,
    body: BeaconBlockBody,
    parent_slot: Slot,
) -> None:
    def for_ops(operations: Sequence[Any], fn: Callable[..., None], *args: Any) -> None:
        for operation in operations:
            fn(state, operation, *args)

    assert has_valid_signature_counts(body)

    for_ops(body.proposer_slashings, process_proposer_slashing)
    for_ops(body.attester_slashings, process_attester_slashing)
    for_ops(body.attestations, process_attestation, parent_slot)
    for_ops(body.voluntary_exits, process_voluntary_exit)
    for_ops(body.bls_to_execution_changes, process_bls_to_execution_change)
```

##### Modified `process_proposer_slashing`

```python
def process_proposer_slashing(state: BeaconState, proposer_slashing: ProposerSlashing) -> None:
    header_1 = proposer_slashing.signed_header_1.message
    header_2 = proposer_slashing.signed_header_2.message

    assert header_1.slot == header_2.slot
    assert header_1.proposer_index == header_2.proposer_index
    assert header_1 != header_2
    proposer = state.validators[header_1.proposer_index]
    assert is_slashable_validator(proposer, get_current_epoch(state))

    for signed_header in (proposer_slashing.signed_header_1, proposer_slashing.signed_header_2):
        assert verify_validator_signature(
            state,
            header_1.proposer_index,
            compute_epoch_at_slot(signed_header.message.slot),
            signed_header.message,
            DOMAIN_BEACON_PROPOSER,
            signed_header.signature,
        )

    slash_validator(state, header_1.proposer_index)
```

##### Modified `process_voluntary_exit`

```python
def process_voluntary_exit(state: BeaconState, signed_voluntary_exit: SignedVoluntaryExit) -> None:
    voluntary_exit = signed_voluntary_exit.message
    validator = state.validators[voluntary_exit.validator_index]
    assert is_active_validator(validator, get_current_epoch(state))
    assert validator.exit_epoch == FAR_FUTURE_EPOCH
    assert get_current_epoch(state) >= voluntary_exit.epoch
    assert get_current_epoch(state) >= validator.activation_epoch + SHARD_COMMITTEE_PERIOD
    assert get_pending_balance_to_withdraw(state, voluntary_exit.validator_index) == 0
    assert verify_voluntary_exit_signature(state, signed_voluntary_exit)
    initiate_validator_exit(state, voluntary_exit.validator_index)
```

##### Attestations

###### Modified `process_attestation`

```python
def process_attestation(
    state: BeaconState,
    attestation: Attestation,
    parent_slot: Slot,
) -> None:
    data = attestation.data
    att_epoch = compute_epoch_at_slot(data.slot)

    # Strict anti-shirking bound: ONLY slots audited by THIS block are eligible
    audited_range = get_block_audited_slot_range(state, parent_slot)
    assert data.slot in audited_range

    buf_index = (
        SLOTS_PER_EPOCH + data.slot % SLOTS_PER_EPOCH
        if att_epoch == get_current_epoch(state)
        else data.slot % SLOTS_PER_EPOCH
    )
    audit_entry = state.audited_slots[buf_index]
    assert audit_entry.audited and audit_entry.slot == data.slot

    # Strictly one committee: the secret VRF-audited committee for `data.slot`
    committee_indices = get_committee_indices(attestation.committee_bits)
    assert committee_indices == [audit_entry.committee_index]
    committee = get_beacon_committee(state, data.slot, audit_entry.committee_index)
    assert len(attestation.aggregation_bits) == len(committee)
    assert get_set_bit_count(attestation.aggregation_bits) > 0
    assert data.index < 2

    participation_flag_indices = get_attestation_participation_flag_indices(
        state, data, state.slot - data.slot, parent_slot
    )

    # Verify individual unaggregated signatures (BLS or leanXMSS per validator)
    assert is_valid_indexed_attestation(state, get_indexed_attestation(state, attestation))

    if att_epoch >= state.current_round_start_epoch:
        round_votes = state.current_round_target_votes
    else:
        round_votes = state.previous_round_target_votes

    if att_epoch == get_current_epoch(state):
        epoch_participation = state.current_epoch_participation
        payment_slot_idx = SLOTS_PER_EPOCH + data.slot % SLOTS_PER_EPOCH
    else:
        epoch_participation = state.previous_epoch_participation
        payment_slot_idx = data.slot % SLOTS_PER_EPOCH
    payment = state.builder_pending_payments[payment_slot_idx]

    s_mult = audit_entry.committee_count
    pq_bonus_bps = get_pq_reward_bonus_bps(state, att_epoch)

    proposer_reward_numerator = Uint64(0)
    for index in get_attesting_indices(state, attestation):
        had_no_participation = epoch_participation[index] == 0b0000_0000
        will_set_new_flag = False
        attester_base = Gwei(get_base_reward(state, index) * s_mult)
        if is_pq_validator(state.validators[index], att_epoch):
            attester_base = apply_pq_bonus(attester_base, pq_bonus_bps)

        for flag_index, weight in enumerate(PARTICIPATION_FLAG_WEIGHTS_PQ_DAS):
            if flag_index in participation_flag_indices and not has_flag(
                epoch_participation[index], flag_index
            ):
                epoch_participation[index] = add_flag(epoch_participation[index], flag_index)
                proposer_reward_numerator += attester_base * weight
                will_set_new_flag = True

        if TIMELY_TARGET_FLAG_INDEX in participation_flag_indices:
            round_votes[index] = Boolean(True)

        if (
            will_set_new_flag
            and had_no_participation
            and is_attestation_same_slot(state, data)
            and payment.withdrawal.amount > 0
        ):
            payment.weight += state.validators[index].effective_balance

    proposer_reward_denominator = (
        (WEIGHT_DENOMINATOR - PROPOSER_WEIGHT) * WEIGHT_DENOMINATOR // PROPOSER_WEIGHT
    )
    proposer_reward = Gwei(proposer_reward_numerator // proposer_reward_denominator)
    increase_balance(state, get_beacon_proposer_index(state), proposer_reward)
    state.builder_pending_payments[payment_slot_idx] = payment
```

##### Validator and builder deposits

###### Modified `get_validator_from_deposit`

```python
def get_validator_from_deposit(
    pubkey: BLSPubkey,
    withdrawal_credentials: Bytes32,
    amount: Gwei,
    pq_pubkey: XMSSPubkey = XMSSPubkey(),
    vrf_root: VRFRoot = VRFRoot(),
    pq_activation_epoch: Epoch = FAR_FUTURE_EPOCH,
) -> Validator:
    validator = Validator(
        pubkey=pubkey,
        withdrawal_credentials=withdrawal_credentials,
        effective_balance=Gwei(0),
        slashed=Boolean(False),
        activation_eligibility_epoch=FAR_FUTURE_EPOCH,
        activation_epoch=FAR_FUTURE_EPOCH,
        exit_epoch=FAR_FUTURE_EPOCH,
        withdrawable_epoch=FAR_FUTURE_EPOCH,
        pq_pubkey=pq_pubkey,
        vrf_root=vrf_root,
        pq_activation_epoch=pq_activation_epoch,
    )
    max_effective_balance = get_max_effective_balance(validator)
    validator.effective_balance = min(
        amount - amount % EFFECTIVE_BALANCE_INCREMENT, max_effective_balance
    )
    return validator
```

###### Modified `add_validator_to_registry`

```python
def add_validator_to_registry(
    state: BeaconState,
    pubkey: BLSPubkey,
    withdrawal_credentials: Bytes32,
    amount: Gwei,
    pq_pubkey: XMSSPubkey = XMSSPubkey(),
    vrf_root: VRFRoot = VRFRoot(),
    pq_activation_epoch: Epoch = FAR_FUTURE_EPOCH,
) -> None:
    index = get_index_for_new_validator(state)
    validator = get_validator_from_deposit(
        pubkey,
        withdrawal_credentials,
        amount,
        pq_pubkey=pq_pubkey,
        vrf_root=vrf_root,
        pq_activation_epoch=pq_activation_epoch,
    )
    set_or_append_list(state.validators, index, validator)
    set_or_append_list(state.balances, index, amount)
    set_or_append_list(state.previous_epoch_participation, index, ParticipationFlags(0b0000_0000))
    set_or_append_list(state.current_epoch_participation, index, ParticipationFlags(0b0000_0000))
    set_or_append_list(state.inactivity_scores, index, Uint64(0))
    set_or_append_list(state.previous_round_target_votes, index, Boolean(False))
    set_or_append_list(state.current_round_target_votes, index, Boolean(False))
```

###### Modified `add_builder_to_registry`

```python
def add_builder_to_registry(
    state: BeaconState,
    pubkey: BLSPubkey,
    version: Uint8,
    execution_address: ExecutionAddress,
    amount: Gwei,
    slot: Slot,
    pq_pubkey: XMSSPubkey = XMSSPubkey(),
    pq_activation_epoch: Epoch = FAR_FUTURE_EPOCH,
) -> None:
    set_or_append_list(
        state.builders,
        get_index_for_new_builder(state),
        Builder(
            pubkey=pubkey,
            version=version,
            execution_address=execution_address,
            balance=amount,
            deposit_epoch=compute_epoch_at_slot(slot),
            withdrawable_epoch=FAR_FUTURE_EPOCH,
            pq_pubkey=pq_pubkey,
            pq_activation_epoch=pq_activation_epoch,
        ),
    )
```

###### Modified `process_builder_deposit_request`

```python
def process_builder_deposit_request(state: BeaconState, request: BuilderDepositRequest) -> None:
    if not is_builder_withdrawal_credential(request.withdrawal_credentials):
        return

    builder_pubkeys = [builder.pubkey for builder in state.builders]
    if request.pubkey not in builder_pubkeys:
        if request.pubkey[:8] == XMSS_DEPOSIT_PREFIX:
            xmss_pubkey = XMSSPubkey(request.pubkey[8:])
            if xmss_pubkey == XMSSPubkey():
                return
            if any(builder.pq_pubkey == xmss_pubkey for builder in state.builders):
                return
            add_builder_to_registry(
                state,
                request.pubkey,
                PAYLOAD_BUILDER_VERSION,
                ExecutionAddress(request.withdrawal_credentials[12:]),
                request.amount,
                state.slot,
                pq_pubkey=xmss_pubkey,
                pq_activation_epoch=GENESIS_EPOCH,
            )
        elif is_valid_builder_deposit_signature(request):
            add_builder_to_registry(
                state,
                request.pubkey,
                PAYLOAD_BUILDER_VERSION,
                ExecutionAddress(request.withdrawal_credentials[12:]),
                request.amount,
                state.slot,
            )
    else:
        builder_index = BuilderIndex(builder_pubkeys.index(request.pubkey))
        builder = state.builders[builder_index]

        if builder.withdrawable_epoch != FAR_FUTURE_EPOCH and builder.balance == 0:
            epoch = get_current_epoch(state)
            builder.withdrawable_epoch = epoch + MIN_BUILDER_WITHDRAWABILITY_DELAY

        builder.balance += request.amount
```

##### Validator and builder PQ registration requests

###### New `process_validator_pq_registration_request`

```python
def process_validator_pq_registration_request(
    state: BeaconState,
    request: ValidatorPQRegistrationRequest,
) -> None:
    """
    Process an EIP-8483 validator PQ registration request. Locks unique
    non-zero ``(XMSSPubkey, VRFRoot)`` and schedules full PQ cutover at
    ``current_epoch + PQ_ACTIVATION_DELAY_EPOCHS``.
    """
    validator_pubkeys = [validator.pubkey for validator in state.validators]
    if request.validator_pubkey not in validator_pubkeys:
        return
    validator_index = ValidatorIndex(validator_pubkeys.index(request.validator_pubkey))
    validator = state.validators[validator_index]

    if validator.pq_activation_epoch != FAR_FUTURE_EPOCH:
        return
    if validator.exit_epoch != FAR_FUTURE_EPOCH:
        return
    if not has_execution_withdrawal_credential(validator):
        return
    if validator.withdrawal_credentials[12:] != request.source_address:
        return

    xmss_pubkey = XMSSPubkey(request.pq_data[:40])
    vrf_root = VRFRoot(request.pq_data[40:])
    if xmss_pubkey == XMSSPubkey() or vrf_root == VRFRoot():
        return
    if any(v.pq_pubkey == xmss_pubkey for v in state.validators):
        return

    validator.pq_pubkey = xmss_pubkey
    validator.vrf_root = vrf_root
    validator.pq_activation_epoch = Epoch(
        get_current_epoch(state) + PQ_ACTIVATION_DELAY_EPOCHS
    )
```

###### New `process_builder_pq_registration_request`

```python
def process_builder_pq_registration_request(
    state: BeaconState,
    request: BuilderPQRegistrationRequest,
) -> None:
    """
    Process an EIP-8483 builder PQ registration request. Locks a unique
    non-zero ``XMSSPubkey`` and schedules full PQ cutover at
    ``current_epoch + PQ_ACTIVATION_DELAY_EPOCHS``.
    """
    builder_pubkeys = [builder.pubkey for builder in state.builders]
    if request.builder_pubkey not in builder_pubkeys:
        return
    builder_index = BuilderIndex(builder_pubkeys.index(request.builder_pubkey))
    builder = state.builders[builder_index]

    if builder.pq_activation_epoch != FAR_FUTURE_EPOCH:
        return
    if builder.withdrawable_epoch != FAR_FUTURE_EPOCH:
        return
    if builder.execution_address != request.source_address:
        return

    xmss_pubkey = XMSSPubkey(request.pq_data)
    if xmss_pubkey == XMSSPubkey():
        return
    if any(b.pq_pubkey == xmss_pubkey for b in state.builders):
        return

    builder.pq_pubkey = xmss_pubkey
    builder.pq_activation_epoch = Epoch(
        get_current_epoch(state) + PQ_ACTIVATION_DELAY_EPOCHS
    )
```
