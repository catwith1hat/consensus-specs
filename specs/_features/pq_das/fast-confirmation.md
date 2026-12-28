# PQ-DAS -- Fast Confirmation

*Note*: This document specifies the PQ-DAS Fast Confirmation Rule (FCR) for
supernodes observing the unsampled 128-subnet attestation broadcast, adapting
[Phase 0 FCR](../../phase0/fast-confirmation.md) and
[Gloas FCR](../../gloas/fast-confirmation.md) to PQ-DAS's separation between
lean-node audited fork choice and full-stake unsampled gossip.

## Introduction

Under PQ-DAS, canonical fork choice (`Store`) on lean nodes updates
`store.latest_messages` from on-chain secret-audited attestations (`1/S` of
slot stake) and scales `PROPOSER_SCORE_BOOST` accordingly. Meanwhile, all
active validators broadcast valid, on-chain slashable `SingleAttestation`
messages every epoch across `PQ_DAS_SUBNET_COUNT` (= 128) subnets.

A supernode (exchange, bridge, or rollup sequencer) subscribed to all 128
subnets runs `SupernodeFastConfirmationStore` alongside its canonical `Store`:

1. **Zero fork-choice divergence:** Unsampled gossip votes are ingested via
   `on_supernode_single_attestation` into `gossip_latest_messages` without
   mutating `store.latest_messages`, keeping `get_head(store)` identical to
   lean nodes.
2. **Unsampled 12-second fast confirmation:** LMD-GHOST safety is evaluated over
   100% of each slot's unsampled committee weight against the full-slot
   proposer boost plus a finite-sample concentration margin (`0` when `S == 1`).
3. **Continuous confirmation across multi-epoch FFG rounds:** Off-chain FFG
   justification (`supernode_justified_checkpoint`) tracks `>= 2/3` of total
   active stake directly from the 128-subnet broadcast (~1 epoch), so blocks
   continue confirming every slot throughout multi-epoch on-chain FFG rounds.
4. **Automatic slashing-evidence generation:** Any equivocation, FFG double
   vote, or FFG surround vote detected across the 128 subnets immediately marks
   the validator in `gossip_equivocating_indices` and returns an on-chain
   `AttesterSlashing`.

## Constants

| Name                              | Value           |
| --------------------------------- | --------------- |
| `SUPERNODE_SAMPLING_MARGIN_BPS`   | `Uint64(300)`   |
| `SUPERNODE_SAMPLING_MARGIN_SCALE` | `Uint64(10000)` |

## Fast Confirmation Rule

### Helpers

#### New `SupernodeFastConfirmationStore`

```python
@dataclass
class SupernodeFastConfirmationStore:
    store: Store
    confirmed_root: Root
    gossip_latest_messages: dict[ValidatorIndex, LatestMessage]
    gossip_equivocating_indices: set[ValidatorIndex]
    epoch_evidence: dict[tuple[Epoch, ValidatorIndex], tuple[AttestationData, ConsensusSignature]]
    round_evidence: dict[ValidatorIndex, dict[Epoch, tuple[AttestationData, ConsensusSignature]]]
    supernode_target_votes: dict[Checkpoint, set[ValidatorIndex]]
    supernode_justified_checkpoint: Checkpoint
    previous_epoch_observed_justified_checkpoint: Checkpoint
    current_epoch_observed_justified_checkpoint: Checkpoint
    previous_epoch_greatest_justified_checkpoint: Checkpoint
    previous_slot_head: Root
    current_slot_head: Root
```

#### New `get_supernode_fast_confirmation_store`

```python
def get_supernode_fast_confirmation_store(store: Store) -> SupernodeFastConfirmationStore:
    """
    Initialize a ``SupernodeFastConfirmationStore`` alongside a canonical
    ``Store``, conservatively starting from ``store.finalized_checkpoint``.
    """
    return SupernodeFastConfirmationStore(
        store=store,
        confirmed_root=store.finalized_checkpoint.root,
        gossip_latest_messages={},
        gossip_equivocating_indices=set(store.equivocating_indices),
        epoch_evidence={},
        round_evidence={},
        supernode_target_votes={},
        supernode_justified_checkpoint=store.justified_checkpoint,
        previous_epoch_observed_justified_checkpoint=store.finalized_checkpoint,
        current_epoch_observed_justified_checkpoint=store.finalized_checkpoint,
        previous_epoch_greatest_justified_checkpoint=store.justified_checkpoint,
        previous_slot_head=store.finalized_checkpoint.root,
        current_slot_head=store.finalized_checkpoint.root,
    )
```

#### New `build_single_attester_slashing`

```python
def build_single_attester_slashing(
    attester_index: ValidatorIndex,
    data_1: AttestationData,
    signature_1: ConsensusSignature,
    data_2: AttestationData,
    signature_2: ConsensusSignature,
) -> AttesterSlashing:
    """
    Construct a 1-validator on-chain ``AttesterSlashing`` from two slashable
    unsampled ``SingleAttestation`` observations.
    """
    return AttesterSlashing(
        attestation_1=IndexedAttestation(
            attesting_indices=AttestingIndices(data=[attester_index]),
            data=data_1,
            signature=ConsensusSignatures(data=[signature_1]),
        ),
        attestation_2=IndexedAttestation(
            attesting_indices=AttestingIndices(data=[attester_index]),
            data=data_2,
            signature=ConsensusSignatures(data=[signature_2]),
        ),
    )
```

#### New `prune_supernode_evidence`

```python
def prune_supernode_evidence(
    fcr_store: SupernodeFastConfirmationStore,
    retain_epochs: Uint64 = Uint64(2),
    retain_rounds: Uint64 = Uint64(4),
) -> None:
    """
    Bound rolling slashing evidence to the last ``retain_epochs`` epochs for
    same-epoch equivocations and the last ``retain_rounds`` target epochs per
    validator for FFG double and surround votes.
    """
    current_epoch = get_current_store_epoch(fcr_store.store)
    min_epoch = saturating_sub(current_epoch, retain_epochs)
    fcr_store.epoch_evidence = {
        key: value for key, value in fcr_store.epoch_evidence.items() if key[0] >= min_epoch
    }
    for validator_index in list(fcr_store.round_evidence.keys()):
        per_validator = fcr_store.round_evidence[validator_index]
        if len(per_validator) > int(retain_rounds):
            keep_epochs = set(sorted(per_validator.keys())[-int(retain_rounds) :])
            fcr_store.round_evidence[validator_index] = {
                ep: ev for ep, ev in per_validator.items() if ep in keep_epochs
            }
```

### State helpers

#### New `get_supernode_slot_committee`

```python
def get_supernode_slot_committee(store: Store, slot: Slot) -> set[ValidatorIndex]:
    """
    Return all validators assigned across all ``S`` committees of ``slot``
    using the pulled-up head state so empty-epoch boundaries resolve cleanly.
    """
    shuffling_source = get_pulled_up_head_state(store)
    committees_count = get_committee_count_per_slot(shuffling_source, compute_epoch_at_slot(slot))
    participants: set[ValidatorIndex] = set()
    for i in range(committees_count):
        participants.update(get_beacon_committee(shuffling_source, slot, CommitteeIndex(i)))
    return participants
```

#### New `get_supernode_balance_source`

```python
def get_supernode_balance_source(fcr_store: SupernodeFastConfirmationStore) -> BeaconState:
    """
    Return the pulled-up head state as the balance source so multi-epoch FFG
    rounds remain consistent with mid-round deposits and effective balances.
    """
    return get_pulled_up_head_state(fcr_store.store)
```

#### New `get_supernode_equivocating_indices`

```python
def get_supernode_equivocating_indices(
    fcr_store: SupernodeFastConfirmationStore,
) -> set[ValidatorIndex]:
    """
    Return the union of on-chain and unsampled-gossip equivocating validators.
    """
    return fcr_store.store.equivocating_indices.union(fcr_store.gossip_equivocating_indices)
```

### LMD-GHOST helpers

#### New `get_supernode_attestation_score`

```python
def get_supernode_attestation_score(
    fcr_store: SupernodeFastConfirmationStore,
    node: ForkChoiceNode,
    balance_source: BeaconState,
) -> Gwei:
    """
    Return the unsampled LMD-GHOST support of ``node`` from verified
    128-subnet gossip messages cast strictly before ``get_current_slot(store)``.
    """
    store = fcr_store.store
    current_slot = get_current_slot(store)
    equivocators = get_supernode_equivocating_indices(fcr_store)
    unslashed_and_active_indices = [
        index
        for index in get_active_validator_indices(balance_source, get_current_epoch(balance_source))
        if not balance_source.validators[index].slashed
    ]
    return Gwei(
        sum(
            balance_source.validators[index].effective_balance
            for index in unslashed_and_active_indices
            if (
                index in fcr_store.gossip_latest_messages
                and index not in equivocators
                and fcr_store.gossip_latest_messages[index].slot < current_slot
                and is_ancestor(
                    store,
                    get_supported_node(store, fcr_store.gossip_latest_messages[index]),
                    node,
                )
            )
        )
    )
```

#### New `get_supernode_node_support_between_slots`

```python
def get_supernode_node_support_between_slots(
    fcr_store: SupernodeFastConfirmationStore,
    balance_source: BeaconState,
    nodes: set[ForkChoiceNode],
    start_slot: Slot,
    end_slot: Slot,
) -> Gwei:
    """
    Return direct unsampled support of any of ``nodes`` by validators assigned
    to slots in ``[start_slot, end_slot]`` (inclusive).
    """
    if start_slot > end_slot:
        return Gwei(0)
    store = fcr_store.store
    current_slot = get_current_slot(store)
    equivocators = get_supernode_equivocating_indices(fcr_store)
    participants: set[ValidatorIndex] = set()
    for slot in range(start_slot, end_slot + 1):
        participants.update(get_supernode_slot_committee(store, Slot(slot)))

    balance_epoch = get_current_epoch(balance_source)
    return Gwei(
        sum(
            balance_source.validators[index].effective_balance
            for index in participants
            if (
                index < len(balance_source.validators)
                and not balance_source.validators[index].slashed
                and is_active_validator(balance_source.validators[index], balance_epoch)
                and index in fcr_store.gossip_latest_messages
                and index not in equivocators
                and fcr_store.gossip_latest_messages[index].slot < current_slot
                and get_supported_node(store, fcr_store.gossip_latest_messages[index]) in nodes
            )
        )
    )
```

#### New `compute_supernode_committee_weight_between_slots`

```python
def compute_supernode_committee_weight_between_slots(
    store: Store,
    balance_source: BeaconState,
    start_slot: Slot,
    end_slot: Slot,
) -> Gwei:
    """
    Return total active balance assigned across all ``S`` committees in
    ``[start_slot, end_slot]`` (inclusive).
    """
    if start_slot > end_slot:
        return Gwei(0)
    if is_full_validator_set_covered(start_slot, end_slot):
        return get_total_active_balance(balance_source)

    participants: set[ValidatorIndex] = set()
    for slot in range(start_slot, end_slot + 1):
        participants.update(get_supernode_slot_committee(store, Slot(slot)))

    current_epoch = get_current_epoch(balance_source)
    active_participants = {
        index
        for index in participants
        if index < len(balance_source.validators)
        and is_active_validator(balance_source.validators[index], current_epoch)
    }
    if len(active_participants) == 0:
        return Gwei(0)
    return get_total_balance(balance_source, active_participants)
```

#### New `get_supernode_equivocation_score`

```python
def get_supernode_equivocation_score(
    fcr_store: SupernodeFastConfirmationStore,
    balance_source: BeaconState,
    start_slot: Slot,
    end_slot: Slot,
) -> Gwei:
    """
    Return total active balance of equivocating validators assigned in
    ``[start_slot, end_slot]`` (inclusive).
    """
    if start_slot > end_slot:
        return Gwei(0)
    store = fcr_store.store
    equivocators = get_supernode_equivocating_indices(fcr_store)
    committee_indices: set[ValidatorIndex] = set()
    for slot in range(start_slot, end_slot + 1):
        committee_indices.update(get_supernode_slot_committee(store, Slot(slot)))

    balance_epoch = get_current_epoch(balance_source)
    return Gwei(
        sum(
            balance_source.validators[index].effective_balance
            for index in committee_indices.intersection(equivocators)
            if index < len(balance_source.validators)
            and is_active_validator(balance_source.validators[index], balance_epoch)
        )
    )
```

#### New `compute_supernode_adversarial_weight`

```python
def compute_supernode_adversarial_weight(
    fcr_store: SupernodeFastConfirmationStore,
    balance_source: BeaconState,
    start_slot: Slot,
    end_slot: Slot,
) -> Gwei:
    """
    Return maximum remaining adversarial weight in ``[start_slot, end_slot]``
    under ``CONFIRMATION_BYZANTINE_THRESHOLD``, discounting detected
    equivocators.
    """
    maximum_weight = compute_supernode_committee_weight_between_slots(
        fcr_store.store, balance_source, start_slot, end_slot
    )
    max_adversarial_weight = Gwei(maximum_weight // 100 * CONFIRMATION_BYZANTINE_THRESHOLD)
    equivocation_score = get_supernode_equivocation_score(
        fcr_store, balance_source, start_slot, end_slot
    )
    return saturating_sub(max_adversarial_weight, equivocation_score)
```

#### New `get_supernode_adversarial_weight`

```python
def get_supernode_adversarial_weight(
    fcr_store: SupernodeFastConfirmationStore,
    balance_source: BeaconState,
    block_root: Root,
) -> Gwei:
    """
    Return maximum remaining adversarial weight that could support ``block_root``.
    """
    store = fcr_store.store
    current_slot = get_current_slot(store)
    block = store.blocks[block_root]
    if get_block_epoch(store, block_root) > get_block_epoch(store, block.parent_root):
        start_slot = compute_start_slot_at_epoch(get_block_epoch(store, block_root))
        return compute_supernode_adversarial_weight(
            fcr_store, balance_source, start_slot, Slot(current_slot - 1)
        )
    return compute_supernode_adversarial_weight(
        fcr_store, balance_source, block.slot, Slot(current_slot - 1)
    )
```

#### New `compute_supernode_empty_slot_support_discount`

```python
def compute_supernode_empty_slot_support_discount(
    fcr_store: SupernodeFastConfirmationStore,
    balance_source: BeaconState,
    block_root: Root,
) -> Gwei:
    """
    Discount unsampled votes for the parent (pending, full, or empty) during
    empty slots preceding ``block_root``, matching Gloas FCR semantics.
    """
    store = fcr_store.store
    block = store.blocks[block_root]
    parent_block = store.blocks[block.parent_root]
    if parent_block.slot + 1 >= block.slot:
        return Gwei(0)

    parent_node = get_ancestor(store, get_node_for_root(block_root), parent_block.slot)
    parent_pending_node = get_node_for_root(block.parent_root)
    parent_support = get_supernode_node_support_between_slots(
        fcr_store,
        balance_source,
        {parent_pending_node, parent_node},
        Slot(parent_block.slot + 1),
        Slot(block.slot - 1),
    )
    adversarial_weight = compute_supernode_adversarial_weight(
        fcr_store, balance_source, Slot(parent_block.slot + 1), Slot(block.slot - 1)
    )
    return saturating_sub(parent_support, adversarial_weight)
```

#### New `compute_supernode_proposer_score`

```python
def compute_supernode_proposer_score(balance_source: BeaconState) -> Gwei:
    """
    Return the full-slot proposer boost equivalent (``PROPOSER_SCORE_BOOST``
    percent of ONE full unsampled slot committee). Unlike lean-node
    ``compute_proposer_score``, this MUST NOT divide by ``S``, because lean
    proposers apply 40% boost relative to the audited ``1/S`` sample.
    """
    unslashed_and_active_indices = {
        index
        for index in get_active_validator_indices(balance_source, get_current_epoch(balance_source))
        if not balance_source.validators[index].slashed
    }
    total_balance = get_total_balance(balance_source, unslashed_and_active_indices)
    full_slot_weight = total_balance // Uint64(SLOTS_PER_EPOCH)
    return Gwei((full_slot_weight * PROPOSER_SCORE_BOOST) // 100)
```

#### New `compute_supernode_sampling_margin`

```python
def compute_supernode_sampling_margin(
    balance_source: BeaconState,
    start_slot: Slot,
    end_slot: Slot,
) -> Gwei:
    """
    Return a conservative finite-sample concentration buffer accounting for
    variance between the unsampled 128-subnet broadcast and the secret ``1/S``
    audited committee that drives lean-node fork choice. Scales as
    ``sqrt(num_slots)`` and collapses to ``0`` when ``S == 1``.
    """
    if start_slot > end_slot:
        return Gwei(0)
    s = get_committee_count_per_slot(balance_source, get_current_epoch(balance_source))
    if s <= 1:
        return Gwei(0)
    num_slots = Uint64(end_slot - start_slot + 1)
    single_slot_weight = get_total_active_balance(balance_source) // Uint64(SLOTS_PER_EPOCH)
    sqrt_slots_scaled = integer_squareroot(num_slots * SUPERNODE_SAMPLING_MARGIN_SCALE)
    return Gwei(
        (single_slot_weight * SUPERNODE_SAMPLING_MARGIN_BPS * sqrt_slots_scaled)
        // (SUPERNODE_SAMPLING_MARGIN_SCALE * Uint64(100))
    )
```

#### New `compute_supernode_safety_threshold`

```python
def compute_supernode_safety_threshold(
    fcr_store: SupernodeFastConfirmationStore,
    block_root: Root,
    balance_source: BeaconState,
) -> Gwei:
    """
    Compute the unsampled LMD-GHOST safety threshold for ``block_root``:
    ``(maximum_support + proposer_score + 2 * adversarial_weight - discount) // 2 + sampling_margin``.
    """
    store = fcr_store.store
    current_slot = get_current_slot(store)
    block = store.blocks[block_root]
    parent_block = store.blocks[block.parent_root]

    proposer_score = compute_supernode_proposer_score(balance_source)
    if current_slot == 0 or parent_block.slot + 1 > current_slot - 1:
        return Gwei(proposer_score // 2)

    start_slot = Slot(parent_block.slot + 1)
    end_slot = Slot(current_slot - 1)
    maximum_support = compute_supernode_committee_weight_between_slots(
        store, balance_source, start_slot, end_slot
    )
    support_discount = compute_supernode_empty_slot_support_discount(
        fcr_store, balance_source, block_root
    )
    adversarial_weight = get_supernode_adversarial_weight(fcr_store, balance_source, block_root)
    sampling_margin = compute_supernode_sampling_margin(balance_source, start_slot, end_slot)

    assert support_discount <= maximum_support
    base_threshold = (maximum_support + proposer_score + 2 * adversarial_weight - support_discount) // 2
    return Gwei(base_threshold + sampling_margin)
```

#### New `is_supernode_one_confirmed`

```python
def is_supernode_one_confirmed(
    fcr_store: SupernodeFastConfirmationStore,
    balance_source: BeaconState,
    block_root: Root,
) -> bool:
    """
    Return ``True`` iff ``block_root`` is LMD-GHOST safe under the unsampled
    128-subnet broadcast.
    """
    support = get_supernode_attestation_score(
        fcr_store, get_node_for_root(block_root), balance_source
    )
    safety_threshold = compute_supernode_safety_threshold(fcr_store, block_root, balance_source)
    return support > safety_threshold
```

#### New `is_supernode_confirmed_chain_safe`

```python
def is_supernode_confirmed_chain_safe(
    fcr_store: SupernodeFastConfirmationStore,
    confirmed_root: Root,
) -> bool:
    """
    Reconfirm the recent suffix of the confirmed chain at an epoch boundary to
    reset GST without reverting across multi-epoch FFG rounds.
    """
    store = fcr_store.store
    effective_justified = fcr_store.current_epoch_observed_justified_checkpoint
    if effective_justified != get_checkpoint_for_block(
        store, confirmed_root, effective_justified.epoch
    ):
        return False

    current_epoch = get_current_store_epoch(store)
    if effective_justified.epoch + 1 >= current_epoch:
        start_root_exclusive = effective_justified.root
    else:
        prev_epoch_start_slot = compute_start_slot_at_epoch(saturating_sub(current_epoch, 1))
        ancestor_at_prev_epoch_start = get_ancestor(
            store, get_node_for_root(confirmed_root), prev_epoch_start_slot
        ).root
        if get_block_epoch(store, ancestor_at_prev_epoch_start) + 1 == current_epoch:
            start_root_exclusive = store.blocks[ancestor_at_prev_epoch_start].parent_root
        else:
            start_root_exclusive = ancestor_at_prev_epoch_start

    balance_source = get_supernode_balance_source(fcr_store)
    chain_roots = get_ancestor_roots(store, confirmed_root, start_root_exclusive)
    return all(is_supernode_one_confirmed(fcr_store, balance_source, root) for root in chain_roots)
```

### FFG helpers

#### New `get_supernode_current_target_score`

```python
def get_supernode_current_target_score(fcr_store: SupernodeFastConfirmationStore) -> Gwei:
    """
    Return verified off-chain FFG support for the active FFG round target
    across all 128 unsampled subnets, excluding slashed and equivocating
    validators.
    """
    store = fcr_store.store
    target = get_current_target(store)
    state = get_pulled_up_head_state(store)
    voters = fcr_store.supernode_target_votes.get(target, set())
    equivocators = get_supernode_equivocating_indices(fcr_store)
    epoch = get_current_epoch(state)
    active_voters = {
        index
        for index in voters
        if index < len(state.validators)
        and index not in equivocators
        and is_active_validator(state.validators[index], epoch)
        and not state.validators[index].slashed
    }
    if len(active_voters) == 0:
        return Gwei(0)
    return get_total_balance(state, active_voters)
```

#### New `compute_supernode_honest_ffg_support`

```python
def compute_supernode_honest_ffg_support(fcr_store: SupernodeFastConfirmationStore) -> Gwei:
    """
    Compute guaranteed honest FFG support for the active FFG round target from
    the unsampled 128-subnet broadcast. In epoch 1 of a round, adds expected
    honest votes from the remaining slots of the epoch; in later epochs of the
    same round, relies directly on observed cumulative off-chain votes.
    """
    store = fcr_store.store
    current_slot = get_current_slot(store)
    current_epoch = compute_epoch_at_slot(current_slot)
    balance_source = get_pulled_up_head_state(store)
    round_start_epoch = balance_source.current_round_start_epoch
    total_active_balance = get_total_active_balance(balance_source)

    ffg_support = get_supernode_current_target_score(fcr_store)
    round_start_slot = compute_start_slot_at_epoch(round_start_epoch)

    if current_epoch == round_start_epoch:
        if current_slot > round_start_slot:
            ffg_weight_till_now = compute_supernode_committee_weight_between_slots(
                store, balance_source, round_start_slot, Slot(current_slot - 1)
            )
            adversarial_weight = compute_supernode_adversarial_weight(
                fcr_store, balance_source, round_start_slot, Slot(current_slot - 1)
            )
        else:
            ffg_weight_till_now = Gwei(0)
            adversarial_weight = Gwei(0)
        remaining_ffg_weight = saturating_sub(total_active_balance, ffg_weight_till_now)
        remaining_honest_weight = Gwei(
            remaining_ffg_weight // 100 * (100 - CONFIRMATION_BYZANTINE_THRESHOLD)
        )
        min_honest_support = saturating_sub(ffg_support, adversarial_weight)
        return Gwei(min_honest_support + remaining_honest_weight)

    # Epochs 2..k of a multi-epoch round: full validator set has already had >= 1 epoch to vote
    full_epoch_end = Slot(round_start_slot + SLOTS_PER_EPOCH - 1)
    adversarial_weight = compute_supernode_adversarial_weight(
        fcr_store, balance_source, round_start_slot, full_epoch_end
    )
    return saturating_sub(ffg_support, adversarial_weight)
```

#### New `will_supernode_no_conflicting_checkpoint_be_justified`

```python
def will_supernode_no_conflicting_checkpoint_be_justified(
    fcr_store: SupernodeFastConfirmationStore,
) -> bool:
    """
    Return ``True`` iff no checkpoint conflicting with the active FFG round
    target can be justified without >= 1/3 accountable slashing.
    """
    store = fcr_store.store
    target = get_current_target(store)
    if target == store.unrealized_justified_checkpoint:
        return True
    if target == fcr_store.supernode_justified_checkpoint:
        return True

    state = get_pulled_up_head_state(store)
    total_active_balance = get_total_active_balance(state)
    honest_ffg_support = compute_supernode_honest_ffg_support(fcr_store)
    return 3 * honest_ffg_support > total_active_balance
```

#### New `will_supernode_current_target_be_justified`

```python
def will_supernode_current_target_be_justified(
    fcr_store: SupernodeFastConfirmationStore,
) -> bool:
    """
    Return ``True`` iff the active FFG round target is already justified
    (on-chain or off-chain over all 128 subnets) or guaranteed to reach >= 2/3
    honest support.
    """
    store = fcr_store.store
    target = get_current_target(store)
    if target == store.unrealized_justified_checkpoint:
        return True
    if target == fcr_store.supernode_justified_checkpoint:
        return True

    state = get_pulled_up_head_state(store)
    total_active_balance = get_total_active_balance(state)
    honest_ffg_support = compute_supernode_honest_ffg_support(fcr_store)
    return 3 * honest_ffg_support >= 2 * total_active_balance
```

### Confirmation engine

#### New `get_supernode_effective_justified_checkpoint`

```python
def get_supernode_effective_justified_checkpoint(
    fcr_store: SupernodeFastConfirmationStore,
) -> Checkpoint:
    """
    Return the higher-epoch checkpoint between canonical unrealized
    justification and verified 2/3 off-chain supernode justification.
    """
    store = fcr_store.store
    if fcr_store.supernode_justified_checkpoint.epoch > store.unrealized_justified_checkpoint.epoch:
        return fcr_store.supernode_justified_checkpoint
    return store.unrealized_justified_checkpoint
```

#### New `update_supernode_fast_confirmation_variables`

```python
def update_supernode_fast_confirmation_variables(
    fcr_store: SupernodeFastConfirmationStore,
) -> None:
    """
    Update per-slot and epoch-boundary supernode FCR tracking variables.
    """
    store = fcr_store.store
    fcr_store.previous_slot_head = fcr_store.current_slot_head
    fcr_store.current_slot_head = get_head(store).root

    effective_justified = get_supernode_effective_justified_checkpoint(fcr_store)
    if is_start_slot_at_epoch(get_current_slot(store)):
        fcr_store.previous_epoch_observed_justified_checkpoint = (
            fcr_store.current_epoch_observed_justified_checkpoint
        )
        fcr_store.current_epoch_observed_justified_checkpoint = (
            fcr_store.previous_epoch_greatest_justified_checkpoint
        )

    if effective_justified.epoch > fcr_store.previous_epoch_greatest_justified_checkpoint.epoch:
        fcr_store.previous_epoch_greatest_justified_checkpoint = effective_justified
```

#### New `find_supernode_latest_confirmed_descendant`

```python
def find_supernode_latest_confirmed_descendant(
    fcr_store: SupernodeFastConfirmationStore,
    latest_confirmed_root: Root,
) -> Root:
    """
    Advance ``latest_confirmed_root`` along the canonical head chain as far as
    unsampled 128-subnet LMD-GHOST safety and multi-epoch FFG round safety hold.
    """
    store = fcr_store.store
    head = get_head(store).root
    head_state = get_pulled_up_head_state(store)
    balance_source = get_supernode_balance_source(fcr_store)
    round_start_epoch = head_state.current_round_start_epoch
    confirmed_root = latest_confirmed_root

    canonical_roots = get_ancestor_roots(store, head, confirmed_root)
    if len(canonical_roots) == 0:
        return confirmed_root

    # Ensure previous-round prefix cannot be filtered out before crossing into current round
    if get_block_epoch(store, confirmed_root) < round_start_epoch:
        if not (
            is_start_slot_at_epoch(get_current_slot(store))
            or will_supernode_no_conflicting_checkpoint_be_justified(fcr_store)
        ):
            return confirmed_root

    tentative_confirmed_root = confirmed_root
    checked_current_round_ffg = False

    for block_root in canonical_roots:
        block_epoch = get_block_epoch(store, block_root)
        if block_epoch >= round_start_epoch and not checked_current_round_ffg:
            if not will_supernode_current_target_be_justified(fcr_store):
                break
            checked_current_round_ffg = True

        if not is_supernode_one_confirmed(fcr_store, balance_source, block_root):
            break

        tentative_confirmed_root = block_root

    if tentative_confirmed_root != confirmed_root:
        if get_block_epoch(store, tentative_confirmed_root) >= round_start_epoch or (
            is_start_slot_at_epoch(get_current_slot(store))
            or will_supernode_no_conflicting_checkpoint_be_justified(fcr_store)
        ):
            confirmed_root = tentative_confirmed_root

    return confirmed_root
```

#### New `get_supernode_latest_confirmed`

```python
def get_supernode_latest_confirmed(fcr_store: SupernodeFastConfirmationStore) -> Root:
    """
    Execute the supernode Fast Confirmation Rule over the unsampled 128-subnet
    broadcast, supporting continuous 12-second confirmation across multi-epoch
    on-chain FFG rounds while reverting safely to ``finalized_checkpoint`` when
    synchrony breaks.
    """
    store = fcr_store.store
    head = get_head(store).root
    head_state = get_pulled_up_head_state(store)
    current_epoch = get_current_store_epoch(store)
    confirmed_root = fcr_store.confirmed_root
    effective_justified = get_supernode_effective_justified_checkpoint(fcr_store)
    is_epoch_start = is_start_slot_at_epoch(get_current_slot(store))

    # Revert to finalized block if confirmed_root is stale (>1 epoch behind),
    # off-chain, or fails epoch-start reconfirmation (signaling broken synchrony).
    if (
        get_block_epoch(store, confirmed_root) + 1 < current_epoch
        or not is_ancestor(store, get_node_for_root(head), get_node_for_root(confirmed_root))
        or (
            is_epoch_start
            and confirmed_root != store.finalized_checkpoint.root
            and not is_supernode_confirmed_chain_safe(fcr_store, confirmed_root)
        )
    ):
        confirmed_root = store.finalized_checkpoint.root

    # Restart confirmation at epoch start from a justified previous-epoch checkpoint,
    # or from the previous epoch's head block if the active multi-epoch round is
    # justified and the entire previous epoch passes reconfirmation (recovery / fresh boot).
    if (
        is_epoch_start
        and effective_justified.root in store.blocks
        and is_ancestor(store, get_node_for_root(head), get_node_for_root(effective_justified.root))
    ):
        if (
            effective_justified.epoch + 1 == current_epoch
            and get_block_slot(store, confirmed_root)
            < get_block_slot(store, effective_justified.root)
        ):
            confirmed_root = effective_justified.root
        elif (
            current_epoch > 0
            and get_block_epoch(store, confirmed_root) + 1 < current_epoch
            and effective_justified.epoch >= head_state.current_round_start_epoch
        ):
            prev_epoch_end_slot = Slot(compute_start_slot_at_epoch(current_epoch) - 1)
            prev_epoch_head = get_ancestor(
                store, get_node_for_root(head), prev_epoch_end_slot
            ).root
            if (
                get_block_epoch(store, prev_epoch_head) + 1 == current_epoch
                and is_supernode_confirmed_chain_safe(fcr_store, prev_epoch_head)
            ):
                confirmed_root = prev_epoch_head

    # Only advance when confirmed_root is within [current_epoch - 1, current_epoch]
    # so broken-synchrony reverts never re-confirm stale pre-outage blocks.
    if get_block_epoch(store, confirmed_root) + 1 >= current_epoch:
        return find_supernode_latest_confirmed_descendant(fcr_store, confirmed_root)
    return confirmed_root
```

### Handlers

#### New `on_supernode_single_attestation`

```python
def on_supernode_single_attestation(
    fcr_store: SupernodeFastConfirmationStore,
    single_attestation: SingleAttestation,
) -> AttesterSlashing | None:
    """
    Ingest a verified unsampled ``SingleAttestation`` from any of the
    ``PQ_DAS_SUBNET_COUNT`` (= 128) subnets into ``fcr_store`` without mutating
    canonical ``store.latest_messages``.

    If the attestation conflicts with previously observed evidence under the
    3-clause ``is_slashable_attestation_data`` rule, marks ``attester_index`` in
    ``fcr_store.gossip_equivocating_indices`` and returns a valid on-chain
    ``AttesterSlashing``; otherwise returns ``None``.
    """
    store = fcr_store.store
    data = single_attestation.data
    attester_index = single_attestation.attester_index
    att_epoch = compute_epoch_at_slot(data.slot)

    assert att_epoch >= PQ_DAS_FORK_EPOCH
    assert data.target.epoch >= PQ_DAS_FORK_EPOCH
    assert data.target.epoch <= att_epoch
    assert data.slot <= get_current_slot(store)

    assert data.beacon_block_root in store.blocks
    assert data.target.root in store.blocks
    block_slot = store.blocks[data.beacon_block_root].slot
    assert block_slot <= data.slot

    assert data.index in [0, 1]
    if block_slot == data.slot:
        assert data.index == 0
    if data.index == 1:
        assert is_payload_verified(store, data.beacon_block_root)

    assert data.target.root == get_checkpoint_block(store, data.beacon_block_root, data.target.epoch)

    att_checkpoint = Checkpoint(
        epoch=att_epoch,
        root=get_checkpoint_block(store, data.beacon_block_root, att_epoch),
    )
    att_state = get_checkpoint_state(store, att_checkpoint)
    committees_per_slot = get_committee_count_per_slot(att_state, att_epoch)
    assert single_attestation.committee_index < committees_per_slot

    committee = get_beacon_committee(att_state, data.slot, single_attestation.committee_index)
    assert attester_index in committee

    assert verify_validator_signature(
        att_state,
        attester_index,
        att_epoch,
        data,
        DOMAIN_BEACON_ATTESTER,
        single_attestation.signature,
    )

    # 1. Check same-epoch equivocation evidence
    epoch_key = (att_epoch, attester_index)
    if epoch_key in fcr_store.epoch_evidence:
        prev_data, prev_sig = fcr_store.epoch_evidence[epoch_key]
        if is_slashable_attestation_data(prev_data, data):
            fcr_store.gossip_equivocating_indices.add(attester_index)
            return build_single_attester_slashing(
                attester_index, prev_data, prev_sig, data, single_attestation.signature
            )

    # 2. Check FFG double-vote and surround-vote evidence across stored rounds
    validator_rounds = fcr_store.round_evidence.get(attester_index, {})
    for prev_data, prev_sig in validator_rounds.values():
        if is_slashable_attestation_data(prev_data, data) or is_slashable_attestation_data(
            data, prev_data
        ):
            fcr_store.gossip_equivocating_indices.add(attester_index)
            return build_single_attester_slashing(
                attester_index, prev_data, prev_sig, data, single_attestation.signature
            )

    # Store first-seen evidence for this epoch and FFG target epoch
    if epoch_key not in fcr_store.epoch_evidence:
        fcr_store.epoch_evidence[epoch_key] = (data, single_attestation.signature)
    if attester_index not in fcr_store.round_evidence:
        fcr_store.round_evidence[attester_index] = {}
    if data.target.epoch not in fcr_store.round_evidence[attester_index]:
        fcr_store.round_evidence[attester_index][data.target.epoch] = (
            data,
            single_attestation.signature,
        )

    # Skip vote weight updates if validator was already marked equivocating
    if attester_index in get_supernode_equivocating_indices(fcr_store):
        return None

    # Update unsampled LMD-GHOST latest message
    if (
        attester_index not in fcr_store.gossip_latest_messages
        or data.slot > fcr_store.gossip_latest_messages[attester_index].slot
    ):
        fcr_store.gossip_latest_messages[attester_index] = LatestMessage(
            slot=data.slot,
            root=data.beacon_block_root,
            payload_present=bool(data.index == 1),
        )

    # Record verified off-chain FFG target vote if source matches canonical justified checkpoint
    if data.source == att_state.current_justified_checkpoint:
        if data.target not in fcr_store.supernode_target_votes:
            fcr_store.supernode_target_votes[data.target] = set()
        fcr_store.supernode_target_votes[data.target].add(attester_index)

        equivocators = get_supernode_equivocating_indices(fcr_store)
        clean_voters = fcr_store.supernode_target_votes[data.target].difference(equivocators)
        if (
            data.target.epoch > fcr_store.supernode_justified_checkpoint.epoch
            and is_supernode_ffg_confirmed(att_state, clean_voters)
        ):
            fcr_store.supernode_justified_checkpoint = data.target

    return None
```

#### New `on_supernode_fast_confirmation`

```python
def on_supernode_fast_confirmation(fcr_store: SupernodeFastConfirmationStore) -> None:
    """
    Run the supernode Fast Confirmation Rule over the unsampled 128-subnet
    broadcast. Must be invoked in the first part of each slot after prior-slot
    attestations have been processed via ``on_supernode_single_attestation``.
    """
    update_supernode_fast_confirmation_variables(fcr_store)
    fcr_store.confirmed_root = get_supernode_latest_confirmed(fcr_store)
```

## Safe execution block

### New `get_supernode_safe_execution_block_hash`

*Note*: Matching Gloas, only the parent execution payload of a confirmed beacon
block is safe.

```python
def get_supernode_safe_execution_block_hash(fcr_store: SupernodeFastConfirmationStore) -> Hash32:
    safe_block = fcr_store.store.blocks[fcr_store.confirmed_root]
    return safe_block.body.signed_execution_payload_bid.message.parent_block_hash
```
