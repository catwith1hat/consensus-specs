# PQ-Orbit -- The Beacon Chain

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Custom types](#custom-types)
- [Types](#types)
  - [New `PQSignature`](#new-pqsignature)
  - [New `PQAttestationSignatures`](#new-pqattestationsignatures)
  - [New `ValidatorPQPubkeys`](#new-validatorpqpubkeys)
  - [New `ValidatorPQActivationEpochs`](#new-validatorpqactivationepochs)
  - [New `OrbitMissedStreaks`](#new-orbitmissedstreaks)
  - [New `ValidatorSlashMultipliers`](#new-validatorslashmultipliers)
  - [Modified `Attestations`](#modified-attestations)
- [Presets](#presets)
  - [Gwei values](#gwei-values)
  - [Attester selection and solo-friendly protections](#attester-selection-and-solo-friendly-protections)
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
  - [Predicates](#predicates)
    - [New `is_pq_active_validator`](#new-is_pq_active_validator)
  - [Misc](#misc)
    - [Modified `get_max_effective_balance`](#modified-get_max_effective_balance)
  - [Beacon state accessors](#beacon-state-accessors)
    - [New `get_pq_active_validator_indices`](#new-get_pq_active_validator_indices)
    - [Modified `get_beacon_proposer_indices`](#modified-get_beacon_proposer_indices)
    - [New `get_core_and_orbit_indices`](#new-get_core_and_orbit_indices)
    - [New `get_epoch_attester_indices`](#new-get_epoch_attester_indices)
    - [New `get_attester_reward_multiplier`](#new-get_attester_reward_multiplier)
    - [New `get_orbit_penalty_multiplier`](#new-get_orbit_penalty_multiplier)
    - [Modified `get_committee_count_per_slot`](#modified-get_committee_count_per_slot)
    - [Modified `get_beacon_committee`](#modified-get_beacon_committee)
    - [Modified `get_indexed_attestation`](#modified-get_indexed_attestation)
    - [Modified `is_valid_indexed_attestation`](#modified-is_valid_indexed_attestation)
    - [Modified `get_builder_payment_quorum_threshold`](#modified-get_builder_payment_quorum_threshold)
    - [Modified `get_flag_index_deltas`](#modified-get_flag_index_deltas)
    - [Modified `get_inactivity_penalty_deltas`](#modified-get_inactivity_penalty_deltas)
  - [Beacon state mutators](#beacon-state-mutators)
    - [Modified `add_validator_to_registry`](#modified-add_validator_to_registry)
    - [Modified `slash_validator`](#modified-slash_validator)
- [Beacon chain state transition function](#beacon-chain-state-transition-function)
  - [Epoch processing](#epoch-processing)
    - [Modified `process_epoch`](#modified-process_epoch)
    - [Modified `process_justification_and_finalization`](#modified-process_justification_and_finalization)
    - [New `weigh_justification_and_finalization_pq_orbit`](#new-weigh_justification_and_finalization_pq_orbit)
    - [New `process_orbit_streak_updates`](#new-process_orbit_streak_updates)
    - [Modified `process_inactivity_updates`](#modified-process_inactivity_updates)
    - [Modified `process_slashings`](#modified-process_slashings)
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

Solo-Friendly PQ-Orbit transitions Gasper consensus signatures from BLS to
post-quantum hash-based `leanXMSS` signatures (~2.2 KB each) without relying on
`leanVM`, while incorporating protocol protections for home and solo stakers:

1. **Zero-penalty hibernation & post-fork `0x01`/`0x02` activation**: Validators
   without a preregistered PQ key enter a paused hibernation state (0% reward,
   0% offline penalty, excluded from committees and proposer selection so slots
   are never bricked) and can activate post-fork via their execution withdrawal
   address (`compute_activation_exit_epoch` lookahead).
2. **Smooth stake-proportional systematic Orbit (`Orbit-Proper`)**: After
   assigning the top `CORE_ATTESTER_CAP` validators, remaining PQ-active
   validators are sampled without replacement with exact probability $p_i =
   \\min(1, \\text{EB}_i \\cdot N_{\\text{orbit}} / S\_{\\text{pool}})$ via
   Madow systematic quota sampling and paid exact inverse-probability rewards,
   eliminating the sub-Core consolidation variance paradox.
3. **Proposer inclusion reward parity & Orbit block-space reserve**: Proposer
   attestation-inclusion rewards are scaled by the attester's Orbit duty
   multiplier so 32 ETH Orbit signatures carry economic parity per byte with
   Core signatures, backed by `ORBIT_SIGNATURE_RESERVE_PER_BLOCK`.
4. **Streak-smoothed Orbit offline penalties**: Isolated missed Orbit duties
   (`streak == 1`) incur only a `1x` unscaled base penalty, ramping over
   `ORBIT_PENALTY_RAMP_DUTIES` consecutive misses to the full scaled penalty.
5. **Duty-scaled slashing parity**: Slashing penalties and correlation weights
   scale with the validator's duty multiplier, closing the whale deconsolidation
   slashing shelter without imposing any Orbit APR "consolidation tax".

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
    Active post-quantum public keys indexed by validator index (empty Bytes32 if hibernated).
    """

    LIMIT = None
```

### New `ValidatorPQActivationEpochs`

```python
class ValidatorPQActivationEpochs(ProgressiveList[Epoch]):
    """
    Epoch at which each validator's registered PQ key becomes eligible for consensus duties.
    """

    LIMIT = None
```

### New `OrbitMissedStreaks`

```python
class OrbitMissedStreaks(ProgressiveList[Uint8]):
    """
    Consecutive missed sampled Orbit duties per validator for streak-smoothed penalty ramping.
    """

    LIMIT = None
```

### New `ValidatorSlashMultipliers`

```python
class ValidatorSlashMultipliers(ProgressiveList[Uint16]):
    """
    Recorded duty multiplier at slash time for proportional slashing parity.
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

### Attester selection and solo-friendly protections

| Name                                   | Value                         |
| -------------------------------------- | ----------------------------- |
| `CORE_ATTESTER_CAP`                    | `Uint64(7 * 2**10)` (= 7,168) |
| `ORBIT_ATTESTER_CAP`                   | `Uint64(3 * 2**10)` (= 3,072) |
| `ORBIT_PENALTY_RAMP_DUTIES`            | `Uint64(6)`                   |
| `MAX_PROPOSER_BOOST_COMMITTEE_PERCENT` | `Uint64(60)`                  |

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
| `ORBIT_SIGNATURE_RESERVE_PER_BLOCK`    | `Uint64(2**7)` (= 128)    |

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
    ACTIVE_FIELDS = active_fields(width=52, gaps=(8, 9, 10, 28))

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
    # [New in PQOrbit]
    validator_pq_activation_epochs: ValidatorPQActivationEpochs
    # [New in PQOrbit]
    orbit_missed_streaks: OrbitMissedStreaks
    # [New in PQOrbit]
    validator_slash_multipliers: ValidatorSlashMultipliers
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
    Unregistered/hibernated validators (empty ``pubkey``) always fail verification.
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

### Predicates

#### New `is_pq_active_validator`

```python
def is_pq_active_validator(state: BeaconState, index: ValidatorIndex, epoch: Epoch) -> bool:
    """
    Check whether ``index`` is active at ``epoch`` and has an activated PQ public key.
    Unregistered validators remain in zero-penalty hibernation until their PQ key activates.
    """
    if not is_active_validator(state.validators[index], epoch):
        return False
    if index >= len(state.validator_pq_pubkeys) or state.validator_pq_pubkeys[index] == PQPubkey():
        return False
    if index < len(state.validator_pq_activation_epochs):
        return state.validator_pq_activation_epochs[index] <= epoch
    return True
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

#### New `get_pq_active_validator_indices`

```python
def get_pq_active_validator_indices(state: BeaconState, epoch: Epoch) -> Sequence[ValidatorIndex]:
    """
    Return active validator indices that have an activated PQ key at ``epoch``.
    Falls back to all active validators only if no validator has registered a PQ key yet.
    """
    active = get_active_validator_indices(state, epoch)
    pq_active = [index for index in active if is_pq_active_validator(state, index, epoch)]
    if len(pq_active) == 0:
        return active
    return pq_active
```

#### Modified `get_beacon_proposer_indices`

```python
def get_beacon_proposer_indices(state: BeaconState, epoch: Epoch) -> ProposerIndices:
    """
    Sample block proposers exclusively from PQ-active unslashed validators so hibernated
    unregistered validators never brick slots.
    """
    # [Modified in PQOrbit]
    indices = [
        index
        for index in get_pq_active_validator_indices(state, epoch)
        if not state.validators[index].slashed
    ]
    if len(indices) == 0:
        indices = [
            index
            for index in get_active_validator_indices(state, epoch)
            if not state.validators[index].slashed
        ]
    seed = get_seed(state, epoch, DOMAIN_BEACON_PROPOSER)
    return compute_proposer_indices(state, epoch, seed, indices)
```

#### New `get_core_and_orbit_indices`

```python
def get_core_and_orbit_indices(
    state: BeaconState, epoch: Epoch
) -> tuple[Sequence[ValidatorIndex], Sequence[ValidatorIndex], Gwei]:
    """
    Select Core attesters and stake-proportional systematic Orbit attesters (Madow PPS without
    replacement) from PQ-active validators:
    1. Top ``CORE_ATTESTER_CAP`` validators by effective balance enter the Core, plus any
       remaining validator whose effective balance exceeds ``pool_total_eb / orbit_rem`` so that
       every Orbit validator strictly satisfies ``p_i < 1``.
    2. Exactly ``orbit_rem`` distinct Orbit validators are sampled without replacement with exact
       inclusion probability ``p_i = EB_i * orbit_rem / pool_total_eb``.
    """
    pq_active = get_pq_active_validator_indices(state, epoch)
    if len(pq_active) == 0:
        return [], [], Gwei(0)

    seed = get_seed(state, epoch, DOMAIN_BEACON_ATTESTER)
    count = Uint64(len(pq_active))
    shuffled_active = [
        pq_active[compute_shuffled_index(Uint64(i), count, seed)] for i in range(len(pq_active))
    ]
    ranked = sorted(
        shuffled_active,
        key=lambda index: state.validators[index].effective_balance,
        reverse=True,
    )

    core_count = min(len(ranked), int(CORE_ATTESTER_CAP))
    core_list = list(ranked[:core_count])
    pool = list(ranked[core_count:])

    if len(pool) == 0:
        return core_list, [], Gwei(0)

    orbit_rem = min(len(pool), int(ORBIT_ATTESTER_CAP))
    if orbit_rem == len(pool):
        return core_list + pool, [], Gwei(0)

    # Promote any pool validator with EB_i * orbit_rem >= pool_total_eb to deterministic Core
    pool_total_eb = sum(int(state.validators[i].effective_balance) for i in pool)
    while len(pool) > 0 and orbit_rem > 0:
        top_eb = int(state.validators[pool[0]].effective_balance)
        if top_eb == 0 or top_eb * orbit_rem < pool_total_eb:
            break
        promoted = pool.pop(0)
        core_list.append(promoted)
        pool_total_eb -= top_eb
        orbit_rem -= 1

    if len(pool) == 0 or orbit_rem == 0 or pool_total_eb == 0:
        return core_list, [], Gwei(0)

    orbit_seed = sha256(seed + b"pq_orbit_smooth_pps")
    pool_len = Uint64(len(pool))
    shuffled_pool = [
        pool[compute_shuffled_index(Uint64(i), pool_len, orbit_seed)] for i in range(len(pool))
    ]

    offset_digest = sha256(orbit_seed + b"pps_offset")
    offset = int.from_bytes(offset_digest, "little") % pool_total_eb

    orbit_indices: list[ValidatorIndex] = []
    cumulative = 0
    grid_k = 0
    target_grid = offset
    for idx in shuffled_pool:
        eb = int(state.validators[idx].effective_balance)
        if eb == 0:
            continue
        next_cumulative = cumulative + eb * orbit_rem
        if cumulative <= target_grid < next_cumulative:
            orbit_indices.append(idx)
            grid_k += 1
            if grid_k == orbit_rem:
                break
            target_grid = offset + grid_k * pool_total_eb
        cumulative = next_cumulative

    return core_list, orbit_indices, Gwei(pool_total_eb)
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

#### New `get_attester_reward_multiplier`

```python
def get_attester_reward_multiplier(
    state: BeaconState, epoch: Epoch, index: ValidatorIndex
) -> tuple[Uint64, Uint64]:
    """
    Return exact ``(numerator, denominator)`` inverse-probability reward multiplier for ``index``.
    Core validators return ``(1, 1)``; sampled Orbit validators return
    ``(pool_total_eb, EB_i * len(orbit_indices))`` so expected yield per ETH matches Core.
    """
    _, orbit_indices, pool_total_eb = get_core_and_orbit_indices(state, epoch)
    if index not in set(orbit_indices) or len(orbit_indices) == 0 or pool_total_eb == Gwei(0):
        return Uint64(1), Uint64(1)
    eb = state.validators[index].effective_balance
    if eb == Gwei(0):
        return Uint64(1), Uint64(1)
    return Uint64(pool_total_eb), Uint64(eb) * Uint64(len(orbit_indices))
```

#### New `get_orbit_penalty_multiplier`

```python
def get_orbit_penalty_multiplier(
    state: BeaconState, epoch: Epoch, index: ValidatorIndex
) -> tuple[Uint64, Uint64]:
    """
    Return leaky-bucket streak-smoothed offline penalty multiplier ``(numerator, denominator)``.
    An isolated missed Orbit duty from a healthy node (``streak <= 2`` after ``+2`` increment)
    incurs a 1x base penalty; chronic downtime drifts ``streak`` to ``ORBIT_PENALTY_RAMP_DUTIES``
    and pays the full inverse-probability scaled penalty.
    """
    mul_num, mul_den = get_attester_reward_multiplier(state, epoch, index)
    if mul_num <= mul_den:
        return Uint64(1), Uint64(1)

    streak = 2
    if index < len(state.orbit_missed_streaks):
        streak = max(2, int(state.orbit_missed_streaks[index]))

    ramp = max(3, int(ORBIT_PENALTY_RAMP_DUTIES))
    if streak <= 2:
        return Uint64(1), Uint64(1)
    if streak >= ramp:
        return mul_num, mul_den

    interp_num = int(mul_den) * (ramp - streak) + int(mul_num) * (streak - 2)
    interp_den = int(mul_den) * (ramp - 2)
    return Uint64(interp_num), Uint64(interp_den)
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
    Return reward and penalty deltas for ``flag_index`` using single-division Uint256 precision
    for stake-proportional Orbit rewards and streak-smoothed Orbit offline penalties.
    Hibernated and unselected Orbit validators receive zero reward and zero penalty.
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
        if index in unslashed_participating_indices:
            if not is_in_inactivity_leak(state):
                mul_num, mul_den = get_attester_reward_multiplier(state, previous_epoch, index)
                num = (
                    Uint256(base_reward)
                    * Uint256(weight)
                    * Uint256(unslashed_participating_increments)
                    * Uint256(mul_num)
                )
                den = Uint256(selected_increments) * Uint256(WEIGHT_DENOMINATOR) * Uint256(mul_den)
                rewards[index] += Gwei(num // den)
        elif flag_index != TIMELY_HEAD_FLAG_INDEX:
            pen_num, pen_den = get_orbit_penalty_multiplier(state, previous_epoch, index)
            p_num = Uint256(base_reward) * Uint256(weight) * Uint256(pen_num)
            p_den = Uint256(WEIGHT_DENOMINATOR) * Uint256(pen_den)
            penalties[index] += Gwei(p_num // p_den)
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
    selected_set = set(core_indices) | set(orbit_indices)

    matching_target_indices = get_unslashed_participating_indices(
        state, TIMELY_TARGET_FLAG_INDEX, previous_epoch
    )
    for index in get_eligible_validator_indices(state):
        if index not in selected_set:
            continue
        if index not in matching_target_indices:
            pen_num, pen_den = get_orbit_penalty_multiplier(state, previous_epoch, index)
            penalty_numerator = (
                Uint256(state.validators[index].effective_balance)
                * Uint256(state.inactivity_scores[index])
                * Uint256(pen_num)
            )
            penalty_denominator = (
                Uint256(INACTIVITY_SCORE_BIAS)
                * Uint256(INACTIVITY_PENALTY_QUOTIENT_BELLATRIX)
                * Uint256(pen_den)
            )
            penalties[index] += Gwei(penalty_numerator // penalty_denominator)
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
    set_or_append_list(state.validator_pq_activation_epochs, index, FAR_FUTURE_EPOCH)
    set_or_append_list(state.orbit_missed_streaks, index, Uint8(0))
    set_or_append_list(state.validator_slash_multipliers, index, Uint16(1))
```

#### Modified `slash_validator`

```python
def slash_validator(
    state: BeaconState,
    slashed_index: ValidatorIndex,
    whistleblower_index: ValidatorIndex | None = None,
) -> None:
    """
    Slash ``slashed_index`` with duty-scaled penalty parity so splitting large stake across the
    Orbit yields no single-epoch slashing shelter relative to consolidating into the Core.
    """
    epoch = get_current_epoch(state)
    # [New in PQOrbit]
    mul_num, mul_den = get_attester_reward_multiplier(state, epoch, slashed_index)
    slash_mult = max(1, int(Uint256(mul_num) // Uint256(mul_den)))
    if slashed_index < len(state.validator_slash_multipliers):
        state.validator_slash_multipliers[slashed_index] = Uint16(min(65535, slash_mult))

    initiate_validator_exit(state, slashed_index)
    validator = state.validators[slashed_index]
    validator.slashed = Boolean(True)
    validator.withdrawable_epoch = max(
        validator.withdrawable_epoch, epoch + EPOCHS_PER_SLASHINGS_VECTOR
    )

    scaled_slash_weight = min(
        Gwei(Uint256(validator.effective_balance) * Uint256(mul_num) // Uint256(mul_den)),
        MAX_EFFECTIVE_BALANCE_PQ_ORBIT,
    )
    state.slashings[epoch % EPOCHS_PER_SLASHINGS_VECTOR] += scaled_slash_weight

    base_penalty = validator.effective_balance // MIN_SLASHING_PENALTY_QUOTIENT_ELECTRA
    slashing_penalty = min(
        Gwei(Uint256(base_penalty) * Uint256(mul_num) // Uint256(mul_den)),
        validator.effective_balance,
    )
    decrease_balance(state, slashed_index, slashing_penalty)

    proposer_index = get_beacon_proposer_index(state)
    if whistleblower_index is None:
        whistleblower_index = proposer_index
    whistleblower_reward = min(
        Gwei(
            Uint256(validator.effective_balance // WHISTLEBLOWER_REWARD_QUOTIENT_ELECTRA)
            * Uint256(mul_num)
            // Uint256(mul_den)
        ),
        validator.effective_balance // Uint64(32),
    )
    proposer_reward = whistleblower_reward * PROPOSER_WEIGHT // WEIGHT_DENOMINATOR
    increase_balance(state, proposer_index, proposer_reward)
    increase_balance(state, whistleblower_index, whistleblower_reward - proposer_reward)

    for payment_index, payment in enumerate(state.builder_pending_payments):
        if payment.proposer_index == slashed_index:
            state.builder_pending_payments[payment_index] = BuilderPendingPayment.empty()
```

## Beacon chain state transition function

### Epoch processing

#### Modified `process_epoch`

```python
def process_epoch(state: BeaconState) -> None:
    process_justification_and_finalization(state)
    # [New in PQOrbit]
    process_orbit_streak_updates(state)
    process_inactivity_updates(state)
    process_rewards_and_penalties(state)
    process_registry_updates(state)
    process_slashings(state)
    process_pending_deposits(state)
    process_pending_consolidations(state)
    process_builder_pending_payments(state)
    process_effective_balance_updates(state)
    process_slashings_reset(state)
    process_randao_mixes_reset(state)
    process_historical_summaries_update(state)
    process_participation_flag_updates(state)
    process_sync_committee_updates(state)
    process_proposer_lookahead(state)
    process_ptc_window(state)
```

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

#### New `process_orbit_streak_updates`

```python
def process_orbit_streak_updates(state: BeaconState) -> None:
    """
    Update leaky-bucket missed-duty scores (``-1`` on timely target hit, ``+2`` on miss) for
    validators sampled into ``previous_epoch``'s Orbit.
    """
    if get_current_epoch(state) == GENESIS_EPOCH:
        return

    previous_epoch = get_previous_epoch(state)
    _, orbit_indices, _ = get_core_and_orbit_indices(state, previous_epoch)
    participating_target = get_unslashed_participating_indices(
        state, TIMELY_TARGET_FLAG_INDEX, previous_epoch
    )
    for index in orbit_indices:
        current_streak = int(state.orbit_missed_streaks[index])
        if index in participating_target:
            state.orbit_missed_streaks[index] = Uint8(max(0, current_streak - 1))
        else:
            state.orbit_missed_streaks[index] = Uint8(min(255, current_streak + 2))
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

#### Modified `process_slashings`

```python
def process_slashings(state: BeaconState) -> None:
    epoch = get_current_epoch(state)
    total_balance = get_total_active_balance(state)
    adjusted_total_slashing_balance = min(
        Gwei(sum(state.slashings)) * PROPORTIONAL_SLASHING_MULTIPLIER_BELLATRIX, total_balance
    )
    increment = EFFECTIVE_BALANCE_INCREMENT
    penalty_per_effective_balance_increment = adjusted_total_slashing_balance // (
        total_balance // increment
    )
    for index, validator in enumerate(state.validators):
        if (
            validator.slashed
            and epoch + EPOCHS_PER_SLASHINGS_VECTOR // 2 == validator.withdrawable_epoch
        ):
            effective_balance_increments = validator.effective_balance // increment
            # [Modified in PQOrbit]
            slash_mult = Uint64(state.validator_slash_multipliers[index])
            penalty = min(
                validator.effective_balance,
                Gwei(
                    Uint256(penalty_per_effective_balance_increment)
                    * Uint256(effective_balance_increments)
                    * Uint256(slash_mult)
                ),
            )
            decrease_balance(state, ValidatorIndex(index), penalty)
```

### Block processing

#### Block header

##### Modified `verify_block_signature`

```python
def verify_block_signature(state: BeaconState, signed_block: SignedBeaconBlock) -> bool:
    # [Modified in PQOrbit]
    proposer_index = signed_block.message.proposer_index
    epoch = compute_epoch_at_slot(signed_block.message.slot)
    if not is_pq_active_validator(state, proposer_index, epoch):
        return False
    proposer_pubkey = state.validator_pq_pubkeys[proposer_index]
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
    assert is_pq_active_validator(state, proposer_index, epoch)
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
    # Enforce both the total block signature cap and the dedicated Orbit signature reserve
    total_attestation_signatures = 0
    core_attestation_signatures = 0
    core_by_epoch: dict[Epoch, set[ValidatorIndex]] = {}
    for att in body.attestations:
        total_attestation_signatures += len(att.signatures)
        target_epoch = att.data.target.epoch
        if target_epoch not in core_by_epoch:
            core_indices, _, _ = get_core_and_orbit_indices(state, target_epoch)
            core_by_epoch[target_epoch] = set(core_indices)
        attesters = get_attesting_indices(state, att)
        core_attestation_signatures += sum(
            1 for idx in attesters if idx in core_by_epoch[target_epoch]
        )

    assert total_attestation_signatures <= int(MAX_ATTESTATION_SIGNATURES_PER_BLOCK)
    max_core_signatures = int(MAX_ATTESTATION_SIGNATURES_PER_BLOCK) - int(
        ORBIT_SIGNATURE_RESERVE_PER_BLOCK
    )
    assert core_attestation_signatures <= max_core_signatures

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

    proposer_reward_numerator = Uint256(0)
    for index in get_attesting_indices(state, attestation):
        had_no_participation = epoch_participation[index] == 0b0000_0000
        will_set_new_flag = False
        # [New in PQOrbit]
        # Scale proposer inclusion reward by Orbit duty multiplier so solo Orbit signatures
        # compete on equal reward-per-byte terms with Core signatures
        mul_num, mul_den = get_attester_reward_multiplier(state, data.target.epoch, index)

        for flag_index, weight in enumerate(PARTICIPATION_FLAG_WEIGHTS):
            if flag_index in participation_flag_indices and not has_flag(
                epoch_participation[index], flag_index
            ):
                epoch_participation[index] = add_flag(epoch_participation[index], flag_index)
                proposer_reward_numerator += (
                    Uint256(get_base_reward(state, index))
                    * Uint256(weight)
                    * Uint256(mul_num)
                    // Uint256(mul_den)
                )
                will_set_new_flag = True

        if (
            will_set_new_flag
            and had_no_participation
            and is_attestation_same_slot(state, data)
            and payment.withdrawal.amount > 0
        ):
            payment.weight += state.validators[index].effective_balance

    proposer_reward_denominator = Uint256(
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

*Note*: Authenticated strictly by the validator's `0x01`/`0x02` execution
withdrawal address (`request.source_address`), post-fork PQ registration wakes
hibernated validators at
`compute_activation_exit_epoch(get_current_epoch(state))` without mutating
active lookahead committees. If a validator registers the same PQ public key as
an existing active validator sharing the same execution withdrawal address,
consolidation into that target validator is initiated.

```python
def process_validator_pq_registration_request(
    state: BeaconState, request: ValidatorPQRegistrationRequest
) -> None:
    validator_pubkeys = [validator.pubkey for validator in state.validators]
    if request.validator_pubkey not in validator_pubkeys:
        return
    validator_index = ValidatorIndex(validator_pubkeys.index(request.validator_pubkey))
    validator = state.validators[validator_index]

    if validator.exit_epoch != FAR_FUTURE_EPOCH or validator.slashed:
        return
    if not has_execution_withdrawal_credential(validator):
        return
    if validator.withdrawal_credentials[12:] != request.source_address:
        return

    new_pq_pubkey = PQPubkey(request.pq_data[:32])
    if new_pq_pubkey == PQPubkey():
        return

    # [Modified in PQOrbit]
    for idx, existing_pk in enumerate(state.validator_pq_pubkeys):
        if idx == int(validator_index) or existing_pk != new_pq_pubkey:
            continue
        target_index = ValidatorIndex(idx)
        target_validator = state.validators[target_index]
        # Same owner registering the same PQ key post-fork triggers consolidation
        if (
            target_validator.withdrawal_credentials[12:] == request.source_address
            and is_active_validator(target_validator, get_current_epoch(state))
            and is_active_validator(validator, get_current_epoch(state))
            and target_validator.exit_epoch == FAR_FUTURE_EPOCH
            and not target_validator.slashed
        ):
            if not has_compounding_withdrawal_credential(target_validator):
                switch_to_compounding_validator(state, target_index)
            initiate_validator_consolidation(state, validator_index, target_index)
        return

    state.validator_pq_pubkeys[validator_index] = new_pq_pubkey
    state.validator_pq_activation_epochs[validator_index] = compute_activation_exit_epoch(
        get_current_epoch(state)
    )
```
