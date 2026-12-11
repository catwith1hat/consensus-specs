# PQ-Orbit -- Honest Validator

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Key registration and hibernation recovery](#key-registration-and-hibernation-recovery)
- [Attestation duties and zero-downtime maintenance](#attestation-duties-and-zero-downtime-maintenance)
- [Compact block proposal](#compact-block-proposal)

<!-- mdformat-toc end -->

## Introduction

Validators in Solo-Friendly PQ-Orbit sign consensus messages using their
registered `leanXMSS` key (`validator_pq_pubkeys[validator_index]`).

## Key registration and hibernation recovery

- Validators that preregistered under EIP-8483 prior to `PQ_ORBIT_FORK_EPOCH`
  activate immediately at the fork (and mass-consolidate up to 8,192 ETH if
  multiple validators under the same withdrawal address share a PQ public key).
- Validators that missed pre-fork preregistration enter zero-penalty hibernation
  and may activate at any post-fork epoch by submitting a
  `ValidatorPQRegistrationRequest` from their `0x01` or `0x02` execution
  withdrawal address; duties commence at
  `compute_activation_exit_epoch(current_epoch)`.

## Attestation duties and zero-downtime maintenance

- **Core validators** attest every epoch with a `1x` multiplier.
- **Orbit validators** are sampled via stake-proportional Madow systematic
  sampling (`get_core_and_orbit_indices`), attesting at frequency proportional
  to effective balance with inverse-probability reward scaling.
- Because `get_epoch_attester_indices` is determined 1 epoch ahead via RANDAO
  lookahead, Orbit operators can perform client upgrades and reboots during
  non-sampled epochs with zero missed duties, while isolated home-ISP blips are
  protected by streak-smoothed offline penalties (`ORBIT_PENALTY_RAMP_DUTIES`).

## Compact block proposal

Every PQ-active validator proposes blocks proportional to effective balance.
Proposers broadcast `SignedCompactBeaconBlock` (`compress_signed_beacon_block`)
on the gossip mesh so home proposers on residential upload links stay well
within the 3.0-second `ATTESTATION_DUE_BPS_GLOAS` deadline, and reserve at least
`ORBIT_SIGNATURE_RESERVE_PER_BLOCK` signature slots for Orbit attestations.
