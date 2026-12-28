# PQ-DAS -- Honest Validator

## Introduction

This document specifies honest validator responsibilities for PQ-DAS:

- Dual BLS / `leanXMSS` signing helpers dispatched by `is_pq_validator`.
- Hash-based VRF tree generation (`compute_vrf_secret`, `compute_vrf_node`,
  `compute_vrf_root`, `compute_vrf_proof`) for PQ proposers.
- Unaggregated `SingleAttestation` broadcast across `PQ_DAS_SUBNET_COUNT = 128`
  subnets (`compute_subnet_for_attestation`).
- Secret VRF-audited block attestation packing (`compute_block_attestations`),
  prioritizing PQ attestations first under the `(1 - p^4) / 2` PQ reward curve.

## Constants

### Misc

| Name                    | Value                             |
| ----------------------- | --------------------------------- |
| `VRF_SECRET_DOMAIN`     | `b"VRF_SECRET"`                   |
| `VRF_SECRET_BATCH_SIZE` | `Uint64(2**10)` (= 1,024)         |
| `XMSS_KEY_LEAVES`       | `Uint64(2**32)` (= 4,294,967,296) |

## Helpers

### New `XMSSLeafCounter`

```python
@dataclass
class XMSSLeafCounter:
    next_leaf_index: Uint64
```

### New `get_next_xmss_leaf_index`

```python
def get_next_xmss_leaf_index(counter: XMSSLeafCounter) -> Uint64:
    """
    Return the next unused leaf of an XMSS key and advance ``counter`` past it.
    """
    assert counter.next_leaf_index < XMSS_KEY_LEAVES
    leaf_index = counter.next_leaf_index
    counter.next_leaf_index += 1
    return leaf_index
```

### VRF tree

#### New `compute_vrf_secret`

```python
def compute_vrf_secret(vrf_seed: Bytes32, index: Uint64) -> Bytes40:
    batch = index // VRF_SECRET_BATCH_SIZE
    offset = 40 * (index % VRF_SECRET_BATCH_SIZE)
    data = VRF_SECRET_DOMAIN + vrf_seed + uint_to_bytes(batch)
    secrets = shake256_hash(data).digest(offset + 40)
    return Bytes40(secrets[offset:])
```

#### New `compute_vrf_node`

```python
def compute_vrf_node(vrf_seed: Bytes32, height: Uint64, index: Uint64) -> Bytes40:
    if height == 0:
        return compute_vrf_leaf(compute_vrf_secret(vrf_seed, index), index)
    left = compute_vrf_node(vrf_seed, height - 1, 2 * index)
    right = compute_vrf_node(vrf_seed, height - 1, 2 * index + 1)
    return shake256(left + right)
```

#### New `compute_vrf_root`

```python
def compute_vrf_root(vrf_seed: Bytes32) -> VRFRoot:
    return VRFRoot(compute_vrf_node(vrf_seed, VRF_TREE_DEPTH, Uint64(0)))
```

#### New `compute_vrf_proof`

```python
def compute_vrf_proof(vrf_seed: Bytes32, slot: Slot) -> VRFProof:
    branch = [
        compute_vrf_node(vrf_seed, Uint64(height), Uint64((slot // 2**height) ^ 1))
        for height in range(VRF_TREE_DEPTH)
    ]
    return VRFProof(data=[compute_vrf_secret(vrf_seed, Uint64(slot))] + branch)
```

## Beacon chain responsibilities

### Block and sidecar proposal

#### Modified `compute_new_state_root`

```python
def compute_new_state_root(state: BeaconState, block: BeaconBlock) -> Root:
    temp_state: BeaconState = state.copy()
    signed_block = SignedBeaconBlock(message=block, signature=ConsensusSignature())
    state_transition(temp_state, signed_block, validate_result=False)
    return hash_tree_root(temp_state)
```

#### Modified `get_block_signature`

```python
def get_block_signature(
    state: BeaconState,
    block: BeaconBlock,
    privkey: int | Bytes32,
    leaf_index: Uint64 | None = None,
) -> ConsensusSignature:
    epoch = compute_epoch_at_slot(block.slot)
    domain = get_domain(state, DOMAIN_BEACON_PROPOSER, epoch)
    if is_pq_validator(state.validators[block.proposer_index], epoch):
        assert isinstance(privkey, bytes) and leaf_index is not None
        sig = xmss_sign(Bytes32(privkey), leaf_index, compute_xmss_signing_root(block, domain))
        return ConsensusSignature(data=bytes(sig))
    assert isinstance(privkey, int)
    return ConsensusSignature(data=bytes(bls.Sign(privkey, compute_signing_root(block, domain))))
```

#### Modified `get_epoch_signature`

```python
def get_epoch_signature(
    state: BeaconState,
    block: BeaconBlock,
    privkey: int,
) -> RandaoReveal:
    epoch = compute_epoch_at_slot(block.slot)
    domain = get_domain(state, DOMAIN_RANDAO, epoch)
    signing_root = compute_signing_root(epoch, domain)
    return RandaoReveal(data=bytes(bls.Sign(privkey, signing_root)))
```

#### Modified `get_signed_proposer_preferences`

```python
def get_signed_proposer_preferences(
    store: Store,
    state: BeaconState,
    head_root: Root,
    proposal_slot: Slot,
    validator_index: ValidatorIndex,
    fee_recipient: ExecutionAddress,
    target_gas_limit: Uint64,
    privkey: int | Bytes32,
    leaf_index: Uint64 | None = None,
) -> SignedProposerPreferences:
    proposal_epoch = compute_epoch_at_slot(proposal_slot)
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
    if is_pq_validator(state.validators[validator_index], proposal_epoch):
        assert isinstance(privkey, bytes) and leaf_index is not None
        sig = xmss_sign(
            Bytes32(privkey), leaf_index, compute_xmss_signing_root(preferences, domain)
        )
        signature = ConsensusSignature(data=bytes(sig))
    else:
        assert isinstance(privkey, int)
        signature = ConsensusSignature(
            data=bytes(bls.Sign(privkey, compute_signing_root(preferences, domain)))
        )
    return SignedProposerPreferences(message=preferences, signature=signature)
```

#### New `is_valid_single_attestation_for_block`

```python
def is_valid_single_attestation_for_block(
    state: BeaconState,
    single_attestation: SingleAttestation,
    parent_slot: Slot,
    audit_seed: Bytes32,
) -> bool:
    """
    Check whether ``single_attestation`` belongs to a secret-audited committee
    of this block and passes full consensus verification.
    """
    data = single_attestation.data
    att_epoch = compute_epoch_at_slot(data.slot)
    if data.slot not in get_block_audited_slot_range(state, parent_slot):
        return False

    committee_count = get_committee_count_per_slot(state, att_epoch)
    expected_committee = compute_audited_committee_index(audit_seed, data.slot, committee_count)
    if single_attestation.committee_index != expected_committee:
        return False
    if data.index >= 2:
        return False
    if is_attestation_same_slot(state, data) and data.index != 0:
        return False

    if att_epoch >= state.current_round_start_epoch:
        if data.target.epoch != state.current_round_start_epoch:
            return False
        if data.source != state.current_justified_checkpoint:
            return False
    else:
        if state.current_ffg_round <= 1:
            return False
        if data.target.epoch != state.previous_round_start_epoch:
            return False
        if data.source != state.previous_justified_checkpoint:
            return False

    committee = get_beacon_committee(state, data.slot, expected_committee)
    if single_attestation.attester_index not in committee:
        return False

    return verify_validator_signature(
        state,
        single_attestation.attester_index,
        att_epoch,
        data,
        DOMAIN_BEACON_ATTESTER,
        single_attestation.signature,
    )
```

#### New `compute_attestation_from_group`

```python
def compute_attestation_from_group(
    state: BeaconState,
    group: Sequence[SingleAttestation],
) -> Attestation:
    """
    Pack a same-data, same-committee group of verified ``SingleAttestation``s
    into an unaggregated ``Attestation`` sorted by validator index.
    """
    data = group[0].data
    committee_index = group[0].committee_index
    attester_indices = {single.attester_index for single in group}

    committee = get_beacon_committee(state, data.slot, committee_index)
    aggregation_bits = [validator_index in attester_indices for validator_index in committee]
    signatures = [
        single.signature for single in sorted(group, key=lambda single: single.attester_index)
    ]

    return Attestation(
        aggregation_bits=AggregationBits(data=aggregation_bits),
        data=data,
        signature=ConsensusSignatures(data=signatures),
        committee_bits=CommitteeBits(
            data=[index == committee_index for index in range(MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        ),
    )
```

#### New `compute_block_attestations`

```python
def compute_block_attestations(
    state: BeaconState,
    parent_slot: Slot,
    audit_seed: Bytes32,
    single_attestations: Sequence[SingleAttestation],
    attester_slashings: Sequence[AttesterSlashing],
) -> Sequence[Attestation]:
    """
    Pack valid secret-audited ``SingleAttestation``s for the block, ranking PQ
    attesters ahead of BLS attesters (maximizing PQ proposer rewards)
    within ``MAX_ATTESTATION_SIGNATURES_PER_BLOCK`` and ``MAX_ATTESTATIONS_PQ_DAS``.
    """
    slashing_sigs = sum(
        len(s.attestation_1.attesting_indices) + len(s.attestation_2.attesting_indices)
        for s in attester_slashings
    )
    signature_budget = saturating_sub(MAX_ATTESTATION_SIGNATURES_PER_BLOCK, Uint64(slashing_sigs))

    # Rank PQ attesters ahead of BLS attesters to capture PQ proposer bonus
    prioritized = sorted(
        single_attestations,
        key=lambda s: (
            0
            if s.attester_index < len(state.validators)
            and is_pq_validator(
                state.validators[s.attester_index], compute_epoch_at_slot(s.data.slot)
            )
            else 1,
            s.attester_index,
        ),
    )

    data_roots: list[Root] = []
    groups: list[list[SingleAttestation]] = []
    signature_count = Uint64(0)

    for single in prioritized:
        if signature_count >= signature_budget:
            break
        if not is_valid_single_attestation_for_block(state, single, parent_slot, audit_seed):
            continue
        data_root = hash_tree_root(single.data)
        if data_root not in data_roots:
            if len(groups) >= MAX_ATTESTATIONS_PQ_DAS:
                continue
            data_roots.append(data_root)
            groups.append([])
        group = groups[data_roots.index(data_root)]
        if all(existing.attester_index != single.attester_index for existing in group):
            group.append(single)
            signature_count += 1

    return [compute_attestation_from_group(state, group) for group in groups if len(group) > 0]
```

### Attesting

#### Modified `get_attestation_signature`

```python
def get_attestation_signature(
    state: BeaconState,
    attestation_data: AttestationData,
    privkey: int | Bytes32,
    validator_index: ValidatorIndex | None = None,
    leaf_index: Uint64 | None = None,
) -> ConsensusSignature:
    att_epoch = compute_epoch_at_slot(attestation_data.slot)
    domain = get_domain(state, DOMAIN_BEACON_ATTESTER, att_epoch)
    if validator_index is not None and is_pq_validator(state.validators[validator_index], att_epoch):
        assert isinstance(privkey, bytes) and leaf_index is not None
        sig = xmss_sign(
            Bytes32(privkey), leaf_index, compute_xmss_signing_root(attestation_data, domain)
        )
        return ConsensusSignature(data=bytes(sig))
    assert isinstance(privkey, int)
    return ConsensusSignature(
        data=bytes(bls.Sign(privkey, compute_signing_root(attestation_data, domain)))
    )
```

#### Modified `compute_subnet_for_attestation`

```python
def compute_subnet_for_attestation(
    committees_per_slot: Uint64,
    slot: Slot,
    committee_index: CommitteeIndex,
) -> SubnetID:
    """
    Map ``(slot, committee_index)`` onto the static pool of
    ``PQ_DAS_SUBNET_COUNT`` (= 128) gossipsub attestation subnets.
    """
    slots_since_epoch_start = Uint64(slot % SLOTS_PER_EPOCH)
    committees_since_epoch_start = committees_per_slot * slots_since_epoch_start
    return SubnetID((committees_since_epoch_start + committee_index) % PQ_DAS_SUBNET_COUNT)
```

### Payload timeliness attestation

#### Modified `get_payload_attestation_message_signature`

```python
def get_payload_attestation_message_signature(
    state: BeaconState,
    attestation: PayloadAttestationMessage,
    privkey: int | Bytes32,
    leaf_index: Uint64 | None = None,
) -> ConsensusSignature:
    att_epoch = compute_epoch_at_slot(attestation.data.slot)
    domain = get_domain(state, DOMAIN_PTC_ATTESTER, att_epoch)
    if is_pq_validator(state.validators[attestation.validator_index], att_epoch):
        assert isinstance(privkey, bytes) and leaf_index is not None
        sig = xmss_sign(
            Bytes32(privkey), leaf_index, compute_xmss_signing_root(attestation.data, domain)
        )
        return ConsensusSignature(data=bytes(sig))
    assert isinstance(privkey, int)
    return ConsensusSignature(
        data=bytes(bls.Sign(privkey, compute_signing_root(attestation.data, domain)))
    )
```

## Ethereum Beacon APIs

### Dual-signature attestation submission

To keep validator client (VC) and remote-signer architectures simple during the
hybrid BLS/PQ transition, a VC does not need to track on-chain
`pq_activation_epoch` state or race EL-to-CL registration confirmations across
chain reorgs.

When posting attestations to a beacon node (e.g., via the Ethereum Beacon API
`POST /eth/v2/beacon/pool/attestations` endpoint):

1. **Validator client submission:** Once a validator holds both its legacy BLS
   key and registered `leanXMSS` key material, the VC signs the identical
   `AttestationData` with **both** BLS and `leanXMSS` (advancing its local
   crash-safe monotonic `XMSSLeafCounter` by one leaf and enforcing its normal
   EIP-3076 slashing-protection checks) and submits both signatures alongside
   the attestation metadata to the beacon node.
2. **Beacon node selection and broadcast:** Upon receiving the dual-signed
   submission, the consensus-layer beacon node evaluates
   `is_pq_validator(state.validators[attester_index], compute_epoch_at_slot(data.slot))`
   against its current head `BeaconState`, selects the single consensus-active
   signature (`xmss_signature` if PQ-active, `bls_signature` otherwise),
   constructs the canonical `SingleAttestation`, and broadcasts **only** that
   selected signature onto the target `beacon_attestation_{subnet_id}` P2P
   subnet.
3. **Transition lifecycle and safety:**
   - Before PQ key registration, a legacy VC submits only the BLS signature.
   - During the `PQ_ACTIVATION_DELAY_EPOCHS` window (and across any chain reorg
     that shifts the registration block between epochs), dual submission lets
     the beacon node transparently choose BLS on one branch and `leanXMSS` on
     another with zero extra VC round-trips and zero risk of an `S`-multiplied
     missed-audit penalty.
   - Signing identical `AttestationData` under both BLS and `leanXMSS` is never
     slashable (`data_1 == data_2`, and only one scheme is valid for a given
     `(state, epoch)`).
   - Once `pq_activation_epoch` is finalized, the VC MAY stop attaching the
     legacy BLS signature and submit only the `leanXMSS` signature.

*Note*: The same dual-signature VC-to-BN pattern optionally generalizes to
other validator signing endpoints (`PayloadAttestationMessage`,
`SignedProposerPreferences`, and `SignedBeaconBlock`) around a validator's
`pq_activation_epoch` boundary.
