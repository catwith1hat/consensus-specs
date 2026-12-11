# PQ-Orbit -- Fork Logic

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Configs](#configs)
- [Fork to PQ-Orbit](#fork-to-pq-orbit)
  - [Fork trigger](#fork-trigger)
  - [Upgrading the state](#upgrading-the-state)
    - [New `recompute_fork_effective_balance`](#new-recompute_fork_effective_balance)
    - [New `upgrade_to_pq_orbit`](#new-upgrade_to_pq_orbit)

<!-- mdformat-toc end -->

## Introduction

This document describes the state upgrade from Heze to Solo-Friendly PQ-Orbit:

1. **Preregistered PQ key activation & zero-penalty hibernation**: Validators
   that registered `pq_data` under EIP-8483 prior to the fork activate
   `pq_data[:32]` immediately at `epoch`. Unregistered validators enter
   zero-penalty hibernation (`validator_pq_pubkeys[i] == PQPubkey()`,
   `validator_pq_activation_epochs[i] == FAR_FUTURE_EPOCH`) and can wake
   post-fork via an execution-layer `ValidatorPQRegistrationRequest`.
2. **Mass consolidation at the fork**: Active, unslashed validators sharing the
   same execution withdrawal address and preregistered 32-byte PQ public key
   merge immediately at the fork into the lowest-index validator in the group,
   upgrading to `0x02` compounding credentials, recomputing effective balance up
   to `MAX_EFFECTIVE_BALANCE_PQ_ORBIT` (8,192 ETH), and skipping the churn
   queue.

## Configs

| Name                    | Value                                 |
| ----------------------- | ------------------------------------- |
| `PQ_ORBIT_FORK_VERSION` | `Version("0x09000000")`               |
| `PQ_ORBIT_FORK_EPOCH`   | `Epoch(18446744073709551615)` **TBD** |

## Fork to PQ-Orbit

### Fork trigger

The fork is triggered at epoch `PQ_ORBIT_FORK_EPOCH`.

### Upgrading the state

#### New `recompute_fork_effective_balance`

```python
def recompute_fork_effective_balance(validator: Validator, balance: Gwei) -> Gwei:
    max_effective = get_max_effective_balance(validator)
    return min(balance - balance % EFFECTIVE_BALANCE_INCREMENT, max_effective)
```

#### New `upgrade_to_pq_orbit`

```python
def upgrade_to_pq_orbit(pre: heze.BeaconState) -> BeaconState:
    epoch = heze.get_current_epoch(pre)
    val_count = len(pre.validators)
    pq_pubkeys = [PQPubkey() for _ in range(val_count)]
    pq_activation_epochs = [FAR_FUTURE_EPOCH for _ in range(val_count)]
    streaks = [Uint8(0) for _ in range(val_count)]
    slash_mults = [Uint16(1) for _ in range(val_count)]

    post = BeaconState(
        genesis_time=pre.genesis_time,
        genesis_validators_root=pre.genesis_validators_root,
        slot=pre.slot,
        fork=Fork(
            previous_version=pre.fork.current_version,
            # [Modified in PQOrbit]
            current_version=PQ_ORBIT_FORK_VERSION,
            epoch=epoch,
        ),
        latest_block_header=pre.latest_block_header,
        block_roots=pre.block_roots,
        state_roots=pre.state_roots,
        historical_roots=pre.historical_roots,
        validators=pre.validators,
        balances=pre.balances,
        randao_mixes=pre.randao_mixes,
        slashings=pre.slashings,
        previous_epoch_participation=pre.previous_epoch_participation,
        current_epoch_participation=pre.current_epoch_participation,
        justification_bits=pre.justification_bits,
        previous_justified_checkpoint=pre.previous_justified_checkpoint,
        current_justified_checkpoint=pre.current_justified_checkpoint,
        finalized_checkpoint=pre.finalized_checkpoint,
        inactivity_scores=pre.inactivity_scores,
        current_sync_committee=pre.current_sync_committee,
        next_sync_committee=pre.next_sync_committee,
        latest_block_hash=pre.latest_block_hash,
        next_withdrawal_index=pre.next_withdrawal_index,
        next_withdrawal_validator_index=pre.next_withdrawal_validator_index,
        historical_summaries=pre.historical_summaries,
        deposit_balance_to_consume=pre.deposit_balance_to_consume,
        exit_balance_to_consume=pre.exit_balance_to_consume,
        earliest_exit_epoch=pre.earliest_exit_epoch,
        consolidation_balance_to_consume=pre.consolidation_balance_to_consume,
        earliest_consolidation_epoch=pre.earliest_consolidation_epoch,
        pending_deposits=pre.pending_deposits,
        pending_partial_withdrawals=pre.pending_partial_withdrawals,
        pending_consolidations=pre.pending_consolidations,
        proposer_lookahead=pre.proposer_lookahead,
        builders=pre.builders,
        next_withdrawal_builder_index=pre.next_withdrawal_builder_index,
        execution_payload_availability=pre.execution_payload_availability,
        builder_pending_payments=pre.builder_pending_payments,
        builder_pending_withdrawals=pre.builder_pending_withdrawals,
        latest_execution_payload_bid=pre.latest_execution_payload_bid,
        payload_expected_withdrawals=pre.payload_expected_withdrawals,
        ptc_window=pre.ptc_window,
        validator_pq_registrations=ValidatorPQRegistrations(),
        builder_pq_registrations=pre.builder_pq_registrations,
        # [New in PQOrbit]
        validator_pq_pubkeys=ValidatorPQPubkeys(data=pq_pubkeys),
        # [New in PQOrbit]
        validator_pq_activation_epochs=ValidatorPQActivationEpochs(data=pq_activation_epochs),
        # [New in PQOrbit]
        orbit_missed_streaks=OrbitMissedStreaks(data=streaks),
        # [New in PQOrbit]
        validator_slash_multipliers=ValidatorSlashMultipliers(data=slash_mults),
    )

    # Group preregistrations by (withdrawal_address, pq_pubkey) for fork-time mass consolidation
    key_owners: dict[PQPubkey, ValidatorIndex] = {}
    for registration in sorted(
        pre.validator_pq_registrations, key=lambda reg: int(reg.validator_index)
    ):
        idx = registration.validator_index
        pq_pk = PQPubkey(registration.pq_data[:32])
        if pq_pk == PQPubkey():
            continue
        validator = post.validators[idx]
        if validator.exit_epoch != FAR_FUTURE_EPOCH or validator.slashed:
            continue
        if not has_execution_withdrawal_credential(validator):
            continue

        if pq_pk not in key_owners:
            key_owners[pq_pk] = idx
            post.validator_pq_pubkeys[idx] = pq_pk
            post.validator_pq_activation_epochs[idx] = GENESIS_EPOCH
        else:
            target_idx = key_owners[pq_pk]
            target_validator = post.validators[target_idx]
            if (
                target_validator.withdrawal_credentials[12:]
                != validator.withdrawal_credentials[12:]
            ):
                continue
            if not is_active_validator(target_validator, epoch) or not is_active_validator(
                validator, epoch
            ):
                continue

            if not has_compounding_withdrawal_credential(target_validator):
                target_validator.withdrawal_credentials = (
                    COMPOUNDING_WITHDRAWAL_PREFIX
                    + b"\x00" * 11
                    + target_validator.withdrawal_credentials[12:]
                )
            post.balances[target_idx] += post.balances[idx]
            post.balances[idx] = Gwei(0)
            validator.effective_balance = Gwei(0)
            validator.exit_epoch = epoch
            validator.withdrawable_epoch = epoch + MIN_VALIDATOR_WITHDRAWABILITY_DELAY

    for idx, validator in enumerate(post.validators):
        if is_active_validator(validator, epoch) and not validator.slashed:
            validator.effective_balance = recompute_fork_effective_balance(
                validator, post.balances[idx]
            )

    proposers: list[ValidatorIndex] = []
    ptcs = list(post.ptc_window[:SLOTS_PER_EPOCH])
    for offset in range(MIN_SEED_LOOKAHEAD + 1):
        duty_epoch = Epoch(epoch + offset)
        proposers.extend(get_beacon_proposer_indices(post, duty_epoch))
        start_slot = compute_start_slot_at_epoch(duty_epoch)
        for slot_offset in range(SLOTS_PER_EPOCH):
            ptcs.append(compute_ptc(post, Slot(start_slot + slot_offset)))
    post.proposer_lookahead = ProposerLookahead(data=proposers)
    post.ptc_window = PayloadTimelinessCommitteeWindow(data=ptcs)

    return post
```
