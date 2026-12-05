"""Verify an observation against its original selected fixed check."""

import re

from ergora.identity import canonical_sha256

PENDING_JOB_STATES = ("queued", "attempted")
FIXED_CHECK_TERMINAL = ("receipt_sha256", "fixed_results_sha256")


def original_check_evidence(opening, task, observation):
    source = task['source']
    if (not isinstance(observation, dict) or observation.get('project') != opening['project']
            or observation.get('stop_requested') is not False or type(observation.get('project_revision')) is not int
            or any(observation.get(key) != value for key, value in source.items() if key != 'pending')):
        raise ValueError('Task requires the exact successful original fixed check with confirmed cleanup')
    status = observation.get('status')
    if (source.get('pending') is True and status in PENDING_JOB_STATES
            and observation.get('cleanup_confirmed') is None
            and all(observation.get(key) is None for key in FIXED_CHECK_TERMINAL)):
        return canonical_sha256(observation), {'status': status}
    if (status == 'succeeded' and observation.get('cleanup_confirmed') is True
            and all(isinstance(observation.get(key), str) and re.fullmatch("[0-9a-f]{64}", observation[key]) for key in FIXED_CHECK_TERMINAL)):
        job = {'status': status, **{key: observation[key] for key in FIXED_CHECK_TERMINAL}}
        return canonical_sha256(observation), job if source.get('pending') is True else None
    raise ValueError('Task requires the exact successful original fixed check with confirmed cleanup')
