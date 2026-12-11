from pysetup.constants import PQ_ORBIT

from .base import BaseSpecBuilder


class PQOrbitSpecBuilder(BaseSpecBuilder):
    fork: str = PQ_ORBIT

    @classmethod
    def imports(cls, preset_name: str) -> str:
        return f"""
from ssz.byte_arrays import ByteVector
from eth_consensus_specs.heze import {preset_name} as heze
from eth_consensus_specs.utils.ssz.bytes import Bytes8
"""

    @classmethod
    def deprecate_functions(cls) -> set[str]:
        return {
            "upgrade_to_heze",
        }

    @classmethod
    def sundry_functions(cls) -> str:
        return """
get_committee_count_per_slot = _get_committee_count_per_slot
get_beacon_committee = _get_beacon_committee
get_attesting_indices = _get_attesting_indices
"""
