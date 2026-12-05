"""Commands, provider identities and observations shared by job runners."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Literal, Protocol

JobState = Literal[
    "pending", "running", "succeeded", "failed", "timed_out", "cancelling", "cancelled", "missing", "unknown"
]


def validate_label(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9](?:[-_.a-zA-Z0-9]{0,61}[a-zA-Z0-9])?", value):
        raise ValueError("Run and job IDs must be nonempty Kubernetes label values of at most 63 characters")


def resource_name(run_id: str, job_id: str) -> str:
    validate_label(run_id)
    validate_label(job_id)
    digest = hashlib.sha256(f"{run_id}\0{job_id}".encode()).hexdigest()
    return "ergora-" + digest[:40]


@dataclass(frozen=True, slots=True)
class JobSpec:
    run_id: str
    job_id: str
    command: tuple[str, ...]
    timeout_seconds: int
    image: str | None = None
    gpu_count: int = 0
    backoff_limit: int = 0
    working_directory: str | None = None

    def __post_init__(self) -> None:
        validate_label(self.run_id)
        validate_label(self.job_id)
        if (
            not isinstance(self.command, tuple)
            or not self.command
            or any(not isinstance(arg, str) or "\0" in arg for arg in self.command)
            or not self.command[0]
        ):
            raise ValueError("Job command requires a tuple of literal arguments and an executable")
        if type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 2_147_483_647:
            raise ValueError("Job deadline must be a positive bounded number of whole seconds")
        if type(self.backoff_limit) is not int or not 0 <= self.backoff_limit <= 6:
            raise ValueError("Job backoff limit must be between zero and six")
        if type(self.gpu_count) is not int or not 0 <= self.gpu_count <= 1024:
            raise ValueError("GPU count must be a nonnegative integer of at most 1024")
        if self.working_directory is not None and (
            not isinstance(self.working_directory, str) or not self.working_directory or "\0" in self.working_directory
        ):
            raise ValueError("Invalid job working directory")


@dataclass(frozen=True, slots=True)
class JobHandle:
    runner: str
    run_id: str
    job_id: str
    uid: str
    namespace: str = ""
    context: str = ""
    controller_label: str = ""


@dataclass(frozen=True, slots=True)
class JobObservation:
    state: JobState
    returncode: int | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class JobArtifacts:
    """Complete named byte streams, including provider metadata when available."""

    files: tuple[tuple[str, bytes], ...]


class JobRunner(Protocol):
    def submit(self, spec: JobSpec) -> JobHandle: ...
    def observe(self, handle: JobHandle, *, cancellation_requested: bool = False) -> JobObservation: ...
    def cancel(self, handle: JobHandle) -> JobObservation: ...
    def fetch_artifacts(self, handle: JobHandle) -> JobArtifacts: ...
