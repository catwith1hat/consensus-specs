import pytest

from eth_consensus_specs.test.context import (
    always_bls,
    single_phase,
    spec_test,
    with_config_overrides,
    with_phases,
    with_presets,
)
from eth_consensus_specs.test.helpers.block import build_empty_block
from eth_consensus_specs.test.helpers.constants import DYNAMIC_FINALITY, GLOAS, MINIMAL
from eth_consensus_specs.test.helpers.forks import is_post_dynamic_finality
from eth_consensus_specs.test.helpers.genesis import create_genesis_state
from eth_consensus_specs.test.helpers.keys import builder_privkeys, privkeys
from eth_consensus_specs.test.helpers.specs import spec_targets

with_dynamic_finality = with_phases([DYNAMIC_FINALITY])


def get_gloas_spec(spec):
    return spec_targets[spec.config.PRESET_BASE][GLOAS]


def create_pre_state(gloas, validator_count):
    pre = create_genesis_state(
        gloas,
        [gloas.MAX_EFFECTIVE_BALANCE_ELECTRA] * validator_count,
        gloas.MIN_ACTIVATION_BALANCE,
    )
    gloas.process_slots(pre, gloas.Slot(gloas.SLOTS_PER_EPOCH))
    return pre


def assert_epoch_assignments(spec, state, epoch, expected_length):
    start = spec.get_epoch_start_slot(state, epoch)
    assert spec.get_epoch_length(state, epoch) == expected_length
    assert spec.get_epoch_start_slot(state, epoch + 1) == start + expected_length

    assigned = []
    for slot in range(start, start + expected_length):
        slot = spec.Slot(slot)
        assert spec.get_epoch_at_slot(state, slot) == epoch
        slot_attesters = []
        for index in range(spec.get_committee_count_per_slot(state, epoch)):
            committee = spec.get_beacon_committee(state, slot, spec.CommitteeIndex(index))
            slot_attesters.extend(committee)
        assert 0 < len(slot_attesters) <= spec.config.ATTESTER_CAP_PER_SLOT
        assigned.extend(slot_attesters)

    assert sorted(assigned) == spec.get_active_validator_indices(state, epoch)


def make_block(
    spec,
    state,
    attestations=(),
    full_parent=False,
    builder_index=None,
    bid_value=0,
    block_hash_byte=0x11,
):
    block = build_empty_block(spec, state)
    block.body.attestations = spec.Attestations(data=list(attestations))

    bid = block.body.signed_execution_payload_bid.message
    if full_parent:
        bid.parent_block_hash = state.latest_execution_payload_bid.block_hash
    bid.block_hash = spec.Hash32(bytes([block_hash_byte]) * 32)
    if bid.block_hash == bid.parent_block_hash:
        bid.block_hash = spec.Hash32(bytes([block_hash_byte ^ 0xFF]) * 32)

    if builder_index is not None:
        bid.builder_index = spec.BuilderIndex(builder_index)
        bid.value = spec.Gwei(bid_value)
        bid.fee_recipient = spec.ExecutionAddress(b"\x22" * 20)
        bid.execution_requests_root = spec.hash_tree_root(spec.ExecutionRequests())
        block.body.signed_execution_payload_bid.signature = (
            spec.get_execution_payload_bid_signature(state, bid, builder_privkeys[builder_index])
        )
    else:
        bid.builder_index = spec.BUILDER_INDEX_SELF_BUILD
        bid.value = spec.Gwei(0)
        bid.execution_requests_root = spec.hash_tree_root(spec.ExecutionRequests())
        block.body.signed_execution_payload_bid.signature = spec.bls.G2_POINT_AT_INFINITY

    privkey = privkeys[block.proposer_index]
    block.body.randao_reveal = spec.get_epoch_signature(state, block, privkey)
    spec.process_block(state, block)
    block.state_root = spec.hash_tree_root(state)
    return spec.SignedBeaconBlock(
        message=block, signature=spec.get_block_signature(state, block, privkey)
    )


def attest_to_block(spec, state, block, slot=None):
    attest_slot = block.slot if slot is None else spec.Slot(slot)
    epoch = spec.get_epoch_at_slot(state, attest_slot)
    root = spec.hash_tree_root(block)
    start_slot = spec.get_epoch_start_slot(state, epoch)
    if state.slot == start_slot and state.current_epoch_checkpoint_root == spec.Root():
        target_root = root
    else:
        target_root = spec.get_block_root(state, epoch)
    source = (
        state.current_justified_checkpoint
        if epoch == spec.get_current_epoch(state)
        else state.previous_justified_checkpoint
    )
    data = spec.AttestationData(
        slot=attest_slot,
        beacon_block_root=root,
        source=source,
        target=spec.Checkpoint(epoch=epoch, root=target_root),
    )
    committees = spec.get_committee_count_per_slot(state, epoch)
    indices = [
        index
        for committee in range(committees)
        for index in spec.get_beacon_committee(state, attest_slot, spec.CommitteeIndex(committee))
    ]
    signature = spec.bls.Aggregate(
        [spec.get_attestation_signature(state, data, privkeys[index]) for index in indices]
    )
    return spec.Attestation(
        data=data,
        aggregation_bits=spec.AggregationBits(data=[True] * len(indices)),
        committee_bits=spec.CommitteeBits(
            data=[index < committees for index in range(spec.MAX_COMMITTEES_PER_SLOT)]
        ),
        signature=signature,
    )


@with_dynamic_finality
@spec_test
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32, "GLOAS_FORK_EPOCH": 0})
@single_phase
def test_dynamic_finality_cap_and_window_rotation(spec):
    gloas = get_gloas_spec(spec)
    cap = spec.config.ATTESTER_CAP_PER_SLOT
    pre = create_pre_state(gloas, 2 * cap + 1)
    first_epoch = gloas.get_current_epoch(pre)
    pre.validators[-1].exit_epoch = first_epoch + 1
    pre.validators[-2].exit_epoch = first_epoch + 2
    state = spec.upgrade_to_heze(pre)

    assert state.slot == pre.slot
    assert spec.get_current_epoch(state) == first_epoch
    assert state.previous_epoch_checkpoint_root == gloas.get_block_root(pre, first_epoch - 1)
    assert state.current_epoch_checkpoint_root == spec.Root()
    assert list(state.ptc_window[: gloas.SLOTS_PER_EPOCH]) == list(
        pre.ptc_window[: gloas.SLOTS_PER_EPOCH]
    )
    assert_epoch_assignments(spec, state, first_epoch, 3)
    assert_epoch_assignments(spec, state, first_epoch + 1, 2)

    next_slot = state.slot + 3
    expected_proposers = list(state.proposer_lookahead[3:])
    expected_ptcs = list(state.ptc_window[gloas.SLOTS_PER_EPOCH :])
    next_ptc = spec.get_ptc(state, next_slot)
    spec.process_slots(state, next_slot)
    assert spec.get_current_epoch(state) == first_epoch + 1
    assert state.current_epoch_checkpoint_root == spec.Root()
    assert list(state.proposer_lookahead[:2]) == expected_proposers
    assert list(state.ptc_window[:5]) == expected_ptcs
    assert spec.get_ptc(state, next_slot) == next_ptc
    assert len(state.builder_pending_payments) == 5

    spec.process_slots(state, next_slot + 4)
    assert spec.get_current_epoch(state) == first_epoch + 3
    assert len(state.builder_pending_payments) == 4
    assert spec.get_epoch_start_slot(state, first_epoch + 1) == next_slot


@with_dynamic_finality
@spec_test
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32})
@single_phase
def test_dynamic_finality_activation_lengthens_next_epoch(spec):
    gloas = get_gloas_spec(spec)
    cap = spec.config.ATTESTER_CAP_PER_SLOT
    pre = create_pre_state(gloas, cap + 1)
    first_epoch = gloas.get_current_epoch(pre)
    pre.validators[-1].activation_epoch = first_epoch + 1
    state = spec.upgrade_to_heze(pre)

    next_slot = state.slot + 1
    assert_epoch_assignments(spec, state, first_epoch, 1)
    assert_epoch_assignments(spec, state, first_epoch + 1, 2)
    spec.process_slots(state, next_slot)
    assert spec.get_current_epoch(state) == first_epoch + 1
    assert spec.get_epoch_length(state, first_epoch) == 1
    assert len(state.builder_pending_payments) == 3


@with_dynamic_finality
@spec_test
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32})
@single_phase
def test_dynamic_finality_branch_relative_checkpoint(spec):
    gloas = get_gloas_spec(spec)
    cap = spec.config.ATTESTER_CAP_PER_SLOT
    pre = create_pre_state(gloas, cap + 1)
    longer = spec.upgrade_to_heze(pre.copy())
    pre.validators[-1].exit_epoch = gloas.get_current_epoch(pre)
    shorter = spec.upgrade_to_heze(pre)
    slot = shorter.slot + 1

    short_block = spec.BeaconBlock(slot=shorter.slot, state_root=spec.hash_tree_root(shorter))
    long_block = spec.BeaconBlock(slot=longer.slot, state_root=spec.hash_tree_root(longer))
    short_root = spec.hash_tree_root(short_block)
    long_root = spec.hash_tree_root(long_block)
    store = spec.get_forkchoice_store(shorter, short_block)
    store.blocks[long_root] = long_block
    store.block_states[long_root] = longer
    next_epoch = spec.get_current_epoch(shorter) + 1

    assert spec.get_branch_epoch_at_slot(store, short_root, slot) == next_epoch
    assert spec.get_branch_epoch_at_slot(store, long_root, slot) == next_epoch - 1
    assert spec.get_checkpoint_block(store, short_root, next_epoch) == short_root
    checkpoint = spec.Checkpoint(epoch=next_epoch, root=short_root)
    spec.store_target_checkpoint_state(store, checkpoint)
    assert store.checkpoint_states[checkpoint].slot == slot
    assert store.block_states[short_root].slot == shorter.slot


@with_dynamic_finality
@spec_test
@always_bls
@single_phase
def test_dynamic_finality_one_slot_epochs_finalize(spec):
    gloas = get_gloas_spec(spec)
    pre = create_pre_state(gloas, gloas.SLOTS_PER_EPOCH)
    state = spec.upgrade_to_heze(pre)
    anchor = make_block(spec, state, []).message
    anchor_epoch = spec.get_current_epoch(state)
    store = spec.get_forkchoice_store(state, anchor)
    attestations = [attest_to_block(spec, state, anchor)]

    for _ in range(7):
        assert spec.get_epoch_length(state, spec.get_current_epoch(state)) == 1
        spec.process_slots(state, state.slot + 1)
        signed_block = make_block(spec, state, attestations)
        time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot)
        spec.on_tick(store, time_ms)
        spec.on_block(store, signed_block)
        spec.on_attestation(store, attestations[0], is_from_block=True)
        assert store.block_states[spec.hash_tree_root(signed_block.message)] == state
        attestations = [attest_to_block(spec, state, signed_block.message)]

    assert state.finalized_checkpoint.epoch > anchor_epoch
    assert store.finalized_checkpoint == state.finalized_checkpoint


@with_dynamic_finality
@spec_test
@always_bls
@with_presets([MINIMAL], reason="1 ETH effective balance slows mainnet PTC rejection sampling")
@single_phase
def test_dynamic_finality_one_slot_epoch_low_balance_checkpoint_root(spec):
    gloas = get_gloas_spec(spec)
    pre = create_pre_state(gloas, gloas.SLOTS_PER_EPOCH)
    gloas.process_slots(pre, gloas.Slot(2 * gloas.SLOTS_PER_EPOCH))
    first_epoch = gloas.get_current_epoch(pre)
    pre.balances[0] = gloas.EFFECTIVE_BALANCE_INCREMENT
    pre.validators[0].effective_balance = gloas.EFFECTIVE_BALANCE_INCREMENT
    for validator in pre.validators[1:]:
        validator.exit_epoch = first_epoch

    state = spec.upgrade_to_heze(pre)
    assert spec.get_epoch_length(state, spec.get_current_epoch(state)) == 1
    assert spec.get_total_active_balance(state) == spec.EFFECTIVE_BALANCE_INCREMENT
    assert state.current_epoch_checkpoint_root == spec.Root()

    anchor = make_block(spec, state).message
    anchor_root = spec.hash_tree_root(anchor)
    anchor_epoch = spec.get_current_epoch(state)
    store = spec.get_forkchoice_store(state, anchor)

    # Advancing a 1-slot epoch exercises get_block_root(state, current_epoch) inside
    # process_epoch while state.slot == get_epoch_start_slot(state, current_epoch).
    spec.process_slots(state, state.slot + 1)
    assert state.current_justified_checkpoint == spec.Checkpoint(
        epoch=anchor_epoch, root=anchor_root
    )
    assert state.current_epoch_checkpoint_root == spec.Root()

    signed_block = make_block(spec, state)
    block_root = spec.hash_tree_root(signed_block.message)
    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    spec.on_block(store, signed_block)
    assert store.unrealized_justifications[block_root] == spec.Checkpoint(
        epoch=anchor_epoch + 1, root=block_root
    )


@with_dynamic_finality
@spec_test
@always_bls
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32, "GLOAS_FORK_EPOCH": 0, "HEZE_FORK_EPOCH": 2})
@single_phase
def test_dynamic_finality_builder_signatures_and_weak_subjectivity(spec):
    gloas = get_gloas_spec(spec)
    pre = create_pre_state(gloas, gloas.SLOTS_PER_EPOCH)
    gloas.process_slots(pre, gloas.Slot(2 * gloas.SLOTS_PER_EPOCH))
    pre.finalized_checkpoint.epoch = gloas.Epoch(1)
    state = spec.upgrade_to_heze(pre)
    anchor = make_block(spec, state).message
    store = spec.get_forkchoice_store(state, anchor)

    # Advance two 1-slot dynamic epochs to dynamic epoch 4 at slot 2 * SLOTS_PER_EPOCH + 2,
    # where fixed compute_epoch_at_slot(state.slot) is still 2 while dynamic epoch is 4.
    spec.process_slots(state, state.slot + 2)
    assert spec.compute_epoch_at_slot(state.slot) == spec.Epoch(2)
    assert spec.get_epoch_at_slot(state, state.slot) == spec.Epoch(4)

    signed_block = make_block(spec, state, builder_index=0, bid_value=1_000_000)
    assert spec.verify_execution_payload_bid_signature(
        state, signed_block.message.body.signed_execution_payload_bid
    )

    block_root = spec.hash_tree_root(signed_block.message)
    envelope = spec.ExecutionPayloadEnvelope(
        beacon_block_root=block_root,
        builder_index=spec.BuilderIndex(0),
    )
    envelope_sig = spec.get_execution_payload_envelope_signature(
        state, envelope, builder_privkeys[0]
    )
    signed_envelope = spec.SignedExecutionPayloadEnvelope(message=envelope, signature=envelope_sig)
    assert spec.verify_execution_payload_envelope_signature(state, signed_envelope)

    # Also verify envelope signing across a post-Heze fork boundary at dynamic epoch 4
    # (where compute_epoch_at_slot(state.slot) == 2 < state.fork.epoch == 4).
    post_cap_fork_state = state.copy()
    post_cap_fork_state.fork = spec.Fork(
        previous_version=spec.config.HEZE_FORK_VERSION,
        current_version=spec.Version(b"\x09\x00\x00\x01"),
        epoch=spec.Epoch(4),
    )
    fork_env_sig = spec.get_execution_payload_envelope_signature(
        post_cap_fork_state, envelope, builder_privkeys[0]
    )
    assert spec.verify_execution_payload_envelope_signature(
        post_cap_fork_state,
        spec.SignedExecutionPayloadEnvelope(message=envelope, signature=fork_env_sig),
    )

    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    spec.on_block(store, signed_block)

    proposal_slot = state.slot + 1
    proposer_index = state.proposer_lookahead[
        proposal_slot - spec.get_epoch_start_slot(state, spec.get_current_epoch(state))
    ]
    preferences = spec.get_signed_proposer_preferences(
        store,
        state,
        block_root,
        proposal_slot,
        proposer_index,
        spec.ExecutionAddress(b"\x44" * 20),
        spec.Uint64(30_000_000),
        privkeys[proposer_index],
    )
    domain = spec.compute_domain(
        spec.DOMAIN_PROPOSER_PREFERENCES,
        spec.config.HEZE_FORK_VERSION,
        state.genesis_validators_root,
    )
    assert spec.bls.Verify(
        state.validators[proposer_index].pubkey,
        spec.compute_signing_root(preferences.message, domain),
        preferences.signature,
    )

    # Weak subjectivity check uses dynamic epochs rather than slot // SLOTS_PER_EPOCH.
    ws_state = state.copy()
    spec.process_slot(ws_state)
    ws_epoch = spec.get_current_epoch(ws_state)
    ws_checkpoint = spec.Checkpoint(epoch=ws_epoch, root=spec.get_block_root(ws_state, ws_epoch))
    assert spec.compute_epoch_at_slot(ws_state.slot) != ws_epoch
    assert spec.is_within_weak_subjectivity_period(store, ws_state, ws_checkpoint)


@with_dynamic_finality
@spec_test
@always_bls
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32})
@single_phase
def test_dynamic_finality_proposer_boost_and_reorg_thresholds(spec):
    gloas = get_gloas_spec(spec)
    cap = spec.config.ATTESTER_CAP_PER_SLOT
    validator_count = max(gloas.SLOTS_PER_EPOCH, cap + 1)
    pre = create_pre_state(gloas, validator_count)
    first_epoch = gloas.get_current_epoch(pre)
    for validator in pre.validators[cap:]:
        validator.activation_epoch = first_epoch + 1

    # Epoch `first_epoch` has `cap` active validators (length 1); `first_epoch + 1` has length 2.
    state = spec.upgrade_to_heze(pre)
    anchor = make_block(spec, state).message
    store = spec.get_forkchoice_store(state, anchor)
    anchor_head = spec.get_head(store)
    assert spec.get_proposer_head(store, anchor_head, state.slot + 1) == anchor_head

    # Import a block in `first_epoch + 1` (length 2) while `store.justified_checkpoint`
    # is still at `first_epoch` (length 1). Proposer score and weak-head threshold must
    # scale by the new 2-slot epoch rather than the justified 1-slot epoch.
    spec.process_slots(state, state.slot + 1)
    assert spec.get_epoch_length(state, spec.get_current_epoch(state)) == 2
    signed_b1 = make_block(spec, state)
    b1_root = spec.hash_tree_root(signed_b1.message)
    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    spec.on_block(store, signed_b1)
    justified_state = store.checkpoint_states[store.justified_checkpoint]
    expected_score = spec.calculate_committee_fraction(
        justified_state, spec.config.PROPOSER_SCORE_BOOST, spec.Slot(2)
    )
    assert store.proposer_boost_root == b1_root
    assert spec.get_proposer_score(store) == expected_score

    # Verify late-block single-slot proposer reorg succeeds in 1-slot epochs.
    pre_short = create_pre_state(gloas, gloas.SLOTS_PER_EPOCH)
    short_state = spec.upgrade_to_heze(pre_short)
    short_anchor = make_block(spec, short_state).message
    short_store = spec.get_forkchoice_store(short_state, short_anchor)
    attestations = [attest_to_block(spec, short_state, short_anchor)]

    # Advance through finalizing 1-slot epochs so justification and finalization are healthy.
    for _ in range(7):
        spec.process_slots(short_state, short_state.slot + 1)
        block = make_block(spec, short_state, attestations=attestations)
        spec.on_tick(
            short_store, spec.compute_time_at_slot_ms(short_store.genesis_time_ms, short_state.slot)
        )
        spec.on_block(short_store, block)
        spec.on_attestation(short_store, attestations[0], is_from_block=True)
        attestations = [attest_to_block(spec, short_state, block.message)]

    spec.process_slots(short_state, short_state.slot + 1)
    signed_parent = make_block(spec, short_state, attestations=attestations)
    parent_root = spec.hash_tree_root(signed_parent.message)
    spec.on_tick(
        short_store, spec.compute_time_at_slot_ms(short_store.genesis_time_ms, short_state.slot)
    )
    spec.on_block(short_store, signed_parent)
    spec.on_attestation(short_store, attestations[0], is_from_block=True)
    parent_att = attest_to_block(spec, short_state, signed_parent.message)

    spec.process_slots(short_state, short_state.slot + 1)
    late_slot = short_state.slot
    parent_branch_at_late_slot = short_state.copy()
    signed_late_head = make_block(spec, short_state)
    late_root = spec.hash_tree_root(signed_late_head.message)
    late_time_ms = (
        spec.compute_time_at_slot_ms(short_store.genesis_time_ms, late_slot)
        + spec.get_attestation_due_ms()
        + spec.Uint64(1000)
    )
    spec.on_tick(short_store, late_time_ms)
    spec.on_attestation(short_store, parent_att)
    spec.on_block(short_store, signed_late_head)

    # Attesters in `late_slot` vote for `parent_root` because `signed_late_head` arrived late.
    late_slot_att = attest_to_block(
        spec, parent_branch_at_late_slot, signed_parent.message, slot=late_slot
    )
    proposal_slot = late_slot + 1
    spec.on_tick(
        short_store, spec.compute_time_at_slot_ms(short_store.genesis_time_ms, proposal_slot)
    )
    spec.on_attestation(short_store, late_slot_att)

    head_node = spec.get_head(short_store)
    assert head_node.root == late_root
    assert spec.is_head_weak(short_store, late_root)
    assert spec.is_parent_strong(short_store, late_root)
    assert spec.get_proposer_head(short_store, head_node, proposal_slot).root == parent_root


@with_dynamic_finality
@spec_test
@always_bls
@with_presets([MINIMAL], reason="mainnet SLOTS_PER_HISTORICAL_ROOT is too large")
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 1, "GLOAS_FORK_EPOCH": 0, "HEZE_FORK_EPOCH": 2})
@single_phase
def test_dynamic_finality_long_epoch_summaries_and_payload_settlement(spec):
    gloas = get_gloas_spec(spec)
    validator_count = int(spec.SLOTS_PER_HISTORICAL_ROOT) + 1

    # Commit a pre-fork Gloas builder bid at slot 2 * SLOTS_PER_EPOCH - 1 so the first
    # Heze block exercises the Gloas->Heze ExecutionRequests boundary in
    # process_parent_execution_payload.
    pre_for_bid = create_genesis_state(
        gloas,
        [gloas.MAX_EFFECTIVE_BALANCE_ELECTRA] * validator_count,
        gloas.MIN_ACTIVATION_BALANCE,
    )
    gloas.process_slots(pre_for_bid, gloas.Slot(2 * gloas.SLOTS_PER_EPOCH - 1))
    gloas_block = build_empty_block(gloas, pre_for_bid)
    gloas_bid = gloas_block.body.signed_execution_payload_bid.message
    gloas_bid.block_hash = gloas.Hash32(b"\xaa" * 32)
    gloas_bid.execution_requests_root = gloas.hash_tree_root(gloas.ExecutionRequests())
    gloas_block.body.randao_reveal = gloas.get_epoch_signature(
        pre_for_bid, gloas_block, privkeys[gloas_block.proposer_index]
    )
    gloas.process_block(pre_for_bid, gloas_block)
    gloas.process_slots(pre_for_bid, gloas.Slot(2 * gloas.SLOTS_PER_EPOCH))
    pre_for_bid.finalized_checkpoint.epoch = gloas.Epoch(1)

    state = spec.upgrade_to_heze(pre_for_bid)
    first_epoch = spec.get_current_epoch(state)
    epoch_len = spec.get_epoch_length(state, first_epoch)
    assert epoch_len == validator_count > spec.SLOTS_PER_HISTORICAL_ROOT
    assert spec.get_builder_payment_quorum_threshold(state) > 0

    # Settle the pre-fork Gloas FULL payload and commit a Heze builder bid at `start_slot`.
    start_slot = state.slot
    bid_amount = 2_000_000
    first_block = make_block(
        spec,
        state,
        full_parent=True,
        builder_index=0,
        bid_value=bid_amount,
        block_hash_byte=0x55,
    ).message
    first_root = spec.hash_tree_root(first_block)
    att_at_start = attest_to_block(spec, state, first_block)
    summaries_before = len(state.historical_summaries)

    # Advance to `start_slot + SLOTS_PER_HISTORICAL_ROOT - 1` (max valid attestation age).
    max_inclusion_slot = start_slot + spec.SLOTS_PER_HISTORICAL_ROOT - 1
    spec.process_slots(state, max_inclusion_slot)
    assert len(state.historical_summaries) == summaries_before + 1

    state_valid_att = state.copy()
    make_block(spec, state_valid_att, attestations=[att_at_start], block_hash_byte=0x66)

    # Advancing one more slot reaches `start_slot + SLOTS_PER_HISTORICAL_ROOT` (still inside
    # the 65-slot epoch!): `att_at_start` is now out of range, `first_root` is still
    # preserved in `current_epoch_checkpoint_root`, and settling `first_block` as FULL
    # across an exact `SLOTS_PER_HISTORICAL_ROOT` gap must not leave the new block's own
    # `execution_payload_availability` bit dirty after `process_slot`.
    wrap_slot = start_slot + spec.SLOTS_PER_HISTORICAL_ROOT
    spec.process_slots(state, wrap_slot)
    assert spec.get_current_epoch(state) == first_epoch
    assert spec.get_block_root(state, first_epoch) == first_root

    with pytest.raises(AssertionError):
        make_block(spec, state.copy(), attestations=[att_at_start], block_hash_byte=0x77)

    builder_0_before = state.builders[0].balance
    make_block(spec, state, full_parent=True, block_hash_byte=0x77)
    assert state.execution_payload_availability[start_slot % spec.SLOTS_PER_HISTORICAL_ROOT]
    assert state.builders[0].balance == builder_0_before - spec.Gwei(bid_amount)

    # Cross the epoch boundary: `process_slot` at `wrap_slot` must reset `wrap_slot`'s own
    # payload availability bit to False, and `previous_epoch_checkpoint_root` must retain `first_root`.
    spec.process_slots(state, state.slot + 1)
    assert spec.get_current_epoch(state) == first_epoch + 1
    assert not state.execution_payload_availability[wrap_slot % spec.SLOTS_PER_HISTORICAL_ROOT]
    assert spec.get_block_root(state, first_epoch) == first_root

    # Also test post-eviction builder payment fallback when `parent_epoch < get_previous_epoch(state)`.
    short_pre = create_pre_state(gloas, gloas.SLOTS_PER_EPOCH)
    gloas.process_slots(short_pre, gloas.Slot(2 * gloas.SLOTS_PER_EPOCH))
    short_pre.finalized_checkpoint.epoch = gloas.Epoch(1)
    evict_state = spec.upgrade_to_heze(short_pre)
    make_block(
        spec,
        evict_state,
        builder_index=1,
        bid_value=3_000_000,
        block_hash_byte=0x88,
    )
    # Advance across enough dynamic epochs to evict the parent's epoch from `builder_pending_payments`.
    for _ in range(2):
        spec.process_slots(evict_state, evict_state.epoch_start_slots[-1])
    spec.process_slots(evict_state, evict_state.slot + 1)
    builder_1_before = evict_state.builders[1].balance
    make_block(spec, evict_state, full_parent=True, block_hash_byte=0x99)
    assert evict_state.builders[1].balance == builder_1_before - spec.Gwei(3_000_000)


@with_dynamic_finality
@spec_test
@always_bls
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32})
@single_phase
def test_dynamic_finality_deferred_checkpoint_promotion_and_conflict_ordering(spec):
    gloas = get_gloas_spec(spec)
    cap = spec.config.ATTESTER_CAP_PER_SLOT
    validator_count = max(gloas.SLOTS_PER_EPOCH, 2 * cap)
    pre = create_pre_state(gloas, validator_count)
    state = spec.upgrade_to_heze(pre)
    assert spec.get_epoch_length(state, spec.get_current_epoch(state)) == 2

    anchor = make_block(spec, state).message
    anchor_epoch = spec.get_current_epoch(state)
    store = spec.get_forkchoice_store(state, anchor)

    # Complete the 2-slot anchor epoch with full attestations from both slots.
    att0 = attest_to_block(spec, state, anchor)
    spec.process_slots(state, state.slot + 1)
    signed_b1 = make_block(spec, state, attestations=[att0], block_hash_byte=0x21)
    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    spec.on_block(store, signed_b1)
    att1 = attest_to_block(spec, state, signed_b1.message)

    # First slot of `anchor_epoch + 1` (a 2-slot epoch): including `att1` pulls up
    # justification of `anchor_epoch + 1`? `att0` + `att1` justify `anchor_epoch` (already
    # justified at anchor). Now attest in slot 0 and slot 1 of `anchor_epoch + 1`, and
    # include slot 1's attestation at slot 0 of `anchor_epoch + 2`, deferring promotion
    # until `anchor_epoch + 2`'s end boundary!
    spec.process_slots(state, state.slot + 1)
    assert spec.get_current_epoch(state) == anchor_epoch + 1
    signed_e1_s0 = make_block(spec, state, attestations=[att1], block_hash_byte=0x22)
    e1_root = spec.hash_tree_root(signed_e1_s0.message)
    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    spec.on_block(store, signed_e1_s0)
    e1_att0 = attest_to_block(spec, state, signed_e1_s0.message)

    spec.process_slots(state, state.slot + 1)
    signed_e1_s1 = make_block(spec, state, attestations=[e1_att0], block_hash_byte=0x23)
    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    spec.on_block(store, signed_e1_s1)
    e1_att1 = attest_to_block(spec, state, signed_e1_s1.message)

    # Slot 0 of `anchor_epoch + 2`: `signed_e2_s0` includes `e1_att1`, pulling up
    # unrealized justification of `(anchor_epoch + 1, e1_root)`. Because `anchor_epoch + 2`
    # has length 2, realization must wait in `pending_checkpoint_updates` until `boundary`.
    spec.process_slots(state, state.slot + 1)
    assert spec.get_current_epoch(state) == anchor_epoch + 2
    signed_e2_s0 = make_block(spec, state, attestations=[e1_att1], block_hash_byte=0x24)
    e2_s0_root = spec.hash_tree_root(signed_e2_s0.message)
    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, state.slot))
    # Intentionally do NOT call `on_attestation` for `e1_att0`/`e1_att1` so `(anchor_epoch + 1, e1_root)`
    # is absent from `store.checkpoint_states` until `update_checkpoints` promotes it.
    spec.on_block(store, signed_e2_s0)

    assert store.justified_checkpoint.epoch == anchor_epoch
    assert store.unrealized_justified_checkpoint == spec.Checkpoint(
        epoch=anchor_epoch + 1, root=e1_root
    )
    assert e2_s0_root in store.pending_checkpoint_updates
    boundary = store.pending_checkpoint_updates[e2_s0_root][0]
    assert boundary == state.slot + 2

    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, boundary))
    assert e2_s0_root not in store.pending_checkpoint_updates
    assert store.justified_checkpoint == spec.Checkpoint(epoch=anchor_epoch + 1, root=e1_root)
    assert store.justified_checkpoint in store.checkpoint_states
    assert spec.get_head(store).root == e2_s0_root

    # Verify conflict ordering in `on_tick_per_slot` when two competing branches share a
    # boundary: even if the non-finalizing branch has a smaller root and higher justified
    # epoch, the finalizing branch must win and keep `store.justified_checkpoint` consistent.
    fork_base_state = store.block_states[e1_root].copy()
    state_a = fork_base_state.copy()
    spec.process_slots(state_a, fork_base_state.slot + 2)
    block_a = make_block(spec, state_a, block_hash_byte=0xA1).message
    root_a = spec.hash_tree_root(block_a)

    state_b = fork_base_state.copy()
    spec.process_slots(state_b, fork_base_state.slot + 2)
    block_b = make_block(spec, state_b, block_hash_byte=0xB2).message
    root_b = spec.hash_tree_root(block_b)

    low_root, high_root = sorted([root_a, root_b])
    low_block = block_a if low_root == root_a else block_b
    low_state = state_a if low_root == root_a else state_b
    high_block = block_b if low_root == root_a else block_a
    high_state = state_b if low_root == root_a else state_a

    store.blocks[low_root] = low_block
    store.block_states[low_root] = low_state
    store.block_timeliness[low_root] = [True, True]
    store.payload_timeliness_vote[low_root] = [None] * spec.PTC_SIZE
    store.payload_data_availability_vote[low_root] = [None] * spec.PTC_SIZE
    store.unrealized_justifications[low_root] = spec.Checkpoint(
        epoch=anchor_epoch + 3, root=low_root
    )

    store.blocks[high_root] = high_block
    store.block_states[high_root] = high_state
    store.block_timeliness[high_root] = [True, True]
    store.payload_timeliness_vote[high_root] = [None] * spec.PTC_SIZE
    store.payload_data_availability_vote[high_root] = [None] * spec.PTC_SIZE
    store.unrealized_justifications[high_root] = spec.Checkpoint(
        epoch=anchor_epoch + 2, root=high_root
    )

    conflict_slot = boundary + 1
    store.pending_checkpoint_updates[low_root] = (
        conflict_slot,
        spec.Checkpoint(epoch=anchor_epoch + 3, root=low_root),
        store.finalized_checkpoint,
    )
    store.pending_checkpoint_updates[high_root] = (
        conflict_slot,
        spec.Checkpoint(epoch=anchor_epoch + 2, root=high_root),
        spec.Checkpoint(epoch=anchor_epoch + 2, root=high_root),
    )

    spec.on_tick(store, spec.compute_time_at_slot_ms(store.genesis_time_ms, conflict_slot))
    assert store.finalized_checkpoint == spec.Checkpoint(epoch=anchor_epoch + 2, root=high_root)
    assert store.justified_checkpoint == spec.Checkpoint(epoch=anchor_epoch + 2, root=high_root)
    assert spec.is_after_finalized_checkpoint(store, store.justified_checkpoint.root)
    assert spec.get_head(store).root == high_root


@with_dynamic_finality
@spec_test
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32})
@single_phase
def test_dynamic_finality_genesis_helper(spec):
    assert is_post_dynamic_finality(spec)
    validator_count = max(int(spec.SLOTS_PER_EPOCH), int(spec.config.ATTESTER_CAP_PER_SLOT) + 1)
    state = create_genesis_state(
        spec,
        [spec.MAX_EFFECTIVE_BALANCE_ELECTRA] * validator_count,
        spec.MIN_ACTIVATION_BALANCE,
    )
    assert spec.get_current_epoch(state) == spec.GENESIS_EPOCH
    assert spec.get_epoch_length(state, spec.GENESIS_EPOCH) == 2
    spec.process_slots(state, spec.Slot(3))
    assert spec.get_current_epoch(state) == spec.Epoch(1)
