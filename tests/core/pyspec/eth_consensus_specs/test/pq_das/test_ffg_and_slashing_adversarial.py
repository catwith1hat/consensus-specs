"""
Adversarial tests for Cumulative On-Chain Casper FFG, 3-clause slashing rules,
round-crossing slot boundary attestations, 3*S outage timeout + inactivity leak,
and S=1 degeneracy.
"""

import pytest

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_signed_block,
    get_pq_das_spec,
    make_pq_das_state,
    register_validator_pq_directly,
    run_epochs,
    sign_consensus_message_validator,
)


def test_honest_multi_epoch_voting_in_same_round_is_not_slashable():
    """
    CRITICAL INVARIANT: In a multi-epoch FFG round, an honest validator attests
    in Epoch 0 AND Epoch 1 with the SAME (source, target) and advancing
    (slot, beacon_block_root). Under Phase 0 this would falsely slash; under
    PQ-DAS 3-clause slashing it MUST NOT be slashable!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    cp_source = spec.Checkpoint(epoch=spec.Epoch(0), root=spec.Root(b"\x01" * 32))
    cp_target = spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x02" * 32))

    # Epoch 1 vote (slot 10) vs Epoch 2 vote (slot 18) for the exact same FFG round (source, target)
    d1 = spec.AttestationData(
        slot=spec.Slot(10),
        index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\xaa" * 32),
        source=cp_source,
        target=cp_target,
    )
    d2 = spec.AttestationData(
        slot=spec.Slot(18),
        index=spec.CommitteeIndex(1),
        beacon_block_root=spec.Root(b"\xbb" * 32),
        source=cp_source,
        target=cp_target,
    )
    assert not spec.is_slashable_attestation_data(d1, d2)
    assert not spec.is_slashable_attestation_data(d2, d1)

    # Attempting to submit this as an AttesterSlashing on-chain MUST BE REJECTED!
    sig1 = sign_consensus_message_validator(
        spec, state, 0, spec.Epoch(1), d1, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sig2 = sign_consensus_message_validator(
        spec, state, 0, spec.Epoch(2), d2, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    slashing = spec.AttesterSlashing(
        attestation_1=spec.IndexedAttestation(
            attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(0)]),
            data=d1,
            signature=spec.ConsensusSignatures(data=[sig1]),
        ),
        attestation_2=spec.IndexedAttestation(
            attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(0)]),
            data=d2,
            signature=spec.ConsensusSignatures(data=[sig2]),
        ),
    )
    with pytest.raises(AssertionError):
        spec.process_attester_slashing(state.copy(), slashing)


def test_adversarial_same_epoch_fcr_equivocation_and_ffg_double_vote_slashable():
    """
    ATTACKS:
      1. Same-epoch 12s FCR equivocation (two distinct attestations in same epoch) -> SLASHABLE!
      2. Cross-epoch FFG double vote with conflicting target.root -> SLASHABLE!
      3. Cross-epoch FFG double vote with conflicting source -> SLASHABLE!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Make validator 0 PQ-active immediately to test real leanXMSS slashing too!
    register_validator_pq_directly(spec, state, 0, activate_immediately=True)

    cp_src_a = spec.Checkpoint(epoch=spec.Epoch(0), root=spec.Root(b"\x01" * 32))
    cp_src_b = spec.Checkpoint(epoch=spec.Epoch(0), root=spec.Root(b"\x99" * 32))
    cp_tgt_a = spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x02" * 32))
    cp_tgt_b = spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x03" * 32))

    # 1. Same-epoch LMD-GHOST / FCR equivocation (same target & source, different head root in epoch 1)
    d_fcr_1 = spec.AttestationData(
        slot=spec.Slot(9), index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\x11" * 32), source=cp_src_a, target=cp_tgt_a,
    )
    d_fcr_2 = spec.AttestationData(
        slot=spec.Slot(9), index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\x22" * 32), source=cp_src_a, target=cp_tgt_a,
    )
    assert spec.is_slashable_attestation_data(d_fcr_1, d_fcr_2)

    # Execute on-chain slashing with REAL leanXMSS signatures!
    st1 = state.copy()
    sig1 = sign_consensus_message_validator(
        spec, st1, 0, spec.Epoch(1), d_fcr_1, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sig2 = sign_consensus_message_validator(
        spec, st1, 0, spec.Epoch(1), d_fcr_2, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    assert len(sig1) == spec.XMSS_SIGNATURE_SIZE and len(sig2) == spec.XMSS_SIGNATURE_SIZE
    spec.process_attester_slashing(
        st1,
        spec.AttesterSlashing(
            attestation_1=spec.IndexedAttestation(
                attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(0)]),
                data=d_fcr_1,
                signature=spec.ConsensusSignatures(data=[sig1]),
            ),
            attestation_2=spec.IndexedAttestation(
                attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(0)]),
                data=d_fcr_2,
                signature=spec.ConsensusSignatures(data=[sig2]),
            ),
        ),
    )
    assert bool(st1.validators[0].slashed)

    # 2. Cross-epoch FFG double vote (different epoch 1 vs epoch 2, conflicting target.root!)
    d_dbl_root = spec.AttestationData(
        slot=spec.Slot(18), index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\x33" * 32), source=cp_src_a, target=cp_tgt_b,
    )
    assert spec.is_slashable_attestation_data(d_fcr_1, d_dbl_root)

    # 3. Cross-epoch FFG double vote (different epoch 1 vs epoch 2, conflicting source!)
    d_dbl_src = spec.AttestationData(
        slot=spec.Slot(18), index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\x33" * 32), source=cp_src_b, target=cp_tgt_a,
    )
    assert spec.is_slashable_attestation_data(d_fcr_1, d_dbl_src)


def test_adversarial_cross_transition_bls_to_xmss_surround_vote_slashable():
    """
    ATTACK: Validator signs an inner attestation in Epoch 1 with BLS, activates PQ at
    Epoch 2, then signs a surrounding attestation in Epoch 3 with real leanXMSS!
    `process_attester_slashing` MUST verify att_1 as BLS (at epoch 1) and att_2 as
    leanXMSS (at epoch 3) and slash the validator!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Register validator 3 at epoch 0 -> pq_activation_epoch == 2!
    register_validator_pq_directly(spec, state, 3, activate_immediately=False)
    assert state.validators[3].pq_activation_epoch == 2

    # Advance to epoch 3
    spec.process_slots(state, spec.Slot(24))

    # Outer vote at epoch 3 (slot 25, PQ-active!) surrounds inner vote at epoch 1 (slot 9, BLS!)
    d_outer = spec.AttestationData(
        slot=spec.Slot(25),
        index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\xaa" * 32),
        source=spec.Checkpoint(epoch=spec.Epoch(0), root=spec.Root(b"\x01" * 32)),
        target=spec.Checkpoint(epoch=spec.Epoch(3), root=spec.Root(b"\x04" * 32)),
    )
    d_inner = spec.AttestationData(
        slot=spec.Slot(9),
        index=spec.CommitteeIndex(0),
        beacon_block_root=spec.Root(b"\xbb" * 32),
        source=spec.Checkpoint(epoch=spec.Epoch(1), root=spec.Root(b"\x02" * 32)),
        target=spec.Checkpoint(epoch=spec.Epoch(2), root=spec.Root(b"\x03" * 32)),
    )
    assert spec.is_slashable_attestation_data(d_outer, d_inner)

    sig_outer = sign_consensus_message_validator(
        spec, state, 3, spec.Epoch(3), d_outer, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sig_inner = sign_consensus_message_validator(
        spec, state, 3, spec.Epoch(1), d_inner, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    assert len(sig_outer) == spec.XMSS_SIGNATURE_SIZE  # Real leanXMSS!
    assert len(sig_inner) == spec.BLS_SIGNATURE_SIZE   # Legacy BLS!

    spec.process_attester_slashing(
        state,
        spec.AttesterSlashing(
            attestation_1=spec.IndexedAttestation(
                attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(3)]),
                data=d_outer,
                signature=spec.ConsensusSignatures(data=[sig_outer]),
            ),
            attestation_2=spec.IndexedAttestation(
                attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(3)]),
                data=d_inner,
                signature=spec.ConsensusSignatures(data=[sig_inner]),
            ),
        ),
    )
    assert bool(state.validators[3].slashed)


def test_cumulative_multi_epoch_ffg_justification_and_finalization_s_eq_2():
    """
    Full multi-epoch end-to-end simulation with 64 validators (S = 2 committees/slot):
      - Round 1 accumulates distinct audited votes across multiple epochs until >= 2/3 of
        ALL 64 validators are audited -> Round 1 closes early and JUSTIFIES!
      - Round 2 captures its new canonical `current_round_target_root` in `process_slot`,
        accumulates >= 2/3 distinct stake, and FINALIZES Round 1!
      - Zero inactivity leak throughout!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Mix 25% real leanXMSS validators into the live chain too!
    for i in range(16):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    assert spec.get_committee_count_per_slot(state, spec.Epoch(0)) == 2
    assert spec.get_max_ffg_round_epochs(state) == 6  # 3 * S

    saw_multi_epoch_round = False
    justified_round_1_at_epoch = None
    finalized_round_1_at_epoch = None

    for epoch in range(10):
        run_epochs(spec, state, 1, leaves)
        assert not spec.is_in_inactivity_leak(state)
        if state.current_ffg_round == 1 and int(spec.get_current_epoch(state)) > 0:
            saw_multi_epoch_round = True
        if justified_round_1_at_epoch is None and state.current_justified_round >= 1:
            justified_round_1_at_epoch = int(spec.get_current_epoch(state))
            # After round 1 closed, round 2 started at justified_round_1_at_epoch!
            assert state.current_ffg_round == 2
            assert state.current_round_start_epoch == justified_round_1_at_epoch
        if finalized_round_1_at_epoch is None and state.finalized_round >= 1:
            finalized_round_1_at_epoch = int(spec.get_current_epoch(state))
            break

    assert saw_multi_epoch_round, "With S=2, Round 1 should span > 1 epoch before hitting >= 2/3 distinct stake"
    assert justified_round_1_at_epoch is not None, "Round 1 failed to justify"
    assert finalized_round_1_at_epoch is not None, "Round 1 failed to finalize"
    assert state.finalized_round >= 1
    assert state.finalized_checkpoint.root != spec.Root()


def test_round_crossing_last_slot_rescues_timed_out_round_via_previous_round_votes():
    """
    EDGE CASE / ADVERSARIAL TEST:
    Suppose Round 1 hits its timeout at the end of epoch `E` at ~64% distinct votes
    (< 2/3), EXCEPT the missing validators were in slot `SLOTS_PER_EPOCH - 1` of epoch `E`
    (which can only be included in Block 0 of epoch `E + 1`!).
    Verify:
      1. Block 0 of epoch `E + 1` validates slot `SLOTS_PER_EPOCH - 1` against
         `previous_round_start_epoch` / `previous_justified_checkpoint` / `previous_round_target_root`
      2. Those late votes flip bits in `previous_round_target_votes`, pushing Round 1 >= 2/3!
      3. At the end of Round 2, `process_justification_and_finalization` STILL justifies Round 1!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    # Use 32 validators -> S = 1, max_ffg_round_epochs = 1 (so Round 1 closes at end of epoch 0!)
    state = make_pq_das_state(spec, num_validators=32)
    leaves = LeafTracker()

    assert spec.get_committee_count_per_slot(state, spec.Epoch(0)) == 1
    assert spec.get_max_ffg_round_epochs(state) == 1

    # Slots 1..7 audit slots 0..6 (28 out of 32 validators = 87.5%, EXCEPT hold back 7 validators
    # so only 21/32 = 65.6% < 66.7% vote before epoch 0 closes, and the remaining 4 validators
    # are in slot 7 -> arriving at Block 8 (slot 0 of epoch 1) pushes Round 1 to 25/32 = 78.1% >= 2/3!)
    slot7_comm = set(int(v) for v in spec.get_beacon_committee(state, spec.Slot(7), spec.CommitteeIndex(0)))
    assert len(slot7_comm) == 4
    # Pick 7 validators NOT in slot 7 to stay offline in epoch 0 -> slots 0..6 have 28 - 7 = 21 (< 22 needed for 2/3 of 32!)
    non_slot7 = [i for i in range(32) if i not in slot7_comm]
    offline_ep0 = set(non_slot7[:7])

    for s in range(1, 8):
        advance_chain_one_block(spec, state, s, leaves, offline_validators=offline_ep0)

    # Now advance slot 7 -> 8 (triggers epoch 0 end!). Round 1 has 21/32 = 65.6% < 2/3 -> NOT justified yet!
    spec.process_slots(state, spec.Slot(8))
    assert state.current_ffg_round == 2
    assert state.current_justified_round == 0
    assert spec.get_round_target_balance(state, state.previous_round_target_votes) * 3 < (
        spec.get_total_active_balance(state) * 2
    )

    # Now Block 8 (slot 0 of epoch 1) arrives and audits slot 7 (from Round 1!)
    blk8 = advance_chain_one_block(spec, state, 8, leaves)
    assert len(blk8.message.body.attestations) == 1
    assert int(blk8.message.body.attestations[0].data.slot) == 7
    assert int(blk8.message.body.attestations[0].data.target.epoch) == 0  # Round 1's start epoch!

    # previous_round_target_votes NOW reaches 25/32 = 78.1% >= 2/3!
    assert spec.get_round_target_balance(state, state.previous_round_target_votes) * 3 >= (
        spec.get_total_active_balance(state) * 2
    )

    # Finish epoch 1 (Round 2) with all validators online -> Round 1 becomes justified via bits[1]!
    for s in range(9, 16):
        advance_chain_one_block(spec, state, s, leaves)
    spec.process_slots(state, spec.Slot(16))
    assert bool(state.justification_bits[1]), "Round 1 should be rescued and justified via previous_round_target_votes!"
    assert bool(state.justification_bits[0]), "Round 2 should also be justified!"
    assert state.current_justified_round == 2
    # Crucial Casper FFG safety check: Round 1 was NOT justified when Round 2 started (Round 2 used source=genesis),
    # so Round 1 MUST NOT be finalized yet!
    assert state.finalized_round == 0


def test_outage_3s_timeout_inactivity_leak_and_recovery():
    """
    Simulate > 35% offline outage (so no round can reach 2/3):
      - With S = 1 (32 validators), each round times out after 1 epoch.
      - Verify `is_in_inactivity_leak` stays False for rounds 1..5 (`current_ffg_round - 1 - 0 <= 4`)
        and turns True at round 6 (`6 - 1 - 0 = 5 > MIN_ROUNDS_TO_INACTIVITY_PENALTY = 4`).
      - Verify offline audited validators incur inactivity scores & leak penalties, while online
        audited validators keep inactivity_score == 0 and earn 0 flag reward during the leak!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=32)  # S = 1 -> fast 1-epoch timeout per round!
    leaves = LeafTracker()

    # 12 out of 32 validators offline (37.5% offline -> only 62.5% < 66.7% online)
    offline = set(range(12))

    # Run 5 epochs (rounds 1..5 close unjustified -> enters round 6)
    for ep in range(5):
        assert not spec.is_in_inactivity_leak(state)
        run_epochs(spec, state, 1, leaves, offline_validators=offline)

    # Now at epoch 5, current_ffg_round == 6, finalized_round == 0 -> INACTIVITY LEAK ACTIVE!
    assert state.current_ffg_round == 6
    assert spec.is_in_inactivity_leak(state)

    # Record balances entering leak epoch
    bal_before = list(state.balances)
    run_epochs(spec, state, 1, leaves, offline_validators=offline)
    run_epochs(spec, state, 1, leaves, offline_validators=offline)

    # Offline validators MUST have strictly positive inactivity scores and strictly lower balances!
    for v in offline:
        assert state.inactivity_scores[v] > 0
        assert state.balances[v] < bal_before[v]
    # Online validators keep inactivity_score == 0
    for v in range(12, 32):
        assert state.inactivity_scores[v] == 0


def test_s_equals_1_degeneracy_exact_1_epoch_ffg():
    """When active validators <= TARGET_AUDITED_ATTESTERS_PER_EPOCH, S = 1 and FFG finalizes in 2 epochs."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=32)
    leaves = LeafTracker()

    assert spec.get_committee_count_per_slot(state, spec.Epoch(0)) == 1
    assert spec.get_max_ffg_round_epochs(state) == 1

    # Epoch 0: Round 1 justifies at epoch 1 boundary
    run_epochs(spec, state, 1, leaves)
    assert state.current_justified_round == 1
    assert state.finalized_round == 0

    # Epoch 1: Round 2 justifies AND finalizes Round 1!
    run_epochs(spec, state, 1, leaves)
    assert state.current_justified_round == 2
    assert state.finalized_round == 1
    assert state.finalized_checkpoint.epoch == 0
