# PQ-Orbit -- Fork Choice

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Helpers](#helpers)
  - [Modified `calculate_committee_fraction`](#modified-calculate_committee_fraction)
  - [Modified `compute_proposer_score`](#modified-compute_proposer_score)

<!-- mdformat-toc end -->

## Introduction

Under PQ-Orbit, only the Core and sampled Orbit validators attest in a given
epoch. When Core + Orbit holds ~60% of total active stake (Low consolidation), a
25%-total-stake cartel controls ~41% of per-slot selected weight, which would
exceed an unadjusted 40% `PROPOSER_SCORE_BOOST`. Solo-Friendly PQ-Orbit
normalizes `compute_proposer_score` against total PQ-active stake per slot
(capped at `MAX_PROPOSER_BOOST_COMMITTEE_PERCENT` = 60% of selected slot
weight), preventing cartel timing-game reorgs against uncensored solo proposers.

## Helpers

### Modified `calculate_committee_fraction`

```python
def calculate_committee_fraction(state: BeaconState, committee_percent: Uint64) -> Gwei:
    # [Modified in PQOrbit]
    unslashed_selected_indices: set[ValidatorIndex] = set()
    for index in get_epoch_attester_indices(state, get_current_epoch(state)):
        if not state.validators[index].slashed:
            unslashed_selected_indices.add(index)
    total_balance = get_total_balance(state, unslashed_selected_indices)
    committee_weight = total_balance // Uint64(SLOTS_PER_EPOCH)
    return (committee_weight * committee_percent) // 100
```

### Modified `compute_proposer_score`

```python
def compute_proposer_score(state: BeaconState) -> Gwei:
    """
    Normalize proposer score boost against total PQ-active stake per slot (capped at
    ``MAX_PROPOSER_BOOST_COMMITTEE_PERCENT`` of selected slot weight) so Core concentration
    cannot let a <33% total-stake cartel overpower honest solo proposers.
    """
    # [Modified in PQOrbit]
    epoch = get_current_epoch(state)
    unslashed_pq_active = {
        index
        for index in get_pq_active_validator_indices(state, epoch)
        if not state.validators[index].slashed
    }
    full_slot_weight = get_total_balance(state, unslashed_pq_active) // Uint64(SLOTS_PER_EPOCH)
    stake_normalized_boost = (full_slot_weight * PROPOSER_SCORE_BOOST) // 100
    max_committee_boost = calculate_committee_fraction(state, MAX_PROPOSER_BOOST_COMMITTEE_PERCENT)
    return min(stake_normalized_boost, max_committee_boost)
```
