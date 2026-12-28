# PQ-DAS -- Fork Choice

## Introduction

This document specifies fork-choice updates for PQ-DAS on top of Gloas:

- Re-enables attester slashings (`EIP-8560`) and shrinks PTC to `PTC_SIZE_PQ_DAS`
  with gossip-only PTC margin defense (`has_payload_vote_margin`).
- Scales `calculate_committee_fraction` (`PROPOSER_SCORE_BOOST`) to one audited
  committee (`total_active_balance // (SLOTS_PER_EPOCH * S)`).
- Supports multi-epoch cumulative FFG rounds in `validate_on_attestation`,
  `on_attestation`, and `is_finalization_ok`.
- Provides conservative high-margin (`>= 70%`) sampled off-chain block
  abandonment (`should_abandon_block_from_sampled_subnets`) and exchange
  supernode full-subnet confirmation (`is_supernode_ffg_confirmed`).

## Constants

| Name                                       | Value          |
| ------------------------------------------ | -------------- |
| `SAMPLED_ABANDONMENT_AGAINST_THRESHOLD_BPS`| `Uint64(7000)` |
| `SAMPLED_ABANDONMENT_MIN_OBSERVATION_BPS`  | `Uint64(8000)` |
| `SAMPLED_ABANDONMENT_SCALE`                | `Uint64(10000)`|

## Handlers

### Modified `on_block`

```python
def on_block(store: Store, signed_block: SignedBeaconBlock) -> None:
    """
    Run ``on_block`` upon receiving a new block. Attester slashings are enabled
    and PTC votes arrive exclusively over gossip.
    """
    block = signed_block.message
    block_root = hash_tree_root(block)

    if block_root in store.blocks:
        return

    assert block.parent_root in store.block_states

    if is_parent_node_full(store, block):
        assert is_payload_verified(store, block.parent_root)

    current_slot = get_current_slot(store)
    assert current_slot >= block.slot

    finalized_slot = compute_start_slot_at_epoch(store.finalized_checkpoint.epoch)
    assert block.slot > finalized_slot
    finalized_checkpoint_block = get_checkpoint_block(
        store,
        block.parent_root,
        store.finalized_checkpoint.epoch,
    )
    assert store.finalized_checkpoint.root == finalized_checkpoint_block

    state = store.block_states[block.parent_root].copy()
    state_transition(state, signed_block, validate_result=True)

    head = get_head(store)
    store.blocks[block_root] = block
    store.block_states[block_root] = state
    store.payload_timeliness_vote[block_root] = [None] * PTC_SIZE_PQ_DAS
    store.payload_data_availability_vote[block_root] = [None] * PTC_SIZE_PQ_DAS

    record_block_timeliness(store, block_root)
    update_proposer_boost_root(store, head.root, block_root)

    update_checkpoints(store, state.current_justified_checkpoint, state.finalized_checkpoint)
    compute_pulled_up_tip(store, block_root)
```

### Modified `on_attestation`

```python
def on_attestation(store: Store, attestation: Attestation, is_from_block: bool = False) -> None:
    """
    Run ``on_attestation`` upon receiving a new attestation. Committees and
    dual BLS/PQ keys are resolved at ``compute_epoch_at_slot(data.slot)`` rather
    than ``data.target.epoch`` so multi-epoch FFG rounds verify accurately.
    """
    validate_on_attestation(store, attestation, is_from_block)

    data = attestation.data
    store_target_checkpoint_state(store, data.target)

    att_epoch = compute_epoch_at_slot(data.slot)
    att_checkpoint = Checkpoint(
        epoch=att_epoch,
        root=get_checkpoint_block(store, data.beacon_block_root, att_epoch),
    )
    store_target_checkpoint_state(store, att_checkpoint)

    att_state = store.checkpoint_states[att_checkpoint]
    indexed_attestation = get_indexed_attestation(att_state, attestation)
    assert is_valid_indexed_attestation(att_state, indexed_attestation)

    update_latest_messages(store, indexed_attestation.attesting_indices, attestation)
```

### Modified `on_payload_attestation_message`

```python
def on_payload_attestation_message(
    store: Store,
    ptc_message: PayloadAttestationMessage,
) -> None:
    """
    Run ``on_payload_attestation_message`` upon receiving a gossip PTC vote.
    """
    data = ptc_message.data

    assert data.beacon_block_root in store.block_states
    state = store.block_states[data.beacon_block_root]

    if data.slot != state.slot:
        return

    ptc_indices = []
    ptc = get_ptc(state, data.slot)
    for ptc_index, validator_index in enumerate(ptc):
        if validator_index == ptc_message.validator_index:
            ptc_indices.append(ptc_index)

    assert len(ptc_indices) > 0
    assert data.slot == get_current_slot(store)
    assert verify_validator_signature(
        state,
        ptc_message.validator_index,
        compute_epoch_at_slot(data.slot),
        data,
        DOMAIN_PTC_ATTESTER,
        ptc_message.signature,
    )

    payload_timeliness_vote = store.payload_timeliness_vote[data.beacon_block_root]
    payload_data_availability_vote = store.payload_data_availability_vote[data.beacon_block_root]
    for ptc_index in ptc_indices:
        payload_timeliness_vote[ptc_index] = data.payload_present
        payload_data_availability_vote[ptc_index] = data.blob_data_available
```

### Modified `on_attester_slashing`

```python
def on_attester_slashing(store: Store, attester_slashing: AttesterSlashing) -> None:
    """
    Run ``on_attester_slashing`` using the head state so both legacy BLS and
    newly PQ-activated validators are verified accurately across FFG rounds.
    """
    attestation_1 = attester_slashing.attestation_1
    attestation_2 = attester_slashing.attestation_2
    assert is_slashable_attestation_data(attestation_1.data, attestation_2.data)
    state = get_head_state(store)
    assert is_valid_indexed_attestation(state, attestation_1)
    assert is_valid_indexed_attestation(state, attestation_2)

    indices = set(attestation_1.attesting_indices).intersection(attestation_2.attesting_indices)
    for index in indices:
        store.equivocating_indices.add(index)
```

## Helpers

### Modified `get_forkchoice_store`

```python
def get_forkchoice_store(anchor_state: BeaconState, anchor_block: BeaconBlock) -> Store:
    assert anchor_block.state_root == hash_tree_root(anchor_state)
    anchor_root = hash_tree_root(anchor_block)
    anchor_epoch = get_current_epoch(anchor_state)
    justified_checkpoint = Checkpoint(epoch=anchor_epoch, root=anchor_root)
    finalized_checkpoint = Checkpoint(epoch=anchor_epoch, root=anchor_root)
    genesis_time_ms = seconds_to_milliseconds(anchor_state.genesis_time)
    return Store(
        time_ms=compute_time_at_slot_ms(genesis_time_ms, anchor_state.slot),
        genesis_time_ms=genesis_time_ms,
        justified_checkpoint=justified_checkpoint,
        finalized_checkpoint=finalized_checkpoint,
        unrealized_justified_checkpoint=justified_checkpoint,
        unrealized_finalized_checkpoint=finalized_checkpoint,
        proposer_boost_root=Root(),
        equivocating_indices=set(),
        blocks={anchor_root: anchor_block.copy()},
        block_states={anchor_root: anchor_state.copy()},
        block_timeliness={anchor_root: [True, True]},
        checkpoint_states={justified_checkpoint: anchor_state.copy()},
        latest_messages={},
        unrealized_justifications={anchor_root: justified_checkpoint},
        payloads={},
        payload_timeliness_vote={anchor_root: [None] * PTC_SIZE_PQ_DAS},
        payload_data_availability_vote={anchor_root: [None] * PTC_SIZE_PQ_DAS},
    )
```

### Modified `get_checkpoint_state`

```python
def get_checkpoint_state(store: Store, checkpoint: Checkpoint) -> BeaconState:
    if checkpoint.epoch < PQ_DAS_FORK_EPOCH:
        checkpoint = Checkpoint(epoch=PQ_DAS_FORK_EPOCH, root=checkpoint.root)
    store_target_checkpoint_state(store, checkpoint)
    return store.checkpoint_states[checkpoint]
```

### Modified `validate_on_attestation`

```python
def validate_on_attestation(store: Store, attestation: Attestation, is_from_block: bool) -> None:
    data = attestation.data
    target = data.target
    att_epoch = compute_epoch_at_slot(data.slot)

    assert att_epoch >= PQ_DAS_FORK_EPOCH
    assert target.epoch >= PQ_DAS_FORK_EPOCH
    assert target.epoch <= att_epoch

    if not is_from_block:
        current_epoch = get_current_store_epoch(store)
        previous_epoch = saturating_sub(current_epoch, 1)
        assert att_epoch in (current_epoch, previous_epoch)

    assert target.root in store.blocks
    assert data.beacon_block_root in store.blocks
    block_slot = store.blocks[data.beacon_block_root].slot
    assert block_slot <= data.slot

    assert data.index in [0, 1]
    if block_slot == data.slot:
        assert data.index == 0
    if data.index == 1:
        assert is_payload_verified(store, data.beacon_block_root)

    assert target.root == get_checkpoint_block(store, data.beacon_block_root, target.epoch)
    assert get_current_slot(store) >= data.slot + 1
```

### New `has_payload_vote_margin`

```python
def has_payload_vote_margin(votes: Sequence[Boolean | None]) -> bool:
    """
    Return whether the votes in favor exceed those against by more than
    ``PROPOSER_SCORE_BOOST`` percent of ``votes``.
    """
    score = 0
    for vote in votes:
        if vote is None:
            continue
        if vote:
            score += 1
        else:
            score -= 1
    return score > len(votes) * PROPOSER_SCORE_BOOST // 100
```

### Modified `should_extend_payload`

```python
def should_extend_payload(store: Store, root: Root) -> bool:
    assert store.blocks[root].slot + 1 == get_current_slot(store)
    if not is_payload_verified(store, root):
        return False
    proposer_root = store.proposer_boost_root
    payload_is_timely = (
        payload_timeliness(store, root, timely=True)
        and has_payload_vote_margin(store.payload_timeliness_vote[root])
    )
    payload_data_is_available = (
        payload_data_availability(store, root, available=True)
        and has_payload_vote_margin(store.payload_data_availability_vote[root])
    )
    return (
        (payload_is_timely and payload_data_is_available)
        or proposer_root == Root()
        or store.blocks[proposer_root].parent_root != root
        or is_parent_node_full(store, store.blocks[proposer_root])
    )
```

### Modified `calculate_committee_fraction`

```python
def calculate_committee_fraction(state: BeaconState, committee_percent: Uint64) -> Gwei:
    """
    Scale ``PROPOSER_SCORE_BOOST`` and reorg thresholds to ONE audited committee
    weight (``total_unslashed_balance // (SLOTS_PER_EPOCH * S)``).
    """
    unslashed_and_active_indices: set[ValidatorIndex] = {
        index
        for index in get_active_validator_indices(state, get_current_epoch(state))
        if not state.validators[index].slashed
    }
    total_balance = get_total_balance(state, unslashed_and_active_indices)
    s = get_committee_count_per_slot(state, get_current_epoch(state))
    audited_committee_weight = total_balance // (Uint64(SLOTS_PER_EPOCH) * s)
    return Gwei((audited_committee_weight * committee_percent) // 100)
```

### Modified `is_finalization_ok`

```python
def is_finalization_ok(store: Store, slot: Slot) -> bool:
    """
    Measure finalization health in FFG rounds so multi-epoch rounds do not
    falsely disable proposer reorgs.
    """
    head_state = get_head_state(store)
    rounds_since_finalization = saturating_sub(
        head_state.current_ffg_round, head_state.finalized_round
    )
    return rounds_since_finalization <= REORG_MAX_EPOCHS_SINCE_FINALIZATION
```

### Modified `is_head_weak`

```python
def is_head_weak(store: Store, head_root: Root) -> bool:
    """
    Compare ``head_root`` weight against ``REORG_HEAD_WEIGHT_THRESHOLD`` of ONE
    audited committee, normalizing equivocator stake by ``S`` and guarding
    against newly deposited mid-round validators absent from ``justified_state``.
    """
    justified_state = get_checkpoint_state(store, store.justified_checkpoint)
    reorg_threshold = calculate_committee_fraction(justified_state, REORG_HEAD_WEIGHT_THRESHOLD)

    head_state = store.block_states[head_root]
    head_block = store.blocks[head_root]
    epoch = compute_epoch_at_slot(head_block.slot)
    head_node = ForkChoiceNode(root=head_root, payload_status=PAYLOAD_STATUS_PENDING)
    head_weight = get_attestation_score(store, head_node, justified_state)

    committees_per_slot = get_committee_count_per_slot(head_state, epoch)
    equivocating_weight = Gwei(0)
    for c_index in range(committees_per_slot):
        committee = get_beacon_committee(head_state, head_block.slot, CommitteeIndex(c_index))
        equivocating_weight += Gwei(
            sum(
                justified_state.validators[index].effective_balance
                for index in committee
                if index in store.equivocating_indices and index < len(justified_state.validators)
            )
        )
    head_weight += Gwei(equivocating_weight // committees_per_slot)

    return head_weight < reorg_threshold
```

### Modified `get_current_target`

```python
def get_current_target(store: Store) -> Checkpoint:
    """
    Return the active FFG round target checkpoint on the head branch.
    """
    head = get_head(store).root
    state = get_pulled_up_head_state(store)
    return get_checkpoint_for_block(store, head, state.current_round_start_epoch)
```

### Modified `get_current_target_score`

```python
def get_current_target_score(store: Store) -> Gwei:
    """
    Return FFG support for the active FFG round target using LMD-GHOST votes
    cast in epochs ``>= state.current_round_start_epoch``.
    """
    target = get_current_target(store)
    state = get_pulled_up_head_state(store)
    round_start_epoch = state.current_round_start_epoch
    unslashed_and_active_indices = [
        index
        for index in get_active_validator_indices(state, get_current_epoch(state))
        if not state.validators[index].slashed
    ]
    return Gwei(
        sum(
            state.validators[index].effective_balance
            for index in unslashed_and_active_indices
            if (
                index in store.latest_messages
                and index not in store.equivocating_indices
                and get_latest_message_epoch(store.latest_messages[index]) >= round_start_epoch
                and target
                == get_checkpoint_for_block(
                    store,
                    store.latest_messages[index].root,
                    round_start_epoch,
                )
            )
        )
    )
```

### New `should_abandon_block_from_sampled_subnets`

```python
def should_abandon_block_from_sampled_subnets(
    state: BeaconState,
    slot: Slot,
    block_root: Root,
    sampled_subnets: Sequence[SubnetID],
    observed_votes: dict[ValidatorIndex, Root],
) -> bool:
    """
    Conservative high-margin sampled block abandonment ("block disbandonment").
    Returns ``True`` ONLY when:
      1. At least ``SAMPLED_ABANDONMENT_MIN_OBSERVATION_BPS`` (80%) of the
         unslashed stake assigned to ``sampled_subnets`` at ``slot`` has been
         observed with verified off-chain votes, AND
      2. At least ``SAMPLED_ABANDONMENT_AGAINST_THRESHOLD_BPS`` (70%) of that
         observed stake voted AGAINST ``block_root``.
    Near-50/50 splits never trigger abandonment, preventing oscillation.
    """
    epoch = compute_epoch_at_slot(slot)
    committees_per_slot = get_committee_count_per_slot(state, epoch)
    subnet_set = set(sampled_subnets)

    sampled_validators: set[ValidatorIndex] = set()
    for c_idx in range(committees_per_slot):
        subnet = compute_subnet_for_attestation(committees_per_slot, slot, CommitteeIndex(c_idx))
        if subnet in subnet_set:
            for index in get_beacon_committee(state, slot, CommitteeIndex(c_idx)):
                if not state.validators[index].slashed:
                    sampled_validators.add(index)

    if len(sampled_validators) == 0:
        return False

    total_sampled_stake = Gwei(
        sum(state.validators[index].effective_balance for index in sampled_validators)
    )
    if total_sampled_stake == 0:
        return False

    observed_stake = Gwei(0)
    against_stake = Gwei(0)
    for index in sampled_validators:
        if index in observed_votes:
            balance = state.validators[index].effective_balance
            observed_stake += balance
            if observed_votes[index] != block_root:
                against_stake += balance

    if observed_stake * SAMPLED_ABANDONMENT_SCALE < (
        total_sampled_stake * SAMPLED_ABANDONMENT_MIN_OBSERVATION_BPS
    ):
        return False

    return against_stake * SAMPLED_ABANDONMENT_SCALE >= (
        observed_stake * SAMPLED_ABANDONMENT_AGAINST_THRESHOLD_BPS
    )
```

### New `is_supernode_ffg_confirmed`

```python
def is_supernode_ffg_confirmed(
    state: BeaconState,
    supernode_target_votes: set[ValidatorIndex],
) -> bool:
    """
    Return ``True`` iff an exchange/bridge supernode subscribing to all
    ``PQ_DAS_SUBNET_COUNT`` subnets has observed verified slashable target votes
    from >= 2/3 of total active effective balance (~1 epoch / 6.4 min finality).
    """
    epoch = get_current_epoch(state)
    active_unslashed_voters = {
        index
        for index in supernode_target_votes
        if index < len(state.validators)
        and is_active_validator(state.validators[index], epoch)
        and not state.validators[index].slashed
    }
    if len(active_unslashed_voters) == 0:
        return False
    voted_balance = get_total_balance(state, active_unslashed_voters)
    total_active_balance = get_total_active_balance(state)
    return voted_balance * 3 >= total_active_balance * 2
```
