import hashlib
from functools import lru_cache

import pytest

from eth_consensus_specs.test.context import (
    single_phase,
    spec_test,
    with_phases,
    with_presets,
)
from eth_consensus_specs.test.helpers.constants import HEZE, MINIMAL, PQ_ORBIT
from eth_consensus_specs.test.helpers.execution_payload import (
    build_empty_signed_execution_payload_bid,
)
from eth_consensus_specs.test.helpers.genesis import create_genesis_state
from eth_consensus_specs.test.helpers.specs import spec_targets

with_pq_orbit = with_phases([PQ_ORBIT])

SPARSE_ACTIVE_LEAVES = 64


def _sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _wots_digits(public_seed: bytes, leaf_index: int, signing_root: bytes) -> list[int]:
    digest = _sha256(public_seed + leaf_index.to_bytes(8, "little") + signing_root)
    digits: list[int] = []
    for byte in digest[:12]:
        digits.extend([(byte >> 6) & 3, (byte >> 4) & 3, (byte >> 2) & 3, byte & 3])
    checksum = 48 * 3 - sum(digits)
    digits.extend([(checksum >> 6) & 3, (checksum >> 4) & 3, (checksum >> 2) & 3, checksum & 3])
    return digits


def _wots_chain(value: bytes, start: int, steps: int, public_seed: bytes, chain_idx: int) -> bytes:
    node = value
    for step in range(start, start + steps):
        node = _sha256(public_seed + bytes([chain_idx]) + bytes([step]) + node)
    return node


@lru_cache(maxsize=256)
def build_sparse_xmss_keypair(
    key_id: int, tree_height: int = 16, wots_chains: int = 52
) -> tuple[bytes, bytes, list[list[bytes]], list[bytes]]:
    """
    Build a genuine height-16 Winternitz-Merkle (leanXMSS) keypair populating the first
    ``SPARSE_ACTIVE_LEAVES`` one-time leaves and using precomputed zero-subtree hashes above them.
    """
    secret_seed = _sha256(b"leanxmss-sk:" + key_id.to_bytes(4, "little"))
    public_seed = _sha256(b"leanxmss-pubseed:" + key_id.to_bytes(4, "little"))[:16]

    empty_hashes = [b"\x00" * 32]
    for _ in range(tree_height):
        prev = empty_hashes[-1]
        empty_hashes.append(_sha256(b"\x01" + prev + prev))

    active_level: list[bytes] = []
    for leaf_idx in range(SPARSE_ACTIVE_LEAVES):
        leaf_secret = _sha256(secret_seed + leaf_idx.to_bytes(8, "little"))
        endpoints = []
        for c in range(wots_chains):
            sk_c = _sha256(leaf_secret + bytes([c]))
            endpoints.append(_wots_chain(sk_c, 0, 3, public_seed, c))
        active_level.append(
            _sha256(public_seed + leaf_idx.to_bytes(8, "little") + b"".join(endpoints))
        )

    layers: list[list[bytes]] = [active_level]
    cur = active_level
    while len(cur) > 1:
        nxt = [_sha256(b"\x01" + cur[2 * i] + cur[2 * i + 1]) for i in range(len(cur) // 2)]
        layers.append(nxt)
        cur = nxt

    node = cur[0]
    for h in range(len(layers) - 1, tree_height):
        node = _sha256(b"\x01" + node + empty_hashes[h])

    return node, secret_seed, layers, empty_hashes


class PQKeyManager:
    """Deterministic stateful leaf counter and leanXMSS signer for pyspec tests."""

    def __init__(self, spec):
        self.spec = spec
        self.counters: dict[int, int] = {}

    def pubkey(self, key_id: int):
        root, _, _, _ = build_sparse_xmss_keypair(
            key_id,
            int(self.spec.PQ_MERKLE_TREE_HEIGHT),
            int(self.spec.PQ_WOTS_CHAINS),
        )
        return self.spec.PQPubkey(root)

    def sign(self, key_id: int, signing_root: bytes):
        tree_height = int(self.spec.PQ_MERKLE_TREE_HEIGHT)
        wots_chains = int(self.spec.PQ_WOTS_CHAINS)
        _, secret_seed, layers, empty_hashes = build_sparse_xmss_keypair(
            key_id, tree_height, wots_chains
        )
        public_seed = _sha256(b"leanxmss-pubseed:" + key_id.to_bytes(4, "little"))[:16]
        leaf_idx = self.counters.get(key_id, 0)
        assert leaf_idx < SPARSE_ACTIVE_LEAVES
        self.counters[key_id] = leaf_idx + 1

        digits = _wots_digits(public_seed, leaf_idx, bytes(signing_root))
        leaf_secret = _sha256(secret_seed + leaf_idx.to_bytes(8, "little"))
        chain_vals = []
        for c in range(wots_chains):
            sk_c = _sha256(leaf_secret + bytes([c]))
            chain_vals.append(_wots_chain(sk_c, 0, digits[c], public_seed, c))

        auth_path = []
        idx = leaf_idx
        for h in range(tree_height):
            if h < len(layers) - 1:
                auth_path.append(layers[h][idx ^ 1])
                idx >>= 1
            else:
                auth_path.append(empty_hashes[h])

        raw_sig = (
            leaf_idx.to_bytes(8, "little")
            + public_seed
            + b"".join(chain_vals)
            + b"".join(auth_path)
        )
        assert len(raw_sig) == int(self.spec.PQ_SIGNATURE_SIZE)
        return self.spec.PQSignature(raw_sig)


def get_heze_spec(spec):
    return spec_targets[spec.config.PRESET_BASE][HEZE]


def setup_pq_orbit_state(spec, balances, unregistered_indices=()):
    state = create_genesis_state(spec, balances, spec.MIN_ACTIVATION_BALANCE)
    state.validator_pq_activation_epochs = spec.ValidatorPQActivationEpochs(
        data=[spec.FAR_FUTURE_EPOCH for _ in range(len(state.validators))]
    )
    km = PQKeyManager(spec)
    for idx in range(len(state.validators)):
        addr = bytes([0x10 + (idx % 200)]) * 20
        prefix = (
            spec.COMPOUNDING_WITHDRAWAL_PREFIX
            if balances[idx] > spec.MIN_ACTIVATION_BALANCE
            else spec.ETH1_ADDRESS_WITHDRAWAL_PREFIX
        )
        state.validators[idx].withdrawal_credentials = prefix + b"\x00" * 11 + addr
        max_eb = spec.get_max_effective_balance(state.validators[idx])
        eb = min(balances[idx] - balances[idx] % spec.EFFECTIVE_BALANCE_INCREMENT, max_eb)
        state.validators[idx].effective_balance = eb
        if idx not in unregistered_indices:
            state.validator_pq_pubkeys[idx] = km.pubkey(idx)
            state.validator_pq_activation_epochs[idx] = spec.GENESIS_EPOCH
    proposers = []
    for offset in range(spec.MIN_SEED_LOOKAHEAD + 1):
        proposers.extend(spec.get_beacon_proposer_indices(state, spec.Epoch(offset)))
    state.proposer_lookahead = spec.ProposerLookahead(data=proposers)
    return state, km


def build_and_apply_pq_block(spec, state, km: PQKeyManager, attestations=()):
    parent_header = state.latest_block_header.copy()
    if parent_header.state_root == spec.Root():
        parent_header.state_root = spec.hash_tree_root(state)
    parent_root = spec.hash_tree_root(parent_header)

    proposer_idx = int(spec.get_beacon_proposer_index(state))
    block = spec.BeaconBlock(
        slot=state.slot,
        proposer_index=spec.ValidatorIndex(proposer_idx),
        parent_root=parent_root,
    )
    block.body.sync_aggregate.sync_committee_signature = spec.G2_POINT_AT_INFINITY
    signed_bid = build_empty_signed_execution_payload_bid(spec, state)
    signed_bid.message.block_hash = spec.Hash32()
    signed_bid.message.parent_block_hash = spec.Hash32(state.latest_block_hash)
    signed_bid.message.execution_requests_root = spec.hash_tree_root(spec.ExecutionRequests())
    block.body.signed_execution_payload_bid = signed_bid
    block.body.attestations = spec.Attestations(data=list(attestations))

    epoch = spec.compute_epoch_at_slot(block.slot)
    randao_domain = spec.get_domain(state, spec.DOMAIN_RANDAO, epoch)
    randao_root = spec.compute_signing_root(epoch, randao_domain)
    block.body.randao_reveal = km.sign(proposer_idx, randao_root)

    spec.process_block(state, block)
    block.state_root = spec.hash_tree_root(state)

    prop_domain = spec.get_domain(state, spec.DOMAIN_BEACON_PROPOSER, epoch)
    block_root = spec.compute_signing_root(block, prop_domain)
    return spec.SignedBeaconBlock(message=block, signature=km.sign(proposer_idx, block_root))


def make_slot_attestations(spec, state, km: PQKeyManager, slot, skip_validators=()):
    epoch = spec.compute_epoch_at_slot(slot)
    if slot == state.slot:
        header = state.latest_block_header.copy()
        if header.state_root == spec.Root():
            header.state_root = spec.hash_tree_root(state)
        head_root = spec.hash_tree_root(header)
    else:
        head_root = spec.get_block_root_at_slot(state, slot)

    if state.slot == spec.compute_start_slot_at_epoch(epoch):
        target_root = head_root
    else:
        target_root = spec.get_block_root(state, epoch)
    source = (
        state.current_justified_checkpoint
        if epoch == spec.get_current_epoch(state)
        else state.previous_justified_checkpoint
    )

    attestations = []
    committees_per_slot = int(spec.get_committee_count_per_slot(state, epoch))
    domain = spec.get_domain(state, spec.DOMAIN_BEACON_ATTESTER, epoch)

    for c_idx in range(committees_per_slot):
        committee = list(spec.get_beacon_committee(state, slot, spec.CommitteeIndex(c_idx)))
        participating_positions = [
            pos
            for pos, v_idx in enumerate(committee)
            if int(v_idx) not in skip_validators
            and spec.is_pq_active_validator(state, v_idx, epoch)
        ]
        if not participating_positions:
            continue

        data = spec.AttestationData(
            slot=slot,
            index=spec.CommitteeIndex(0),
            beacon_block_root=head_root,
            source=source,
            target=spec.Checkpoint(epoch=epoch, root=target_root),
        )
        signing_root = spec.compute_signing_root(data, domain)

        agg_bits = spec.AggregationBits(
            data=[pos in participating_positions for pos in range(len(committee))]
        )
        comp_bits = [False] * int(spec.MAX_COMMITTEES_PER_SLOT)
        comp_bits[c_idx] = True
        committee_bits = spec.CommitteeBits(data=comp_bits)

        participating_validators = sorted(int(committee[pos]) for pos in participating_positions)
        sigs = [km.sign(v_idx, signing_root) for v_idx in participating_validators]
        attestations.append(
            spec.Attestation(
                aggregation_bits=agg_bits,
                data=data,
                committee_bits=committee_bits,
                signatures=spec.PQAttestationSignatures(data=sigs),
            )
        )
    return attestations


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_leanxmss_signature_verification(spec):
    km = PQKeyManager(spec)
    pk = km.pubkey(0)
    msg = spec.Root(b"\xab" * 32)
    sig = km.sign(0, msg)

    assert len(bytes(sig)) == 2200
    assert spec.verify_pq_signature(pk, msg, sig)
    assert not spec.verify_pq_signature(pk, spec.Root(b"\xcd" * 32), sig)
    tampered = bytearray(bytes(sig))
    tampered[100] ^= 0x01
    assert not spec.verify_pq_signature(pk, msg, spec.PQSignature(bytes(tampered)))
    assert not spec.verify_pq_signature(spec.PQPubkey(), msg, sig)


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_smooth_stake_proportional_orbit_selection(spec):
    eth = 10**9
    # 14 Core validators (256 ETH) + 2 consolidated Orbit (128 ETH) + 12 solo Orbit (32 ETH)
    # Pool total = 2 * 128 + 12 * 32 = 640 ETH; ORBIT_ATTESTER_CAP = 2 -> threshold T = 320 ETH!
    # 128 ETH Orbit validator p = 128 * 2 / 640 = 0.40 (multiplier = 2.5x)
    # 32 ETH Orbit validator p = 32 * 2 / 640 = 0.10 (multiplier = 10.0x, 4x less frequent!)
    balances = [spec.Gwei(256 * eth)] * 14 + [spec.Gwei(128 * eth)] * 2 + [spec.Gwei(32 * eth)] * 12
    state, _ = setup_pq_orbit_state(spec, balances)

    hits_128 = 0
    hits_32_avg_sum = 0
    trials = 80
    for ep in range(trials):
        state.randao_mixes[ep % int(spec.EPOCHS_PER_HISTORICAL_VECTOR)] = spec.Bytes32(
            _sha256(ep.to_bytes(8, "little"))
        )
        core, orbit, pool_eb = spec.get_core_and_orbit_indices(state, spec.Epoch(ep))
        assert len(core) == 14
        assert {int(i) for i in core} == set(range(14))
        assert len(orbit) == 2
        assert len(set(orbit)) == 2  # Strictly without replacement!
        assert int(pool_eb) == 640 * eth

        for idx in orbit:
            num, den = spec.get_attester_reward_multiplier(state, spec.Epoch(ep), idx)
            eb_eth = int(state.validators[idx].effective_balance) // eth
            # Exact inverse-probability multiplier: EB_i * (num / den) == 320 ETH for ALL Orbit sizes!
            assert eb_eth * int(num) // int(den) == 320
            if int(idx) in (14, 15):
                hits_128 += 1
            else:
                hits_32_avg_sum += 1

    # Average hits per 128 ETH validator (~32) should be ~4x average hits per 32 ETH validator (~8)
    avg_128 = hits_128 / 2.0
    avg_32 = hits_32_avg_sum / 12.0
    assert 2.8 <= (avg_128 / avg_32) <= 5.5


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_fork_mass_consolidation_and_hibernation_post_fork_wakeup(spec):
    heze = get_heze_spec(spec)
    eth = 10**9
    balances = [heze.Gwei(2048 * eth)] * 4 + [heze.Gwei(32 * eth)] * 16
    pre = create_genesis_state(heze, balances, heze.MIN_ACTIVATION_BALANCE)
    shared_addr = b"\xaa" * 20
    for i in range(4):
        pre.validators[i].withdrawal_credentials = (
            heze.COMPOUNDING_WITHDRAWAL_PREFIX + b"\x00" * 11 + shared_addr
        )
        pre.validators[i].effective_balance = heze.Gwei(2048 * eth)
    for i in range(4, 20):
        addr = bytes([0x30 + i]) * 20
        pre.validators[i].withdrawal_credentials = (
            heze.ETH1_ADDRESS_WITHDRAWAL_PREFIX + b"\x00" * 11 + addr
        )

    km = PQKeyManager(spec)
    shared_pq_pk = bytes(km.pubkey(0))
    # 0..3 mass-consolidate into 8,192 ETH; 4..18 register unique PQ keys; 19 misses fork deadline!
    regs = [
        heze.ValidatorPQRegistration(
            validator_index=heze.ValidatorIndex(i),
            pq_data=heze.Bytes64(shared_pq_pk + b"\x00" * 32),
        )
        for i in range(4)
    ] + [
        heze.ValidatorPQRegistration(
            validator_index=heze.ValidatorIndex(i),
            pq_data=heze.Bytes64(bytes(km.pubkey(i)) + b"\x00" * 32),
        )
        for i in range(4, 19)
    ]
    pre.validator_pq_registrations = heze.ValidatorPQRegistrations(data=regs)
    heze.process_slots(pre, heze.Slot(heze.SLOTS_PER_EPOCH))

    post = spec.upgrade_to_pq_orbit(pre)
    fork_epoch = spec.get_current_epoch(post)

    # 1. Mass consolidation to 8,192 ETH Core validator
    assert post.balances[0] == spec.Gwei(8192 * eth)
    assert post.validators[0].effective_balance == spec.MAX_EFFECTIVE_BALANCE_PQ_ORBIT
    for merged_idx in (1, 2, 3):
        assert post.balances[merged_idx] == spec.Gwei(0)

    # 2. Unregistered validator 19 is hibernated: excluded from proposers, excluded from Orbit, 0 bleed!
    assert not spec.is_pq_active_validator(post, spec.ValidatorIndex(19), fork_epoch)
    assert spec.ValidatorIndex(19) not in set(post.proposer_lookahead)
    assert spec.ValidatorIndex(19) not in set(spec.get_epoch_attester_indices(post, fork_epoch))

    bal_before = int(post.balances[19])
    spec.process_slots(post, spec.Slot(int(post.slot) + 2 * int(spec.SLOTS_PER_EPOCH)))
    assert int(post.balances[19]) == bal_before  # Zero penalty bleed across multiple epochs!

    # 3. Post-fork EL withdrawal-address PQ registration wakes validator 19 after lookahead delay
    late_req = spec.ValidatorPQRegistrationRequest(
        source_address=post.validators[19].withdrawal_credentials[12:],
        validator_pubkey=post.validators[19].pubkey,
        pq_data=spec.Bytes64(bytes(km.pubkey(19)) + b"\x00" * 32),
    )
    spec.process_validator_pq_registration_request(post, late_req)
    wake_epoch = spec.compute_activation_exit_epoch(spec.get_current_epoch(post))
    assert post.validator_pq_pubkeys[19] == km.pubkey(19)
    assert post.validator_pq_activation_epochs[19] == wake_epoch
    assert not spec.is_pq_active_validator(
        post, spec.ValidatorIndex(19), spec.get_current_epoch(post)
    )
    assert spec.is_pq_active_validator(post, spec.ValidatorIndex(19), wake_epoch)


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_streak_smoothed_orbit_penalties_and_finality(spec):
    eth = 10**9
    balances = [spec.Gwei(64 * eth)] * 14 + [spec.Gwei(32 * eth)] * 20
    state, km = setup_pq_orbit_state(spec, balances)

    pending_atts = []
    epoch2_orbit_victim = None
    for target_slot in range(1, int(spec.SLOTS_PER_EPOCH) * 4):
        spec.process_slots(state, spec.Slot(target_slot))
        cur_epoch = int(spec.get_current_epoch(state))
        if cur_epoch == 2 and epoch2_orbit_victim is None:
            _, orbit2, _ = spec.get_core_and_orbit_indices(state, spec.Epoch(2))
            epoch2_orbit_victim = int(orbit2[0])

        build_and_apply_pq_block(spec, state, km, attestations=pending_atts)
        skip = (epoch2_orbit_victim,) if cur_epoch == 2 and epoch2_orbit_victim is not None else ()
        pending_atts = make_slot_attestations(spec, state, km, spec.Slot(target_slot), skip)

    assert int(spec.get_current_epoch(state)) == 3
    _, orbit2, _ = spec.get_core_and_orbit_indices(state, spec.Epoch(2))
    honest_orbit = next(int(i) for i in orbit2 if int(i) != epoch2_orbit_victim)

    # Simulate epoch boundary leaky-bucket update for isolated miss (streak == 2 -> 1x base penalty!)
    state_copy = state.copy()
    spec.process_orbit_streak_updates(state_copy)
    assert int(state_copy.orbit_missed_streaks[epoch2_orbit_victim]) == 2
    assert int(state_copy.orbit_missed_streaks[honest_orbit]) == 0

    base_single_miss = (
        int(spec.get_base_reward(state_copy, spec.ValidatorIndex(epoch2_orbit_victim)))
        * int(spec.TIMELY_SOURCE_WEIGHT + spec.TIMELY_TARGET_WEIGHT)
        // int(spec.WEIGHT_DENOMINATOR)
    )

    isolated_pen = 0
    honest_rew = 0
    for flag_idx in range(len(spec.PARTICIPATION_FLAG_WEIGHTS)):
        r, p = spec.get_flag_index_deltas(state_copy, flag_idx)
        isolated_pen += int(p[epoch2_orbit_victim])
        honest_rew += int(r[honest_orbit])

    # Honest Orbit attester still earns full 10x scaled reward; isolated 1st miss pays ONLY 1x base penalty!
    assert isolated_pen == base_single_miss
    assert honest_rew > 8 * base_single_miss

    # At streak >= ORBIT_PENALTY_RAMP_DUTIES (4), chronic offline node pays full 10x scaled penalty!
    state_copy.orbit_missed_streaks[epoch2_orbit_victim] = spec.Uint8(
        int(spec.ORBIT_PENALTY_RAMP_DUTIES)
    )
    chronic_pen = sum(
        int(spec.get_flag_index_deltas(state_copy, f)[1][epoch2_orbit_victim])
        for f in range(len(spec.PARTICIPATION_FLAG_WEIGHTS))
    )
    assert chronic_pen == 10 * base_single_miss

    spec.process_slots(state, spec.Slot(int(spec.SLOTS_PER_EPOCH) * 4 + 1))
    assert int(state.finalized_checkpoint.epoch) >= 2


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_proposer_inclusion_reward_parity_and_orbit_signature_reserve(spec):
    eth = 10**9
    # 14 Core validators (160 ETH) + 20 Orbit validators (32 ETH) -> Orbit threshold T = 320 ETH (10x)!
    balances = [spec.Gwei(160 * eth)] * 14 + [spec.Gwei(32 * eth)] * 20
    state, km = setup_pq_orbit_state(spec, balances)

    # Advance to find a slot with an Orbit validator and a slot with a Core validator
    spec.process_slots(state, spec.Slot(1))
    epoch = spec.get_current_epoch(state)
    core, orbit, _ = spec.get_core_and_orbit_indices(state, epoch)
    orbit_idx = orbit[0]
    core_idx = core[0]

    mul_num, mul_den = spec.get_attester_reward_multiplier(state, epoch, orbit_idx)
    assert int(mul_num) // int(mul_den) == 10

    # 32 ETH Orbit signature scaled by 10x (320 ETH equiv) pays MORE proposer reward than 160 ETH Core sig!
    orbit_prop_equiv = int(spec.get_base_reward(state, orbit_idx)) * int(mul_num) // int(mul_den)
    core_prop_equiv = int(spec.get_base_reward(state, core_idx))
    assert orbit_prop_equiv == 2 * core_prop_equiv

    # Stuffing > (MAX_ATTESTATION_SIGNATURES_PER_BLOCK - ORBIT_SIGNATURE_RESERVE_PER_BLOCK) Core sigs fails!
    atts_slot0 = make_slot_attestations(spec, state, km, spec.Slot(0))
    core_only_atts = [
        a
        for a in atts_slot0
        if all(idx in set(core) for idx in spec.get_attesting_indices(state, a))
    ]
    if core_only_atts:
        max_core = int(spec.MAX_ATTESTATION_SIGNATURES_PER_BLOCK) - int(
            spec.ORBIT_SIGNATURE_RESERVE_PER_BLOCK
        )
        stuffed = (core_only_atts * 32)[: max_core + 1]
        total_core_sigs = sum(len(a.signatures) for a in stuffed)
        if max_core < total_core_sigs <= int(spec.MAX_ATTESTATION_SIGNATURES_PER_BLOCK):
            with pytest.raises(AssertionError):
                build_and_apply_pq_block(spec, state, km, attestations=stuffed)


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_duty_scaled_slashing_parity_and_proposer_boost_protection(spec):
    eth = 10**9
    # Core holds 14 * 64 = 896 ETH (~58% of 1,536 ETH total)
    balances = [spec.Gwei(64 * eth)] * 14 + [spec.Gwei(32 * eth)] * 20
    state, _ = setup_pq_orbit_state(spec, balances)

    # 1. Proposer score boost is normalized upward to MAX_PROPOSER_BOOST_COMMITTEE_PERCENT (60%)
    unadjusted_40 = int(spec.calculate_committee_fraction(state, spec.Uint64(40)))
    boost = int(spec.compute_proposer_score(state))
    expected_60 = int(spec.calculate_committee_fraction(state, spec.Uint64(60)))
    assert boost == expected_60 > unadjusted_40

    # 2. Slashing a sampled Orbit validator scales initial slash & slashings vector by 10x multiplier!
    epoch = spec.get_current_epoch(state)
    _, orbit, _ = spec.get_core_and_orbit_indices(state, epoch)
    slashed_orbit = orbit[0]
    bal_before = int(state.balances[slashed_orbit])
    unscaled_min_slash = int(state.validators[slashed_orbit].effective_balance) // int(
        spec.MIN_SLASHING_PENALTY_QUOTIENT_ELECTRA
    )

    spec.slash_validator(state, slashed_orbit)
    actual_slash = bal_before - int(state.balances[slashed_orbit])
    assert actual_slash == 10 * unscaled_min_slash
    assert int(state.validator_slash_multipliers[slashed_orbit]) == 10
    assert int(state.slashings[int(epoch) % int(spec.EPOCHS_PER_SLASHINGS_VECTOR)]) == 320 * eth


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_compact_block_gossip_reconstruction_and_witness_pruning(spec):
    eth = 10**9
    balances = [spec.Gwei(64 * eth)] * 20
    state, km = setup_pq_orbit_state(spec, balances)
    spec.process_slots(state, spec.Slot(1))
    atts = make_slot_attestations(spec, state, km, spec.Slot(0))
    signed_block = build_and_apply_pq_block(spec, state, km, attestations=atts)

    # Populate pre-gossiped local attestation signature cache
    sig_cache = {}
    for att in signed_block.message.body.attestations:
        droot = spec.hash_tree_root(att.data)
        for sig in att.signatures:
            sig_cache[spec.compute_pq_signature_digest(droot, sig)] = sig

    compact = spec.compress_signed_beacon_block(signed_block)
    full_att_bytes = len(spec.ssz_serialize(signed_block.message.body.attestations))
    compact_att_bytes = len(spec.ssz_serialize(compact.message.body.attestations))
    assert compact_att_bytes < full_att_bytes // 20  # >95% attestation payload compression!

    reconstructed = spec.reconstruct_signed_beacon_block(compact, sig_cache)
    assert reconstructed == signed_block

    pruned = spec.prune_block_attestation_signatures(signed_block.message)
    assert len(pruned) == len(signed_block.message.body.attestations)
    assert pruned[0].signatures_root == spec.hash_tree_root(
        signed_block.message.body.attestations[0].signatures
    )
    assert len(spec.ssz_serialize(pruned)) < full_att_bytes // 20
