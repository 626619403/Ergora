"""Operator-selected JobRunner operations for frozen workflow tool nodes."""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path

from ergora.graph.kernel import WorkflowTool
from ergora.runtime.jobs import JobHandle, JobSpec, get_job_runner
from ergora.runtime.jobs.contract import resource_name
from ergora.storage.assets import (
    canonical_sha256,
    check_input_path,
    decode_record,
    read_raw,
    write_atomic_bytes,
    write_immutable_record,
)

TERMINAL = ("succeeded", "failed", "cancelled", "timed_out", "unknown", "missing", "cancelling", "not_dispatched")
_RESULT_LIMIT = 1_048_576


def prepare(provider, state, project_id, revision, request):
    project = state.project(project_id)
    if project["revision"] != revision:
        raise ValueError("Project revision changed before job admission")
    if not isinstance(request, dict) or not isinstance(request.get("command"), list):
        raise ValueError("A job request requires a literal command argument list")
    fields = {"command", "timeout_seconds"}
    if provider == "k8s":
        fields |= {"image", "namespace", "context"}
    optional = {"gpu_count", "backoff_limit", "working_directory"} if provider == "k8s" else set()
    if not fields <= request.keys() or request.keys() - fields - optional:
        raise ValueError(f"Job request requires {sorted(fields)} and supports optional {sorted(optional)}")
    intent = {**request, "provider": provider}
    if provider == "local":
        intent["working_directory"] = project["repo"]
    spec = _spec(intent, "admission", request["timeout_seconds"])
    if provider == "k8s":
        from ergora.runtime.jobs.k8s import render_manifest

        if not isinstance(request["context"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,255}", request["context"]):
            raise ValueError("Kubernetes job requires an explicit context")
        render_manifest(spec, request["namespace"])
        if shutil.which("kubectl") is None:
            raise ValueError("Kubernetes job dispatch requires kubectl on PATH")
    return intent


def _spec(intent, operation_id, timeout):
    return JobSpec(operation_id, "job", tuple(intent["command"]), timeout,
                   image=intent.get("image"), working_directory=intent.get("working_directory"),
                   gpu_count=intent.get("gpu_count", 0), backoff_limit=intent.get("backoff_limit", 0))


def _directory(state, operation_id) -> Path:
    if not isinstance(operation_id, str) or re.fullmatch("[0-9a-f]{32}", operation_id) is None:
        raise ValueError("Invalid graph job operation ID")
    return check_input_path(state.root / "graph-jobs" / operation_id, state.root)


def _runner(intent, folder):
    provider = intent["provider"]
    options = ({"directory": folder} if provider == "local"
               else {"namespace": intent["namespace"], "context": intent["context"]})
    return get_job_runner(provider, **options)


def _cancel_original(runner, folder, handle):
    try:
        write_atomic_bytes(folder / "cancel-attempt.json", handle.uid.encode("ascii"), exclusive=True)
    except FileExistsError:
        if read_raw(folder / "cancel-attempt.json", 1024) != handle.uid.encode("ascii"):
            raise ValueError("Job cancellation belongs to a different UID") from None
        return runner.observe(handle, cancellation_requested=True)
    return runner.cancel(handle)


def run(state, identity, timeout, stop_requested, *, deadline):
    operation_id, intent = identity["operation_id"], identity["intent"]
    request = {k: v for k, v in intent.items() if k != "provider" and not (intent["provider"] == "local" and k == "working_directory")}
    if prepare(intent["provider"], state, identity["project"], identity["project_revision"], request) != intent:
        raise ValueError("Graph job differs from its frozen admission")
    folder = _directory(state, operation_id)
    folder.mkdir(parents=True, exist_ok=False, mode=0o700)
    write_immutable_record(folder / "intent.json", identity)
    runner = _runner(intent, folder)
    def unsent():
        terminal = {"operation_id": operation_id, "status": "not_dispatched"}
        write_immutable_record(folder / "terminal.json", terminal)
        return terminal

    if stop_requested() or deadline - time.monotonic() < 1:
        return unsent()
    write_atomic_bytes(folder / "submit-attempt.json", operation_id.encode("ascii"), exclusive=True)
    remaining = int(min(timeout, deadline - time.monotonic(), intent["timeout_seconds"]))
    if stop_requested() or remaining < 1:
        return unsent()
    handle = runner.submit(_spec(intent, operation_id, remaining))
    try:
        write_immutable_record(folder / "handle.json", asdict(handle))
        observation = runner.observe(handle)
        while observation.state in {"pending", "running"}:
            if stop_requested() or time.monotonic() >= deadline:
                observation = _cancel_original(runner, folder, handle)
                while observation.state in {"pending", "running", "cancelling"} and time.monotonic() < deadline:
                    time.sleep(.025)
                    observation = runner.observe(handle)
                break
            time.sleep(.025)
            observation = runner.observe(handle)
    except BaseException:
        _cancel_original(runner, folder, handle)
        raise
    return _terminal(runner, folder, handle, observation)


def _terminal(runner, folder, handle, observation):
    if observation.state in {"pending", "running", "cancelling", "missing", "unknown"}:
        raise ValueError(f"Original job has no confirmed terminal receipt: {observation.state}")
    terminal = {"operation_id": handle.run_id, "status": observation.state}
    if observation.state == "succeeded":
        artifacts = runner.fetch_artifacts(handle)
        result = {"handle": asdict(handle), "observation": asdict(observation), "artifacts": {}}
        for name, raw in artifacts.files:
            entry = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
            if name == "stdout.txt" or name.startswith("logs/"):
                if len(raw) > _RESULT_LIMIT:
                    raise ValueError("Job output exceeds graph result capacity")
                entry["text"] = raw.decode("utf-8")
            result["artifacts"][name] = entry
        write_immutable_record(folder / "output.json", result)
        terminal["output_sha256"] = canonical_sha256(result)
    write_immutable_record(folder / "terminal.json", terminal)
    return terminal


def result(state, terminal):
    if terminal["status"] != "succeeded":
        raise ValueError(f"Job ended with {terminal['status']}")
    folder = _directory(state, terminal["operation_id"])
    output = decode_record(read_raw(folder / "output.json", _RESULT_LIMIT * 8))
    if canonical_sha256(output) != terminal["output_sha256"]:
        raise ValueError("Original job output digest differs from terminal receipt")
    return output


def observe(state, identity, request):
    folder = _directory(state, identity["operation_id"])
    intent = {k: v for k, v in identity["intent"].items() if k != "provider" and not (identity["intent"]["provider"] == "local" and k == "working_directory")}
    if canonical_sha256(intent) != canonical_sha256(request):
        raise ValueError("Job selection differs from its frozen input")
    try:
        saved = decode_record(read_raw(folder / "intent.json", _RESULT_LIMIT))
    except FileNotFoundError:
        return {"native_status": "unconfirmed"}
    if canonical_sha256(saved) != canonical_sha256(identity):
        raise ValueError("Job receipt differs from the original graph operation")
    try:
        terminal = decode_record(read_raw(folder / "terminal.json", 4096))
    except FileNotFoundError:
        return {"native_status": "unknown"}
    if terminal["operation_id"] != identity["operation_id"] or terminal["status"] not in TERMINAL:
        raise ValueError("Invalid original graph job terminal receipt")
    answer: dict = {"native_status": terminal["status"]}
    if terminal["status"] == "succeeded":
        answer["result"] = result(state, terminal)
    return answer


def reconcile(state, identity, request, *, cancel=False):
    """Re-read the original provider UID when submission returned but final publication was interrupted."""
    observed = observe(state, identity, request)
    folder = _directory(state, identity["operation_id"])
    if observed["native_status"] == "unconfirmed" and not (folder / "submit-attempt.json").exists():
        return {"native_status": "not_dispatched"}
    if observed["native_status"] != "unknown":
        return observed
    try:
        handle_raw = read_raw(folder / "handle.json", 4096)
    except FileNotFoundError:
        if not (folder / "submit-attempt.json").exists():
            return {"native_status": "not_dispatched"}
        if identity["intent"]["provider"] != "local":
            return {"native_status": "unknown"}
        native = folder / resource_name(identity["operation_id"], "job")
        handle_raw = read_raw(native / "handle.json", 4096)
    handle = JobHandle(**decode_record(handle_raw))
    if handle.run_id != identity["operation_id"] or handle.job_id != "job" or handle.runner != identity["intent"]["provider"]:
        raise ValueError("Saved Job handle differs from the original graph attempt")
    runner = _runner(identity["intent"], folder)
    observation = _cancel_original(runner, folder, handle) if cancel else runner.observe(handle)
    if observation.state in {"succeeded", "failed", "timed_out", "cancelled"}:
        _terminal(runner, folder, handle, observation)
        return observe(state, identity, request)
    return {"native_status": observation.state}


def registration(provider):
    node = {"capability": f"job.{provider}", "label": f"Run a {provider} job", "label_zh": f"运行 {provider} 作业",
            "input": "request", "output": "result", "authorization": "selected_command", "stop": "original_job"}
    return WorkflowTool(provider, node, partial(prepare, provider), run, result, observe,
                        terminal_statuses=TERMINAL, result_status="succeeded", reconcile=reconcile, requires_shell=True)
