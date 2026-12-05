"""Frozen tool selections and exact-operation readback for checkpointed graphs."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from ergora.agents import workflow_tools
from ergora.autopilot import _owner_receipts
from ergora.autopilot._types import DispatchTicket, LeafOutcome
from ergora.runtime import budget_clock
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


def request(run, leaf, operation_id, *, round_number=None):
    return {"project": run["project"], "project_revision": run["project_revision"], "run_id": run["run_id"],
            "manifest_digest": run["manifest_digest"], "instance": leaf["path"], "round": run["round"] if round_number is None else round_number,
            "operation_id": operation_id, "binding": selection(run, leaf),
            "upstream": [{"instance": dep, "run_id": run["node_states"][dep]["last_run_id"],
                          "input_digest": run["node_states"][dep]["last_input_digest"],
                          "result_sha256": run["node_states"][dep]["output_sha256"]} for dep in leaf["depends_on"]]}


def verify_grant(directory, run):
    if not (run.get("admission") or {}).get("tool_bindings") and not (directory / "tool-grant.json").exists():
        return
    grant = decode_record(read_raw(directory / "tool-grant.json", 1_048_576))
    if not (run.get("admission") or {}).get("tool_bindings") or grant != {"run_id": run["run_id"], "manifest_digest": run["manifest_digest"],
                 "project_revision": run["project_revision"], "bindings": run["admission"]["tool_bindings"],
                 "clock": run["admission"]["tool_clock"]}:
        raise ValueError("Tool admission differs from the original operator grant")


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
    if record != request(run, leaf, entry["agent_run_id"], round_number=entry["round"]):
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
    return record, observed["result"]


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
    def record_terminal(terminal):
        write_immutable_record(ticket.input_dir / "terminal.json", terminal)
        _require_result(terminal["status"], binding["capability"])

    try:
        _owner_receipts.require_ticket(ctx.run_dir, ticket)
        remaining = deadline - time.monotonic()
        if stopped() or remaining < 1:
            raise ToolEnded("not_dispatched", binding["capability"])
        write_atomic_bytes(ticket.input_dir / "dispatch.json", canonical_json_bytes(_identity(record)), exclusive=True)
        terminal = tool.invoke(ctx.state, _identity(record), (deadline, deadline - time.monotonic()), stopped)
        result = tool.finish(ctx.state, terminal, record_terminal)
    except ToolEnded as error:
        return LeafOutcome(error.status, str(error), None, None, None, error=str(error))
    except (OSError, ValueError, RuntimeError) as error:
        return LeafOutcome("unknown", str(error), None, None, None, needs_reconciliation=True)
    return _outcome(record, result)
