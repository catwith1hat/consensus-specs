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

SPARSE_ACTIVE_LEAVES = 32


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

    # Build subtree layers up to log2(SPARSE_ACTIVE_LEAVES) = 5, then climb to tree_height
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
    km = PQKeyManager(spec)
    for idx in range(len(state.validators)):
        # Give compounding credentials to validators above 32 ETH so effective balance reflects stake
        if balances[idx] > spec.MIN_ACTIVATION_BALANCE:
            addr = bytes([0x10 + (idx % 200)]) * 20
            state.validators[idx].withdrawal_credentials = (
                spec.COMPOUNDING_WITHDRAWAL_PREFIX + b"\x00" * 11 + addr
            )
            max_eb = spec.get_max_effective_balance(state.validators[idx])
            eb = min(balances[idx] - balances[idx] % spec.EFFECTIVE_BALANCE_INCREMENT, max_eb)
            state.validators[idx].effective_balance = eb
        if idx not in unregistered_indices:
            state.validator_pq_pubkeys[idx] = km.pubkey(idx)
    # Refresh proposer lookahead after adjusting effective balances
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
            and state.validator_pq_pubkeys[v_idx] != spec.PQPubkey()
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
    # Tampered message must fail
    assert not spec.verify_pq_signature(pk, spec.Root(b"\xcd" * 32), sig)
    # Tampered signature byte must fail
    tampered = bytearray(bytes(sig))
    tampered[100] ^= 0x01
    assert not spec.verify_pq_signature(pk, msg, spec.PQSignature(bytes(tampered)))
    # Unregistered empty pubkey must always fail
    assert not spec.verify_pq_signature(spec.PQPubkey(), msg, sig)


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_core_and_uniform_orbit_selection(spec):
    eth = 10**9
    # 14 Core validators (>= 128 ETH) + 16 non-core pool validators (varying 32..64 ETH)
    balances = [spec.Gwei(256 * eth)] * 14 + [spec.Gwei(64 * eth)] * 4 + [spec.Gwei(32 * eth)] * 12
    state, _ = setup_pq_orbit_state(spec, balances)

    epoch = spec.get_current_epoch(state)
    core, orbit, pool_count = spec.get_core_and_orbit_indices(state, epoch)
    assert len(core) == int(spec.CORE_ATTESTER_CAP) == 14
    assert {int(i) for i in core} == set(range(14))
    assert len(orbit) == int(spec.ORBIT_ATTESTER_CAP) == 2
    assert int(pool_count) == 16
    assert all(int(i) >= 14 for i in orbit)

    # Every selected Core + Orbit validator gets exactly one committee assignment in the epoch
    assigned = []
    for slot in range(int(spec.SLOTS_PER_EPOCH)):
        for c in range(int(spec.get_committee_count_per_slot(state, epoch))):
            assigned.extend(
                spec.get_beacon_committee(state, spec.Slot(slot), spec.CommitteeIndex(c))
            )
    assert sorted(assigned) == list(spec.get_epoch_attester_indices(state, epoch))


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_fork_upgrade_mass_consolidation_to_8192_eth(spec):
    heze = get_heze_spec(spec)
    eth = 10**9
    # Validators 0..3 each have 2,048 ETH and same withdrawal address -> merge into 8,192 ETH at fork
    balances = [heze.Gwei(2048 * eth)] * 4 + [heze.Gwei(32 * eth)] * 16
    pre = create_genesis_state(heze, balances, heze.MIN_ACTIVATION_BALANCE)
    shared_addr = b"\xaa" * 20
    for i in range(4):
        pre.validators[i].withdrawal_credentials = (
            heze.COMPOUNDING_WITHDRAWAL_PREFIX + b"\x00" * 11 + shared_addr
        )
        pre.validators[i].effective_balance = heze.Gwei(2048 * eth)

    km = PQKeyManager(spec)
    shared_pq_pk = bytes(km.pubkey(0))
    # Validators 0..3 preregister identical PQ pubkey; 4..18 register unique PQ keys; 19 forgets!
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

    # Validator 0 absorbed 0..3 into a single 8,192 ETH Core validator immediately
    assert post.balances[0] == spec.Gwei(8192 * eth)
    assert post.validators[0].effective_balance == spec.MAX_EFFECTIVE_BALANCE_PQ_ORBIT
    assert post.validator_pq_pubkeys[0] == km.pubkey(0)
    for merged_idx in (1, 2, 3):
        assert post.balances[merged_idx] == spec.Gwei(0)
        assert post.validators[merged_idx].exit_epoch == spec.get_current_epoch(post)
        assert not spec.is_active_validator(
            post.validators[merged_idx], spec.get_current_epoch(post)
        )

    # Validator 19 missed pre-fork registration -> empty PQPubkey and post-fork registration blocked
    assert post.validator_pq_pubkeys[19] == spec.PQPubkey()
    late_req = spec.ValidatorPQRegistrationRequest(
        source_address=post.validators[19].withdrawal_credentials[12:],
        validator_pubkey=post.validators[19].pubkey,
        pq_data=spec.Bytes64(bytes(km.pubkey(19)) + b"\x00" * 32),
    )
    spec.process_validator_pq_registration_request(post, late_req)
    assert post.validator_pq_pubkeys[19] == spec.PQPubkey()


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_finality_at_60_percent_core_stake_and_scaled_orbit_rewards_penalties(spec):
    eth = 10**9
    # 14 Core validators * 64 ETH = 896 ETH (~58.3% of total stake < 2/3!)
    # 20 non-core validators * 32 ETH = 640 ETH -> total stake = 1,536 ETH
    # Multiplier for sampled Orbit (2 out of 20) = 10x!
    balances = [spec.Gwei(64 * eth)] * 14 + [spec.Gwei(32 * eth)] * 20
    state, km = setup_pq_orbit_state(spec, balances)

    pending_atts = []
    # Run through epochs 0, 1, 2, 3; in epoch 2 force one sampled Orbit validator to miss its duty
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

    # Check reward & penalty scaling at end of epoch 3 (evaluating previous_epoch == 2)
    assert int(spec.get_current_epoch(state)) == 3
    core2, orbit2, pool2 = spec.get_core_and_orbit_indices(state, spec.Epoch(2))
    assert int(pool2) == 20
    assert len(orbit2) == 2
    honest_orbit = next(int(i) for i in orbit2 if int(i) != epoch2_orbit_victim)
    orbit2_set = {int(x) for x in orbit2}
    unselected_orbit = next(i for i in range(14, 34) if i not in orbit2_set)

    total_rewards = [0] * len(state.validators)
    total_penalties = [0] * len(state.validators)
    for flag_idx in range(len(spec.PARTICIPATION_FLAG_WEIGHTS)):
        r, p = spec.get_flag_index_deltas(state, flag_idx)
        for idx in range(len(state.validators)):
            total_rewards[idx] += int(r[idx])
            total_penalties[idx] += int(p[idx])

    # Unselected Orbit validator gets 0 reward and 0 penalty
    assert total_rewards[unselected_orbit] == 0
    assert total_penalties[unselected_orbit] == 0

    # Honest Orbit validator (32 ETH) gets ~10x its unscaled 32-ETH reward (~5x a 64-ETH Core validator!)
    core_sample = int(core2[0])
    assert total_rewards[honest_orbit] > 4 * total_rewards[core_sample]
    assert total_penalties[honest_orbit] == 0

    # Victim Orbit validator that missed 1 duty suffers 10x scaled penalty (~5x a 64-ETH Core miss!)
    assert total_rewards[epoch2_orbit_victim] == 0
    core_single_miss_equiv = (
        int(spec.get_base_reward(state, spec.ValidatorIndex(honest_orbit)))
        * int(spec.TIMELY_SOURCE_WEIGHT + spec.TIMELY_TARGET_WEIGHT)
        // int(spec.WEIGHT_DENOMINATOR)
    )
    assert total_penalties[epoch2_orbit_victim] == 10 * core_single_miss_equiv

    # Advance into epoch 4 to trigger epoch 3->4 justification & finalization
    spec.process_slots(state, spec.Slot(int(spec.SLOTS_PER_EPOCH) * 4 + 1))
    # Even though Core+Orbit held < 62.5% of total stake (< 2/3!), FFG finalized!
    assert int(state.finalized_checkpoint.epoch) >= 2


@with_pq_orbit
@with_presets([MINIMAL])
@spec_test
@single_phase
def test_block_signature_cap_enforced(spec):
    eth = 10**9
    balances = [spec.Gwei(64 * eth)] * 20
    state, km = setup_pq_orbit_state(spec, balances)
    spec.process_slots(state, spec.Slot(1))
    valid_atts = make_slot_attestations(spec, state, km, spec.Slot(0))
    assert len(valid_atts) > 0

    # Repeat attestations past MAX_ATTESTATION_SIGNATURES_PER_BLOCK (32 on minimal)
    too_many = (valid_atts * 32)[: int(spec.MAX_ATTESTATIONS_PQ_ORBIT)]
    assert sum(len(a.signatures) for a in too_many) > int(spec.MAX_ATTESTATION_SIGNATURES_PER_BLOCK)
    with pytest.raises(AssertionError):
        build_and_apply_pq_block(spec, state, km, attestations=too_many)
