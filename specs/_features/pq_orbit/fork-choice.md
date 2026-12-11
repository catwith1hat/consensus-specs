# PQ-Orbit -- Fork Choice

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Helpers](#helpers)
  - [Modified `calculate_committee_fraction`](#modified-calculate_committee_fraction)

<!-- mdformat-toc end -->

## Introduction

Under PQ-Orbit, only the Core and sampled Orbit validators attest in a given
epoch, carrying their raw effective balance as LMD-GHOST and FFG weight.
Proposer boost and reorg thresholds are therefore computed relative to the
epoch's selected attester balance per slot rather than total active balance.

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
