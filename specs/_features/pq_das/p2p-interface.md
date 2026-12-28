# PQ-DAS -- Networking

## Introduction

This document specifies networking and gossip validation rules for PQ-DAS on
top of Gloas:

- Static pool of `PQ_DAS_SUBNET_COUNT = 128` attestation subnets (mirroring
  PeerDAS) carrying unaggregated `SingleAttestation` messages.
- `beacon_aggregate_and_proof` and sync-committee topics are removed.
- `voluntary_exit` and `bls_to_execution_change` remain live for zero-forced-exit
  migration.
- All validator and builder gossip topics dispatch dual BLS/leanXMSS signature
  verification according to on-chain `pq_activation_epoch`.

## Configs

| Name                      | Value                  |
| ------------------------- | ---------------------- |
| `PQ_DAS_SUBNET_COUNT`     | `Uint64(2**7)` (= 128) |
| `SUBNETS_PER_NODE_PQ_DAS` | `Uint64(4)`            |
| `LEAN_NODE_DECOY_SUBNETS` | `Uint64(2)`            |

## Containers

### Modified `SignedProposerPreferences`

```python
class SignedProposerPreferences(Container):
    message: ProposerPreferences
    signature: ConsensusSignature
```

## Helpers

### Modified `compute_fork_version`

```python
def compute_fork_version(epoch: Epoch) -> Version:
    """
    Return the fork version at the given ``epoch``.
    """
    if epoch >= PQ_DAS_FORK_EPOCH:
        return PQ_DAS_FORK_VERSION
    if epoch >= GLOAS_FORK_EPOCH:
        return GLOAS_FORK_VERSION
    if epoch >= FULU_FORK_EPOCH:
        return FULU_FORK_VERSION
    if epoch >= ELECTRA_FORK_EPOCH:
        return ELECTRA_FORK_VERSION
    if epoch >= DENEB_FORK_EPOCH:
        return DENEB_FORK_VERSION
    if epoch >= CAPELLA_FORK_EPOCH:
        return CAPELLA_FORK_VERSION
    if epoch >= BELLATRIX_FORK_EPOCH:
        return BELLATRIX_FORK_VERSION
    if epoch >= ALTAIR_FORK_EPOCH:
        return ALTAIR_FORK_VERSION
    return GENESIS_FORK_VERSION
```

### Modified `compute_attestation_subnet_prefix_bits`

```python
def compute_attestation_subnet_prefix_bits() -> Uint64:
    return ceillog2(PQ_DAS_SUBNET_COUNT) + ATTESTATION_SUBNET_EXTRA_BITS
```

### Modified `compute_subscribed_subnet`

```python
def compute_subscribed_subnet(node_id: NodeID, epoch: Epoch, index: int) -> SubnetID:
    prefix_bits = int(compute_attestation_subnet_prefix_bits())
    node_id_prefix = node_id >> int(NODE_ID_BITS - prefix_bits)
    node_offset = Uint64(node_id % Uint256(EPOCHS_PER_SUBNET_SUBSCRIPTION))
    permutation_seed = sha256(
        uint_to_bytes(Uint64((epoch + node_offset) // EPOCHS_PER_SUBNET_SUBSCRIPTION))
    )
    permutated_prefix = compute_shuffled_index(
        Uint64(node_id_prefix),
        Uint64(1 << prefix_bits),
        permutation_seed,
    )
    return SubnetID((permutated_prefix + index) % PQ_DAS_SUBNET_COUNT)
```

### Modified `compute_subscribed_subnets`

```python
def compute_subscribed_subnets(node_id: NodeID, epoch: Epoch) -> Sequence[SubnetID]:
    return [
        compute_subscribed_subnet(node_id, epoch, index)
        for index in range(SUBNETS_PER_NODE_PQ_DAS)
    ]
```

### New `get_head_state`

```python
def get_head_state(store: Store) -> BeaconState:
    """
    Return the state of the head, processed to ``PQ_DAS_FORK_EPOCH`` if the
    head is from before the upgrade.
    """
    head_root = get_head(store).root
    state = store.block_states[head_root]
    if get_current_epoch(state) < PQ_DAS_FORK_EPOCH:
        return get_checkpoint_state(
            store, Checkpoint(epoch=get_current_epoch(state), root=head_root)
        )
    return state
```

## The gossip domain: gossipsub

### Global topics

#### Modified `beacon_block`

```python
def validate_beacon_block_gossip(
    seen: Seen,
    store: Store,
    signed_beacon_block: SignedBeaconBlock,
    current_time_ms: Uint64,
) -> None:
    """
    Validate a SignedBeaconBlock for gossip propagation.
    Raises GossipIgnore or GossipReject on validation failure.
    """
    block = signed_beacon_block.message
    bid = block.body.signed_execution_payload_bid.message

    proposer_slot_key = (block.slot, block.proposer_index)
    if proposer_slot_key in seen.proposer_slots:
        raise GossipIgnore("block is not the first valid block for this slot and proposer")

    if is_future_slot(store, block.slot, current_time_ms):
        raise GossipIgnore("block is from a future slot")

    finalized_slot = compute_start_slot_at_epoch(store.finalized_checkpoint.epoch)
    if block.slot <= finalized_slot:
        raise GossipIgnore("block is not from a slot greater than the latest finalized slot")

    if not has_valid_signature_counts(block.body):
        raise GossipReject("too many signatures")

    for attestation in block.body.attestations:
        if len(attestation.signature) != get_set_bit_count(attestation.aggregation_bits):
            raise GossipReject("attestation has the wrong number of signatures")

    for attester_slashing in block.body.attester_slashings:
        attestation_1 = attester_slashing.attestation_1
        attestation_2 = attester_slashing.attestation_2
        for number, indexed_attestation in enumerate((attestation_1, attestation_2), start=1):
            if len(indexed_attestation.signature) != len(indexed_attestation.attesting_indices):
                raise GossipReject(
                    f"attester slashing attestation {number} has the wrong number of signatures"
                )

    if block.parent_root not in store.blocks:
        raise GossipIgnore("block's parent has not been seen")

    if block.parent_root not in store.block_states:
        raise GossipReject("block's parent is invalid")

    state = get_head_state(store)

    if block.proposer_index >= len(state.validators):
        raise GossipReject("proposer index out of range")

    if not verify_validator_signature(
        state,
        block.proposer_index,
        compute_epoch_at_slot(block.slot),
        block,
        DOMAIN_BEACON_PROPOSER,
        signed_beacon_block.signature,
    ):
        raise GossipReject("invalid proposer signature")

    if is_parent_node_full(store, block):
        if not is_payload_verified(store, block.parent_root):
            raise GossipIgnore("parent payload is not verified")

    if block.slot <= store.blocks[block.parent_root].slot:
        raise GossipReject("block is not from a higher slot than its parent")

    finalized_epoch = store.finalized_checkpoint.epoch
    finalized_checkpoint_block = get_checkpoint_block(store, block.parent_root, finalized_epoch)
    if finalized_checkpoint_block != store.finalized_checkpoint.root:
        raise GossipReject("finalized checkpoint is not an ancestor of block")

    max_blobs = get_blob_parameters(compute_epoch_at_slot(block.slot)).max_blobs_per_block
    if len(bid.blob_kzg_commitments) > max_blobs:
        raise GossipReject("too many blob kzg commitments")

    if bid.parent_block_root != block.parent_root:
        raise GossipReject("bid's parent does not equal block's parent")

    parent_state = store.block_states[block.parent_root].copy()
    process_slots(parent_state, block.slot)
    expected_proposer = get_beacon_proposer_index(parent_state)
    if block.proposer_index != expected_proposer:
        raise GossipReject("block proposer_index does not match expected proposer")

    if not is_parent_node_full(store, block):
        if bid.parent_block_hash != parent_state.latest_block_hash:
            raise GossipReject("bid does not build on the parent's execution head")

    seen.proposer_slots.add(proposer_slot_key)
```

#### Modified `proposer_slashing`

```python
def validate_proposer_slashing_gossip(
    seen: Seen,
    store: Store,
    proposer_slashing: ProposerSlashing,
) -> None:
    header_1 = proposer_slashing.signed_header_1.message
    header_2 = proposer_slashing.signed_header_2.message
    proposer_index = header_1.proposer_index

    if proposer_index in seen.proposer_slashing_indices:
        raise GossipIgnore("already seen proposer slashing for this proposer")

    if header_1.slot != header_2.slot:
        raise GossipReject("header slots do not match")

    if header_1.proposer_index != header_2.proposer_index:
        raise GossipReject("header proposer indices do not match")

    if header_1 == header_2:
        raise GossipReject("headers are not different")

    state = get_head_state(store)

    if proposer_index >= len(state.validators):
        raise GossipReject("proposer index out of range")

    proposer = state.validators[proposer_index]
    if not is_slashable_validator(proposer, get_current_epoch(state)):
        raise GossipReject("proposer is not slashable")

    for signed_header in (proposer_slashing.signed_header_1, proposer_slashing.signed_header_2):
        if not verify_validator_signature(
            state,
            proposer_index,
            compute_epoch_at_slot(signed_header.message.slot),
            signed_header.message,
            DOMAIN_BEACON_PROPOSER,
            signed_header.signature,
        ):
            raise GossipReject("invalid proposer slashing signature")

    seen.proposer_slashing_indices.add(proposer_index)
```

#### Modified `attester_slashing`

```python
def validate_attester_slashing_gossip(
    seen: Seen,
    store: Store,
    attester_slashing: AttesterSlashing,
    current_time_ms: Uint64,
) -> None:
    if not is_future_epoch(store, ATTESTER_SLASHINGS_DISABLED_EPOCH, current_time_ms):
        if is_future_epoch(store, PQ_DAS_FORK_EPOCH, current_time_ms):
            raise GossipIgnore("attester slashings are disabled")

    attestation_1 = attester_slashing.attestation_1
    attestation_2 = attester_slashing.attestation_2

    attesting_indices_1 = set(attestation_1.attesting_indices)
    attesting_indices_2 = set(attestation_2.attesting_indices)
    slashable_indices = attesting_indices_1.intersection(attesting_indices_2)

    if (
        len(attestation_1.attesting_indices) + len(attestation_2.attesting_indices)
        > MAX_ATTESTER_SLASHING_SIGNATURES_PER_BLOCK
    ):
        raise GossipReject("too many attester slashing signatures")

    new_indices = slashable_indices.difference(seen.attester_slashing_indices)
    if len(new_indices) == 0:
        raise GossipIgnore("all attester slashing indices already seen")

    if not is_slashable_attestation_data(attestation_1.data, attestation_2.data):
        raise GossipReject("attestation data is not slashable")

    state = get_head_state(store)

    if any(index >= len(state.validators) for index in attestation_1.attesting_indices):
        raise GossipReject("validator index out of range in indexed attestation 1")

    if any(index >= len(state.validators) for index in attestation_2.attesting_indices):
        raise GossipReject("validator index out of range in indexed attestation 2")

    for number, indexed_attestation in enumerate((attestation_1, attestation_2), start=1):
        indices = indexed_attestation.attesting_indices
        if len(indices) == 0:
            raise GossipReject(f"indexed attestation {number} has no indices")
        if list(indices) != sorted(set(indices)):
            raise GossipReject(f"indexed attestation {number} indices are not sorted and unique")
        if len(indexed_attestation.signature) != len(indices):
            raise GossipReject(f"indexed attestation {number} has the wrong number of signatures")

    slashable_any = False
    current_epoch = get_current_epoch(state)
    for index in slashable_indices:
        if is_slashable_validator(state.validators[index], current_epoch):
            slashable_any = True
            break
    if not slashable_any:
        raise GossipReject("no slashable validators in intersection")

    if not is_valid_indexed_attestation(state, attestation_1):
        raise GossipReject("invalid indexed attestation 1")
    if not is_valid_indexed_attestation(state, attestation_2):
        raise GossipReject("invalid indexed attestation 2")

    seen.attester_slashing_indices.update(slashable_indices)
```

#### Modified `voluntary_exit`

```python
def validate_voluntary_exit_gossip(
    seen: Seen,
    store: Store,
    signed_voluntary_exit: SignedVoluntaryExit,
    current_time_ms: Uint64,
) -> None:
    voluntary_exit = signed_voluntary_exit.message
    validator_index = voluntary_exit.validator_index

    if validator_index in seen.voluntary_exit_indices:
        raise GossipIgnore("already seen voluntary exit for this validator")

    if is_future_epoch(store, voluntary_exit.epoch, current_time_ms):
        raise GossipIgnore("voluntary exit epoch is in the future")

    state = get_head_state(store)

    if validator_index >= len(state.validators):
        raise GossipReject("validator index out of range")

    validator = state.validators[validator_index]
    current_epoch = get_current_epoch(state)

    if validator.exit_epoch != FAR_FUTURE_EPOCH:
        raise GossipIgnore("validator has already initiated exit")

    if not is_active_validator(validator, current_epoch):
        raise GossipReject("validator is not active")

    if current_epoch < validator.activation_epoch + SHARD_COMMITTEE_PERIOD:
        raise GossipReject("validator has not been active long enough")

    if get_pending_balance_to_withdraw(state, validator_index) != 0:
        raise GossipIgnore("validator has pending partial withdrawals")

    if not verify_voluntary_exit_signature(state, signed_voluntary_exit):
        raise GossipReject("invalid voluntary exit signature")

    seen.voluntary_exit_indices.add(validator_index)
```

#### Modified `payload_attestation_message`

```python
def validate_payload_attestation_message_gossip(
    seen: Seen,
    store: Store,
    payload_attestation_message: PayloadAttestationMessage,
    current_time_ms: Uint64,
) -> None:
    data = payload_attestation_message.data
    validator_index = payload_attestation_message.validator_index

    if compute_epoch_at_slot(data.slot) < PQ_DAS_FORK_EPOCH:
        raise GossipReject("payload attestation's slot is pre-pq-das")

    payload_attestation_key = (data.slot, validator_index)
    if payload_attestation_key in seen.payload_attestation_validators:
        raise GossipIgnore("already seen payload attestation from this validator")

    if not is_current_slot(store, data.slot, current_time_ms):
        raise GossipIgnore("payload attestation is not for the current slot")

    if data.beacon_block_root not in store.blocks:
        raise GossipIgnore("payload attestation's block has not been seen")

    if data.beacon_block_root not in store.block_states:
        raise GossipReject("payload attestation's block failed validation")

    if store.blocks[data.beacon_block_root].slot != data.slot:
        raise GossipIgnore("payload attestation's block is not at the assigned slot")

    state = get_head_state(store)

    if validator_index >= len(state.validators):
        raise GossipReject("validator index out of range")

    if validator_index not in get_ptc(state, data.slot):
        raise GossipReject("validator is not in the payload timeliness committee")

    if not verify_validator_signature(
        state,
        validator_index,
        compute_epoch_at_slot(data.slot),
        data,
        DOMAIN_PTC_ATTESTER,
        payload_attestation_message.signature,
    ):
        raise GossipReject("invalid payload attestation signature")

    seen.payload_attestation_validators.add(payload_attestation_key)
```

#### Modified `proposer_preferences`

```python
def validate_proposer_preferences_gossip(
    seen: Seen,
    store: Store,
    signed_proposer_preferences: SignedProposerPreferences,
    current_time_ms: Uint64,
) -> None:
    preferences = signed_proposer_preferences.message

    prefs_key = (preferences.proposal_slot, preferences.dependent_root)
    if prefs_key in seen.proposer_preferences:
        raise GossipIgnore("already seen preferences for this dependent root and proposal slot")

    proposal_epoch = compute_epoch_at_slot(preferences.proposal_slot)
    if proposal_epoch < GLOAS_FORK_EPOCH:
        raise GossipIgnore("proposal epoch is pre-gloas")

    if is_past_slot(store, preferences.proposal_slot, current_time_ms):
        raise GossipIgnore("proposal slot has already started")

    lookahead_start_slot = compute_shuffling_lookahead_start_slot(proposal_epoch)
    if is_future_slot(store, lookahead_start_slot, current_time_ms):
        raise GossipIgnore("proposer for the proposal slot is not yet known")

    if preferences.dependent_root not in store.blocks:
        raise GossipIgnore("dependent block has not been seen")

    if preferences.dependent_root not in store.block_states:
        raise GossipIgnore("dependent block failed validation")

    dependent_slot = compute_shuffling_dependent_slot(proposal_epoch)
    if store.blocks[preferences.dependent_root].slot > dependent_slot:
        raise GossipReject("dependent block is after the shuffling dependent slot")

    if not is_valid_dependent_root(store, preferences.dependent_root, dependent_slot):
        raise GossipIgnore("dependent block is not a possible dependent block")

    state = store.block_states[preferences.dependent_root].copy()
    if state.slot < lookahead_start_slot:
        process_slots(state, lookahead_start_slot)

    lookahead_index = preferences.proposal_slot - lookahead_start_slot
    if state.proposer_lookahead[lookahead_index] != preferences.validator_index:
        raise GossipReject("validator is not the proposer for the given slot")

    validator = state.validators[preferences.validator_index]
    domain = compute_domain(
        DOMAIN_PROPOSER_PREFERENCES,
        compute_fork_version(proposal_epoch),
        state.genesis_validators_root,
    )
    signature = signed_proposer_preferences.signature
    if is_pq_validator(validator, proposal_epoch):
        if len(signature) != XMSS_SIGNATURE_SIZE or not xmss_verify(
            validator.pq_pubkey,
            compute_xmss_signing_root(preferences, domain),
            XMSSSignature(bytes(signature)),
        ):
            raise GossipReject("invalid proposer preferences signature")
    else:
        if len(signature) != BLS_SIGNATURE_SIZE or not bls.Verify(
            validator.pubkey,
            compute_signing_root(preferences, domain),
            BLSSignature(bytes(signature)),
        ):
            raise GossipReject("invalid proposer preferences signature")

    seen.proposer_preferences[prefs_key] = preferences
```

### Attestation subnets

#### Modified `beacon_attestation_{subnet_id}`

```python
def validate_beacon_attestation_gossip(
    seen: Seen,
    store: Store,
    attestation: SingleAttestation,
    current_time_ms: Uint64,
    subnet_id: SubnetID,
    block_payload_statuses: dict[Root, PayloadValidationStatus],
) -> None:
    """
    Validate an unaggregated ``SingleAttestation`` on one of the
    ``PQ_DAS_SUBNET_COUNT`` gossip subnets. Deduplicates by
    ``(attestation_epoch, attester_index)`` so multi-epoch FFG rounds propagate
    fresh votes every epoch.
    """
    data = attestation.data
    committee_index = attestation.committee_index
    attester_index = attestation.attester_index
    attestation_epoch = compute_epoch_at_slot(data.slot)
    target_epoch = data.target.epoch

    attestation_epoch_key = (attestation_epoch, attester_index)
    if attestation_epoch_key in seen.attestation_validator_epochs:
        raise GossipIgnore("already seen attestation for this epoch and validator")

    if data.index > 1:
        raise GossipReject("attestation data index must be 0 or 1")

    block_root = data.beacon_block_root
    if block_root not in store.blocks:
        raise GossipIgnore("block being voted for has not been seen")

    if block_root not in store.block_states:
        raise GossipReject("block being voted for failed validation")

    if is_future_slot(store, data.slot, current_time_ms):
        raise GossipIgnore("attestation slot is from a future slot")

    if not is_current_or_previous_epoch(store, attestation_epoch, current_time_ms):
        raise GossipIgnore("attestation epoch is not current or previous epoch")

    if attestation_epoch < PQ_DAS_FORK_EPOCH:
        raise GossipIgnore("attestation epoch is before the pq-das upgrade")

    state = get_head_state(store)
    if attestation_epoch + 1 < get_current_epoch(state):
        raise GossipIgnore("attestation epoch is older than the head state's previous epoch")
    if get_current_epoch(state) < attestation_epoch:
        state = state.copy()
        process_slots(state, compute_start_slot_at_epoch(attestation_epoch))

    if attestation_epoch >= state.current_round_start_epoch:
        expected_target_epoch = state.current_round_start_epoch
    else:
        expected_target_epoch = state.previous_round_start_epoch
    if target_epoch != expected_target_epoch:
        raise GossipReject("attestation target epoch does not match FFG round start epoch")

    committees_per_slot = get_committee_count_per_slot(state, attestation_epoch)
    if committee_index >= committees_per_slot:
        raise GossipReject("committee index out of range")

    expected_subnet = compute_subnet_for_attestation(
        committees_per_slot, data.slot, committee_index
    )
    if expected_subnet != subnet_id:
        raise GossipReject("attestation is for wrong subnet")

    committee = get_beacon_committee(state, data.slot, committee_index)
    if attester_index not in committee:
        raise GossipReject("attester is not a member of the committee")

    if not verify_validator_signature(
        state,
        attester_index,
        attestation_epoch,
        data,
        DOMAIN_BEACON_ATTESTER,
        attestation.signature,
    ):
        raise GossipReject("invalid attestation signature")

    target_checkpoint_block = get_checkpoint_block(store, block_root, target_epoch)
    if target_checkpoint_block != data.target.root:
        raise GossipReject("target block is not an ancestor of LMD vote block")

    finalized_epoch = store.finalized_checkpoint.epoch
    finalized_checkpoint_block = get_checkpoint_block(store, block_root, finalized_epoch)
    if finalized_checkpoint_block != store.finalized_checkpoint.root:
        raise GossipIgnore("finalized checkpoint is not an ancestor of block")

    verify_attestation_payload_status(store, data, block_payload_statuses)
    seen.attestation_validator_epochs.add(attestation_epoch_key)
```

## The Req/Resp domain

### Modified `verify_backfilled_execution_payload_envelope_signature`

```python
def verify_backfilled_execution_payload_envelope_signature(
    state: BeaconState,
    block: BeaconBlock,
    signed_envelope: SignedExecutionPayloadEnvelope,
) -> None:
    envelope = signed_envelope.message
    block_epoch = compute_epoch_at_slot(block.slot)
    fork_version = compute_fork_version(block_epoch)
    domain = compute_domain(DOMAIN_BEACON_BUILDER, fork_version, state.genesis_validators_root)
    signature = signed_envelope.signature

    if envelope.builder_index == BUILDER_INDEX_SELF_BUILD:
        validator = state.validators[block.proposer_index]
        if is_pq_validator(validator, block_epoch):
            assert len(signature) == XMSS_SIGNATURE_SIZE
            assert xmss_verify(
                validator.pq_pubkey,
                compute_xmss_signing_root(envelope, domain),
                XMSSSignature(bytes(signature)),
            )
        else:
            assert len(signature) == BLS_SIGNATURE_SIZE
            assert bls.Verify(
                validator.pubkey,
                compute_signing_root(envelope, domain),
                BLSSignature(bytes(signature)),
            )
    elif is_original_builder(state, envelope.builder_index, block.slot):
        builder = state.builders[envelope.builder_index]
        if is_pq_builder(builder, block_epoch):
            assert len(signature) == XMSS_SIGNATURE_SIZE
            assert xmss_verify(
                builder.pq_pubkey,
                compute_xmss_signing_root(envelope, domain),
                XMSSSignature(bytes(signature)),
            )
        else:
            assert len(signature) == BLS_SIGNATURE_SIZE
            assert bls.Verify(
                builder.pubkey,
                compute_signing_root(envelope, domain),
                BLSSignature(bytes(signature)),
            )
```
