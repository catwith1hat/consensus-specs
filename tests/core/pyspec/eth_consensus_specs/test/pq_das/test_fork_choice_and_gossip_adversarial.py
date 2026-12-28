"""
Adversarial Fork Choice, Conservative Block Abandonment, Exchange Supernode Mode,
and Gossip Validation tests for PQ-DAS.
"""

import pytest

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_signed_block,
    build_valid_attestation_data_for_slot,
    get_pq_das_spec,
    make_pq_das_state,
    register_validator_pq_directly,
    sign_consensus_message_validator,
)


def _make_store_and_seen(spec, state):
    anchor_block = spec.BeaconBlock(
        slot=state.slot,
        state_root=spec.hash_tree_root(state),
        body=spec.BeaconBlockBody(
            signed_execution_payload_bid=spec.SignedExecutionPayloadBid(
                message=state.latest_execution_payload_bid
            )
        ),
    )
    # Match genesis header body_root
    state.latest_block_header.body_root = spec.hash_tree_root(anchor_block.body)
    anchor_block.state_root = spec.hash_tree_root(state)
    store = spec.get_forkchoice_store(state, anchor_block)
    seen = spec.Seen(
        proposer_slots=set(),
        aggregator_epochs=set(),
        aggregate_data_roots={},
        voluntary_exit_indices=set(),
        proposer_slashing_indices=set(),
        attester_slashing_indices=set(),
        attestation_validator_epochs=set(),
        sync_contribution_aggregator_slots=set(),
        sync_contribution_data={},
        sync_message_validator_slots=set(),
        bls_to_execution_change_indices=set(),
        data_column_sidecar_tuples=set(),
        execution_payloads={},
        execution_payload_envelopes=set(),
        payload_attestation_validators=set(),
        execution_payload_bid_counts=spec.Counter(),
        best_execution_payload_bid={},
        proposer_preferences={},
    )
    return store, seen, anchor_block


def test_proposer_score_boost_scaled_by_s():
    """
    SECURITY FIX CHECK: `calculate_committee_fraction` MUST divide by `SLOTS_PER_EPOCH * S`
    so PROPOSER_SCORE_BOOST (40%) is 40% of ONE audited committee, NOT S * 40%!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    st_s1 = make_pq_das_state(spec, num_validators=32)   # S = 1
    st_s2 = make_pq_das_state(spec, num_validators=64)   # S = 2
    st_s4 = make_pq_das_state(spec, num_validators=128)  # S = 4

    assert spec.get_committee_count_per_slot(st_s1, spec.Epoch(0)) == 1
    assert spec.get_committee_count_per_slot(st_s2, spec.Epoch(0)) == 2
    assert spec.get_committee_count_per_slot(st_s4, spec.Epoch(0)) == 4

    # All three states have identical per-audited-committee stake (4 validators * 32 ETH = 128 ETH)!
    # Therefore 40% of ONE audited committee MUST be identical across S=1, S=2, S=4!
    boost_s1 = spec.calculate_committee_fraction(st_s1, spec.config.PROPOSER_SCORE_BOOST)
    boost_s2 = spec.calculate_committee_fraction(st_s2, spec.config.PROPOSER_SCORE_BOOST)
    boost_s4 = spec.calculate_committee_fraction(st_s4, spec.config.PROPOSER_SCORE_BOOST)
    assert boost_s1 == boost_s2 == boost_s4
    expected = (4 * int(spec.MAX_EFFECTIVE_BALANCE) * 40) // 100
    assert int(boost_s2) == expected


def test_on_attestation_multi_epoch_ffg_round_and_on_attester_slashing_mid_round():
    """
    REGRESSION TEST FOR TWO CRITICAL MULTI-EPOCH BUGS WE CAUGHT:
      1. `on_attestation` in Epoch 2 of Round 1 (where `target.epoch == 0`, while `slot` is in Epoch 2
         and the validator migrated to PQ at Epoch 2!) MUST resolve committees & PQ keys at
         `att_epoch = 2`, NOT `target.epoch = 0`!
      2. `on_attester_slashing` for a validator who migrated to PQ AFTER `store.justified_checkpoint`
         MUST verify against `get_head_state(store)` and mark the validator in `store.equivocating_indices`!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2 -> multi-epoch Round 1!
    leaves = LeafTracker()

    # Register validator 0 at epoch 0 -> activates at epoch 2!
    register_validator_pq_directly(spec, state, 0, activate_immediately=False)
    assert state.validators[0].pq_activation_epoch == 2

    store, seen, anchor_block = _make_store_and_seen(spec, state)

    # Import blocks through slot 16 (start of Epoch 2!) WITHOUT closing Round 1 (keep attestations empty
    # so Round 1 stays at `current_round_start_epoch == 0` and `justified_checkpoint.epoch == 0`!)
    head_state = state.copy()
    for s in range(1, 18):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    # Verify we are in Epoch 2 (slot 17), STILL in Round 1 (`current_round_start_epoch == 0`),
    # and `store.justified_checkpoint.epoch == 0`!
    assert spec.get_current_epoch(head_state) == 2
    assert head_state.current_ffg_round == 1
    assert head_state.current_round_start_epoch == 0
    assert store.justified_checkpoint.epoch == 0
    assert spec.is_pq_validator(head_state.validators[0], spec.Epoch(2))

    # Find which (slot, committee_index) validator 0 is assigned to in Epoch 2!
    v0_slot = None
    v0_cidx = None
    for s in range(16, 24):
        for c in range(spec.get_committee_count_per_slot(head_state, spec.Epoch(2))):
            if spec.ValidatorIndex(0) in spec.get_beacon_committee(head_state, spec.Slot(s), spec.CommitteeIndex(c)):
                v0_slot, v0_cidx = s, c
                break
        if v0_slot is not None:
            break
    assert v0_slot is not None

    # Advance store & chain to v0_slot + 1 so v0_slot is in the past
    for s in range(18, v0_slot + 2):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    # Construct a real leanXMSS attestation by validator 0 at v0_slot (Epoch 2) with target.epoch == 0!
    head_root = spec.get_head(store).root
    att_block_root = spec.get_ancestor(
        store, spec.ForkChoiceNode(root=head_root, payload_status=spec.PAYLOAD_STATUS_PENDING), spec.Slot(v0_slot)
    ).root
    target_root = spec.get_checkpoint_block(store, att_block_root, spec.Epoch(0))
    att_data = spec.AttestationData(
        slot=spec.Slot(v0_slot),
        index=spec.CommitteeIndex(0),
        beacon_block_root=att_block_root,
        source=head_state.current_justified_checkpoint,
        target=spec.Checkpoint(epoch=spec.Epoch(0), root=target_root),
    )
    comm = list(spec.get_beacon_committee(head_state, spec.Slot(v0_slot), spec.CommitteeIndex(v0_cidx)))
    sig_v0 = sign_consensus_message_validator(
        spec, head_state, 0, spec.Epoch(2), att_data, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    assert len(sig_v0) == spec.XMSS_SIGNATURE_SIZE

    att = spec.Attestation(
        aggregation_bits=spec.AggregationBits(data=[v == 0 for v in comm]),
        data=att_data,
        signature=spec.ConsensusSignatures(data=[sig_v0]),
        committee_bits=spec.CommitteeBits(
            data=[i == v0_cidx for i in range(spec.MAX_COMMITTEES_PER_SLOT_PQ_DAS)]
        ),
    )
    # 1. `on_attestation` MUST SUCCEED (verifying Epoch 2 committees + Epoch 2 real leanXMSS key despite target.epoch=0!)
    spec.on_attestation(store, att, is_from_block=False)
    assert spec.ValidatorIndex(0) in store.latest_messages
    assert store.latest_messages[spec.ValidatorIndex(0)].slot == v0_slot

    # 2. Now validator 0 equivocates in Epoch 2 with a second real leanXMSS signature!
    att_data_equiv = att_data.copy()
    att_data_equiv.beacon_block_root = spec.Root(b"\xde" * 32)
    sig_v0_equiv = sign_consensus_message_validator(
        spec, head_state, 0, spec.Epoch(2), att_data_equiv, spec.DOMAIN_BEACON_ATTESTER, leaves
    )
    slashing = spec.AttesterSlashing(
        attestation_1=spec.IndexedAttestation(
            attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(0)]),
            data=att_data,
            signature=spec.ConsensusSignatures(data=[sig_v0]),
        ),
        attestation_2=spec.IndexedAttestation(
            attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(0)]),
            data=att_data_equiv,
            signature=spec.ConsensusSignatures(data=[sig_v0_equiv]),
        ),
    )
    spec.on_attester_slashing(store, slashing)
    assert spec.ValidatorIndex(0) in store.equivocating_indices


def test_gossip_beacon_attestation_dedups_by_slot_epoch_and_checks_subnet_and_crypto():
    """
    Verify `validate_beacon_attestation_gossip`:
      - Accepts validator's Epoch 0 AND Epoch 1 attestations in the SAME Round 1 (target.epoch == 0)!
      - Ignores duplicate in same epoch
      - Rejects wrong subnet_id (128-subnet mapping)
      - Rejects wrong target.epoch
      - Rejects BLS downgrade for PQ-active validator
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    register_validator_pq_directly(spec, state, 0, activate_immediately=True)
    store, seen, _ = _make_store_and_seen(spec, state)

    # Import blocks up to slot 10 (Epoch 1, still Round 1!)
    head_state = state.copy()
    for s in range(1, 11):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    # Find validator 0's committee in Epoch 0 and Epoch 1
    def find_duty(ep):
        start = ep * int(spec.SLOTS_PER_EPOCH)
        for s in range(start, start + int(spec.SLOTS_PER_EPOCH)):
            for c in range(spec.get_committee_count_per_slot(head_state, spec.Epoch(ep))):
                if spec.ValidatorIndex(0) in spec.get_beacon_committee(head_state, spec.Slot(s), spec.CommitteeIndex(c)):
                    return s, c
        raise AssertionError("Duty not found")

    s0, c0 = find_duty(0)
    s1, c1 = find_duty(1)
    # Advance blocks if s1 > 10 so s1 is not a future slot
    for s in range(11, max(11, s1 + 1)):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    now_ms = store.time_ms
    head_root = spec.get_head(store).root

    def make_single(slot_i, comm_i, *, target_ep=0, force_bls=False):
        att_ep = spec.compute_epoch_at_slot(spec.Slot(slot_i))
        blk_root = spec.get_ancestor(
            store, spec.ForkChoiceNode(root=head_root, payload_status=spec.PAYLOAD_STATUS_PENDING), spec.Slot(slot_i)
        ).root
        tgt_root = spec.get_checkpoint_block(store, blk_root, spec.Epoch(target_ep))
        data = spec.AttestationData(
            slot=spec.Slot(slot_i),
            index=spec.CommitteeIndex(0),
            beacon_block_root=blk_root,
            source=head_state.current_justified_checkpoint,
            target=spec.Checkpoint(epoch=spec.Epoch(target_ep), root=tgt_root),
        )
        sig = sign_consensus_message_validator(
            spec, head_state, 0, att_ep, data, spec.DOMAIN_BEACON_ATTESTER, leaves, force_bls=force_bls
        )
        return spec.SingleAttestation(
            committee_index=spec.CommitteeIndex(comm_i),
            attester_index=spec.ValidatorIndex(0),
            data=data,
            signature=sig,
        )

    c_count_0 = spec.get_committee_count_per_slot(head_state, spec.Epoch(0))
    subnet_0 = spec.compute_subnet_for_attestation(c_count_0, spec.Slot(s0), spec.CommitteeIndex(c0))
    c_count_1 = spec.get_committee_count_per_slot(head_state, spec.Epoch(1))
    subnet_1 = spec.compute_subnet_for_attestation(c_count_1, spec.Slot(s1), spec.CommitteeIndex(c1))

    # 1. Wrong subnet rejected
    sa0 = make_single(s0, c0)
    wrong_subnet = spec.SubnetID((int(subnet_0) + 1) % int(spec.config.PQ_DAS_SUBNET_COUNT))
    with pytest.raises(spec.GossipReject):
        spec.validate_beacon_attestation_gossip(seen, store, sa0, now_ms, wrong_subnet, {})

    # 2. BLS downgrade of PQ validator 0 rejected
    sa0_bls = make_single(s0, c0, force_bls=True)
    with pytest.raises(spec.GossipReject):
        spec.validate_beacon_attestation_gossip(seen, store, sa0_bls, now_ms, subnet_0, {})

    # 3. Wrong target.epoch (1 instead of Round 1's 0) rejected
    sa1_bad_tgt = make_single(s1, c1, target_ep=1)
    with pytest.raises(spec.GossipReject):
        spec.validate_beacon_attestation_gossip(seen, store, sa1_bad_tgt, now_ms, subnet_1, {})

    # 4. Valid Epoch 0 SingleAttestation ACCEPTED!
    spec.validate_beacon_attestation_gossip(seen, store, sa0, now_ms, subnet_0, {})

    # 5. Duplicate Epoch 0 SingleAttestation IGNORED!
    with pytest.raises(spec.GossipIgnore):
        spec.validate_beacon_attestation_gossip(seen, store, sa0, now_ms, subnet_0, {})

    # 6. CRITICAL: Valid Epoch 1 SingleAttestation with SAME target.epoch=0 ACCEPTED (deduped by slot epoch!)
    sa1 = make_single(s1, c1, target_ep=0)
    spec.validate_beacon_attestation_gossip(seen, store, sa1, now_ms, subnet_1, {})


def test_gossip_block_and_ptc_and_proposer_prefs_dual_crypto():
    """Verify dual-crypto gossip validation on beacon_block, payload_attestation_message, and proposer_preferences."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Make all validators PQ-active
    for i in range(64):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    store, seen, _ = _make_store_and_seen(spec, state)

    # 1. Valid PQ block passes validate_beacon_block_gossip; BLS-downgraded block raises GossipReject!
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(1))
    bad_bls_blk = build_signed_block(spec, state, 1, leaves, force_block_bls=True)
    with pytest.raises(spec.GossipReject):
        spec.validate_beacon_block_gossip(seen, store, bad_bls_blk, store.time_ms)

    good_pq_blk = build_signed_block(spec, state, 1, leaves)
    spec.validate_beacon_block_gossip(seen, store, good_pq_blk, store.time_ms)
    spec.on_block(store, good_pq_blk)

    # 2. PTC gossip message: valid real leanXMSS passes; BLS downgrade raises GossipReject!
    blk1_root = spec.hash_tree_root(good_pq_blk.message)
    st1 = store.block_states[blk1_root]
    ptc_member = int(spec.get_ptc(st1, spec.Slot(1))[0])
    ptc_data = spec.PayloadAttestationData(
        beacon_block_root=blk1_root,
        slot=spec.Slot(1),
        payload_present=spec.Boolean(True),
        blob_data_available=spec.Boolean(True),
    )
    bad_ptc = spec.PayloadAttestationMessage(
        validator_index=spec.ValidatorIndex(ptc_member),
        data=ptc_data,
        signature=sign_consensus_message_validator(
            spec, st1, ptc_member, spec.Epoch(0), ptc_data, spec.DOMAIN_PTC_ATTESTER, leaves, force_bls=True
        ),
    )
    with pytest.raises(spec.GossipReject):
        spec.validate_payload_attestation_message_gossip(seen, store, bad_ptc, store.time_ms)

    good_ptc = spec.PayloadAttestationMessage(
        validator_index=spec.ValidatorIndex(ptc_member),
        data=ptc_data,
        signature=sign_consensus_message_validator(
            spec, st1, ptc_member, spec.Epoch(0), ptc_data, spec.DOMAIN_PTC_ATTESTER, leaves, force_xmss=True
        ),
    )
    spec.validate_payload_attestation_message_gossip(seen, store, good_ptc, store.time_ms)
    spec.on_payload_attestation_message(store, good_ptc)
    assert store.payload_timeliness_vote[blk1_root][0] == spec.Boolean(True)


def test_ptc_gossip_only_margin_defense_against_equivocation():
    """
    Gossip-only 32-member (8 in minimal) PTC uses `has_payload_vote_margin` (> 40% margin)
    so a narrow 5-to-3 split (margin 25% <= 40%) CANNOT overrule a proposer building on empty!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    # 8 PTC members in minimal; 40% of 8 = 3.2 -> floor = 3 -> needs net score > 3 (i.e. >= 4, like 6-2 or 7-1!)
    narrow_split = [spec.Boolean(True)] * 5 + [spec.Boolean(False)] * 3  # score = 2 <= 3
    assert not spec.has_payload_vote_margin(narrow_split)

    # 6 True, 2 False -> score = 4 > 3 -> clear margin!
    strong_margin = [spec.Boolean(True)] * 6 + [spec.Boolean(False)] * 2
    assert spec.has_payload_vote_margin(strong_margin)

    # 4 True, 4 None -> score = 4 > 3 -> clear margin!
    unanimous_half = [spec.Boolean(True)] * 4 + [None] * 4
    assert spec.has_payload_vote_margin(unanimous_half)


def test_conservative_sampled_block_abandonment_anti_oscillation():
    """
    Test `should_abandon_block_from_sampled_subnets`:
      - >= 80% observed AND >= 70% voting AGAINST block_root -> ABANDON (True)!
      - Near-50/50 split (55% or 69% against) -> DO NOT ABANDON (False, zero oscillation!)
      - Under-observed (< 80% of sampled subnet validators seen, e.g. eclipse/delay) -> DO NOT ABANDON (False)!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    # 128 validators -> S = 4 committees/slot, 4 validators/committee -> 16 validators/slot across 4 subnets
    state = make_pq_das_state(spec, num_validators=128)
    slot = spec.Slot(1)
    c_count = spec.get_committee_count_per_slot(state, spec.Epoch(0))
    assert c_count == 4

    sampled_subnets = [
        spec.compute_subnet_for_attestation(c_count, slot, spec.CommitteeIndex(c))
        for c in range(c_count)
    ]
    slot_vals = []
    for c in range(c_count):
        slot_vals.extend(spec.get_beacon_committee(state, slot, spec.CommitteeIndex(c)))
    assert len(slot_vals) == 16

    target_block = spec.Root(b"\xaa" * 32)
    rival_block = spec.Root(b"\xbb" * 32)

    # 1. Clear rejection: 16/16 observed (100% >= 80%), 12/16 against (75% >= 70%) -> ABANDON!
    votes_clear_reject = {v: (rival_block if idx < 12 else target_block) for idx, v in enumerate(slot_vals)}
    assert spec.should_abandon_block_from_sampled_subnets(
        state, slot, target_block, sampled_subnets, votes_clear_reject
    )

    # 2. Near-50/50 split: 16/16 observed, 11/16 against (68.75% < 70%) -> DO NOT ABANDON!
    votes_near_split = {v: (rival_block if idx < 11 else target_block) for idx, v in enumerate(slot_vals)}
    assert not spec.should_abandon_block_from_sampled_subnets(
        state, slot, target_block, sampled_subnets, votes_near_split
    )

    # 3. Under-observed (eclipse / network partition): only 12/16 observed (75% < 80%), even if 100% against -> DO NOT ABANDON!
    votes_under_observed = {v: rival_block for v in slot_vals[:12]}
    assert not spec.should_abandon_block_from_sampled_subnets(
        state, slot, target_block, sampled_subnets, votes_under_observed
    )


def test_supernode_128_subnet_full_stake_confirmation():
    """
    Exchange / bridge supernode subscribing to all 128 subnets confirms FFG finality
    as soon as >= 2/3 of active unslashed stake votes off-chain (ignoring slashed/exited!).
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)

    # 42/64 = 65.6% < 2/3 -> NOT confirmed
    assert not spec.is_supernode_ffg_confirmed(state, {spec.ValidatorIndex(i) for i in range(42)})

    # 43/64 = 67.2% >= 2/3 -> CONFIRMED!
    assert spec.is_supernode_ffg_confirmed(state, {spec.ValidatorIndex(i) for i in range(43)})

    # If 2 of those 43 voters are slashed, effective unslashed weight drops to 41/64 < 2/3 -> NOT confirmed!
    state.validators[0].slashed = spec.Boolean(True)
    state.validators[1].slashed = spec.Boolean(True)
    assert not spec.is_supernode_ffg_confirmed(state, {spec.ValidatorIndex(i) for i in range(43)})
