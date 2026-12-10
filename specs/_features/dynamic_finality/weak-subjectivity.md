# Dynamic finality for Heze -- Weak subjectivity

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
  - [Modified `is_within_weak_subjectivity_period`](#modified-is_within_weak_subjectivity_period)

<!-- mdformat-toc end -->

## Introduction

This document updates the
[Gloas Weak Subjectivity Guide](../../gloas/weak-subjectivity.md) to evaluate
checkpoint staleness using the dynamic epoch schedule. Because churn limits and
withdrawability delays remain per-epoch quantities in this experiment,
`compute_weak_subjectivity_period` continues to return an epoch count whose
wall-clock duration depends on the traversed schedule.

### Modified `is_within_weak_subjectivity_period`

```python
def is_within_weak_subjectivity_period(
    store: Store, ws_state: BeaconState, ws_checkpoint: Checkpoint
) -> bool:
    # Clients may choose to validate the input state against the input Weak Subjectivity Checkpoint
    assert get_block_root(ws_state, ws_checkpoint.epoch) == ws_checkpoint.root
    # [Modified in DynamicFinality]
    ws_state_epoch = get_current_epoch(ws_state)
    assert ws_state_epoch == ws_checkpoint.epoch

    # [Modified in Electra]
    ws_period = compute_weak_subjectivity_period(ws_state)
    # [Modified in DynamicFinality]
    current_epoch = get_current_store_epoch(store)
    return current_epoch <= ws_state_epoch + ws_period
```
