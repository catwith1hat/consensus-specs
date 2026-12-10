# Dynamic finality for Heze -- Honest builder

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Builder activities](#builder-activities)
  - [Constructing the `SignedExecutionPayloadBid`](#constructing-the-signedexecutionpayloadbid)
  - [Modified `get_execution_payload_bid_signature`](#modified-get_execution_payload_bid_signature)
  - [Modified `get_execution_payload_envelope_signature`](#modified-get_execution_payload_envelope_signature)

<!-- mdformat-toc end -->

## Introduction

This document updates the [Gloas Honest Builder](../../gloas/builder.md) helpers
to derive signature domains and proposer preference dependent roots from the
branch's dynamic epoch schedule.

## Builder activities

### Constructing the `SignedExecutionPayloadBid`

In step 7 of bid construction, match `SignedProposerPreferences` against
`get_shuffling_dependent_root(store, bid.parent_block_root, get_epoch_at_slot(parent_state, bid.slot))`,
where `parent_state` is the post-state of `bid.parent_block_root` and `store` is
the fork choice store.

### Modified `get_execution_payload_bid_signature`

```python
def get_execution_payload_bid_signature(
    state: BeaconState, bid: ExecutionPayloadBid, privkey: int
) -> BLSSignature:
    domain = compute_domain(
        DOMAIN_BEACON_BUILDER,
        # [Modified in DynamicFinality]
        compute_fork_version(get_epoch_at_slot(state, bid.slot)),
        state.genesis_validators_root,
    )
    signing_root = compute_signing_root(bid, domain)
    return bls.Sign(privkey, signing_root)
```

### Modified `get_execution_payload_envelope_signature`

```python
def get_execution_payload_envelope_signature(
    state: BeaconState, envelope: ExecutionPayloadEnvelope, privkey: int
) -> BLSSignature:
    # [Modified in DynamicFinality]
    domain = get_domain(state, DOMAIN_BEACON_BUILDER, get_epoch_at_slot(state, state.slot))
    signing_root = compute_signing_root(envelope, domain)
    return bls.Sign(privkey, signing_root)
```
