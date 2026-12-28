"""
Shared helpers for PQ-DAS unit and adversarial tests.

Uses REAL BLS12-381 (`py_arkworks_bls12381`), REAL 160-bit leanXMSS (`py_lean_pq`),
and per-validator distinct depth-32 SHAKE256 VRF trees so every cryptographic
verification path is exercised end-to-end.
"""

from functools import lru_cache
from hashlib import shake_256

from eth_consensus_specs.gloas import mainnet as gloas_mainnet, minimal as gloas_minimal
from eth_consensus_specs.pq_das import mainnet as pq_das_mainnet, minimal as pq_das_minimal
from eth_consensus_specs.test.context import get_copy_of_spec, spec_with_config_overrides
from eth_consensus_specs.test.helpers.genesis import create_genesis_state
from eth_consensus_specs.test.helpers.keys import (
    builder_privkeys,
    builder_pubkeys,
    privkeys,
    pubkeys,
    xmss_builder_pubkeys,
    xmss_privkey_of_builder_privkey,
    xmss_pubkeys,
)
from eth_consensus_specs.utils import bls, xmss


VRF_SUBTREE_DEPTH = 9  # 512 slots per validator, fast (< 1 ms) and distinct per validator
VRF_TREE_DEPTH = 32


def get_pq_das_spec(fork_epoch: int = 0, preset: str = "minimal", extra_overrides=None):
    base = pq_das_minimal if preset == "minimal" else pq_das_mainnet
    overrides = {
        "ALTAIR_FORK_EPOCH": 0,
        "BELLATRIX_FORK_EPOCH": 0,
        "CAPELLA_FORK_EPOCH": 0,
        "DENEB_FORK_EPOCH": 0,
        "ELECTRA_FORK_EPOCH": 0,
        "FULU_FORK_EPOCH": 0,
        "GLOAS_FORK_EPOCH": 0,
        "PQ_DAS_FORK_EPOCH": fork_epoch,
    }
    if extra_overrides:
        overrides.update(extra_overrides)
    spec, _ = spec_with_config_overrides(get_copy_of_spec(base), overrides)
    return spec


def get_gloas_spec(preset: str = "minimal", extra_overrides=None):
    base = gloas_minimal if preset == "minimal" else gloas_mainnet
    overrides = {
        "ALTAIR_FORK_EPOCH": 0,
        "BELLATRIX_FORK_EPOCH": 0,
        "CAPELLA_FORK_EPOCH": 0,
        "DENEB_FORK_EPOCH": 0,
        "ELECTRA_FORK_EPOCH": 0,
        "FULU_FORK_EPOCH": 0,
        "GLOAS_FORK_EPOCH": 0,
    }
    if extra_overrides:
        overrides.update(extra_overrides)
    spec, _ = spec_with_config_overrides(get_copy_of_spec(base), overrides)
    return spec


def validator_xmss_seed(validator_index: int) -> bytes:
    return privkeys[int(validator_index)].to_bytes(32, "big")


def validator_xmss_pubkey(validator_index: int) -> bytes:
    return xmss_pubkeys[int(validator_index)]


def builder_xmss_seed(builder_index: int) -> bytes:
    b_priv = builder_privkeys[int(builder_index)]
    return xmss_privkey_of_builder_privkey[b_priv].to_bytes(32, "big")


def builder_xmss_pubkey(builder_index: int) -> bytes:
    return xmss_builder_pubkeys[int(builder_index)]


def _vrf_hash(data: bytes) -> bytes:
    return shake_256(data).digest(40)


def _vrf_secret_for(validator_index: int, slot: int) -> bytes:
    return _vrf_hash(
        b"PQ_DAS_TEST_VRF_SECRET"
        + int(validator_index).to_bytes(8, "little")
        + int(slot).to_bytes(8, "little")
    )


@lru_cache(maxsize=256)
def _vrf_tree_for(validator_index: int):
    leaves = [
        _vrf_hash(
            b"VRF_LEAF"
            + _vrf_secret_for(validator_index, slot)
            + slot.to_bytes(8, "little")
        )
        for slot in range(2**VRF_SUBTREE_DEPTH)
    ]
    levels = [leaves]
    while len(levels[-1]) > 1:
        lvl = levels[-1]
        levels.append([_vrf_hash(lvl[i] + lvl[i + 1]) for i in range(0, len(lvl), 2)])
    upper = tuple(
        _vrf_hash(
            b"PQ_DAS_TEST_VRF_UPPER"
            + int(validator_index).to_bytes(8, "little")
            + height.to_bytes(8, "little")
        )
        for height in range(VRF_SUBTREE_DEPTH, VRF_TREE_DEPTH)
    )
    node = levels[-1][0]
    for sibling in upper:
        node = _vrf_hash(node + sibling)
    return levels, upper, node


def get_distinct_vrf_root(validator_index: int) -> bytes:
    return _vrf_tree_for(int(validator_index))[2]


def get_distinct_vrf_proof(spec, validator_index: int, slot: int):
    assert slot < 2**VRF_SUBTREE_DEPTH
    levels, upper, _ = _vrf_tree_for(int(validator_index))
    branch = [levels[h][(int(slot) >> h) ^ 1] for h in range(VRF_SUBTREE_DEPTH)]
    nodes = [_vrf_secret_for(int(validator_index), int(slot)), *branch, *upper]
    return spec.VRFProof(data=[spec.Bytes40(n) for n in nodes])


class LeafTracker:
    """Tracks distinct XMSS leaf indices per validator and builder across a test."""

    def __init__(self):
        self._val: dict[int, int] = {}
        self._bld: dict[int, int] = {}

    def next_validator_leaf(self, spec, validator_index: int):
        idx = int(validator_index)
        leaf = self._val.get(idx, 0)
        self._val[idx] = leaf + 1
        return spec.Uint64(leaf)

    def next_builder_leaf(self, spec, builder_index: int):
        idx = int(builder_index)
        leaf = self._bld.get(idx, 0)
        self._bld[idx] = leaf + 1
        return spec.Uint64(leaf)


def make_pq_das_state(
    spec,
    num_validators: int = 64,
    builder_count: int = 4,
    balance: int | None = None,
    execution_creds: bool = True,
):
    """Create a genesis pq_das state with optional 0x01 execution credentials."""
    if balance is None:
        balance = int(spec.MAX_EFFECTIVE_BALANCE)
    state = create_genesis_state(
        spec,
        validator_balances=[balance] * num_validators,
        activation_threshold=int(spec.MIN_ACTIVATION_BALANCE),
        builder_count=builder_count,
    )
    if execution_creds:
        for i, v in enumerate(state.validators):
            addr = spec.sha256(b"val_exec_" + i.to_bytes(4, "little"))[12:]
            v.withdrawal_credentials = spec.Bytes32(
                spec.ETH1_ADDRESS_WITHDRAWAL_PREFIX + b"\x00" * 11 + addr
            )
        state.genesis_validators_root = spec.hash_tree_root(state.validators)
    return state


def validator_exec_address(spec, state, validator_index: int):
    return spec.ExecutionAddress(state.validators[validator_index].withdrawal_credentials[12:])


def register_validator_pq_directly(spec, state, validator_index: int, activate_immediately: bool = False):
    """Register validator via process_validator_pq_registration_request (EIP-8483 path)."""
    v = state.validators[validator_index]
    req = spec.ValidatorPQRegistrationRequest(
        source_address=validator_exec_address(spec, state, validator_index),
        validator_pubkey=v.pubkey,
        pq_data=spec.Bytes80(
            validator_xmss_pubkey(validator_index) + get_distinct_vrf_root(validator_index)
        ),
    )
    spec.process_validator_pq_registration_request(state, req)
    if activate_immediately:
        v.pq_activation_epoch = spec.get_current_epoch(state)
    return req


def register_builder_pq_directly(spec, state, builder_index: int, activate_immediately: bool = False):
    b = state.builders[builder_index]
    req = spec.BuilderPQRegistrationRequest(
        source_address=b.execution_address,
        builder_pubkey=b.pubkey,
        pq_data=spec.Bytes40(builder_xmss_pubkey(builder_index)),
    )
    spec.process_builder_pq_registration_request(state, req)
    if activate_immediately:
        b.pq_activation_epoch = spec.get_current_epoch(state)
    return req


def sign_consensus_message_validator(
    spec,
    state,
    validator_index: int,
    epoch,
    ssz_object,
    domain_type,
    leaves: LeafTracker,
    *,
    force_bls: bool = False,
    force_xmss: bool = False,
    domain_override=None,
):
    domain = domain_override if domain_override is not None else spec.get_domain(state, domain_type, epoch)
    use_pq = spec.is_pq_validator(state.validators[validator_index], epoch)
    if force_bls:
        use_pq = False
    if force_xmss:
        use_pq = True
    if use_pq:
        leaf = leaves.next_validator_leaf(spec, validator_index)
        sig = spec.xmss_sign(
            spec.Bytes32(validator_xmss_seed(validator_index)),
            leaf,
            spec.compute_xmss_signing_root(ssz_object, domain),
        )
        return spec.ConsensusSignature(data=bytes(sig))
    sig = bls.Sign(privkeys[int(validator_index)], spec.compute_signing_root(ssz_object, domain))
    return spec.ConsensusSignature(data=bytes(sig))


def sign_consensus_message_builder(
    spec,
    state,
    builder_index: int,
    epoch,
    ssz_object,
    domain_type,
    leaves: LeafTracker,
    *,
    force_bls: bool = False,
    force_xmss: bool = False,
    domain_override=None,
):
    domain = domain_override if domain_override is not None else spec.get_domain(state, domain_type, epoch)
    use_pq = spec.is_pq_builder(state.builders[builder_index], epoch)
    if force_bls:
        use_pq = False
    if force_xmss:
        use_pq = True
    if use_pq:
        leaf = leaves.next_builder_leaf(spec, builder_index)
        sig = spec.xmss_sign(
            spec.Bytes32(builder_xmss_seed(builder_index)),
            leaf,
            spec.compute_xmss_signing_root(ssz_object, domain),
        )
        return spec.ConsensusSignature(data=bytes(sig))
    sig = bls.Sign(builder_privkeys[int(builder_index)], spec.compute_signing_root(ssz_object, domain))
    return spec.ConsensusSignature(data=bytes(sig))


def build_randao_reveal(spec, state_at_slot, proposer_index: int, *, force_bls: bool = False, force_vrf: bool = False):
    epoch = spec.get_current_epoch(state_at_slot)
    use_pq = spec.is_pq_validator(state_at_slot.validators[proposer_index], epoch)
    if force_bls:
        use_pq = False
    if force_vrf:
        use_pq = True
    if use_pq:
        proof = get_distinct_vrf_proof(spec, proposer_index, int(state_at_slot.slot))
        return spec.RandaoReveal(data=spec.ssz_serialize(proof))
    domain = spec.get_domain(state_at_slot, spec.DOMAIN_RANDAO, epoch)
    sig = bls.Sign(privkeys[int(proposer_index)], spec.compute_signing_root(epoch, domain))
    return spec.RandaoReveal(data=bytes(sig))


def compute_expected_audit_seed(spec, state_at_slot, randao_reveal, proposer_index: int):
    epoch = spec.get_current_epoch(state_at_slot)
    if spec.is_pq_validator(state_at_slot.validators[proposer_index], epoch):
        proof = spec.ssz_deserialize(spec.VRFProof, bytes(randao_reveal))
        return spec.sha256(spec.DOMAIN_PQ_DAS_AUDIT + proof[0])
    return spec.sha256(
        spec.DOMAIN_PQ_DAS_AUDIT + bytes(randao_reveal) + spec.uint_to_bytes(state_at_slot.slot)
    )


def build_valid_attestation_data_for_slot(
    spec,
    state_at_block_slot,
    audited_slot: int,
    parent_slot: int,
    *,
    payload_present_override: int | None = None,
):
    """Build valid canonical AttestationData for `audited_slot` from `state_at_block_slot`."""
    att_slot = spec.Slot(audited_slot)
    att_epoch = spec.compute_epoch_at_slot(att_slot)
    if att_epoch >= state_at_block_slot.current_round_start_epoch:
        target_epoch = state_at_block_slot.current_round_start_epoch
        target_root = state_at_block_slot.current_round_target_root
        source = state_at_block_slot.current_justified_checkpoint
    else:
        target_epoch = state_at_block_slot.previous_round_start_epoch
        target_root = state_at_block_slot.previous_round_target_root
        source = state_at_block_slot.previous_justified_checkpoint

    beacon_block_root = spec.get_block_root_at_slot(state_at_block_slot, att_slot)
    data_probe = spec.AttestationData(
        slot=att_slot,
        index=spec.CommitteeIndex(0),
        beacon_block_root=beacon_block_root,
        source=source,
        target=spec.Checkpoint(epoch=target_epoch, root=target_root),
    )
    if payload_present_override is not None:
        index_val = payload_present_override
    elif spec.is_attestation_same_slot(state_at_block_slot, data_probe):
        index_val = 0
    else:
        index_val = int(
            state_at_block_slot.execution_payload_availability[
                parent_slot % spec.SLOTS_PER_HISTORICAL_ROOT
            ]
        )
    data_probe.index = spec.CommitteeIndex(index_val)
    return data_probe


def build_audited_attestations_for_block(
    spec,
    state_at_slot,
    parent_slot: int,
    audit_seed,
    leaves: LeafTracker,
    *,
    offline_validators: set[int] | None = None,
    slots_filter: set[int] | None = None,
    payload_present_override: int | None = None,
):
    """Build valid audited-committee Attestations for every slot in this block's audited range."""
    offline = offline_validators or set()
    attestations = []
    for audited_slot in spec.get_block_audited_slot_range(state_at_slot, spec.Slot(parent_slot)):
        if slots_filter is not None and int(audited_slot) not in slots_filter:
            continue
        att_epoch = spec.compute_epoch_at_slot(audited_slot)
        c_count = spec.get_committee_count_per_slot(state_at_slot, att_epoch)
        c_index = spec.compute_audited_committee_index(audit_seed, audited_slot, c_count)
        committee = list(spec.get_beacon_committee(state_at_slot, audited_slot, c_index))
        data = build_valid_attestation_data_for_slot(
            spec,
            state_at_slot,
            int(audited_slot),
            parent_slot,
            payload_present_override=payload_present_override,
        )
        present = [v for v in committee if int(v) not in offline and not state_at_slot.validators[v].slashed]
        if not present:
            continue
        present_set = set(present)
        agg_bits = [v in present_set for v in committee]
        sorted_present = sorted(present)
        sigs = [
            sign_consensus_message_validator(
                spec,
                state_at_slot,
                int(v),
                att_epoch,
                data,
                spec.DOMAIN_BEACON_ATTESTER,
                leaves,
            )
            for v in sorted_present
        ]
        cbits = [i == int(c_index) for i in range(spec.MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        attestations.append(
            spec.Attestation(
                aggregation_bits=spec.AggregationBits(data=agg_bits),
                data=data,
                signature=spec.ConsensusSignatures(data=sigs),
                committee_bits=spec.CommitteeBits(data=cbits),
            )
        )
    return attestations


def build_signed_block(
    spec,
    pre_state,
    slot: int,
    leaves: LeafTracker,
    *,
    include_audited_attestations: bool = True,
    offline_validators: set[int] | None = None,
    custom_attestations=None,
    attester_slashings=None,
    proposer_slashings=None,
    voluntary_exits=None,
    bls_to_execution_changes=None,
    parent_full: bool = False,
    parent_execution_requests=None,
    builder_index: int | None = None,
    bid_value: int = 0,
    bid_execution_requests_root=None,
    force_block_bls: bool = False,
    force_block_xmss: bool = False,
    force_randao_bls: bool = False,
    force_randao_vrf: bool = False,
    randao_override=None,
    compute_state_root: bool = True,
):
    """
    Build a complete signed pq_das block at `slot` on top of `pre_state`
    (does NOT mutate `pre_state`).
    """
    state = pre_state.copy()
    if int(state.slot) < slot:
        spec.process_slots(state, spec.Slot(slot))

    parent_slot = int(state.latest_block_header.slot)
    proposer_index = int(spec.get_beacon_proposer_index(state))
    epoch = spec.get_current_epoch(state)

    parent_root = spec.hash_tree_root(state.latest_block_header)
    if parent_full:
        parent_block_hash = state.latest_execution_payload_bid.block_hash
        reqs = (
            parent_execution_requests
            if parent_execution_requests is not None
            else spec.ExecutionRequests()
        )
    else:
        parent_block_hash = state.latest_block_hash
        if parent_block_hash == state.latest_execution_payload_bid.block_hash:
            # Ensure empty parent differs from parent bid hash if they collided
            parent_block_hash = spec.Hash32(spec.sha256(b"empty_parent" + bytes(parent_block_hash)))
        reqs = (
            parent_execution_requests
            if parent_execution_requests is not None
            else spec.ExecutionRequests()
        )

    # Preview post-parent-payload state so `latest_block_hash` and `randao_mix` match bid rules
    preview_state = state.copy()
    if parent_full:
        spec.apply_parent_execution_payload(preview_state, reqs)
        bid_parent_hash = preview_state.latest_block_hash
    else:
        bid_parent_hash = state.latest_block_hash

    new_block_hash = spec.Hash32(
        spec.sha256(b"pq_das_el_block" + slot.to_bytes(8, "little") + bytes(bid_parent_hash))
    )
    if new_block_hash == bid_parent_hash:
        new_block_hash = spec.Hash32(spec.sha256(b"alt" + bytes(new_block_hash)))

    req_root = (
        bid_execution_requests_root
        if bid_execution_requests_root is not None
        else spec.hash_tree_root(spec.ExecutionRequests())
    )

    if builder_index is None:
        bid = spec.ExecutionPayloadBid(
            parent_block_hash=bid_parent_hash,
            parent_block_root=parent_root,
            block_hash=new_block_hash,
            prev_randao=spec.get_randao_mix(preview_state, epoch),
            fee_recipient=spec.ExecutionAddress(b"\x11" * 20),
            gas_limit=spec.Uint64(30_000_000),
            builder_index=spec.BUILDER_INDEX_SELF_BUILD,
            slot=spec.Slot(slot),
            value=spec.Gwei(0),
            execution_payment=spec.Gwei(0),
            blob_kzg_commitments=spec.BlobKZGCommitments(),
            execution_requests_root=req_root,
        )
        signed_bid = spec.SignedExecutionPayloadBid(
            message=bid, signature=spec.ConsensusSignature()
        )
    else:
        bid = spec.ExecutionPayloadBid(
            parent_block_hash=bid_parent_hash,
            parent_block_root=parent_root,
            block_hash=new_block_hash,
            prev_randao=spec.get_randao_mix(preview_state, epoch),
            fee_recipient=spec.ExecutionAddress(b"\x22" * 20),
            gas_limit=spec.Uint64(30_000_000),
            builder_index=spec.BuilderIndex(builder_index),
            slot=spec.Slot(slot),
            value=spec.Gwei(bid_value),
            execution_payment=spec.Gwei(0),
            blob_kzg_commitments=spec.BlobKZGCommitments(),
            execution_requests_root=req_root,
        )
        bid_sig = sign_consensus_message_builder(
            spec,
            preview_state,
            builder_index,
            epoch,
            bid,
            spec.DOMAIN_BEACON_BUILDER,
            leaves,
        )
        signed_bid = spec.SignedExecutionPayloadBid(message=bid, signature=bid_sig)

    randao_reveal = (
        randao_override
        if randao_override is not None
        else build_randao_reveal(
            spec,
            preview_state,
            proposer_index,
            force_bls=force_randao_bls,
            force_vrf=force_randao_vrf,
        )
    )

    if custom_attestations is not None:
        attestations = custom_attestations
    elif include_audited_attestations and randao_override is None and not force_randao_bls and not force_randao_vrf:
        audit_seed = compute_expected_audit_seed(spec, preview_state, randao_reveal, proposer_index)
        attestations = build_audited_attestations_for_block(
            spec,
            preview_state,
            parent_slot,
            audit_seed,
            leaves,
            offline_validators=offline_validators,
        )
    else:
        attestations = []

    body = spec.BeaconBlockBody(
        randao_reveal=randao_reveal,
        eth1_data=state.eth1_data,
        graffiti=spec.Bytes32(),
        proposer_slashings=spec.ProposerSlashings(data=proposer_slashings or []),
        attester_slashings=spec.AttesterSlashings(data=attester_slashings or []),
        attestations=spec.Attestations(data=attestations),
        deposits=spec.Deposits(),
        voluntary_exits=spec.VoluntaryExits(data=voluntary_exits or []),
        bls_to_execution_changes=spec.BLSToExecutionChanges(data=bls_to_execution_changes or []),
        signed_execution_payload_bid=signed_bid,
        parent_execution_requests=reqs,
    )

    block = spec.BeaconBlock(
        slot=spec.Slot(slot),
        proposer_index=spec.ValidatorIndex(proposer_index),
        parent_root=parent_root,
        state_root=spec.Root(),
        body=body,
    )

    if compute_state_root:
        if int(pre_state.slot) < slot:
            block.state_root = spec.compute_new_state_root(pre_state, block)
        else:
            temp = state.copy()
            spec.process_block(temp, block)
            block.state_root = spec.hash_tree_root(temp)

    block_sig = sign_consensus_message_validator(
        spec,
        preview_state,
        proposer_index,
        epoch,
        block,
        spec.DOMAIN_BEACON_PROPOSER,
        leaves,
        force_bls=force_block_bls,
        force_xmss=force_block_xmss,
    )
    return spec.SignedBeaconBlock(message=block, signature=block_sig)


def advance_chain_one_block(spec, state, slot: int, leaves: LeafTracker, **kwargs):
    """Build and apply a valid block at `slot`, mutating `state` in place and returning the block."""
    signed_block = build_signed_block(spec, state, slot, leaves, **kwargs)
    if int(state.slot) < slot:
        spec.state_transition(state, signed_block, validate_result=True)
    else:
        assert spec.verify_block_signature(state, signed_block)
        spec.process_block(state, signed_block.message)
        assert signed_block.message.state_root == spec.hash_tree_root(state)
    return signed_block


def run_epochs(
    spec,
    state,
    num_epochs: int,
    leaves: LeafTracker,
    *,
    offline_validators: set[int] | None = None,
    include_audited_attestations: bool = True,
):
    """Advance `state` by `num_epochs` full epochs of consecutive blocks."""
    start_slot = int(state.slot) + 1
    end_slot = start_slot + num_epochs * int(spec.SLOTS_PER_EPOCH)
    blocks = []
    for s in range(start_slot, end_slot):
        blocks.append(
            advance_chain_one_block(
                spec,
                state,
                s,
                leaves,
                include_audited_attestations=include_audited_attestations,
                offline_validators=offline_validators,
            )
        )
    return blocks
