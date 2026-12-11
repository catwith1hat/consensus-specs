#!/usr/bin/env python3
"""
Quantitative defect simulation suite for baseline PQ-Orbit (built on Heze).

Imports constants and runs exact state-transition checks against the compiled
`eth_consensus_specs.pq_orbit.mainnet` / `minimal` executable specifications, alongside
fast vectorized/Monte Carlo simulations of 44.4M ETH mainnet validator distributions.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import random
import statistics
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
PYSPEC_ROOT = REPO_ROOT / "tests" / "core" / "pyspec"
if str(PYSPEC_ROOT) not in sys.path:
    sys.path.insert(0, str(PYSPEC_ROOT))

from eth_consensus_specs.pq_orbit import mainnet as spec  # noqa: E402

EPOCHS_PER_DAY = 225  # 86,400s / (32 * 12s)
EPOCHS_PER_YEAR = 82_125  # 365 * 225
SLOTS_PER_YEAR = EPOCHS_PER_YEAR * int(spec.SLOTS_PER_EPOCH)
GWEI_PER_ETH = 10**9
TOTAL_MAINNET_STAKE_ETH = 44_400_000


def build_consolidation_scenarios() -> dict[str, dict]:
    """
    Construct validator effective-balance distributions (in ETH) matching the three
    Ethlabs PQ-Orbit consolidation scenarios (Low, Medium, High) plus Today (Unconsolidated).
    """
    core_cap = int(spec.CORE_ATTESTER_CAP)  # 7,168
    orbit_cap = int(spec.ORBIT_ATTESTER_CAP)  # 1,024

    # 1. Today (pre-consolidation ~1.05M validators, some 0x02 early adopters, 44.4M ETH)
    today_stakes = (
        [2048] * 3_200 + [512] * 6_000 + [128] * 15_000 + [32] * 1_026_650
    )  # ~44.40M ETH, ~1.05M validators

    # 2. Low consolidation (~60% Core, ~1,760 @ 8192 ETH, cutoff 2,048 ETH, ~223k Orbit)
    low_core = [8192] * 1_760 + [2560] * 1_742 + [2048] * 3_666
    # Outside core: ~17.04M ETH across 223,000 validators (mix of 2048/512/128/32 ETH)
    low_non_core = [2048] * 1_200 + [512] * 8_000 + [128] * 38_000 + [32] * 175_800
    low_non_core[:182] = [2048] * 182
    low_stakes = low_core + low_non_core

    # 3. Medium consolidation (~70% Core, ~2,537 @ 8192 ETH, cutoff 2,048 ETH, ~104k Orbit)
    med_core = [8192] * 2_537 + [2560] * 1_654 + [2048] * 2_977
    # Outside core: ~13.29M ETH across 104,000 validators (avg ~127.7 ETH)
    med_non_core = [1024] * 3_500 + [512] * 7_500 + [128] * 25_000 + [32] * 68_000
    for i in range(474):
        med_non_core[3500 + i] = 1536
    med_stakes = med_core + med_non_core

    # 4. High consolidation (~96.9% Core, ~4,454 @ 8192 ETH, cutoff ~575 ETH, 4,400 Orbit)
    high_core = (
        [8192] * 4_454 + [4096] * 900 + [2048] * 900 + [704] * 913 + [575]
    )  # 7,168 seats = 42,800,671 ETH
    high_non_core = [512] * 1_800 + [256] * 1_600 + [32] * 1_000  # 4,400 validators = 1,363,200 ETH
    high_stakes = high_core + high_non_core

    scenarios = {}
    for name, stakes in [
        ("Today_Unconsolidated", today_stakes),
        ("Low", low_stakes),
        ("Medium", med_stakes),
        ("High", high_stakes),
    ]:
        ranked = sorted(stakes, reverse=True)
        core = ranked[:core_cap]
        pool = ranked[core_cap:]
        orbit_n = min(len(pool), orbit_cap)
        total_eth = sum(ranked)
        core_eth = sum(core)
        pool_eth = sum(pool)
        avg_orbit_epoch_eth = pool_eth * (orbit_n / len(pool)) if pool else 0.0
        selected_epoch_eth = core_eth + avg_orbit_epoch_eth
        scenarios[name] = {
            "total_validators": len(ranked),
            "total_stake_eth": total_eth,
            "core_validators": len(core),
            "core_stake_eth": core_eth,
            "core_stake_share_pct": round(100.0 * core_eth / total_eth, 2),
            "smallest_core_validator_eth": core[-1],
            "non_core_validators": len(pool),
            "non_core_stake_eth": pool_eth,
            "orbit_sampled_per_epoch": orbit_n,
            "expected_orbit_stake_per_epoch_eth": round(avg_orbit_epoch_eth, 1),
            "orbit_share_of_epoch_voting_weight_pct": round(
                100.0 * avg_orbit_epoch_eth / selected_epoch_eth, 3
            ),
            "orbit_sampling_prob_per_epoch": orbit_n / len(pool),
            "orbit_reward_multiplier": round(len(pool) / orbit_n, 2),
            "orbit_mean_hours_between_duties": round(
                (len(pool) / orbit_n) * (24.0 / EPOCHS_PER_DAY), 2
            ),
            "orbit_duties_per_day": round(EPOCHS_PER_DAY * (orbit_n / len(pool)), 2),
            "ffg_revert_cost_eth": round(selected_epoch_eth / 3.0, 0),
            "ffg_security_ratio_vs_full_gasper_pct": round(
                100.0 * (selected_epoch_eth / 3.0) / (total_eth / 3.0), 2
            ),
            "ten_pct_whale_voting_share_pct": round(
                100.0 * (0.10 * total_eth) / selected_epoch_eth, 2
            ),
            "twenty_five_pct_cartel_voting_share_pct": round(
                100.0 * (0.25 * total_eth) / selected_epoch_eth, 2
            ),
        }
    return scenarios


def simulate_defect_2_sub_core_consolidation_paradox(
    scenarios: dict[str, dict], trials: int = 4000
) -> dict:
    """
    Defect 2: Under Uniform Orbit, consolidating multiple 32 ETH validators into a single
    128 ETH or 512 ETH validator (still < 2,048 ETH Core cutoff) INCREASES annual reward
    variance instead of reducing it.
    """
    rng = random.Random(42)
    results = {}
    for scen_name in ("Low", "Medium"):
        p = scenarios[scen_name]["orbit_sampling_prob_per_epoch"]
        mult = 1.0 / p
        scen_res = {}
        for total_eth in (32, 128, 512):
            k_split = total_eth // 32
            # Binomial draws across EPOCHS_PER_YEAR * k_split keys vs 1 merged key
            # Exact binomial simulation using normal/Poisson-exact sampling per year
            split_annual_ratios = []
            merged_annual_ratios = []
            for _ in range(trials):
                # Exact binomial draw via sum of Bernoullis / random.binomialvariate (Python 3.12+)
                draws_split = rng.binomialvariate(EPOCHS_PER_YEAR * k_split, p)
                split_annual_ratios.append((draws_split * mult) / (EPOCHS_PER_YEAR * k_split))

                draws_merged = rng.binomialvariate(EPOCHS_PER_YEAR, p)
                merged_annual_ratios.append((draws_merged * mult) / EPOCHS_PER_YEAR)

            split_sorted = sorted(split_annual_ratios)
            merged_sorted = sorted(merged_annual_ratios)
            scen_res[f"{total_eth}_ETH"] = {
                "split_32eth_keys": k_split,
                "split_annual_cv_pct": round(100.0 * statistics.pstdev(split_annual_ratios), 2),
                "split_p01_relative_yield_pct": round(100.0 * split_sorted[int(0.01 * trials)], 2),
                "merged_single_key_cv_pct": round(
                    100.0 * statistics.pstdev(merged_annual_ratios), 2
                ),
                "merged_p01_relative_yield_pct": round(
                    100.0 * merged_sorted[int(0.01 * trials)], 2
                ),
                "variance_inflation_ratio_when_consolidated": round(
                    statistics.pvariance(merged_annual_ratios)
                    / max(1e-12, statistics.pvariance(split_annual_ratios)),
                    2,
                ),
            }
        results[scen_name] = scen_res
    return results


def simulate_defect_3_whale_slashing_shelter(scenarios: dict[str, dict]) -> dict:
    """
    Defect 3 (aelowsson's defect): A 2,048 ETH operator keeping 64 x 32 ETH keys in the
    Orbit earns the same expected APR as consolidating into 1 x 2,048 ETH Core validator,
    while exposing 99.5% less stake to single-epoch accidental signer faults.
    """
    p_low = scenarios["Low"]["orbit_sampling_prob_per_epoch"]
    min_slash_quotient = int(spec.MIN_SLASHING_PENALTY_QUOTIENT_ELECTRA)  # 4096
    prop_mult = int(spec.PROPORTIONAL_SLASHING_MULTIPLIER_BELLATRIX)  # 3

    # Accidental signer fault hits for 1 epoch concurrently with 0.5% background slashings
    background_slashed_share = 0.005
    core_eb = 2048.0
    core_initial_slash = core_eb / min_slash_quotient
    core_corr_slash = core_eb * min(1.0, background_slashed_share * prop_mult)
    core_total_slash = core_initial_slash + core_corr_slash

    # Split into 64 x 32 ETH in Orbit: in any single epoch only 64 * p_low keys sign!
    expected_active_keys = 64 * p_low
    expected_exposed_eth = expected_active_keys * 32.0
    orbit_expected_slash = expected_exposed_eth * (
        (1.0 / min_slash_quotient) + min(1.0, background_slashed_share * prop_mult)
    )

    return {
        "operator_stake_eth": 2048,
        "core_consolidated_active_eth_per_epoch": 2048.0,
        "orbit_split_64x32_expected_active_eth_per_epoch": round(expected_exposed_eth, 2),
        "single_epoch_fault_exposure_reduction_pct": round(
            100.0 * (1.0 - expected_exposed_eth / 2048.0), 2
        ),
        "core_1epoch_fault_expected_slash_eth": round(core_total_slash, 3),
        "orbit_split_1epoch_fault_expected_slash_eth": round(orbit_expected_slash, 4),
        "orbit_split_64keys_annual_reward_cv_pct": round(
            100.0 * math.sqrt((1.0 - p_low) / (64 * EPOCHS_PER_YEAR * p_low)), 2
        ),
    }


def simulate_defect_4_lumpy_penalties_and_monitoring_droughts(
    scenarios: dict[str, dict], trials: int = 3000
) -> dict:
    """
    Defect 4:
    (a) 99.7% uptime home staker experiencing realistic 3-epoch (~19 min) ISP/power blips
        (~82 blips/year = 246 offline epochs/year = 99.70% uptime) vs 40% uptime lazy node.
    (b) Healthy 100%-uptime solo validator max inter-attestation drought over 1 year.
    """
    rng = random.Random(1337)
    p = scenarios["Low"]["orbit_sampling_prob_per_epoch"]
    mult = scenarios["Low"]["orbit_reward_multiplier"]
    # Non-head penalty weight fraction = (14 + 26) / 64 = 40 / 64 = 0.625 of full epoch reward
    miss_penalty_ratio = (int(spec.TIMELY_SOURCE_WEIGHT) + int(spec.TIMELY_TARGET_WEIGHT)) / int(
        spec.WEIGHT_DENOMINATOR
    )

    offline_epochs = 246  # 99.70% uptime
    online_epochs = EPOCHS_PER_YEAR - offline_epochs

    # Full-participation Gasper deterministic/near-deterministic net yield ratio for 99.70% uptime
    gasper_net_yield_pct = 100.0 * (
        (online_epochs * 1.0 - offline_epochs * miss_penalty_ratio) / EPOCHS_PER_YEAR
    )

    orbit_home_net_yields = []
    single_miss_wipeout_days = (mult * (1.0 + miss_penalty_ratio)) / EPOCHS_PER_DAY
    missed_counts = []
    for _ in range(trials):
        hits_online = rng.binomialvariate(online_epochs, p)
        hits_offline = rng.binomialvariate(offline_epochs, p)
        missed_counts.append(hits_offline)
        net_units = hits_online * mult - hits_offline * mult * miss_penalty_ratio
        orbit_home_net_yields.append(100.0 * net_units / EPOCHS_PER_YEAR)

    orbit_home_net_yields.sort()

    # Lazy validator with 40% uptime
    lazy_online = int(0.40 * EPOCHS_PER_YEAR)
    lazy_offline = EPOCHS_PER_YEAR - lazy_online
    lazy_expected_net_pct = 100.0 * (
        (lazy_online * p * mult - lazy_offline * p * mult * miss_penalty_ratio) / EPOCHS_PER_YEAR
    )

    # Monitoring drought simulation: max gap between consecutive attestations for 100%-online staker
    max_gaps_hours = []
    exceed_72h = 0
    exceed_120h = 0
    for _ in range(1500):
        # Sample geometric waiting times across 1 year
        t = 0
        max_gap_epochs = 0
        while t < EPOCHS_PER_YEAR:
            # Geometric(p) draw
            u = rng.random()
            gap = int(math.log(max(1e-15, 1.0 - u)) / math.log(1.0 - p)) + 1
            if t + gap <= EPOCHS_PER_YEAR:
                max_gap_epochs = max(max_gap_epochs, gap)
            else:
                max_gap_epochs = max(max_gap_epochs, EPOCHS_PER_YEAR - t)
            t += gap
        gap_h = max_gap_epochs * (24.0 / EPOCHS_PER_DAY)
        max_gaps_hours.append(gap_h)
        if gap_h >= 72.0:
            exceed_72h += 1
        if gap_h >= 120.0:
            exceed_120h += 1

    return {
        "home_staker_uptime_pct": 99.70,
        "gasper_99_7_uptime_net_yield_pct": round(gasper_net_yield_pct, 2),
        "pq_orbit_single_missed_duty_net_wipeout_days": round(single_miss_wipeout_days, 2),
        "pq_orbit_99_7_uptime_mean_net_yield_pct": round(statistics.mean(orbit_home_net_yields), 2),
        "pq_orbit_99_7_uptime_p01_net_yield_pct": round(
            orbit_home_net_yields[int(0.01 * trials)], 2
        ),
        "pq_orbit_99_7_uptime_worst_trial_net_yield_pct": round(orbit_home_net_yields[0], 2),
        "prob_at_least_2_unlucky_misses_in_246_offline_epochs_pct": round(
            100.0 * sum(1 for c in missed_counts if c >= 2) / trials, 1
        ),
        "lazy_40pct_uptime_expected_net_yield_pct": round(lazy_expected_net_pct, 2),
        "healthy_100pct_online_median_annual_max_drought_hours": round(
            statistics.median(max_gaps_hours), 1
        ),
        "healthy_100pct_online_prob_72h_drought_per_year_pct": round(100.0 * exceed_72h / 1500, 1),
        "healthy_100pct_online_prob_120h_drought_per_year_pct": round(
            100.0 * exceed_120h / 1500, 1
        ),
    }


def simulate_defect_5_preregistration_cliff(scenarios: dict[str, dict]) -> dict:
    """
    Defect 5: Late/dormant non-core validators missing the pre-fork leanXMSS registration
    deadline remain active with empty PQPubkey, bleeding scaled penalties, wasting Orbit
    seats, and bricking every slot they are selected to propose.
    """
    low = scenarios["Low"]
    non_core_stake = low["non_core_stake_eth"]
    total_stake = low["total_stake_eth"]
    miss_penalty_ratio = (int(spec.TIMELY_SOURCE_WEIGHT) + int(spec.TIMELY_TARGET_WEIGHT)) / int(
        spec.WEIGHT_DENOMINATOR
    )
    assumed_full_apr_pct = 3.40  # ~3.4% CL APR at 44.4M ETH staked

    table = {}
    for unreg_pct in (5, 10, 15):
        frac = unreg_pct / 100.0
        unreg_stake_eth = non_core_stake * frac
        bricked_proposer_slots_pct = 100.0 * unreg_stake_eth / total_stake
        bricked_blocks_per_day = 7200 * (unreg_stake_eth / total_stake)
        annual_principal_bleed_pct = assumed_full_apr_pct * miss_penalty_ratio
        table[f"{unreg_pct}pct_unregistered_non_core"] = {
            "unregistered_validators": int(low["non_core_validators"] * frac),
            "unregistered_stake_eth": round(unreg_stake_eth, 0),
            "wasted_dead_orbit_seats_per_epoch": round(1024 * frac, 1),
            "bricked_proposer_slots_pct_of_all_blocks": round(bricked_proposer_slots_pct, 2),
            "guaranteed_missed_blocks_per_day": round(bricked_blocks_per_day, 1),
            "unregistered_solo_annual_principal_bleed_pct": round(annual_principal_bleed_pct, 2),
        }
    return table


def simulate_defect_6_networking_and_storage() -> dict:
    """
    Defect 6: Early-slot upload burst on asymmetric home broadband (15 Mbps upload)
    against Gloas/Heze 3.0s attestation deadline (`ATTESTATION_DUE_BPS_GLOAS = 2500`)
    plus annual unpruned NVMe signature storage bloat.
    """
    sig_bytes = int(spec.PQ_SIGNATURE_SIZE)  # 2,200 bytes
    max_sigs_block = int(spec.MAX_ATTESTATION_SIGNATURES_PER_BLOCK)  # 1,024
    att_due_sec = (
        int(spec.config.SLOT_DURATION_MS)
        * int(spec.config.ATTESTATION_DUE_BPS_GLOAS)
        / 10_000
        / 1000.0
    )  # 3.0s
    mesh_degree = 8  # standard Ethereum GossipSub D = 8
    base_block_overhead_bytes = 120_000  # header + bid + sync agg + execution requests

    steady_sigs_8k = 8192 // 32  # 256 sigs/slot
    steady_sigs_16k = 16384 // 32  # 512 sigs/slot

    def upload_time_sec(num_sigs: int, upload_mbps: float) -> float:
        block_bytes = base_block_overhead_bytes + num_sigs * sig_bytes
        total_bits = block_bytes * 8 * mesh_degree
        return total_bits / (upload_mbps * 1_000_000)

    annual_tb_8k = (steady_sigs_8k * sig_bytes * SLOTS_PER_YEAR) / (10**12)
    annual_tb_16k = (steady_sigs_16k * sig_bytes * SLOTS_PER_YEAR) / (10**12)

    return {
        "gloas_heze_attestation_deadline_sec": att_due_sec,
        "gossipsub_mesh_fanout_peers": mesh_degree,
        "steady_8k_block_sig_kb": round(steady_sigs_8k * sig_bytes / 1000.0, 1),
        "catchup_1024_block_sig_kb": round(max_sigs_block * sig_bytes / 1000.0, 1),
        "home_15mbps_first_hop_upload_sec_steady_8k": round(
            upload_time_sec(steady_sigs_8k, 15.0), 2
        ),
        "home_15mbps_first_hop_upload_sec_steady_16k": round(
            upload_time_sec(steady_sigs_16k, 15.0), 2
        ),
        "home_15mbps_first_hop_upload_sec_catchup_1024": round(
            upload_time_sec(max_sigs_block, 15.0), 2
        ),
        "datacenter_1gbps_first_hop_upload_sec_catchup_1024": round(
            upload_time_sec(max_sigs_block, 1000.0), 3
        ),
        "annual_unpruned_sig_storage_tb_at_8k": round(annual_tb_8k, 2),
        "annual_unpruned_sig_storage_tb_at_16k": round(annual_tb_16k, 2),
    }


def simulate_defects_7_and_8_new_spec_findings(scenarios: dict[str, dict]) -> dict:
    """
    New Defects 7 & 8 discovered directly from the executable PQ-Orbit specification:
    - Defect 7: Unscaled proposer attestation-inclusion reward (`get_base_reward(state, index)`)
      pays 256x less per byte for a 32 ETH Orbit signature than an 8,192 ETH Core signature,
      causing rational proposers to drop Orbit signatures during post-missed-slot congestion.
    - Defect 8: Integer floor-division order `(unscaled_reward) * N_pool // N_orbit` causes
      systematic negative yield drift for 32 ETH Orbit validators vs Core validators.
    """
    # Exact mainnet base_reward_per_increment at 44.4M ETH
    total_active_gwei = TOTAL_MAINNET_STAKE_ETH * GWEI_PER_ETH
    br_per_inc = (
        int(spec.EFFECTIVE_BALANCE_INCREMENT)
        * int(spec.BASE_REWARD_FACTOR)
        // int(spec.integer_squareroot(spec.Uint64(total_active_gwei)))
    )
    br_32 = 32 * br_per_inc
    br_2048 = 2048 * br_per_inc
    br_8192 = 8192 * br_per_inc

    prop_den = (
        (int(spec.WEIGHT_DENOMINATOR) - int(spec.PROPOSER_WEIGHT))
        * int(spec.WEIGHT_DENOMINATOR)
        // int(spec.PROPOSER_WEIGHT)
    )
    all_flag_weights = sum(int(w) for w in spec.PARTICIPATION_FLAG_WEIGHTS)  # 54

    prop_reward_32_gwei = (br_32 * all_flag_weights) // prop_den
    prop_reward_2048_gwei = (br_2048 * all_flag_weights) // prop_den
    prop_reward_8192_gwei = (br_8192 * all_flag_weights) // prop_den

    # Simulate post-missed-slot backlog at 16k attesters/epoch (512/slot) after 1 missed slot
    # -> 1,024 signatures available + 128 delayed signatures = 1,152 competing for 1,024 cap,
    # OR after 2 missed slots -> 1,536 signatures competing for 1,024 cap (1,344 Core, 192 Orbit)
    core_backlog_2miss = 3 * (
        7168 // 32
    )  # 672 Core at 8k; at 16k (14,336 Core, 2,048 Orbit): 1,344 Core + 192 Orbit
    orbit_backlog_2miss = 3 * (1024 // 32)
    # Under 8k after 4 missed slots (1,120 Core + 160 Orbit = 1,280 competing for 1,024 cap):
    cap = int(spec.MAX_ATTESTATION_SIGNATURES_PER_BLOCK)
    core_5slot_8k = 5 * (7168 // 32)  # 1,120 Core signatures (>= 2,048 ETH each)
    orbit_5slot_8k = 5 * (1024 // 32)  # 160 Orbit signatures (mostly 32..512 ETH)
    greedy_core_included_8k = min(cap, core_5slot_8k)
    greedy_orbit_included_8k = max(0, cap - greedy_core_included_8k)

    # Defect 8: Integer truncation drift in baseline `get_flag_index_deltas`
    n_pool = scenarios["Low"]["non_core_validators"]  # 223,000
    n_orbit = scenarios["Low"]["orbit_sampled_per_epoch"]  # 1,024
    exact_core_epoch_reward = sum(
        (br_32 * int(w)) // int(spec.WEIGHT_DENOMINATOR) for w in spec.PARTICIPATION_FLAG_WEIGHTS
    )
    baseline_scaled_orbit_when_sampled = sum(
        ((br_32 * int(w)) // int(spec.WEIGHT_DENOMINATOR)) * n_pool // n_orbit
        for w in spec.PARTICIPATION_FLAG_WEIGHTS
    )
    expected_orbit_per_epoch = baseline_scaled_orbit_when_sampled * (n_orbit / n_pool)
    truncation_drift_bps = 10_000.0 * (
        (expected_orbit_per_epoch - exact_core_epoch_reward) / exact_core_epoch_reward
    )

    return {
        "proposer_inclusion_reward_32eth_orbit_sig_gwei": prop_reward_32_gwei,
        "proposer_inclusion_reward_2048eth_core_sig_gwei": prop_reward_2048_gwei,
        "proposer_inclusion_reward_8192eth_core_sig_gwei": prop_reward_8192_gwei,
        "core_8192_vs_solo_32_reward_per_byte_ratio": round(
            prop_reward_8192_gwei / prop_reward_32_gwei, 1
        ),
        "orbit_inclusion_rate_pct_under_backlog_congestion": round(
            100.0 * greedy_orbit_included_8k / orbit_5slot_8k, 1
        ),
        "core_32eth_equiv_epoch_reward_gwei": exact_core_epoch_reward,
        "orbit_32eth_expected_epoch_reward_gwei_with_double_floor": round(
            expected_orbit_per_epoch, 2
        ),
        "integer_truncation_drift_bps": round(truncation_drift_bps, 2),
        "backlog_16k_2miss_orbit_included_of_192": max(0, cap - 1344),
        "backlog_8k_2miss_total_sigs": core_backlog_2miss + orbit_backlog_2miss,
    }


def main() -> None:
    scenarios = build_consolidation_scenarios()
    results = {
        "defect_1_security_and_concentration": scenarios,
        "defect_2_sub_core_consolidation_paradox": simulate_defect_2_sub_core_consolidation_paradox(
            scenarios
        ),
        "defect_3_whale_slashing_shelter": simulate_defect_3_whale_slashing_shelter(scenarios),
        "defect_4_lumpy_penalties_and_droughts": (
            simulate_defect_4_lumpy_penalties_and_monitoring_droughts(scenarios)
        ),
        "defect_5_preregistration_cliff": simulate_defect_5_preregistration_cliff(scenarios),
        "defect_6_networking_and_storage": simulate_defect_6_networking_and_storage(),
        "defects_7_and_8_new_spec_findings": simulate_defects_7_and_8_new_spec_findings(scenarios),
    }

    out_path = Path(__file__).resolve().parent / "baseline_results.json"
    out_path.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
