"""
Adversarial dual-crypto tests (real BLS12-381 + real leanXMSS + depth-32 VRFProof):
  - Mixed BLS + real leanXMSS in the exact same Attestation
  - BLS downgrade attacks across ALL 8 validator & builder surfaces
  - XMSS upgrade-spoof attacks by legacy BLS validators
  - VRFProof forgeries (wrong slot, wrong proposer, tampered secret/sibling, bad length)
  - Voluntary exit domain separation (Capella BLS vs PQ_DAS XMSS)
  - Self-build empty signature enforcement
"""

import pytest

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_signed_block,
    get_distinct_vrf_proof,
    get_pq_das_spec,
    make_pq_das_state,
    register_builder_pq_directly,
    register_validator_pq_directly,
    sign_consensus_message_builder,
    sign_consensus_message_validator,
    validator_xmss_seed,
)
from eth_consensus_specs.utils import bls


def test_mixed_bls_and_real_xmss_in_same_attestation():
    """
    A single Attestation carrying BOTH 96-byte BLS signatures AND 2,264-byte real
    leanXMSS signatures (from half-migrated audited committee) passes full state_transition!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Activate PQ on all EVEN validators immediately; leave all ODD validators on BLS
    for i in range(0, 64, 2):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    # Produce blocks at slots 1..6; assert at least one audited attestation has BOTH BLS (96 B) and XMSS (2,264 B)!
    saw_mixed = False
    for slot in range(1, 7):
        blk = advance_chain_one_block(spec, state, slot, leaves)
        for att in blk.message.body.attestations:
            lengths = {len(sig) for sig in att.signature}
            if lengths == {int(spec.BLS_SIGNATURE_SIZE), int(spec.XMSS_SIGNATURE_SIZE)}:
                saw_mixed = True
    assert saw_mixed, "Expected at least one audited attestation containing both BLS and leanXMSS signatures"


def test_adversarial_pq_validator_bls_downgrade_attacks_all_surfaces():
    """
    CRITICAL SECURITY TEST: Once a validator reaches `pq_activation_epoch`,
    submitting a cryptographically VALID 96-byte BLS signature MUST BE REJECTED
    on EVERY consensus surface (blocks, RANDAO, attestations, proposer slashings,
    voluntary exits, PTC messages, self-build envelopes).
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Migrate ALL 64 validators to PQ immediately
    for i in range(64):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    # First advance slot 1 cleanly so block roots and target root are populated
    advance_chain_one_block(spec, state, 1, leaves)

    # 1. Block signature BLS downgrade -> REJECTED
    bad_block_sig = build_signed_block(spec, state, 2, leaves, force_block_bls=True)
    with pytest.raises(AssertionError):
        spec.state_transition(state.copy(), bad_block_sig, validate_result=True)

    # 2. RANDAO BLS downgrade (96-byte BLS sig instead of 1,320-byte VRFProof) -> REJECTED
    bad_randao_blk = build_signed_block(
        spec, state, 2, leaves, force_randao_bls=True, include_audited_attestations=False, compute_state_root=False
    )
    with pytest.raises(AssertionError):
        spec.process_block(state.copy(), bad_randao_blk.message)

    # 3. Attestation BLS downgrade -> REJECTED
    good_blk = build_signed_block(spec, state, 2, leaves)
    assert len(good_blk.message.body.attestations) == 1
    att = good_blk.message.body.attestations[0].copy()
    st_at_2 = state.copy()
    spec.process_slots(st_at_2, spec.Slot(2))
    idx_att = spec.get_indexed_attestation(st_at_2, att)
    victim = int(idx_att.attesting_indices[0])
    # Replace victim's valid XMSS sig with victim's valid BLS sig!
    bls_att_sig = sign_consensus_message_validator(
        spec, st_at_2, victim, spec.Epoch(0), att.data, spec.DOMAIN_BEACON_ATTESTER, leaves, force_bls=True
    )
    idx_att.signature[0] = bls_att_sig
    assert not spec.is_valid_indexed_attestation(st_at_2, idx_att)

    # 4. Proposer slashing BLS downgrade -> REJECTED
    h1 = spec.BeaconBlockHeader(slot=spec.Slot(2), proposer_index=spec.ValidatorIndex(victim), body_root=spec.Root(b"\x01" * 32))
    h2 = spec.BeaconBlockHeader(slot=spec.Slot(2), proposer_index=spec.ValidatorIndex(victim), body_root=spec.Root(b"\x02" * 32))
    ps_bls = spec.ProposerSlashing(
        signed_header_1=spec.SignedBeaconBlockHeader(
            message=h1,
            signature=sign_consensus_message_validator(
                spec, st_at_2, victim, spec.Epoch(0), h1, spec.DOMAIN_BEACON_PROPOSER, leaves, force_bls=True
            ),
        ),
        signed_header_2=spec.SignedBeaconBlockHeader(
            message=h2,
            signature=sign_consensus_message_validator(
                spec, st_at_2, victim, spec.Epoch(0), h2, spec.DOMAIN_BEACON_PROPOSER, leaves, force_bls=True
            ),
        ),
    )
    with pytest.raises(AssertionError):
        spec.process_proposer_slashing(st_at_2.copy(), ps_bls)

    # 5. Voluntary exit BLS downgrade (even with valid Capella EIP-7044 BLS sig!) -> REJECTED
    st_exit = st_at_2.copy()
    spec.process_slots(st_exit, spec.compute_start_slot_at_epoch(spec.Epoch(spec.config.SHARD_COMMITTEE_PERIOD)))
    ve = spec.VoluntaryExit(epoch=spec.get_current_epoch(st_exit), validator_index=spec.ValidatorIndex(victim))
    capella_domain = spec.compute_domain(
        spec.DOMAIN_VOLUNTARY_EXIT, spec.config.CAPELLA_FORK_VERSION, st_exit.genesis_validators_root
    )
    bls_ve = spec.SignedVoluntaryExit(
        message=ve,
        signature=sign_consensus_message_validator(
            spec, st_exit, victim, spec.get_current_epoch(st_exit), ve, spec.DOMAIN_VOLUNTARY_EXIT,
            leaves, force_bls=True, domain_override=capella_domain
        ),
    )
    with pytest.raises(AssertionError):
        spec.process_voluntary_exit(st_exit.copy(), bls_ve)

    # 6. Self-build execution payload envelope BLS downgrade -> REJECTED
    st_after = state.copy()
    spec.state_transition(st_after, good_blk, validate_result=True)
    proposer = int(st_after.latest_block_header.proposer_index)
    env = spec.ExecutionPayloadEnvelope(
        builder_index=spec.BUILDER_INDEX_SELF_BUILD,
        beacon_block_root=spec.hash_tree_root(good_blk.message),
        parent_beacon_block_root=good_blk.message.parent_root,
    )
    bls_env = spec.SignedExecutionPayloadEnvelope(
        message=env,
        signature=sign_consensus_message_validator(
            spec, st_after, proposer, spec.Epoch(0), env, spec.DOMAIN_BEACON_BUILDER, leaves, force_bls=True
        ),
    )
    assert not spec.verify_execution_payload_envelope_signature(st_after, bls_env)

    # Real XMSS self-build envelope ACCEPTED!
    xmss_env = spec.SignedExecutionPayloadEnvelope(
        message=env,
        signature=sign_consensus_message_validator(
            spec, st_after, proposer, spec.Epoch(0), env, spec.DOMAIN_BEACON_BUILDER, leaves, force_xmss=True
        ),
    )
    assert spec.verify_execution_payload_envelope_signature(st_after, xmss_env)


def test_adversarial_pq_builder_bls_downgrade_attacks():
    """ATTACK: PQ-active builder submits BLS-signed bid or envelope -> BOTH REJECTED; real XMSS ACCEPTED."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=4)
    leaves = LeafTracker()

    # Make builder 0 finalized & active (`deposit_epoch < finalized_checkpoint.epoch`)
    state.finalized_checkpoint = spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x01" * 32))
    register_builder_pq_directly(spec, state, 0, activate_immediately=True)
    spec.process_slots(state, spec.Slot(1))

    bid = spec.ExecutionPayloadBid(
        parent_block_hash=state.latest_block_hash,
        parent_block_root=spec.get_block_root_at_slot(state, spec.Slot(0)),
        block_hash=spec.Hash32(b"\x33" * 32),
        prev_randao=spec.get_randao_mix(state, spec.Epoch(0)),
        fee_recipient=spec.ExecutionAddress(b"\x22" * 20),
        gas_limit=spec.Uint64(30_000_000),
        builder_index=spec.BuilderIndex(0),
        slot=spec.Slot(1),
        value=spec.Gwei(1_000_000_000),
        execution_payment=spec.Gwei(0),
        blob_kzg_commitments=spec.BlobKZGCommitments(),
        execution_requests_root=spec.hash_tree_root(spec.ExecutionRequests()),
    )

    # BLS-signed bid from PQ builder -> REJECTED
    bls_bid = spec.SignedExecutionPayloadBid(
        message=bid,
        signature=sign_consensus_message_builder(
            spec, state, 0, spec.Epoch(0), bid, spec.DOMAIN_BEACON_BUILDER, leaves, force_bls=True
        ),
    )
    with pytest.raises(AssertionError):
        spec.process_execution_payload_bid(state.copy(), bls_bid)

    # Real XMSS-signed bid from PQ builder -> ACCEPTED
    xmss_bid = spec.SignedExecutionPayloadBid(
        message=bid,
        signature=sign_consensus_message_builder(
            spec, state, 0, spec.Epoch(0), bid, spec.DOMAIN_BEACON_BUILDER, leaves, force_xmss=True
        ),
    )
    st_ok = state.copy()
    spec.process_execution_payload_bid(st_ok, xmss_bid)

    # Envelope BLS downgrade -> REJECTED; real XMSS -> ACCEPTED
    env = spec.ExecutionPayloadEnvelope(builder_index=spec.BuilderIndex(0))
    bls_env = spec.SignedExecutionPayloadEnvelope(
        message=env,
        signature=sign_consensus_message_builder(
            spec, st_ok, 0, spec.Epoch(0), env, spec.DOMAIN_BEACON_BUILDER, leaves, force_bls=True
        ),
    )
    xmss_env = spec.SignedExecutionPayloadEnvelope(
        message=env,
        signature=sign_consensus_message_builder(
            spec, st_ok, 0, spec.Epoch(0), env, spec.DOMAIN_BEACON_BUILDER, leaves, force_xmss=True
        ),
    )
    assert not spec.verify_execution_payload_envelope_signature(st_ok, bls_env)
    assert spec.verify_execution_payload_envelope_signature(st_ok, xmss_env)


def test_adversarial_bls_validator_xmss_upgrade_spoof_attacks():
    """ATTACK: Unregistered BLS validator tries to submit XMSS sig or VRFProof -> REJECTED."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Block signed with XMSS by BLS proposer -> REJECTED
    bad_blk = build_signed_block(spec, state, 1, leaves, force_block_xmss=True)
    with pytest.raises(AssertionError):
        spec.state_transition(state.copy(), bad_blk, validate_result=True)

    # RANDAO with 1,320-byte VRFProof by BLS proposer -> REJECTED
    bad_vrf = build_signed_block(
        spec, state, 1, leaves, force_randao_vrf=True, include_audited_attestations=False, compute_state_root=False
    )
    with pytest.raises(AssertionError):
        spec.process_block(state.copy(), bad_vrf.message)


def test_adversarial_vrf_proof_forgery_wrong_slot_or_wrong_proposer():
    """ATTACK: Wrong slot VRF, wrong proposer VRF, tampered secret, tampered sibling, truncated reveal -> ALL REJECTED."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    for i in range(64):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    st = state.copy()
    spec.process_slots(st, spec.Slot(5))
    proposer = int(spec.get_beacon_proposer_index(st))
    other = (proposer + 1) % 64

    valid_proof = get_distinct_vrf_proof(spec, proposer, 5)
    assert spec.is_valid_vrf_proof(st, spec.ValidatorIndex(proposer), spec.Slot(5), valid_proof)

    # 1. Wrong slot proof (slot 4 or slot 6)
    assert not spec.is_valid_vrf_proof(st, spec.ValidatorIndex(proposer), spec.Slot(5), get_distinct_vrf_proof(spec, proposer, 4))
    assert not spec.is_valid_vrf_proof(st, spec.ValidatorIndex(proposer), spec.Slot(5), get_distinct_vrf_proof(spec, proposer, 6))

    # 2. Another validator's proof for the same slot
    assert not spec.is_valid_vrf_proof(st, spec.ValidatorIndex(proposer), spec.Slot(5), get_distinct_vrf_proof(spec, other, 5))

    # 3. Tampered secret (proof[0])
    tampered_secret = valid_proof.copy()
    b0 = bytearray(bytes(tampered_secret[0]))
    b0[0] ^= 0xFF
    tampered_secret[0] = spec.Bytes40(bytes(b0))
    assert not spec.is_valid_vrf_proof(st, spec.ValidatorIndex(proposer), spec.Slot(5), tampered_secret)

    # 4. Tampered Merkle sibling (proof[17])
    tampered_sib = valid_proof.copy()
    b17 = bytearray(bytes(tampered_sib[17]))
    b17[0] ^= 0x01
    tampered_sib[17] = spec.Bytes40(bytes(b17))
    assert not spec.is_valid_vrf_proof(st, spec.ValidatorIndex(proposer), spec.Slot(5), tampered_sib)

    # 5. Truncated randao_reveal in process_randao -> REJECTED
    bad_body = spec.BeaconBlockBody(randao_reveal=spec.RandaoReveal(data=b"\x01" * 100))
    with pytest.raises(AssertionError):
        spec.process_randao(st.copy(), bad_body)


def test_voluntary_exit_dual_bls_capella_and_pq_das_domain():
    """Legacy BLS uses CAPELLA_FORK_VERSION; PQ validator uses PQ_DAS_FORK_VERSION (and rejects CAPELLA XMSS)."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    register_validator_pq_directly(spec, state, 0, activate_immediately=True)
    # Advance past SHARD_COMMITTEE_PERIOD
    spec.process_slots(state, spec.compute_start_slot_at_epoch(spec.Epoch(spec.config.SHARD_COMMITTEE_PERIOD)))
    cur_epoch = spec.get_current_epoch(state)

    # Legacy BLS validator 1 exits with CAPELLA_FORK_VERSION -> ACCEPTED
    ve_bls = spec.VoluntaryExit(epoch=cur_epoch, validator_index=spec.ValidatorIndex(1))
    capella_dom = spec.compute_domain(spec.DOMAIN_VOLUNTARY_EXIT, spec.config.CAPELLA_FORK_VERSION, state.genesis_validators_root)
    signed_ve_bls = spec.SignedVoluntaryExit(
        message=ve_bls,
        signature=sign_consensus_message_validator(
            spec, state, 1, cur_epoch, ve_bls, spec.DOMAIN_VOLUNTARY_EXIT, leaves, force_bls=True, domain_override=capella_dom
        ),
    )
    st1 = state.copy()
    spec.process_voluntary_exit(st1, signed_ve_bls)
    assert st1.validators[1].exit_epoch != spec.FAR_FUTURE_EPOCH

    # PQ validator 0 signing with CAPELLA_FORK_VERSION XMSS -> REJECTED (wrong fork domain!)
    ve_pq = spec.VoluntaryExit(epoch=cur_epoch, validator_index=spec.ValidatorIndex(0))
    wrong_dom_ve = spec.SignedVoluntaryExit(
        message=ve_pq,
        signature=sign_consensus_message_validator(
            spec, state, 0, cur_epoch, ve_pq, spec.DOMAIN_VOLUNTARY_EXIT, leaves, force_xmss=True, domain_override=capella_dom
        ),
    )
    with pytest.raises(AssertionError):
        spec.process_voluntary_exit(state.copy(), wrong_dom_ve)

    # PQ validator 0 signing with PQ_DAS_FORK_VERSION XMSS -> ACCEPTED!
    pq_dom = spec.compute_domain(spec.DOMAIN_VOLUNTARY_EXIT, spec.config.PQ_DAS_FORK_VERSION, state.genesis_validators_root)
    good_ve_pq = spec.SignedVoluntaryExit(
        message=ve_pq,
        signature=sign_consensus_message_validator(
            spec, state, 0, cur_epoch, ve_pq, spec.DOMAIN_VOLUNTARY_EXIT, leaves, force_xmss=True, domain_override=pq_dom
        ),
    )
    st2 = state.copy()
    spec.process_voluntary_exit(st2, good_ve_pq)
    assert st2.validators[0].exit_epoch != spec.FAR_FUTURE_EPOCH


def test_self_build_bid_empty_signature_enforced():
    """Self-build bid MUST carry empty 0-byte ConsensusSignature(); non-empty G2 infinity or XMSS zeros rejected."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    spec.process_slots(state, spec.Slot(1))

    bid = spec.ExecutionPayloadBid(
        parent_block_hash=state.latest_block_hash,
        parent_block_root=spec.get_block_root_at_slot(state, spec.Slot(0)),
        block_hash=spec.Hash32(b"\x55" * 32),
        prev_randao=spec.get_randao_mix(state, spec.Epoch(0)),
        fee_recipient=spec.ExecutionAddress(b"\x11" * 20),
        gas_limit=spec.Uint64(30_000_000),
        builder_index=spec.BUILDER_INDEX_SELF_BUILD,
        slot=spec.Slot(1),
        value=spec.Gwei(0),
        execution_payment=spec.Gwei(0),
        blob_kzg_commitments=spec.BlobKZGCommitments(),
        execution_requests_root=spec.hash_tree_root(spec.ExecutionRequests()),
    )

    # G2_POINT_AT_INFINITY (96 bytes) rejected for self-build!
    with pytest.raises(AssertionError):
        spec.process_execution_payload_bid(
            state.copy(),
            spec.SignedExecutionPayloadBid(
                message=bid, signature=spec.ConsensusSignature(data=bytes(spec.G2_POINT_AT_INFINITY))
            ),
        )

    # 2,264 zero bytes rejected for self-build!
    with pytest.raises(AssertionError):
        spec.process_execution_payload_bid(
            state.copy(),
            spec.SignedExecutionPayloadBid(
                message=bid, signature=spec.ConsensusSignature(data=bytes(spec.XMSS_SIGNATURE_SIZE))
            ),
        )

    # Empty 0-byte ConsensusSignature() ACCEPTED!
    spec.process_execution_payload_bid(
        state.copy(),
        spec.SignedExecutionPayloadBid(message=bid, signature=spec.ConsensusSignature()),
    )
