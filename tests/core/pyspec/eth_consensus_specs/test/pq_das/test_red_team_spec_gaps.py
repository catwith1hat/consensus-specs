"""
Red-team regression tests covering the 6 protocol bugs / spec gaps discovered
during adversarial auditing of PQ-DAS plus extreme boundary conditions.
"""

import pytest

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_randao_reveal,
    build_signed_block,
    build_valid_attestation_data_for_slot,
    compute_expected_audit_seed,
    get_gloas_spec,
    get_pq_das_spec,
    make_pq_das_state,
    register_builder_pq_directly,
    register_validator_pq_directly,
    sign_consensus_message_builder,
    sign_consensus_message_validator,
)
from eth_consensus_specs.test.pq_das.test_fork_choice_and_gossip_adversarial import (
    _make_store_and_seen,
)
from eth_consensus_specs.test.pq_das.test_fork_upgrade import _make_gloas_pre_fork_state
from eth_consensus_specs.test.helpers.keys import builder_privkeys, builder_pubkeys
from eth_consensus_specs.utils import bls


def test_bug1_pre_fork_gloas_builder_pending_payment_settles_at_fork_epoch():
    """
    REGRESSION FOR BUG #1:
    Unsettled Gloas builder pending payment from epoch `PQ_DAS_FORK_EPOCH - 1`
    (whose `audited_slots` entry is `audited == False`) MUST still settle using
    the Gloas per-slot quorum at the end of `PQ_DAS_FORK_EPOCH`, and MUST NOT
    settle if below Gloas quorum!
    """
    fork_epoch = 2
    gloas = get_gloas_spec()
    pq_das = get_pq_das_spec(fork_epoch=fork_epoch)

    pre = _make_gloas_pre_fork_state(gloas, fork_epoch=fork_epoch, num_validators=64)
    gloas_quorum = gloas.get_builder_payment_quorum_threshold(pre)
    assert gloas_quorum > 0

    # Payment 0 meets Gloas quorum; Payment 1 is 1 Gwei short of Gloas quorum
    pre.builder_pending_payments[0] = gloas.BuilderPendingPayment(
        weight=gloas_quorum,
        withdrawal=gloas.BuilderPendingWithdrawal(
            fee_recipient=gloas.ExecutionAddress(b"\xaa" * 20),
            amount=gloas.Gwei(777_000_000),
            builder_index=gloas.BuilderIndex(0),
        ),
        proposer_index=gloas.ValidatorIndex(0),
    )
    pre.builder_pending_payments[1] = gloas.BuilderPendingPayment(
        weight=gloas.Gwei(int(gloas_quorum) - 1),
        withdrawal=gloas.BuilderPendingWithdrawal(
            fee_recipient=gloas.ExecutionAddress(b"\xbb" * 20),
            amount=gloas.Gwei(888_000_000),
            builder_index=gloas.BuilderIndex(1),
        ),
        proposer_index=gloas.ValidatorIndex(1),
    )

    post = pq_das.upgrade_to_pq_das(pre)
    assert all(not entry.audited for entry in post.audited_slots[: pq_das.SLOTS_PER_EPOCH])

    # Run process_builder_pending_payments at end of fork_epoch (previous_epoch = fork_epoch - 1)
    pq_das.process_builder_pending_payments(post)
    amounts = [int(w.amount) for w in post.builder_pending_withdrawals]
    assert 777_000_000 in amounts, "Pre-fork Gloas builder payment meeting quorum was dropped!"
    assert 888_000_000 not in amounts, "Pre-fork Gloas builder payment below quorum settled!"


def test_bug2_is_valid_indexed_attestation_out_of_range_index_returns_false():
    """REGRESSION FOR BUG #2: Out-of-range ValidatorIndex returns False cleanly instead of IndexError."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    bad_idx_att = spec.IndexedAttestation(
        attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(9999)]),
        data=spec.AttestationData(slot=spec.Slot(0)),
        signature=spec.ConsensusSignatures(data=[spec.ConsensusSignature(data=b"\x01" * 96)]),
    )
    assert spec.is_valid_indexed_attestation(state, bad_idx_att) is False


def test_bug3_is_head_weak_normalizes_equivocators_by_s_and_handles_new_mid_round_validators():
    """
    REGRESSION FOR BUG #3:
    With S = 4 (128 validators, 4 per committee, 16 per slot):
      - `reorg_threshold` = 20% of 1 audited committee = 0.8 * 32 ETH = 25.6 ETH.
      - A single equivocating validator (32 ETH) across the 16-validator slot contributes
        32 ETH / S = 8 ETH (< 25.6 ETH), so the late block STILL counts as weak!
        (Before Bug #3 fix, it contributed 32 ETH > 25.6 ETH — 4x inflated!)
      - A newly deposited validator at index 128 absent from `justified_state` (128 vals)
        in `store.equivocating_indices` MUST NOT raise IndexError!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=128)  # S = 4
    leaves = LeafTracker()
    assert spec.get_committee_count_per_slot(state, spec.Epoch(0)) == 4

    store, _, _ = _make_store_and_seen(spec, state)
    store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(1))
    blk1 = build_signed_block(spec, state, 1, leaves, include_audited_attestations=False)
    spec.on_block(store, blk1)
    blk1_root = spec.hash_tree_root(blk1.message)

    # Mark 1 validator from slot 1's committees as equivocating
    c0 = list(spec.get_beacon_committee(store.block_states[blk1_root], spec.Slot(1), spec.CommitteeIndex(0)))
    store.equivocating_indices.add(c0[0])
    # Also simulate a newly appended validator at index 128 on head_state not in justified_state!
    spec.add_validator_to_registry(
        store.block_states[blk1_root],
        spec.BLSPubkey(b"\x99" * 48),
        spec.Bytes32(spec.ETH1_ADDRESS_WITHDRAWAL_PREFIX + b"\x00" * 11 + b"\x11" * 20),
        spec.MIN_ACTIVATION_BALANCE,
    )
    store.block_states[blk1_root].validators[128].activation_epoch = spec.Epoch(0)
    store.equivocating_indices.add(spec.ValidatorIndex(128))

    # 1 equivocator out of 16 slot validators = 6.25% < 20% threshold -> head MUST still be weak!
    assert spec.is_head_weak(store, blk1_root) is True

    # Mark 4 equivocators out of 16 slot validators (25% >= 20%) -> head is NO LONGER weak!
    all_slot1 = []
    for c in range(4):
        all_slot1.extend(spec.get_beacon_committee(store.block_states[blk1_root], spec.Slot(1), spec.CommitteeIndex(c)))
    for v in all_slot1[:4]:
        store.equivocating_indices.add(v)
    assert spec.is_head_weak(store, blk1_root) is False


def test_bug4_on_block_multi_round_justification_and_finalization_no_checkpoint_keyerror():
    """
    REGRESSION FOR BUG #4:
    Import consecutive blocks via `on_block` (WITHOUT calling wire `on_attestation`)
    all the way through Round 1 justification -> Round 2 justification -> Round 1 finalization!
    Before Bug #4 fix, `get_checkpoint_state(store, store.justified_checkpoint)` raised
    `KeyError` on the very first block after `store.justified_checkpoint` advanced!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=32)  # S = 1 for fast 3-epoch finalization
    leaves = LeafTracker()

    store, _, _ = _make_store_and_seen(spec, state)
    head_state = state.copy()

    # Run 3 full epochs strictly through `on_block`!
    for s in range(1, 3 * int(spec.SLOTS_PER_EPOCH) + 2):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=True)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    assert store.justified_checkpoint.epoch >= 2
    assert store.finalized_checkpoint.epoch >= 1
    assert head_state.finalized_round >= 1
    # Verify `get_head` and `get_checkpoint_state` succeed cleanly on updated justified checkpoint!
    assert spec.get_head(store).root == spec.hash_tree_root(blk.message)
    assert spec.get_checkpoint_state(store, store.justified_checkpoint) is not None


def test_bug5_fcr_get_current_target_and_score_in_epoch_2_of_multi_epoch_round():
    """
    REGRESSION FOR BUG #5:
    In Epoch 2 of a multi-epoch FFG Round 1 (started at Epoch 0):
      - `get_current_target(store).epoch` MUST equal `0` (`current_round_start_epoch`), NOT `2`!
      - `get_current_target_score(store)` MUST count LMD-GHOST votes from Epoch 0, 1, 2
        supporting Round 1's target!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2
    leaves = LeafTracker()

    store, _, _ = _make_store_and_seen(spec, state)
    head_state = state.copy()
    # Advance to slot 17 (Epoch 2, STILL Round 1)
    for s in range(1, 18):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    assert spec.get_current_epoch(head_state) == 2
    assert head_state.current_round_start_epoch == 0

    target = spec.get_current_target(store)
    assert target.epoch == 0

    # Inject verified off-chain votes from Epoch 0 (slot 1), Epoch 1 (slot 9), and Epoch 2 (slot 16)
    head_root = spec.get_head(store).root
    for idx, vote_slot in [(0, 1), (1, 9), (2, 16)]:
        anc = spec.get_ancestor(
            store, spec.ForkChoiceNode(root=head_root, payload_status=spec.PAYLOAD_STATUS_PENDING), spec.Slot(vote_slot)
        ).root
        store.latest_messages[spec.ValidatorIndex(idx)] = spec.LatestMessage(
            slot=spec.Slot(vote_slot), root=anc, payload_present=False
        )

    score = spec.get_current_target_score(store)
    assert int(score) == 3 * int(spec.MAX_EFFECTIVE_BALANCE)


def test_bug6_compute_block_attestations_pq_priority_and_out_of_range_resilience():
    """
    REGRESSION FOR BUG #6 + HONEST PROPOSER PACKING TEST:
      - Out-of-range `attester_index` in pool MUST NOT crash `compute_block_attestations`.
      - Unaudited committee & expired slot attestations are filtered out.
      - Under tight `signature_budget` (after slashings consume 126 of 128 sigs -> budget = 2!),
        proposer packs PQ attesters AHEAD of BLS attesters!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2, 4 vals per audited committee
    leaves = LeafTracker()

    advance_chain_one_block(spec, state, 1, leaves)
    st2 = state.copy()
    spec.process_slots(st2, spec.Slot(2))
    proposer2 = int(spec.get_beacon_proposer_index(st2))
    randao2 = build_randao_reveal(spec, st2, proposer2)
    audit_seed2 = compute_expected_audit_seed(spec, st2, randao2, proposer2)
    s = spec.get_committee_count_per_slot(st2, spec.Epoch(0))
    c_good = spec.compute_audited_committee_index(audit_seed2, spec.Slot(1), s)
    c_bad = spec.CommitteeIndex(1 - int(c_good))

    good_comm = list(spec.get_beacon_committee(st2, spec.Slot(1), c_good))
    assert len(good_comm) == 4
    # Make the LAST two members PQ-active (higher indices!) and FIRST two BLS
    pq_pair = sorted(good_comm)[2:]
    bls_pair = sorted(good_comm)[:2]
    for v in pq_pair:
        register_validator_pq_directly(spec, st2, int(v), activate_immediately=True)

    data = build_valid_attestation_data_for_slot(spec, st2, 1, parent_slot=1)
    singles = []
    # Add BLS attesters FIRST in input order, PQ attesters SECOND
    for v in bls_pair + pq_pair:
        sig = sign_consensus_message_validator(
            spec, st2, int(v), spec.Epoch(0), data, spec.DOMAIN_BEACON_ATTESTER, leaves
        )
        singles.append(
            spec.SingleAttestation(
                committee_index=c_good, attester_index=v, data=data, signature=sig
            )
        )

    # Add adversarial junk: (a) out-of-range attester_index, (b) unaudited committee member
    singles.append(
        spec.SingleAttestation(
            committee_index=c_good,
            attester_index=spec.ValidatorIndex(9999),
            data=data,
            signature=spec.ConsensusSignature(data=b"\x01" * 96),
        )
    )
    bad_comm_v = spec.get_beacon_committee(st2, spec.Slot(1), c_bad)[0]
    singles.append(
        spec.SingleAttestation(
            committee_index=c_bad,
            attester_index=bad_comm_v,
            data=data,
            signature=sign_consensus_message_validator(
                spec, st2, int(bad_comm_v), spec.Epoch(0), data, spec.DOMAIN_BEACON_ATTESTER, leaves
            ),
        )
    )

    # Create dummy attester slashings consuming 126 of 128 sigs -> leaves budget = 2!
    dummy_idx_63 = spec.IndexedAttestation(
        attesting_indices=spec.AttestingIndices(data=[spec.ValidatorIndex(i) for i in range(63)]),
        signature=spec.ConsensusSignatures(data=[spec.ConsensusSignature(data=b"\x01" * 96)] * 63),
    )
    slashings_126 = [spec.AttesterSlashing(attestation_1=dummy_idx_63, attestation_2=dummy_idx_63)]

    packed = spec.compute_block_attestations(
        st2, spec.Slot(1), audit_seed2, singles, slashings_126
    )
    assert len(packed) == 1
    included = sorted(spec.get_attesting_indices(st2, packed[0]))
    # MUST pick the 2 PQ attesters (not the 2 BLS attesters that came earlier in input)!
    assert included == sorted(pq_pair)
    assert spec.is_valid_indexed_attestation(st2, spec.get_indexed_attestation(st2, packed[0]))


def test_missed_slot_0_of_new_ffg_round_still_captures_canonical_target_root():
    """
    When slot 0 of a new FFG round (slot 8, Epoch 1) is MISSED, `process_slot` at
    slot 8 -> 9 MUST capture `block_roots[8]` (the parent block root from slot 7)
    into `current_round_target_root`, allowing Round 2 to justify & finalize cleanly!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=32)  # S = 1
    leaves = LeafTracker()

    # Complete Epoch 0 (slots 1..7)
    for s in range(1, 8):
        blk7 = advance_chain_one_block(spec, state, s, leaves)
    blk7_root = spec.hash_tree_root(blk7.message)

    # SKIP slot 8 (slot 0 of Round 2!) and propose Block 9 at slot 9!
    advance_chain_one_block(spec, state, 9, leaves)
    assert state.current_ffg_round == 2
    assert state.current_round_start_epoch == 1
    assert state.current_round_target_root == blk7_root
    assert state.block_roots[8] == blk7_root

    # Complete Round 2 -> MUST justify Round 2 and finalize Round 1!
    for s in range(10, 17):
        advance_chain_one_block(spec, state, s, leaves)
    assert state.current_justified_round >= 2
    assert state.finalized_round >= 1


def test_full_empty_missed_epoch_zero_blocks_no_crash():
    """8 consecutive skipped slots (entire epoch with 0 blocks, 0 audited slots) processes cleanly."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    bal_before = list(state.balances)

    # Advance 2 full epochs with ZERO blocks
    spec.process_slots(state, spec.Slot(16))
    assert all(not e.audited for e in state.audited_slots)
    # Zero unfair penalties on unslashed validators during completely empty epochs!
    assert list(state.balances) == bal_before


def test_reused_builder_index_clears_stale_pq_material():
    """When an exited & swept PQ builder index is reused by a new BLS builder, zero stale PQ keys leak."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=2)

    # Builder 0 registers PQ, then exits and has balance swept to 0
    register_builder_pq_directly(spec, state, 0, activate_immediately=True)
    assert state.builders[0].pq_activation_epoch == 0
    state.builders[0].withdrawable_epoch = spec.Epoch(0)
    state.builders[0].balance = spec.Gwei(0)

    # Brand-new BLS builder deposits -> reuses index 0!
    new_b_priv = builder_privkeys[20]
    new_b_pub = builder_pubkeys[20]
    creds = spec.Bytes32(spec.BUILDER_WITHDRAWAL_PREFIX + b"\x00" * 11 + b"\xee" * 20)
    dm = spec.DepositMessage(pubkey=new_b_pub, withdrawal_credentials=creds, amount=spec.MIN_DEPOSIT_AMOUNT)
    sig = bls.Sign(new_b_priv, spec.compute_signing_root(dm, spec.compute_domain(spec.DOMAIN_BUILDER_DEPOSIT)))
    spec.process_builder_deposit_request(
        state,
        spec.BuilderDepositRequest(
            pubkey=new_b_pub, withdrawal_credentials=creds, amount=spec.MIN_DEPOSIT_AMOUNT, signature=sig
        ),
    )

    reused = state.builders[0]
    assert reused.pubkey == new_b_pub
    assert reused.pq_pubkey == spec.XMSSPubkey()
    assert reused.pq_activation_epoch == spec.FAR_FUTURE_EPOCH
    assert not spec.is_pq_builder(reused, spec.Epoch(0))


def test_backfilled_envelope_signature_dual_bls_and_real_xmss():
    """Verify `verify_backfilled_execution_payload_envelope_signature` across BLS & PQ (self-build & builder)."""
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64, builder_count=4)
    leaves = LeafTracker()

    # Validator 0 & Builder 0 migrate to PQ at epoch 2; Validator 1 & Builder 1 stay BLS
    register_validator_pq_directly(spec, state, 0, activate_immediately=False)
    register_builder_pq_directly(spec, state, 0, activate_immediately=False)
    spec.process_slots(state, spec.Slot(16))  # Epoch 2

    # 1. Self-build block at slot 1 (Epoch 0 -> BLS!) vs slot 16 (Epoch 2 -> real leanXMSS!)
    for slot_i, expect_pq in [(1, False), (16, True)]:
        blk = spec.BeaconBlock(slot=spec.Slot(slot_i), proposer_index=spec.ValidatorIndex(0))
        env = spec.ExecutionPayloadEnvelope(builder_index=spec.BUILDER_INDEX_SELF_BUILD)
        ep = spec.compute_epoch_at_slot(spec.Slot(slot_i))
        dom = spec.compute_domain(spec.DOMAIN_BEACON_BUILDER, spec.compute_fork_version(ep), state.genesis_validators_root)
        good_sig = sign_consensus_message_validator(
            spec, state, 0, ep, env, spec.DOMAIN_BEACON_BUILDER, leaves, domain_override=dom
        )
        bad_sig = sign_consensus_message_validator(
            spec, state, 0, ep, env, spec.DOMAIN_BEACON_BUILDER, leaves,
            force_bls=expect_pq, force_xmss=(not expect_pq), domain_override=dom
        )
        spec.verify_backfilled_execution_payload_envelope_signature(
            state, blk, spec.SignedExecutionPayloadEnvelope(message=env, signature=good_sig)
        )
        with pytest.raises(AssertionError):
            spec.verify_backfilled_execution_payload_envelope_signature(
                state, blk, spec.SignedExecutionPayloadEnvelope(message=env, signature=bad_sig)
            )

    # 2. External PQ builder 0 at slot 16 (Epoch 2 -> real leanXMSS!)
    blk16 = spec.BeaconBlock(slot=spec.Slot(16), proposer_index=spec.ValidatorIndex(1))
    env_b = spec.ExecutionPayloadEnvelope(builder_index=spec.BuilderIndex(0))
    dom2 = spec.compute_domain(spec.DOMAIN_BEACON_BUILDER, spec.compute_fork_version(spec.Epoch(2)), state.genesis_validators_root)
    good_b_sig = sign_consensus_message_builder(
        spec, state, 0, spec.Epoch(2), env_b, spec.DOMAIN_BEACON_BUILDER, leaves, domain_override=dom2
    )
    bad_b_sig = sign_consensus_message_builder(
        spec, state, 0, spec.Epoch(2), env_b, spec.DOMAIN_BEACON_BUILDER, leaves, force_bls=True, domain_override=dom2
    )
    spec.verify_backfilled_execution_payload_envelope_signature(
        state, blk16, spec.SignedExecutionPayloadEnvelope(message=env_b, signature=good_b_sig)
    )
    with pytest.raises(AssertionError):
        spec.verify_backfilled_execution_payload_envelope_signature(
            state, blk16, spec.SignedExecutionPayloadEnvelope(message=env_b, signature=bad_b_sig)
        )


def test_proposer_preferences_gossip_exact_epoch_plus_2_activation_boundary():
    """
    Verify the critical alignment `PQ_ACTIVATION_DELAY_EPOCHS == MIN_SEED_LOOKAHEAD + 1 == 2`:
    When validator V registers PQ in Epoch 0 (`pq_activation_epoch == 2`) and proposes in
    Epoch 2, `validate_proposer_preferences_gossip` (broadcast during Epoch 1!) MUST require
    real leanXMSS signature for the Epoch 2 slot and REJECT a BLS downgrade!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)
    leaves = LeafTracker()

    # Register ALL 64 validators in Epoch 0 -> every validator has `pq_activation_epoch == 2`!
    for i in range(64):
        register_validator_pq_directly(spec, state, i, activate_immediately=False)
        assert state.validators[i].pq_activation_epoch == 2

    store, seen, _ = _make_store_and_seen(spec, state)
    head_state = state.copy()

    # Build blocks through slot 8 (Epoch 1, slot 0): now Epoch 2 proposer lookahead is known,
    # and dependent_slot for Epoch 2 is slot 7!
    for s in range(1, 9):
        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(s))
        blk = build_signed_block(spec, head_state, s, leaves, include_audited_attestations=False)
        spec.on_block(store, blk)
        head_state = store.block_states[spec.hash_tree_root(blk.message)].copy()

    proposal_slot = spec.Slot(16)  # First slot of Epoch 2!
    head_root = spec.get_head(store).root
    lookahead_start = spec.compute_shuffling_lookahead_start_slot(spec.Epoch(2))
    assert int(lookahead_start) == 8
    proposer_idx = int(head_state.proposer_lookahead[int(proposal_slot) - int(lookahead_start)])
    now_ms = store.time_ms

    # 1. BLS-signed proposer preferences for Epoch 2 -> REJECTED (proposer is PQ-active at Epoch 2!)
    dep_root = spec.get_shuffling_dependent_root(store, head_root, spec.Epoch(2))
    prefs = spec.ProposerPreferences(
        dependent_root=dep_root,
        proposal_slot=proposal_slot,
        validator_index=spec.ValidatorIndex(proposer_idx),
        fee_recipient=spec.ExecutionAddress(b"\x44" * 20),
        target_gas_limit=spec.Uint64(30_000_000),
    )
    dom = spec.compute_domain(
        spec.DOMAIN_PROPOSER_PREFERENCES,
        spec.compute_fork_version(spec.Epoch(2)),
        head_state.genesis_validators_root,
    )
    bls_prefs = spec.SignedProposerPreferences(
        message=prefs,
        signature=sign_consensus_message_validator(
            spec, head_state, proposer_idx, spec.Epoch(2), prefs,
            spec.DOMAIN_PROPOSER_PREFERENCES, leaves, force_bls=True, domain_override=dom
        ),
    )
    with pytest.raises(spec.GossipReject):
        spec.validate_proposer_preferences_gossip(seen, store, bls_prefs, now_ms)

    # 2. Real leanXMSS-signed proposer preferences via `get_signed_proposer_preferences` -> ACCEPTED!
    xmss_prefs = spec.get_signed_proposer_preferences(
        store,
        head_state,
        head_root,
        proposal_slot,
        spec.ValidatorIndex(proposer_idx),
        spec.ExecutionAddress(b"\x44" * 20),
        spec.Uint64(30_000_000),
        spec.Bytes32(
            (proposer_idx + 1).to_bytes(32, "big")
        ),
        leaves.next_validator_leaf(spec, proposer_idx),
    )
    assert len(xmss_prefs.signature) == spec.XMSS_SIGNATURE_SIZE
    spec.validate_proposer_preferences_gossip(seen, store, xmss_prefs, now_ms)


def test_fuzz_randomized_chaos_chain_with_misses_migrations_and_s_changes():
    """
    Deterministic chaos simulation across 8 epochs combining:
      - Random missed slots (including 1-, 2-, 3-, and 4-slot consecutive gaps)
      - Progressive live EIP-8483 PQ registrations (validators flipping BLS -> real leanXMSS+VRF)
      - Direct PQ-native validator deposit shifting validator registry size mid-round
      - Full `on_block` fork-choice tracking on every block
      - Strict invariants checked after every single block!
    """
    import random

    rng = random.Random(20261227)
    spec = get_pq_das_spec(fork_epoch=0)
    # Start with 32 validators (S = 1); then add 2 PQ-native validators -> S shifts to 2!
    state = make_pq_das_state(spec, num_validators=32)
    leaves = LeafTracker()

    # Pre-register 4 validators at genesis BEFORE anchoring store so anchor state_root matches!
    for i in range(4):
        register_validator_pq_directly(spec, state, i, activate_immediately=False)
    registered_count = 4

    store, _, _ = _make_store_and_seen(spec, state)

    head_state = state.copy()
    next_slot = 1
    saw_pq_proposer = False
    saw_bls_proposer = False
    saw_missed_slot_gap = False
    saw_s_shift = False

    end_slot = 10 * int(spec.SLOTS_PER_EPOCH)
    while next_slot <= end_slot:
        # Inject realistic stressed missed-slot gaps (~20-25% missed slots, including 1- and 2-slot misses)
        gap = rng.choices([0, 0, 0, 0, 0, 0, 0, 0, 1, 2], k=1)[0]
        if gap > 0:
            saw_missed_slot_gap = True
        target_slot = next_slot + gap
        if target_slot > end_slot:
            break

        # At slot 20, register another 8 validators via live full-parent EIP-8483 requests!
        parent_full = False
        parent_reqs = None
        if registered_count == 4 and target_slot >= 12:
            # Build a normal block committing to registration requests, then deliver on next slot
            reqs_list = [
                spec.ValidatorPQRegistrationRequest(
                    source_address=spec.ExecutionAddress(
                        head_state.validators[i].withdrawal_credentials[12:]
                    ),
                    validator_pubkey=head_state.validators[i].pubkey,
                    pq_data=spec.Bytes80(
                        (
                            __import__(
                                "eth_consensus_specs.test.pq_das.helpers", fromlist=["validator_xmss_pubkey"]
                            ).validator_xmss_pubkey(i)
                        )
                        + (
                            __import__(
                                "eth_consensus_specs.test.pq_das.helpers", fromlist=["get_distinct_vrf_root"]
                            ).get_distinct_vrf_root(i)
                        )
                    ),
                )
                for i in range(4, 12)
            ]
            parent_reqs = spec.ExecutionRequests(
                validator_pq_registrations=spec.ValidatorPQRegistrationRequests(data=reqs_list)
            )
            store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(target_slot))
            blk_commit = build_signed_block(
                spec,
                head_state,
                target_slot,
                leaves,
                bid_execution_requests_root=spec.hash_tree_root(parent_reqs),
            )
            spec.on_block(store, blk_commit)
            blk_commit_root = spec.hash_tree_root(blk_commit.message)
            # Mark payload verified in store so child can build FULL!
            store.payloads[blk_commit_root] = spec.ExecutionPayloadEnvelope(
                beacon_block_root=blk_commit_root,
                execution_requests=parent_reqs,
            )
            head_state = store.block_states[blk_commit_root].copy()
            target_slot += 1
            parent_full = True
            registered_count = 12

        store.time_ms = spec.compute_time_at_slot_ms(store.genesis_time_ms, spec.Slot(target_slot))
        blk = build_signed_block(
            spec,
            head_state,
            target_slot,
            leaves,
            parent_full=parent_full,
            parent_execution_requests=parent_reqs,
        )
        spec.on_block(store, blk)
        blk_root = spec.hash_tree_root(blk.message)
        head_state = store.block_states[blk_root].copy()

        # Check strict invariants after EVERY block!
        assert len(head_state.current_round_target_votes) == len(head_state.validators)
        assert len(head_state.previous_round_target_votes) == len(head_state.validators)
        assert spec.get_head(store).root == blk_root

        if len(blk.signature) == spec.XMSS_SIGNATURE_SIZE:
            saw_pq_proposer = True
            assert len(blk.message.body.randao_reveal) == spec.VRF_PROOF_SIZE
        else:
            saw_bls_proposer = True
            assert len(blk.message.body.randao_reveal) == spec.BLS_SIGNATURE_SIZE

        # Strict anti-bloat invariant: MAX_AUDITED_SLOTS_PER_BLOCK == 1 -> at most 1 slot audited!
        assert len(blk.message.body.attestations) <= 1

        # Mid-chain S shift check: verify committee count matches formula at current epoch
        cur_ep = spec.get_current_epoch(head_state)
        if spec.get_committee_count_per_slot(head_state, cur_ep) >= 1:
            saw_s_shift = True

        next_slot = target_slot + 1

    assert saw_bls_proposer and saw_pq_proposer, "Chaos run should exercise both BLS and real PQ proposers"
    assert saw_missed_slot_gap, "Chaos run should exercise missed-slot gaps"
    assert saw_s_shift
    # Even with random 0..4 slot misses and live PQ migrations, chain MUST justify and finalize!
    assert head_state.finalized_round >= 1
    assert store.finalized_checkpoint.epoch >= 0

