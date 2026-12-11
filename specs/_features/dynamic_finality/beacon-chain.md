# Dynamic finality for Heze -- Beacon chain

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Configuration](#configuration)
  - [Cycle and finality estimates](#cycle-and-finality-estimates)
- [Types](#types)
  - [New `EpochStartSlots`](#new-epochstartslots)
  - [Modified `ProposerIndices`](#modified-proposerindices)
  - [Modified `ProposerLookahead`](#modified-proposerlookahead)
  - [Modified `BuilderPendingPayments`](#modified-builderpendingpayments)
  - [Modified `PayloadTimelinessCommitteeWindow`](#modified-payloadtimelinesscommitteewindow)
- [Containers](#containers)
  - [Modified `BeaconState`](#modified-beaconstate)
- [Epoch schedule](#epoch-schedule)
  - [New `compute_epoch_length`](#new-compute_epoch_length)
  - [New `get_first_dynamic_epoch`](#new-get_first_dynamic_epoch)
  - [Modified `get_current_epoch`](#modified-get_current_epoch)
  - [New `get_epoch_start_slot`](#new-get_epoch_start_slot)
  - [New `get_epoch_length`](#new-get_epoch_length)
  - [New `get_epoch_at_slot`](#new-get_epoch_at_slot)
  - [Modified `get_block_root`](#modified-get_block_root)
- [Committees and proposer lookahead](#committees-and-proposer-lookahead)
  - [Modified `compute_committee`](#modified-compute_committee)
  - [Modified `get_committee_count_per_slot`](#modified-get_committee_count_per_slot)
  - [Modified `get_beacon_committee`](#modified-get_beacon_committee)
  - [Modified `compute_proposer_indices`](#modified-compute_proposer_indices)
  - [Modified `get_beacon_proposer_index`](#modified-get_beacon_proposer_index)
  - [Modified `compute_ptc`](#modified-compute_ptc)
  - [New `get_previous_epoch_length`](#new-get_previous_epoch_length)
  - [New `get_epoch_window_index`](#new-get_epoch_window_index)
  - [Modified `get_ptc`](#modified-get_ptc)
- [Slot and epoch processing](#slot-and-epoch-processing)
  - [Modified `process_slots`](#modified-process_slots)
  - [Modified `process_slot`](#modified-process_slot)
  - [Modified `process_epoch`](#modified-process_epoch)
  - [Modified `process_historical_summaries_update`](#modified-process_historical_summaries_update)
  - [Modified `process_pending_deposits`](#modified-process_pending_deposits)
  - [Modified `process_proposer_lookahead`](#modified-process_proposer_lookahead)
  - [Modified `process_ptc_window`](#modified-process_ptc_window)
  - [Modified `process_builder_pending_payments`](#modified-process_builder_pending_payments)
  - [Modified `get_builder_payment_quorum_threshold`](#modified-get_builder_payment_quorum_threshold)
- [Block processing](#block-processing)
  - [Modified `get_attestation_participation_flag_indices`](#modified-get_attestation_participation_flag_indices)
  - [Modified `process_attestation`](#modified-process_attestation)
  - [Modified `is_valid_indexed_payload_attestation`](#modified-is_valid_indexed_payload_attestation)
  - [Modified `add_builder_to_registry`](#modified-add_builder_to_registry)
  - [Modified `process_execution_payload_bid`](#modified-process_execution_payload_bid)
  - [Modified `process_parent_execution_payload`](#modified-process_parent_execution_payload)
  - [Modified `process_proposer_slashing`](#modified-process_proposer_slashing)
  - [Modified `process_sync_aggregate`](#modified-process_sync_aggregate)
  - [Modified `apply_parent_execution_payload`](#modified-apply_parent_execution_payload)

<!-- mdformat-toc end -->

## Introduction

This experimental variant activates at the Heze fork. Each epoch spans
`max(1, ceil(active_validator_count / ATTESTER_CAP_PER_SLOT))` slots. The active
validator count includes every validator eligible for an attestation in that
epoch, including slashed validators that have yet to exit. Effective balances
continue to determine voting weight. Consolidation can shorten later epochs once
the consolidated validators exit.

The schedule starts at the existing Heze activation slot. The state records
epoch boundaries on its own branch and freezes each epoch's length before any
block in the epoch is processed. Lookahead lengths use scheduled activations and
exits. Heze schedules activity changes beyond the proposer and payload
timeliness lookahead, so these changes cannot alter a length already used by
either window.

With the existing proportional committee partition, all committees of a slot
form one contiguous slice of the shuffled registry. Its size is either the floor
or ceiling of the number of active validators divided by the epoch length. This
assigns each active validator exactly one duty and bounds the number of assigned
attesters per slot. Blocks may still carry past-slot aggregates. In a long
epoch, inclusion is limited to the period for which both slot roots required by
Gloas are still available.

- [Heze activation](fork.md)
- [Fork choice](fork-choice.md)
- [Validator duties](validator.md)
- [Honest builder](builder.md)
- [Weak subjectivity](weak-subjectivity.md)

## Configuration

| Name                    | Value          |
| ----------------------- | -------------- |
| `ATTESTER_CAP_PER_SLOT` | `Uint64(6250)` |

The cap is a fork parameter. It must be positive and at most
`MAX_COMMITTEES_PER_SLOT * MAX_VALIDATORS_PER_COMMITTEE`. The mainnet preset
retains `6,250` as an illustrative **aggregated (`leanVM`)** cap, not an
unaggregated raw-signature cap: `6,250` unaggregated `leanXMSS` signatures
(`1,856–2,200` bytes each) would add `11.06–13.11 MiB` (`11.6–13.8 MB`) of raw
signature bytes to every 12-second block—exceeding `MAX_PAYLOAD_SIZE` (`10 MiB`)
and generating ~45–50 MB/slot of GossipSub attestation traffic.

### Cycle and finality estimates

One full pass through `V` active validators spans one dynamic epoch of
`L = ceil(V / ATTESTER_CAP_PER_SLOT)` slots (`12 * L` seconds at 12 seconds per
slot). Because `process_justification_and_finalization` continues to execute at
epoch boundaries:

- `1.0x` cycle (`1` epoch): every active validator is assigned once; the epoch
  checkpoint is justified at epoch end (assuming >=2/3 target participation
  lands before the boundary).
- `2.0x` cycles (`2` epochs): best-case checkpoint finality.
- `2.5x` cycles (`2.5` epochs): average mid-epoch block/transaction finality
  (`0.5` epoch to reach the next checkpoint boundary plus `2.0` epochs to
  finalize it).
- `3.0x` cycles (`3` epochs): worst-case normal block finality (block proposed
  immediately after a checkpoint boundary).

For today's `~750,000` active validators (`742,248` on mainnet as of December
2026\) and 12-second slots:

| Carrying capacity (sigs/block) | Raw signature bytes/block | Network and missed-slot regime                                              | 1 cycle (1 epoch)    | Checkpoint finality (2 epochs) | Average tx finality (2.5 epochs) | Worst-case tx finality (3 epochs) |
| ------------------------------ | ------------------------- | --------------------------------------------------------------------------- | -------------------- | ------------------------------ | -------------------------------- | --------------------------------- |
| 256 sigs/slot                  | 0.45–0.54 MiB             | Unaggregated conservative (4x catch-up room under 1,024-sig cap)            | 2,930 slots (9.77 h) | 5,860 slots (19.53 h)          | 7,325 slots (24.42 h)            | 8,790 slots (29.30 h)             |
| 500 sigs/slot                  | 0.89–1.05 MiB             | Unaggregated realistic target (2x catch-up room under ~2 MiB block ceiling) | 1,500 slots (5.00 h) | 3,000 slots (10.00 h)          | 3,750 slots (12.50 h)            | 4,500 slots (15.00 h)             |
| 1,000 sigs/slot                | 1.77–2.10 MiB             | Unaggregated chunked ceiling (125 x 16 KiB = 2.91s p99; 0% catch-up room)   | 750 slots (2.50 h)   | 1,500 slots (5.00 h)           | 1,875 slots (6.25 h)             | 2,250 slots (7.50 h)              |
| 2,000 sigs/slot                | 3.54–4.20 MiB             | Exceeds unaggregated P2P budget (9.17s p99 block; 6.22s p99 subnet votes)   | 375 slots (1.25 h)   | 750 slots (2.50 h)             | 938 slots (3.13 h)               | 1,125 slots (3.75 h)              |
| 6,250 sigs/slot                | 11.06–13.11 MiB           | Requires `leanVM` aggregation (>10 MiB unaggregated; 64 min ckpt @ 1M vals) | 120 slots (24.0 m)   | 240 slots (48.0 m)             | 300 slots (60.0 m)               | 360 slots (72.0 m)                |

Without `leanVM`, reducing finality below one hour requires substantial stake
consolidation (`MaxEB = 8,192 ETH`):

| Active validator count                                  | 500 sigs/slot (1 cycle / 2-ep ckpt / 2.5-ep avg) | 1,000 sigs/slot (1 cycle / 2-ep ckpt / 2.5-ep avg) |
| ------------------------------------------------------- | ------------------------------------------------ | -------------------------------------------------- |
| 750,000 (unconsolidated mainnet)                        | 5.00 h / 10.00 h / 12.50 h                       | 2.50 h / 5.00 h / 6.25 h                           |
| 230,168 (low consolidation)                             | 1.54 h (92 m) / 3.07 h / 3.84 h                  | 46.2 m / 1.54 h (92 m) / 1.93 h                    |
| 111,168 (medium consolidation)                          | 44.6 m / 1.49 h (89 m) / 1.86 h                  | 22.4 m / 44.8 m / 56.0 m                           |
| 36,507 (per-withdrawal-address floor @ 8,192 ETH MaxEB) | 14.8 m / 29.6 m / 37.0 m                         | 7.4 m / 14.8 m / 18.5 m                            |

Longer epochs also stretch epoch-denominated protocol mechanics and slot-indexed
state windows (`proposer_lookahead`, `ptc_window`, and
`builder_pending_payments`): at `500` sigs/slot and `750,000` validators
(`1,500` slots = `5.0 hours` per epoch, `46.9x` a 32-slot epoch), per-slot
LMD-GHOST weight drops `46.9x` (`~0.067%` of active stake per slot),
`process_builder_pending_payments` delays builder payouts for `5–10 hours`,
`MIN_VALIDATOR_WITHDRAWABILITY_DELAY` (`256` epochs) spans `53.3 days`
(`104.2 days` at `256` sigs/slot), per-epoch churn slows `46.9x` unless scaled
with epoch length, `ptc_window` (~4 epochs) holds `~6,000` committees
(`~24.6 MB`), and caps `<= 183` sigs/slot
(`2 * L >= SLOTS_PER_HISTORICAL_ROOT = 8,192`) cause early `previous_epoch`
attestations to age out of `state.block_roots`. Checkpoint roots for the two
voting epochs are kept throughout their lifetimes even when they age out of the
slot root ring.

## Types

### New `EpochStartSlots`

```python
class EpochStartSlots(ProgressiveList[Slot]):
    """
    Epoch start slots from Heze activation, followed by the next boundary.
    """

    LIMIT = None
```

### Modified `ProposerIndices`

```python
class ProposerIndices(ProgressiveList[ValidatorIndex]):
    """
    Proposer indices for the slots of one epoch.
    """

    LIMIT = None
```

### Modified `ProposerLookahead`

```python
class ProposerLookahead(ProgressiveList[ValidatorIndex]):
    """
    Proposer indices from the current epoch through the lookahead.
    """

    LIMIT = None
```

### Modified `BuilderPendingPayments`

```python
class BuilderPendingPayments(ProgressiveList[BuilderPendingPayment]):
    """
    Pending payments for the previous and current epochs.
    """

    LIMIT = None
```

### Modified `PayloadTimelinessCommitteeWindow`

```python
class PayloadTimelinessCommitteeWindow(ProgressiveList[PayloadTimelinessCommittee]):
    """
    Payload timeliness committees from the previous epoch through the lookahead.
    """

    LIMIT = None
```

## Containers

### Modified `BeaconState`

```python
class BeaconState(ProgressiveContainer):
    # [Modified in DynamicFinality]
    ACTIVE_FIELDS = active_fields(width=51, gaps=(8, 9, 10, 28))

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
    # [New in DynamicFinality]
    epoch_start_slots: EpochStartSlots
    # [New in DynamicFinality]
    previous_epoch_checkpoint_root: Root
    # [New in DynamicFinality]
    current_epoch_checkpoint_root: Root
```

## Epoch schedule

### New `compute_epoch_length`

```python
def compute_epoch_length(state: BeaconState, epoch: Epoch) -> Slot:
    """
    Return the length of an epoch whose validator membership is scheduled.
    """
    assert 0 < ATTESTER_CAP_PER_SLOT <= MAX_COMMITTEES_PER_SLOT * MAX_VALIDATORS_PER_COMMITTEE
    validator_count = Uint64(len(get_active_validator_indices(state, epoch)))
    return Slot(max(1, (validator_count + ATTESTER_CAP_PER_SLOT - 1) // ATTESTER_CAP_PER_SLOT))
```

### New `get_first_dynamic_epoch`

```python
def get_first_dynamic_epoch(state: BeaconState) -> Epoch:
    """
    Recover the Heze activation epoch from its pre-fork slot boundary.
    """
    return compute_epoch_at_slot(state.epoch_start_slots[0])
```

### Modified `get_current_epoch`

```python
def get_current_epoch(state: BeaconState) -> Epoch:
    """
    Return the epoch whose span contains the current state slot.
    """
    return get_first_dynamic_epoch(state) + len(state.epoch_start_slots) - 2
```

### New `get_epoch_start_slot`

```python
def get_epoch_start_slot(state: BeaconState, epoch: Epoch) -> Slot:
    """
    Return the branch's start slot for a historical or scheduled epoch.
    """
    first_epoch = get_first_dynamic_epoch(state)
    if epoch < first_epoch:
        return compute_start_slot_at_epoch(epoch)
    offset = epoch - first_epoch
    if offset < len(state.epoch_start_slots):
        return state.epoch_start_slots[offset]

    last_epoch = get_current_epoch(state) + 1
    assert epoch <= last_epoch + MAX_SEED_LOOKAHEAD
    slot = state.epoch_start_slots[-1]
    for scheduled_epoch in range(last_epoch, epoch):
        slot += compute_epoch_length(state, Epoch(scheduled_epoch))
    return slot
```

### New `get_epoch_length`

```python
def get_epoch_length(state: BeaconState, epoch: Epoch) -> Slot:
    """
    Return the recorded or scheduled length of an epoch.
    """
    if epoch <= get_current_epoch(state):
        return get_epoch_start_slot(state, epoch + 1) - get_epoch_start_slot(state, epoch)
    assert epoch <= get_current_epoch(state) + MAX_SEED_LOOKAHEAD
    return compute_epoch_length(state, epoch)
```

### New `get_epoch_at_slot`

```python
def get_epoch_at_slot(state: BeaconState, slot: Slot) -> Epoch:
    """
    Resolve a historical or lookahead slot on the state's branch.
    """
    starts = state.epoch_start_slots
    if slot < starts[0]:
        return compute_epoch_at_slot(slot)
    if slot >= starts[-1]:
        epoch = get_current_epoch(state) + 1
        start = starts[-1]
        while True:
            assert epoch <= get_current_epoch(state) + MAX_SEED_LOOKAHEAD
            end = start + compute_epoch_length(state, epoch)
            if slot < end:
                return epoch
            start = end
            epoch += 1
    low = 0
    high = len(starts) - 1
    while low + 1 < high:
        middle = (low + high) // 2
        if slot < starts[middle]:
            high = middle
        else:
            low = middle
    return get_first_dynamic_epoch(state) + low
```

### Modified `get_block_root`

```python
def get_block_root(state: BeaconState, epoch: Epoch) -> Root:
    """
    Return a current or previous checkpoint root even after its slot ages out.
    """
    if epoch == get_current_epoch(state) and state.current_epoch_checkpoint_root != Root():
        return state.current_epoch_checkpoint_root
    if epoch == get_previous_epoch(state) and epoch != get_current_epoch(state):
        return state.previous_epoch_checkpoint_root
    return get_block_root_at_slot(state, get_epoch_start_slot(state, epoch))
```

## Committees and proposer lookahead

### Modified `compute_committee`

```python
def compute_committee(
    indices: Sequence[ValidatorIndex], seed: Bytes32, index: Uint64, count: Uint64
) -> Sequence[ValidatorIndex]:
    """
    Return the committee corresponding to ``indices``, ``seed``, ``index``, and committee ``count``.
    """
    # [Modified in DynamicFinality]
    # A variable epoch can have more committees than fit in the old product.
    start = Uint256(len(indices)) * Uint256(index) // Uint256(count)
    end = Uint256(len(indices)) * Uint256(index + 1) // Uint256(count)
    return [
        indices[compute_shuffled_index(Uint64(index), Uint64(len(indices)), seed)]
        for index in range(start, end)
    ]
```

### Modified `get_committee_count_per_slot`

```python
def get_committee_count_per_slot(state: BeaconState, epoch: Epoch) -> Uint64:
    """
    Return the number of committees in each slot for the given ``epoch``.
    """
    return max(
        Uint64(1),
        min(
            MAX_COMMITTEES_PER_SLOT,
            Uint64(len(get_active_validator_indices(state, epoch)))
            # [Modified in DynamicFinality]
            // Uint64(get_epoch_length(state, epoch))
            // TARGET_COMMITTEE_SIZE,
        ),
    )
```

### Modified `get_beacon_committee`

```python
def get_beacon_committee(
    state: BeaconState, slot: Slot, index: CommitteeIndex
) -> Sequence[ValidatorIndex]:
    """
    Return the beacon committee at ``slot`` for ``index``.
    """
    # [Modified in DynamicFinality]
    epoch = get_epoch_at_slot(state, slot)
    slot_offset = slot - get_epoch_start_slot(state, epoch)
    committees_per_slot = get_committee_count_per_slot(state, epoch)
    return compute_committee(
        indices=get_active_validator_indices(state, epoch),
        seed=get_seed(state, epoch, DOMAIN_BEACON_ATTESTER),
        index=Uint64(slot_offset) * committees_per_slot + index,
        count=committees_per_slot * Uint64(get_epoch_length(state, epoch)),
    )
```

### Modified `compute_proposer_indices`

```python
def compute_proposer_indices(
    state: BeaconState, epoch: Epoch, seed: Bytes32, indices: Sequence[ValidatorIndex]
) -> ProposerIndices:
    """
    Return the proposer indices for the given ``epoch``.
    """
    # [Modified in DynamicFinality]
    start_slot = get_epoch_start_slot(state, epoch)
    seeds = [
        sha256(seed + uint_to_bytes(start_slot + index))
        for index in range(get_epoch_length(state, epoch))
    ]
    # [Modified in Gloas:EIP7732]
    return ProposerIndices(
        data=[
            compute_balance_weighted_selection(
                state,
                indices,
                seed,
                size=Uint64(1),
                shuffle_indices=True,
            )[0]
            for seed in seeds
        ]
    )
```

### Modified `get_beacon_proposer_index`

```python
def get_beacon_proposer_index(state: BeaconState) -> ValidatorIndex:
    """
    Return the proposer index at the current slot.
    """
    # [Modified in DynamicFinality]
    return state.proposer_lookahead[
        state.slot - get_epoch_start_slot(state, get_current_epoch(state))
    ]
```

### Modified `compute_ptc`

```python
def compute_ptc(state: BeaconState, slot: Slot) -> PayloadTimelinessCommittee:
    """
    Get the payload timeliness committee, with possible duplicates, for the given ``slot``.
    """
    # [Modified in DynamicFinality]
    epoch = get_epoch_at_slot(state, slot)
    seed = sha256(get_seed(state, epoch, DOMAIN_PTC_ATTESTER) + uint_to_bytes(slot))
    indices: list[ValidatorIndex] = []
    # Concatenate all committees for this slot in order
    committees_per_slot = get_committee_count_per_slot(state, epoch)
    for i in range(committees_per_slot):
        committee = get_beacon_committee(state, slot, CommitteeIndex(i))
        indices.extend(committee)
    return PayloadTimelinessCommittee(
        data=compute_balance_weighted_selection(
            state, indices, seed, size=PTC_SIZE, shuffle_indices=False
        )
    )
```

### New `get_previous_epoch_length`

```python
def get_previous_epoch_length(state: BeaconState) -> Slot:
    """
    Return the size of the previous-epoch portion of the slot windows.
    """
    if get_current_epoch(state) == GENESIS_EPOCH:
        return Slot(0)
    return get_epoch_length(state, get_previous_epoch(state))
```

### New `get_epoch_window_index`

```python
def get_epoch_window_index(state: BeaconState, slot: Slot) -> Uint64:
    """
    Return an index into a slot window starting at the previous epoch.
    """
    previous_start = get_epoch_start_slot(state, get_previous_epoch(state))
    assert slot >= previous_start
    return Uint64(slot - previous_start)
```

### Modified `get_ptc`

```python
def get_ptc(state: BeaconState, slot: Slot) -> PayloadTimelinessCommittee:
    """
    Get the cached payload timeliness committee for the given slot.
    """
    epoch = get_epoch_at_slot(state, slot)
    assert GLOAS_FORK_EPOCH <= epoch <= get_current_epoch(state) + MIN_SEED_LOOKAHEAD
    # [Modified in DynamicFinality]
    return state.ptc_window[get_epoch_window_index(state, slot)]
```

## Slot and epoch processing

### Modified `process_slots`

```python
def process_slots(state: BeaconState, slot: Slot) -> None:
    assert state.slot < slot
    while state.slot < slot:
        process_slot(state)
        process_historical_summaries_update(state)
        next_slot = state.slot + 1
        # [Modified in DynamicFinality]
        if next_slot == state.epoch_start_slots[-1]:
            process_epoch(state)
            next_epoch = get_current_epoch(state) + 1
            state.previous_epoch_checkpoint_root = state.current_epoch_checkpoint_root
            state.current_epoch_checkpoint_root = Root()
            state.epoch_start_slots.append(next_slot + compute_epoch_length(state, next_epoch))
        state.slot = next_slot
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
    # [New in DynamicFinality]
    if state.latest_block_header.slot == state.slot:
        state.execution_payload_availability[slot_index] = Boolean(False)
    # [New in Gloas:EIP7732]
    # Unset the next payload availability
    next_slot_index = (state.slot + 1) % SLOTS_PER_HISTORICAL_ROOT
    state.execution_payload_availability[next_slot_index] = Boolean(False)
    # [New in DynamicFinality]
    if state.slot == get_epoch_start_slot(state, get_current_epoch(state)):
        state.current_epoch_checkpoint_root = previous_block_root
```

### Modified `process_epoch`

```python
def process_epoch(state: BeaconState) -> None:
    process_justification_and_finalization(state)
    process_inactivity_updates(state)
    process_rewards_and_penalties(state)
    process_registry_updates(state)
    process_slashings(state)
    # [Modified in Heze:EIP8015]
    # Removed `process_eth1_data_reset`
    process_pending_deposits(state)
    process_pending_consolidations(state)
    process_builder_pending_payments(state)
    process_effective_balance_updates(state)
    process_slashings_reset(state)
    process_randao_mixes_reset(state)
    process_participation_flag_updates(state)
    process_sync_committee_updates(state)
    process_proposer_lookahead(state)
    process_ptc_window(state)
```

### Modified `process_historical_summaries_update`

```python
def process_historical_summaries_update(state: BeaconState) -> None:
    # Set historical block root accumulator.
    # [Modified in DynamicFinality]
    if (state.slot + 1) % SLOTS_PER_HISTORICAL_ROOT == 0:
        historical_summary = HistoricalSummary(
            block_summary_root=hash_tree_root(state.block_roots),
            state_summary_root=hash_tree_root(state.state_roots),
        )
        state.historical_summaries.append(historical_summary)
```

### Modified `process_pending_deposits`

```python
def process_pending_deposits(state: BeaconState) -> None:
    next_epoch = get_current_epoch(state) + 1
    # [Modified in Gloas:EIP8061]
    # Deposits still consume the activation-only churn budget in Gloas.
    available_for_processing = state.deposit_balance_to_consume + get_activation_churn_limit(state)
    processed_amount = 0
    next_deposit_index = 0
    deposits_to_postpone = []
    is_churn_limit_reached = False
    # [Modified in DynamicFinality]
    finalized_slot = get_epoch_start_slot(state, state.finalized_checkpoint.epoch)

    for deposit in state.pending_deposits:
        # Check if deposit has been finalized, otherwise, stop processing.
        if deposit.slot > finalized_slot:
            break

        # Check if number of processed deposits has not reached the limit, otherwise, stop processing.
        if next_deposit_index >= MAX_PENDING_DEPOSITS_PER_EPOCH:
            break

        # Read validator state
        is_validator_exited = False
        is_validator_withdrawn = False
        validator_pubkeys = [validator.pubkey for validator in state.validators]
        if deposit.pubkey in validator_pubkeys:
            validator = state.validators[ValidatorIndex(validator_pubkeys.index(deposit.pubkey))]
            is_validator_exited = validator.exit_epoch < FAR_FUTURE_EPOCH
            is_validator_withdrawn = validator.withdrawable_epoch < next_epoch

        if is_validator_withdrawn:
            # Deposited balance will never become active. Increase balance but do not consume churn
            apply_pending_deposit(state, deposit)
        elif is_validator_exited:
            # Validator is exiting, postpone the deposit until after withdrawable epoch
            deposits_to_postpone.append(deposit)
        else:
            # Check if deposit fits in the churn, otherwise, do no more deposit processing in this epoch.
            is_churn_limit_reached = processed_amount + deposit.amount > available_for_processing
            if is_churn_limit_reached:
                break

            # Consume churn and apply deposit.
            processed_amount += deposit.amount
            apply_pending_deposit(state, deposit)

        # Regardless of how the deposit was handled, we move on in the queue.
        next_deposit_index += 1

    state.pending_deposits = state.pending_deposits[next_deposit_index:] + deposits_to_postpone

    # Accumulate churn only if the churn limit has been hit.
    if is_churn_limit_reached:
        state.deposit_balance_to_consume = available_for_processing - processed_amount
    else:
        state.deposit_balance_to_consume = Gwei(0)
```

### Modified `process_proposer_lookahead`

```python
def process_proposer_lookahead(state: BeaconState) -> None:
    # [Modified in DynamicFinality]
    epoch = get_current_epoch(state)
    retained = state.proposer_lookahead[get_epoch_length(state, epoch) :]
    new_proposers = get_beacon_proposer_indices(state, epoch + MIN_SEED_LOOKAHEAD + 1)
    state.proposer_lookahead = ProposerLookahead(data=[*retained, *new_proposers])
```

### Modified `process_ptc_window`

```python
def process_ptc_window(state: BeaconState) -> None:
    # [Modified in DynamicFinality]
    epoch_to_append = get_current_epoch(state) + MIN_SEED_LOOKAHEAD + 1
    start = get_epoch_start_slot(state, epoch_to_append)
    end = start + get_epoch_length(state, epoch_to_append)
    retained = state.ptc_window[get_previous_epoch_length(state) :]
    state.ptc_window = PayloadTimelinessCommitteeWindow(
        data=[*retained, *(compute_ptc(state, Slot(slot)) for slot in range(start, end))]
    )
```

### Modified `process_builder_pending_payments`

```python
def process_builder_pending_payments(state: BeaconState) -> None:
    # [Modified in DynamicFinality]
    epoch = get_current_epoch(state)
    previous_length = get_previous_epoch_length(state)
    quorum = get_builder_payment_quorum_threshold(state)
    for payment in state.builder_pending_payments[:previous_length]:
        if payment.withdrawal.amount > 0 and payment.weight >= quorum:
            state.builder_pending_withdrawals.append(payment.withdrawal)

    retained = state.builder_pending_payments[previous_length:]
    new_payments = [
        BuilderPendingPayment.empty() for _ in range(get_epoch_length(state, epoch + 1))
    ]
    state.builder_pending_payments = BuilderPendingPayments(data=[*retained, *new_payments])
```

### Modified `get_builder_payment_quorum_threshold`

```python
def get_builder_payment_quorum_threshold(state: BeaconState) -> Gwei:
    """
    Calculate the quorum threshold for builder payments.
    """
    # [Modified in DynamicFinality]
    previous_epoch = get_previous_epoch(state)
    active = set(get_active_validator_indices(state, previous_epoch))
    per_slot_balance = get_total_balance(state, active) // Uint64(
        get_epoch_length(state, previous_epoch)
    )
    quorum = per_slot_balance * BUILDER_PAYMENT_THRESHOLD_NUMERATOR
    return quorum // BUILDER_PAYMENT_THRESHOLD_DENOMINATOR
```

## Block processing

### Modified `get_attestation_participation_flag_indices`

```python
def get_attestation_participation_flag_indices(
    state: BeaconState,
    data: AttestationData,
    inclusion_delay: Uint64,
    # [New in Gloas:EIP7732]
    parent_slot: Slot,
) -> Sequence[int]:
    """
    Return the flag indices that are satisfied by an attestation.
    """
    # Matching source
    if data.target.epoch == get_current_epoch(state):
        justified_checkpoint = state.current_justified_checkpoint
    else:
        justified_checkpoint = state.previous_justified_checkpoint
    is_matching_source = data.source == justified_checkpoint

    # Matching target
    target_root = get_block_root(state, data.target.epoch)
    target_root_matches = data.target.root == target_root
    is_matching_target = is_matching_source and target_root_matches

    # [New in Gloas:EIP7732]
    if is_attestation_same_slot(state, data):
        assert data.index == 0
        payload_matches = True
    else:
        slot_index = parent_slot % SLOTS_PER_HISTORICAL_ROOT
        payload_index = state.execution_payload_availability[slot_index]
        payload_matches = Uint64(data.index) == Uint64(payload_index)

    # Matching head
    head_root = get_block_root_at_slot(state, data.slot)
    head_root_matches = data.beacon_block_root == head_root
    # [Modified in Gloas:EIP7732]
    is_matching_head = is_matching_target and head_root_matches and payload_matches

    assert is_matching_source

    participation_flag_indices = []
    if is_matching_source and inclusion_delay <= integer_squareroot(
        get_epoch_length(state, data.target.epoch)
    ):
        participation_flag_indices.append(TIMELY_SOURCE_FLAG_INDEX)
    if is_matching_target:
        participation_flag_indices.append(TIMELY_TARGET_FLAG_INDEX)
    if is_matching_head and inclusion_delay == MIN_ATTESTATION_INCLUSION_DELAY:
        participation_flag_indices.append(TIMELY_HEAD_FLAG_INDEX)

    return participation_flag_indices
```

### Modified `process_attestation`

```python
def process_attestation(
    state: BeaconState,
    attestation: Attestation,
    # [New in Gloas:EIP7732]
    parent_slot: Slot,
) -> None:
    data = attestation.data
    assert data.target.epoch in (get_previous_epoch(state), get_current_epoch(state))
    assert data.slot + MIN_ATTESTATION_INCLUSION_DELAY <= state.slot
    # [Modified in DynamicFinality]
    # Gloas uses both the attested slot root and its predecessor.
    assert state.slot - data.slot < SLOTS_PER_HISTORICAL_ROOT
    assert data.target.epoch == get_epoch_at_slot(state, data.slot)

    # [Modified in Gloas:EIP7732]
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

    # Bitfield length matches total number of participants
    assert len(attestation.aggregation_bits) == committee_offset

    # Participation flag indices
    # [Modified in Gloas:EIP7732]
    participation_flag_indices = get_attestation_participation_flag_indices(
        state, data, state.slot - data.slot, parent_slot
    )

    # Verify signature
    assert is_valid_indexed_attestation(state, get_indexed_attestation(state, attestation))

    # [Modified in Gloas:EIP7732]
    if data.target.epoch == get_current_epoch(state):
        epoch_participation = state.current_epoch_participation
    else:
        epoch_participation = state.previous_epoch_participation
    # [Modified in DynamicFinality]
    payment_index = get_epoch_window_index(state, data.slot)
    payment = state.builder_pending_payments[payment_index]

    proposer_reward_numerator = 0
    for index in get_attesting_indices(state, attestation):
        # [New in Gloas:EIP7732]
        had_no_participation = epoch_participation[index] == 0b0000_0000
        will_set_new_flag = False

        for flag_index, weight in enumerate(PARTICIPATION_FLAG_WEIGHTS):
            if flag_index in participation_flag_indices and not has_flag(
                epoch_participation[index], flag_index
            ):
                epoch_participation[index] = add_flag(epoch_participation[index], flag_index)
                proposer_reward_numerator += get_base_reward(state, index) * weight
                # [New in Gloas:EIP7732]
                will_set_new_flag = True

        # [New in Gloas:EIP7732]
        if (
            will_set_new_flag
            and had_no_participation
            and is_attestation_same_slot(state, data)
            and payment.withdrawal.amount > 0
        ):
            payment.weight += state.validators[index].effective_balance

    # Reward proposer
    proposer_reward_denominator = (
        (WEIGHT_DENOMINATOR - PROPOSER_WEIGHT) * WEIGHT_DENOMINATOR // PROPOSER_WEIGHT
    )
    proposer_reward = Gwei(proposer_reward_numerator // proposer_reward_denominator)
    increase_balance(state, get_beacon_proposer_index(state), proposer_reward)

    # [New in Gloas:EIP7732]
    # Update builder payment weight
    state.builder_pending_payments[payment_index] = payment
```

### Modified `is_valid_indexed_payload_attestation`

```python
def is_valid_indexed_payload_attestation(
    state: BeaconState, attestation: IndexedPayloadAttestation
) -> bool:
    """
    Check if ``attestation`` is non-empty, has sorted indices, and has
    a valid aggregate signature.
    """
    # Verify indices are non-empty and sorted
    indices = attestation.attesting_indices
    if len(indices) == 0 or list(indices) != sorted(indices):
        return False

    # Verify aggregate signature
    pubkeys = [state.validators[index].pubkey for index in indices]
    domain = get_domain(state, DOMAIN_PTC_ATTESTER, get_epoch_at_slot(state, attestation.data.slot))
    signing_root = compute_signing_root(attestation.data, domain)
    return bls.FastAggregateVerify(pubkeys, signing_root, attestation.signature)
```

### Modified `add_builder_to_registry`

```python
def add_builder_to_registry(
    state: BeaconState,
    pubkey: BLSPubkey,
    version: Uint8,
    execution_address: ExecutionAddress,
    amount: Gwei,
    slot: Slot,
) -> None:
    set_or_append_list(
        state.builders,
        get_index_for_new_builder(state),
        Builder(
            pubkey=pubkey,
            version=version,
            execution_address=execution_address,
            balance=amount,
            deposit_epoch=get_epoch_at_slot(state, slot),
            withdrawable_epoch=FAR_FUTURE_EPOCH,
        ),
    )
```

### Modified `process_execution_payload_bid`

```python
def process_execution_payload_bid(
    state: BeaconState, signed_bid: SignedExecutionPayloadBid
) -> None:
    bid = signed_bid.message
    builder_index = bid.builder_index
    amount = bid.value

    # For self-builds, amount must be zero regardless of withdrawal credential prefix
    if builder_index == BUILDER_INDEX_SELF_BUILD:
        assert amount == 0
        assert signed_bid.signature == bls.G2_POINT_AT_INFINITY
    else:
        # Verify that the builder is active
        assert is_active_builder(state, builder_index)
        # Verify that the builder is a payload builder
        assert state.builders[builder_index].version == PAYLOAD_BUILDER_VERSION
        # Verify that the builder has funds to cover the bid
        assert can_builder_cover_bid(state, builder_index, amount)
        # Verify that the bid signature is valid
        assert verify_execution_payload_bid_signature(state, signed_bid)

    # Verify commitments are under limit
    assert (
        len(bid.blob_kzg_commitments)
        <= get_blob_parameters(get_current_epoch(state)).max_blobs_per_block
    )

    # Verify that the bid is for the current slot
    assert bid.slot == state.slot
    assert state.slot > GENESIS_SLOT
    # Verify that the bid is for the right parent block
    assert bid.parent_block_hash == state.latest_block_hash
    # Verify that the bid's block hash differs from its parent block hash
    assert bid.block_hash != bid.parent_block_hash
    assert bid.parent_block_root == get_block_root_at_slot(state, state.slot - 1)
    assert bid.prev_randao == get_randao_mix(state, get_current_epoch(state))

    # Record the pending payment if there is some payment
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
        state.builder_pending_payments[get_epoch_window_index(state, bid.slot)] = pending_payment

    # Cache the signed execution payload bid
    state.latest_execution_payload_bid = bid
```

### Modified `process_parent_execution_payload`

```python
def process_parent_execution_payload(state: BeaconState, block: BeaconBlock) -> None:
    bid = block.body.signed_execution_payload_bid.message
    parent_bid = state.latest_execution_payload_bid
    requests = block.body.parent_execution_requests

    if bid.parent_block_hash != parent_bid.block_hash:
        # Parent was EMPTY -- no execution requests expected
        assert requests == ExecutionRequests.empty()
        return

    # [New in Heze:EIP8483]
    if get_epoch_at_slot(state, parent_bid.slot) < get_first_dynamic_epoch(state):
        # Parent was FULL before the fork -- its bid commits to the Gloas type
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

    # [Modified in Heze:EIP8483]
    # Parent was FULL -- verify the bid commitment and apply the payload
    assert requests_root == parent_bid.execution_requests_root
    apply_parent_execution_payload(state, requests)
```

### Modified `process_proposer_slashing`

```python
def process_proposer_slashing(state: BeaconState, proposer_slashing: ProposerSlashing) -> None:
    header_1 = proposer_slashing.signed_header_1.message
    header_2 = proposer_slashing.signed_header_2.message

    # Verify header slots match
    assert header_1.slot == header_2.slot
    # Verify header proposer indices match
    assert header_1.proposer_index == header_2.proposer_index
    # Verify the headers are different
    assert header_1 != header_2
    # Verify the proposer is slashable
    proposer = state.validators[header_1.proposer_index]
    assert is_slashable_validator(proposer, get_current_epoch(state))
    # Verify signatures
    for signed_header in (proposer_slashing.signed_header_1, proposer_slashing.signed_header_2):
        domain = get_domain(
            state, DOMAIN_BEACON_PROPOSER, get_epoch_at_slot(state, signed_header.message.slot)
        )
        signing_root = compute_signing_root(signed_header.message, domain)
        assert bls.Verify(proposer.pubkey, signing_root, signed_header.signature)

    slash_validator(state, header_1.proposer_index)
```

### Modified `process_sync_aggregate`

```python
def process_sync_aggregate(state: BeaconState, sync_aggregate: SyncAggregate) -> None:
    # Verify sync committee aggregate signature signing over the previous slot block root
    committee_pubkeys = state.current_sync_committee.pubkeys
    committee_bits = sync_aggregate.sync_committee_bits
    if get_set_bit_count(committee_bits) == SYNC_COMMITTEE_SIZE:
        # All members participated - use precomputed aggregate key
        participant_pubkeys = [state.current_sync_committee.aggregate_pubkey]
    elif get_set_bit_count(committee_bits) > SYNC_COMMITTEE_SIZE // 2:
        # More than half participated - subtract non-participant keys.
        # First determine nonparticipating members
        non_participant_pubkeys = [
            pubkey for pubkey, bit in zip(committee_pubkeys, committee_bits, strict=True) if not bit
        ]
        # Compute aggregate of non-participants
        non_participant_aggregate = eth_aggregate_pubkeys(non_participant_pubkeys)
        # Subtract non-participants from the full aggregate
        # This is equivalent to: aggregate_pubkey + (-non_participant_aggregate)
        participant_pubkey = bls.add(
            bls.bytes48_to_G1(state.current_sync_committee.aggregate_pubkey),
            bls.neg(bls.bytes48_to_G1(non_participant_aggregate)),
        )
        participant_pubkeys = [BLSPubkey(bls.G1_to_bytes48(participant_pubkey))]
    else:
        # Less than half participated - aggregate participant keys
        participant_pubkeys = [
            pubkey
            for pubkey, bit in zip(
                committee_pubkeys, sync_aggregate.sync_committee_bits, strict=True
            )
            if bit
        ]
    previous_slot = saturating_sub(state.slot, 1)
    domain = get_domain(state, DOMAIN_SYNC_COMMITTEE, get_epoch_at_slot(state, previous_slot))
    signing_root = compute_signing_root(get_block_root_at_slot(state, previous_slot), domain)
    # Note: eth_fast_aggregate_verify works with a singleton list containing an aggregated key
    assert eth_fast_aggregate_verify(
        participant_pubkeys, signing_root, sync_aggregate.sync_committee_signature
    )

    # Compute participant and proposer rewards
    total_active_increments = get_total_active_balance(state) // EFFECTIVE_BALANCE_INCREMENT
    total_base_rewards = get_base_reward_per_increment(state) * total_active_increments
    max_participant_rewards = (
        total_base_rewards * SYNC_REWARD_WEIGHT // WEIGHT_DENOMINATOR // Uint64(SLOTS_PER_EPOCH)
    )
    participant_reward = max_participant_rewards // SYNC_COMMITTEE_SIZE
    proposer_reward = participant_reward * PROPOSER_WEIGHT // (WEIGHT_DENOMINATOR - PROPOSER_WEIGHT)

    # Apply participant and proposer rewards
    all_pubkeys = [validator.pubkey for validator in state.validators]
    committee_indices = [
        ValidatorIndex(all_pubkeys.index(pubkey)) for pubkey in state.current_sync_committee.pubkeys
    ]
    for participant_index, participation_bit in zip(
        committee_indices, sync_aggregate.sync_committee_bits, strict=True
    ):
        if participation_bit:
            increase_balance(state, participant_index, participant_reward)
            increase_balance(state, get_beacon_proposer_index(state), proposer_reward)
        else:
            decrease_balance(state, participant_index, participant_reward)
```

### Modified `apply_parent_execution_payload`

```python
def apply_parent_execution_payload(
    state: BeaconState,
    requests: ExecutionRequests,
) -> None:
    parent_bid = state.latest_execution_payload_bid
    parent_slot = state.latest_block_header.slot
    # [Modified in DynamicFinality]
    parent_epoch = get_epoch_at_slot(state, parent_slot)

    # Settle the builder payment before the requests so that a builder exit
    # request is rejected while the payment is pending
    # [Modified in DynamicFinality]
    if parent_epoch >= get_previous_epoch(state):
        settle_builder_payment(state, get_epoch_window_index(state, parent_slot))
    elif parent_bid.value > 0:
        # Parent is older than the previous epoch, its payment entry has been
        # evicted from builder_pending_payments. Append the withdrawal directly.
        state.builder_pending_withdrawals.append(
            BuilderPendingWithdrawal(
                fee_recipient=parent_bid.fee_recipient,
                amount=parent_bid.value,
                builder_index=parent_bid.builder_index,
            )
        )

    # Process execution requests from parent's payload. The execution
    # requests are processed at state.slot (child's slot), not the parent's slot.
    def for_ops(operations: Sequence[Any], fn: Callable[[BeaconState, Any], None]) -> None:
        for operation in operations:
            fn(state, operation)

    for_ops(requests.deposits, process_deposit_request)
    for_ops(requests.withdrawals, process_withdrawal_request)
    for_ops(requests.consolidations, process_consolidation_request)
    for_ops(requests.builder_deposits, process_builder_deposit_request)
    for_ops(requests.builder_exits, process_builder_exit_request)
    # [New in Heze:EIP8483]
    for_ops(requests.validator_pq_registrations, process_validator_pq_registration_request)
    # [New in Heze:EIP8483]
    for_ops(requests.builder_pq_registrations, process_builder_pq_registration_request)

    # Update parent payload availability and latest block hash
    state.execution_payload_availability[parent_slot % SLOTS_PER_HISTORICAL_ROOT] = Boolean(True)
    state.latest_block_hash = parent_bid.block_hash
```
