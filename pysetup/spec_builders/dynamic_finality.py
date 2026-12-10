from pysetup.constants import DYNAMIC_FINALITY

from .base import BaseSpecBuilder


class DynamicFinalitySpecBuilder(BaseSpecBuilder):
    fork: str = DYNAMIC_FINALITY

    @classmethod
    def imports(cls, preset_name: str) -> str:
        return f"from eth_consensus_specs.heze import {preset_name} as heze"

    @classmethod
    def sundry_functions(cls) -> str:
        # The inherited caches use slot or epoch alone to identify committee
        # layouts. Competing branches can reach the same slot on different epochs.
        return """
get_total_active_balance = cache_this(
    lambda state: (state.validators.hash_tree_root(), get_current_epoch(state)),
    _get_total_active_balance, lru_size=10)
get_base_reward = cache_this(
    lambda state, index: (state.validators.hash_tree_root(), get_current_epoch(state), index),
    _get_base_reward, lru_size=2048)
get_committee_count_per_slot = _get_committee_count_per_slot
get_beacon_committee = _get_beacon_committee
get_attesting_indices = _get_attesting_indices
"""
