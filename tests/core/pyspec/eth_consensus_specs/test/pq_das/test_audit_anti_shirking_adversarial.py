"""
Adversarial tests for PQ-DAS secret VRF auditing, anti-shirking (`inclusion_delay == 1`),
missed-slot rollover (up to 3 slots; 4th unpenalized), epoch-boundary straddling,
duplicate attestation replay, signature cap enforcement, and ePBS builder payment quorum.
"""

import pytest

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_randao_reveal,
    build_signed_block,
    build_valid_attestation_data_for_slot,
    compute_expected_audit_seed,
    get_pq_das_spec,
    make_pq_das_state,
    register_validator_pq_directly,
    sign_consensus_message_validator,
)


def test_adversarial_lazy_attester_late_inclusion_after_reveal_rejected():
    """
    ANTI-SHIRKING CORE TEST:
      - Slot 1 block is proposed.
      - Slot 2 block reveals `audit_seed(2)` selecting `audit_committee(slot=1)`,
        but lazy attesters in slot 1 stayed silent so Slot 2 block includes 0 attestations.
      - Lazy attesters NOW see they were audited, hurriedly sign slot 1, and ask
        Slot 3 proposer to include them in Block 3.
      - Block 3 MUST STRICTLY REJECT any attestation for slot 1!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Block 1 at slot 1
    advance_chain_one_block(spec, state, 1, leaves)
    # Block 2 at slot 2 reveals audit_seed(2) for slot 1, with NO attestations (lazy attesters stayed silent)
    blk2 = advance_chain_one_block(spec, state, 2, leaves, include_audited_attestations=False)
    entry_slot1 = state.audited_slots[spec.SLOTS_PER_EPOCH + 1]
    assert bool(entry_slot1.audited) and int(entry_slot1.slot) == 1
    revealed_committee_idx = entry_slot1.committee_index

    # Now lazy attesters hurriedly sign slot 1 for the revealed committee and try to pack into Block 3!
    st3 = state.copy()
    spec.process_slots(st3, spec.Slot(3))
    committee = list(spec.get_beacon_committee(st3, spec.Slot(1), revealed_committee_idx))
    data = build_valid_attestation_data_for_slot(spec, st3, 1, parent_slot=2)
    sigs = [
        sign_consensus_message_validator(
            spec, st3, int(v), spec.Epoch(0), data, spec.DOMAIN_BEACON_ATTESTER, leaves
        )
        for v in sorted(committee)
    ]
    late_att = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * len(committee)),
        data=data,
        signature=spec.ConsensusSignatures(data=sigs),
        committee_bits=spec.CommitteeBits(
            data=[i == int(revealed_committee_idx) for i in range(spec.MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        ),
    )

    bad_blk3 = build_signed_block(
        spec, state, 3, leaves, custom_attestations=[late_att], compute_state_root=False
    )
    with pytest.raises(AssertionError):
        spec.process_block(st3, bad_blk3.message)


def test_adversarial_wrong_committee_or_multi_committee_attestation_rejected():
    """ATTACK: Proposer tries to include unaudited committee `c != audit_committee`, or 2 committees at once."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2 committees/slot
    leaves = LeafTracker()

    advance_chain_one_block(spec, state, 1, leaves)
    st2 = state.copy()
    spec.process_slots(st2, spec.Slot(2))
    proposer2 = int(spec.get_beacon_proposer_index(st2))
    randao2 = build_randao_reveal(spec, st2, proposer2)
    audit_seed2 = compute_expected_audit_seed(spec, st2, randao2, proposer2)
    s = spec.get_committee_count_per_slot(st2, spec.Epoch(0))
    assert s == 2
    good_c = int(spec.compute_audited_committee_index(audit_seed2, spec.Slot(1), s))
    wrong_c = 1 - good_c

    data = build_valid_attestation_data_for_slot(spec, st2, 1, parent_slot=1)

    # 1. Wrong committee `wrong_c` -> REJECTED!
    wrong_comm = list(spec.get_beacon_committee(st2, spec.Slot(1), spec.CommitteeIndex(wrong_c)))
    wrong_sigs = [
        sign_consensus_message_validator(
            spec, st2, int(v), spec.Epoch(0), data, spec.DOMAIN_BEACON_ATTESTER, leaves
        )
        for v in sorted(wrong_comm)
    ]
    wrong_att = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * len(wrong_comm)),
        data=data,
        signature=spec.ConsensusSignatures(data=wrong_sigs),
        committee_bits=spec.CommitteeBits(
            data=[i == wrong_c for i in range(spec.MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        ),
    )
    bad_blk_wrong = build_signed_block(
        spec, state, 2, leaves, custom_attestations=[wrong_att], compute_state_root=False
    )
    with pytest.raises(AssertionError):
        spec.process_block(st2.copy(), bad_blk_wrong.message)

    # 2. Both committees packed together -> REJECTED!
    c0 = list(spec.get_beacon_committee(st2, spec.Slot(1), spec.CommitteeIndex(0)))
    c1 = list(spec.get_beacon_committee(st2, spec.Slot(1), spec.CommitteeIndex(1)))
    both_sigs = [
        sign_consensus_message_validator(
            spec, st2, int(v), spec.Epoch(0), data, spec.DOMAIN_BEACON_ATTESTER, leaves
        )
        for v in sorted(c0 + c1)
    ]
    multi_att = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * (len(c0) + len(c1))),
        data=data,
        signature=spec.ConsensusSignatures(data=both_sigs),
        committee_bits=spec.CommitteeBits(
            data=[i in (0, 1) for i in range(spec.MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        ),
    )
    bad_blk_multi = build_signed_block(
        spec, state, 2, leaves, custom_attestations=[multi_att], compute_state_root=False
    )
    with pytest.raises(AssertionError):
        spec.process_block(st2.copy(), bad_blk_multi.message)


def test_missed_slot_rollover_3_slots_and_4th_slot_unpenalized():
    """
    With ``MAX_AUDITED_SLOTS_PER_BLOCK == 1`` (no missed-slot rollover):
    Miss 3 slots in a row (slots 2, 3, 4) -> Block 5 audits ONLY ``[4]``
    (constant block size, zero reorg bounty!). Earlier missed slots (1, 2, 3)
    stay ``audited == False`` and their validators receive ZERO unfair penalty
    at epoch end. Attempting to pack slot 3 into Block 5 is strictly rejected!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Block 1 at slot 1 (audits slot 0)
    advance_chain_one_block(spec, state, 1, leaves)
    assert bool(state.audited_slots[spec.SLOTS_PER_EPOCH + 0].audited)

    # Skip slots 2, 3, 4 -> Block 5 builds on parent_slot = 1!
    # Audited range for Block 5 MUST be strictly [4] (NO rollover of slots 1, 2, 3!)
    st5 = state.copy()
    spec.process_slots(st5, spec.Slot(5))
    assert list(spec.get_block_audited_slot_range(st5, spec.Slot(1))) == [spec.Slot(4)]

    # Trying to include a rolled-over attestation from slot 3 in Block 5 MUST fail!
    proposer5 = int(spec.get_beacon_proposer_index(st5))
    randao5 = build_randao_reveal(spec, st5, proposer5)
    seed5 = compute_expected_audit_seed(spec, st5, randao5, proposer5)
    s3_comm = spec.compute_audited_committee_index(seed5, spec.Slot(3), spec.get_committee_count_per_slot(st5, spec.Epoch(0)))
    s3_members = list(spec.get_beacon_committee(st5, spec.Slot(3), s3_comm))
    s3_data = build_valid_attestation_data_for_slot(spec, st5, 3, 1)
    s3_sigs = [
        sign_consensus_message_validator(
            spec, st5, int(v), 0, s3_data, spec.DOMAIN_BEACON_ATTESTER, LeafTracker()
        )
        for v in sorted(s3_members)
    ]
    bad_rollover_att = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * len(s3_members)),
        data=s3_data,
        signature=spec.ConsensusSignatures(data=s3_sigs),
        committee_bits=spec.CommitteeBits(
            data=[i == int(s3_comm) for i in range(spec.MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        ),
    )
    bad_blk5 = build_signed_block(
        spec, state, 5, leaves, custom_attestations=[bad_rollover_att], compute_state_root=False
    )
    with pytest.raises(AssertionError):
        spec.process_block(st5.copy(), bad_blk5.message)

    blk5 = advance_chain_one_block(spec, state, 5, leaves)
    assert len(blk5.message.body.attestations) == 1
    assert {int(a.data.slot) for a in blk5.message.body.attestations} == {4}

    # Slots 1, 2, 3 MUST remain audited=False; slot 4 MUST be audited=True!
    for s in (1, 2, 3):
        assert not bool(state.audited_slots[spec.SLOTS_PER_EPOCH + s].audited)
    assert bool(state.audited_slots[spec.SLOTS_PER_EPOCH + 4].audited)

    # Advance through epoch 1 end (slot 16) so epoch 0 rewards/penalties are settled
    for s in range(6, 16):
        advance_chain_one_block(spec, state, s, leaves)

    # Validators assigned to un-audited slots (1, 2, 3) MUST receive 0 reward and 0 penalty!
    unaudited_vals = set()
    for missed_s in (1, 2, 3):
        for c_i in range(spec.get_committee_count_per_slot(state, spec.Epoch(0))):
            unaudited_vals.update(
                spec.get_beacon_committee(state, spec.Slot(missed_s), spec.CommitteeIndex(c_i))
            )

    for flag_idx in range(len(spec.PARTICIPATION_FLAG_WEIGHTS_PQ_DAS)):
        rewards, penalties = spec.get_flag_index_deltas(state, flag_idx)
        for v in unaudited_vals:
            assert rewards[v] == 0
            assert penalties[v] == 0


def test_epoch_boundary_rollover_straddling_two_epochs():
    """
    Verify epoch-boundary placement under strict single-slot auditing:
      1. Block 8 (slot 8, epoch 1) audits slot 7 (last slot of epoch 0), storing it
         in ``audited_slots[7]`` (the previous-epoch slice).
      2. Block 9 (slot 9, epoch 1) audits slot 8 (first slot of epoch 1), storing it
         in ``audited_slots[8]`` (the current-epoch slice).
      3. On a branch where slot 8 is missed, Block 9 audits ONLY ``[8]`` (never
         rolling over slot 7!), leaving ``audited_slots[7].audited == False``.
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Build consecutive blocks up to slot 7 (audits slots 0..6)
    for s in range(1, 8):
        advance_chain_one_block(spec, state, s, leaves)

    # Branch A: consecutive Block 8 -> Block 9 straddling epoch 0 -> epoch 1
    st_consec = state.copy()
    blk8 = advance_chain_one_block(spec, st_consec, 8, LeafTracker())
    assert {int(a.data.slot) for a in blk8.message.body.attestations} == {7}
    blk9 = advance_chain_one_block(spec, st_consec, 9, LeafTracker())
    assert {int(a.data.slot) for a in blk9.message.body.attestations} == {8}
    for s in range(8):
        entry = st_consec.audited_slots[s]
        assert bool(entry.audited) and int(entry.slot) == s
    assert bool(st_consec.audited_slots[8].audited) and int(st_consec.audited_slots[8].slot) == 8

    # Branch B: skip slot 8; Block 9 builds on parent_slot = 7 -> audits ONLY [8], NOT 7!
    blk9_skip = advance_chain_one_block(spec, state, 9, leaves)
    assert {int(a.data.slot) for a in blk9_skip.message.body.attestations} == {8}
    assert not bool(state.audited_slots[7].audited)
    assert bool(state.audited_slots[8].audited) and int(state.audited_slots[8].slot) == 8


def test_adversarial_duplicate_attestation_replay_in_same_block():
    """
    ATTACK: Proposer packs the exact same audited attestation TWICE in one block to farm
    double proposer rewards or double ePBS builder_pending_payments.weight.
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=4)
    leaves = LeafTracker()

    state.finalized_checkpoint = spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x01" * 32))
    # Slot 1 with a paid builder bid
    advance_chain_one_block(spec, state, 1, leaves, builder_index=0, bid_value=1_000_000_000)

    # Build normal Block 2 with 1 attestation, and duplicate-replay Block 2 with 2 identical copies
    blk_once = build_signed_block(spec, state, 2, leaves)
    assert len(blk_once.message.body.attestations) == 1
    att = blk_once.message.body.attestations[0]

    blk_twice = build_signed_block(
        spec, state, 2, leaves, custom_attestations=[att, att.copy()]
    )

    st_once = state.copy()
    st_twice = state.copy()
    spec.state_transition(st_once, blk_once, validate_result=True)
    spec.state_transition(st_twice, blk_twice, validate_result=True)

    proposer = int(blk_once.message.proposer_index)
    # Proposer balance MUST be identical (ZERO double reward!)
    assert st_twice.balances[proposer] == st_once.balances[proposer]
    # Builder pending payment weight MUST be identical (ZERO double weight!)
    pay_idx = spec.SLOTS_PER_EPOCH + 1
    assert st_twice.builder_pending_payments[pay_idx].weight == st_once.builder_pending_payments[pay_idx].weight
    # RoundTargetVotes MUST be identical
    assert st_twice.current_round_target_votes == st_once.current_round_target_votes


def test_adversarial_signature_cap_overflow_rejected():
    """ATTACK: Block exceeding MAX_ATTESTATION_SIGNATURES_PER_BLOCK or MAX_ATTESTER_SLASHING_SIGNATURES_PER_BLOCK rejected."""
    spec = get_pq_das_spec(fork_epoch=0)
    # Minimal preset: MAX_ATTESTATION_SIGNATURES_PER_BLOCK = 128, MAX_ATTESTER_SLASHING_SIGNATURES_PER_BLOCK = 64
    dummy_sig = spec.ConsensusSignature(data=b"\x01" * 96)

    # 1. Attestation signatures = 129 > 128 -> REJECTED
    att_129 = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * 129),
        signature=spec.ConsensusSignatures(data=[dummy_sig] * 129),
    )
    body_over_att = spec.BeaconBlockBody(attestations=spec.Attestations(data=[att_129]))
    assert not spec.has_valid_signature_counts(body_over_att)

    # 2. Attester slashing signatures = 66 > 64 -> REJECTED
    idx_33 = spec.IndexedAttestation(
        attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(i) for i in range(33)]),
        signature=spec.ConsensusSignatures(data=[dummy_sig] * 33),
    )
    slashing_66 = spec.AttesterSlashing(attestation_1=idx_33, attestation_2=idx_33)
    body_over_slash = spec.BeaconBlockBody(attester_slashings=spec.AttesterSlashings(data=[slashing_66]))
    assert not spec.has_valid_signature_counts(body_over_slash)

    # 3. Combined: 64 slashing sigs (legal alone) + 65 att sigs = 129 > 128 -> REJECTED!
    idx_32 = spec.IndexedAttestation(
        attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(i) for i in range(32)]),
        signature=spec.ConsensusSignatures(data=[dummy_sig] * 32),
    )
    slashing_64 = spec.AttesterSlashing(attestation_1=idx_32, attestation_2=idx_32)
    att_65 = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * 65),
        signature=spec.ConsensusSignatures(data=[dummy_sig] * 65),
    )
    body_combined_over = spec.BeaconBlockBody(
        attester_slashings=spec.AttesterSlashings(data=[slashing_64]),
        attestations=spec.Attestations(data=[att_65]),
    )
    assert not spec.has_valid_signature_counts(body_combined_over)

    # 4. Exact boundary: 64 slashing sigs + 64 att sigs = 128 <= 128 -> ACCEPTED!
    att_64 = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[True] * 64),
        signature=spec.ConsensusSignatures(data=[dummy_sig] * 64),
    )
    body_exact = spec.BeaconBlockBody(
        attester_slashings=spec.AttesterSlashings(data=[slashing_64]),
        attestations=spec.Attestations(data=[att_64]),
    )
    assert spec.has_valid_signature_counts(body_exact)


def test_proposer_omission_hurts_epbs_builder_payment_quorum():
    """
    ePBS builder payment quorum is 60% of the slot's audited committee balance:
      - Including >= 60% of audited committee -> payment settles into builder_pending_withdrawals
      - Omitting / censoring audited committee (< 60%) -> payment is LOST (does not settle)
    """
    spec = get_pq_das_spec(fork_epoch=0)
    base_state = make_pq_das_state(spec, num_validators=64, builder_count=4)
    base_state.finalized_checkpoint = spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x01" * 32))

    # Branch A: honest Block 2 includes audited committee of Slot 1 -> builder payment settles!
    st_honest = base_state.copy()
    leaves_a = LeafTracker()
    advance_chain_one_block(spec, st_honest, 1, leaves_a, builder_index=0, bid_value=500_000_000)
    advance_chain_one_block(spec, st_honest, 2, leaves_a, include_audited_attestations=True)
    # Advance to end of epoch 1 so epoch 0 builder pending payments are processed (slot 16)
    spec.process_slots(st_honest, spec.Slot(16))
    assert any(w.amount == 500_000_000 and w.builder_index == 0 for w in st_honest.builder_pending_withdrawals)

    # Branch B: censoring Block 2 omits audited committee of Slot 1 -> payment fails 60% quorum!
    st_censor = base_state.copy()
    leaves_b = LeafTracker()
    advance_chain_one_block(spec, st_censor, 1, leaves_b, builder_index=0, bid_value=500_000_000)
    advance_chain_one_block(spec, st_censor, 2, leaves_b, include_audited_attestations=False)
    spec.process_slots(st_censor, spec.Slot(16))
    assert not any(w.amount == 500_000_000 and w.builder_index == 0 for w in st_censor.builder_pending_withdrawals)
