from pysetup.constants import PQ_DAS

from .base import BaseSpecBuilder


class PQDasSpecBuilder(BaseSpecBuilder):
    fork: str = PQ_DAS

    @classmethod
    def imports(cls, preset_name: str):
        return f"""
from hashlib import shake_256 as shake256_hash

from eth_consensus_specs.gloas import {preset_name} as gloas
from eth_consensus_specs.utils import xmss
from eth_consensus_specs.utils.ssz.bytes import Bytes40, Bytes80
"""

    @classmethod
    def deprecate_constants(cls) -> set[str]:
        return {
            "CURRENT_SYNC_COMMITTEE_GINDEX_GLOAS",
            "DOMAIN_AGGREGATE_AND_PROOF",
            "DOMAIN_CONTRIBUTION_AND_PROOF",
            "DOMAIN_SELECTION_PROOF",
            "DOMAIN_SYNC_COMMITTEE",
            "DOMAIN_SYNC_COMMITTEE_SELECTION_PROOF",
            "MAX_REQUEST_LIGHT_CLIENT_UPDATES",
            "NEXT_SYNC_COMMITTEE_GINDEX_GLOAS",
            "SYNC_COMMITTEE_SUBNET_COUNT",
            "SYNC_REWARD_WEIGHT",
            "TARGET_AGGREGATORS_PER_COMMITTEE",
            "TARGET_AGGREGATORS_PER_SYNC_SUBCOMMITTEE",
        }

    @classmethod
    def deprecate_presets(cls) -> set[str]:
        return {
            "EPOCHS_PER_SYNC_COMMITTEE_PERIOD",
            "MAX_ATTESTATIONS_ELECTRA",
            "MAX_ATTESTER_SLASHINGS_ELECTRA",
            "MAX_PAYLOAD_ATTESTATIONS",
            "MIN_SYNC_COMMITTEE_PARTICIPANTS",
            "PTC_SIZE",
            "SYNC_COMMITTEE_SIZE",
            "UPDATE_TIMEOUT",
        }

    @classmethod
    def deprecate_config_vars(cls) -> set[str]:
        return {
            "AGGREGATE_DUE_BPS_GLOAS",
            "CONTRIBUTION_DUE_BPS_GLOAS",
            "SUBNETS_PER_NODE",
            "SYNC_MESSAGE_DUE_BPS_GLOAS",
        }

    @classmethod
    def deprecate_containers(cls) -> set[str]:
        return {
            "AggregateAndProof",
            "ContributionAndProof",
            "CurrentSyncCommitteeBranch",
            "ExecutionBranch",
            "FinalityBranch",
            "IndexedPayloadAttestation",
            "LightClientBootstrap",
            "LightClientFinalityUpdate",
            "LightClientHeader",
            "LightClientOptimisticUpdate",
            "LightClientStore",
            "LightClientUpdate",
            "LightClientUpdates",
            "NextSyncCommitteeBranch",
            "PayloadAttestation",
            "PayloadAttestations",
            "PayloadTimelinessCommitteeBits",
            "PayloadTimelinessCommitteeIndices",
            "SignedAggregateAndProof",
            "SignedContributionAndProof",
            "SyncAggregate",
            "SyncAggregatorSelectionData",
            "SyncCommittee",
            "SyncCommitteeBits",
            "SyncCommitteeContribution",
            "SyncCommitteeMessage",
            "SyncCommitteePubkeys",
            "SyncSubcommitteeBits",
            "Syncnets",
        }

    @classmethod
    def deprecate_functions(cls) -> set[str]:
        return {
            "apply_light_client_update",
            "block_to_light_client_header",
            "bls_aggregate_signatures",
            "compute_on_chain_aggregate",
            "compute_subnets_for_sync_committee",
            "compute_sync_committee_period",
            "compute_sync_committee_period_at_slot",
            "create_light_client_bootstrap",
            "create_light_client_finality_update",
            "create_light_client_optimistic_update",
            "create_light_client_update",
            "current_sync_committee_gindex_at_slot",
            "eth_aggregate_pubkeys",
            "eth_fast_aggregate_verify",
            "finalized_root_gindex_at_slot",
            "get_aggregate_and_proof",
            "get_aggregate_and_proof_signature",
            "get_aggregate_due_ms",
            "get_aggregate_signature",
            "get_builder_payment_quorum_threshold",
            "get_contribution_and_proof",
            "get_contribution_and_proof_signature",
            "get_contribution_due_ms",
            "get_indexed_payload_attestation",
            "get_lc_execution_root",
            "get_next_sync_committee",
            "get_next_sync_committee_indices",
            "get_safety_threshold",
            "get_slot_signature",
            "get_sync_committee_message",
            "get_sync_committee_selection_proof",
            "get_sync_message_due_ms",
            "get_sync_subcommittee_pubkeys",
            "initialize_light_client_store",
            "initialize_ptc_window",
            "is_aggregator",
            "is_assigned_to_sync_committee",
            "is_better_update",
            "is_finality_update",
            "is_next_sync_committee_known",
            "is_non_strict_superset",
            "is_sync_committee_aggregator",
            "is_sync_committee_update",
            "is_valid_indexed_payload_attestation",
            "is_valid_light_client_header",
            "is_valid_normalized_merkle_branch",
            "next_sync_committee_gindex_at_slot",
            "normalize_merkle_branch",
            "notify_ptc_messages",
            "onboard_builders_from_pending_deposits",
            "process_light_client_finality_update",
            "process_light_client_optimistic_update",
            "process_light_client_store_force_update",
            "process_light_client_update",
            "process_payload_attestation",
            "process_sync_aggregate",
            "process_sync_committee_contributions",
            "process_sync_committee_updates",
            "upgrade_attestation_to_gloas",
            "upgrade_attester_slashing_to_gloas",
            "upgrade_indexed_attestation_to_gloas",
            "upgrade_lc_bootstrap_to_gloas",
            "upgrade_lc_finality_update_to_gloas",
            "upgrade_lc_header_to_gloas",
            "upgrade_lc_optimistic_update_to_gloas",
            "upgrade_lc_store_to_gloas",
            "upgrade_lc_update_to_gloas",
            "upgrade_to_gloas",
            "validate_beacon_aggregate_and_proof_gossip",
            "validate_light_client_update",
            "validate_sync_committee_contribution_and_proof_gossip",
            "validate_sync_committee_message_gossip",
            "validate_target_epoch_against_current_time",
        }
