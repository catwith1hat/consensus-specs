# PQ-DAS -- Fork Logic

## Introduction

This document describes the single-fork upgrade from **Gloas** directly to
**PQ-DAS** (zero forced exits, `proposer_lookahead` preserved unchanged).

## Configs

| Name                  | Value                                 |
| --------------------- | ------------------------------------- |
| `PQ_DAS_FORK_VERSION` | `Version("0xda500000")`               |
| `PQ_DAS_FORK_EPOCH`   | `Epoch(18446744073709551615)` **TBD** |

## Fork to PQ-DAS

### Fork trigger

The fork is triggered at epoch `PQ_DAS_FORK_EPOCH`.

### Upgrading the state

If `state.slot % SLOTS_PER_EPOCH == 0` and
`compute_epoch_at_slot(state.slot) == PQ_DAS_FORK_EPOCH`, an irregular state
change upgrades `gloas.BeaconState` to `BeaconState`:

```python
def upgrade_to_pq_das(pre: gloas.BeaconState) -> BeaconState:
    epoch = gloas.get_current_epoch(pre)
    validators = Validators(
        data=[
            Validator(
                pubkey=v.pubkey,
                withdrawal_credentials=v.withdrawal_credentials,
                effective_balance=v.effective_balance,
                slashed=v.slashed,
                activation_eligibility_epoch=v.activation_eligibility_epoch,
                activation_epoch=v.activation_epoch,
                exit_epoch=v.exit_epoch,
                withdrawable_epoch=v.withdrawable_epoch,
                pq_pubkey=XMSSPubkey(),
                vrf_root=VRFRoot(),
                pq_activation_epoch=FAR_FUTURE_EPOCH,
            )
            for v in pre.validators
        ]
    )
    builders = Builders(
        data=[
            Builder(
                pubkey=b.pubkey,
                version=b.version,
                execution_address=b.execution_address,
                balance=b.balance,
                deposit_epoch=b.deposit_epoch,
                withdrawable_epoch=b.withdrawable_epoch,
                pq_pubkey=XMSSPubkey(),
                pq_activation_epoch=FAR_FUTURE_EPOCH,
            )
            for b in pre.builders
        ]
    )
    empty_votes = RoundTargetVotes(data=[Boolean(False) for _ in range(len(validators))])
    empty_audited = AuditedSlots(
        data=[
            AuditedSlot(
                slot=Slot(0),
                committee_index=CommitteeIndex(0),
                committee_count=Uint64(1),
                audited=Boolean(False),
            )
            for _ in range(2 * SLOTS_PER_EPOCH)
        ]
    )

    post = BeaconState(
        genesis_time=pre.genesis_time,
        genesis_validators_root=pre.genesis_validators_root,
        slot=pre.slot,
        fork=Fork(
            previous_version=pre.fork.current_version,
            current_version=PQ_DAS_FORK_VERSION,
            epoch=epoch,
        ),
        latest_block_header=pre.latest_block_header,
        block_roots=pre.block_roots,
        state_roots=pre.state_roots,
        historical_roots=pre.historical_roots,
        eth1_data=pre.eth1_data,
        eth1_data_votes=pre.eth1_data_votes,
        eth1_deposit_index=pre.eth1_deposit_index,
        validators=validators,
        balances=pre.balances,
        randao_mixes=pre.randao_mixes,
        slashings=pre.slashings,
        previous_epoch_participation=EpochParticipation(
            data=[ParticipationFlags(0b0000_0000) for _ in range(len(validators))]
        ),
        current_epoch_participation=EpochParticipation(
            data=[ParticipationFlags(0b0000_0000) for _ in range(len(validators))]
        ),
        justification_bits=JustificationBits(),
        previous_justified_checkpoint=pre.previous_justified_checkpoint,
        current_justified_checkpoint=pre.current_justified_checkpoint,
        finalized_checkpoint=pre.finalized_checkpoint,
        inactivity_scores=pre.inactivity_scores,
        latest_block_hash=pre.latest_block_hash,
        next_withdrawal_index=pre.next_withdrawal_index,
        next_withdrawal_validator_index=pre.next_withdrawal_validator_index,
        historical_summaries=pre.historical_summaries,
        deposit_requests_start_index=pre.deposit_requests_start_index,
        deposit_balance_to_consume=pre.deposit_balance_to_consume,
        exit_balance_to_consume=pre.exit_balance_to_consume,
        earliest_exit_epoch=pre.earliest_exit_epoch,
        consolidation_balance_to_consume=pre.consolidation_balance_to_consume,
        earliest_consolidation_epoch=pre.earliest_consolidation_epoch,
        pending_deposits=pre.pending_deposits,
        pending_partial_withdrawals=pre.pending_partial_withdrawals,
        pending_consolidations=pre.pending_consolidations,
        proposer_lookahead=pre.proposer_lookahead,
        builders=builders,
        next_withdrawal_builder_index=pre.next_withdrawal_builder_index,
        execution_payload_availability=pre.execution_payload_availability,
        builder_pending_payments=pre.builder_pending_payments,
        builder_pending_withdrawals=pre.builder_pending_withdrawals,
        latest_execution_payload_bid=pre.latest_execution_payload_bid,
        payload_expected_withdrawals=pre.payload_expected_withdrawals,
        ptc_window=PayloadTimelinessCommitteeWindow(),
        audited_slots=empty_audited,
        previous_round_target_votes=empty_votes,
        current_round_target_votes=empty_votes.copy(),
        current_ffg_round=Uint64(1),
        previous_round_start_epoch=GENESIS_EPOCH,
        current_round_start_epoch=epoch,
        previous_round_target_root=Root(),
        current_round_target_root=Root(),
        previous_justified_round=Uint64(0),
        current_justified_round=Uint64(0),
        finalized_round=Uint64(0),
    )

    for offset in range(SLOTS_PER_EPOCH):
        post.ptc_window[offset] = PayloadTimelinessCommittee(
            data=pre.ptc_window[offset][:PTC_SIZE_PQ_DAS]
        )
    for offset in range(SLOTS_PER_EPOCH, len(post.ptc_window)):
        slot = compute_start_slot_at_epoch(epoch) + offset - SLOTS_PER_EPOCH
        post.ptc_window[offset] = compute_ptc(post, slot)

    return post
```
