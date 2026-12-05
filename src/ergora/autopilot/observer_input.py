"""Read complete original Autopilot telemetry without acquiring a run lock."""

import hashlib
import math
from pathlib import Path, PureWindowsPath

from ergora.agents import mcp, runs
from ergora.autopilot import _agent_receipts, _checkpoints, _events, _owner_receipts, _receipts, _scheduler, _store
from ergora.autopilot.specialist_selection import verify_frozen_selection
from ergora.definitions import workflows
from ergora.evidence import agent_sources
from ergora.storage.assets import canonical_sha256, decode_record, parse_json, read_regular_bytes
from ergora.storage.state import State

_MAX_BYTES = 8 * 1024 * 1024


def _events_for(directory: Path, run: dict) -> list[dict]:
    events = []
    size = 0
    with _events._open_event_stream(directory / "events.jsonl") as stream:
        for seq, line in enumerate(_events._iter_bounded_lines(stream), 1):
            event = _events._parse_event_line(line)
            if (not line or not line.endswith(b"\n") or event is None or type(event.get("seq")) is not int
                    or event["seq"] != seq or event.get("run_id") != run["run_id"]
                    or not isinstance(event.get("details"), dict) or "_truncated" in event["details"]
                    or not event.get("timestamp")):
                raise ValueError(f"Incomplete, truncated or foreign raw event at sequence {seq}")
            size += len(line)
            if size > _MAX_BYTES:
                raise ValueError("Complete raw event stream exceeds observer capacity")
            events.append(event)
    planned = []
    for decision in run["decision_history"]:
        for slot, plan in enumerate(decision.get("planned_events", [])):
            details = (plan["details"] if plan["event"] != "decision_recorded" else
                       {k: v for k, v in decision.items() if k not in {"planned_events", "carryover_blockers"}})
            planned.append((decision["decision_id"], slot, plan["event"], details))
    if [(e["decision_id"], e.get("event_slot"), e["event"], e["details"]) for e in events if "decision_id" in e] != planned:
        raise ValueError("Raw checkpoint events differ from committed decisions")
    terminal = [e for e in events if e["event"] == "run_completed"]
    if (not events or events[0]["event"] != "run_started"
            or events[0]["details"].get("manifest_digest") != run["manifest_digest"]
            or events[0]["details"].get("project") != run["project"]
            or len(terminal) != 1 or terminal[0]["details"].get("round") != run["round"]
            or any(e["event"] != "decision_recorded" for e in events[terminal[0]["seq"]:])
            or [e["details"].get("round") for e in events if e["event"] == "round_started"]
            != list(range(1, run["round"] + 1))):
        raise ValueError("Missing opening, round or terminal event for the frozen run")
    return events


def _seconds(value) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Original execution timing is missing or invalid")
    return value


def _resource_inventory(prepared, leaf):
    shared = prepared["request"].get("attachment_inventory")
    if shared is not None:
        # inspect_input has already verified each handle against the frozen leaf and its bytes.
        return {uri: {k: row[k] for k in ("size", "sha256", "sources")} for uri, row in shared["files"].items()}
    assets = Path(prepared["path"]) / "assets"
    projected = mcp._scope_resources(assets, leaf, prepared["request"])
    inventory = {}
    for uri, item in projected.items():
        raw = read_regular_bytes(item["bundle"] / item["name"], max_bytes=_MAX_BYTES, reject_symlink_ancestors=True)
        if hashlib.sha256(raw).hexdigest() != item["sha256"]:
            raise ValueError("Frozen resource digest mismatch")
        inventory[uri] = {"size": len(raw), "sha256": item["sha256"], "sources": item["sources"]}
    return inventory


def _resources(state, observed, leaf, attempt, mode):
    prepared = observed["input"]
    inventory = _resource_inventory(prepared, leaf)
    if mode == "text-only":
        if any(not mcp._is_inlined_in_prompt(uri, r) for uri, r in inventory.items()):
            raise ValueError("Text-only receipt lacks complete attachment delivery")
    elif mode in {"task-mcp", "workspace-task-mcp"}:
        native = observed["run"]["task_mcp"]
        directory = state.root / "runs"
        scope_file = directory / (attempt + ".scope.json")
        scope_bytes = read_regular_bytes(scope_file, max_bytes=mcp.MAX_SCOPE_BYTES, reject_symlink_ancestors=True)
        digest = hashlib.sha256(scope_bytes).hexdigest()
        scope = parse_json(scope_bytes.decode(), "Original resource scope")
        if (digest != native["scope"]["sha256"] or scope["input_digest"] != prepared["digest"]
                or scope["run_id"] != attempt or scope["instance"] != leaf["path"]
                or {uri: {k: entry[k] for k in ("size", "sha256", "sources")} for uri, entry in scope["files"].items()} != inventory):
            raise ValueError("Resource scope differs from the original leaf input")
        mcp.ResourceView(scope, scope=scope_file)
        audit_file = directory / (attempt + ".mcp-native.jsonl")
        audit = read_regular_bytes(audit_file, max_bytes=mcp.MAX_AUDIT_BYTES, reject_symlink_ancestors=True)
        verified = mcp.verify_native(audit_file, digest)
        # Compare the recorded path in its original namespace after verifying the local bytes.
        recorded_scope = native["scope"]["path"]
        if PureWindowsPath(recorded_scope).parts[-2:] != ("runs", scope_file.name):
            raise ValueError("Recorded resource scope path differs from the original attempt")
        verified["receipt"] = recorded_scope.removesuffix(".scope.json") + ".mcp-native.jsonl"
        if (verified != native["native"]
                or hashlib.sha256(audit).hexdigest() != native["native"]["receipt_sha256"]):
            raise ValueError("Changed resource delivery receipt")
        mcp.verify_reads(scope, audit)
    else:
        raise ValueError("Original workspace tool telemetry is incomplete")
    return inventory


def _usage(state, observed, attempt):
    usage = observed.get("native_usage")
    if usage is not None:
        return usage, usage.get("sdk_tokens", {}).get("totalTokens") if usage.get("available") else None
    if observed["run"]["binding"]["tool"] == "codex":
        raw = agent_sources.artifact(state.root / "runs" / attempt, "stdout.txt", _MAX_BYTES)
        events = [parse_json(line.decode(), "Original Codex event", finite=True) for line in raw.splitlines()]
        terminal = [event for event in events if event.get("type") in {"turn.completed", "turn.failed", "error"}]
        if len(terminal) == 1 and terminal[0]["type"] == "turn.completed":
            usage = terminal[0].get("usage") or {}
            if all(type(usage.get(k)) is int and usage[k] >= 0 for k in ("input_tokens", "output_tokens")):
                return {"tokens": usage, "source_sha256": hashlib.sha256(raw).hexdigest()}, usage["input_tokens"] + usage["output_tokens"]
    return usage, None


def _job_receipt(state, attempt, node):
    directory = state.root / "graph-jobs" / attempt
    def raw(name):
        return read_regular_bytes(directory / name, max_bytes=_MAX_BYTES, reject_symlink_ancestors=True)
    handle = decode_record(raw("handle.json"))
    terminal = decode_record(raw("terminal.json"))
    result = decode_record(raw("output.json"))
    original = Path(node["tool_attempt"]["input_dir"])
    if (raw("submit-attempt.json") != attempt.encode() or handle["run_id"] != attempt or not handle["uid"]
            or handle != result["handle"] or result["observation"]["state"] != "succeeded"
            or terminal != {"operation_id": attempt, "status": "succeeded", "output_sha256": canonical_sha256(result)}
            or decode_record(read_regular_bytes(original / "terminal.json", max_bytes=4096,
                                               reject_symlink_ancestors=True)) != terminal):
        raise ValueError("Original job handle, submission or terminal receipt is incomplete")
    for item in result["artifacts"].values():
        if "text" in item:
            data = item["text"].encode()
            if len(data) != item["bytes"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError("Job output bytes differ from the artifact receipt")
    return {"handle": handle, "terminal": terminal}


def replay_tool_dependencies(composition: dict) -> dict[str, list[str]]:
    """Resolve the tool receipts supplied to each Agent by the frozen Autopilot graph."""
    leaves = _scheduler.extract_leaves(composition)
    tools = {leaf["path"] for leaf in leaves if "capability" in leaf}
    return {leaf["path"]: [path for path in leaf["depends_on"] if path in tools]
            for leaf in leaves if "capability" not in leaf}


def read(state: State, project: str, run_id: str, snapshot: str) -> dict:
    state = State(state.root, read_only=True)
    directory, run = _store.load_run_state(state, run_id)
    if (run["project"] != project or run["status"] != "completed" or not run.get("finished_at")
            or run.get("pending_decision") or run.get("reconciliation") or _store.active_in_flight_list(run)):
        raise ValueError("Observation requires a settled completed run of the selected project")
    _owner_receipts.confirm_acceptance(directory, run)
    leaves = _store.bind_frozen_review_requirements(directory, run, complete=True)
    selected_benchmark = "benchmark" in run["config"].get("loop", {})
    checked = workflows.inspect_manifest(directory / "manifest", material=selected_benchmark, include_inventory=selected_benchmark)
    if selected_benchmark:
        verify_frozen_selection(checked, run, _scheduler.extract_leaves)
        _checkpoints.verify_benchmark_history(state, directory, run)
    root = checked["manifest"]["root"]
    if root["digest"] != snapshot or checked.get("owner_run_id") != (run_id if "owner_clock" in run else None):
        raise ValueError("Snapshot or manifest owner differs from the selected run")
    if run["initial_context"].get("source_excerpts"):
        raise ValueError("Source excerpts cannot establish complete observation")
    for item in run["initial_context"].get("evidence_files", []):
        workflows.OperatorEvidence.from_snapshot(item)
    events = _events_for(directory, run)
    attempts = {}
    tokens = 0
    metered_agents = True
    has_jobs = False
    for history in (*run.get("round_history", []), run):
        view = {**run, **history}
        for leaf in leaves:
            path = leaf["path"]
            node = view["node_states"][path]
            attempt = node["last_run_id"]
            if attempt in attempts:
                if (attempts[attempt]["node"] != path or attempts[attempt]["output_sha256"] != node["output_sha256"]
                        or attempts[attempt]["input_digest"] != node["last_input_digest"]):
                    raise ValueError("Retained attempt differs from its original round")
                continue
            if "capability" in leaf and leaf["capability"] not in {"job.local", "job.k8s"}:
                raise ValueError("Unsupported tool has no read-only original job receipt")

            verified = _receipts.verify_leaf(state, view, leaf)
            elapsed = _seconds(node.get("elapsed_seconds"))
            prompt = ""
            usage, count = None, None
            inventory = {}
            if "capability" in leaf:
                has_jobs = True
                inventory = _job_receipt(state, attempt, node)
                inventory["request_sha256"] = view["admission"]["tool_bindings"][path]["input_sha256"]
            else:
                observed = runs.inspect_run(state, project, attempt)
                prompt = observed["input"]["prompt"]
                instance = next(i for i in observed["input"]["composition"]["instances"] if i["path"] == path)
                inventory = _resources(state, observed, instance, attempt, _agent_receipts.effective_leaf_mode(run["config"], path))
                usage, count = _usage(state, observed, attempt)
            size = len(prompt.encode())
            if (type(node.get("prompt_bytes")) is not int or size != node["prompt_bytes"]
                    or size != verified.supplied_input["request"].get("prompt_bytes", 0)):
                raise ValueError("Original effective prompt size differs from the receipt")
            if type(count) is int and count > 0:
                tokens += count
            elif "capability" not in leaf:
                metered_agents = False
            attempts[attempt] = {"node": path, "round": verified.dispatch_round, "input_digest": node["last_input_digest"],
                                 "output_sha256": node["output_sha256"], "receipt": verified.receipt,
                                 "result": verified.document, "prompt": prompt, "prompt_bytes": size,
                                 "elapsed_seconds": elapsed, "resources": inventory, "usage": usage}
    dispatch_seq = {e["details"].get("agent_run_id"): e["seq"] for e in events if e["event"] == "leaf_dispatched"}
    if any(e["seq"] <= dispatch_seq.get(e["details"].get("agent_run_id"), e["seq"])
           for e in events if e["event"] == "leaf_completed"):
        raise ValueError("Leaf completion precedes its original dispatch")
    for name in ("leaf_dispatched", "leaf_completed"):
        selected = [e["details"] for e in events if e["event"] == name]
        if not attempts or len(selected) != len(attempts) or {d.get("agent_run_id") for d in selected} != attempts.keys():
            raise ValueError(f"Missing or unmatched {name} event or original receipt")
        for details in selected:
            original = attempts[details["agent_run_id"]]
            keys = ("node", "round", "input_digest")
            if any(details.get(k) != original[k] for k in keys):
                raise ValueError(f"{name} event differs from original receipt")
            if name == "leaf_completed" and (details.get("output_sha256") != original["output_sha256"]
                    or details.get("elapsed_seconds") != original["elapsed_seconds"]
                    or details.get("resource_meter", {}).get("prompt_bytes") != original["prompt_bytes"]):
                raise ValueError("Completion event differs from original result or resource measurements")
    if (_store.load_run_state(state, run_id)[1]["state_sha256"] != run["state_sha256"]
            or _events_for(directory, run) != events):
        raise ValueError("Original run changed during observation")
    return {"project": project, "run": run_id, "state_sha256": run["state_sha256"], "root": root,
            "manifest": str(directory / "manifest"), "manifest_digest": checked["digest"],
            **({"frozen_incumbent": root["digest"]} if selected_benchmark else {}),
            "events": events, "attempts": attempts, "context": run["initial_context"],
            "wall_seconds": _seconds(run["execution_elapsed_seconds"]), "tokens": tokens if metered_agents and not has_jobs else None,
            **({"agent_tokens": tokens if metered_agents else None} if has_jobs else {}),
            "max_concurrency": _scheduler._effective_max_concurrency(run),
            "max_prompt_bytes": run["config"]["budget"]["max_prompt_bytes"],
            "config_sha256": canonical_sha256(run["config"])}
