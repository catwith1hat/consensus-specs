from eth_consensus_specs.test.helpers.forks import is_post_dynamic_finality


def initialize_ptc_window(spec, state):
    if is_post_dynamic_finality(spec):
        empty_previous_epoch = [
            spec.PayloadTimelinessCommittee(
                data=[spec.ValidatorIndex(0) for _ in range(spec.PTC_SIZE)]
            )
            for _ in range(spec.get_previous_epoch_length(state))
        ]
        ptcs = []
        current_epoch = spec.get_current_epoch(state)
        for e in range(1 + spec.MIN_SEED_LOOKAHEAD):
            epoch = spec.Epoch(current_epoch + e)
            start_slot = spec.get_epoch_start_slot(state, epoch)
            ptcs += [
                spec.compute_ptc(state, spec.Slot(start_slot + i))
                for i in range(spec.get_epoch_length(state, epoch))
            ]
        return spec.PayloadTimelinessCommitteeWindow(data=empty_previous_epoch + ptcs)

    empty_previous_epoch = [
        spec.PayloadTimelinessCommittee(data=[spec.ValidatorIndex(0) for _ in range(spec.PTC_SIZE)])
        for _ in range(spec.SLOTS_PER_EPOCH)
    ]
    ptcs = []
    current_epoch = spec.get_current_epoch(state)
    for e in range(1 + spec.MIN_SEED_LOOKAHEAD):
        epoch = spec.Epoch(current_epoch + e)
        start_slot = spec.compute_start_slot_at_epoch(epoch)
        ptcs += [
            spec.compute_ptc(state, spec.Slot(start_slot + i)) for i in range(spec.SLOTS_PER_EPOCH)
        ]
    return spec.PayloadTimelinessCommitteeWindow(data=empty_previous_epoch + ptcs)
