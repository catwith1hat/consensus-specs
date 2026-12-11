# PQ-Orbit -- Networking and Witness Pruning

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Types](#types)
  - [New `PQSignatureDigests`](#new-pqsignaturedigests)
  - [New `CompactAttestations`](#new-compactattestations)
  - [New `PrunedAttestations`](#new-prunedattestations)
- [Containers](#containers)
  - [New containers](#new-containers)
    - [`CompactAttestation`](#compactattestation)
    - [`CompactBeaconBlockBody`](#compactbeaconblockbody)
    - [`CompactBeaconBlock`](#compactbeaconblock)
    - [`SignedCompactBeaconBlock`](#signedcompactbeaconblock)
    - [`PrunedAttestation`](#prunedattestation)
- [Helpers](#helpers)
  - [Compact block reconstruction](#compact-block-reconstruction)
    - [New `compute_pq_signature_digest`](#new-compute_pq_signature_digest)
    - [New `compress_signed_beacon_block`](#new-compress_signed_beacon_block)
    - [New `reconstruct_signed_beacon_block`](#new-reconstruct_signed_beacon_block)
  - [Historical signature witness pruning](#historical-signature-witness-pruning)
    - [New `prune_block_attestation_signatures`](#new-prune_block_attestation_signatures)

<!-- mdformat-toc end -->

## Introduction

Because Heze/Gloas enforces a 3.0-second attestation deadline
(`ATTESTATION_DUE_BPS_GLOAS = 2500`), re-broadcasting 256 to 1,024 raw
2,200-byte `leanXMSS` signatures inside `SignedBeaconBlock` saturates
residential upload links (2.9s–10.1s at 15 Mbps across $D = 8$ GossipSub peers)
and appends 1.48–2.96 TB/year of historical witness data.

Solo-Friendly PQ-Orbit separates block propagation and historical storage from
raw signature witnesses:

1. **Compact-Block Gossip (`SignedCompactBeaconBlock`)**: Individual 2,200-byte
   attestations already propagate across attestation subnets throughout the
   preceding 12-second slot. Block gossip replaces each 2,200-byte signature in
   `Attestation.signatures` with an 8-byte collision-resistant digest
   (`compute_pq_signature_digest`), shrinking block signature payloads by
   **99.6%** (`2.25 MB -> 8.2 KB`). Receiving peers reconstruct the canonical
   `SignedBeaconBlock` from their local attestation mempool, requesting any
   missing signatures via single-roundtrip `Req/Resp`.
2. **Historical Witness Pruning (`PrunedAttestation`)**: Once blocks pass
   finalization and weak-subjectivity retention, nodes discard raw 2,200-byte
   `PQSignature` witnesses while retaining `aggregation_bits`, `committee_bits`,
   and the `PQSignature` list `hash_tree_root` so full `BeaconBlockBody` Merkle
   roots remain verifiable at \<2% of the unpruned storage footprint.

## Types

### New `PQSignatureDigests`

```python
class PQSignatureDigests(ProgressiveList[Bytes8]):
    """
    8-byte digests identifying pre-gossiped leanXMSS attestation signatures.
    """

    LIMIT = MAX_ATTESTATION_SIGNATURES_PER_BLOCK
```

### New `CompactAttestations`

```python
class CompactAttestations(ProgressiveList[CompactAttestation]):
    """
    Compact attestations carried on the early-slot block gossip topic.
    """

    LIMIT = MAX_ATTESTATIONS_PQ_ORBIT
```

### New `PrunedAttestations`

```python
class PrunedAttestations(ProgressiveList[PrunedAttestation]):
    """
    Finalized historical attestations with raw 2,200-byte PQ signature witnesses pruned.
    """

    LIMIT = MAX_ATTESTATIONS_PQ_ORBIT
```

## Containers

### New containers

#### `CompactAttestation`

```python
class CompactAttestation(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=5, gaps=(2,))

    aggregation_bits: AggregationBits
    data: AttestationData
    committee_bits: CommitteeBits
    signature_digests: PQSignatureDigests
```

#### `CompactBeaconBlockBody`

```python
class CompactBeaconBlockBody(ProgressiveContainer):
    ACTIVE_FIELDS = active_fields(width=13, gaps=(1, 6))

    randao_reveal: PQSignature
    graffiti: Bytes32
    proposer_slashings: ProposerSlashings
    attester_slashings: AttesterSlashings
    attestations: CompactAttestations
    voluntary_exits: VoluntaryExits
    sync_aggregate: SyncAggregate
    bls_to_execution_changes: BLSToExecutionChanges
    signed_execution_payload_bid: SignedExecutionPayloadBid
    payload_attestations: PayloadAttestations
    parent_execution_requests: ExecutionRequests
```

#### `CompactBeaconBlock`

```python
class CompactBeaconBlock(Container):
    slot: Slot
    proposer_index: ValidatorIndex
    parent_root: Root
    state_root: Root
    body: CompactBeaconBlockBody
```

#### `SignedCompactBeaconBlock`

```python
class SignedCompactBeaconBlock(Container):
    message: CompactBeaconBlock
    signature: PQSignature
```

#### `PrunedAttestation`

```python
class PrunedAttestation(Container):
    aggregation_bits: AggregationBits
    data: AttestationData
    committee_bits: CommitteeBits
    signatures_root: Root
```

## Helpers

### Compact block reconstruction

#### New `compute_pq_signature_digest`

```python
def compute_pq_signature_digest(attestation_data_root: Root, signature: PQSignature) -> Bytes8:
    """
    Compute an 8-byte domain-bound digest identifying a pre-gossiped leanXMSS signature.
    """
    return Bytes8(sha256(attestation_data_root + bytes(signature))[:8])
```

#### New `compress_signed_beacon_block`

```python
def compress_signed_beacon_block(
    signed_block: SignedBeaconBlock,
) -> SignedCompactBeaconBlock:
    """
    Replace 2,200-byte attestation signatures with 8-byte digests for early-slot block gossip.
    """
    block = signed_block.message
    body = block.body
    compact_atts: list[CompactAttestation] = []
    for att in body.attestations:
        data_root = hash_tree_root(att.data)
        digests = [compute_pq_signature_digest(data_root, sig) for sig in att.signatures]
        compact_atts.append(
            CompactAttestation(
                aggregation_bits=att.aggregation_bits,
                data=att.data,
                committee_bits=att.committee_bits,
                signature_digests=PQSignatureDigests(data=digests),
            )
        )

    compact_body = CompactBeaconBlockBody(
        randao_reveal=body.randao_reveal,
        graffiti=body.graffiti,
        proposer_slashings=body.proposer_slashings,
        attester_slashings=body.attester_slashings,
        attestations=CompactAttestations(data=compact_atts),
        voluntary_exits=body.voluntary_exits,
        sync_aggregate=body.sync_aggregate,
        bls_to_execution_changes=body.bls_to_execution_changes,
        signed_execution_payload_bid=body.signed_execution_payload_bid,
        payload_attestations=body.payload_attestations,
        parent_execution_requests=body.parent_execution_requests,
    )
    compact_block = CompactBeaconBlock(
        slot=block.slot,
        proposer_index=block.proposer_index,
        parent_root=block.parent_root,
        state_root=block.state_root,
        body=compact_body,
    )
    return SignedCompactBeaconBlock(message=compact_block, signature=signed_block.signature)
```

#### New `reconstruct_signed_beacon_block`

```python
def reconstruct_signed_beacon_block(
    compact_signed_block: SignedCompactBeaconBlock,
    signature_cache: dict[Bytes8, PQSignature],
) -> SignedBeaconBlock:
    """
    Reconstruct the canonical ``SignedBeaconBlock`` from ``compact_signed_block`` and the node's
    pre-gossiped ``signature_cache``. Raises ``AssertionError`` if any digest is missing.
    """
    cblock = compact_signed_block.message
    cbody = cblock.body
    full_atts: list[Attestation] = []
    for catt in cbody.attestations:
        sigs: list[PQSignature] = []
        data_root = hash_tree_root(catt.data)
        for digest in catt.signature_digests:
            assert digest in signature_cache
            sig = signature_cache[digest]
            assert compute_pq_signature_digest(data_root, sig) == digest
            sigs.append(sig)
        full_atts.append(
            Attestation(
                aggregation_bits=catt.aggregation_bits,
                data=catt.data,
                committee_bits=catt.committee_bits,
                signatures=PQAttestationSignatures(data=sigs),
            )
        )

    full_body = BeaconBlockBody(
        randao_reveal=cbody.randao_reveal,
        graffiti=cbody.graffiti,
        proposer_slashings=cbody.proposer_slashings,
        attester_slashings=cbody.attester_slashings,
        attestations=Attestations(data=full_atts),
        voluntary_exits=cbody.voluntary_exits,
        sync_aggregate=cbody.sync_aggregate,
        bls_to_execution_changes=cbody.bls_to_execution_changes,
        signed_execution_payload_bid=cbody.signed_execution_payload_bid,
        payload_attestations=cbody.payload_attestations,
        parent_execution_requests=cbody.parent_execution_requests,
    )
    full_block = BeaconBlock(
        slot=cblock.slot,
        proposer_index=cblock.proposer_index,
        parent_root=cblock.parent_root,
        state_root=cblock.state_root,
        body=full_body,
    )
    return SignedBeaconBlock(message=full_block, signature=compact_signed_block.signature)
```

### Historical signature witness pruning

#### New `prune_block_attestation_signatures`

```python
def prune_block_attestation_signatures(block: BeaconBlock) -> PrunedAttestations:
    """
    Strip 2,200-byte PQ signature witnesses from finalized historical blocks while preserving
    ``hash_tree_root(att.signatures)`` so the original ``Attestation`` and ``BeaconBlockBody``
    roots remain cryptographically reconstructible.
    """
    pruned: list[PrunedAttestation] = []
    for att in block.body.attestations:
        pruned.append(
            PrunedAttestation(
                aggregation_bits=att.aggregation_bits,
                data=att.data,
                committee_bits=att.committee_bits,
                signatures_root=hash_tree_root(att.signatures),
            )
        )
    return PrunedAttestations(data=pruned)
```
