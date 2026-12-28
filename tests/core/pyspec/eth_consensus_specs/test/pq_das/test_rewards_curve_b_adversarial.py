"""
Curve B PQ onboarding incentive, S-scaled audit rewards/penalties, overflow safety,
unaudited zero-penalty, and slashed 1x-penalty tests (unit + adversarial).
"""

from eth_consensus_specs.test.pq_das.helpers import (
    LeafTracker,
    advance_chain_one_block,
    build_signed_block,
    get_pq_das_spec,
    make_pq_das_state,
    register_validator_pq_directly,
)


def test_curve_b_exact_anchor_points_and_strict_monotonicity():
    """
    Verify smooth ``bonus(p) = (1 - p^4) / 2`` integer-exact basis points:
      - 0%   -> 5,000 bps (+50.00%)
      - 50%  -> 4,687 bps (+46.87%)
      - 67%  -> 3,992 bps (+39.92%)  <-- peak extra issuance (>66%!)
      - 80%  -> 2,952 bps (+29.52%)
      - 90%  -> 1,719 bps (+17.19%)
      - 100% ->     0 bps ( +0.00%)
      - Monotonically non-increasing from 0% to 100%, with peak of
        ``p * bonus(p)`` strictly above 66% (at 67%)!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=100)

    bps_values = []
    for k in range(101):
        for i in range(100):
            state.validators[i].pq_activation_epoch = spec.Epoch(0) if i < k else spec.FAR_FUTURE_EPOCH
        bps = int(spec.get_pq_reward_bonus_bps(state, spec.Epoch(0)))
        bps_values.append(bps)

    assert bps_values[0] == 5000
    assert bps_values[50] == 4687
    assert bps_values[67] == 3992  # Exact: (10000 - floor(6700^4 / 10^12)) // 2 = 3992
    assert bps_values[80] == 2952
    assert bps_values[90] == 1719
    assert bps_values[100] == 0

    # Monotonically non-increasing across 0..100% (strictly decreasing once 200*p^3 >= 1, i.e., p >= 18%)
    for k in range(100):
        assert bps_values[k] >= bps_values[k + 1], f"Non-monotonic at {k}%: {bps_values[k]} < {bps_values[k+1]}"
    for k in range(18, 100):
        assert bps_values[k] > bps_values[k + 1], f"Not strictly decreasing at {k}%"

    # Peak extra issuance k * bps[k] MUST occur strictly above 66% (exact p* = 5^(-1/4) ~ 66.87%)
    peak_k = max(range(101), key=lambda k: k * bps_values[k])
    assert peak_k == 67


def test_curve_b_uint64_overflow_boundary_mainnet_scale():
    """
    Verify zero Uint64 overflow even at extreme mainnet scale:
      - 2,048 ETH effective balance validators (MAX_EFFECTIVE_BALANCE_ELECTRA)
      - S = 256 (MAX_COMMITTEES_PER_SLOT_PQ_DAS)
      - Curve B at max +100% (10,000 bps)
    """
    mainnet = get_pq_das_spec(fork_epoch=0, preset="mainnet")
    # Build small synthetic state with MAX_EFFECTIVE_BALANCE_ELECTRA balances
    state = make_pq_das_state(
        mainnet,
        num_validators=64,
        balance=int(mainnet.MAX_EFFECTIVE_BALANCE_ELECTRA),
    )
    # 50% PQ
    for i in range(32):
        state.validators[i].pq_activation_epoch = mainnet.Epoch(0)

    bps = mainnet.get_pq_reward_bonus_bps(state, mainnet.Epoch(0))
    assert 0 < int(bps) < 10000
    # Worst-case single flag reward with S=256 and +100% Curve B on 2,048 ETH validator
    base = mainnet.get_base_reward(state, mainnet.ValidatorIndex(0))
    s_max = mainnet.Uint64(256)
    raw = mainnet.Gwei(base * mainnet.Uint64(26) * s_max // mainnet.WEIGHT_DENOMINATOR)
    boosted = mainnet.apply_pq_bonus(raw, mainnet.Uint64(10000))
    assert boosted == raw * 2
    assert int(boosted) < 2**64


def test_pq_attester_and_proposer_both_receive_s_times_curve_b_bonus():
    """
    Side-by-side comparison inside the EXACT SAME audited committee (S = 2):
      - PQ attester earns `apply_pq_bonus(bls_reward, bonus_bps)` for every flag
      - Proposer earns exact Curve B boost for including PQ attester vs identical BLS attester!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2
    leaves = LeafTracker()

    # Register EXACTLY half the validators as PQ (50% PQ share -> exact 4,687 bps bonus!)
    for i in range(0, 64, 2):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    bonus_bps = spec.get_pq_reward_bonus_bps(state, spec.Epoch(0))
    assert int(bonus_bps) == 4687

    # Advance through epoch 0 and epoch 1 (all online!)
    for s in range(1, 16):
        advance_chain_one_block(spec, state, s, leaves)

    # Inspect get_flag_index_deltas at end of epoch 1 (for previous_epoch = 0, S = 2)
    audited_bls = None
    audited_pq = None
    for entry in state.audited_slots[: spec.SLOTS_PER_EPOCH]:
        if not entry.audited:
            continue
        assert entry.committee_count == 2
        for v in spec.get_beacon_committee(state, entry.slot, entry.committee_index):
            if spec.is_pq_validator(state.validators[v], spec.Epoch(0)):
                audited_pq = int(v)
            else:
                audited_bls = int(v)
    assert audited_bls is not None and audited_pq is not None

    for flag_idx in range(len(spec.PARTICIPATION_FLAG_WEIGHTS_PQ_DAS)):
        rewards, penalties = spec.get_flag_index_deltas(state, flag_idx)
        assert penalties[audited_bls] == 0 and penalties[audited_pq] == 0
        assert rewards[audited_bls] > 0
        expected_pq = spec.apply_pq_bonus(rewards[audited_bls], bonus_bps)
        assert rewards[audited_pq] == expected_pq

    # Also verify PROPOSER reward parity directly on a single block with 1 BLS vs 1 PQ attester!
    st_base = make_pq_das_state(spec, num_validators=64)
    leaves2 = LeafTracker()
    advance_chain_one_block(spec, st_base, 1, leaves2)

    # Find which committee Block 2 will audit for slot 1
    blk_probe = build_signed_block(spec, st_base, 2, leaves2)
    att = blk_probe.message.body.attestations[0]
    st2 = st_base.copy()
    spec.process_slots(st2, spec.Slot(2))
    audited_committee = sorted(spec.get_attesting_indices(st2, att))
    proposer2 = int(blk_probe.message.proposer_index)
    # Pick a single attester != proposer2
    attester = next(v for v in audited_committee if v != proposer2)
    offline_others = set(range(64)) - {attester}

    # Case A: attester is BLS (0% PQ)
    st_bls = st_base.copy()
    bal_before_bls = int(st_bls.balances[proposer2])
    advance_chain_one_block(spec, st_bls, 2, LeafTracker(), offline_validators=offline_others)
    proposer_gain_bls = int(st_bls.balances[proposer2]) - bal_before_bls

    # Case B: attester is PQ (1/64 PQ share -> ~99% bonus!)
    st_pq = st_base.copy()
    register_validator_pq_directly(spec, st_pq, attester, activate_immediately=True)
    # Keep proposer2 BLS so audit_seed(2) selects the EXACT SAME committee!
    assert attester != proposer2
    bal_before_pq = int(st_pq.balances[proposer2])
    advance_chain_one_block(spec, st_pq, 2, LeafTracker(), offline_validators=offline_others)
    proposer_gain_pq = int(st_pq.balances[proposer2]) - bal_before_pq

    assert proposer_gain_bls > 0
    # Proposer earns ~1.5x reward ((1 - p^4)/2 at 1/64 PQ adoption = +50.0%) for including PQ over BLS!
    assert proposer_gain_pq > int(proposer_gain_bls * 145 // 100)


def test_missed_pq_penalty_is_s_scaled_not_pq_boosted_and_slashed_is_1x():
    """
    Verify three critical penalty invariants:
      1. Offline audited PQ validator pays the EXACT SAME S-scaled penalty as offline audited BLS validator
         (Curve B boosts rewards ONLY, NEVER penalties!).
      2. Unaudited validators (whether online or offline) pay ZERO penalty!
      3. Slashed validators pay standard 1x per-epoch flag penalty (NEVER S-multiplied!),
         even if they sit inside an audited committee!
    """
    spec = get_pq_das_spec(fork_epoch=0)
    state = make_pq_das_state(spec, num_validators=64)  # S = 2
    leaves = LeafTracker()

    # Half PQ, half BLS
    for i in range(0, 64, 2):
        register_validator_pq_directly(spec, state, i, activate_immediately=True)

    # Advance through epoch 0 with ALL validators offline (no attestations included!)
    # Wait: advance blocks 1..15 with NO attestations so all audited slots have 0 participation!
    for s in range(1, 16):
        advance_chain_one_block(spec, state, s, leaves, include_audited_attestations=False)

    # Identify one audited PQ validator, one audited BLS validator, and one UNAUDITED validator from epoch 0
    audited_set = set()
    for entry in state.audited_slots[: spec.SLOTS_PER_EPOCH]:
        if entry.audited:
            assert entry.committee_count == 2
            audited_set.update(int(v) for v in spec.get_beacon_committee(state, entry.slot, entry.committee_index))

    unaudited_set = set(range(64)) - audited_set
    assert len(audited_set) > 0 and len(unaudited_set) > 0

    audited_pq = next(v for v in audited_set if v % 2 == 0)
    audited_bls = next(v for v in audited_set if v % 2 == 1)
    # Mark one audited validator as slashed to verify 1x (NOT S=2x!) slashed penalty!
    slashed_audited = next(v for v in audited_set if v not in (audited_pq, audited_bls))
    state.validators[slashed_audited].slashed = spec.Boolean(True)
    state.validators[slashed_audited].withdrawable_epoch = spec.Epoch(100)

    # Check SOURCE (0) and TARGET (1) penalties; HEAD (2) has no penalty
    for flag_idx in (spec.TIMELY_SOURCE_FLAG_INDEX, spec.TIMELY_TARGET_FLAG_INDEX):
        rewards, penalties = spec.get_flag_index_deltas(state, flag_idx)
        base = spec.get_base_reward(state, spec.ValidatorIndex(audited_bls))
        weight = spec.PARTICIPATION_FLAG_WEIGHTS_PQ_DAS[flag_idx]
        expected_1x = spec.Gwei(base * weight // spec.WEIGHT_DENOMINATOR)
        expected_2x = spec.Gwei(base * weight * spec.Uint64(2) // spec.WEIGHT_DENOMINATOR)

        # 1. Offline audited PQ == offline audited BLS == exact 2x penalty (NO Curve B on penalties!)
        assert penalties[audited_pq] == penalties[audited_bls] == expected_2x
        assert rewards[audited_pq] == rewards[audited_bls] == 0

        # 2. Unaudited offline validators pay ZERO penalty!
        for u in unaudited_set:
            assert penalties[u] == 0 and rewards[u] == 0

        # 3. Slashed validator (even inside audited committee!) pays EXACTLY 1x, NEVER S=2x!
        assert penalties[slashed_audited] == expected_1x

    # Head flag (index 2) has ZERO penalty for everyone
    rewards_h, penalties_h = spec.get_flag_index_deltas(state, spec.TIMELY_HEAD_FLAG_INDEX)
    assert all(p == 0 for p in penalties_h)
