# PQ-Orbit -- The Beacon Chain

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Custom types](#custom-types)
- [Types](#types)
  - [New `PQSignature`](#new-pqsignature)
  - [New `PQAttestationSignatures`](#new-pqattestationsignatures)
  - [New `ValidatorPQPubkeys`](#new-validatorpqpubkeys)
  - [Modified `Attestations`](#modified-attestations)
- [Presets](#presets)
  - [Gwei values](#gwei-values)
  - [Attester selection](#attester-selection)
  - [Post-quantum cryptography](#post-quantum-cryptography)
  - [Max operations per block](#max-operations-per-block)
- [Containers](#containers)
  - [Modified containers](#modified-containers)
    - [`Attestation`](#attestation)
    - [`IndexedAttestation`](#indexedattestation)
    - [`BeaconBlockBody`](#beaconblockbody)
    - [`SignedBeaconBlock`](#signedbeaconblock)
    - [`BeaconState`](#beaconstate)
- [Helpers](#helpers)
  - [Cryptography](#cryptography)
    - [New `compute_pq_wots_digits`](#new-compute_pq_wots_digits)
    - [New `compute_pq_wots_chain`](#new-compute_pq_wots_chain)
    - [New `verify_pq_signature`](#new-verify_pq_signature)
  - [Misc](#misc)
    - [Modified `get_max_effective_balance`](#modified-get_max_effective_balance)
  - [Beacon state accessors](#beacon-state-accessors)
    - [New `get_core_and_orbit_indices`](#new-get_core_and_orbit_indices)
    - [New `get_epoch_attester_indices`](#new-get_epoch_attester_indices)
    - [New `get_orbit_reward_multiplier_fraction`](#new-get_orbit_reward_multiplier_fraction)
    - [Modified `get_committee_count_per_slot`](#modified-get_committee_count_per_slot)
    - [Modified `get_beacon_committee`](#modified-get_beacon_committee)
    - [Modified `get_indexed_attestation`](#modified-get_indexed_attestation)
    - [Modified `is_valid_indexed_attestation`](#modified-is_valid_indexed_attestation)
    - [Modified `get_builder_payment_quorum_threshold`](#modified-get_builder_payment_quorum_threshold)
    - [Modified `get_flag_index_deltas`](#modified-get_flag_index_deltas)
    - [Modified `get_inactivity_penalty_deltas`](#modified-get_inactivity_penalty_deltas)
  - [Beacon state mutators](#beacon-state-mutators)
    - [Modified `add_validator_to_registry`](#modified-add_validator_to_registry)
- [Beacon chain state transition function](#beacon-chain-state-transition-function)
  - [Epoch processing](#epoch-processing)
    - [Modified `process_justification_and_finalization`](#modified-process_justification_and_finalization)
    - [New `weigh_justification_and_finalization_pq_orbit`](#new-weigh_justification_and_finalization_pq_orbit)
    - [Modified `process_inactivity_updates`](#modified-process_inactivity_updates)
  - [Block processing](#block-processing)
    - [Block header](#block-header)
      - [Modified `verify_block_signature`](#modified-verify_block_signature)
    - [RANDAO](#randao)
      - [Modified `process_randao`](#modified-process_randao)
    - [Operations](#operations)
      - [Modified `process_operations`](#modified-process_operations)
      - [Modified `process_attestation`](#modified-process_attestation)
      - [Modified `process_validator_pq_registration_request`](#modified-process_validator_pq_registration_request)

<!-- mdformat-toc end -->

## Introduction

PQ-Orbit transitions Gasper consensus signatures from BLS to post-quantum
hash-based `leanXMSS` signatures (~2.2 KB each) without relying on `leanVM`
aggregation. Because unaggregated `leanXMSS` signatures are ~23x larger than BLS
signatures, PQ-Orbit caps the number of attesters per epoch using an
"Orbit-lite" selection rule:

1. **Core**: Up to `CORE_ATTESTER_CAP` (7,168 on mainnet, 7/8 of seats) active
   validators with the highest effective balance attest every epoch.
2. **Orbit**: Up to `ORBIT_ATTESTER_CAP` (1,024 on mainnet, 1/8 of seats)
   validators are sampled uniformly without replacement from the remaining
   active validator set regardless of stake, with rewards and penalties scaled
   inversely to their selection probability.
3. **Proposers & `MaxEB`**: Block proposers continue to be sampled across the
   entire active validator set weighted by effective balance, and maximum
   effective balance is raised to 8,192 ETH (`MAX_EFFECTIVE_BALANCE_PQ_ORBIT`).

*Note*: This specification builds upon [Heze](../../heze/beacon-chain.md).

## Custom types

| Name       | SSZ equivalent | Description                                 |
| ---------- | -------------- | ------------------------------------------- |
| `PQPubkey` | `Bytes32`      | a 32-byte `leanXMSS` Merkle root public key |

## Types

### New `PQSignature`

```python
class PQSignature(ByteVector):
    """
    A 2,200-byte unaggregated hash-based leanXMSS signature.
    """

    LENGTH = PQ_SIGNATURE_SIZE
```

### New `PQAttestationSignatures`

```python
class PQAttestationSignatures(ProgressiveList[PQSignature]):
    """
    Individual leanXMSS signatures for each participating attester, ordered by sorted validator index.
    """

    LIMIT = MAX_ATTESTATION_SIGNATURES_PER_BLOCK
```

### New `ValidatorPQPubkeys`

```python
class ValidatorPQPubkeys(ProgressiveList[PQPubkey]):
    """
    Active post-quantum public keys indexed by validator index (empty Bytes32 if unregistered).
    """

    LIMIT = None
```

### Modified `Attestations`

```python
# [Modified in PQOrbit]
class Attestations(ProgressiveList[Attestation]):
    """
    The attestations included in a beacon block.
    """

    LIMIT = MAX_ATTESTATIONS_PQ_ORBIT
```

## Presets

### Gwei values

| Name                             | Value                                       |
| -------------------------------- | ------------------------------------------- |
| `MAX_EFFECTIVE_BALANCE_PQ_ORBIT` | `Gwei(2**13 * 10**9)` (= 8,192,000,000,000) |

### Attester selection

| Name                 | Value                         |
| -------------------- | ----------------------------- |
| `CORE_ATTESTER_CAP`  | `Uint64(7 * 2**10)` (= 7,168) |
| `ORBIT_ATTESTER_CAP` | `Uint64(2**10)` (= 1,024)     |

### Post-quantum cryptography

| Name                    | Value                    |
| ----------------------- | ------------------------ |
| `PQ_SIGNATURE_SIZE`     | `Uint64(2200)` (= 2,200) |
| `PQ_MERKLE_TREE_HEIGHT` | `Uint64(2**4)` (= 16)    |
| `PQ_WOTS_CHAINS`        | `Uint64(52)`             |

### Max operations per block

| Name                                   | Value                     |
| -------------------------------------- | ------------------------- |
| `MAX_ATTESTATIONS_PQ_ORBIT`            | `Uint64(2**10)` (= 1,024) |
| `MAX_ATTESTATION_SIGNATURES_PER_BLOCK` | `Uint64(2**10)` (= 1,024) |

## Containers

### Modified containers

#### `Attestation`

```python
class Attestation(ProgressiveContainer):
    # [Modified in PQOrbit]
    ACTIVE_FIELDS = active_fields(width=5, gaps=(2,))

    aggregation_bits: AggregationBits
    data: AttestationData
    # [Modified in PQOrbit]
    # Removed `signature`
    committee_bits: CommitteeBits
    # [New in PQOrbit]
    signatures: PQAttestationSignatures
```

#### `IndexedAttestation`

```python
class IndexedAttestation(ProgressiveContainer):
    # [Modified in PQOrbit]
    ACTIVE_FIELDS = active_fields(width=4, gaps=(2,))

    attesting_indices: AttestingIndices
    data: AttestationData
    # [Modified in PQOrbit]
    # Removed `signature`
    # [New in PQOrbit]
    signatures: PQAttestationSignatures
```

#### `BeaconBlockBody`

```python
class BeaconBlockBody(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=13, gaps=(1, 6))

    # [Modified in PQOrbit]
    randao_reveal: PQSignature
    # [Modified in Heze:EIP8015]
    # Removed `eth1_data`
    graffiti: Bytes32
    proposer_slashings: ProposerSlashings
    attester_slashings: AttesterSlashings
    attestations: Attestations
    # [Modified in Heze:EIP8015]
    # Removed `deposits`
    voluntary_exits: VoluntaryExits
    sync_aggregate: SyncAggregate
    bls_to_execution_changes: BLSToExecutionChanges
    signed_execution_payload_bid: SignedExecutionPayloadBid
    payload_attestations: PayloadAttestations
    parent_execution_requests: ExecutionRequests
```

#### `SignedBeaconBlock`

```python
class SignedBeaconBlock(Container):
    message: BeaconBlock
    # [Modified in PQOrbit]
    signature: PQSignature
```

#### `BeaconState`

```python
class BeaconState(ProgressiveContainer):
    # [Modified in PQOrbit]
    ACTIVE_FIELDS = active_fields(width=49, gaps=(8, 9, 10, 28))

    genesis_time: Uint64
    genesis_validators_root: Root
    slot: Slot
    fork: Fork
    latest_block_header: BeaconBlockHeader
    block_roots: BlockRoots
    state_roots: StateRoots
    historical_roots: HistoricalRoots
    # [Modified in Heze:EIP8015]
    # Removed `eth1_data`
    # [Modified in Heze:EIP8015]
    # Removed `eth1_data_votes`
    # [Modified in Heze:EIP8015]
    # Removed `eth1_deposit_index`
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
    current_sync_committee: SyncCommittee
    next_sync_committee: SyncCommittee
    latest_block_hash: Hash32
    next_withdrawal_index: WithdrawalIndex
    next_withdrawal_validator_index: ValidatorIndex
    historical_summaries: HistoricalSummaries
    # [Modified in Heze:EIP8015]
    # Removed `deposit_requests_start_index`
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
    # [New in Heze:EIP8483]
    validator_pq_registrations: ValidatorPQRegistrations
    # [New in Heze:EIP8483]
    builder_pq_registrations: BuilderPQRegistrations
    # [New in PQOrbit]
    validator_pq_pubkeys: ValidatorPQPubkeys
```

## Helpers

### Cryptography

#### New `compute_pq_wots_digits`

```python
def compute_pq_wots_digits(
    public_seed: bytes, leaf_index: Uint64, signing_root: Root
) -> Sequence[int]:
    """
    Derive 52 base-4 Winternitz digits (48 message digits + 4 checksum digits).
    """
    digest = sha256(public_seed + uint_to_bytes(leaf_index) + signing_root)
    digits: list[int] = []
    for byte in digest[:12]:
        digits.extend([(byte >> 6) & 3, (byte >> 4) & 3, (byte >> 2) & 3, byte & 3])
    checksum = 48 * 3 - sum(digits)
    digits.extend([(checksum >> 6) & 3, (checksum >> 4) & 3, (checksum >> 2) & 3, checksum & 3])
    return digits
```

#### New `compute_pq_wots_chain`

```python
def compute_pq_wots_chain(
    value: Bytes32, start: int, steps: int, public_seed: bytes, chain_index: int
) -> Bytes32:
    """
    Advance a base-4 Winternitz hash chain by ``steps`` iterations from ``start``.
    """
    node = value
    for step in range(start, start + steps):
        node = sha256(
            public_seed + uint_to_bytes(Uint8(chain_index)) + uint_to_bytes(Uint8(step)) + node
        )
    return node
```

#### New `verify_pq_signature`

```python
def verify_pq_signature(pubkey: PQPubkey, signing_root: Root, signature: PQSignature) -> bool:
    """
    Verify a 2,200-byte leanXMSS Winternitz-Merkle signature against ``pubkey``.
    Unregistered validators (empty ``pubkey``) always fail verification.
    """
    if pubkey == PQPubkey():
        return False
    raw = bytes(signature)
    if len(raw) != int(PQ_SIGNATURE_SIZE):
        return False

    leaf_index = bytes_to_uint64(raw[0:8])
    if leaf_index >= Uint64(1) << PQ_MERKLE_TREE_HEIGHT:
        return False

    public_seed = raw[8:24]
    digits = compute_pq_wots_digits(public_seed, leaf_index, signing_root)
    endpoints: list[bytes] = []
    wots_offset = 24
    for i in range(int(PQ_WOTS_CHAINS)):
        chain_val = Bytes32(raw[wots_offset + 32 * i : wots_offset + 32 * (i + 1)])
        digit = digits[i]
        endpoints.append(compute_pq_wots_chain(chain_val, digit, 3 - digit, public_seed, i))

    node = sha256(public_seed + uint_to_bytes(leaf_index) + b"".join(endpoints))
    auth_offset = wots_offset + 32 * int(PQ_WOTS_CHAINS)
    for height in range(int(PQ_MERKLE_TREE_HEIGHT)):
        sibling = Bytes32(raw[auth_offset + 32 * height : auth_offset + 32 * (height + 1)])
        if (int(leaf_index) >> height) & 1 == 0:
            node = sha256(b"\x01" + node + sibling)
        else:
            node = sha256(b"\x01" + sibling + node)

    return PQPubkey(node) == pubkey
```

### Misc

#### Modified `get_max_effective_balance`

```python
def get_max_effective_balance(validator: Validator) -> Gwei:
    """
    Get max effective balance for ``validator`` (raised to 8,192 ETH for compounding validators).
    """
    if has_compounding_withdrawal_credential(validator):
        # [Modified in PQOrbit]
        return MAX_EFFECTIVE_BALANCE_PQ_ORBIT
    else:
        return MIN_ACTIVATION_BALANCE
```

### Beacon state accessors

#### New `get_core_and_orbit_indices`

```python
def get_core_and_orbit_indices(
    state: BeaconState, epoch: Epoch
) -> tuple[Sequence[ValidatorIndex], Sequence[ValidatorIndex], Uint64]:
    """
    Select the Core (top ``CORE_ATTESTER_CAP`` active validators by effective balance, with
    RANDAO-shuffled tie-breaking) and the Orbit (``ORBIT_ATTESTER_CAP`` validators sampled
    uniformly without replacement from the remaining active validator pool regardless of stake).
    """
    active_indices = get_active_validator_indices(state, epoch)
    if len(active_indices) == 0:
        return [], [], Uint64(0)

    seed = get_seed(state, epoch, DOMAIN_BEACON_ATTESTER)
    count = Uint64(len(active_indices))
    shuffled_active = [
        active_indices[compute_shuffled_index(Uint64(i), count, seed)]
        for i in range(len(active_indices))
    ]
    ranked = sorted(
        shuffled_active,
        key=lambda index: state.validators[index].effective_balance,
        reverse=True,
    )

    core_count = min(len(ranked), int(CORE_ATTESTER_CAP))
    core_indices = ranked[:core_count]
    non_core_pool = ranked[core_count:]

    if len(non_core_pool) == 0:
        return core_indices, [], Uint64(0)

    orbit_seed = sha256(seed + b"pq_orbit_uniform")
    pool_count = Uint64(len(non_core_pool))
    orbit_count = min(len(non_core_pool), int(ORBIT_ATTESTER_CAP))
    orbit_indices = [
        non_core_pool[compute_shuffled_index(Uint64(i), pool_count, orbit_seed)]
        for i in range(orbit_count)
    ]
    return core_indices, orbit_indices, pool_count
```

#### New `get_epoch_attester_indices`

```python
def get_epoch_attester_indices(state: BeaconState, epoch: Epoch) -> Sequence[ValidatorIndex]:
    """
    Return the sorted union of Core and sampled Orbit attesters for ``epoch``.
    """
    core_indices, orbit_indices, _ = get_core_and_orbit_indices(state, epoch)
    return sorted(list(core_indices) + list(orbit_indices))
```

#### New `get_orbit_reward_multiplier_fraction`

```python
def get_orbit_reward_multiplier_fraction(state: BeaconState, epoch: Epoch) -> tuple[Uint64, Uint64]:
    """
    Return ``(numerator, denominator)`` scaling factor ``N_pool / N_orbit`` for Orbit rewards and penalties.
    """
    _, orbit_indices, pool_count = get_core_and_orbit_indices(state, epoch)
    if len(orbit_indices) == 0:
        return Uint64(1), Uint64(1)
    return pool_count, Uint64(len(orbit_indices))
```

#### Modified `get_committee_count_per_slot`

```python
def get_committee_count_per_slot(state: BeaconState, epoch: Epoch) -> Uint64:
    """
    Return the number of committees in each slot for the given ``epoch``.
    """
    return max(
        Uint64(1),
        min(
            MAX_COMMITTEES_PER_SLOT,
            # [Modified in PQOrbit]
            Uint64(len(get_epoch_attester_indices(state, epoch)))
            // SLOTS_PER_EPOCH
            // TARGET_COMMITTEE_SIZE,
        ),
    )
```

#### Modified `get_beacon_committee`

```python
def get_beacon_committee(
    state: BeaconState, slot: Slot, index: CommitteeIndex
) -> Sequence[ValidatorIndex]:
    """
    Return the beacon committee at ``slot`` for ``index`` drawn from the epoch's Core + Orbit set.
    """
    epoch = compute_epoch_at_slot(slot)
    committees_per_slot = get_committee_count_per_slot(state, epoch)
    return compute_committee(
        # [Modified in PQOrbit]
        indices=get_epoch_attester_indices(state, epoch),
        seed=get_seed(state, epoch, DOMAIN_BEACON_ATTESTER),
        index=Uint64(slot % SLOTS_PER_EPOCH) * committees_per_slot + Uint64(index),
        count=committees_per_slot * SLOTS_PER_EPOCH,
    )
```

#### Modified `get_indexed_attestation`

```python
def get_indexed_attestation(state: BeaconState, attestation: Attestation) -> IndexedAttestation:
    """
    Return the indexed attestation corresponding to ``attestation``.
    """
    attesting_indices = get_attesting_indices(state, attestation)

    return IndexedAttestation(
        attesting_indices=AttestingIndices(data=sorted(attesting_indices)),
        data=attestation.data,
        # [Modified in PQOrbit]
        signatures=attestation.signatures,
    )
```

#### Modified `is_valid_indexed_attestation`

```python
def is_valid_indexed_attestation(
    state: BeaconState, indexed_attestation: IndexedAttestation
) -> bool:
    """
    Check that ``indexed_attestation`` is non-empty, has sorted unique indices, and carries a valid
    individual leanXMSS signature for every participating validator.
    """
    indices = indexed_attestation.attesting_indices
    if len(indices) == 0 or list(indices) != sorted(set(indices)):
        return False
    # [Modified in PQOrbit]
    if len(indexed_attestation.signatures) != len(indices):
        return False

    domain = get_domain(state, DOMAIN_BEACON_ATTESTER, indexed_attestation.data.target.epoch)
    signing_root = compute_signing_root(indexed_attestation.data, domain)
    for index, sig in zip(indices, indexed_attestation.signatures, strict=True):
        if not verify_pq_signature(state.validator_pq_pubkeys[index], signing_root, sig):
            return False
    return True
```

#### Modified `get_builder_payment_quorum_threshold`

```python
def get_builder_payment_quorum_threshold(state: BeaconState) -> Gwei:
    """
    Calculate the quorum threshold for builder payments from the epoch's selected attester balance.
    """
    # [Modified in PQOrbit]
    epoch_attesters = set(get_epoch_attester_indices(state, get_current_epoch(state)))
    per_slot_balance = get_total_balance(state, epoch_attesters) // Uint64(SLOTS_PER_EPOCH)
    quorum = per_slot_balance * BUILDER_PAYMENT_THRESHOLD_NUMERATOR
    return quorum // BUILDER_PAYMENT_THRESHOLD_DENOMINATOR
```

#### Modified `get_flag_index_deltas`

```python
def get_flag_index_deltas(
    state: BeaconState, flag_index: int
) -> tuple[Sequence[Gwei], Sequence[Gwei]]:
    """
    Return the reward and penalty deltas for ``flag_index``.
    Non-selected validators receive zero reward and zero penalty. Core attesters receive 1x
    rewards and penalties; sampled Orbit attesters have both rewards and penalties scaled by
    ``N_pool / N_orbit`` so expected yield matches Core attesters.
    """
    rewards = [Gwei(0)] * len(state.validators)
    penalties = [Gwei(0)] * len(state.validators)
    previous_epoch = get_previous_epoch(state)

    # [Modified in PQOrbit]
    core_indices, orbit_indices, _ = get_core_and_orbit_indices(state, previous_epoch)
    core_set = set(core_indices)
    orbit_set = set(orbit_indices)
    selected_set = core_set | orbit_set
    if len(selected_set) == 0:
        return rewards, penalties

    orbit_num, orbit_den = get_orbit_reward_multiplier_fraction(state, previous_epoch)
    unslashed_participating_indices = (
        get_unslashed_participating_indices(state, flag_index, previous_epoch) & selected_set
    )
    weight = PARTICIPATION_FLAG_WEIGHTS[flag_index]
    unslashed_participating_balance = get_total_balance(state, unslashed_participating_indices)
    unslashed_participating_increments = (
        unslashed_participating_balance // EFFECTIVE_BALANCE_INCREMENT
    )
    selected_increments = get_total_balance(state, selected_set) // EFFECTIVE_BALANCE_INCREMENT

    for index in get_eligible_validator_indices(state):
        if index not in selected_set:
            continue
        base_reward = get_base_reward(state, index)
        is_orbit = index in orbit_set
        if index in unslashed_participating_indices:
            if not is_in_inactivity_leak(state):
                reward_numerator = base_reward * weight * unslashed_participating_increments
                reward = reward_numerator // (selected_increments * WEIGHT_DENOMINATOR)
                if is_orbit:
                    reward = Gwei(reward * orbit_num // orbit_den)
                rewards[index] += reward
        elif flag_index != TIMELY_HEAD_FLAG_INDEX:
            penalty = base_reward * weight // WEIGHT_DENOMINATOR
            if is_orbit:
                penalty = Gwei(penalty * orbit_num // orbit_den)
            penalties[index] += penalty
    return rewards, penalties
```

#### Modified `get_inactivity_penalty_deltas`

```python
def get_inactivity_penalty_deltas(state: BeaconState) -> tuple[Sequence[Gwei], Sequence[Gwei]]:
    """
    Return inactivity penalty deltas for validators assigned attestation duties in ``previous_epoch``.
    """
    rewards = [Gwei(0)] * len(state.validators)
    penalties = [Gwei(0)] * len(state.validators)
    previous_epoch = get_previous_epoch(state)

    # [Modified in PQOrbit]
    core_indices, orbit_indices, _ = get_core_and_orbit_indices(state, previous_epoch)
    orbit_set = set(orbit_indices)
    selected_set = set(core_indices) | orbit_set
    orbit_num, orbit_den = get_orbit_reward_multiplier_fraction(state, previous_epoch)

    matching_target_indices = get_unslashed_participating_indices(
        state, TIMELY_TARGET_FLAG_INDEX, previous_epoch
    )
    for index in get_eligible_validator_indices(state):
        if index not in selected_set:
            continue
        if index not in matching_target_indices:
            penalty_numerator = (
                state.validators[index].effective_balance * state.inactivity_scores[index]
            )
            penalty_denominator = INACTIVITY_SCORE_BIAS * INACTIVITY_PENALTY_QUOTIENT_BELLATRIX
            penalty = penalty_numerator // penalty_denominator
            if index in orbit_set:
                penalty = Gwei(penalty * orbit_num // orbit_den)
            penalties[index] += penalty
    return rewards, penalties
```

### Beacon state mutators

#### Modified `add_validator_to_registry`

```python
def add_validator_to_registry(
    state: BeaconState, pubkey: BLSPubkey, withdrawal_credentials: Bytes32, amount: Gwei
) -> None:
    index = get_index_for_new_validator(state)
    validator = get_validator_from_deposit(pubkey, withdrawal_credentials, amount)
    set_or_append_list(state.validators, index, validator)
    set_or_append_list(state.balances, index, amount)
    set_or_append_list(state.previous_epoch_participation, index, ParticipationFlags(0b0000_0000))
    set_or_append_list(state.current_epoch_participation, index, ParticipationFlags(0b0000_0000))
    set_or_append_list(state.inactivity_scores, index, Uint64(0))
    # [New in PQOrbit]
    set_or_append_list(state.validator_pq_pubkeys, index, PQPubkey())
```

## Beacon chain state transition function

### Epoch processing

#### Modified `process_justification_and_finalization`

```python
def process_justification_and_finalization(state: BeaconState) -> None:
    if get_current_epoch(state) <= GENESIS_EPOCH + 1:
        return
    previous_epoch = get_previous_epoch(state)
    current_epoch = get_current_epoch(state)

    # [Modified in PQOrbit]
    previous_selected = set(get_epoch_attester_indices(state, previous_epoch))
    current_selected = set(get_epoch_attester_indices(state, current_epoch))
    previous_indices = (
        get_unslashed_participating_indices(state, TIMELY_TARGET_FLAG_INDEX, previous_epoch)
        & previous_selected
    )
    current_indices = (
        get_unslashed_participating_indices(state, TIMELY_TARGET_FLAG_INDEX, current_epoch)
        & current_selected
    )
    previous_attester_balance = get_total_balance(state, previous_selected)
    current_attester_balance = get_total_balance(state, current_selected)
    previous_target_balance = get_total_balance(state, previous_indices)
    current_target_balance = get_total_balance(state, current_indices)
    weigh_justification_and_finalization_pq_orbit(
        state,
        previous_attester_balance,
        current_attester_balance,
        previous_target_balance,
        current_target_balance,
    )
```

#### New `weigh_justification_and_finalization_pq_orbit`

```python
def weigh_justification_and_finalization_pq_orbit(
    state: BeaconState,
    previous_attester_balance: Gwei,
    current_attester_balance: Gwei,
    previous_epoch_target_balance: Gwei,
    current_epoch_target_balance: Gwei,
) -> None:
    previous_epoch = get_previous_epoch(state)
    current_epoch = get_current_epoch(state)
    old_previous_justified_checkpoint = state.previous_justified_checkpoint
    old_current_justified_checkpoint = state.current_justified_checkpoint

    state.previous_justified_checkpoint = state.current_justified_checkpoint
    state.justification_bits[1:] = state.justification_bits[: JUSTIFICATION_BITS_LENGTH - 1]
    state.justification_bits[0] = Boolean(False)
    if previous_epoch_target_balance * 3 >= previous_attester_balance * 2:
        state.current_justified_checkpoint = Checkpoint(
            epoch=previous_epoch, root=get_block_root(state, previous_epoch)
        )
        state.justification_bits[1] = Boolean(True)
    if current_epoch_target_balance * 3 >= current_attester_balance * 2:
        state.current_justified_checkpoint = Checkpoint(
            epoch=current_epoch, root=get_block_root(state, current_epoch)
        )
        state.justification_bits[0] = Boolean(True)

    bits = state.justification_bits
    if all(bits[1:4]) and old_previous_justified_checkpoint.epoch + 3 == current_epoch:
        state.finalized_checkpoint = old_previous_justified_checkpoint
    if all(bits[1:3]) and old_previous_justified_checkpoint.epoch + 2 == current_epoch:
        state.finalized_checkpoint = old_previous_justified_checkpoint
    if all(bits[0:3]) and old_current_justified_checkpoint.epoch + 2 == current_epoch:
        state.finalized_checkpoint = old_current_justified_checkpoint
    if all(bits[0:2]) and old_current_justified_checkpoint.epoch + 1 == current_epoch:
        state.finalized_checkpoint = old_current_justified_checkpoint
```

#### Modified `process_inactivity_updates`

```python
def process_inactivity_updates(state: BeaconState) -> None:
    if get_current_epoch(state) == GENESIS_EPOCH:
        return

    # [Modified in PQOrbit]
    previous_epoch = get_previous_epoch(state)
    selected_set = set(get_epoch_attester_indices(state, previous_epoch))
    participating = get_unslashed_participating_indices(
        state, TIMELY_TARGET_FLAG_INDEX, previous_epoch
    )
    for index in get_eligible_validator_indices(state):
        if index in selected_set:
            if index in participating:
                state.inactivity_scores[index] = saturating_sub(state.inactivity_scores[index], 1)
            else:
                state.inactivity_scores[index] += INACTIVITY_SCORE_BIAS
        if not is_in_inactivity_leak(state):
            state.inactivity_scores[index] = saturating_sub(
                state.inactivity_scores[index], INACTIVITY_SCORE_RECOVERY_RATE
            )
```

### Block processing

#### Block header

##### Modified `verify_block_signature`

```python
def verify_block_signature(state: BeaconState, signed_block: SignedBeaconBlock) -> bool:
    # [Modified in PQOrbit]
    proposer_pubkey = state.validator_pq_pubkeys[signed_block.message.proposer_index]
    signing_root = compute_signing_root(
        signed_block.message, get_domain(state, DOMAIN_BEACON_PROPOSER)
    )
    return verify_pq_signature(proposer_pubkey, signing_root, signed_block.signature)
```

#### RANDAO

##### Modified `process_randao`

```python
def process_randao(state: BeaconState, body: BeaconBlockBody) -> None:
    epoch = get_current_epoch(state)
    # [Modified in PQOrbit]
    proposer_index = get_beacon_proposer_index(state)
    proposer_pubkey = state.validator_pq_pubkeys[proposer_index]
    signing_root = compute_signing_root(epoch, get_domain(state, DOMAIN_RANDAO))
    assert verify_pq_signature(proposer_pubkey, signing_root, body.randao_reveal)
    mix = xor(get_randao_mix(state, epoch), sha256(body.randao_reveal))
    state.randao_mixes[epoch % EPOCHS_PER_HISTORICAL_VECTOR] = mix
```

#### Operations

##### Modified `process_operations`

```python
def process_operations(
    state: BeaconState,
    body: BeaconBlockBody,
    parent_slot: Slot,
) -> None:
    # [New in PQOrbit]
    # Enforce per-block unaggregated PQ signature cap (~2.2 MB on mainnet)
    total_attestation_signatures = sum(len(att.signatures) for att in body.attestations)
    assert total_attestation_signatures <= int(MAX_ATTESTATION_SIGNATURES_PER_BLOCK)

    def for_ops(operations: Sequence[Any], fn: Callable[..., None], *args: Any) -> None:
        for operation in operations:
            fn(state, operation, *args)

    for_ops(body.proposer_slashings, process_proposer_slashing)
    for_ops(body.attester_slashings, process_attester_slashing)
    for_ops(body.attestations, process_attestation, parent_slot)
    for_ops(body.voluntary_exits, process_voluntary_exit)
    for_ops(body.bls_to_execution_changes, process_bls_to_execution_change)
    for_ops(body.payload_attestations, process_payload_attestation)
```

##### Modified `process_attestation`

```python
def process_attestation(
    state: BeaconState,
    attestation: Attestation,
    parent_slot: Slot,
) -> None:
    data = attestation.data
    assert data.target.epoch in (get_previous_epoch(state), get_current_epoch(state))
    assert data.target.epoch == compute_epoch_at_slot(data.slot)
    assert data.slot + MIN_ATTESTATION_INCLUSION_DELAY <= state.slot

    assert data.index < 2
    committee_indices = get_committee_indices(attestation.committee_bits)
    committee_offset = 0
    for committee_index in committee_indices:
        assert committee_index < get_committee_count_per_slot(state, data.target.epoch)
        committee = get_beacon_committee(state, data.slot, committee_index)
        committee_attesters = {
            attester_index
            for index, attester_index in enumerate(committee)
            if attestation.aggregation_bits[committee_offset + index]
        }
        assert len(committee_attesters) > 0
        committee_offset += len(committee)

    assert len(attestation.aggregation_bits) == committee_offset

    participation_flag_indices = get_attestation_participation_flag_indices(
        state, data, state.slot - data.slot, parent_slot
    )

    # [Modified in PQOrbit]
    assert is_valid_indexed_attestation(state, get_indexed_attestation(state, attestation))

    if data.target.epoch == get_current_epoch(state):
        current_epoch_target = True
        epoch_participation = state.current_epoch_participation
        payment = state.builder_pending_payments[SLOTS_PER_EPOCH + data.slot % SLOTS_PER_EPOCH]
    else:
        current_epoch_target = False
        epoch_participation = state.previous_epoch_participation
        payment = state.builder_pending_payments[data.slot % SLOTS_PER_EPOCH]

    proposer_reward_numerator = 0
    for index in get_attesting_indices(state, attestation):
        had_no_participation = epoch_participation[index] == 0b0000_0000
        will_set_new_flag = False

        for flag_index, weight in enumerate(PARTICIPATION_FLAG_WEIGHTS):
            if flag_index in participation_flag_indices and not has_flag(
                epoch_participation[index], flag_index
            ):
                epoch_participation[index] = add_flag(epoch_participation[index], flag_index)
                proposer_reward_numerator += get_base_reward(state, index) * weight
                will_set_new_flag = True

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

    if current_epoch_target:
        state.builder_pending_payments[SLOTS_PER_EPOCH + data.slot % SLOTS_PER_EPOCH] = payment
    else:
        state.builder_pending_payments[data.slot % SLOTS_PER_EPOCH] = payment
```

##### Modified `process_validator_pq_registration_request`

*Note*: Under baseline PQ-Orbit, PQ keys for existing validators must be in
place before the fork (`upgrade_to_pq_orbit`). Post-fork PQ registration is only
accepted for newly deposited pending validators
(`activation_epoch == FAR_FUTURE_EPOCH`) that have not yet entered the active
set.

```python
def process_validator_pq_registration_request(
    state: BeaconState, request: ValidatorPQRegistrationRequest
) -> None:
    validator_pubkeys = [validator.pubkey for validator in state.validators]
    if request.validator_pubkey not in validator_pubkeys:
        return
    validator_index = ValidatorIndex(validator_pubkeys.index(request.validator_pubkey))
    validator = state.validators[validator_index]

    # [Modified in PQOrbit]
    # Baseline PQ-Orbit requires existing active validators to preregister before the fork
    if validator.activation_epoch != FAR_FUTURE_EPOCH:
        return

    if validator.exit_epoch != FAR_FUTURE_EPOCH:
        return
    if not has_execution_withdrawal_credential(validator):
        return
    if validator.withdrawal_credentials[12:] != request.source_address:
        return
    if PQPubkey(request.pq_data[:32]) == PQPubkey():
        return

    for idx, existing_pk in enumerate(state.validator_pq_pubkeys):
        if idx != int(validator_index) and existing_pk == PQPubkey(request.pq_data[:32]):
            return

    state.validator_pq_pubkeys[validator_index] = PQPubkey(request.pq_data[:32])
```
