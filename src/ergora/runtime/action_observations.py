"""Observe original actions through registered domain-owned native observers."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class FixedCheckJobIdentityError(ValueError):
    """The original native owner rejected the selected Job digest."""


@dataclass(frozen=True)
class FixedCheckStatus:
    operation_id: str
    job_sha256: str | None = None
    verify_pending: bool = False

    def __post_init__(self):
        if type(self.verify_pending) is not bool or (self.verify_pending and self.job_sha256 is None):
            raise ValueError('Pending fixed-check observation requires its exact original Job digest')
        if self.job_sha256 is not None and (not isinstance(self.job_sha256, str)
                or re.fullmatch('[a-f0-9]{64}', self.job_sha256) is None):
            raise ValueError('Candidate check job must be a SHA256 digest')


@dataclass(frozen=True)
class TrainingExecutionStatus:
    experiment_id: str


@dataclass(frozen=True)
class _ManagedTrainingLocator:
    """Bind one managed observation to the original native Run and raw attempt."""

    experiment_id: str
    workflow_id: str
    run_id: str
    job_id: str
    native_request_sha256: str
    attempt_sha256: str

    def __post_init__(self):
        label = {TrainingFullResult: 'Training full-result', TrainingScreenDecision: 'Training screen-decision',
                 TrainingGpuRelease: 'Training GPU release',
                 TrainingPendingExecution: 'Pending training execution'}[type(self)]
        if (not isinstance(self.experiment_id, str)
                or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', self.experiment_id) is None
                or self.workflow_id != 'perf-experiment/' + self.experiment_id
                or self.job_id != 'local-perf-' + self.experiment_id
                or not isinstance(self.run_id, str) or not 1 <= len(self.run_id) <= 128):
            raise ValueError(f'{label} observation requires the original experiment, workflow, Run and Job')
        for digest in (self.native_request_sha256, self.attempt_sha256):
            if not isinstance(digest, str) or re.fullmatch('[a-f0-9]{64}', digest) is None:
                raise ValueError(f'{label} observation requires the original raw request and attempt SHA256')


@dataclass(frozen=True)
class TrainingFullResult(_ManagedTrainingLocator):
    """Observe a verified full training result."""

    wait_for_live: bool = False

    def __post_init__(self):
        super().__post_init__()
        if type(self.wait_for_live) is not bool:
            raise ValueError('Training full-result live wait requires an explicit Boolean')


@dataclass(frozen=True)
class TrainingScreenDecision(_ManagedTrainingLocator):
    """Observe a complete screening decision under the original attempt."""


@dataclass(frozen=True)
class TrainingGpuRelease(_ManagedTrainingLocator):
    """Observe the accepted release of one selected original local GPU lease."""

    session_id: str
    lease_id: str

    def __post_init__(self):
        super().__post_init__()
        if (not isinstance(self.session_id, str) or re.fullmatch('[a-f0-9]{32}', self.session_id) is None
                or not isinstance(self.lease_id, str) or re.fullmatch('[a-f0-9]{64}', self.lease_id) is None):
            raise ValueError('Training GPU release requires the exact original pool session and lease')


@dataclass(frozen=True)
class TrainingPendingExecution(_ManagedTrainingLocator):
    """Observe the durably acknowledged original full-verification attempt while it is live."""


def require_identity(receipt, expected: dict, description: str) -> None:
    if not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError(f'{description} differs from the selected original action')


_require_identity = require_identity
_OBSERVERS: dict[type, Callable] = {}


def register_observer(action_type: type, reader: Callable) -> None:
    """Register the domain-owned native observer for a concrete action type."""
    _OBSERVERS[action_type] = reader


def observe(action: FixedCheckStatus | TrainingExecutionStatus | TrainingFullResult | TrainingScreenDecision
            | TrainingGpuRelease | TrainingPendingExecution,
            project: dict, home: Path, *, deadline: float | None = None,
            stop_requested=None, supervised_cleanup=None) -> dict:
    """Read the original owner receipt under an already selected project registration.

    Unknown or unregistered action types fail closed before native invocation.
    Domain packages own and register their observers explicitly; the nominated
    reader retains its existing admission, clock and cleanup, and no operation
    renews execution authority.
    """
    reader = _OBSERVERS.get(type(action))
    if reader is None:
        raise ValueError('Unsupported original action observation')
    return reader(action, project, home, deadline=deadline, stop_requested=stop_requested,
                  supervised_cleanup=supervised_cleanup)
