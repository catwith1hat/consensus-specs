# PQ-Orbit -- Honest Validator

*Note*: This document is a work-in-progress for researchers and implementers.

<!-- mdformat-toc start --slug=github --no-anchors --maxlevel=6 --minlevel=2 -->

- [Introduction](#introduction)
- [Attestation duties](#attestation-duties)
- [Block proposals](#block-proposals)

<!-- mdformat-toc end -->

## Introduction

Validators in PQ-Orbit sign consensus messages using their preregistered
`leanXMSS` key (`validator_pq_pubkeys[validator_index]`).

## Attestation duties

At the start of each epoch (or using 1-epoch RANDAO lookahead), a validator
queries `get_epoch_attester_indices(state, epoch)`:

- **Core validators** (`CORE_ATTESTER_CAP` largest active validators by
  effective balance) are assigned an attestation duty in every epoch.
- **Orbit validators** (`ORBIT_ATTESTER_CAP` uniformly sampled validators from
  the non-core active set) are assigned an attestation duty only in epochs where
  they are sampled.
- Because `leanXMSS` signatures are not aggregated without `leanVM`, each
  participating validator contributes its individual 2,200-byte `PQSignature` to
  `Attestation.signatures`, ordered by sorted `ValidatorIndex`.

## Block proposals

Every active validator remains eligible to propose blocks with probability
proportional to effective balance (`compute_proposer_indices`). Proposers sign
`BeaconBlockBody.randao_reveal` (`DOMAIN_RANDAO`) and `SignedBeaconBlock`
(`DOMAIN_BEACON_PROPOSER`) with their `leanXMSS` key and pack at most
`MAX_ATTESTATION_SIGNATURES_PER_BLOCK` total attestation signatures per block.
