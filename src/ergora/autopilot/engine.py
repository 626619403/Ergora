"""Autopilot DAG execution engine with pluggable per-node human checkpoints."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import stat
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import ergora.agents.runs as agent_runs
import ergora.definitions.workflows as workflow_definitions
from ergora.autopilot import profiles
from ergora.definitions.graph_contracts import fixed_check_review
from ergora.storage.assets import (
    canonical_json_bytes,
    canonical_sha256,
    check_input_path,
    is_link,
    parse_json,
    read_regular_bytes,
    relative_input_path,
    write_atomic_bytes,
)
from ergora.storage.state import State, file_lock, now

MAX_RUN_STATE_BYTES = 2_097_152
MAX_CONTEXT_FILE_BYTES = 65_536
MAX_TOTAL_CONTEXT_BYTES = 262_144
MAX_RESPONSE_EXCERPT_CHARS = 8_192
MAX_SUMMARY_CHARS = MAX_RESPONSE_EXCERPT_CHARS
_RUN_ID_RE = re.compile(r"^[a-f0-9]{12,64}$")
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_TERMINAL_STATUSES = frozenset({"completed", "aborted", "stopped", "expired", "failed"})
_NON_EDITABLE_STATUSES = _TERMINAL_STATUSES | frozenset({"stopping", "needs_reconciliation"})
_SUPPORTED_INSTANCE_KINDS = frozenset({"agent", "workflow", "join"})
_REQUEST_CHANGES_TOKENS = frozenset({
    "request-changes",
    "request_changes",
    "changes-requested",
    "changes_requested",
    "needs-changes",
    "needs_changes",
    "reject",
    "rejected",
    "revise",
    "fail",
    "failed",
    "deny",
    "denied",
    "block",
    "blocked",
})
_APPROVE_TOKENS = frozenset({"approve", "approved", "pass", "passed", "accept", "accepted"})

LeafRunner = Callable[[dict[str, Any]], dict[str, Any]]
ClockFn = Callable[[], float]


@dataclass(frozen=True)
class StartOptions:
    """Optional inline overrides when launching an Autopilot run."""

    goal: str | None = None
    human_gates: tuple[str, ...] = ()
    auto_accept: bool | None = None
    wall_seconds: int | None = None
    max_rounds: int | None = None
    checkpoint_ttl_seconds: int | None = None
    auto_advance: bool = True
    leaf_runner: LeafRunner | None = None
    clock: ClockFn | None = None


@dataclass(frozen=True)
class DecisionOptions:
    """Options controlling human checkpoint decision recording and resumption."""

    note: str | None = None
    expected_decision_id: str | None = None
    auto_advance: bool = True
    leaf_runner: LeafRunner | None = None
    clock: ClockFn | None = None


@dataclass(frozen=True)
class CheckpointOptions:
    """Optional timing and clock parameters for runtime checkpoint updates."""

    when: str | None = None
    clock: ClockFn | None = None


@dataclass(frozen=True)
class _ExecContext:
    state: State
    run_dir: Path
    leaf_runner: LeafRunner | None = None
    clock: ClockFn | None = None


@dataclass(frozen=True)
class _DispatchTicket:
    leaf: dict[str, Any]
    agent_run_id: str
    input_dir: Path
    input_digest: str
    task_text: str
    timeout: int
    mode: str
    routing: dict[str, Any]
    round_num: int
    project: str
    run_id: str


@dataclass(frozen=True)
class _LeafOutcome:
    status: str
    summary: str
    verdict: str | None
    output_sha256: str | None
    response_excerpt: str | None
    needs_reconciliation: bool = False
    error: str | None = None


def _current_epoch(clock: ClockFn | None) -> float:
    return float(clock()) if clock is not None else time.time()


def _measure_tick(clock: ClockFn | None) -> float:
    return float(clock()) if clock is not None else time.monotonic()


def _format_epoch(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat().replace("+00:00", "Z")


def _validate_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or _RUN_ID_RE.fullmatch(run_id) is None:
        raise ValueError(f"Invalid Autopilot run ID: {run_id!r}")
    return run_id


def _runs_dir(state: State, *, create: bool = False) -> Path:
    root = profiles.autopilot_root(state, create=create)
    return profiles.ensure_safe_dir(root / "runs", create=create, label="Autopilot runs")


def _run_dir(state: State, run_id: str, *, create: bool = False) -> Path:
    safe_id = _validate_run_id(run_id)
    base = _runs_dir(state, create=create)
    target = base / safe_id
    if target.parent != base:
        raise ValueError("Invalid Autopilot run path")
    return profiles.ensure_safe_dir(target, create=create, label="Autopilot run")


def _state_lock(run_dir: Path):
    return file_lock(run_dir / ".state.lock")


def _advance_lock(run_dir: Path):
    return file_lock(run_dir / ".advance.lock", blocking=False)


def _driver_is_active(run_dir: Path) -> bool:
    try:
        with _advance_lock(run_dir):
            return False
    except BlockingIOError:
        return True


def _stop_flag_path(run_dir: Path) -> Path:
    return run_dir / "stop.json"


def _stop_flag_present(run_dir: Path) -> bool:
    path = _stop_flag_path(run_dir)
    return path.exists() or path.is_symlink()


def _write_stop_flag(run_dir: Path, run_id: str, reason: str) -> dict[str, Any]:
    record = {"schema_version": 1, "run_id": run_id, "requested_at": now(), "reason": reason}
    path = _stop_flag_path(run_dir)
    if (path.exists() or path.is_symlink()) and is_link(path):
        raise ValueError("Refusing symlink Autopilot stop control file")
    write_atomic_bytes(path, canonical_json_bytes(record) + b"\n", mode=0o600)
    return record


def _read_stop_reason(run_dir: Path, run: dict[str, Any]) -> str | None:
    req = run.get("stop_request")
    if isinstance(req, dict) and isinstance(req.get("reason"), str) and req["reason"].strip():
        return req["reason"].strip()
    path = _stop_flag_path(run_dir)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        raw = read_regular_bytes(path, max_bytes=16_384)
        parsed = parse_json(raw.decode("utf-8"), "Autopilot stop control", finite=True, bounded=True)
        if isinstance(parsed, dict) and isinstance(parsed.get("reason"), str) and parsed["reason"].strip():
            return parsed["reason"].strip()
    except (OSError, ValueError, UnicodeError, RecursionError):
        return "stopped by operator"
    return "stopped by operator"


def _append_event(run_dir: Path, event_type: str, details: dict[str, Any]) -> None:
    path = run_dir / "events.jsonl"
    if (path.exists() or path.is_symlink()) and is_link(path):
        raise ValueError("Refusing symlink Autopilot event log")
    entry = {"timestamp": now(), "event": event_type, "details": details}
    line = canonical_json_bytes(entry) + b"\n"
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError("Refusing symlink Autopilot event log") from error
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Autopilot event log must be a regular file")
        view = memoryview(line)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("Short write appending Autopilot event log")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _save_run_state(run_dir: Path, run: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in run.items() if k != "state_sha256"}
    body["updated_at"] = now()
    digest = canonical_sha256(body)
    persisted = {**body, "state_sha256": digest}
    encoded = canonical_json_bytes(persisted) + b"\n"
    if len(encoded) > MAX_RUN_STATE_BYTES:
        raise ValueError(f"Autopilot run state exceeds {MAX_RUN_STATE_BYTES} byte limit")
    write_atomic_bytes(run_dir / "state.json", encoded, mode=0o600)
    return persisted


def _load_run_state(state: State, run_id: str) -> tuple[Path, dict[str, Any]]:
    safe_id = _validate_run_id(run_id)
    run_dir = _run_dir(state, safe_id, create=False)
    state_path = run_dir / "state.json"
    if not state_path.exists() and not state_path.is_symlink():
        raise ValueError(f"Unknown Autopilot run: {safe_id}")
    raw = read_regular_bytes(state_path, max_bytes=MAX_RUN_STATE_BYTES)
    try:
        record = parse_json(raw.decode("utf-8"), f"Autopilot run {safe_id}", finite=True, bounded=True)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"Corrupted Autopilot run state {safe_id}: {error}") from error
    if (
        not isinstance(record, dict)
        or record.get("kind") != "autopilot-run"
        or record.get("schema_version") != 1
        or record.get("run_id") != safe_id
    ):
        raise ValueError(f"Corrupted Autopilot run state: {safe_id}")
    recorded_sha = record.get("state_sha256")
    body = {k: v for k, v in record.items() if k != "state_sha256"}
    if recorded_sha != canonical_sha256(body):
        raise ValueError(f"Autopilot run state digest mismatch: {safe_id}")
    return run_dir, record


def _apply_start_overrides(config: dict[str, Any], options: StartOptions) -> dict[str, Any]:
    merged: dict[str, Any] = {
        **config,
        "budget": dict(config["budget"]),
        "routing": dict(config["routing"]),
        "checkpoints": {k: dict(v) for k, v in config["checkpoints"].items()},
        "inputs": {
            **config["inputs"],
            "context_files": list(config["inputs"]["context_files"]),
            "extra": dict(config["inputs"]["extra"]),
        },
    }
    if options.goal is not None:
        merged["goal"] = options.goal
    if options.wall_seconds is not None:
        merged["budget"]["wall_seconds"] = options.wall_seconds
        if merged["budget"]["leaf_timeout_seconds"] > options.wall_seconds:
            merged["budget"]["leaf_timeout_seconds"] = options.wall_seconds
    if options.max_rounds is not None:
        merged["budget"]["max_rounds"] = options.max_rounds
    if options.checkpoint_ttl_seconds is not None:
        merged["budget"]["checkpoint_ttl_seconds"] = options.checkpoint_ttl_seconds
    if options.auto_accept is True and profiles.FINAL_ACCEPT_GATE in options.human_gates:
        raise ValueError("Conflicting options: --auto-accept cannot be combined with --human-gate final_accept")
    return profiles.normalize_config(merged, require_goal=True)


def _apply_runtime_checkpoint_overrides(
    resolved_checkpoints: dict[str, dict[str, str]],
    config: dict[str, Any],
    leaves: list[dict[str, Any]],
    options: StartOptions,
) -> dict[str, dict[str, str]]:
    updated = {k: dict(v) for k, v in resolved_checkpoints.items()}
    if options.auto_accept is not None:
        updated[profiles.FINAL_ACCEPT_GATE] = {
            "mode": "auto" if options.auto_accept else "human",
            "when": "after",
        }
        config["auto_accept"] = options.auto_accept
    for gate in options.human_gates:
        canonical = resolve_checkpoint_target(gate, leaves)
        updated[canonical] = profiles.normalize_checkpoint_spec(canonical, "human")
        if canonical == profiles.FINAL_ACCEPT_GATE:
            config["auto_accept"] = False
    config["checkpoints"] = {k: dict(v) for k, v in updated.items()}
    return updated


def _resolve_workflow(state: State, workflow_name: str, workflow_version: str | None) -> tuple[str, str, str | None]:
    preset_map = {item["id"]: item for item in workflow_definitions.presets()}
    if workflow_name in preset_map:
        root_ref = preset_map[workflow_name]["root"]
        root_id, root_version = str(root_ref["id"]), str(root_ref["version"])
        if workflow_version is not None and workflow_version != root_version:
            raise ValueError(
                f"Preset {workflow_name!r} pins workflow {root_id}@{root_version}, not version {workflow_version!r}"
            )
        installed = {(item["id"], item["version"]) for item in workflow_definitions.definitions(state)}
        if (root_id, root_version) not in installed:
            workflow_definitions.install_preset(state, workflow_name)
        return root_id, root_version, workflow_name

    matches = [item for item in workflow_definitions.definitions(state) if item["id"] == workflow_name]
    if workflow_version is not None:
        exact = [item for item in matches if item["version"] == workflow_version]
        if not exact:
            raise ValueError(f"Installed workflow not found: {workflow_name}@{workflow_version}")
        return workflow_name, workflow_version, None
    if len(matches) == 1:
        return workflow_name, str(matches[0]["version"]), None
    if len(matches) > 1:
        versions = ", ".join(sorted(str(item["version"]) for item in matches))
        raise ValueError(f"Multiple versions installed for {workflow_name!r} ({versions}); set workflow_version")
    available = ", ".join(sorted(preset_map))
    raise ValueError(f"Unknown preset or installed workflow {workflow_name!r}; bundled presets: {available}")


def _extract_leaves(composition: dict[str, Any]) -> list[dict[str, Any]]:
    if fixed_check_review(composition) is not None:
        raise ValueError(
            "Autopilot does not execute fixed-check-review gated graphs directly; run via `ergora workflow run`"
        )
    unsupported = sorted({
        str(item.get("kind"))
        for item in composition["instances"]
        if item.get("kind") not in _SUPPORTED_INSTANCE_KINDS
    })
    if unsupported:
        raise ValueError(
            f"Autopilot does not support workflow graph constructs ({', '.join(unsupported)}); "
            "run via `ergora workflow run`"
        )
    leaves: list[dict[str, Any]] = []
    for item in composition["instances"]:
        if item.get("kind") != "agent":
            continue
        perms = item["permissions"]
        readonly_safe = not (perms.get("write") or perms.get("shell") or perms.get("network"))
        path = str(item["path"])
        leaves.append({
            "path": path,
            "short_path": path.removeprefix("root/"),
            "role": str(item["role"]),
            "ref": dict(item["ref"]),
            "depends_on": list(item.get("depends_on", [])),
            "readonly_safe": readonly_safe,
            "permissions": dict(perms),
        })
    if not leaves:
        raise ValueError("Resolved workflow contains no executable agent leaves")
    return leaves


def resolve_checkpoint_target(target: str, leaves: list[dict[str, Any]]) -> str:
    """Resolve a full leaf path, unique suffix (e.g. ``kernel/assess``), or ``final_accept``."""
    canonical = profiles.validate_checkpoint_target(target)
    if canonical == profiles.FINAL_ACCEPT_GATE:
        return canonical
    paths = [leaf["path"] for leaf in leaves]
    if canonical in paths:
        return canonical
    exact_short = [leaf["path"] for leaf in leaves if leaf["short_path"] == canonical]
    if len(exact_short) == 1:
        return exact_short[0]
    suffix_matches = [path for path in paths if path.endswith("/" + canonical)]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    if len(suffix_matches) > 1:
        raise ValueError(f"Ambiguous checkpoint target {target!r}; matches: {', '.join(suffix_matches)}")
    valid = ", ".join([*(leaf["short_path"] for leaf in leaves), profiles.FINAL_ACCEPT_GATE])
    raise ValueError(f"Unknown checkpoint target {target!r}; valid targets: {valid}")


def _resolve_checkpoint_map(
    raw_checkpoints: dict[str, dict[str, str]],
    leaves: list[dict[str, Any]],
) -> dict[str, dict[str, str]]:
    resolved: dict[str, dict[str, str]] = {}
    origins: dict[str, str] = {}
    for target, spec in raw_checkpoints.items():
        canonical = resolve_checkpoint_target(target, leaves)
        normalized = dict(spec)
        if canonical in resolved and resolved[canonical] != normalized:
            raise ValueError(
                f"Conflicting checkpoint policies for {canonical!r} from {origins[canonical]!r} and {target!r}"
            )
        resolved[canonical] = normalized
        origins[canonical] = target
    return resolved


def _read_repo_text(path_text: str, project_repo: Path, label: str) -> tuple[str, str, int]:
    rel = relative_input_path(path_text)
    candidate = project_repo / rel
    check_input_path(candidate, project_repo)
    raw = read_regular_bytes(candidate, max_bytes=MAX_CONTEXT_FILE_BYTES)
    text = raw.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError(f"{label} must be UTF-8 text without NUL bytes: {rel}")
    return rel, text, len(raw)


def _snapshot_initial_context(config: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    repo = Path(str(project["repo"])).resolve(strict=True)
    inputs = config["inputs"]
    total_bytes = 0
    task_file_snapshot: dict[str, str] | None = None
    if inputs["task_file"]:
        rel, text, size = _read_repo_text(inputs["task_file"], repo, "inputs.task_file")
        total_bytes += size
        task_file_snapshot = {"source": rel, "text": text}
    context_snapshots: list[dict[str, str]] = []
    for entry in inputs["context_files"]:
        rel, text, size = _read_repo_text(entry, repo, "inputs.context_files")
        total_bytes += size
        if total_bytes > MAX_TOTAL_CONTEXT_BYTES:
            raise ValueError(f"Combined task_file and context_files exceed {MAX_TOTAL_CONTEXT_BYTES} byte limit")
        context_snapshots.append({"source": rel, "text": text})
    return {
        "goal": config["goal"],
        "task_text": inputs["task_text"],
        "task_file": task_file_snapshot,
        "context_files": context_snapshots,
        "extra": inputs["extra"],
    }


def _initial_node_states(leaves: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        leaf["path"]: {
            "status": "pending",
            "attempts": 0,
            "last_run_id": None,
            "last_input_digest": None,
            "summary": None,
            "response_excerpt": None,
            "verdict": None,
            "output_sha256": None,
            "before_approved_round": 0,
            "after_approved_round": 0,
        }
        for leaf in leaves
    }


def _reset_node_outcome(nstate: dict[str, Any]) -> None:
    nstate["status"] = "pending"
    nstate["last_run_id"] = None
    nstate["last_input_digest"] = None
    nstate["summary"] = None
    nstate["response_excerpt"] = None
    nstate["verdict"] = None
    nstate["output_sha256"] = None


def _gate_for_leaf(run: dict[str, Any], leaf_path: str) -> dict[str, str]:
    specific = run["checkpoints"].get(leaf_path)
    if specific is not None:
        return specific
    return {"mode": run["config"]["default_gate"], "when": "before"}


def _format_upstream_evidence(run: dict[str, Any]) -> list[str]:
    completed_upstream = [
        (item["path"], run["node_states"][item["path"]])
        for item in run["leaves"]
        if run["node_states"][item["path"]]["status"] == "completed"
    ]
    if not completed_upstream:
        return []
    lines = ["", "Completed Upstream Evidence:"]
    for path, nstate in completed_upstream:
        digest = str(nstate.get("output_sha256") or "n/a")[:12]
        run_ref = nstate.get("last_run_id") or "n/a"
        verdict = f" verdict={nstate['verdict']}" if nstate.get("verdict") else ""
        lines.append(f"- {path} [run={run_ref} sha={digest}{verdict}]: {nstate.get('summary') or '(no summary)'}")
        body = nstate.get("response_excerpt")
        if isinstance(body, str) and body.strip():
            lines.append(f"  Evidence Body:\n{body.strip()}")
    return lines


def _build_leaf_task(run: dict[str, Any], leaf: dict[str, Any]) -> bytes:
    ctx = run["initial_context"]
    lines: list[str] = [
        f"Autopilot Run: {run['run_id']} (round {run['round']}/{run['config']['budget']['max_rounds']})",
        f"Project: {run['project']}",
        f"Target Leaf: {leaf['path']} (role={leaf['role']})",
    ]
    if ctx["goal"]:
        lines.extend(["", "Objective:", ctx["goal"]])
    if ctx["task_text"]:
        lines.extend(["", "Task Instructions:", ctx["task_text"]])
    if ctx["task_file"]:
        lines.extend(["", f"Task File ({ctx['task_file']['source']}):", ctx["task_file"]["text"]])
    for item in ctx["context_files"]:
        lines.extend(["", f"Context File ({item['source']}):", item["text"]])
    if ctx["extra"]:
        lines.extend(["", "Structured Parameters:", json.dumps(ctx["extra"], sort_keys=True, ensure_ascii=False)])
    lines.extend(_format_upstream_evidence(run))
    if run["feedback_notes"]:
        lines.extend(["", "Feedback & Revision Notes:"])
        lines.extend(f"- [round {note['round']} / {note['source']}] {note['note']}" for note in run["feedback_notes"])
    return ("\n".join(lines).strip() + "\n").encode("utf-8")


def _routing_for_leaf(routing: dict[str, Any], role: str) -> dict[str, Any]:
    if role == "reviewer":
        backend = routing["review_backend"] or routing["backend"]
        model = routing["review_model"] or routing["model"]
        effort = routing["review_effort"] or routing["effort"]
    else:
        backend = routing["backend"]
        model = routing["model"]
        effort = routing["effort"]
    codex_cfg = Path(routing["codex_config"]).expanduser() if routing["codex_config"] else None
    return {
        "backend": backend,
        "model": model,
        "effort": effort,
        "routing_profile": routing["routing_profile"],
        "use_project_bindings": routing["use_project_bindings"],
        "codex_config": codex_cfg,
        "allow_provider_switch": routing["allow_provider_switch"],
        "backend_reason": routing["backend_reason"],
    }


def _classify_verdict_token(raw_value: Any) -> str | None:
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    token = raw_value.strip().lower()
    if token in _REQUEST_CHANGES_TOKENS:
        return "request-changes"
    if token in _APPROVE_TOKENS:
        return "approve"
    return None


def _extract_dict_fields(document: dict[str, Any]) -> tuple[str, str | None, str | None]:
    summary = next(
        (str(document[k]).strip()[:MAX_SUMMARY_CHARS] for k in ("summary", "response", "message", "conclusion", "report")
         if isinstance(document.get(k), str) and document[k].strip()),
        "",
    )
    artifacts = document.get("artifacts")
    resp = artifacts.get("response") if isinstance(artifacts, dict) else None
    response_excerpt = resp.strip()[:MAX_RESPONSE_EXCERPT_CHARS] if isinstance(resp, str) and resp.strip() else None
    if not summary:
        summary = (response_excerpt or json.dumps(document, sort_keys=True, ensure_ascii=False))[:MAX_SUMMARY_CHARS]
    verdict = next(
        (v for k in ("decision", "verdict", "review_verdict") if (v := _classify_verdict_token(document.get(k))) is not None),
        None,
    )
    return summary, verdict, response_excerpt


def _extract_structured_fields(document: Any, role: str) -> tuple[str, str | None, str | None]:
    if isinstance(document, dict):
        summary, verdict, response_excerpt = _extract_dict_fields(document)
    elif isinstance(document, str) and document.strip():
        summary = document.strip()[:MAX_SUMMARY_CHARS]
        verdict = None
        response_excerpt = summary[:MAX_RESPONSE_EXCERPT_CHARS]
    else:
        summary, verdict, response_excerpt = "", None, None
    if verdict is None and role == "reviewer":
        verdict = "unknown"
    return summary, verdict, response_excerpt


def _outcome_from_custom_runner(result_doc: dict[str, Any], role: str) -> _LeafOutcome:
    status = str(result_doc.get("status", "failed"))
    if status != "succeeded":
        err = str(result_doc.get("error") or status)
        return _LeafOutcome(status=status, summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    payload = result_doc.get("result")
    summary, verdict, excerpt = _extract_structured_fields(payload, role)
    if not summary and isinstance(result_doc.get("summary"), str) and result_doc["summary"].strip():
        summary = result_doc["summary"].strip()[:MAX_SUMMARY_CHARS]
    if verdict in (None, "unknown"):
        direct_v = _classify_verdict_token(result_doc.get("verdict") or result_doc.get("decision"))
        if direct_v is not None:
            verdict = direct_v
    sha = str(result_doc.get("result_sha256") or canonical_sha256({"summary": summary, "verdict": verdict}))
    return _LeafOutcome(
        status="succeeded",
        summary=summary or "(completed)",
        verdict=verdict,
        output_sha256=sha,
        response_excerpt=excerpt,
    )


def _outcome_from_inspected_run(
    state: State,
    project_id: str,
    agent_run_id: str,
    expected_input_digest: str,
    role: str,
) -> _LeafOutcome:
    try:
        observed = agent_runs.inspect_run(state, project_id, agent_run_id)
    except (OSError, ValueError) as error:
        return _LeafOutcome(
            status="needs_reconciliation",
            summary=f"Original agent run {agent_run_id} could not be verified: {error}",
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=True,
            error=str(error),
        )
    run_meta = observed.get("run") or {}
    status = str(run_meta.get("status", "unknown"))
    if status == "cancelled":
        err = str(run_meta.get("error") or "cancelled")
        return _LeafOutcome(status="cancelled", summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    if status in ("preparing", "running", "unknown"):
        msg = f"Original agent run {agent_run_id} is non-terminal (status={status}); inspect via `ergora run graph leaf {project_id} {agent_run_id}`"
        return _LeafOutcome(
            status=status,
            summary=msg,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=True,
            error=msg,
        )
    if status != "succeeded":
        err = str(run_meta.get("error") or status)
        return _LeafOutcome(status=status, summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    result_obs = observed.get("result") or {}
    input_obs = observed.get("input") or {}
    prompt_obs = observed.get("prompt") or {}
    result_document = result_obs.get("document")
    if (
        not result_obs.get("available")
        or not isinstance(result_document, dict)
        or not input_obs.get("available")
        or not prompt_obs.get("available")
        or run_meta.get("input_digest") != expected_input_digest
        or result_obs.get("sha256") != run_meta.get("result_sha256")
    ):
        msg = (
            f"Original agent run {agent_run_id} succeeded without verified structured result/input receipt; "
            f"inspect via `ergora run graph leaf {project_id} {agent_run_id}`"
        )
        return _LeafOutcome(
            status="needs_reconciliation",
            summary=msg,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=True,
            error=msg,
        )
    summary, verdict, excerpt = _extract_structured_fields(result_document, role)
    return _LeafOutcome(
        status="succeeded",
        summary=summary or "(completed)",
        verdict=verdict,
        output_sha256=str(result_obs["sha256"]),
        response_excerpt=excerpt,
    )


def _allocate_input_dir(run_dir: Path, run: dict[str, Any], leaf: dict[str, Any]) -> Path:
    inputs_root = profiles.ensure_safe_dir(run_dir / "inputs", create=True, label="Autopilot leaf inputs")
    slug = (_SAFE_SLUG_RE.sub("_", leaf["short_path"]).strip("_") or "leaf")[:32]
    leaf_tag = canonical_sha256(leaf["path"])[:8]
    seq = int(run.get("input_seq", 0)) + 1
    while True:
        candidate = inputs_root / f"s{seq:04d}-r{run['round']:02d}-{leaf_tag}-{slug}"
        if not candidate.exists() and not candidate.is_symlink():
            run["input_seq"] = seq
            return candidate
        seq += 1


def _build_acceptance_report(run: dict[str, Any]) -> dict[str, Any]:
    leaf_rows: list[dict[str, Any]] = []
    review_verdicts: list[dict[str, Any]] = []
    for leaf in run["leaves"]:
        nstate = run["node_states"][leaf["path"]]
        row = {
            "node": leaf["path"],
            "short_node": leaf["short_path"],
            "role": leaf["role"],
            "status": nstate["status"],
            "verdict": nstate["verdict"],
            "agent_run_id": nstate["last_run_id"],
            "input_digest": nstate["last_input_digest"],
            "output_sha256": nstate["output_sha256"],
            "summary": nstate["summary"],
        }
        leaf_rows.append(row)
        if leaf["role"] == "reviewer":
            review_verdicts.append({"node": leaf["short_path"], "verdict": nstate["verdict"]})
    all_approved = all(item["verdict"] == "approve" for item in review_verdicts)
    return {
        "schema_version": 1,
        "run_id": run["run_id"],
        "project": run["project"],
        "workflow": run["workflow"],
        "goal": run["initial_context"]["goal"],
        "round": run["round"],
        "max_rounds": run["config"]["budget"]["max_rounds"],
        "execution_elapsed_seconds": round(float(run["execution_elapsed_seconds"]), 3),
        "budget_wall_seconds": run["config"]["budget"]["wall_seconds"],
        "manifest_digest": run["manifest_digest"],
        "all_reviews_approved": all_approved,
        "review_verdicts": review_verdicts,
        "leaf_results": leaf_rows,
    }


def _checkpoint_expiry(run: dict[str, Any], clock: ClockFn | None) -> tuple[float | None, str | None]:
    ttl = run["config"]["budget"].get("checkpoint_ttl_seconds")
    if ttl is None:
        return None, None
    deadline = _current_epoch(clock) + float(ttl)
    return deadline, _format_epoch(deadline)


def _new_decision_id(run: dict[str, Any], node: str, phase: str) -> str:
    seq = len(run["decision_history"]) + 1
    seed = {"run_id": run["run_id"], "seq": seq, "round": run["round"], "node": node, "phase": phase}
    return canonical_sha256(seed)[:16]


def _expire_if_past_deadline(run_dir: Path, run: dict[str, Any], clock: ClockFn | None) -> bool:
    pending = run.get("pending_decision")
    if not isinstance(pending, dict):
        return False
    deadline = pending.get("expires_at_epoch")
    if not isinstance(deadline, int | float):
        return False
    if _current_epoch(clock) <= float(deadline):
        return False
    run["status"] = "expired"
    run["stop_reason"] = f"Checkpoint {pending['short_node']} ({pending['phase']}) expired at {pending['expires_at']}"
    run["pending_decision"] = None
    run["finished_at"] = now()
    _append_event(run_dir, "run_expired", {"decision_id": pending["decision_id"], "node": pending["node"]})
    return True


def _finalize_stopped(
    run_dir: Path,
    run: dict[str, Any],
    reason: str,
    *,
    extra_event: dict[str, Any] | None = None,
) -> dict[str, Any]:
    run["status"] = "stopped"
    run["stop_reason"] = reason
    run["pending_decision"] = None
    run["in_flight"] = None
    run["finished_at"] = now()
    event_data: dict[str, Any] = {"run_id": run["run_id"], "round": run["round"], "reason": reason}
    if extra_event:
        event_data.update(extra_event)
    _append_event(run_dir, "run_stopped", event_data)
    return _save_run_state(run_dir, run)


def _begin_next_round(run_dir: Path, run: dict[str, Any], *, source: str, note: str) -> None:
    run["round_history"].append({
        "round": run["round"],
        "partial": False,
        "completed_at": now(),
        "node_states": {k: dict(v) for k, v in run["node_states"].items()},
    })
    run["round"] += 1
    run["cursor"] = 0
    run["acceptance_report"] = None
    run["feedback_notes"].append({"round": run["round"], "source": source, "note": note})
    for nstate in run["node_states"].values():
        _reset_node_outcome(nstate)
    _append_event(run_dir, "revision_loop", {"round": run["round"], "source": source, "note": note})


def _finish_round_or_loop(run_dir: Path, run: dict[str, Any], clock: ClockFn | None) -> bool:
    """Return True if a new auto-revision round started, else finalize/pause for acceptance."""
    rejected = [
        (leaf, run["node_states"][leaf["path"]])
        for leaf in run["leaves"]
        if leaf["role"] == "reviewer" and run["node_states"][leaf["path"]]["verdict"] == "request-changes"
    ]
    if rejected and run["round"] < run["config"]["budget"]["max_rounds"]:
        notes = "; ".join(f"{leaf['short_path']}: {nstate.get('summary') or 'request-changes'}" for leaf, nstate in rejected)
        _begin_next_round(run_dir, run, source="independent-reviewer", note=notes)
        return True
    report = _build_acceptance_report(run)
    run["acceptance_report"] = report
    final_gate = run["checkpoints"].get(profiles.FINAL_ACCEPT_GATE, {"mode": "human", "when": "after"})
    if final_gate["mode"] == "human" or rejected or not report["all_reviews_approved"]:
        run["status"] = "awaiting_acceptance"
        if rejected:
            reason = "Independent review requested changes and max_rounds was reached; operator decision required."
        elif not report["all_reviews_approved"]:
            reason = "Independent review did not emit an explicit approval verdict; operator acceptance required."
        else:
            reason = "All workflow nodes completed; ready for final human acceptance."
        expires_epoch, expires_iso = _checkpoint_expiry(run, clock)
        options = ["approve", "abort"] if run["round"] >= run["config"]["budget"]["max_rounds"] else ["approve", "revise", "abort"]
        run["pending_decision"] = {
            "decision_id": _new_decision_id(run, profiles.FINAL_ACCEPT_GATE, "after"),
            "kind": "final_acceptance",
            "node": profiles.FINAL_ACCEPT_GATE,
            "short_node": profiles.FINAL_ACCEPT_GATE,
            "phase": "after",
            "round": run["round"],
            "role": "operator",
            "summary": reason,
            "all_reviews_approved": report["all_reviews_approved"],
            "expires_at": expires_iso,
            "expires_at_epoch": expires_epoch,
            "options": options,
        }
        _append_event(run_dir, "acceptance_ready", {"round": run["round"], "all_reviews_approved": report["all_reviews_approved"]})
        return False
    run["status"] = "completed"
    run["pending_decision"] = None
    run["finished_at"] = now()
    _append_event(run_dir, "run_completed", {"round": run["round"], "auto_accepted": True})
    return False


def _pause_at_leaf(
    ctx: _ExecContext,
    run: dict[str, Any],
    leaf: dict[str, Any],
    *,
    kind: str,
    phase: str,
) -> None:
    nstate = run["node_states"][leaf["path"]]
    run["status"] = "awaiting_decision"
    if kind == "workspace_handoff_required":
        summary = (
            f"Leaf {leaf['short_path']} (role={leaf['role']}) requests workspace write/shell/network permissions "
            "beyond read-only Autopilot execution. Run it through formal development authorization (`ergora run development ...`) "
            "or stop this Autopilot run."
        )
        options = ["abort"]
    elif phase == "before":
        summary = f"Human checkpoint before node {leaf['short_path']} (role={leaf['role']}, round {run['round']})."
        options = ["approve", "revise", "abort"]
    else:
        summary = f"Human checkpoint after node {leaf['short_path']}: {nstate.get('summary') or '(completed)'}"
        options = ["approve", "abort"] if run["round"] >= run["config"]["budget"]["max_rounds"] else ["approve", "revise", "abort"]
    expires_epoch, expires_iso = _checkpoint_expiry(run, ctx.clock)
    run["pending_decision"] = {
        "decision_id": _new_decision_id(run, leaf["path"], phase),
        "kind": kind,
        "node": leaf["path"],
        "short_node": leaf["short_path"],
        "phase": phase,
        "round": run["round"],
        "role": leaf["role"],
        "summary": summary,
        "verdict": nstate.get("verdict"),
        "agent_run_id": nstate.get("last_run_id"),
        "input_digest": nstate.get("last_input_digest"),
        "expires_at": expires_iso,
        "expires_at_epoch": expires_epoch,
        "options": options,
    }
    _append_event(ctx.run_dir, "checkpoint_paused", {"kind": kind, "node": leaf["path"], "phase": phase, "round": run["round"]})


def _record_leaf_outcome(
    ctx: _ExecContext,
    run: dict[str, Any],
    leaf: dict[str, Any],
    outcome: _LeafOutcome,
    elapsed: float,
) -> bool:
    """Apply a verified leaf outcome under .state.lock. Returns True if driver should continue."""
    nstate = run["node_states"][leaf["path"]]
    run["execution_elapsed_seconds"] = round(float(run["execution_elapsed_seconds"]) + max(0.0, elapsed), 4)
    if outcome.needs_reconciliation:
        run["status"] = "needs_reconciliation"
        run["stop_reason"] = outcome.summary
        run["reconciliation"] = {
            "recorded_at": now(),
            "node": leaf["path"],
            "agent_run_id": nstate.get("last_run_id"),
            "input_digest": nstate.get("last_input_digest"),
            "observed_status": outcome.status,
            "reason": outcome.summary,
        }
        _append_event(ctx.run_dir, "reconciliation_required", run["reconciliation"])
        _save_run_state(ctx.run_dir, run)
        return False
    stop_reason = _read_stop_reason(ctx.run_dir, run)
    if stop_reason is not None:
        if outcome.status == "succeeded":
            nstate["status"] = "completed"
            nstate["summary"] = outcome.summary
            nstate["response_excerpt"] = outcome.response_excerpt
            nstate["verdict"] = outcome.verdict
            nstate["output_sha256"] = outcome.output_sha256
        else:
            nstate["status"] = "cancelled" if outcome.status == "cancelled" else "failed"
            nstate["summary"] = outcome.summary
        run["reconciliation"] = None
        _finalize_stopped(ctx.run_dir, run, stop_reason)
        return False
    run["in_flight"] = None
    run["reconciliation"] = None
    if outcome.status != "succeeded":
        nstate["status"] = "failed"
        nstate["summary"] = outcome.summary
        run["status"] = "failed"
        run["stop_reason"] = f"Leaf {leaf['short_path']} {outcome.status}: {outcome.summary}"
        run["finished_at"] = now()
        _append_event(ctx.run_dir, "leaf_failed", {"node": leaf["path"], "status": outcome.status, "error": outcome.summary})
        _save_run_state(ctx.run_dir, run)
        return False
    run["status"] = "running"
    run["stop_reason"] = None
    nstate["status"] = "completed"
    nstate["summary"] = outcome.summary
    nstate["response_excerpt"] = outcome.response_excerpt
    nstate["verdict"] = outcome.verdict
    nstate["output_sha256"] = outcome.output_sha256
    _append_event(
        ctx.run_dir,
        "leaf_completed",
        {
            "node": leaf["path"],
            "round": run["round"],
            "agent_run_id": nstate["last_run_id"],
            "verdict": outcome.verdict,
            "input_digest": nstate["last_input_digest"],
            "output_sha256": outcome.output_sha256,
        },
    )
    gate = _gate_for_leaf(run, leaf["path"])
    if gate["mode"] == "human" and gate["when"] in ("after", "both") and nstate["after_approved_round"] < run["round"]:
        _pause_at_leaf(ctx, run, leaf, kind="node_checkpoint", phase="after")
        _save_run_state(ctx.run_dir, run)
        return False
    run["cursor"] += 1
    _save_run_state(ctx.run_dir, run)
    return True


def _reconcile_in_flight_locked(ctx: _ExecContext, run: dict[str, Any]) -> bool:
    """Reconcile a pre-dispatched attempt after a lost parent without re-dispatching."""
    in_flight = run.get("in_flight")
    if not isinstance(in_flight, dict):
        return True
    leaf = next((item for item in run["leaves"] if item["path"] == in_flight.get("node")), None)
    if leaf is None:
        run["status"] = "needs_reconciliation"
        run["stop_reason"] = "In-flight record references an unknown workflow node"
        _save_run_state(ctx.run_dir, run)
        return False
    agent_run_id = str(in_flight.get("agent_run_id") or "")
    input_digest = str(in_flight.get("input_digest") or "")
    if in_flight.get("used_custom_runner"):
        outcome = _LeafOutcome(
            status="lost_parent",
            summary=f"Previous driver exited while custom runner attempt {agent_run_id} was in flight; manual reconciliation required.",
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=True,
        )
        return _record_leaf_outcome(ctx, run, leaf, outcome, elapsed=0.0)
    outcome = _outcome_from_inspected_run(ctx.state, run["project"], agent_run_id, input_digest, leaf["role"])
    if outcome.status != "succeeded" and not outcome.needs_reconciliation and _read_stop_reason(ctx.run_dir, run) is None:
        outcome = _LeafOutcome(
            status=outcome.status,
            summary=f"Original attempt {agent_run_id} ended with status={outcome.status}: {outcome.summary}",
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=True,
        )
    return _record_leaf_outcome(ctx, run, leaf, outcome, elapsed=0.0)


def _prepare_dispatch_locked(ctx: _ExecContext, run: dict[str, Any], leaf: dict[str, Any]) -> _DispatchTicket | None:
    """Persist durable pre-dispatch identity under .state.lock before spawning any backend."""
    budget = run["config"]["budget"]
    remaining = max(0.0, float(budget["wall_seconds"]) - float(run["execution_elapsed_seconds"]))
    if remaining < 1.0:
        err = "Autopilot execution wall_seconds budget exhausted"
        _record_leaf_outcome(
            ctx,
            run,
            leaf,
            _LeafOutcome(status="budget_exhausted", summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err),
            elapsed=0.0,
        )
        return None
    timeout = min(int(budget["leaf_timeout_seconds"]), int(remaining))
    input_dir = _allocate_input_dir(ctx.run_dir, run, leaf)
    task_bytes = _build_leaf_task(run, leaf)
    prepared = workflow_definitions.prepare_input_from_manifest(
        ctx.run_dir / "manifest",
        leaf["path"],
        task_bytes,
        input_dir,
        int(budget["max_prompt_bytes"]),
        manifest_digest=run["manifest_digest"],
    )
    agent_run_id = uuid.uuid4().hex
    nstate = run["node_states"][leaf["path"]]
    nstate["status"] = "dispatched"
    nstate["attempts"] = int(nstate["attempts"]) + 1
    nstate["last_run_id"] = agent_run_id
    nstate["last_input_digest"] = str(prepared["digest"])
    run["in_flight"] = {
        "node": leaf["path"],
        "short_node": leaf["short_path"],
        "round": run["round"],
        "agent_run_id": agent_run_id,
        "input_digest": str(prepared["digest"]),
        "input_dir": str(input_dir),
        "dispatched_at": now(),
        "used_custom_runner": ctx.leaf_runner is not None,
    }
    _append_event(
        ctx.run_dir,
        "leaf_dispatched",
        {
            "node": leaf["path"],
            "round": run["round"],
            "role": leaf["role"],
            "agent_run_id": agent_run_id,
            "input_digest": str(prepared["digest"]),
        },
    )
    _save_run_state(ctx.run_dir, run)
    return _DispatchTicket(
        leaf=leaf,
        agent_run_id=agent_run_id,
        input_dir=input_dir,
        input_digest=str(prepared["digest"]),
        task_text=task_bytes.decode("utf-8"),
        timeout=timeout,
        mode=run["config"]["mode"],
        routing=_routing_for_leaf(run["config"]["routing"], leaf["role"]),
        round_num=run["round"],
        project=run["project"],
        run_id=run["run_id"],
    )


def _execute_dispatch_unlocked(ctx: _ExecContext, ticket: _DispatchTicket) -> tuple[_LeafOutcome, float]:
    """Run one pre-dispatched leaf OUTSIDE .state.lock so STOP and checkpoint edits never block."""
    stop_fn = lambda: _stop_flag_present(ctx.run_dir)  # noqa: E731
    if stop_fn():
        return _LeafOutcome(
            status="cancelled",
            summary="stopped before leaf dispatch",
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error="stopped before leaf dispatch",
        ), 0.0
    started = _measure_tick(ctx.clock)
    if ctx.leaf_runner is not None:
        try:
            result_doc = ctx.leaf_runner({
                "run_id": ticket.run_id,
                "agent_run_id": ticket.agent_run_id,
                "round": ticket.round_num,
                "project": ticket.project,
                "leaf": ticket.leaf,
                "input_dir": ticket.input_dir,
                "input_digest": ticket.input_digest,
                "task_text": ticket.task_text,
                "timeout": ticket.timeout,
                "mode": ticket.mode,
                "routing": ticket.routing,
                "stop_requested": stop_fn,
            })
        except (OSError, ValueError, RuntimeError) as error:
            result_doc = {"status": "failed", "error": str(error)}
        elapsed = max(0.0, _measure_tick(ctx.clock) - started)
        return _outcome_from_custom_runner(result_doc, ticket.leaf["role"]), elapsed

    try:
        result_doc = agent_runs.run_input(
            ctx.state,
            ticket.project,
            ticket.input_dir,
            timeout=ticket.timeout,
            backend=ticket.routing["backend"],
            model=ticket.routing["model"],
            effort=ticket.routing["effort"],
            reason=ticket.routing["backend_reason"],
            codex_config=ticket.routing["codex_config"],
            mode=ticket.mode,
            use_project_bindings=ticket.routing["use_project_bindings"],
            routing_profile=ticket.routing["routing_profile"],
            allow_provider_switch=ticket.routing["allow_provider_switch"],
            input_digest=ticket.input_digest,
            run_id=ticket.agent_run_id,
            stop_requested=stop_fn,
            deadline=time.monotonic() + float(ticket.timeout),
        )
    except (OSError, ValueError, RuntimeError) as error:
        elapsed = max(0.0, _measure_tick(ctx.clock) - started)
        return _LeafOutcome(
            status="failed",
            summary=str(error),
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=str(error),
        ), elapsed

    elapsed = max(0.0, _measure_tick(ctx.clock) - started)
    if str(result_doc.get("status", "failed")) != "succeeded":
        status = str(result_doc.get("status", "failed"))
        err = str(result_doc.get("error") or status)
        return _LeafOutcome(
            status=status,
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=status in ("preparing", "running", "unknown"),
            error=err,
        ), elapsed
    outcome = _outcome_from_inspected_run(
        ctx.state,
        ticket.project,
        ticket.agent_run_id,
        ticket.input_digest,
        ticket.leaf["role"],
    )
    return outcome, elapsed


def _advance_running_cursor(ctx: _ExecContext, run: dict[str, Any], run_id: str) -> tuple[dict[str, Any], _DispatchTicket | None]:
    while run["status"] == "running":
        if run["cursor"] >= len(run["leaves"]):
            if not _finish_round_or_loop(ctx.run_dir, run, ctx.clock):
                return _save_run_state(ctx.run_dir, run), None
            _save_run_state(ctx.run_dir, run)
            continue
        leaf = run["leaves"][run["cursor"]]
        nstate = run["node_states"][leaf["path"]]
        if not leaf["readonly_safe"]:
            _pause_at_leaf(ctx, run, leaf, kind="workspace_handoff_required", phase="before")
            return _save_run_state(ctx.run_dir, run), None
        gate = _gate_for_leaf(run, leaf["path"])
        if gate["mode"] == "human" and gate["when"] in ("before", "both") and nstate["before_approved_round"] < run["round"]:
            _pause_at_leaf(ctx, run, leaf, kind="node_checkpoint", phase="before")
            return _save_run_state(ctx.run_dir, run), None
        ticket = _prepare_dispatch_locked(ctx, run, leaf)
        _, latest = _load_run_state(ctx.state, run_id)
        return latest, ticket
    return run, None


def _next_step_under_state_lock(ctx: _ExecContext, run_id: str) -> tuple[dict[str, Any], _DispatchTicket | None]:
    """Advance state machine up to either a terminal/paused state or one pre-dispatched leaf ticket."""
    with _state_lock(ctx.run_dir):
        _, run = _load_run_state(ctx.state, run_id)
        if _expire_if_past_deadline(ctx.run_dir, run, ctx.clock):
            return _save_run_state(ctx.run_dir, run), None
        if (
            run["status"] not in _TERMINAL_STATUSES
            and run.get("in_flight") is not None
            and not _reconcile_in_flight_locked(ctx, run)
        ):
            _, latest = _load_run_state(ctx.state, run_id)
            return latest, None
        stop_reason = _read_stop_reason(ctx.run_dir, run)
        if stop_reason is not None and run["status"] not in _TERMINAL_STATUSES:
            return _finalize_stopped(ctx.run_dir, run, stop_reason), None
        return _advance_running_cursor(ctx, run, run_id)


def _finalize_stopping_if_idle(ctx: _ExecContext, run_id: str) -> None:
    if not _stop_flag_present(ctx.run_dir):
        return
    try:
        with _state_lock(ctx.run_dir):
            if _driver_is_active(ctx.run_dir):
                return
            _, latest = _load_run_state(ctx.state, run_id)
            if latest["status"] == "stopping":
                extra_event = _observe_in_flight_for_stop(ctx.state, latest)
                _finalize_stopped(
                    ctx.run_dir,
                    latest,
                    _read_stop_reason(ctx.run_dir, latest) or "stopped by operator",
                    extra_event=extra_event,
                )
    except (OSError, ValueError):
        pass


def _drive_run(ctx: _ExecContext, run_id: str) -> dict[str, Any]:
    """Drive a run under .advance.lock, releasing .state.lock during every leaf execution."""
    try:
        advance_ctx = _advance_lock(ctx.run_dir)
        advance_ctx.__enter__()
    except BlockingIOError as error:
        raise ValueError(f"Autopilot run {run_id} is currently advancing in another process") from error
    try:
        try:
            while True:
                state_doc, ticket = _next_step_under_state_lock(ctx, run_id)
                if ticket is None:
                    return state_doc
                outcome, elapsed = _execute_dispatch_unlocked(ctx, ticket)
                with _state_lock(ctx.run_dir):
                    _, latest = _load_run_state(ctx.state, run_id)
                    keep_going = _record_leaf_outcome(ctx, latest, ticket.leaf, outcome, elapsed)
                    if not keep_going:
                        _, final_doc = _load_run_state(ctx.state, run_id)
                        return final_doc
        finally:
            advance_ctx.__exit__(None, None, None)
    finally:
        _finalize_stopping_if_idle(ctx, run_id)


def start_run(
    state: State,
    *,
    profile_name: str | None = None,
    config_path: Path | None = None,
    raw_config: dict[str, Any] | None = None,
    options: StartOptions | None = None,
) -> dict[str, Any]:
    """Bootstrap, freeze manifest, and launch an Autopilot run from a profile or config."""
    sources = sum(item is not None for item in (profile_name, config_path, raw_config))
    if sources != 1:
        raise ValueError("Provide exactly one of profile_name, config_path, or raw_config")
    opts = options or StartOptions()
    if profile_name is not None:
        base_config = profiles.load_profile(state, profile_name)["config"]
    elif config_path is not None:
        base_config = profiles.load_config_file(config_path, require_goal=False)
    else:
        assert raw_config is not None
        base_config = profiles.normalize_config(raw_config, require_goal=False)
    config = _apply_start_overrides(base_config, opts)
    project = state.project(config["project"])
    root_id, root_version, preset_id = _resolve_workflow(state, config["workflow"], config["workflow_version"])
    root_doc = workflow_definitions.get(state, root_id, root_version, material=True)
    definition = root_doc["definition"]
    grant = {"schema_version": 1, "permissions": definition["permissions"], "limits": definition["limits"]}
    previewed = workflow_definitions.preview(state.root, root_id, root_version, grant)
    preview_leaves = _extract_leaves(previewed)
    base_resolved_checkpoints = _resolve_checkpoint_map(config["checkpoints"], preview_leaves)
    effective_checkpoints = _apply_runtime_checkpoint_overrides(base_resolved_checkpoints, config, preview_leaves, opts)
    initial_context = _snapshot_initial_context(config, project)

    run_id = uuid.uuid4().hex[:16]
    run_dir = _run_dir(state, run_id, create=True)
    state_persisted = False
    try:
        with _state_lock(run_dir):
            manifest = workflow_definitions.prepare_manifest(state.root, root_id, root_version, grant, run_dir / "manifest")
            checked = workflow_definitions.inspect_manifest(run_dir / "manifest", material=True)
            leaves = _extract_leaves(checked["composition"])
            resolved_checkpoints = _resolve_checkpoint_map(effective_checkpoints, leaves)
            run: dict[str, Any] = {
                "schema_version": 1,
                "kind": "autopilot-run",
                "run_id": run_id,
                "project": config["project"],
                "profile_name": profile_name or config.get("name"),
                "workflow": {"id": root_id, "version": root_version, "preset": preset_id},
                "manifest_digest": manifest["digest"],
                "preview_sha256": checked["manifest"]["preview_sha256"],
                "config": config,
                "checkpoints": resolved_checkpoints,
                "checkpoint_changes": [],
                "leaves": leaves,
                "node_states": _initial_node_states(leaves),
                "initial_context": initial_context,
                "feedback_notes": [],
                "decision_history": [],
                "round_history": [],
                "in_flight": None,
                "stop_request": None,
                "reconciliation": None,
                "input_seq": 0,
                "round": 1,
                "cursor": 0,
                "status": "running",
                "pending_decision": None,
                "acceptance_report": None,
                "stop_reason": None,
                "acceptance_note": None,
                "execution_elapsed_seconds": 0.0,
                "created_at": now(),
                "updated_at": now(),
                "finished_at": None,
            }
            _append_event(
                run_dir,
                "run_started",
                {"project": config["project"], "workflow": run["workflow"], "manifest_digest": manifest["digest"]},
            )
            persisted = _save_run_state(run_dir, run)
            state_persisted = True
        if not opts.auto_advance:
            return persisted
        return _drive_run(_ExecContext(state, run_dir, opts.leaf_runner, opts.clock), run_id)
    except Exception:
        if not state_persisted:
            shutil.rmtree(run_dir, ignore_errors=True)
        raise


def advance_run(
    state: State,
    run_id: str,
    *,
    leaf_runner: LeafRunner | None = None,
    clock: ClockFn | None = None,
) -> dict[str, Any]:
    """Continue a runnable Autopilot run until completion, checkpoint, or reconciliation."""
    run_dir, _ = _load_run_state(state, run_id)
    return _drive_run(_ExecContext(state, run_dir, leaf_runner, clock), run_id)


def _checkpoint_still_gates_pending(pending: dict[str, Any], spec: dict[str, str]) -> bool:
    if spec["mode"] != "human":
        return False
    if pending["kind"] == "final_acceptance":
        return True
    return spec["when"] in (pending["phase"], "both")


def _checkpoint_scope(run: dict[str, Any], canonical: str, spec: dict[str, str]) -> str:
    if canonical == profiles.FINAL_ACCEPT_GATE:
        return "current_round"
    node_status = run["node_states"][canonical]["status"]
    if node_status == "dispatched":
        return "next_round" if spec["when"] == "before" else "current_round"
    if node_status == "completed":
        pending = run.get("pending_decision")
        paused_after = isinstance(pending, dict) and pending.get("node") == canonical and pending.get("phase") == "after"
        return "current_round" if paused_after else "next_round"
    return "current_round"


def set_checkpoint(
    state: State,
    run_id: str,
    target: str,
    *,
    mode: str,
    options: CheckpointOptions | None = None,
) -> dict[str, Any]:
    """Dynamically register a checkpoint change under the original run identity without blocking on live leaves."""
    opts = options or CheckpointOptions()
    run_dir, _ = _load_run_state(state, run_id)
    with _state_lock(run_dir):
        _, run = _load_run_state(state, run_id)
        if _expire_if_past_deadline(run_dir, run, opts.clock):
            _save_run_state(run_dir, run)
            raise ValueError(f"Autopilot run {run_id} expired: {run['stop_reason']}")
        if run["status"] in _NON_EDITABLE_STATUSES:
            raise ValueError(f"Cannot modify checkpoints on run {run_id} (status={run['status']})")
        canonical = resolve_checkpoint_target(target, run["leaves"])
        spec_input: Any = {"mode": mode, **({"when": opts.when} if opts.when is not None else {})}
        spec = profiles.normalize_checkpoint_spec(canonical, spec_input)
        scope = _checkpoint_scope(run, canonical, spec)
        released_pending = False
        pending = run.get("pending_decision")
        if (
            isinstance(pending, dict)
            and pending.get("kind") in ("node_checkpoint", "final_acceptance")
            and pending.get("node") == canonical
            and not _checkpoint_still_gates_pending(pending, spec)
        ):
            if pending["kind"] == "node_checkpoint":
                nstate = run["node_states"][canonical]
                if pending["phase"] == "before":
                    nstate["before_approved_round"] = run["round"]
                else:
                    nstate["after_approved_round"] = run["round"]
                    run["cursor"] += 1
                run["pending_decision"] = None
                run["status"] = "running"
                released_pending = True
            elif (run.get("acceptance_report") or {}).get("all_reviews_approved"):
                run["pending_decision"] = None
                run["status"] = "running"
                released_pending = True
        change_record = {
            "recorded_at": now(),
            "run_id": run["run_id"],
            "manifest_digest": run["manifest_digest"],
            "preview_sha256": run["preview_sha256"],
            "round": run["round"],
            "node": canonical,
            "previous": run["checkpoints"].get(canonical),
            "updated": spec,
            "applies_to": scope,
            "released_paused_checkpoint": released_pending,
        }
        run["checkpoints"][canonical] = spec
        run["checkpoint_changes"].append(change_record)
        _append_event(run_dir, "checkpoint_updated", change_record)
        return _save_run_state(run_dir, run)


def _observe_in_flight_for_stop(state: State, run: dict[str, Any]) -> dict[str, Any] | None:
    in_flight = run.get("in_flight")
    if not isinstance(in_flight, dict):
        return None
    leaf = next((item for item in run["leaves"] if item["path"] == in_flight.get("node")), None)
    agent_run_id = str(in_flight.get("agent_run_id") or "")
    input_digest = str(in_flight.get("input_digest") or "")
    if leaf is None or in_flight.get("used_custom_runner"):
        if run.get("reconciliation") is None:
            run["reconciliation"] = {
                "recorded_at": now(),
                "node": in_flight.get("node"),
                "agent_run_id": agent_run_id or None,
                "input_digest": input_digest or None,
                "observed_status": "lost_parent",
                "reason": f"Stopped after lost parent while attempt {agent_run_id} was unreconciled",
            }
        return {"unreconciled_agent_run_id": agent_run_id} if agent_run_id else None
    outcome = _outcome_from_inspected_run(state, run["project"], agent_run_id, input_digest, leaf["role"])
    nstate = run["node_states"][leaf["path"]]
    if outcome.needs_reconciliation:
        run["reconciliation"] = {
            "recorded_at": now(),
            "node": leaf["path"],
            "agent_run_id": agent_run_id,
            "input_digest": input_digest,
            "observed_status": outcome.status,
            "reason": outcome.summary,
        }
        return {"unreconciled_agent_run_id": agent_run_id}
    if outcome.status == "succeeded":
        nstate["status"] = "completed"
        nstate["summary"] = outcome.summary
        nstate["response_excerpt"] = outcome.response_excerpt
        nstate["verdict"] = outcome.verdict
        nstate["output_sha256"] = outcome.output_sha256
    else:
        nstate["status"] = "cancelled" if outcome.status == "cancelled" else "failed"
        nstate["summary"] = outcome.summary
    run["reconciliation"] = None
    return None


def stop_run(
    state: State,
    run_id: str,
    *,
    reason: str | None = None,
    clock: ClockFn | None = None,
) -> dict[str, Any]:
    """Explicitly register human STOP without blocking on an in-flight leaf."""
    run_dir, _ = _load_run_state(state, run_id)
    with _state_lock(run_dir):
        _, run = _load_run_state(state, run_id)
        if _expire_if_past_deadline(run_dir, run, clock):
            _save_run_state(run_dir, run)
            raise ValueError(f"Autopilot run {run_id} already expired: {run['stop_reason']}")
        if run["status"] in _TERMINAL_STATUSES:
            raise ValueError(f"Autopilot run {run_id} is already terminal (status={run['status']})")
        cleaned = reason.strip() if isinstance(reason, str) and reason.strip() else "stopped by operator"
        stop_record = _write_stop_flag(run_dir, run_id, cleaned)
        run["stop_request"] = stop_record
        if run["status"] in ("running", "stopping") and _driver_is_active(run_dir):
            if run["status"] != "stopping":
                run["status"] = "stopping"
                run["stop_reason"] = cleaned
                _append_event(run_dir, "stop_requested", {"run_id": run_id, "round": run["round"], "reason": cleaned})
            return _save_run_state(run_dir, run)
        extra_event = _observe_in_flight_for_stop(state, run)
        return _finalize_stopped(run_dir, run, cleaned, extra_event=extra_event)


def _apply_final_decision(run_dir: Path, run: dict[str, Any], action: str, note: str | None) -> None:
    if action == "approve":
        run["status"] = "completed"
        run["acceptance_note"] = note
        run["pending_decision"] = None
        run["finished_at"] = now()
        _append_event(run_dir, "run_completed", {"round": run["round"], "auto_accepted": False, "note": note})
        return
    if note is None:
        raise ValueError("Action 'revise' requires a non-empty --note describing what to change")
    if run["round"] >= run["config"]["budget"]["max_rounds"]:
        raise ValueError("Cannot start another revision round: budget.max_rounds reached")
    run["pending_decision"] = None
    run["status"] = "running"
    _begin_next_round(run_dir, run, source="operator-acceptance", note=note)


def _apply_node_decision(run: dict[str, Any], action: str, note: str | None) -> None:
    pending = run["pending_decision"]
    nstate = run["node_states"][pending["node"]]
    if action == "approve":
        if note is not None:
            run["feedback_notes"].append({"round": run["round"], "source": "operator-checkpoint", "note": note})
        if pending["phase"] == "before":
            nstate["before_approved_round"] = run["round"]
        else:
            nstate["after_approved_round"] = run["round"]
            run["cursor"] += 1
        run["pending_decision"] = None
        run["status"] = "running"
        return
    if note is None:
        raise ValueError("Action 'revise' requires a non-empty --note describing what to adjust")
    if pending["phase"] == "before":
        run["feedback_notes"].append({"round": run["round"], "source": f"operator-revise:{pending['short_node']}", "note": note})
        nstate["before_approved_round"] = run["round"]
    else:
        if run["round"] >= run["config"]["budget"]["max_rounds"]:
            raise ValueError("Cannot re-run node after revision: budget.max_rounds reached")
        run["round_history"].append({
            "round": run["round"],
            "partial": True,
            "revised_node": pending["short_node"],
            "completed_at": now(),
            "node_states": {k: dict(v) for k, v in run["node_states"].items()},
        })
        run["round"] += 1
        run["acceptance_report"] = None
        run["feedback_notes"].append({"round": run["round"], "source": f"operator-revise:{pending['short_node']}", "note": note})
        _reset_node_outcome(nstate)
        nstate["before_approved_round"] = run["round"]
    run["pending_decision"] = None
    run["status"] = "running"


def _apply_decision(run_dir: Path, run: dict[str, Any], action: str, note: str | None) -> None:
    pending = run["pending_decision"]
    cleaned_note = note.strip() if isinstance(note, str) and note.strip() else None
    history_entry = {
        "decision_id": pending["decision_id"],
        "recorded_at": now(),
        "action": action,
        "node": pending["node"],
        "phase": pending["phase"],
        "round": run["round"],
        "note": cleaned_note,
    }
    if action == "abort":
        run["decision_history"].append(history_entry)
        _append_event(run_dir, "decision_recorded", history_entry)
        run["status"] = "aborted"
        run["stop_reason"] = cleaned_note or "aborted by operator"
        run["pending_decision"] = None
        run["finished_at"] = now()
        _append_event(run_dir, "run_aborted", {"reason": run["stop_reason"]})
        return
    if pending["kind"] == "workspace_handoff_required":
        raise ValueError("Leaf requires formal workspace authorization; abort autopilot or execute via ergora run development")
    if pending["kind"] == "final_acceptance":
        _apply_final_decision(run_dir, run, action, cleaned_note)
    else:
        _apply_node_decision(run, action, cleaned_note)
    run["decision_history"].append(history_entry)
    _append_event(run_dir, "decision_recorded", history_entry)


def decide_run(
    state: State,
    run_id: str,
    action: str,
    options: DecisionOptions | None = None,
) -> dict[str, Any]:
    """Record a human decision (``approve``, ``revise``, or ``abort``) for a paused run."""
    if action not in ("approve", "revise", "abort"):
        raise ValueError("Decision action must be 'approve', 'revise', or 'abort'")
    opts = options or DecisionOptions()
    run_dir, _ = _load_run_state(state, run_id)
    with _state_lock(run_dir):
        _, run = _load_run_state(state, run_id)
        if _expire_if_past_deadline(run_dir, run, opts.clock):
            _save_run_state(run_dir, run)
            raise ValueError(f"Autopilot checkpoint expired for run {run_id}: {run['stop_reason']}")
        pending = run.get("pending_decision")
        if run["status"] not in ("awaiting_decision", "awaiting_acceptance") or pending is None:
            raise ValueError(f"Autopilot run {run_id} has no pending human decision (status={run['status']})")
        if opts.expected_decision_id is not None and pending["decision_id"] != opts.expected_decision_id:
            raise ValueError(
                f"Stale or duplicate decision_id {opts.expected_decision_id!r}; current pending is {pending['decision_id']!r}"
            )
        _apply_decision(run_dir, run, action, opts.note)
        persisted = _save_run_state(run_dir, run)
    if persisted["status"] == "running" and opts.auto_advance:
        return _drive_run(_ExecContext(state, run_dir, opts.leaf_runner, opts.clock), run_id)
    return persisted


def inspect_run(state: State, run_id: str, *, clock: ClockFn | None = None) -> dict[str, Any]:
    """Return full verified state for one Autopilot run, enforcing checkpoint expiry if elapsed."""
    run_dir, run = _load_run_state(state, run_id)
    pending = run.get("pending_decision")
    deadline = pending.get("expires_at_epoch") if isinstance(pending, dict) else None
    if isinstance(deadline, int | float) and _current_epoch(clock) > float(deadline):
        with _state_lock(run_dir):
            _, locked = _load_run_state(state, run_id)
            if _expire_if_past_deadline(run_dir, locked, clock):
                return _save_run_state(run_dir, locked)
            return locked
    return run


def list_runs(state: State, *, project_id: str | None = None) -> list[dict[str, Any]]:
    """List valid recorded Autopilot runs, newest first, skipping corrupted entries safely."""
    base = _runs_dir(state, create=False)
    if not base.exists():
        return []
    rows: list[dict[str, Any]] = []
    for child in sorted(base.iterdir()):
        if _RUN_ID_RE.fullmatch(child.name) is None:
            continue
        try:
            if not child.is_dir() or is_link(child) or not (child / "state.json").exists():
                continue
            _, run = _load_run_state(state, child.name)
        except (OSError, ValueError):
            continue
        if project_id is not None and run["project"] != project_id:
            continue
        rows.append({
            "run_id": run["run_id"],
            "project": run["project"],
            "profile_name": run["profile_name"],
            "workflow": run["workflow"]["preset"] or run["workflow"]["id"],
            "status": run["status"],
            "round": run["round"],
            "pending_node": run["pending_decision"]["short_node"] if run["pending_decision"] else None,
            "created_at": run["created_at"],
            "updated_at": run["updated_at"],
        })
    rows.sort(key=lambda item: (item["updated_at"], item["run_id"]), reverse=True)
    return rows
