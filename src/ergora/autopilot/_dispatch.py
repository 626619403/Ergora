"""Leaf prompt compilation, timeout/inactivity enforcement, heartbeats, and result verification."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ergora.agents.runs as agent_runs
import ergora.definitions.workflows as workflow_definitions
from ergora.autopilot import _events, _store, profiles
from ergora.autopilot._types import (
    APPROVE_TOKENS,
    DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    MAX_RESPONSE_EXCERPT_CHARS,
    MAX_SUMMARY_CHARS,
    REQUEST_CHANGES_TOKENS,
    DispatchTicket,
    ExecContext,
    LeafOutcome,
    RunVerificationPolicy,
    measure_tick,
)
from ergora.storage.assets import canonical_sha256
from ergora.storage.state import State, now


@dataclass(frozen=True)
class LeafVerificationTarget:
    """Identity and policy expectations for inspecting a completed or reconciled agent run."""

    project_id: str
    agent_run_id: str
    expected_input_digest: str
    role: str
    policy: RunVerificationPolicy | None = None


def verify_run_binding(state: State, run: dict[str, Any]) -> None:
    """Re-verify pinned project revision and readonly-tools workspace identity before dispatch/resume."""
    project = state.project(run["project"])
    expected_rev = run.get("project_revision")
    if expected_rev is not None and project.get("revision") != expected_rev:
        raise ValueError("Project revision changed before Autopilot leaf admission")
    if run["config"]["mode"] == "readonly-tools":
        expected_ws = run.get("workspace")
        if not isinstance(expected_ws, dict):
            raise ValueError("Read-only tools Autopilot run is missing its pinned workspace identity")
        current_ws = agent_runs.readonly_tools_workspace(project)
        if current_ws != expected_ws:
            raise ValueError("Registered checkout changed before Autopilot leaf admission")


def format_upstream_evidence(run: dict[str, Any]) -> list[str]:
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


def build_leaf_task(run: dict[str, Any], leaf: dict[str, Any]) -> bytes:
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
    lines.extend(format_upstream_evidence(run))
    if run["feedback_notes"]:
        lines.extend(["", "Feedback & Revision Notes:"])
        lines.extend(f"- [round {note['round']} / {note['source']}] {note['note']}" for note in run["feedback_notes"])
    return ("\n".join(lines).strip() + "\n").encode("utf-8")


def routing_for_leaf(routing: dict[str, Any], role: str) -> dict[str, Any]:
    if role == "reviewer":
        backend = routing["review_backend"] or routing["backend"]
        model = routing["review_model"] or routing["model"]
        effort = routing["review_effort"] or (
            profiles.GEMINI_REVIEW_DEFAULT_EFFORT if backend == "antigravity-cli" else routing["effort"]
        )
    else:
        backend = routing["backend"]
        model = routing["model"]
        effort = routing["effort"]
        if effort is None and role == "supervisor" and backend == "antigravity-cli":
            effort = profiles.GEMINI_REVIEW_DEFAULT_EFFORT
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


def classify_verdict_token(raw_value: Any) -> str | None:
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    token = raw_value.strip().lower()
    if token in REQUEST_CHANGES_TOKENS:
        return "request-changes"
    if token in APPROVE_TOKENS:
        return "approve"
    return None


def extract_dict_fields(document: dict[str, Any]) -> tuple[str, str | None, str | None]:
    summary = next(
        (
            str(document[k]).strip()[:MAX_SUMMARY_CHARS]
            for k in ("summary", "response", "message", "conclusion", "report")
            if isinstance(document.get(k), str) and document[k].strip()
        ),
        "",
    )
    artifacts = document.get("artifacts")
    resp = artifacts.get("response") if isinstance(artifacts, dict) else None
    response_excerpt = resp.strip()[:MAX_RESPONSE_EXCERPT_CHARS] if isinstance(resp, str) and resp.strip() else None
    if not summary:
        summary = (response_excerpt or json.dumps(document, sort_keys=True, ensure_ascii=False))[:MAX_SUMMARY_CHARS]
    verdict = next(
        (v for k in ("decision", "verdict", "review_verdict") if (v := classify_verdict_token(document.get(k))) is not None),
        None,
    )
    return summary, verdict, response_excerpt


def extract_structured_fields(document: Any, role: str) -> tuple[str, str | None, str | None]:
    if isinstance(document, dict):
        summary, verdict, response_excerpt = extract_dict_fields(document)
    elif isinstance(document, str) and document.strip():
        summary = document.strip()[:MAX_SUMMARY_CHARS]
        verdict = None
        response_excerpt = summary[:MAX_RESPONSE_EXCERPT_CHARS]
    else:
        summary, verdict, response_excerpt = "", None, None
    if verdict is None and role == "reviewer":
        verdict = "unknown"
    return summary, verdict, response_excerpt


def _timeout_outcome_details(
    result_doc: dict[str, Any],
    *,
    inactivity_timeout: int | None = None,
    explicit_timeout: int | None = None,
    has_leaf_timeout_cap: bool = False,
) -> tuple[str, str]:
    raw_reason = result_doc.get("timeout_reason")
    reason = str(raw_reason).strip() if isinstance(raw_reason, str) and raw_reason.strip() else None
    raw_error = result_doc.get("error")
    err_text = str(raw_error).strip() if isinstance(raw_error, str) and raw_error.strip() else None
    if reason == "inactivity":
        suffix = f" after {inactivity_timeout}s without output" if inactivity_timeout is not None else ""
        return "inactivity", err_text or f"inactivity timeout{suffix}"
    if reason is not None:
        return reason, err_text or f"timed_out ({reason})"
    if has_leaf_timeout_cap:
        suffix = f" after {explicit_timeout}s" if explicit_timeout is not None else ""
        return "leaf_timeout", err_text or f"leaf timeout{suffix}"
    return "wall_timeout", err_text or "wall_seconds budget timeout"


def outcome_from_custom_runner(
    result_doc: dict[str, Any],
    role: str,
    *,
    inactivity_timeout: int | None = None,
    explicit_timeout: int | None = None,
    has_leaf_timeout_cap: bool = False,
) -> LeafOutcome:
    status = str(result_doc.get("status", "failed"))
    if status == "timed_out":
        timeout_reason, err = _timeout_outcome_details(
            result_doc,
            inactivity_timeout=inactivity_timeout,
            explicit_timeout=explicit_timeout,
            has_leaf_timeout_cap=has_leaf_timeout_cap,
        )
        return LeafOutcome(
            status="timed_out",
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=err,
            timeout_reason=timeout_reason,
        )
    if status != "succeeded":
        err = str(result_doc.get("error") or status)
        return LeafOutcome(status=status, summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    payload = result_doc.get("result")
    summary, verdict, excerpt = extract_structured_fields(payload, role)
    if not summary and isinstance(result_doc.get("summary"), str) and result_doc["summary"].strip():
        summary = result_doc["summary"].strip()[:MAX_SUMMARY_CHARS]
    if verdict in (None, "unknown"):
        direct_v = classify_verdict_token(result_doc.get("verdict") or result_doc.get("decision"))
        if direct_v is not None:
            verdict = direct_v
    sha = str(result_doc.get("result_sha256") or canonical_sha256({"summary": summary, "verdict": verdict}))
    return LeafOutcome(
        status="succeeded",
        summary=summary or "(completed)",
        verdict=verdict,
        output_sha256=sha,
        response_excerpt=excerpt,
    )


def _reconciliation_outcome(status: str, message: str) -> LeafOutcome:
    return LeafOutcome(
        status=status,
        summary=message,
        verdict=None,
        output_sha256=None,
        response_excerpt=None,
        needs_reconciliation=True,
        error=message,
    )


def _policy_matches_expected(run_meta: dict[str, Any], policy: RunVerificationPolicy | None) -> bool:
    if policy is None:
        return True
    observed_policy = run_meta.get("policy")
    if isinstance(observed_policy, dict):
        if policy.mode is not None and observed_policy.get("mode") != policy.mode:
            return False
        return not (
            policy.mode == "readonly-tools"
            and observed_policy.get("workspace") != policy.expected_workspace
        )
    return policy.mode != "readonly-tools"


def _verified_succeeded_outcome(observed: dict[str, Any], target: LeafVerificationTarget) -> LeafOutcome:
    run_meta = observed.get("run") or {}
    result_obs = observed.get("result") or {}
    input_obs = observed.get("input") or {}
    prompt_obs = observed.get("prompt") or {}
    result_document = result_obs.get("document")
    if (
        not result_obs.get("available")
        or not isinstance(result_document, dict)
        or not input_obs.get("available")
        or not prompt_obs.get("available")
        or run_meta.get("input_digest") != target.expected_input_digest
        or result_obs.get("sha256") != run_meta.get("result_sha256")
        or not _policy_matches_expected(run_meta, target.policy)
    ):
        msg = (
            f"Original agent run {target.agent_run_id} succeeded without verified structured result/input/policy receipt; "
            f"inspect via `ergora run graph leaf {target.project_id} {target.agent_run_id}`"
        )
        return _reconciliation_outcome("needs_reconciliation", msg)
    summary, verdict, excerpt = extract_structured_fields(result_document, target.role)
    return LeafOutcome(
        status="succeeded",
        summary=summary or "(completed)",
        verdict=verdict,
        output_sha256=str(result_obs["sha256"]),
        response_excerpt=excerpt,
    )


def inspect_verified_leaf_outcome(state: State, target: LeafVerificationTarget) -> LeafOutcome:
    """Inspect an original agent run against both input/result digests and admission policy."""
    try:
        observed = agent_runs.inspect_run(state, target.project_id, target.agent_run_id)
    except (OSError, ValueError) as error:
        return _reconciliation_outcome(
            "needs_reconciliation",
            f"Original agent run {target.agent_run_id} could not be verified: {error}",
        )
    run_meta = observed.get("run") or {}
    status = str(run_meta.get("status", "unknown"))
    if status == "cancelled":
        err = str(run_meta.get("error") or "cancelled")
        return LeafOutcome(status="cancelled", summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    if status in ("preparing", "running", "unknown"):
        return _reconciliation_outcome(
            status,
            f"Original agent run {target.agent_run_id} is non-terminal (status={status}); "
            f"inspect via `ergora run graph leaf {target.project_id} {target.agent_run_id}`",
        )
    if status == "timed_out":
        inact = run_meta.get("inactivity_timeout") if type(run_meta.get("inactivity_timeout")) is int else None
        has_cap = target.policy.has_leaf_timeout_cap if target.policy is not None else False
        timeout_reason, err = _timeout_outcome_details(
            run_meta,
            inactivity_timeout=inact,
            has_leaf_timeout_cap=has_cap,
        )
        return LeafOutcome(
            status="timed_out",
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=err,
            timeout_reason=timeout_reason,
        )
    if status != "succeeded":
        err = str(run_meta.get("error") or status)
        return LeafOutcome(status=status, summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    return _verified_succeeded_outcome(observed, target)


def outcome_from_inspected_run(
    state: State,
    project_id: str,
    agent_run_id: str,
    expected_input_digest: str,
    role: str,
) -> LeafOutcome:
    """Backward-compatible wrapper around ``inspect_verified_leaf_outcome``."""
    return inspect_verified_leaf_outcome(
        state,
        LeafVerificationTarget(project_id, agent_run_id, expected_input_digest, role),
    )


def leaf_cap_is_binding(budget: dict[str, Any], remaining: float) -> bool:
    """Return True when an explicit per-leaf hard cap is at least as tight as remaining wall budget."""
    leaf_cap = budget.get("leaf_timeout_seconds")
    return leaf_cap is not None and float(leaf_cap) <= remaining


def compute_leaf_timeouts(budget: dict[str, Any], remaining: float) -> tuple[int | None, float, int]:
    """Return ``(explicit_timeout, hard_timeout_seconds, inactivity_timeout)`` for one leaf."""
    inactivity_timeout = int(budget.get("inactivity_timeout_seconds") or profiles.DEFAULT_INACTIVITY_TIMEOUT_SECONDS)
    leaf_cap = budget.get("leaf_timeout_seconds")
    if leaf_cap is None:
        return None, remaining, inactivity_timeout
    hard_cap = min(float(leaf_cap), remaining)
    explicit_timeout = min(int(leaf_cap), max(1, int(remaining)))
    return explicit_timeout, hard_cap, inactivity_timeout


def prepare_tickets_locked(
    ctx: ExecContext,
    run: dict[str, Any],
    leaves: list[dict[str, Any]],
) -> list[DispatchTicket] | None:
    """Persist durable pre-dispatch identity under .state.lock for one or more independent leaves."""
    budget = run["config"]["budget"]
    remaining = max(0.0, float(budget["wall_seconds"]) - float(run["execution_elapsed_seconds"]))
    if remaining < 1.0:
        return None
    verify_run_binding(ctx.state, run)
    mode = run["config"]["mode"]
    for leaf in leaves:
        agent_runs.check_restricted_permissions(leaf["permissions"], mode)
    explicit_timeout, hard_timeout_seconds, inactivity_timeout = compute_leaf_timeouts(budget, remaining)
    cap_enforced = leaf_cap_is_binding(budget, remaining)
    prepared_items: list[tuple[dict[str, Any], Path, bytes, dict[str, Any], str]] = []
    for leaf in leaves:
        input_dir = _store.allocate_input_dir(ctx.run_dir, run, leaf)
        task_bytes = build_leaf_task(run, leaf)
        prepared = workflow_definitions.prepare_input_from_manifest(
            ctx.run_dir / "manifest",
            leaf["path"],
            task_bytes,
            input_dir,
            int(budget["max_prompt_bytes"]),
            manifest_digest=run["manifest_digest"],
        )
        prepared_items.append((leaf, input_dir, task_bytes, prepared, uuid.uuid4().hex))

    in_flight_entries: list[dict[str, Any]] = []
    tickets: list[DispatchTicket] = []
    dispatched_at = now()
    expected_revision = run.get("project_revision")
    expected_workspace = run.get("workspace") if mode == "readonly-tools" else None
    for leaf, input_dir, task_bytes, prepared, agent_run_id in prepared_items:
        nstate = run["node_states"][leaf["path"]]
        nstate["status"] = "dispatched"
        nstate["attempts"] = int(nstate["attempts"]) + 1
        nstate["last_run_id"] = agent_run_id
        nstate["last_input_digest"] = str(prepared["digest"])
        nstate["timeout_reason"] = None
        in_flight_entries.append({
            "node": leaf["path"],
            "short_node": leaf["short_path"],
            "role": leaf["role"],
            "round": run["round"],
            "agent_run_id": agent_run_id,
            "input_digest": str(prepared["digest"]),
            "input_dir": str(input_dir),
            "dispatched_at": dispatched_at,
            "used_custom_runner": ctx.leaf_runner is not None,
            "has_leaf_timeout_cap": cap_enforced,
        })
        tickets.append(
            DispatchTicket(
                leaf=leaf,
                agent_run_id=agent_run_id,
                input_dir=input_dir,
                input_digest=str(prepared["digest"]),
                task_text=task_bytes.decode("utf-8"),
                timeout=explicit_timeout,
                hard_timeout_seconds=hard_timeout_seconds,
                inactivity_timeout=inactivity_timeout,
                mode=mode,
                routing=routing_for_leaf(run["config"]["routing"], leaf["role"]),
                round_num=run["round"],
                project=run["project"],
                run_id=run["run_id"],
                expected_revision=expected_revision if type(expected_revision) is int else None,
                expected_workspace=dict(expected_workspace) if isinstance(expected_workspace, dict) else None,
                leaf_cap_enforced=cap_enforced,
            )
        )
    _store.set_in_flight_leaves(run, in_flight_entries)
    active_short = [entry["short_node"] for entry in in_flight_entries]
    for ticket in tickets:
        _events.append_event(
            ctx.run_dir,
            "leaf_dispatched",
            {
                "node": ticket.leaf["path"],
                "short_node": ticket.leaf["short_path"],
                "round": ticket.round_num,
                "role": ticket.leaf["role"],
                "agent_run_id": ticket.agent_run_id,
                "input_digest": ticket.input_digest,
                "mode": ticket.mode,
                "batch_size": len(tickets),
                "active_leaves": active_short,
            },
            on_event=ctx.on_event,
        )
    _store.save_run_state(ctx.run_dir, run)
    return tickets


def _start_heartbeat_worker(
    ctx: ExecContext,
    ticket: DispatchTicket,
    started: float,
    stop_fn: Callable[[], bool],
) -> tuple[threading.Event, threading.Thread | None]:
    done = threading.Event()
    interval = (
        DEFAULT_HEARTBEAT_INTERVAL_SECONDS
        if ctx.heartbeat_interval_seconds is None
        else float(ctx.heartbeat_interval_seconds)
    )
    if interval <= 0:
        return done, None

    def _beat() -> None:
        while not done.wait(timeout=interval):
            if stop_fn():
                return
            elapsed = round(max(0.0, measure_tick(ctx.clock) - started), 2)
            _events.append_event(
                ctx.run_dir,
                "leaf_heartbeat",
                {
                    "node": ticket.leaf["path"],
                    "short_node": ticket.leaf["short_path"],
                    "round": ticket.round_num,
                    "agent_run_id": ticket.agent_run_id,
                    "elapsed_seconds": elapsed,
                    "inactivity_timeout_seconds": ticket.inactivity_timeout,
                    "hard_timeout_seconds": round(ticket.hard_timeout_seconds, 2),
                },
                on_event=ctx.on_event,
            )

    worker = threading.Thread(target=_beat, name=f"ergora-hb-{ticket.agent_run_id[:8]}", daemon=True)
    worker.start()
    return done, worker


def _invoke_custom_runner(
    ctx: ExecContext,
    ticket: DispatchTicket,
    stop_fn: Callable[[], bool],
) -> LeafOutcome:
    assert ctx.leaf_runner is not None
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
            "hard_timeout_seconds": ticket.hard_timeout_seconds,
            "inactivity_timeout": ticket.inactivity_timeout,
            "mode": ticket.mode,
            "expected_revision": ticket.expected_revision,
            "expected_workspace": ticket.expected_workspace,
            "routing": ticket.routing,
            "stop_requested": stop_fn,
        })
    except (OSError, ValueError, RuntimeError) as error:
        result_doc = {"status": "failed", "error": str(error)}
    return outcome_from_custom_runner(
        result_doc,
        ticket.leaf["role"],
        inactivity_timeout=ticket.inactivity_timeout,
        explicit_timeout=ticket.timeout,
        has_leaf_timeout_cap=ticket.leaf_cap_enforced,
    )


def _invoke_agent_backend(
    ctx: ExecContext,
    ticket: DispatchTicket,
    stop_fn: Callable[[], bool],
) -> LeafOutcome:
    extra_kwargs: dict[str, Any] = {}
    if ticket.mode == "readonly-tools":
        if ticket.expected_workspace is None:
            err = "Read-only tools leaf dispatch requires a pinned workspace identity"
            return LeafOutcome(status="failed", summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
        extra_kwargs["expected_workspace"] = ticket.expected_workspace
    try:
        result_doc = agent_runs.run_input(
            ctx.state,
            ticket.project,
            ticket.input_dir,
            timeout=ticket.timeout,
            inactivity_timeout=ticket.inactivity_timeout,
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
            expected_revision=ticket.expected_revision,
            stop_requested=stop_fn,
            deadline=time.monotonic() + ticket.hard_timeout_seconds,
            **extra_kwargs,
        )
    except (OSError, ValueError, RuntimeError) as error:
        return LeafOutcome(
            status="failed",
            summary=str(error),
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=str(error),
        )
    status = str(result_doc.get("status", "failed"))
    if status == "timed_out":
        timeout_reason, err = _timeout_outcome_details(
            result_doc,
            inactivity_timeout=ticket.inactivity_timeout,
            explicit_timeout=ticket.timeout,
            has_leaf_timeout_cap=ticket.leaf_cap_enforced,
        )
        return LeafOutcome(
            status="timed_out",
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=err,
            timeout_reason=timeout_reason,
        )
    if status != "succeeded":
        err = str(result_doc.get("error") or status)
        return LeafOutcome(
            status=status,
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=status in ("preparing", "running", "unknown"),
            error=err,
        )
    return inspect_verified_leaf_outcome(
        ctx.state,
        LeafVerificationTarget(
            project_id=ticket.project,
            agent_run_id=ticket.agent_run_id,
            expected_input_digest=ticket.input_digest,
            role=ticket.leaf["role"],
            policy=RunVerificationPolicy(
                mode=ticket.mode,
                expected_workspace=ticket.expected_workspace,
                has_leaf_timeout_cap=ticket.leaf_cap_enforced,
            ),
        ),
    )


def execute_dispatch_unlocked(
    ctx: ExecContext,
    ticket: DispatchTicket,
    *,
    abort_event: threading.Event | None = None,
) -> tuple[LeafOutcome, float]:
    """Run one pre-dispatched leaf OUTSIDE .state.lock so STOP and checkpoint edits never block."""

    def stop_fn() -> bool:
        return _store.stop_flag_present(ctx.run_dir) or (abort_event is not None and abort_event.is_set())

    if stop_fn():
        return (
            LeafOutcome(
                status="cancelled",
                summary="stopped before leaf dispatch",
                verdict=None,
                output_sha256=None,
                response_excerpt=None,
                error="stopped before leaf dispatch",
            ),
            0.0,
        )
    started = measure_tick(ctx.clock)
    hb_done, hb_worker = _start_heartbeat_worker(ctx, ticket, started, stop_fn)
    try:
        outcome = (
            _invoke_custom_runner(ctx, ticket, stop_fn)
            if ctx.leaf_runner is not None
            else _invoke_agent_backend(ctx, ticket, stop_fn)
        )
    finally:
        hb_done.set()
        if hb_worker is not None:
            hb_worker.join(timeout=1.0)
    elapsed = max(0.0, measure_tick(ctx.clock) - started)
    return outcome, elapsed
