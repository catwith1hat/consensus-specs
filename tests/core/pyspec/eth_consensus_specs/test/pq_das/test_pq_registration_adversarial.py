"""
Live EIP-8483 EL PQ key registration, activation boundary, and deposit tests (unit + adversarial).
"""

import pytest

from eth_consensus_specs.test.helpers.keys import builder_privkeys, builder_pubkeys, privkeys, pubkeys
from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_signed_block,
    builder_xmss_pubkey,
    get_distinct_vrf_root,
    get_pq_das_spec,
    make_pq_das_state,
    sign_consensus_message_builder,
    sign_consensus_message_validator,
    validator_exec_address,
    validator_xmss_pubkey,
)
from eth_consensus_specs.utils import bls


def test_validator_pq_registration_exact_activation_boundary():
    """
    Register validator via full parent execution payload at epoch 0:
      - Epoch 0: still BLS (is_pq_validator False; XMSS sig rejected)
      - Epoch 1: still BLS (is_pq_validator False; XMSS sig rejected)
      - Epoch 2 (== epoch + PQ_ACTIVATION_DELAY_EPOCHS): PQ ACTIVE (BLS rejected, XMSS accepted!)
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    v_idx = 0
    val_req = spec.ValidatorPQRegistrationRequest(
        source_address=validator_exec_address(spec, state, v_idx),
        validator_pubkey=state.validators[v_idx].pubkey,
        pq_data=spec.Bytes80(validator_xmss_pubkey(v_idx) + get_distinct_vrf_root(v_idx)),
    )
    reqs = spec.ExecutionRequests(
        validator_pq_registrations=spec.ValidatorPQRegistrationRequests(data=[val_req])
    )
    reqs_root = spec.hash_tree_root(reqs)

    # Slot 1 commits to `reqs_root` in its bid; Slot 2 delivers the FULL parent payload
    advance_chain_one_block(spec, state, 1, leaves, bid_execution_requests_root=reqs_root)
    advance_chain_one_block(
        spec, state, 2, leaves, parent_full=True, parent_execution_requests=reqs
    )

    v = state.validators[v_idx]
    assert v.pq_pubkey == spec.XMSSPubkey(validator_xmss_pubkey(v_idx))
    assert v.vrf_root == spec.VRFRoot(get_distinct_vrf_root(v_idx))
    assert v.pq_activation_epoch == spec.Epoch(0 + spec.config.PQ_ACTIVATION_DELAY_EPOCHS) == 2

    dummy_obj = spec.AttestationData(slot=spec.Slot(2))
    # Epoch 0 & Epoch 1: MUST accept BLS, MUST reject XMSS
    for ep in (0, 1):
        assert not spec.is_pq_validator(v, spec.Epoch(ep))
        bls_sig = sign_consensus_message_validator(
            spec, state, v_idx, spec.Epoch(ep), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, leaves, force_bls=True
        )
        xmss_sig = sign_consensus_message_validator(
            spec, state, v_idx, spec.Epoch(ep), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, leaves, force_xmss=True
        )
        assert spec.verify_validator_signature(state, v_idx, spec.Epoch(ep), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, bls_sig)
        assert not spec.verify_validator_signature(state, v_idx, spec.Epoch(ep), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, xmss_sig)

    # Epoch 2: MUST reject BLS (downgrade blocked!), MUST accept real leanXMSS!
    assert spec.is_pq_validator(v, spec.Epoch(2))
    bls_sig_2 = sign_consensus_message_validator(
        spec, state, v_idx, spec.Epoch(2), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, leaves, force_bls=True
    )
    xmss_sig_2 = sign_consensus_message_validator(
        spec, state, v_idx, spec.Epoch(2), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, leaves, force_xmss=True
    )
    assert not spec.verify_validator_signature(state, v_idx, spec.Epoch(2), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, bls_sig_2)
    assert spec.verify_validator_signature(state, v_idx, spec.Epoch(2), dummy_obj, spec.DOMAIN_BEACON_ATTESTER, xmss_sig_2)


def test_builder_pq_registration_exact_activation_boundary():
    """Builder registers via 0x06 request at epoch 0 -> BLS at epoch 0..1, real leanXMSS at epoch 2."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=4)
    leaves = LeafTracker()

    b_idx = 0
    b = state.builders[b_idx]
    bld_req = spec.BuilderPQRegistrationRequest(
        source_address=b.execution_address,
        builder_pubkey=b.pubkey,
        pq_data=spec.Bytes40(builder_xmss_pubkey(b_idx)),
    )
    reqs = spec.ExecutionRequests(
        builder_pq_registrations=spec.BuilderPQRegistrationRequests(data=[bld_req])
    )
    advance_chain_one_block(spec, state, 1, leaves, bid_execution_requests_root=spec.hash_tree_root(reqs))
    advance_chain_one_block(spec, state, 2, leaves, parent_full=True, parent_execution_requests=reqs)

    assert state.builders[b_idx].pq_pubkey == spec.XMSSPubkey(builder_xmss_pubkey(b_idx))
    assert state.builders[b_idx].pq_activation_epoch == 2

    dummy_bid = spec.ExecutionPayloadBid(builder_index=spec.BuilderIndex(b_idx), slot=spec.Slot(16))
    for ep, expect_pq in [(0, False), (1, False), (2, True), (3, True)]:
        assert spec.is_pq_builder(state.builders[b_idx], spec.Epoch(ep)) == expect_pq
        bls_sig = sign_consensus_message_builder(
            spec, state, b_idx, spec.Epoch(ep), dummy_bid, spec.DOMAIN_BEACON_BUILDER, leaves, force_bls=True
        )
        xmss_sig = sign_consensus_message_builder(
            spec, state, b_idx, spec.Epoch(ep), dummy_bid, spec.DOMAIN_BEACON_BUILDER, leaves, force_xmss=True
        )
        assert spec.verify_builder_signature(
            state, b_idx, spec.Epoch(ep), dummy_bid, spec.DOMAIN_BEACON_BUILDER, bls_sig
        ) == (not expect_pq)
        assert spec.verify_builder_signature(
            state, b_idx, spec.Epoch(ep), dummy_bid, spec.DOMAIN_BEACON_BUILDER, xmss_sig
        ) == expect_pq


def test_adversarial_duplicate_xmss_pubkey_frontrunning():
    """ATTACK: Validator 1 tries to register the same XMSSPubkey already owned by Validator 0 (and same for builders)."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=4)

    # Validator 0 registers legitimately
    req0 = spec.ValidatorPQRegistrationRequest(
        source_address=validator_exec_address(spec, state, 0),
        validator_pubkey=state.validators[0].pubkey,
        pq_data=spec.Bytes80(validator_xmss_pubkey(0) + get_distinct_vrf_root(0)),
    )
    spec.process_validator_pq_registration_request(state, req0)
    assert state.validators[0].pq_activation_epoch == 2

    # Validator 1 tries to reuse Validator 0's xmss_pubkey with its own withdrawal address & vrf_root
    req1_dup = spec.ValidatorPQRegistrationRequest(
        source_address=validator_exec_address(spec, state, 1),
        validator_pubkey=state.validators[1].pubkey,
        pq_data=spec.Bytes80(validator_xmss_pubkey(0) + get_distinct_vrf_root(1)),
    )
    spec.process_validator_pq_registration_request(state, req1_dup)
    assert state.validators[1].pq_activation_epoch == spec.FAR_FUTURE_EPOCH
    assert state.validators[1].pq_pubkey == spec.XMSSPubkey()

    # Builder duplicate check
    b_req0 = spec.BuilderPQRegistrationRequest(
        source_address=state.builders[0].execution_address,
        builder_pubkey=state.builders[0].pubkey,
        pq_data=spec.Bytes40(builder_xmss_pubkey(0)),
    )
    spec.process_builder_pq_registration_request(state, b_req0)
    assert state.builders[0].pq_activation_epoch == 2

    b_req1_dup = spec.BuilderPQRegistrationRequest(
        source_address=state.builders[1].execution_address,
        builder_pubkey=state.builders[1].pubkey,
        pq_data=spec.Bytes40(builder_xmss_pubkey(0)),
    )
    spec.process_builder_pq_registration_request(state, b_req1_dup)
    assert state.builders[1].pq_activation_epoch == spec.FAR_FUTURE_EPOCH
    assert state.builders[1].pq_pubkey == spec.XMSSPubkey()


def test_adversarial_wrong_address_exiting_zero_key_and_reregistration():
    """ATTACKS: wrong withdrawal addr, exiting validator/builder, all-zero keys, key overwrite."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=4)

    # 1. Wrong source_address
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=validator_exec_address(spec, state, 5),  # Wrong!
            validator_pubkey=state.validators[0].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(0) + get_distinct_vrf_root(0)),
        ),
    )
    assert state.validators[0].pq_activation_epoch == spec.FAR_FUTURE_EPOCH

    # 2. Zero xmss_pubkey or zero vrf_root
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=validator_exec_address(spec, state, 0),
            validator_pubkey=state.validators[0].pubkey,
            pq_data=spec.Bytes80(bytes(40) + get_distinct_vrf_root(0)),
        ),
    )
    assert state.validators[0].pq_activation_epoch == spec.FAR_FUTURE_EPOCH

    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=validator_exec_address(spec, state, 0),
            validator_pubkey=state.validators[0].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(0) + bytes(40)),
        ),
    )
    assert state.validators[0].pq_activation_epoch == spec.FAR_FUTURE_EPOCH

    # 3. Exiting validator blocked
    state.validators[1].exit_epoch = spec.Epoch(10)
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=validator_exec_address(spec, state, 1),
            validator_pubkey=state.validators[1].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(1) + get_distinct_vrf_root(1)),
        ),
    )
    assert state.validators[1].pq_activation_epoch == spec.FAR_FUTURE_EPOCH

    # 4. Exiting builder blocked
    state.builders[1].withdrawable_epoch = spec.Epoch(10)
    spec.process_builder_pq_registration_request(
        state,
        spec.BuilderPQRegistrationRequest(
            source_address=state.builders[1].execution_address,
            builder_pubkey=state.builders[1].pubkey,
            pq_data=spec.Bytes40(builder_xmss_pubkey(1)),
        ),
    )
    assert state.builders[1].pq_activation_epoch == spec.FAR_FUTURE_EPOCH

    # 5. One-time immutable lock: valid registration cannot be overwritten later!
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=validator_exec_address(spec, state, 0),
            validator_pubkey=state.validators[0].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(0) + get_distinct_vrf_root(0)),
        ),
    )
    assert state.validators[0].pq_activation_epoch == 2
    spec.process_slots(state, spec.Slot(16))  # epoch 2
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=validator_exec_address(spec, state, 0),
            validator_pubkey=state.validators[0].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(10) + get_distinct_vrf_root(10)),
        ),
    )
    assert state.validators[0].pq_pubkey == spec.XMSSPubkey(validator_xmss_pubkey(0))
    assert state.validators[0].pq_activation_epoch == 2  # NOT pushed out to epoch 4!


def test_0x00_validator_converts_via_blstoexec_then_registers_pq():
    """Zero forced exits / zero locked 0x00: a 0x00 validator converts via bls_to_execution_change, then registers PQ."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, execution_creds=False)
    leaves = LeafTracker()

    v_idx = 0
    # Verify validator 0 starts with 0x00 BLS withdrawal credential (from genesis)
    assert state.validators[v_idx].withdrawal_credentials[:1] == spec.BLS_WITHDRAWAL_PREFIX
    target_addr = spec.ExecutionAddress(b"\x99" * 20)

    # Cannot register PQ while still 0x00
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=target_addr,
            validator_pubkey=state.validators[v_idx].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(v_idx) + get_distinct_vrf_root(v_idx)),
        ),
    )
    assert state.validators[v_idx].pq_activation_epoch == spec.FAR_FUTURE_EPOCH

    # Submit live SignedBLSToExecutionChange (in block!) to convert 0x00 -> 0x01
    withdrawal_privkey_idx = ((32 * 256) - 1 - v_idx) % len(pubkeys)
    change = spec.BLSToExecutionChange(
        validator_index=spec.ValidatorIndex(v_idx),
        from_bls_pubkey=pubkeys[withdrawal_privkey_idx],
        to_execution_address=target_addr,
    )
    domain = spec.compute_domain(
        spec.DOMAIN_BLS_TO_EXECUTION_CHANGE,
        spec.config.GENESIS_FORK_VERSION,
        state.genesis_validators_root,
    )
    sig = bls.Sign(privkeys[withdrawal_privkey_idx], spec.compute_signing_root(change, domain))
    signed_change = spec.SignedBLSToExecutionChange(message=change, signature=sig)

    advance_chain_one_block(
        spec, state, 1, leaves, bls_to_execution_changes=[signed_change]
    )
    assert state.validators[v_idx].withdrawal_credentials[:1] == spec.ETH1_ADDRESS_WITHDRAWAL_PREFIX
    assert state.validators[v_idx].withdrawal_credentials[12:] == target_addr

    # Now PQ registration succeeds cleanly!
    spec.process_validator_pq_registration_request(
        state,
        spec.ValidatorPQRegistrationRequest(
            source_address=target_addr,
            validator_pubkey=state.validators[v_idx].pubkey,
            pq_data=spec.Bytes80(validator_xmss_pubkey(v_idx) + get_distinct_vrf_root(v_idx)),
        ),
    )
    assert state.validators[v_idx].pq_activation_epoch == 2


def test_direct_pq_native_deposits_and_eip8365_0x00_rejection():
    """
    Test EIP-8365 (0x00 new deposits ignored), direct PQ-native validator & builder
    deposits (XMSS_DEPOSIT_PREFIX), and RoundTargetVotes bitlist length invariant!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=2)

    initial_val_count = len(state.validators)
    assert len(state.current_round_target_votes) == initial_val_count
    assert len(state.previous_round_target_votes) == initial_val_count

    # 1. EIP-8365: new 0x00 BLS-credential deposit MUST be silently dropped
    new_bls_priv = privkeys[200]
    new_bls_pub = pubkeys[200]
    bls_creds = spec.Bytes32(spec.BLS_WITHDRAWAL_PREFIX + b"\x12" * 31)
    dm = spec.DepositMessage(pubkey=new_bls_pub, withdrawal_credentials=bls_creds, amount=spec.MIN_ACTIVATION_BALANCE)
    dsig = bls.Sign(new_bls_priv, spec.compute_signing_root(dm, spec.compute_domain(spec.DOMAIN_DEPOSIT)))
    spec.apply_pending_deposit(
        state,
        spec.PendingDeposit(
            pubkey=new_bls_pub,
            withdrawal_credentials=bls_creds,
            amount=spec.MIN_ACTIVATION_BALANCE,
            signature=dsig,
            slot=spec.Slot(0),
        ),
    )
    assert len(state.validators) == initial_val_count

    # 2. Direct PQ-native validator deposit starts immediately in PQ mode (GENESIS_EPOCH)
    pq_val_pk = validator_xmss_pubkey(201)
    pq_val_vrf = get_distinct_vrf_root(201)
    exec_creds = spec.Bytes32(spec.ETH1_ADDRESS_WITHDRAWAL_PREFIX + b"\x00" * 11 + b"\xaa" * 20)
    pq_deposit_pubkey = spec.BLSPubkey(bytes(spec.XMSS_DEPOSIT_PREFIX) + pq_val_pk)
    pq_deposit_sig = spec.BLSSignature(pq_val_vrf + b"\x00" * 56)
    spec.apply_pending_deposit(
        state,
        spec.PendingDeposit(
            pubkey=pq_deposit_pubkey,
            withdrawal_credentials=exec_creds,
            amount=spec.MIN_ACTIVATION_BALANCE,
            signature=pq_deposit_sig,
            slot=spec.Slot(0),
        ),
    )
    assert len(state.validators) == initial_val_count + 1
    new_v = state.validators[initial_val_count]
    assert new_v.pq_pubkey == spec.XMSSPubkey(pq_val_pk)
    assert new_v.vrf_root == spec.VRFRoot(pq_val_vrf)
    assert new_v.pq_activation_epoch == spec.GENESIS_EPOCH
    assert spec.is_pq_validator(new_v, spec.Epoch(0))
    # Critical length invariant: both RoundTargetVotes bitlists MUST grow in lockstep!
    assert len(state.current_round_target_votes) == len(state.validators)
    assert len(state.previous_round_target_votes) == len(state.validators)

    # 3. Duplicate XMSS pubkey direct deposit (different deposit.pubkey impossible, test zero vrf_root!)
    bad_pq_deposit = spec.PendingDeposit(
        pubkey=spec.BLSPubkey(bytes(spec.XMSS_DEPOSIT_PREFIX) + validator_xmss_pubkey(202)),
        withdrawal_credentials=exec_creds,
        amount=spec.MIN_ACTIVATION_BALANCE,
        signature=spec.BLSSignature(bytes(96)),  # Zero VRF root -> rejected!
        slot=spec.Slot(0),
    )
    spec.apply_pending_deposit(state, bad_pq_deposit)
    assert len(state.validators) == initial_val_count + 1

    # 4. Direct PQ-native builder deposit
    initial_bld_count = len(state.builders)
    pq_bld_pk = builder_xmss_pubkey(10)
    bld_creds = spec.Bytes32(spec.BUILDER_WITHDRAWAL_PREFIX + b"\x00" * 11 + b"\xbb" * 20)
    spec.process_builder_deposit_request(
        state,
        spec.BuilderDepositRequest(
            pubkey=spec.BLSPubkey(bytes(spec.XMSS_DEPOSIT_PREFIX) + pq_bld_pk),
            withdrawal_credentials=bld_creds,
            amount=spec.MIN_DEPOSIT_AMOUNT,
            signature=spec.BLSSignature(),
        ),
    )
    assert len(state.builders) == initial_bld_count + 1
    assert state.builders[initial_bld_count].pq_pubkey == spec.XMSSPubkey(pq_bld_pk)
    assert state.builders[initial_bld_count].pq_activation_epoch == spec.GENESIS_EPOCH
    assert spec.is_pq_builder(state.builders[initial_bld_count], spec.Epoch(0))
