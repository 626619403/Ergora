"""Frozen tool selections and exact-operation readback for checkpointed graphs."""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

from ergora.agents import workflow_tools
from ergora.autopilot import _agent_receipts, _owner_receipts, _store, benchmark, specialist_selection
from ergora.autopilot._types import DispatchTicket, LeafOutcome
from ergora.runtime import budget_clock
from ergora.runtime.jobs import JobHandle, get_job_runner
from ergora.storage.assets import (
    canonical_json_bytes,
    canonical_sha256,
    check_input_path,
    decode_record,
    read_raw,
    write_atomic_bytes,
    write_immutable_record,
)


class ToolEnded(ValueError):
    def __init__(self, status: str, capability: str):
        self.status = {"native_failed": "failed", "not_dispatched": "cancelled"}.get(status, status)
        super().__init__(f"{capability} ended with {status}")


def _require_result(status, capability):
    if status in {"failed", "timed_out", "cancelled", "native_failed", "not_dispatched"}:
        raise ToolEnded(status, capability)


def grant_clock(seconds):
    if sys.platform == "linux":
        return budget_clock.authorize(seconds)
    return {"utc": time.time(), "monotonic": time.monotonic()}


def remaining_budget(run):
    clock = run["admission"]["tool_clock"]
    seconds = run["config"]["budget"]["wall_seconds"]
    if "boot_id" in clock:
        budget_clock.validate(clock, seconds)
        return budget_clock.remaining(clock, seconds)
    wall = time.time() - clock["utc"]
    elapsed = time.monotonic() - clock["monotonic"]
    if min(wall, elapsed) < 0 or abs(wall - elapsed) > 5:
        raise ValueError("Original graph job clock changed; its deadline cannot be renewed")
    return seconds - max(wall, elapsed)


def selection(run, leaf):
    binding = run["admission"]["tool_bindings"][leaf["path"]]
    if binding["capability"] != leaf["capability"]:
        raise ValueError("Tool reservation differs from frozen graph capability")
    return binding


def request(state, run, leaf, operation_id, *, round_number=None):
    number = run["round"] if round_number is None else round_number
    binding = selection(run, leaf)
    extra = {}
    rule = run["config"].get("loop", {})
    if "benchmark" in rule and leaf["path"] == benchmark.JOB:
        directory = state.root / "autopilot" / "runs" / run["run_id"]
        previous = benchmark.read_round(directory, run, number - 1) if number > 1 else None
        if previous:
            _agent_receipts.verify_benchmark_successor(state, run, previous)
            extra["selection"] = previous["sources"]
            extra["round_sha256"] = canonical_sha256(previous)
        parameters = benchmark.data_argument(rule, previous)
        extra["parameters"] = parameters
        binding = benchmark.effective_binding(binding, rule, parameters)
    return {"project": run["project"], "project_revision": run["project_revision"], "run_id": run["run_id"],
            "manifest_digest": run["manifest_digest"], "instance": leaf["path"], "round": number,
            "operation_id": operation_id, "binding": binding, **extra,
            "upstream": [{"instance": dep, "run_id": run["node_states"][dep]["last_run_id"],
                          "input_digest": run["node_states"][dep]["last_input_digest"],
                          "result_sha256": run["node_states"][dep]["output_sha256"]} for dep in leaf["depends_on"]]}


def benchmark_grant(run):
    if binding := specialist_selection.benchmark_binding(run.get("config", {})):
        return {"benchmark_sha256": binding["sha256"]}
    return {}


def verify_grant(directory, run):
    if not (run.get("admission") or {}).get("tool_bindings") and not (directory / "tool-grant.json").exists():
        return
    grant = decode_record(read_raw(directory / "tool-grant.json", 1_048_576))
    if not (run.get("admission") or {}).get("tool_bindings") or grant != {"run_id": run["run_id"], "manifest_digest": run["manifest_digest"],
                 "project_revision": run["project_revision"], "bindings": run["admission"]["tool_bindings"],
                 "clock": run["admission"]["tool_clock"], **benchmark_grant(run)}:
        raise ValueError("Tool admission differs from the original operator grant")


def verify_open_round(directory, run):
    verify_grant(directory, run)
    if "benchmark" in run["config"].get("loop", {}) and (directory / "benchmark" / f"round-{run['round']}.json").exists():
        raise ValueError("Benchmark round already has an immutable verdict")


def prepare(directory, record):
    write_immutable_record(directory / "tool.json", record)
    digest = canonical_sha256(record)
    return {"digest": digest, "request": {"task_sha256": digest, "prompt_bytes": 0}}


def original(directory, digest):
    record = decode_record(read_raw(Path(directory) / "tool.json", 1_048_576))
    if canonical_sha256(record) != digest:
        raise ValueError("Tool request differs from its reserved input digest")
    return record


def _identity(record):
    return workflow_tools.operation_identity(record["project"], record["project_revision"],
                                             record["binding"]["intent"], record["operation_id"])


def document(record, result):
    if "parameters" in record:
        result = benchmark.measurement(record, result)
    return {"summary": record["binding"]["capability"], "artifacts": {
        "response": json.dumps(result, allow_nan=False, ensure_ascii=False, sort_keys=True)}}


def _outcome(record, result):
    doc = document(record, result)
    return LeafOutcome("succeeded", doc["summary"], None, canonical_sha256(doc), doc["artifacts"]["response"][:8192])


def inspect(state, run, leaf, entry, *, recover=False, cancel=False):
    directory = state.root / "autopilot" / "runs" / run["run_id"]
    source = check_input_path(Path(entry["input_dir"]), directory)
    if source.parent != directory / "inputs":
        raise ValueError("Tool receipt is outside its original run")
    verify_grant(directory, run)
    record = original(source, entry["input_digest"])
    if record != request(state, run, leaf, entry["agent_run_id"], round_number=entry["round"]):
        raise ValueError("Tool attempt differs from its original round or binding")
    tool = workflow_tools.resolve(leaf["capability"])
    args = state, _identity(record), record["binding"]["request"]
    if recover and not (source / "dispatch.json").exists():
        if tool.observe(*args)["native_status"] == "unconfirmed":
            raise ToolEnded("not_dispatched", leaf["capability"])
        raise ValueError("Provider has original evidence outside the recorded dispatch")
    observed = tool.reconcile(*args, cancel=cancel) if recover and tool.reconcile else tool.observe(*args)
    status = observed["native_status"]
    _require_result(status, leaf["capability"])
    if status != tool.result_status or "result" not in observed:
        raise ValueError(f"Original {leaf['capability']} operation has status {status}")
    result = observed["result"]
    if "parameters" in record:
        _verify_benchmark_result(state, record, result, source)
    return record, result


def _verify_benchmark_result(state, record, result, source):
    folder = state.root / "graph-jobs" / record["operation_id"]
    handle = JobHandle(**result["handle"])
    terminal = {"operation_id": record["operation_id"], "status": "succeeded", "output_sha256": canonical_sha256(result)}
    if (decode_record(read_raw(source / "dispatch.json", 65_536)) != _identity(record)
            or read_raw(folder / "submit-attempt.json", 128) != record["operation_id"].encode()
            or decode_record(read_raw(folder / "terminal.json", 4096)) != terminal
            or ((source / "terminal.json").exists() and decode_record(read_raw(source / "terminal.json", 4096)) != terminal)):
        raise ValueError("Benchmark differs from its original job dispatch and terminal receipt")
    if handle.runner == "local":
        artifacts = get_job_runner("local", directory=folder).fetch_artifacts(handle)
        names = {name for name, _ in artifacts.files}
        if names != result["artifacts"].keys() or (sys.platform == "linux" and "process-cleanup.json" not in names):
            raise ValueError("Local benchmark lacks original artifacts or cleanup")
        for name, data in artifacts.files:
            if result["artifacts"][name]["sha256"] != hashlib.sha256(data).hexdigest():
                raise ValueError("Local benchmark artifact changed after completion")
            if name == "process-cleanup.json":
                cleanup = decode_record(data)
                if cleanup.get("remaining_children") != [] or cleanup.get("model_waited") is not True:
                    raise ValueError("Local benchmark cleanup is incomplete")
    elif decode_record(read_raw(folder / "handle.json", 4096)) != result["handle"]:
        raise ValueError("Benchmark log belongs to a different Kubernetes Job")


def reconcile(state, run, leaf, entry, *, refresh=False, cancel=False):
    try:
        return _outcome(*inspect(state, run, leaf, entry, recover=refresh, cancel=cancel))
    except ToolEnded as error:
        return LeafOutcome(error.status, str(error), None, None, None, error=str(error))
    except (OSError, ValueError, RuntimeError) as error:
        return LeafOutcome("unknown", str(error), None, None, None, needs_reconciliation=True)


def execute(ctx, ticket: DispatchTicket, stopped):
    deadline = time.monotonic() + ticket.hard_timeout_seconds
    if ctx.clock is None and ticket.window_deadline is not None:
        deadline = min(deadline, ticket.window_deadline)
    record = original(ticket.input_dir, ticket.input_digest)
    binding = record["binding"]
    if record["operation_id"] != ticket.agent_run_id or record["instance"] != ticket.leaf["path"]:
        raise ValueError("Tool dispatch identity differs from its reservation")
    if record["run_id"] != ticket.run_id or record["project"] != ticket.project or record["project_revision"] != ticket.expected_revision:
        raise ValueError("Tool dispatch differs from its original project or run")
    tool = workflow_tools.resolve(binding["capability"])
    diagnostic = record.get("parameters", {}).get("mode") == "diagnostic"
    handle = ctx.state.root / "graph-jobs" / ticket.agent_run_id / "handle.json"

    def stop_job():
        if stopped():
            return True
        # job_tool checks this fence immediately before native submit and again while observing its UID.
        if diagnostic and deadline - time.monotonic() < 180 and not handle.exists():
            write_immutable_record(ticket.input_dir / "missing-evidence.json", {
                "operation_id": ticket.agent_run_id, "reason": "Less than 180 seconds remain for the diagnostic",
            })
            return True
        return False

    def record_terminal(terminal):
        write_immutable_record(ticket.input_dir / "terminal.json", terminal)
        _require_result(terminal["status"], binding["capability"])

    try:
        if "parameters" in record:
            _, run = _store.load_run_state(ctx.state, ticket.run_id)
            verify_open_round(ctx.run_dir, run)
            if record != request(ctx.state, run, ticket.leaf, ticket.agent_run_id):
                raise ValueError("Benchmark launch differs from its confirmed original selection")
        _owner_receipts.require_ticket(ctx.run_dir, ticket)
        remaining = deadline - time.monotonic()
        if stop_job() or remaining < 1:
            raise ToolEnded("not_dispatched", binding["capability"])
        write_atomic_bytes(ticket.input_dir / "dispatch.json", canonical_json_bytes(_identity(record)), exclusive=True)
        terminal = tool.invoke(ctx.state, _identity(record), (deadline, deadline - time.monotonic()), stop_job)
        result = tool.finish(ctx.state, terminal, record_terminal)
        return _outcome(record, result)
    except (ToolEnded, InterruptedError) as error:
        if (ticket.input_dir / "missing-evidence.json").exists():
            message = "Benchmark diagnostic not dispatched: less than 180 seconds remain"
            return LeafOutcome("timed_out", message, None, None, None, error=message)
        if isinstance(error, InterruptedError):
            return LeafOutcome("unknown", str(error), None, None, None, needs_reconciliation=True)
        return LeafOutcome(error.status, str(error), None, None, None, error=str(error))
    except (OSError, ValueError, RuntimeError) as error:
        return LeafOutcome("unknown", str(error), None, None, None, needs_reconciliation=True)
