# PQ-DAS -- Honest Builder

## Introduction

This document specifies dual BLS / `leanXMSS` signing helpers for honest
builders under PQ-DAS.

## Builder activities

### Constructing the `SignedExecutionPayloadBid`

#### Modified `get_execution_payload_bid_signature`

```python
def get_execution_payload_bid_signature(
    state: BeaconState,
    bid: ExecutionPayloadBid,
    privkey: int | Bytes32,
    leaf_index: Uint64 | None = None,
) -> ConsensusSignature:
    bid_epoch = compute_epoch_at_slot(bid.slot)
    domain = compute_domain(
        DOMAIN_BEACON_BUILDER,
        compute_fork_version(bid_epoch),
        state.genesis_validators_root,
    )
    if is_pq_builder(state.builders[bid.builder_index], bid_epoch):
        assert isinstance(privkey, bytes) and leaf_index is not None
        sig = xmss_sign(Bytes32(privkey), leaf_index, compute_xmss_signing_root(bid, domain))
        return ConsensusSignature(data=bytes(sig))
    assert isinstance(privkey, int)
    return ConsensusSignature(data=bytes(bls.Sign(privkey, compute_signing_root(bid, domain))))
```

### Constructing the `SignedExecutionPayloadEnvelope`

#### Modified `get_execution_payload_envelope_signature`

```python
def get_execution_payload_envelope_signature(
    state: BeaconState,
    envelope: ExecutionPayloadEnvelope,
    privkey: int | Bytes32,
    leaf_index: Uint64 | None = None,
) -> ConsensusSignature:
    epoch = compute_epoch_at_slot(state.slot)
    domain = get_domain(state, DOMAIN_BEACON_BUILDER, epoch)
    builder_index = envelope.builder_index
    if builder_index == BUILDER_INDEX_SELF_BUILD:
        validator_index = state.latest_block_header.proposer_index
        use_pq = is_pq_validator(state.validators[validator_index], epoch)
    else:
        use_pq = is_pq_builder(state.builders[builder_index], epoch)

    if use_pq:
        assert isinstance(privkey, bytes) and leaf_index is not None
        sig = xmss_sign(Bytes32(privkey), leaf_index, compute_xmss_signing_root(envelope, domain))
        return ConsensusSignature(data=bytes(sig))
    assert isinstance(privkey, int)
    return ConsensusSignature(
        data=bytes(bls.Sign(privkey, compute_signing_root(envelope, domain)))
    )
```
