# Dynamic finality for Heze -- Validator duties

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
  - [New `get_attestation_subnet`](#new-get_attestation_subnet)
  - [Modified `get_committee_assignment`](#modified-get_committee_assignment)
  - [Modified `get_epoch_signature`](#modified-get_epoch_signature)
  - [Modified `get_block_signature`](#modified-get_block_signature)
  - [Modified `get_slot_signature`](#modified-get_slot_signature)
  - [Modified `get_aggregate_and_proof_signature`](#modified-get_aggregate_and_proof_signature)
  - [Modified `compute_subnets_for_sync_committee`](#modified-compute_subnets_for_sync_committee)
  - [Modified `get_sync_committee_selection_proof`](#modified-get_sync_committee_selection_proof)
  - [Modified `get_contribution_and_proof_signature`](#modified-get_contribution_and_proof_signature)
  - [Modified `get_ptc_assignment`](#modified-get_ptc_assignment)
  - [Modified `get_upcoming_proposal_slots`](#modified-get_upcoming_proposal_slots)
  - [Modified `get_signed_proposer_preferences`](#modified-get_signed_proposer_preferences)
  - [Modified `get_payload_attestation_message_signature`](#modified-get_payload_attestation_message_signature)

<!-- mdformat-toc end -->

## Introduction

These helpers derive duties, signature domains, and attestation subnets from the
same branch state used to validate blocks. Gossip, peer discovery, light-client
sync, and fast confirmation need follow-up specification before networking a
testnet. Future fork, blob schedule, and sync committee epoch indices retain
their ordinary numeric meaning, but their wall-clock durations will depend on
the schedule. The same applies to churn, issuance, and inactivity penalties that
are evaluated per epoch. This experiment retains the existing per-slot
sync-aggregate reward normalization.

Validators derive the attestation subnet with `get_attestation_subnet` using the
branch state that supplied their committee assignment.

### New `get_attestation_subnet`

```python
def get_attestation_subnet(
    state: BeaconState, slot: Slot, committee_index: CommitteeIndex
) -> SubnetID:
    """
    Return the subnet for the assigned committee and slot.
    """
    epoch = get_epoch_at_slot(state, slot)
    committees_per_slot = get_committee_count_per_slot(state, epoch)
    slot_offset = Uint64(slot - get_epoch_start_slot(state, epoch))
    return SubnetID(
        (committees_per_slot * slot_offset + committee_index) % ATTESTATION_SUBNET_COUNT
    )
```

### Modified `get_committee_assignment`

```python
def get_committee_assignment(
    state: BeaconState, epoch: Epoch, validator_index: ValidatorIndex
) -> tuple[Sequence[ValidatorIndex], CommitteeIndex, Slot] | None:
    """
    Return the committee assignment in the ``epoch`` for ``validator_index``.
    ``assignment`` returned is a tuple of the following form:
        * ``assignment[0]`` is the list of validators in the committee
        * ``assignment[1]`` is the index to which the committee is assigned
        * ``assignment[2]`` is the slot at which the committee is assigned
    Return None if no assignment.
    """
    next_epoch = get_current_epoch(state) + 1
    assert epoch <= next_epoch

    start_slot = get_epoch_start_slot(state, epoch)
    committee_count_per_slot = get_committee_count_per_slot(state, epoch)
    for slot in range(start_slot, start_slot + get_epoch_length(state, epoch)):
        for index in range(committee_count_per_slot):
            committee = get_beacon_committee(state, Slot(slot), CommitteeIndex(index))
            if validator_index in committee:
                return committee, CommitteeIndex(index), Slot(slot)
    return None
```

### Modified `get_epoch_signature`

```python
def get_epoch_signature(state: BeaconState, block: BeaconBlock, privkey: int) -> BLSSignature:
    domain = get_domain(state, DOMAIN_RANDAO, get_epoch_at_slot(state, block.slot))
    signing_root = compute_signing_root(get_epoch_at_slot(state, block.slot), domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `get_block_signature`

```python
def get_block_signature(state: BeaconState, block: BeaconBlock, privkey: int) -> BLSSignature:
    domain = get_domain(state, DOMAIN_BEACON_PROPOSER, get_epoch_at_slot(state, block.slot))
    signing_root = compute_signing_root(block, domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `get_slot_signature`

```python
def get_slot_signature(state: BeaconState, slot: Slot, privkey: int) -> BLSSignature:
    domain = get_domain(state, DOMAIN_SELECTION_PROOF, get_epoch_at_slot(state, slot))
    signing_root = compute_signing_root(slot, domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `get_aggregate_and_proof_signature`

```python
def get_aggregate_and_proof_signature(
    state: BeaconState, aggregate_and_proof: AggregateAndProof, privkey: int
) -> BLSSignature:
    aggregate = aggregate_and_proof.aggregate
    domain = get_domain(
        state, DOMAIN_AGGREGATE_AND_PROOF, get_epoch_at_slot(state, aggregate.data.slot)
    )
    signing_root = compute_signing_root(aggregate_and_proof, domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `compute_subnets_for_sync_committee`

```python
def compute_subnets_for_sync_committee(
    state: BeaconState, slot: Slot, validator_index: ValidatorIndex
) -> set[SubnetID]:
    next_slot_epoch = get_epoch_at_slot(state, slot + 1)
    if compute_sync_committee_period(get_current_epoch(state)) == compute_sync_committee_period(
        next_slot_epoch
    ):
        sync_committee = state.current_sync_committee
    else:
        sync_committee = state.next_sync_committee

    target_pubkey = state.validators[validator_index].pubkey
    sync_committee_indices = [
        index for index, pubkey in enumerate(sync_committee.pubkeys) if pubkey == target_pubkey
    ]
    return {
        SubnetID(index // (SYNC_COMMITTEE_SIZE // SYNC_COMMITTEE_SUBNET_COUNT))
        for index in sync_committee_indices
    }
```

### Modified `get_sync_committee_selection_proof`

```python
def get_sync_committee_selection_proof(
    state: BeaconState, slot: Slot, subcommittee_index: Uint64, privkey: int
) -> BLSSignature:
    domain = get_domain(
        state, DOMAIN_SYNC_COMMITTEE_SELECTION_PROOF, get_epoch_at_slot(state, slot)
    )
    signing_data = SyncAggregatorSelectionData(
        slot=slot,
        subcommittee_index=subcommittee_index,
    )
    signing_root = compute_signing_root(signing_data, domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `get_contribution_and_proof_signature`

```python
def get_contribution_and_proof_signature(
    state: BeaconState, contribution_and_proof: ContributionAndProof, privkey: int
) -> BLSSignature:
    contribution = contribution_and_proof.contribution
    domain = get_domain(
        state, DOMAIN_CONTRIBUTION_AND_PROOF, get_epoch_at_slot(state, contribution.slot)
    )
    signing_root = compute_signing_root(contribution_and_proof, domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `get_ptc_assignment`

```python
def get_ptc_assignment(
    state: BeaconState, epoch: Epoch, validator_index: ValidatorIndex
) -> Slot | None:
    """
    Returns the slot during the requested epoch in which the validator with
    index ``validator_index`` is a member of the PTC. Returns None if no
    assignment is found.
    """
    max_epoch = get_current_epoch(state) + MIN_SEED_LOOKAHEAD
    assert epoch <= max_epoch

    start_slot = get_epoch_start_slot(state, epoch)
    for slot in range(start_slot, start_slot + get_epoch_length(state, epoch)):
        if validator_index in get_ptc(state, Slot(slot)):
            return Slot(slot)
    return None
```

### Modified `get_upcoming_proposal_slots`

```python
def get_upcoming_proposal_slots(
    state: BeaconState, validator_index: ValidatorIndex
) -> Sequence[Slot]:
    """
    Get the future slots within the proposer lookahead for which
    ``validator_index`` is proposing.
    """
    current_epoch_start_slot = get_epoch_start_slot(state, get_current_epoch(state))
    upcoming_proposal_slots = []
    for offset, proposer_index in enumerate(state.proposer_lookahead):
        slot = current_epoch_start_slot + offset
        if slot <= state.slot:
            continue
        if validator_index == proposer_index:
            upcoming_proposal_slots.append(slot)
    return upcoming_proposal_slots
```

### Modified `get_signed_proposer_preferences`

```python
def get_signed_proposer_preferences(
    store: Store,
    state: BeaconState,
    head_root: Root,
    proposal_slot: Slot,
    validator_index: ValidatorIndex,
    fee_recipient: ExecutionAddress,
    target_gas_limit: Uint64,
    privkey: int,
) -> SignedProposerPreferences:
    proposal_epoch = get_epoch_at_slot(state, proposal_slot)
    dependent_root = get_shuffling_dependent_root(store, head_root, proposal_epoch)
    preferences = ProposerPreferences(
        dependent_root=dependent_root,
        proposal_slot=proposal_slot,
        validator_index=validator_index,
        fee_recipient=fee_recipient,
        target_gas_limit=target_gas_limit,
    )
    domain = compute_domain(
        DOMAIN_PROPOSER_PREFERENCES,
        compute_fork_version(proposal_epoch),
        state.genesis_validators_root,
    )
    signing_root = compute_signing_root(preferences, domain)
    signature = bls.Sign(privkey, signing_root)
    return SignedProposerPreferences(message=preferences, signature=signature)
```

### Modified `get_payload_attestation_message_signature`

```python
def get_payload_attestation_message_signature(
    state: BeaconState, attestation: PayloadAttestationMessage, privkey: int
) -> BLSSignature:
    domain = get_domain(state, DOMAIN_PTC_ATTESTER, get_epoch_at_slot(state, attestation.data.slot))
    signing_root = compute_signing_root(attestation.data, domain)
    return bls.Sign(privkey, signing_root)
```
