"""Construct a supported job runner with its provider-specific options."""

from ergora.runtime.jobs.contract import JobRunner
from ergora.runtime.jobs.k8s import KubernetesJobRunner
from ergora.runtime.jobs.local import LocalJobRunner


def get_job_runner(name: str, **options) -> JobRunner:
    if name == "local":
        return LocalJobRunner(**options)
    if name == "k8s":
        return KubernetesJobRunner(**options)
    raise ValueError(f"Unknown job runner: {name!r}")
