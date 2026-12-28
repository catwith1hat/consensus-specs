"""
Fork upgrade and Gloas -> PQ-DAS compatibility tests (unit + adversarial).
"""

import pytest

from eth_consensus_specs.test.helpers.genesis import create_genesis_state
from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_signed_block,
    get_distinct_vrf_root,
    get_gloas_spec,
    get_pq_das_spec,
    validator_exec_address,
    validator_xmss_pubkey,
)


def _make_gloas_pre_fork_state(gloas_spec, fork_epoch: int, num_validators: int = 64):
    state = create_genesis_state(
        gloas_spec,
        validator_balances=[int(gloas_spec.MAX_EFFECTIVE_BALANCE)] * num_validators,
        activation_threshold=int(gloas_spec.MIN_ACTIVATION_BALANCE),
        builder_count=4,
    )
    # Give half 0x01 execution creds, leave half as 0x00 BLS creds to verify zero forced exits!
    for i in range(num_validators // 2):
        addr = gloas_spec.sha256(b"pre_fork_exec" + i.to_bytes(4, "little"))[12:]
        state.validators[i].withdrawal_credentials = gloas_spec.Bytes32(
            gloas_spec.ETH1_ADDRESS_WITHDRAWAL_PREFIX + b"\x00" * 11 + addr
        )
    state.genesis_validators_root = gloas_spec.hash_tree_root(state.validators)
    gloas_spec.process_slots(state, gloas_spec.compute_start_slot_at_epoch(gloas_spec.Epoch(fork_epoch)))
    return state


def test_upgrade_gloas_to_pq_das_preserves_validators_and_lookahead():
    fork_epoch = 2
    gloas = get_gloas_spec()
    pq_das = get_pq_das_spec(fork_epoch=fork_epoch)

    pre = _make_gloas_pre_fork_state(gloas, fork_epoch=fork_epoch, num_validators=64)
    post = pq_das.upgrade_to_pq_das(pre)

    # Zero forced exits (even for 0x00 BLS-credential validators!)
    assert len(post.validators) == len(pre.validators) == 64
    for v_pre, v_post in zip(pre.validators, post.validators, strict=True):
        assert v_post.pubkey == v_pre.pubkey
        assert v_post.withdrawal_credentials == v_pre.withdrawal_credentials
        assert v_post.exit_epoch == v_pre.exit_epoch == pq_das.FAR_FUTURE_EPOCH
        assert v_post.pq_pubkey == pq_das.XMSSPubkey()
        assert v_post.vrf_root == pq_das.VRFRoot()
        assert v_post.pq_activation_epoch == pq_das.FAR_FUTURE_EPOCH

    # Builders preserved without forced exits
    assert len(post.builders) == len(pre.builders) == 4
    for b_pre, b_post in zip(pre.builders, post.builders, strict=True):
        assert b_post.pubkey == b_pre.pubkey
        assert b_post.withdrawable_epoch == b_pre.withdrawable_epoch
        assert b_post.pq_activation_epoch == pq_das.FAR_FUTURE_EPOCH

    # Proposer lookahead preserved bit-for-bit across the fork (zero ePBS disruption!)
    assert list(post.proposer_lookahead) == list(pre.proposer_lookahead)

    # Fork version updated
    assert post.fork.previous_version == gloas.config.GLOAS_FORK_VERSION
    assert post.fork.current_version == pq_das.config.PQ_DAS_FORK_VERSION
    assert post.fork.epoch == fork_epoch

    # PTC window truncated cleanly for previous epoch & recomputed to PTC_SIZE_PQ_DAS for current+next
    for offset in range(pq_das.SLOTS_PER_EPOCH):
        assert list(post.ptc_window[offset]) == list(pre.ptc_window[offset][: pq_das.PTC_SIZE_PQ_DAS])
    for offset in range(pq_das.SLOTS_PER_EPOCH, len(post.ptc_window)):
        assert len(post.ptc_window[offset]) == pq_das.PTC_SIZE_PQ_DAS

    # FFG round 1 starts cleanly at fork_epoch; target root populated by process_slot after slot 0
    assert post.current_ffg_round == 1
    assert post.current_round_start_epoch == fork_epoch
    assert post.current_round_target_root == pq_das.Root()
    assert len(post.current_round_target_votes) == 64
    assert len(post.previous_round_target_votes) == 64
    assert all(not entry.audited for entry in post.audited_slots)


def test_fork_slot_captures_round_target_root_in_process_slot():
    fork_epoch = 2
    gloas = get_gloas_spec()
    pq_das = get_pq_das_spec(fork_epoch=fork_epoch)
    leaves = LeafTracker()

    pre = _make_gloas_pre_fork_state(gloas, fork_epoch=fork_epoch)
    state = pq_das.upgrade_to_pq_das(pre)
    fork_slot = int(pq_das.compute_start_slot_at_epoch(pq_das.Epoch(fork_epoch)))

    # Process first post-fork block at `fork_slot` (slot 0 of Round 1)
    block0 = advance_chain_one_block(pq_das, state, fork_slot, leaves)
    block0_root = pq_das.hash_tree_root(block0.message)

    # During slot 0 itself, target root is not captured yet until process_slot advances past slot 0
    assert state.current_round_target_root == pq_das.Root()

    # Advance to fork_slot + 1: process_slot captures block0_root as Round 1's canonical target root!
    pq_das.process_slots(state, pq_das.Slot(fork_slot + 1))
    assert state.current_round_target_root == block0_root
    assert state.block_roots[fork_slot % pq_das.SLOTS_PER_HISTORICAL_ROOT] == block0_root


def test_first_post_fork_block_with_full_gloas_parent_execution_requests():
    """First post-fork block building on a FULL pre-fork Gloas parent validates against gloas.ExecutionRequests."""
    fork_epoch = 2
    gloas = get_gloas_spec()
    pq_das = get_pq_das_spec(fork_epoch=fork_epoch)
    leaves = LeafTracker()

    pre = _make_gloas_pre_fork_state(gloas, fork_epoch=fork_epoch)
    # Simulate a pre-fork Gloas full parent whose bid committed to gloas.ExecutionRequests (5 fields)
    pre_slot = int(pre.slot) - 1
    gloas_reqs = gloas.ExecutionRequests()
    pre.latest_block_header.slot = gloas.Slot(pre_slot)
    pre.block_roots[pre_slot % gloas.SLOTS_PER_HISTORICAL_ROOT] = gloas.hash_tree_root(
        pre.latest_block_header
    )
    pre.latest_execution_payload_bid = gloas.ExecutionPayloadBid(
        parent_block_hash=pre.latest_block_hash,
        parent_block_root=gloas.Root(),
        block_hash=gloas.Hash32(b"\xab" * 32),
        prev_randao=gloas.get_randao_mix(pre, gloas.get_current_epoch(pre)),
        fee_recipient=gloas.ExecutionAddress(b"\x11" * 20),
        gas_limit=gloas.Uint64(30_000_000),
        builder_index=gloas.BUILDER_INDEX_SELF_BUILD,
        slot=gloas.Slot(pre_slot),
        value=gloas.Gwei(0),
        execution_payment=gloas.Gwei(0),
        blob_kzg_commitments=gloas.BlobKZGCommitments(),
        execution_requests_root=gloas.hash_tree_root(gloas_reqs),
    )

    state = pq_das.upgrade_to_pq_das(pre)
    fork_slot = int(state.slot)

    # First post-fork block builds on that FULL pre-fork Gloas parent
    signed_block = build_signed_block(
        pq_das,
        state,
        fork_slot,
        leaves,
        parent_full=True,
        parent_execution_requests=pq_das.ExecutionRequests(),
        compute_state_root=False,
    )
    # State transition must verify against gloas.ExecutionRequests root and succeed!
    pq_das.process_block(state, signed_block.message)
    assert state.latest_block_hash == pq_das.Hash32(b"\xab" * 32)
    assert bool(state.execution_payload_availability[pre_slot % pq_das.SLOTS_PER_HISTORICAL_ROOT])


def test_adversarial_pre_fork_parent_smuggling_pq_registration_requests():
    """ATTACK: Attacker tries to smuggle PQ registration requests in a full pre-fork Gloas parent."""
    fork_epoch = 2
    gloas = get_gloas_spec()
    pq_das = get_pq_das_spec(fork_epoch=fork_epoch)
    leaves = LeafTracker()

    pre = _make_gloas_pre_fork_state(gloas, fork_epoch=fork_epoch)
    pre_slot = int(pre.slot) - 1
    pre.latest_block_header.slot = gloas.Slot(pre_slot)
    pre.block_roots[pre_slot % gloas.SLOTS_PER_HISTORICAL_ROOT] = gloas.hash_tree_root(
        pre.latest_block_header
    )
    pre.latest_execution_payload_bid = gloas.ExecutionPayloadBid(
        parent_block_hash=pre.latest_block_hash,
        parent_block_root=gloas.Root(),
        block_hash=gloas.Hash32(b"\xcd" * 32),
        prev_randao=gloas.get_randao_mix(pre, gloas.get_current_epoch(pre)),
        fee_recipient=gloas.ExecutionAddress(b"\x11" * 20),
        gas_limit=gloas.Uint64(30_000_000),
        builder_index=gloas.BUILDER_INDEX_SELF_BUILD,
        slot=gloas.Slot(pre_slot),
        value=gloas.Gwei(0),
        execution_payment=gloas.Gwei(0),
        blob_kzg_commitments=gloas.BlobKZGCommitments(),
        execution_requests_root=gloas.hash_tree_root(gloas.ExecutionRequests()),
    )

    state = pq_das.upgrade_to_pq_das(pre)
    fork_slot = int(state.slot)

    smuggled_req = pq_das.ValidatorPQRegistrationRequest(
        source_address=validator_exec_address(pq_das, state, 0),
        validator_pubkey=state.validators[0].pubkey,
        pq_data=pq_das.Bytes80(validator_xmss_pubkey(0) + get_distinct_vrf_root(0)),
    )
    bad_reqs = pq_das.ExecutionRequests(
        validator_pq_registrations=pq_das.ValidatorPQRegistrationRequests(data=[smuggled_req])
    )
    signed_block = build_signed_block(
        pq_das,
        state,
        fork_slot,
        leaves,
        parent_full=True,
        parent_execution_requests=bad_reqs,
        compute_state_root=False,
    )
    with pytest.raises(AssertionError):
        pq_das.process_block(state, signed_block.message)


def test_adversarial_first_post_fork_block_cannot_audit_pre_fork_slots():
    """Pre-fork slots (< fork_slot) MUST NEVER be included in audited slot ranges."""
    fork_epoch = 2
    gloas = get_gloas_spec()
    pq_das = get_pq_das_spec(fork_epoch=fork_epoch)

    pre = _make_gloas_pre_fork_state(gloas, fork_epoch=fork_epoch)
    pre_slot = int(pre.slot) - 1
    pre.latest_block_header.slot = gloas.Slot(pre_slot)
    pre.block_roots[pre_slot % gloas.SLOTS_PER_HISTORICAL_ROOT] = gloas.hash_tree_root(
        pre.latest_block_header
    )
    state = pq_das.upgrade_to_pq_das(pre)
    fork_slot = int(state.slot)

    # At fork_slot itself, audited range MUST be empty (not [fork_slot - 1]!)
    assert list(pq_das.get_block_audited_slot_range(state, pq_das.Slot(pre_slot))) == []

    # Even if fork_slot is missed and next block is at fork_slot + 1 building on pre_slot:
    # ONLY fork_slot is audited, NEVER pre_slot!
    pq_das.process_slots(state, pq_das.Slot(fork_slot + 1))
    assert list(pq_das.get_block_audited_slot_range(state, pq_das.Slot(pre_slot))) == [
        pq_das.Slot(fork_slot)
    ]


def test_mainnet_preset_constants_and_committee_scaling():
    """Verify mainnet preset matches PQ-DAS specification parameters & dynamic S scaling."""
    mainnet = get_pq_das_spec(fork_epoch=0, preset="mainnet")
    assert mainnet.TARGET_AUDITED_ATTESTERS_PER_EPOCH == 8192
    assert mainnet.MAX_COMMITTEES_PER_SLOT_PQ_DAS == 256
    assert mainnet.PTC_SIZE_PQ_DAS == 32
    assert mainnet.MAX_AUDITED_SLOTS_PER_BLOCK == 3
    assert mainnet.MAX_ATTESTATION_SIGNATURES_PER_BLOCK == 1024
    assert mainnet.MAX_ATTESTER_SLASHING_SIGNATURES_PER_BLOCK == 128
    assert mainnet.config.PQ_DAS_SUBNET_COUNT == 128
    assert mainnet.config.PQ_ACTIVATION_DELAY_EPOCHS == 2

    # Check exact dynamic S formula across mainnet validator counts
    target = int(mainnet.TARGET_AUDITED_ATTESTERS_PER_EPOCH)
    cap = int(mainnet.MAX_COMMITTEES_PER_SLOT_PQ_DAS)
    for n_active, expected_s in [
        (5_400, 1),      # 8,192 ETH consolidation -> S = 1 (12.8 min finality!)
        (8_192, 1),      # Exact boundary -> S = 1
        (8_193, 2),      # Boundary + 1 -> S = 2
        (21_500, 3),     # 2,048 ETH consolidation -> S = 3 (~38 min finality)
        (880_000, 108),  # Today's mainnet -> S = 108 (~255 sigs/block)
        (3_000_000, 256),  # Capped at MAX_COMMITTEES_PER_SLOT_PQ_DAS
    ]:
        s = max(1, min(cap, (n_active + target - 1) // target))
        assert s == expected_s
