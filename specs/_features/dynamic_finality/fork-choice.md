# Dynamic finality for Heze -- Fork choice

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Store](#store)
  - [Modified `Store`](#modified-store)
  - [Modified `get_forkchoice_store`](#modified-get_forkchoice_store)
- [Helpers](#helpers)
  - [New `get_branch_epoch_at_slot`](#new-get_branch_epoch_at_slot)
  - [Modified `get_current_store_epoch`](#modified-get_current_store_epoch)
  - [New `get_branch_epoch_start_slot`](#new-get_branch_epoch_start_slot)
  - [Modified `get_checkpoint_block`](#modified-get_checkpoint_block)
  - [New `get_finalized_checkpoint_slot`](#new-get_finalized_checkpoint_slot)
  - [New `is_after_finalized_checkpoint`](#new-is_after_finalized_checkpoint)
  - [Modified `get_voting_source`](#modified-get_voting_source)
  - [Modified `filter_node_tree`](#modified-filter_node_tree)
  - [Modified `store_target_checkpoint_state`](#modified-store_target_checkpoint_state)
  - [Modified `calculate_committee_fraction`](#modified-calculate_committee_fraction)
  - [Modified `get_proposer_score`](#modified-get_proposer_score)
  - [Modified `is_head_weak`](#modified-is_head_weak)
  - [Modified `is_parent_strong`](#modified-is_parent_strong)
  - [Modified `is_finalization_ok`](#modified-is_finalization_ok)
  - [Modified `get_proposer_head`](#modified-get_proposer_head)
  - [Modified `get_shuffling_dependent_root`](#modified-get_shuffling_dependent_root)
  - [Modified `update_proposer_boost_root`](#modified-update_proposer_boost_root)
  - [Modified `update_checkpoints`](#modified-update_checkpoints)
  - [Modified `compute_pulled_up_tip`](#modified-compute_pulled_up_tip)
  - [Modified `on_tick_per_slot`](#modified-on_tick_per_slot)
  - [Modified `validate_target_epoch_against_current_time`](#modified-validate_target_epoch_against_current_time)
  - [Modified `validate_on_attestation`](#modified-validate_on_attestation)
- [Handlers](#handlers)
  - [Modified `on_block`](#modified-on_block)

<!-- mdformat-toc end -->

## Introduction

Fork choice uses a candidate's own epoch schedule for attestation validation and
voting source selection. A skipped checkpoint uses the ancestor at the scheduled
start slot. A finalized checkpoint fixes that slot for filtering other branches.
A tip's unrealized checkpoints become eligible for promotion when its own epoch
ends.

This research fork choice starts from a post-upgrade checkpoint. Accountable
safety and liveness under schedule divergence need analysis before deployment.
For example, the same validator can have duties in the same slot on branches
with different target epochs. The existing slashing rules use source and target
epochs, so the protocol needs to establish which branch changes honest
validators can vote for without risking accountability or liveness.

## Store

### Modified `Store`

```python
@dataclass
class Store:
    time_ms: Uint64
    genesis_time_ms: Uint64
    # [New in DynamicFinality]
    anchor_root: Root
    justified_checkpoint: Checkpoint
    finalized_checkpoint: Checkpoint
    unrealized_justified_checkpoint: Checkpoint
    unrealized_finalized_checkpoint: Checkpoint
    proposer_boost_root: Root
    equivocating_indices: set[ValidatorIndex]
    blocks: dict[Root, BeaconBlock]
    block_states: dict[Root, BeaconState]
    # [Modified in Gloas:EIP7732]
    block_timeliness: dict[Root, list[bool]]
    checkpoint_states: dict[Checkpoint, BeaconState]
    latest_messages: dict[ValidatorIndex, LatestMessage]
    unrealized_justifications: dict[Root, Checkpoint]
    # [New in DynamicFinality]
    pending_checkpoint_updates: dict[Root, tuple[Slot, Checkpoint, Checkpoint]]
    # [New in Gloas:EIP7732]
    payloads: dict[Root, ExecutionPayloadEnvelope]
    # [New in Gloas:EIP7732]
    payload_timeliness_vote: dict[Root, list[Boolean | None]]
    # [New in Gloas:EIP7732]
    payload_data_availability_vote: dict[Root, list[Boolean | None]]
```

### Modified `get_forkchoice_store`

```python
def get_forkchoice_store(anchor_state: BeaconState, anchor_block: BeaconBlock) -> Store:
    assert anchor_block.state_root == hash_tree_root(anchor_state)
    anchor_root = hash_tree_root(anchor_block)
    anchor_epoch = get_current_epoch(anchor_state)
    # [New in DynamicFinality]
    assert anchor_state.slot == get_epoch_start_slot(anchor_state, anchor_epoch)
    justified_checkpoint = Checkpoint(epoch=anchor_epoch, root=anchor_root)
    finalized_checkpoint = Checkpoint(epoch=anchor_epoch, root=anchor_root)
    genesis_time_ms = seconds_to_milliseconds(anchor_state.genesis_time)
    return Store(
        time_ms=compute_time_at_slot_ms(genesis_time_ms, anchor_state.slot),
        genesis_time_ms=genesis_time_ms,
        # [New in DynamicFinality]
        anchor_root=anchor_root,
        justified_checkpoint=justified_checkpoint,
        finalized_checkpoint=finalized_checkpoint,
        unrealized_justified_checkpoint=justified_checkpoint,
        unrealized_finalized_checkpoint=finalized_checkpoint,
        proposer_boost_root=Root(),
        equivocating_indices=set(),
        blocks={anchor_root: anchor_block.copy()},
        block_states={anchor_root: anchor_state.copy()},
        # [New in Gloas:EIP7732]
        block_timeliness={anchor_root: [True, True]},
        checkpoint_states={justified_checkpoint: anchor_state.copy()},
        latest_messages={},
        unrealized_justifications={anchor_root: justified_checkpoint},
        # [New in DynamicFinality]
        pending_checkpoint_updates={},
        # [New in Gloas:EIP7732]
        payloads={},
        # [New in Gloas:EIP7732]
        payload_timeliness_vote={anchor_root: [None] * PTC_SIZE},
        # [New in Gloas:EIP7732]
        payload_data_availability_vote={anchor_root: [None] * PTC_SIZE},
    )
```

## Helpers

### New `get_branch_epoch_at_slot`

```python
def get_branch_epoch_at_slot(store: Store, root: Root, slot: Slot) -> Epoch:
    """
    Resolve a slot on the chain of the given root, projecting missing slots.
    """
    state = store.block_states[root]
    if slot >= get_epoch_start_slot(state, get_current_epoch(state) + MAX_SEED_LOOKAHEAD):
        state = state.copy()
        process_slots(state, slot)
    return get_epoch_at_slot(state, slot)
```

### Modified `get_current_store_epoch`

```python
def get_current_store_epoch(store: Store) -> Epoch:
    # [Modified in DynamicFinality]
    return get_branch_epoch_at_slot(store, get_head(store).root, get_current_slot(store))
```

### New `get_branch_epoch_start_slot`

```python
def get_branch_epoch_start_slot(state: BeaconState, epoch: Epoch) -> Slot:
    """
    Resolve a checkpoint boundary, including after a long run of empty slots.
    """
    if epoch > get_current_epoch(state) + MAX_SEED_LOOKAHEAD:
        state = state.copy()
        while epoch > get_current_epoch(state) + MAX_SEED_LOOKAHEAD:
            process_slots(state, state.epoch_start_slots[-1])
    return get_epoch_start_slot(state, epoch)
```

### Modified `get_checkpoint_block`

```python
def get_checkpoint_block(store: Store, root: Root, epoch: Epoch) -> Root:
    """
    Compute the checkpoint block for epoch ``epoch`` in the chain of block ``root``
    """
    # [Modified in DynamicFinality]
    epoch_first_slot = get_branch_epoch_start_slot(store.block_states[root], epoch)
    # [Modified in Gloas:EIP7732]
    node = ForkChoiceNode(root=root, payload_status=PAYLOAD_STATUS_PENDING)
    return get_ancestor(store, node, epoch_first_slot).root
```

### New `get_finalized_checkpoint_slot`

```python
def get_finalized_checkpoint_slot(store: Store) -> Slot:
    """
    Return the finalized checkpoint boundary on its own branch.
    """
    checkpoint = store.finalized_checkpoint
    return get_branch_epoch_start_slot(store.block_states[checkpoint.root], checkpoint.epoch)
```

### New `is_after_finalized_checkpoint`

```python
def is_after_finalized_checkpoint(store: Store, root: Root) -> bool:
    """
    Check ancestry at the finalized checkpoint's own boundary.
    """
    node = ForkChoiceNode(root=root, payload_status=PAYLOAD_STATUS_PENDING)
    return get_ancestor(store, node, get_finalized_checkpoint_slot(store)).root == (
        store.finalized_checkpoint.root
    )
```

### Modified `get_voting_source`

```python
def get_voting_source(store: Store, block_root: Root) -> Checkpoint:
    """
    Compute the voting source checkpoint in event that block with root ``block_root`` is the head block
    """
    # [Modified in DynamicFinality]
    state = store.block_states[block_root]
    current_epoch = get_branch_epoch_at_slot(store, block_root, get_current_slot(store))
    block_epoch = get_current_epoch(state)
    if current_epoch > block_epoch:
        # The block is from a prior epoch, the voting source will be pulled-up
        return store.unrealized_justifications[block_root]
    else:
        # The block is not from a prior epoch, therefore the voting source is not pulled up
        head_state = store.block_states[block_root]
        return head_state.current_justified_checkpoint
```

### Modified `filter_node_tree`

```python
def filter_node_tree(store: Store, node: ForkChoiceNode) -> Sequence[ForkChoiceNode]:
    children = get_node_children(store, node)

    # If any children branches contain expected finalized/justified checkpoints,
    # include this node and those descendants in the filtered node tree.
    if any(children):
        viable_nodes: list[ForkChoiceNode] = []
        for child in children:
            viable_nodes.extend(filter_node_tree(store, child))
        if any(viable_nodes):
            return viable_nodes + [node]
        return []

    # [Modified in DynamicFinality]
    current_epoch = get_branch_epoch_at_slot(store, node.root, get_current_slot(store))
    voting_source = get_voting_source(store, node.root)

    # The voting source should be either at the same height as the store's justified checkpoint or
    # not more than two epochs ago
    correct_justified = (
        store.justified_checkpoint.epoch == GENESIS_EPOCH
        or voting_source.epoch == store.justified_checkpoint.epoch
        or voting_source.epoch + 2 >= current_epoch
    )

    # [Modified in DynamicFinality]
    correct_finalized = is_after_finalized_checkpoint(store, node.root)

    # If expected finalized/justified, add to viable node tree and signal viability to parent.
    if correct_justified and correct_finalized:
        return [node]

    # Otherwise, branch not viable
    return []
```

### Modified `store_target_checkpoint_state`

```python
def store_target_checkpoint_state(store: Store, target: Checkpoint) -> None:
    # Store target checkpoint state if not yet seen
    if target not in store.checkpoint_states:
        base_state = store.block_states[target.root].copy()
        # [Modified in DynamicFinality]
        start_slot = get_branch_epoch_start_slot(base_state, target.epoch)
        if base_state.slot < start_slot:
            process_slots(base_state, start_slot)
        store.checkpoint_states[target] = base_state
```

### Modified `calculate_committee_fraction`

```python
def calculate_committee_fraction(
    state: BeaconState,
    committee_percent: Uint64,
    # [New in DynamicFinality]
    epoch_length: Slot | None = None,
) -> Gwei:
    unslashed_and_active_indices: set[ValidatorIndex] = set()
    for index in get_active_validator_indices(state, get_current_epoch(state)):
        if not state.validators[index].slashed:
            unslashed_and_active_indices.add(index)
    total_balance = get_total_balance(state, unslashed_and_active_indices)
    # [Modified in DynamicFinality]
    if epoch_length is None:
        epoch_length = get_epoch_length(state, get_current_epoch(state))
    committee_weight = total_balance // Uint64(epoch_length)
    return (committee_weight * committee_percent) // 100
```

### Modified `get_proposer_score`

```python
def get_proposer_score(store: Store) -> Gwei:
    justified_checkpoint_state = store.checkpoint_states[store.justified_checkpoint]
    # [Modified in DynamicFinality]
    if store.proposer_boost_root in store.block_states:
        boost_state = store.block_states[store.proposer_boost_root]
        epoch_length = get_epoch_length(boost_state, get_current_epoch(boost_state))
    else:
        slot = get_current_slot(store)
        epoch = get_branch_epoch_at_slot(store, store.justified_checkpoint.root, slot)
        epoch_length = get_branch_epoch_start_slot(
            justified_checkpoint_state, epoch + 1
        ) - get_branch_epoch_start_slot(justified_checkpoint_state, epoch)
    return calculate_committee_fraction(
        justified_checkpoint_state, PROPOSER_SCORE_BOOST, epoch_length
    )
```

### Modified `is_head_weak`

```python
def is_head_weak(store: Store, head_root: Root) -> bool:
    # Calculate weight threshold for weak head
    justified_state = store.checkpoint_states[store.justified_checkpoint]
    head_state = store.block_states[head_root]
    head_block = store.blocks[head_root]
    # [Modified in DynamicFinality]
    epoch = get_current_epoch(head_state)
    reorg_threshold = calculate_committee_fraction(
        justified_state, REORG_HEAD_WEIGHT_THRESHOLD, get_epoch_length(head_state, epoch)
    )

    # Compute head weight including equivocations
    # [Modified in Gloas:EIP7732]
    head_node = ForkChoiceNode(root=head_root, payload_status=PAYLOAD_STATUS_PENDING)
    head_weight = get_attestation_score(store, head_node, justified_state)
    for index in range(get_committee_count_per_slot(head_state, epoch)):
        committee = get_beacon_committee(head_state, head_block.slot, CommitteeIndex(index))
        head_weight += Gwei(
            sum(
                justified_state.validators[index].effective_balance
                for index in committee
                if index in store.equivocating_indices
            )
        )

    return head_weight < reorg_threshold
```

### Modified `is_parent_strong`

```python
def is_parent_strong(store: Store, root: Root) -> bool:
    justified_state = store.checkpoint_states[store.justified_checkpoint]
    parent_root = store.blocks[root].parent_root
    # [Modified in DynamicFinality]
    justified_epoch = get_current_epoch(justified_state)
    eligible_indices = {
        index
        for index in get_active_validator_indices(justified_state, justified_epoch)
        if not justified_state.validators[index].slashed
    }
    committee_indices: set[ValidatorIndex] = set()
    for block_root in (parent_root, root):
        block = store.blocks[block_root]
        state = store.block_states[block_root]
        epoch = get_current_epoch(state)
        for index in range(get_committee_count_per_slot(state, epoch)):
            committee_indices.update(get_beacon_committee(state, block.slot, CommitteeIndex(index)))
    two_slot_balance = get_total_balance(
        justified_state, committee_indices.intersection(eligible_indices)
    )
    parent_threshold = (two_slot_balance * REORG_PARENT_WEIGHT_THRESHOLD) // 200
    # [Modified in Gloas:EIP7732]
    parent_node = ForkChoiceNode(root=parent_root, payload_status=PAYLOAD_STATUS_PENDING)
    parent_weight = get_attestation_score(store, parent_node, justified_state)
    return parent_weight > parent_threshold
```

### Modified `is_finalization_ok`

```python
def is_finalization_ok(store: Store, root: Root, slot: Slot) -> bool:
    # [Modified in DynamicFinality]
    epoch = get_branch_epoch_at_slot(store, root, slot)
    epochs_since_finalization = saturating_sub(epoch, store.finalized_checkpoint.epoch)
    if epochs_since_finalization <= REORG_MAX_EPOCHS_SINCE_FINALIZATION:
        return True
    slots_since_finalization = saturating_sub(slot, get_finalized_checkpoint_slot(store))
    return slots_since_finalization <= Slot(REORG_MAX_EPOCHS_SINCE_FINALIZATION) * SLOTS_PER_EPOCH
```

### Modified `get_proposer_head`

```python
def get_proposer_head(store: Store, head_node: ForkChoiceNode, slot: Slot) -> ForkChoiceNode:
    head_block = store.blocks[head_node.root]
    parent_root = head_block.parent_root
    # [New in DynamicFinality]
    if parent_root not in store.blocks:
        return head_node
    parent_block = store.blocks[parent_root]
    # [Modified in Gloas:EIP7732]
    parent_payload_status = get_parent_payload_status(store, head_block)
    parent_node = ForkChoiceNode(root=parent_root, payload_status=parent_payload_status)

    # Only re-org the head block if it arrived later than the attestation deadline.
    head_late = is_head_late(store, head_node.root)

    # Ensure that the FFG information of the new head will be competitive with the current head.
    ffg_competitive = is_ffg_competitive(store, head_node.root, parent_root)

    # Do not re-org if the chain is not finalizing with acceptable frequency.
    # [Modified in DynamicFinality]
    finalization_ok = is_finalization_ok(store, head_node.root, slot)

    # Only re-org if we are proposing on-time.
    proposing_on_time = is_proposing_on_time(store)

    # Only re-org a single slot at most.
    parent_slot_ok = parent_block.slot + 1 == head_block.slot
    current_time_ok = head_block.slot + 1 == slot
    single_slot_reorg = parent_slot_ok and current_time_ok

    # Check that the head has few enough votes to be overpowered by our proposer boost.
    assert store.proposer_boost_root != head_node.root  # ensure boost has worn off
    head_weak = is_head_weak(store, head_node.root)

    # Check that the missing votes are assigned to the parent and not being hoarded.
    parent_strong = is_parent_strong(store, head_node.root)

    # Re-org more aggressively if there is a proposer equivocation in the previous slot.
    proposer_equivocation = is_proposer_equivocation(store, head_node.root)

    if all([
        head_late,
        ffg_competitive,
        finalization_ok,
        proposing_on_time,
        single_slot_reorg,
        head_weak,
        parent_strong,
    ]):
        # We can re-org the current head by building upon its parent node.
        return parent_node
    elif all([head_weak, current_time_ok, proposer_equivocation]):
        return parent_node
    else:
        return head_node
```

### Modified `get_shuffling_dependent_root`

```python
def get_shuffling_dependent_root(store: Store, root: Root, epoch: Epoch) -> Root:
    # [Modified in Gloas:EIP7732]
    node = ForkChoiceNode(
        root=root,
        payload_status=PAYLOAD_STATUS_PENDING,
    )
    # [Modified in DynamicFinality]
    lookahead_epoch = saturating_sub(epoch, MIN_SEED_LOOKAHEAD)
    state = store.block_states[root]
    dependent_slot = saturating_sub(get_branch_epoch_start_slot(state, lookahead_epoch), 1)
    dependent_slot = max(dependent_slot, store.blocks[store.anchor_root].slot)
    return get_ancestor(store, node, dependent_slot).root
```

### Modified `update_proposer_boost_root`

```python
def update_proposer_boost_root(store: Store, head: Root, root: Root) -> None:
    is_first_block = store.proposer_boost_root == Root()
    # [Modified in Gloas:EIP7732]
    is_timely = store.block_timeliness[root][ATTESTATION_TIMELINESS_INDEX]
    # [Modified in DynamicFinality]
    slot = get_current_slot(store)
    head_epoch = get_branch_epoch_at_slot(store, head, slot)
    block_epoch = get_current_epoch(store.block_states[root])
    head_dependent_root = get_shuffling_dependent_root(store, head, head_epoch)
    block_dependent_root = get_shuffling_dependent_root(store, root, block_epoch)
    is_same_dependent_root = (
        head_epoch == block_epoch and head_dependent_root == block_dependent_root
    )

    # Add proposer score boost if the block is timely, not conflicting with an
    # existing block, with the same dependent root as the canonical chain head.
    if is_timely and is_first_block and is_same_dependent_root:
        store.proposer_boost_root = root
```

### Modified `update_checkpoints`

```python
def update_checkpoints(
    store: Store, justified_checkpoint: Checkpoint, finalized_checkpoint: Checkpoint
) -> None:
    """
    Update checkpoints in store if necessary
    """
    # Update justified checkpoint
    if justified_checkpoint.epoch > store.justified_checkpoint.epoch:
        store.justified_checkpoint = justified_checkpoint
        # [New in DynamicFinality]
        store_target_checkpoint_state(store, justified_checkpoint)

    # Update finalized checkpoint
    if finalized_checkpoint.epoch > store.finalized_checkpoint.epoch:
        store.finalized_checkpoint = finalized_checkpoint
```

### Modified `compute_pulled_up_tip`

```python
def compute_pulled_up_tip(store: Store, block_root: Root) -> None:
    state = store.block_states[block_root].copy()
    # [New in DynamicFinality]
    if state.slot == get_epoch_start_slot(state, get_current_epoch(state)):
        state.current_epoch_checkpoint_root = block_root
    process_justification_and_finalization(state)
    justified = state.current_justified_checkpoint
    finalized = state.finalized_checkpoint
    store.unrealized_justifications[block_root] = justified
    update_unrealized_checkpoints(store, justified, finalized)

    # [Modified in DynamicFinality]
    boundary = state.epoch_start_slots[-1]
    if get_current_slot(store) >= boundary:
        update_checkpoints(store, justified, finalized)
    else:
        store.pending_checkpoint_updates[block_root] = (boundary, justified, finalized)
```

### Modified `on_tick_per_slot`

```python
def on_tick_per_slot(store: Store, time_ms: Uint64) -> None:
    previous_slot = get_current_slot(store)
    store.time_ms = time_ms
    current_slot = get_current_slot(store)
    if current_slot > previous_slot:
        store.proposer_boost_root = Root()

    # [Modified in DynamicFinality]
    ready_roots = [
        root
        for root in sorted(store.pending_checkpoint_updates)
        if store.pending_checkpoint_updates[root][0] <= current_slot
    ]
    for root in sorted(
        ready_roots, key=lambda root: (store.pending_checkpoint_updates[root][2].epoch, root)
    ):
        _, justified, finalized = store.pending_checkpoint_updates[root]
        if finalized.epoch > store.finalized_checkpoint.epoch and is_after_finalized_checkpoint(
            store, root
        ):
            update_checkpoints(store, justified, finalized)
            if not is_after_finalized_checkpoint(store, store.justified_checkpoint.root):
                store.justified_checkpoint = justified
                store_target_checkpoint_state(store, justified)
    for root in ready_roots:
        _, justified, finalized = store.pending_checkpoint_updates.pop(root)
        if is_after_finalized_checkpoint(store, root):
            update_checkpoints(store, justified, finalized)
```

### Modified `validate_target_epoch_against_current_time`

```python
def validate_target_epoch_against_current_time(store: Store, attestation: Attestation) -> None:
    target = attestation.data.target

    # Attestations must be from the current or previous epoch
    # [Modified in DynamicFinality]
    current_epoch = get_branch_epoch_at_slot(
        store, attestation.data.beacon_block_root, get_current_slot(store)
    )
    previous_epoch = saturating_sub(current_epoch, 1)
    # If attestation target is from a future epoch, delay consideration until the epoch arrives
    assert target.epoch in [current_epoch, previous_epoch]
```

### Modified `validate_on_attestation`

```python
def validate_on_attestation(store: Store, attestation: Attestation, is_from_block: bool) -> None:
    target = attestation.data.target

    # Attestation target must be for a known block. If target block
    # is unknown, delay consideration until block is found.
    assert target.root in store.blocks

    # Attestations must be for a known block. If block
    # is unknown, delay consideration until the block is found.
    assert attestation.data.beacon_block_root in store.blocks
    # Attestations must not be for blocks in the future.
    # If not, the attestation should not be considered.
    block_slot = store.blocks[attestation.data.beacon_block_root].slot
    assert block_slot <= attestation.data.slot < get_current_slot(store)

    # [Modified in DynamicFinality]
    block_root = attestation.data.beacon_block_root
    assert target.epoch == get_branch_epoch_at_slot(store, block_root, attestation.data.slot)
    if not is_from_block:
        validate_target_epoch_against_current_time(store, attestation)

    # [New in Gloas:EIP7732]
    assert attestation.data.index in [0, 1]
    if block_slot == attestation.data.slot:
        assert attestation.data.index == 0
    # [New in Gloas:EIP7732]
    # If attesting for a full node, the payload must be known
    if attestation.data.index == 1:
        assert is_payload_verified(store, attestation.data.beacon_block_root)

    # LMD vote must be consistent with FFG vote target
    assert target.root == get_checkpoint_block(
        store, attestation.data.beacon_block_root, target.epoch
    )
```

## Handlers

### Modified `on_block`

```python
def on_block(store: Store, signed_block: SignedBeaconBlock) -> None:
    """
    Run ``on_block`` upon receiving a new block.
    """
    block = signed_block.message
    block_root = hash_tree_root(block)

    # Return early if the block is already known
    if block_root in store.blocks:
        return

    # Parent block must be known
    assert block.parent_root in store.block_states

    # If this block builds on the parent's full payload, that payload must
    # have been verified by on_execution_payload_envelope
    if is_parent_node_full(store, block):
        assert is_payload_verified(store, block.parent_root)

    # Blocks cannot be in the future. If they are, their consideration must be delayed until they are in the past.
    current_slot = get_current_slot(store)
    assert current_slot >= block.slot

    # Check that block is later than the finalized epoch slot (optimization to reduce calls to get_ancestor)
    # [Modified in DynamicFinality]
    assert block.slot > get_finalized_checkpoint_slot(store)
    assert is_after_finalized_checkpoint(store, block.parent_root)

    # Make a copy of the state to avoid mutability issues
    state = store.block_states[block.parent_root].copy()

    # Check the block is valid and compute the post-state
    state_transition(state, signed_block, validate_result=True)

    # Compute head before applying the block
    head = get_head(store)
    # Add new block to the store
    store.blocks[block_root] = block
    # Add new state for this block to the store
    store.block_states[block_root] = state
    # Add a new PTC voting for this block to the store
    store.payload_timeliness_vote[block_root] = [None] * PTC_SIZE
    store.payload_data_availability_vote[block_root] = [None] * PTC_SIZE

    # Notify the store about the payload_attestations in the block
    notify_ptc_messages(store, state, block.body.payload_attestations)

    record_block_timeliness(store, block_root)
    update_proposer_boost_root(store, head.root, block_root)

    # Update checkpoints in store if necessary
    update_checkpoints(store, state.current_justified_checkpoint, state.finalized_checkpoint)

    # Eagerly compute unrealized justification and finality.
    compute_pulled_up_tip(store, block_root)
```
