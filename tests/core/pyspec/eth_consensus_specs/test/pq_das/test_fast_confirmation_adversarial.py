"""
Adversarial and functional tests for PQ-DAS Fast Confirmation Rule
(``specs/_features/pq_das/fast-confirmation.md``) operating over the unsampled
128-subnet ``SingleAttestation`` broadcast.

Covers:
  1. 12-second (1-slot) supernode confirmation from unsampled gossip votes
     with ZERO mutation of canonical ``store.latest_messages`` (no lean vs.
     supernode fork-choice divergence), using both BLS and real leanXMSS keys.
  2. Continuous confirmation across Epoch 1 -> Epoch 2 -> Epoch 3 of a
     multi-epoch on-chain FFG round via 1-epoch supernode off-chain FFG
     justification (proving FCR does NOT stall during epochs 2..k of a round).
  3. Automatic slashing-evidence generation across same-epoch equivocation and
     FFG surround vote that passes canonical ``on_attester_slashing`` and
     ``process_attester_slashing``, plus immediate equivocator weight exclusion.
  4. Partition / low-participation defense: <2/3 off-chain participation blocks
     confirmation; ``compute_supernode_proposer_score`` uses full-slot boost;
     ``compute_supernode_sampling_margin`` scales as ``sqrt(num_slots)`` when
     ``S > 1`` and collapses to ``0`` when ``S == 1``.
  5. Adversarial gossip rejection (future slot, wrong committee, BLS downgrade
     on PQ-active validator) + Gloas empty-slot support discount + rolling
     evidence pruning.
"""

import pytest

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    build_signed_block,
    get_pq_das_spec,
    make_pq_das_state,
    register_validator_pq_directly,
    sign_consensus_message_validator,
)
from eth_consensus_specs.test.pq_das.test_fork_choice_and_gossip_adversarial import (
    _make_store_and_seen,
)


def _build_gossip_attestation_data(spec, store, state, slot: int, block_root, index: int = 0):
    target_epoch = state.current_round_start_epoch
    target_root = spec.get_checkpoint_block(store, block_root, target_epoch)
    return spec.AttestationData(
        slot=spec.Slot(slot),
        index=spec.CommitteeIndex(index),
        beacon_block_root=block_root,
        source=state.current_justified_checkpoint,
        target=spec.Checkpoint(epoch=target_epoch, root=target_root),
    )


def _build_sibling_block(spec, pre_state, slot: int, leaves: LeafTracker, graffiti_byte: int):
    """Build a valid signed block at ``slot`` with distinct graffiti."""
    base_signed = build_signed_block(
        spec, pre_state, slot, leaves, include_audited_attestations=False
    )
    msg = base_signed.message.copy()
    msg.body.graffiti = spec.Bytes32(bytes([graffiti_byte]) * 32)
    msg.state_root = spec.compute_new_state_root(pre_state, msg)
    tmp_state = pre_state.copy()
    if int(tmp_state.slot) < slot:
        spec.process_slots(tmp_state, spec.Slot(slot))
    epoch = spec.compute_epoch_at_slot(msg.slot)
    sig = sign_consensus_message_validator(
        spec,
        tmp_state,
        int(msg.proposer_index),
        int(epoch),
        msg,
        spec.DOMAIN_BEACON_PROPOSER,
        leaves,
    )
    return spec.SignedBeaconBlock(message=msg, signature=sig)


def _broadcast_unsampled_slot_attestations(
    spec,
    fcr_store,
    state,
    slot: int,
    block_root,
    leaves: LeafTracker,
    include_fraction: float = 1.0,
    index: int = 0,
):
    """
    Create and ingest unsampled ``SingleAttestation`` votes from ALL ``S``
    committees of ``slot`` into ``fcr_store`` (without touching ``store``).
    """
    att_epoch = spec.compute_epoch_at_slot(spec.Slot(slot))
    committees_per_slot = int(spec.get_committee_count_per_slot(state, att_epoch))
    data = _build_gossip_attestation_data(
        spec, fcr_store.store, state, slot=slot, block_root=block_root, index=index
    )

    all_members = []
    for c_idx in range(committees_per_slot):
        committee = list(
            spec.get_beacon_committee(state, spec.Slot(slot), spec.CommitteeIndex(c_idx))
        )
        for v_idx in committee:
            all_members.append((c_idx, int(v_idx)))

    cutoff = int(len(all_members) * include_fraction)
    ingested = 0
    for c_idx, v_idx in all_members[:cutoff]:
        sig = sign_consensus_message_validator(
            spec,
            state,
            v_idx,
            int(att_epoch),
            data,
            spec.DOMAIN_BEACON_ATTESTER,
            leaves,
        )
        single = spec.SingleAttestation(
            committee_index=spec.CommitteeIndex(c_idx),
            attester_index=spec.ValidatorIndex(v_idx),
            data=data,
            signature=sig,
        )
        slashing = spec.on_supernode_single_attestation(fcr_store, single)
        assert slashing is None
        ingested += 1
    return ingested, data


def test_unsampled_12s_confirmation_keeps_canonical_store_untouched_and_supports_pq():
    """
    A supernode observing ALL ``S`` committees of each slot via unsampled
    ``SingleAttestation`` broadcasts (mixing BLS and real leanXMSS validators):
      - Confirms each new block 1 slot (12 seconds) later once the round target
        has full honest support.
      - NEVER mutates ``store.latest_messages`` or diverges from lean-node
        ``get_head(store)``.
      - Returns the Gloas parent execution payload hash from
        ``get_supernode_safe_execution_block_hash``.
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2 on minimal (8 slots/epoch)
    leaves = LeafTracker()

    # Mix real leanXMSS validators (first 16) with legacy BLS validators (remaining 48)
    for v_idx in range(16):
        register_validator_pq_directly(spec, state, v_idx, activate_immediately=True)

    store, _, _ = _make_store_and_seen(spec, state)
    lean_store, _, _ = _make_store_and_seen(spec, state)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    head_state = state.copy()

    # Build Epoch 0 (slots 1..7) with 100% unsampled gossip votes across both S=2 committees
    slot_roots = {}
    for s in range(1, 8):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        lean_store.time_ms = store.time_ms
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        spec.on_block(lean_store, blk)
        blk_root = spec.hash_tree_root(blk.message)
        slot_roots[s] = blk_root
        head_state = store.block_states[blk_root].copy()

        spec.on_supernode_fast_confirmation(fcr_store)
        _broadcast_unsampled_slot_attestations(spec, fcr_store, head_state, s, blk_root, leaves)

    # Canonical store.latest_messages MUST remain completely empty (zero lean divergence!)
    assert len(store.latest_messages) == 0
    assert spec.get_head(store) == spec.get_head(lean_store)
    assert len(fcr_store.gossip_latest_messages) == 56  # slots 1..7 * 8 validators/slot

    # Tick to slot 8 (Epoch 1 start): 7/8 = 87.5% voted for Round 1 target -> confirmed!
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(8))
    lean_store.time_ms = store.time_ms
    blk8 = build_signed_block(spec, head_state, 8, leaves, include_audited_attestations=False)
    spec.on_block(store, blk8)
    spec.on_block(lean_store, blk8)
    root8 = spec.hash_tree_root(blk8.message)
    head_state = store.block_states[root8].copy()

    spec.on_supernode_fast_confirmation(fcr_store)
    assert fcr_store.confirmed_root == slot_roots[7]
    assert spec.get_supernode_safe_execution_block_hash(fcr_store) == (
        store.blocks[slot_roots[7]].body.signed_execution_payload_bid.message.parent_block_hash
    )

    # Broadcast 100% unsampled votes for Block 8, then tick 1 slot to slot 9 -> Block 8 confirms in 12s!
    _broadcast_unsampled_slot_attestations(spec, fcr_store, head_state, 8, root8, leaves)
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(9))
    spec.on_supernode_fast_confirmation(fcr_store)
    assert fcr_store.confirmed_root == root8
    assert len(store.latest_messages) == 0


def test_continuous_confirmation_across_multi_epoch_ffg_round_no_stall():
    """
    CORE PQ-DAS INVARIANT (100% organic end-to-end chain):
    1. Run Round 1 with audited on-chain attestations until Round 1 organically
       justifies and closes on-chain, starting Round 2 at ``round2_epoch``
       (while on-chain ``unrealized_justified_checkpoint.epoch`` stays at Round 1).
    2. Once Round 2 starts, stop including on-chain attestations so Round 2
       remains open on-chain across ``round2_epoch``, ``round2_epoch + 1``,
       and ``round2_epoch + 2`` (multi-epoch round!).
    3. Meanwhile, broadcast 100% unsampled 128-subnet attestations into
       ``SupernodeFastConfirmationStore``:
         - Within 1 epoch (``round2_epoch``), ``supernode_justified_checkpoint``
           advances to ``round2_epoch`` while on-chain justification lags behind.
         - Across ``round2_epoch + 1`` AND ``round2_epoch + 2``,
           ``on_supernode_fast_confirmation`` MUST NOT stall or revert — it
           continues confirming every single new block in 1 slot (12 seconds)!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2, round timeout = 6 epochs
    leaves = LeafTracker()

    store, _, _ = _make_store_and_seen(spec, state)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    head_state = state.copy()

    # Phase 1: organically run Round 1 with audited on-chain attestations until Round 2 begins
    slot = 0
    slot_roots = {0: spec.get_head(store).root}
    round2_epoch = None
    while round2_epoch is None and slot < 48:
        slot += 1
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(slot))
        blk = build_signed_block(spec, head_state, slot, leaves, include_audited_attestations=True)
        spec.on_block(store, blk)
        blk_root = spec.hash_tree_root(blk.message)
        slot_roots[slot] = blk_root
        head_state = store.block_states[blk_root].copy()

        spec.on_supernode_fast_confirmation(fcr_store)
        _broadcast_unsampled_slot_attestations(spec, fcr_store, head_state, slot, blk_root, leaves)

        if int(head_state.current_ffg_round) == 2:
            round2_epoch = int(head_state.current_round_start_epoch)

    assert round2_epoch is not None, "Round 1 failed to close organically"
    assert round2_epoch > 0
    assert int(store.unrealized_justified_checkpoint.epoch) < round2_epoch

    # Phase 2: Run 2.5 more epochs inside Round 2 with ZERO on-chain attestations
    # so Round 2 stays open on-chain while supernode justifies it in 1 epoch off-chain!
    target_end_slot = (round2_epoch + 2) * int(spec.SLOTS_PER_EPOCH) + 3
    while slot < target_end_slot:
        slot += 1
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(slot))
        blk = build_signed_block(spec, head_state, slot, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        blk_root = spec.hash_tree_root(blk.message)
        slot_roots[slot] = blk_root
        head_state = store.block_states[blk_root].copy()

        spec.on_supernode_fast_confirmation(fcr_store)
        _broadcast_unsampled_slot_attestations(spec, fcr_store, head_state, slot, blk_root, leaves)

        cur_epoch = int(spec.compute_epoch_at_slot(spec.Slot(slot)))
        # In Epoch (round2_epoch + 1) AND Epoch (round2_epoch + 2):
        # On-chain Round 2 has STILL NOT closed, yet supernode confirmed EVERY block in 1 slot!
        if cur_epoch >= round2_epoch + 1:
            assert int(head_state.current_ffg_round) == 2
            assert int(store.unrealized_justified_checkpoint.epoch) < round2_epoch
            assert int(fcr_store.supernode_justified_checkpoint.epoch) == round2_epoch
            assert fcr_store.confirmed_root == slot_roots[slot - 1], (
                f"FCR stalled at slot {slot} (epoch {cur_epoch}, round2_epoch={round2_epoch})"
            )


def test_adversarial_supernode_slashing_detection_and_weight_exclusion():
    """
    ADVERSARIAL SLASHING EVIDENCE TEST:
    Verify ``on_supernode_single_attestation`` detects and constructs valid
    on-chain ``AttesterSlashing`` proofs (passing BOTH ``on_attester_slashing``
    and ``process_attester_slashing``) for:
      1. Same-epoch LMD-GHOST equivocation (slot 2, two sibling blocks)
      2. FFG surround vote across stored ``round_evidence``
    And immediately zeros out the equivocator's vote weight from FCR!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()
    register_validator_pq_directly(spec, state, 0, activate_immediately=True)

    store, _, _ = _make_store_and_seen(spec, state)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    head_state = state.copy()

    # Build slot 1 and two sibling blocks at slot 2 (root2a vs root2b)
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(1))
    blk1 = build_signed_block(spec, head_state, 1, leaves, include_audited_attestations=False)
    spec.on_block(store, blk1)
    root1 = spec.hash_tree_root(blk1.message)
    state1 = store.block_states[root1].copy()

    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(2))
    blk2a = build_signed_block(spec, state1, 2, leaves, include_audited_attestations=False)
    spec.on_block(store, blk2a)
    root2a = spec.hash_tree_root(blk2a.message)
    state2a = store.block_states[root2a].copy()

    blk2b = _build_sibling_block(spec, state1, 2, leaves, graffiti_byte=0xBB)
    spec.on_block(store, blk2b)
    root2b = spec.hash_tree_root(blk2b.message)
    assert root2a != root2b

    # Pick validator from slot 2, committee 0
    c0 = list(spec.get_beacon_committee(state2a, spec.Slot(2), spec.CommitteeIndex(0)))
    equiv_v = int(c0[0])

    # Clause 1: Same-epoch equivocation (votes for root2a, then root2b in slot 2)
    data_a = _build_gossip_attestation_data(spec, store, state2a, slot=2, block_root=root2a)
    sig_a = sign_consensus_message_validator(
        spec, state2a, equiv_v, 0, data_a, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sa_a = spec.SingleAttestation(
        committee_index=spec.CommitteeIndex(0),
        attester_index=spec.ValidatorIndex(equiv_v),
        data=data_a,
        signature=sig_a,
    )
    assert spec.on_supernode_single_attestation(fcr_store, sa_a) is None
    assert spec.ValidatorIndex(equiv_v) in fcr_store.gossip_latest_messages

    data_b = _build_gossip_attestation_data(spec, store, state2a, slot=2, block_root=root2b)
    sig_b = sign_consensus_message_validator(
        spec, state2a, equiv_v, 0, data_b, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sa_b = spec.SingleAttestation(
        committee_index=spec.CommitteeIndex(0),
        attester_index=spec.ValidatorIndex(equiv_v),
        data=data_b,
        signature=sig_b,
    )
    slashing = spec.on_supernode_single_attestation(fcr_store, sa_b)
    assert slashing is not None
    assert spec.ValidatorIndex(equiv_v) in fcr_store.gossip_equivocating_indices

    # Equivocator weight MUST be immediately zeroed in supernode LMD-GHOST score
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(3))
    score_2a = spec.get_supernode_attestation_score(
        fcr_store, spec.get_node_for_root(root2a), state2a
    )
    assert int(score_2a) == 0

    # Returned AttesterSlashing MUST pass canonical fork-choice AND on-chain state transition!
    spec.on_attester_slashing(store, slashing)
    assert spec.ValidatorIndex(equiv_v) in store.equivocating_indices
    slash_state = state2a.copy()
    spec.process_attester_slashing(slash_state, slashing)
    assert slash_state.validators[equiv_v].slashed

    # Clause 3: Surround vote detection via round_evidence
    c1 = list(spec.get_beacon_committee(state2a, spec.Slot(2), spec.CommitteeIndex(1)))
    surr_v = int(c1[0])
    inner_data = spec.AttestationData(
        slot=spec.Slot(16),
        index=spec.CommitteeIndex(0),
        beacon_block_root=root2a,
        source=spec.Checkpoint(epoch=spec.Epoch(1), root=root1),
        target=spec.Checkpoint(epoch=spec.Epoch(2), root=root2a),
    )
    inner_sig = sign_consensus_message_validator(
        spec, state2a, surr_v, 2, inner_data, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    fcr_store.round_evidence[spec.ValidatorIndex(surr_v)] = {
        spec.Epoch(2): (inner_data, inner_sig)
    }

    # Advance chain to Epoch 3 (slots 3..24) so surr_v's Epoch 3 committee & checkpoints exist
    cur_state = state2a.copy()
    for s in range(3, 25):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, cur_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        cur_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    assigned = None
    for s in range(24, 32):
        for c_idx in range(int(spec.get_committee_count_per_slot(cur_state, spec.Epoch(3)))):
            if spec.ValidatorIndex(surr_v) in spec.get_beacon_committee(
                cur_state, spec.Slot(s), spec.CommitteeIndex(c_idx)
            ):
                assigned = (s, c_idx)
                break
        if assigned is not None:
            break
    assert assigned is not None
    surr_slot, surr_c = assigned
    for s in range(25, surr_slot + 1):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, cur_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        cur_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    head_r = spec.get_head(store).root
    outer_data = spec.AttestationData(
        slot=spec.Slot(surr_slot),
        index=spec.CommitteeIndex(0),
        beacon_block_root=head_r,
        source=spec.Checkpoint(
            epoch=spec.Epoch(0), root=spec.get_checkpoint_block(store, head_r, spec.Epoch(0))
        ),
        target=spec.Checkpoint(
            epoch=spec.Epoch(3), root=spec.get_checkpoint_block(store, head_r, spec.Epoch(3))
        ),
    )
    outer_sig = sign_consensus_message_validator(
        spec, cur_state, surr_v, 3, outer_data, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sa_outer = spec.SingleAttestation(
        committee_index=spec.CommitteeIndex(surr_c),
        attester_index=spec.ValidatorIndex(surr_v),
        data=outer_data,
        signature=outer_sig,
    )
    surr_slashing = spec.on_supernode_single_attestation(fcr_store, sa_outer)
    assert surr_slashing is not None
    assert spec.is_slashable_attestation_data(
        surr_slashing.attestation_2.data, surr_slashing.attestation_1.data
    ) or spec.is_slashable_attestation_data(
        surr_slashing.attestation_1.data, surr_slashing.attestation_2.data
    )
    assert spec.ValidatorIndex(surr_v) in fcr_store.gossip_equivocating_indices


def test_sampling_margin_s_gt_1_vs_s_eq_1_and_low_participation_defense():
    """
    Verify:
      1. ``compute_supernode_sampling_margin`` is strictly positive (scaling as
         ``sqrt(num_slots)``) when ``S > 1``, and collapses to ``0`` when ``S == 1``.
      2. ``compute_supernode_proposer_score`` equals full-slot 40% boost (NOT
         divided by ``S`` like lean-node ``compute_proposer_score``!).
      3. Under 50% offline partition (<2/3 participation), blocks DO NOT confirm.
    """
    spec = get_pq_das_spec(fork_epoch=0)
    leaves = LeafTracker()

    # S == 1 case (32 validators <= TARGET_AUDITED_ATTESTERS_PER_EPOCH=32 on minimal)
    state_s1 = make_pq_das_state(spec, num_validators=32)
    assert int(spec.get_committee_count_per_slot(state_s1, spec.Epoch(0))) == 1
    assert int(spec.compute_supernode_sampling_margin(state_s1, spec.Slot(1), spec.Slot(1))) == 0
    assert int(spec.compute_supernode_proposer_score(state_s1)) == int(
        spec.compute_proposer_score(state_s1)
    )

    # S == 2 case (64 validators -> S = 2)
    state_s2 = make_pq_das_state(spec, num_validators=64)
    assert int(spec.get_committee_count_per_slot(state_s2, spec.Epoch(0))) == 2
    # Supernode proposer score MUST be 2x lean-node proposer score (not divided by S!)
    assert int(spec.compute_supernode_proposer_score(state_s2)) == 2 * int(
        spec.compute_proposer_score(state_s2)
    )
    m1 = int(spec.compute_supernode_sampling_margin(state_s2, spec.Slot(1), spec.Slot(1)))
    m4 = int(spec.compute_supernode_sampling_margin(state_s2, spec.Slot(1), spec.Slot(4)))
    assert m1 > 0
    assert m4 == 2 * m1  # sqrt(4) == 2 * sqrt(1)

    # Low participation (50% offline across Epoch 0) MUST prevent confirmation
    store, _, _ = _make_store_and_seen(spec, state_s2)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    anchor_root = fcr_store.confirmed_root
    head_state = state_s2.copy()

    for s in range(1, 10):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        blk_root = spec.hash_tree_root(blk.message)
        head_state = store.block_states[blk_root].copy()

        spec.on_supernode_fast_confirmation(fcr_store)
        _broadcast_unsampled_slot_attestations(
            spec, fcr_store, head_state, s, blk_root, leaves, include_fraction=0.5
        )
        assert fcr_store.confirmed_root == anchor_root


def test_adversarial_gossip_rejection_empty_slot_discount_and_evidence_pruning():
    """
    Verify adversarial rejections in ``on_supernode_single_attestation``:
      - BLS downgrade signature on PQ-active validator rejected
      - Wrong committee_index rejected
      - Future-slot attestation rejected
    Also verify Gloas empty-slot support discount + bounded ``prune_supernode_evidence``.
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Activate PQ on a slot-1 committee-0 validator BEFORE initializing store
    c0_s1 = list(spec.get_beacon_committee(state, spec.Slot(1), spec.CommitteeIndex(0)))
    pq_v = int(c0_s1[0])
    register_validator_pq_directly(spec, state, pq_v, activate_immediately=True)

    store, _, _ = _make_store_and_seen(spec, state)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    head_state = state.copy()

    # Build slot 1, skip slot 2 (empty slot!), build slot 3
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(1))
    blk1 = build_signed_block(spec, head_state, 1, leaves, include_audited_attestations=False)
    spec.on_block(store, blk1)
    root1 = spec.hash_tree_root(blk1.message)
    state1 = store.block_states[root1].copy()

    data1 = _build_gossip_attestation_data(spec, store, state1, slot=1, block_root=root1)

    # 1. BLS downgrade attack on PQ-active validator MUST fail!
    bls_sig_for_pq = spec.ConsensusSignature(data=b"\x11" * 96)
    with pytest.raises(AssertionError):
        spec.on_supernode_single_attestation(
            fcr_store,
            spec.SingleAttestation(
                committee_index=spec.CommitteeIndex(0),
                attester_index=spec.ValidatorIndex(pq_v),
                data=data1,
                signature=bls_sig_for_pq,
            ),
        )

    # 2. Wrong committee index MUST fail!
    valid_pq_sig = sign_consensus_message_validator(
        spec, state1, pq_v, 0, data1, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    with pytest.raises(AssertionError):
        spec.on_supernode_single_attestation(
            fcr_store,
            spec.SingleAttestation(
                committee_index=spec.CommitteeIndex(1),  # wrong committee
                attester_index=spec.ValidatorIndex(pq_v),
                data=data1,
                signature=valid_pq_sig,
            ),
        )

    # 3. Future-slot attestation (slot 2 while store is at slot 1) MUST fail!
    data_future = _build_gossip_attestation_data(spec, store, state1, slot=2, block_root=root1)
    with pytest.raises(AssertionError):
        spec.on_supernode_single_attestation(
            fcr_store,
            spec.SingleAttestation(
                committee_index=spec.CommitteeIndex(0),
                attester_index=spec.ValidatorIndex(pq_v),
                data=data_future,
                signature=valid_pq_sig,
            ),
        )

    # 4. Empty-slot support discount: slot 2 is empty; slot 2 validators vote for parent root1
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(2))
    _broadcast_unsampled_slot_attestations(spec, fcr_store, state1, 2, root1, leaves)

    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(3))
    blk3 = build_signed_block(spec, state1, 3, leaves, include_audited_attestations=False)
    spec.on_block(store, blk3)
    root3 = spec.hash_tree_root(blk3.message)
    state3 = store.block_states[root3].copy()

    discount = spec.compute_supernode_empty_slot_support_discount(fcr_store, state3, root3)
    # 100% of slot 2 committee voted for parent root1 -> discount == 75% of slot 2 committee!
    slot2_weight = spec.compute_supernode_committee_weight_between_slots(
        store, state3, spec.Slot(2), spec.Slot(2)
    )
    assert int(discount) == int(slot2_weight) - int(slot2_weight) // 100 * int(
        spec.config.CONFIRMATION_BYZANTINE_THRESHOLD
    )

    # 5. Evidence pruning bounds epoch_evidence and round_evidence cleanly
    dummy_ev = (data1, valid_pq_sig)
    for ep in range(6):
        fcr_store.epoch_evidence[(spec.Epoch(ep), spec.ValidatorIndex(0))] = dummy_ev
    fcr_store.round_evidence[spec.ValidatorIndex(0)] = {
        spec.Epoch(ep): dummy_ev for ep in range(8)
    }
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(5 * 8))
    spec.prune_supernode_evidence(
        fcr_store, retain_epochs=spec.Uint64(2), retain_rounds=spec.Uint64(4)
    )
    assert all(ep >= 3 for ep, _ in fcr_store.epoch_evidence.keys())
    assert sorted(fcr_store.round_evidence[spec.ValidatorIndex(0)].keys()) == [4, 5, 6, 7]


def test_adversarial_cross_epoch_ffg_double_vote_caught_by_round_evidence():
    """
    ADVERSARIAL CLAUSE-2 FFG DOUBLE VOTE ACROSS DIFFERENT EPOCHS:
    In Epoch 0, validator ``v`` votes for Round 1 target ``(epoch=0, root=R_a)``.
    In Epoch 1 (a DIFFERENT epoch, so same-epoch equivocation does NOT apply!),
    validator ``v`` votes for a conflicting target root ``(epoch=0, root=R_b)``
    with the same ``target.epoch == 0``.
    ``on_supernode_single_attestation`` MUST catch it via ``round_evidence``,
    mark ``v`` equivocating, and return a valid on-chain ``AttesterSlashing``!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    store, _, _ = _make_store_and_seen(spec, state)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    head_state = state.copy()

    # Advance through Epoch 0 (slots 1..7) and into Epoch 1 (slots 8..15)
    for s in range(1, 16):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    # Pick validator v from slot 8, committee 0 (Epoch 1)
    c0_s8 = list(spec.get_beacon_committee(head_state, spec.Slot(8), spec.CommitteeIndex(0)))
    v = int(c0_s8[0])

    # Seed Epoch 0 round_evidence for v with a conflicting target.root (different from anchor_root)
    anchor_root = spec.get_checkpoint_block(store, spec.get_head(store).root, spec.Epoch(0))
    fake_conflicting_root = spec.Root(b"\xde" * 32)
    assert fake_conflicting_root != anchor_root
    prev_data = spec.AttestationData(
        slot=spec.Slot(1),
        index=spec.CommitteeIndex(0),
        beacon_block_root=fake_conflicting_root,
        source=head_state.current_justified_checkpoint,
        target=spec.Checkpoint(epoch=spec.Epoch(0), root=fake_conflicting_root),
    )
    prev_sig = sign_consensus_message_validator(
        spec, head_state, v, 0, prev_data, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    fcr_store.round_evidence[spec.ValidatorIndex(v)] = {spec.Epoch(0): (prev_data, prev_sig)}

    # Now in Epoch 1 (slot 8), v casts an attestation for canonical (target.epoch=0, root=anchor_root)
    head_r = spec.get_head(store).root
    slot8_root = spec.get_ancestor(
        store, spec.get_node_for_root(head_r), spec.Slot(8)
    ).root
    data_ep1 = _build_gossip_attestation_data(spec, store, head_state, slot=8, block_root=slot8_root)
    assert int(data_ep1.target.epoch) == 0 and data_ep1.target.root == anchor_root
    sig_ep1 = sign_consensus_message_validator(
        spec, head_state, v, 1, data_ep1, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    sa_ep1 = spec.SingleAttestation(
        committee_index=spec.CommitteeIndex(0),
        attester_index=spec.ValidatorIndex(v),
        data=data_ep1,
        signature=sig_ep1,
    )
    slashing = spec.on_supernode_single_attestation(fcr_store, sa_ep1)
    assert slashing is not None
    assert spec.ValidatorIndex(v) in fcr_store.gossip_equivocating_indices
    assert spec.is_slashable_attestation_data(
        slashing.attestation_1.data, slashing.attestation_2.data
    )
    # Verify on-chain slashing succeeds (both Epoch 0 and Epoch 1 signatures valid!)
    slash_state = head_state.copy()
    spec.process_attester_slashing(slash_state, slashing)
    assert slash_state.validators[v].slashed


def test_synchrony_loss_reverts_confirmed_root_to_finalized_at_epoch_boundary():
    """
    SAFETY UNDER SYNCHRONY BREAK:
    After blocks in Epoch 0 confirm under 100% honest unsampled gossip, simulate
    a sudden network outage / conflicting votes across Epoch 1 so that at the
    Epoch 2 boundary the recent confirmed chain fails reconfirmation.
    ``on_supernode_fast_confirmation`` MUST safely revert ``confirmed_root``
    back to ``store.finalized_checkpoint.root`` rather than keeping a stale
    unreconfirmed block confirmed.
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    store, _, _ = _make_store_and_seen(spec, state)
    fcr_store = spec.get_supernode_fast_confirmation_store(store)
    anchor_root = store.finalized_checkpoint.root
    head_state = state.copy()

    # Epoch 0 (slots 1..7) + slot 8: healthy 100% unsampled gossip -> confirms Block 7
    slot_roots = {}
    for s in range(1, 9):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        blk_root = spec.hash_tree_root(blk.message)
        slot_roots[s] = blk_root
        head_state = store.block_states[blk_root].copy()

        spec.on_supernode_fast_confirmation(fcr_store)
        if s <= 8:
            _broadcast_unsampled_slot_attestations(spec, fcr_store, head_state, s, blk_root, leaves)

    # Confirm Block 8 at slot 9
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(9))
    blk9 = build_signed_block(spec, head_state, 9, leaves, include_audited_attestations=False)
    spec.on_block(store, blk9)
    root9 = spec.hash_tree_root(blk9.message)
    head_state = store.block_states[root9].copy()
    spec.on_supernode_fast_confirmation(fcr_store)
    assert fcr_store.confirmed_root == slot_roots[8]

    # Sudden network outage for slots 9..15 (ZERO gossip votes for slots 9..15!)
    for s in range(10, 16):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()
        spec.on_supernode_fast_confirmation(fcr_store)

    # At Epoch 2 start (slot 16): slots 9..15 had 0 votes -> Block 8 support (8/64 = 12.5%)
    # fails reconfirmation -> confirmed_root MUST safely revert to finalized_checkpoint.root!
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(16))
    blk16 = build_signed_block(spec, head_state, 16, leaves, include_audited_attestations=False)
    spec.on_block(store, blk16)
    spec.on_supernode_fast_confirmation(fcr_store)
    assert fcr_store.confirmed_root == anchor_root

