"""Pluggable read-only multi-cluster resource allocator observation contracts.

Public built-in adapters cover Slurm and Kubernetes. Site-specific or private
cluster adapters load only when explicitly opted in (``include_plugins=True``)
from entry points or POSIX owner-only local plugin files (``0o700``/``0o600``)
so no private infrastructure details enter the core package.
"""

from __future__ import annotations

import errno
import hashlib
import importlib.abc
import importlib.metadata
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

ReleaseVerdict = Literal["released", "not_allocated", "active", "unknown"]

_ALLOCATOR_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_SLURM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}$")
_K8S_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
_K8S_CONTEXT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,255}$")
_SLURM_ACTIVE_STATES = frozenset(
    {
        "PENDING",
        "CONFIGURING",
        "RUNNING",
        "COMPLETING",
        "SUSPENDED",
        "STOPPED",
        "SIGNALING",
        "STAGE_OUT",
        "REQUEUED",
        "RESIZING",
    }
)
_SLURM_TERMINAL_STATES = frozenset(
    {
        "COMPLETED",
        "FAILED",
        "CANCELLED",
        "TIMEOUT",
        "NODE_FAIL",
        "OUT_OF_MEMORY",
        "PREEMPTED",
        "BOOT_FAIL",
        "DEADLINE",
    }
)
_K8S_TERMINAL_PHASES = frozenset({"Succeeded", "Failed"})
_K8S_ACTIVE_PHASES = frozenset({"Pending", "Running"})

PLUGIN_ENTRY_POINT_GROUP = "ergora.cluster_allocators"
PLUGIN_DIR_ENV = "ERGORA_CLUSTER_ALLOCATOR_PLUGIN_DIR"
PLUGIN_FILES_ENV = "ERGORA_CLUSTER_ALLOCATOR_PLUGINS"

CommandRunner = Callable[[list[str], float], subprocess.CompletedProcess[bytes]]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_timeout(timeout: float) -> float:
    if not isinstance(timeout, int | float) or isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be a finite positive number of seconds")
    return float(timeout)


def _default_run_command(argv: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        argv,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def _run_safely(
    runner: CommandRunner,
    argv: list[str],
    timeout: float,
) -> tuple[subprocess.CompletedProcess[bytes] | None, str | None]:
    try:
        return runner(argv, timeout), None
    except subprocess.TimeoutExpired:
        return None, f"Command {argv[0]!r} timed out after {timeout}s"
    except FileNotFoundError:
        return None, f"Command {argv[0]!r} is not installed or not on PATH"
    except OSError as error:
        return None, f"Command {argv[0]!r} failed to launch: {error}"


def _validate_identifier(value: str, pattern: re.Pattern[str], label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _unknown_observation(
    target: tuple[str, str, str | None],
    job_state: str,
    reason: str,
    raw: bytes = b"",
    details: dict[str, Any] | None = None,
) -> JobReleaseObservation:
    allocator, job_id, scope = target
    return JobReleaseObservation(
        allocator=allocator,
        job_id=job_id,
        scope=scope,
        job_state=job_state,
        release_verdict="unknown",
        safe_to_reuse_conflicting_allocation=False,
        observed_at=_utc_now(),
        raw_sha256=_sha256_bytes(raw),
        reason=reason,
        details=details or {},
    )


@dataclass(frozen=True)
class JobReleaseObservation:
    """Read-only, honest observation of a cluster job's resource release state."""

    allocator: str
    job_id: str
    scope: str | None
    job_state: str
    release_verdict: ReleaseVerdict
    safe_to_reuse_conflicting_allocation: bool
    observed_at: str
    raw_sha256: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)
    schema_version: int = 1

    def __post_init__(self) -> None:
        expected_safe = self.release_verdict in ("released", "not_allocated")
        if self.safe_to_reuse_conflicting_allocation != expected_safe:
            raise ValueError(
                "safe_to_reuse_conflicting_allocation must be True if and only if "
                "release_verdict is 'released' or 'not_allocated'"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "allocator": self.allocator,
            "job_id": self.job_id,
            "scope": self.scope,
            "job_state": self.job_state,
            "release_verdict": self.release_verdict,
            "safe_to_reuse_conflicting_allocation": self.safe_to_reuse_conflicting_allocation,
            "observed_at": self.observed_at,
            "raw_sha256": self.raw_sha256,
            "reason": self.reason,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class QuotaSnapshot:
    """Read-only snapshot of cluster partition/namespace/pool capacity."""

    allocator: str
    scope: str
    observed_at: str
    raw_sha256: str
    resources: dict[str, Any]
    note: str
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "allocator": self.allocator,
            "scope": self.scope,
            "observed_at": self.observed_at,
            "raw_sha256": self.raw_sha256,
            "resources": dict(self.resources),
            "note": self.note,
        }


class ClusterAllocator(ABC):
    """Read-only adapter contract for observing multi-node cluster allocators."""

    name: str
    description: str

    @abstractmethod
    def probe(self) -> dict[str, Any]:
        """Check local CLI availability without mutating cluster state."""

    @abstractmethod
    def observe_job_release(
        self,
        job_id: str,
        *,
        scope: str | None = None,
        timeout: float = 30.0,
    ) -> JobReleaseObservation:
        """Inspect whether a specific cluster job's resources have been released."""

    @abstractmethod
    def observe_quota(
        self,
        *,
        scope: str | None = None,
        timeout: float = 30.0,
    ) -> QuotaSnapshot:
        """Read current partition, namespace, or pool quota metadata."""


def _slurm_base_state(raw_state: str) -> str:
    token = raw_state.strip().split()[0] if raw_state.strip() else ""
    return token.rstrip("+").upper()


def _matches_slurm_job(row_id: str, job_id: str) -> bool:
    if not row_id or "." in row_id:
        return False
    return row_id == job_id or row_id.startswith((f"{job_id}_", f"{job_id}+"))


def _parse_slurm_sacct_rows(stdout: bytes, job_id: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split("|")
        if len(parts) < 7:
            continue
        job_id_col = parts[0].strip()
        raw_id_col = parts[1].strip()
        if "." in job_id_col or "." in raw_id_col:
            continue
        if _matches_slurm_job(job_id_col, job_id) or _matches_slurm_job(raw_id_col, job_id):
            rows.append(
                {
                    "job_id": job_id_col or raw_id_col,
                    "job_id_raw": raw_id_col,
                    "state": parts[2].strip(),
                    "nodelist": parts[3].strip(),
                    "elapsed_raw": parts[4].strip(),
                    "end": parts[5].strip(),
                    "exit_code": parts[6].strip(),
                }
            )
    return rows


def _parse_slurm_squeue_rows(stdout: bytes, job_id: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.strip().split("|")
        if len(parts) < 5:
            continue
        job_id_col = parts[0].strip()
        raw_id_col = parts[1].strip()
        if "." in job_id_col or "." in raw_id_col:
            continue
        if _matches_slurm_job(job_id_col, job_id) or _matches_slurm_job(raw_id_col, job_id):
            rows.append(
                {
                    "job_id": job_id_col or raw_id_col,
                    "job_id_raw": raw_id_col,
                    "state": parts[2].strip(),
                    "nodelist": parts[3].strip(),
                    "elapsed": parts[4].strip(),
                }
            )
    return rows


def _classify_slurm_row(row: dict[str, str]) -> tuple[ReleaseVerdict, str]:
    base_state = _slurm_base_state(row["state"])
    if base_state in _SLURM_ACTIVE_STATES:
        return "active", f"Slurm job {row['job_id']} is still active ({row['state']})"
    if base_state not in _SLURM_TERMINAL_STATES:
        return "unknown", f"Unrecognized Slurm state {row['state']!r} on {row['job_id']}"
    nodelist = row["nodelist"].strip()
    no_nodes = nodelist in ("", "None assigned", "(None)", "None")
    elapsed_zero = row["elapsed_raw"].isdigit() and int(row["elapsed_raw"]) == 0
    if no_nodes and elapsed_zero:
        return "not_allocated", f"Slurm job {row['job_id']} ended ({row['state']}) with zero assigned nodes"
    end_time = row["end"].strip()
    if end_time and end_time not in ("Unknown", "None", "N/A"):
        return "released", f"Slurm accounting recorded terminal state {row['state']} with end time {end_time}"
    return "unknown", f"Slurm terminal state {row['state']!r} on {row['job_id']} lacks a confirmed end timestamp"


def _aggregate_slurm_rows(rows: list[dict[str, str]]) -> tuple[str, ReleaseVerdict, str]:
    classified = [_classify_slurm_row(row) for row in rows]
    verdicts = [item[0] for item in classified]
    states = sorted({row["state"] for row in rows})
    summary_state = states[0] if len(states) == 1 else ",".join(states)
    if "active" in verdicts:
        reason = next(msg for verdict, msg in classified if verdict == "active")
        return summary_state, "active", reason
    if "unknown" in verdicts:
        reason = next(msg for verdict, msg in classified if verdict == "unknown")
        return summary_state, "unknown", reason
    if all(verdict == "not_allocated" for verdict in verdicts):
        return summary_state, "not_allocated", classified[0][1]
    return summary_state, "released", f"All {len(rows)} matching Slurm job record(s) confirmed released"


class SlurmAllocator(ClusterAllocator):
    """Read-only Slurm allocator observer using sacct -X, squeue, and sinfo.

    In ``observe_job_release``, ``scope`` selects a Slurm cluster name (``-M``).
    In ``observe_quota``, ``scope`` selects a Slurm partition name (``-p``).
    """

    name = "slurm"
    description = "Read-only Slurm job release and partition capacity observer (sacct/squeue/sinfo)."

    def __init__(self, *, runner: CommandRunner = _default_run_command) -> None:
        self._runner = runner

    def probe(self) -> dict[str, Any]:
        bins = {cmd: shutil.which(cmd) for cmd in ("sacct", "squeue", "sinfo")}
        return {
            "allocator": self.name,
            "available": bool(bins["sacct"] or bins["squeue"]),
            "executables": bins,
        }

    def observe_job_release(
        self,
        job_id: str,
        *,
        scope: str | None = None,
        timeout: float = 30.0,
    ) -> JobReleaseObservation:
        valid_id = _validate_identifier(job_id, _SLURM_ID_RE, "Slurm job ID")
        valid_cluster = _validate_identifier(scope, _SLURM_ID_RE, "Slurm cluster") if scope else None
        limit = _validate_timeout(timeout)

        target = (self.name, valid_id, valid_cluster)
        squeue_argv = ["squeue", "-h", "-j", valid_id, "-o", "%i|%A|%T|%N|%M"]
        if valid_cluster:
            squeue_argv.extend(["-M", valid_cluster])
        squeue_proc, squeue_err = _run_safely(self._runner, squeue_argv, limit)
        if squeue_err is not None:
            return _unknown_observation(target, "UNAVAILABLE", squeue_err)
        if squeue_proc is not None and squeue_proc.returncode == 0:
            active_rows = _parse_slurm_squeue_rows(squeue_proc.stdout, valid_id)
            if active_rows:
                return JobReleaseObservation(
                    allocator=self.name,
                    job_id=valid_id,
                    scope=valid_cluster,
                    job_state=active_rows[0]["state"],
                    release_verdict="active",
                    safe_to_reuse_conflicting_allocation=False,
                    observed_at=_utc_now(),
                    raw_sha256=_sha256_bytes(squeue_proc.stdout),
                    reason=f"{len(active_rows)} matching Slurm job/array task(s) remain active in squeue",
                    details={"source": "squeue", "rows": active_rows},
                )

        sacct_argv = [
            "sacct",
            "-X",
            "-j",
            valid_id,
            "--parsable2",
            "--noheader",
            "--format=JobID,JobIDRaw,State,NodeList,ElapsedRaw,End,ExitCode",
        ]
        if valid_cluster:
            sacct_argv.extend(["-M", valid_cluster])
        sacct_proc, sacct_err = _run_safely(self._runner, sacct_argv, limit)
        if sacct_err is not None or sacct_proc is None:
            return _unknown_observation(target, "UNAVAILABLE", sacct_err or "sacct unavailable")
        if sacct_proc.returncode != 0:
            return _unknown_observation(
                target,
                "UNAVAILABLE",
                f"sacct failed with return code {sacct_proc.returncode}",
                sacct_proc.stderr or sacct_proc.stdout,
                {"source": "sacct", "returncode": sacct_proc.returncode},
            )

        rows = _parse_slurm_sacct_rows(sacct_proc.stdout, valid_id)
        if not rows:
            return _unknown_observation(
                target,
                "NOT_FOUND",
                "Job ID not found in Slurm queue or accounting records",
                sacct_proc.stdout,
                {"source": "sacct"},
            )

        summary_state, verdict, reason = _aggregate_slurm_rows(rows)
        return JobReleaseObservation(
            allocator=self.name,
            job_id=valid_id,
            scope=valid_cluster,
            job_state=summary_state,
            release_verdict=verdict,
            safe_to_reuse_conflicting_allocation=verdict in ("released", "not_allocated"),
            observed_at=_utc_now(),
            raw_sha256=_sha256_bytes(sacct_proc.stdout),
            reason=reason,
            details={"source": "sacct", "rows": rows},
        )

    def observe_quota(
        self,
        *,
        scope: str | None = None,
        timeout: float = 30.0,
    ) -> QuotaSnapshot:
        valid_partition = _validate_identifier(scope, _SLURM_ID_RE, "Slurm partition") if scope else None
        limit = _validate_timeout(timeout)
        argv = ["sinfo", "-h", "-o", "%P|%D|%T|%G"]
        if valid_partition:
            argv.extend(["-p", valid_partition])
        proc, err = _run_safely(self._runner, argv, limit)
        if err is not None or proc is None:
            raise ValueError(err or "sinfo unavailable")
        if proc.returncode != 0:
            raise ValueError(f"sinfo failed with exit code {proc.returncode}")
        partitions: list[dict[str, Any]] = []
        for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            parts = line.strip().split("|")
            if len(parts) < 4:
                continue
            partitions.append(
                {
                    "partition": parts[0].strip(),
                    "nodes": int(parts[1]) if parts[1].strip().isdigit() else parts[1].strip(),
                    "state": parts[2].strip(),
                    "gres": parts[3].strip(),
                }
            )
        return QuotaSnapshot(
            allocator=self.name,
            scope=valid_partition or "all-partitions",
            observed_at=_utc_now(),
            raw_sha256=_sha256_bytes(proc.stdout),
            resources={"partitions": partitions},
            note="Partition-level node and GRES summary from sinfo; does not bind to a single job lease.",
        )


def _safe_nonneg_int(value: Any) -> int | None:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _k8s_job_terminal_condition(conditions: list[Any]) -> str | None:
    for item in conditions:
        if not isinstance(item, dict):
            continue
        cond_type = item.get("type")
        if cond_type in ("Complete", "Failed") and str(item.get("status", "")).lower() == "true":
            return str(cond_type)
    return None


def _inspect_k8s_pods(pods_doc: dict[str, Any]) -> tuple[list[str], bool]:
    raw_pods = pods_doc.get("items")
    raw_items: list[Any] = raw_pods if isinstance(raw_pods, list) else []
    pod_phases: list[str] = []
    terminating_pod = False
    for pod in raw_items:
        if not isinstance(pod, dict):
            pod_phases.append("Unknown")
            continue
        raw_st = pod.get("status")
        raw_meta = pod.get("metadata")
        st: dict[str, Any] = raw_st if isinstance(raw_st, dict) else {}
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        phase = str(st.get("phase", "Unknown"))
        pod_phases.append(phase)
        if meta.get("deletionTimestamp") and phase not in _K8S_TERMINAL_PHASES:
            terminating_pod = True
    return pod_phases, terminating_pod


def _k8s_verdict(
    counters: dict[str, int],
    terminal_cond: str | None,
    pod_phases: list[str],
    terminating_pod: bool,
) -> tuple[ReleaseVerdict, str]:
    if (
        counters["active"] > 0
        or counters["terminating"] > 0
        or terminating_pod
        or any(p in _K8S_ACTIVE_PHASES for p in pod_phases)
    ):
        return "active", "Kubernetes Job or one or more Pods remain active or terminating"
    if any(phase not in _K8S_TERMINAL_PHASES for phase in pod_phases):
        return "unknown", "One or more Kubernetes Pods report non-terminal/unknown phase"
    if terminal_cond is None:
        return "unknown", "Kubernetes Job has not reported a Complete or Failed condition"
    if not pod_phases and counters["succeeded"] == 0 and counters["failed"] == 0:
        return "not_allocated", f"Kubernetes Job ended ({terminal_cond}) with zero scheduled Pods"
    return (
        "released",
        f"Kubernetes Job reached {terminal_cond} with active=0, terminating=0, and all Pods terminal or deleted",
    )


def _classify_k8s_release(
    job_doc: dict[str, Any],
    pods_doc: dict[str, Any],
) -> tuple[str, ReleaseVerdict, str, dict[str, Any]]:
    raw_status = job_doc.get("status")
    if not isinstance(raw_status, dict):
        return "MALFORMED", "unknown", "Kubernetes Job status object is missing or malformed", {}
    if not isinstance(pods_doc.get("items"), list):
        return "MALFORMED", "unknown", "Kubernetes PodList items field is missing or malformed", {}
    counters: dict[str, int] = {}
    for key in ("active", "terminating", "succeeded", "failed"):
        parsed = _safe_nonneg_int(raw_status.get(key))
        if parsed is None:
            return "MALFORMED", "unknown", "Kubernetes Job status counters contain invalid non-integer values", {}
        counters[key] = parsed

    raw_conditions = raw_status.get("conditions")
    conditions: list[Any] = raw_conditions if isinstance(raw_conditions, list) else []
    terminal_cond = _k8s_job_terminal_condition(conditions)
    pod_phases, terminating_pod = _inspect_k8s_pods(pods_doc)
    details = {**counters, "terminal_condition": terminal_cond, "pod_phases": pod_phases}
    job_state = terminal_cond or (
        "Terminating" if counters["terminating"] > 0 else ("Active" if counters["active"] > 0 else "Pending")
    )
    verdict, reason = _k8s_verdict(counters, terminal_cond, pod_phases, terminating_pod)
    return job_state, verdict, reason, details


class KubernetesAllocator(ClusterAllocator):
    """Read-only Kubernetes Job release and ResourceQuota observer via kubectl."""

    name = "k8s"
    description = "Read-only Kubernetes batch/v1 Job release and ResourceQuota observer (kubectl)."

    def __init__(
        self,
        *,
        context: str | None = None,
        runner: CommandRunner = _default_run_command,
    ) -> None:
        self._context = _validate_identifier(context, _K8S_CONTEXT_RE, "kubectl context") if context else None
        self._runner = runner

    def _base_argv(self, namespace: str) -> list[str]:
        argv = ["kubectl"]
        if self._context:
            argv.extend(["--context", self._context])
        argv.extend(["-n", namespace])
        return argv

    def probe(self) -> dict[str, Any]:
        kubectl = shutil.which("kubectl")
        return {
            "allocator": self.name,
            "available": bool(kubectl),
            "executables": {"kubectl": kubectl},
            "context": self._context,
        }

    def _fetch_k8s_object(
        self,
        argv: list[str],
        limit: float,
        target: tuple[str, str, str | None],
        unavailable_state: str,
    ) -> tuple[dict[str, Any] | None, bytes, JobReleaseObservation | None]:
        proc, err = _run_safely(self._runner, argv, limit)
        if err is not None or proc is None:
            return None, b"", _unknown_observation(target, unavailable_state, err or "kubectl unavailable")
        if proc.returncode != 0:
            return (
                None,
                proc.stderr or proc.stdout,
                _unknown_observation(
                    target,
                    unavailable_state,
                    f"kubectl failed with exit code {proc.returncode}",
                    proc.stderr or proc.stdout,
                    {"returncode": proc.returncode},
                ),
            )
        try:
            doc = json.loads(proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            return (
                None,
                proc.stdout,
                _unknown_observation(target, "MALFORMED", f"Malformed JSON from kubectl: {error}", proc.stdout),
            )
        if not isinstance(doc, dict):
            return (
                None,
                proc.stdout,
                _unknown_observation(target, "MALFORMED", "kubectl output must be a JSON object", proc.stdout),
            )
        return doc, proc.stdout, None

    def observe_job_release(
        self,
        job_id: str,
        *,
        scope: str | None = None,
        timeout: float = 30.0,
    ) -> JobReleaseObservation:
        valid_job = _validate_identifier(job_id, _K8S_NAME_RE, "Kubernetes Job name")
        namespace = _validate_identifier(scope or "default", _K8S_NAME_RE, "Kubernetes namespace")
        limit = _validate_timeout(timeout)
        target = (self.name, valid_job, namespace)

        job_doc, job_raw, job_failure = self._fetch_k8s_object(
            [*self._base_argv(namespace), "get", "job", valid_job, "-o", "json"],
            limit,
            target,
            "UNAVAILABLE",
        )
        if job_failure is not None or job_doc is None:
            return job_failure or _unknown_observation(target, "UNAVAILABLE", "kubectl job fetch failed")

        pods_doc, pods_raw, pods_failure = self._fetch_k8s_object(
            [*self._base_argv(namespace), "get", "pods", "-l", f"job-name={valid_job}", "-o", "json"],
            limit,
            target,
            "PODS_UNAVAILABLE",
        )
        if pods_failure is not None or pods_doc is None:
            return pods_failure or _unknown_observation(target, "PODS_UNAVAILABLE", "kubectl pods fetch failed")

        job_state, verdict, reason, details = _classify_k8s_release(job_doc, pods_doc)
        return JobReleaseObservation(
            allocator=self.name,
            job_id=valid_job,
            scope=namespace,
            job_state=job_state,
            release_verdict=verdict,
            safe_to_reuse_conflicting_allocation=verdict in ("released", "not_allocated"),
            observed_at=_utc_now(),
            raw_sha256=_sha256_bytes(job_raw + b"\n" + pods_raw),
            reason=reason,
            details=details,
        )

    def observe_quota(
        self,
        *,
        scope: str | None = None,
        timeout: float = 30.0,
    ) -> QuotaSnapshot:
        namespace = _validate_identifier(scope or "default", _K8S_NAME_RE, "Kubernetes namespace")
        limit = _validate_timeout(timeout)
        proc, err = _run_safely(
            self._runner, [*self._base_argv(namespace), "get", "resourcequota", "-o", "json"], limit
        )
        if err is not None or proc is None:
            raise ValueError(err or "kubectl unavailable")
        if proc.returncode != 0:
            raise ValueError(f"kubectl get resourcequota failed with exit code {proc.returncode}")
        try:
            payload = json.loads(proc.stdout.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Malformed JSON from kubectl get resourcequota: {error}") from None
        raw_items = payload.get("items") if isinstance(payload, dict) else None
        items: list[Any] = raw_items if isinstance(raw_items, list) else []
        quotas = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_meta = item.get("metadata")
            raw_st = item.get("status")
            meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
            st: dict[str, Any] = raw_st if isinstance(raw_st, dict) else {}
            quotas.append({"name": meta.get("name"), "hard": st.get("hard", {}), "used": st.get("used", {})})
        return QuotaSnapshot(
            allocator=self.name,
            scope=namespace,
            observed_at=_utc_now(),
            raw_sha256=_sha256_bytes(proc.stdout),
            resources={"resource_quotas": quotas},
            note="Namespace-level ResourceQuota from kubectl; does not attest lease-specific release.",
        )


def default_plugin_directory() -> Path:
    override = os.environ.get(PLUGIN_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "ergora-plugins" / "cluster_allocators"


_MAX_PLUGIN_BYTES = 1_048_576


def _is_user_private_group(st_uid: int, st_gid: int, uid: int) -> bool:
    if st_uid != uid or st_gid != os.getegid():
        return False
    import grp
    import pwd

    try:
        user_name = pwd.getpwuid(uid).pw_name
        group = grp.getgrgid(st_gid)
    except KeyError:
        return False
    if group.gr_name != user_name:
        return False
    if any(member != user_name for member in group.gr_mem):
        return False
    return all(entry.pw_uid == uid for entry in pwd.getpwall() if entry.pw_gid == st_gid)


def _validate_ancestors(target: Path, uid: int) -> None:
    current = target.parent
    while True:
        st = os.lstat(current)
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"Refusing symlink ancestor in plugin path: {current}")
        if st.st_uid not in (uid, 0):
            raise ValueError(f"Refusing ancestor directory not owned by current user or root: {current}")
        sticky = bool(st.st_mode & stat.S_ISVTX)
        if (st.st_mode & 0o002) and not sticky:
            raise ValueError(f"Refusing world-writable non-sticky ancestor directory: {current}")
        if (st.st_mode & 0o020) and not sticky and not _is_user_private_group(st.st_uid, st.st_gid, uid):
            raise ValueError(f"Refusing group-writable ancestor directory: {current}")
        parent = current.parent
        if parent == current:
            break
        current = parent


def _check_owner_only_stat(abs_path: Path, st: os.stat_result, uid: int, *, expect_dir: bool) -> None:
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"Refusing symlink plugin path: {abs_path}")
    if expect_dir and not stat.S_ISDIR(st.st_mode):
        raise ValueError(f"Expected plugin directory: {abs_path}")
    if not expect_dir and not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Expected regular plugin file: {abs_path}")
    if st.st_uid not in (uid, 0):
        raise ValueError(f"Plugin path {abs_path} is not owned by current user")
    if st.st_mode & 0o077:
        raise ValueError(
            f"Plugin path {abs_path} must be strictly owner-only (0o700 dir / 0o600 file); "
            f"got mode {oct(st.st_mode & 0o777)}"
        )


def _validate_owner_only_path(path: Path, *, expect_dir: bool) -> None:
    if os.name != "posix":
        raise ValueError("Local filesystem allocator plugins require POSIX owner-only permissions")
    uid = os.geteuid()
    abs_path = Path(os.path.abspath(path))
    _validate_ancestors(abs_path, uid)
    _check_owner_only_stat(abs_path, os.lstat(abs_path), uid, expect_dir=expect_dir)


class _VerifiedSourceLoader(importlib.abc.SourceLoader):
    def __init__(self, path: Path, raw_bytes: bytes) -> None:
        self._path = str(path)
        self._raw_bytes = raw_bytes

    def get_filename(self, fullname: str) -> str:
        return self._path

    def get_data(self, path: bytes | str) -> bytes:
        if os.fsdecode(path) != self._path:
            raise OSError(f"Unexpected plugin data path: {path!r}")
        return self._raw_bytes


def _read_verified_plugin_bytes(path: Path) -> tuple[Path, bytes]:
    if os.name != "posix":
        raise ValueError("Local filesystem allocator plugins require POSIX owner-only permissions")
    uid = os.geteuid()
    abs_path = Path(os.path.abspath(path))
    _validate_owner_only_path(abs_path.parent, expect_dir=True)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(abs_path, flags)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError(f"Refusing symlink plugin path: {abs_path}") from None
        raise
    try:
        _check_owner_only_stat(abs_path, os.fstat(fd), uid, expect_dir=False)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_PLUGIN_BYTES:
                raise ValueError(f"Plugin file exceeds {_MAX_PLUGIN_BYTES} bytes: {abs_path}")
            chunks.append(chunk)
    finally:
        os.close(fd)
    return abs_path, b"".join(chunks)


def _load_plugin_module(path: Path) -> Mapping[str, ClusterAllocator]:
    abs_path, raw_bytes = _read_verified_plugin_bytes(path)
    module_name = f"ergora_local_allocator_plugin_{hashlib.sha256(str(abs_path).encode('utf-8')).hexdigest()[:12]}"
    loader = _VerifiedSourceLoader(abs_path, raw_bytes)
    spec = importlib.util.spec_from_loader(module_name, loader, origin=str(abs_path))
    if spec is None:
        raise ValueError(f"Could not create module loader for plugin: {abs_path}")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    registrar = getattr(module, "register_allocators", None)
    if not callable(registrar):
        raise ValueError(f"Plugin {path.name} must define callable register_allocators()")
    registered = registrar()
    if not isinstance(registered, Mapping):
        raise ValueError(f"Plugin {path.name} register_allocators() must return a mapping")
    return registered


def _register_checked(
    target: dict[str, ClusterAllocator],
    reserved: frozenset[str],
    plugin_sources: dict[str, str],
    entries: Mapping[str, Any],
    source: str,
    errors: list[dict[str, str]],
) -> None:
    for name, adapter in entries.items():
        if not isinstance(name, str) or not _ALLOCATOR_NAME_RE.fullmatch(name):
            errors.append({"source": source, "error": f"Invalid allocator name: {name!r}"})
            continue
        if name in reserved:
            errors.append({"source": source, "error": f"Plugin cannot override built-in allocator {name!r}"})
            continue
        if not isinstance(adapter, ClusterAllocator):
            errors.append({"source": source, "error": f"Allocator {name!r} is not a ClusterAllocator instance"})
            continue
        if name in plugin_sources:
            target.pop(name, None)
            errors.append({"source": source, "error": f"Duplicate allocator name {name!r}, first registered by {plugin_sources[name]}"})
            continue
        plugin_sources[name] = source
        target[name] = adapter


def _collect_local_plugin_files(
    plugin_dir: Path | None,
    errors: list[dict[str, str]],
) -> list[Path]:
    files: list[Path] = []
    if plugin_dir is None:
        explicit = os.environ.get(PLUGIN_FILES_ENV, "").strip()
        if explicit:
            files.extend(Path(raw.strip()).expanduser() for raw in explicit.split(os.pathsep) if raw.strip())
        target_dir = default_plugin_directory()
    else:
        target_dir = plugin_dir

    if target_dir.exists() or target_dir.is_symlink():
        try:
            _validate_owner_only_path(target_dir, expect_dir=True)
            files.extend(
                sorted(
                    candidate
                    for candidate in target_dir.iterdir()
                    if candidate.suffix == ".py" and not candidate.name.startswith("_")
                )
            )
        except (OSError, ValueError) as error:
            errors.append({"source": str(target_dir), "error": str(error)})
    return files


def discover_allocators(
    *,
    include_plugins: bool = False,
    plugin_dir: Path | None = None,
) -> tuple[dict[str, ClusterAllocator], list[dict[str, str]]]:
    """Return built-in public allocators, plus validated out-of-tree plugins when opted in."""
    allocators: dict[str, ClusterAllocator] = {
        "slurm": SlurmAllocator(),
        "k8s": KubernetesAllocator(),
    }
    reserved = frozenset(allocators)
    errors: list[dict[str, str]] = []
    if not include_plugins:
        return allocators, errors

    plugin_sources: dict[str, str] = {}
    if plugin_dir is None:
        for entry_point in importlib.metadata.entry_points(group=PLUGIN_ENTRY_POINT_GROUP):
            try:
                loaded = entry_point.load()
                result = loaded() if callable(loaded) else loaded
                mapping = result if isinstance(result, Mapping) else {entry_point.name: result}
                _register_checked(allocators, reserved, plugin_sources, mapping, f"entry_point:{entry_point.name}", errors)
            except Exception as error:
                errors.append({"source": f"entry_point:{entry_point.name}", "error": str(error)})

    for plugin_file in _collect_local_plugin_files(plugin_dir, errors):
        try:
            registered = _load_plugin_module(plugin_file)
            _register_checked(allocators, reserved, plugin_sources, registered, str(plugin_file), errors)
        except Exception as error:
            errors.append({"source": str(plugin_file), "error": str(error)})

    return allocators, errors
