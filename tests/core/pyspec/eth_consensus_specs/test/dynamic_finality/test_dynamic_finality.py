from eth_consensus_specs.test.context import (
    always_bls,
    spec_test,
    with_config_overrides,
    with_phases,
)
from eth_consensus_specs.test.helpers.block import build_empty_block
from eth_consensus_specs.test.helpers.constants import DYNAMIC_FINALITY, GLOAS
from eth_consensus_specs.test.helpers.genesis import create_genesis_state
from eth_consensus_specs.test.helpers.keys import privkeys

with_dynamic_finality = with_phases([DYNAMIC_FINALITY], other_phases=[GLOAS])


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


@with_dynamic_finality
@spec_test
@with_config_overrides({"ATTESTER_CAP_PER_SLOT": 32, "GLOAS_FORK_EPOCH": 0})
def test_dynamic_finality_cap_and_window_rotation(spec, phases):
    gloas = phases[GLOAS]
    cap = spec.config.ATTESTER_CAP_PER_SLOT
    pre = create_pre_state(gloas, 2 * cap + 1)
    first_epoch = gloas.get_current_epoch(pre)
    pre.validators[-1].exit_epoch = first_epoch + 1
    pre.validators[-2].exit_epoch = first_epoch + 2
    state = spec.upgrade_to_heze(pre)

    assert state.slot == pre.slot
    assert spec.get_current_epoch(state) == first_epoch
    assert state.previous_epoch_checkpoint_root == gloas.get_block_root(pre, first_epoch - 1)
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
def test_dynamic_finality_activation_lengthens_next_epoch(spec, phases):
    gloas = phases[GLOAS]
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
def test_dynamic_finality_branch_relative_checkpoint(spec, phases):
    gloas = phases[GLOAS]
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


def make_block(spec, state, attestations):
    block = build_empty_block(spec, state)
    block.body.attestations = spec.Attestations(data=attestations)
    privkey = privkeys[block.proposer_index]
    block.body.randao_reveal = spec.get_epoch_signature(state, block, privkey)
    spec.process_block(state, block)
    block.state_root = spec.hash_tree_root(state)
    return spec.SignedBeaconBlock(
        message=block, signature=spec.get_block_signature(state, block, privkey)
    )


def attest_to_block(spec, state, block):
    epoch = spec.get_current_epoch(state)
    root = spec.hash_tree_root(block)
    if block.slot == spec.get_epoch_start_slot(state, epoch):
        target_root = root
    else:
        target_root = spec.get_block_root(state, epoch)
    data = spec.AttestationData(
        slot=block.slot,
        beacon_block_root=root,
        source=state.current_justified_checkpoint,
        target=spec.Checkpoint(epoch=epoch, root=target_root),
    )
    committees = spec.get_committee_count_per_slot(state, epoch)
    indices = [
        index
        for committee in range(committees)
        for index in spec.get_beacon_committee(state, block.slot, spec.CommitteeIndex(committee))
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
@always_bls
def test_dynamic_finality_one_slot_epochs_finalize(spec, phases):
    gloas = phases[GLOAS]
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
