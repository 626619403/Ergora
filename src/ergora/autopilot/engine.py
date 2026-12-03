"""Autopilot DAG execution engine facade with pluggable per-node human checkpoints."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

import ergora.agents.runs as agent_runs
import ergora.definitions.workflows as workflow_definitions
from ergora.autopilot import _checkpoints, _dispatch, _events, _scheduler, _store, profiles
from ergora.autopilot._types import (
    DEFAULT_EVENT_READ_LIMIT,
    MAX_CONTEXT_FILE_BYTES,
    MAX_RESPONSE_EXCERPT_CHARS,
    MAX_RUN_STATE_BYTES,
    MAX_SUMMARY_CHARS,
    MAX_TOTAL_CONTEXT_BYTES,
    NON_EDITABLE_STATUSES,
    RUN_ID_RE,
    TERMINAL_STATUSES,
    CheckpointOptions,
    ClockFn,
    DecisionOptions,
    DispatchTicket,
    EventCallback,
    ExecContext,
    LeafOutcome,
    LeafRunner,
    StartOptions,
    current_epoch,
)
from ergora.storage.assets import is_link
from ergora.storage.state import State, now

# Public and test-imported compatibility re-exports.
_ExecContext = ExecContext
_DispatchTicket = DispatchTicket
_LeafOutcome = LeafOutcome
_save_run_state = _store.save_run_state
_load_run_state = _store.load_run_state
_state_lock = _store.state_lock
_advance_lock = _store.advance_lock
_append_event = _events.append_event
_extract_leaves = _scheduler.extract_leaves
_next_step_under_state_lock = _scheduler.next_step_under_state_lock
_finalize_stopping_if_idle = _scheduler.finalize_stopping_if_idle
_extract_dict_fields = _dispatch.extract_dict_fields
_outcome_from_custom_runner = _dispatch.outcome_from_custom_runner
_execute_dispatch_unlocked = _dispatch.execute_dispatch_unlocked
resolve_checkpoint_target = _checkpoints.resolve_checkpoint_target
format_event_line = _events.format_event_line

__all__ = [
    "MAX_CONTEXT_FILE_BYTES",
    "MAX_RESPONSE_EXCERPT_CHARS",
    "MAX_RUN_STATE_BYTES",
    "MAX_SUMMARY_CHARS",
    "MAX_TOTAL_CONTEXT_BYTES",
    "CheckpointOptions",
    "ClockFn",
    "DecisionOptions",
    "EventCallback",
    "LeafRunner",
    "StartOptions",
    "advance_run",
    "decide_run",
    "format_event_line",
    "inspect_run",
    "list_runs",
    "read_run_events",
    "resolve_checkpoint_target",
    "set_checkpoint",
    "start_run",
    "stop_run",
]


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
    if options.mode is not None:
        merged["mode"] = options.mode
    if options.wall_seconds is not None:
        merged["budget"]["wall_seconds"] = options.wall_seconds
        if (
            merged["budget"]["leaf_timeout_seconds"] is not None
            and merged["budget"]["leaf_timeout_seconds"] > options.wall_seconds
        ):
            merged["budget"]["leaf_timeout_seconds"] = options.wall_seconds
    if options.inactivity_timeout_seconds is not None:
        merged["budget"]["inactivity_timeout_seconds"] = options.inactivity_timeout_seconds
    if options.max_concurrency is not None:
        merged["budget"]["max_concurrency"] = options.max_concurrency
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
        canonical = _checkpoints.resolve_checkpoint_target(gate, leaves)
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


def _load_base_config(
    state: State,
    profile_name: str | None,
    config_path: Path | None,
    raw_config: dict[str, Any] | None,
) -> dict[str, Any]:
    sources = sum(item is not None for item in (profile_name, config_path, raw_config))
    if sources != 1:
        raise ValueError("Provide exactly one of profile_name, config_path, or raw_config")
    if profile_name is not None:
        return profiles.load_profile(state, profile_name)["config"]
    if config_path is not None:
        return profiles.load_config_file(config_path, require_goal=False)
    assert raw_config is not None
    return profiles.normalize_config(raw_config, require_goal=False)


def _drive_run(ctx: ExecContext, run_id: str) -> dict[str, Any]:
    override = (
        _next_step_under_state_lock
        if _next_step_under_state_lock is not _scheduler.next_step_under_state_lock
        else None
    )
    return _scheduler.drive_run(ctx, run_id, next_step_override=override)


def _build_initial_run_doc(
    run_id: str,
    config: dict[str, Any],
    profile_name: str | None,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "dependency_graph_version": 2,
        "kind": "autopilot-run",
        "run_id": run_id,
        "project": config["project"],
        "project_revision": metadata["project_revision"],
        "workspace": metadata["workspace"],
        "profile_name": profile_name or config.get("name"),
        "workflow": metadata["workflow"],
        "manifest_digest": metadata["manifest_digest"],
        "preview_sha256": metadata["preview_sha256"],
        "config": config,
        "checkpoints": metadata["checkpoints"],
        "checkpoint_changes": [],
        "leaves": metadata["leaves"],
        "node_states": _store.initial_node_states(metadata["leaves"]),
        "initial_context": metadata["initial_context"],
        "admission": metadata["admission"],
        "feedback_notes": [],
        "decision_history": [],
        "round_history": [],
        "in_flight": None,
        "in_flight_leaves": [],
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


def start_run(
    state: State,
    *,
    profile_name: str | None = None,
    config_path: Path | None = None,
    raw_config: dict[str, Any] | None = None,
    options: StartOptions | None = None,
) -> dict[str, Any]:
    """Bootstrap, freeze manifest, and launch an Autopilot run from a profile or config."""
    opts = options or StartOptions()
    base_config = _load_base_config(state, profile_name, config_path, raw_config)
    config = _apply_start_overrides(base_config, opts)
    project = state.project(config["project"])
    project_revision = int(project["revision"])
    pinned_workspace = (
        agent_runs.readonly_tools_workspace(project) if config["mode"] == "readonly-tools" else None
    )
    root_id, root_version, preset_id = _resolve_workflow(state, config["workflow"], config["workflow_version"])
    root_doc = workflow_definitions.get(state, root_id, root_version, material=True)
    definition = root_doc["definition"]
    grant = {"schema_version": 1, "permissions": definition["permissions"], "limits": definition["limits"]}
    previewed = workflow_definitions.preview(state.root, root_id, root_version, grant)
    preview_leaves = _scheduler.extract_leaves(previewed)
    routes = _dispatch.preflight_readonly_leaves(project, previewed, preview_leaves, config)
    base_resolved_checkpoints = _checkpoints.resolve_checkpoint_map(config["checkpoints"], preview_leaves)
    effective_checkpoints = _apply_runtime_checkpoint_overrides(base_resolved_checkpoints, config, preview_leaves, opts)
    initial_context = _store.snapshot_initial_context(config, project, evidence_files=opts.evidence_files)
    workspace_requested = any(
        path == "workspace" or path.startswith("workspace/")
        for leaf in preview_leaves if leaf["readonly_safe"]
        for path in leaf["permissions"]["read"]
    )
    admission = _store.admission_report(
        config, initial_context, routes, workspace_requested=workspace_requested,
        route_diagnostics=_dispatch.route_admission_diagnostics(config, routes),
    )

    run_id = uuid.uuid4().hex[:16]
    run_dir = _store.run_dir(state, run_id, create=True)
    state_persisted = False
    try:
        with _store.state_lock(run_dir):
            manifest = workflow_definitions.prepare_manifest(state.root, root_id, root_version, grant, run_dir / "manifest")
            checked = workflow_definitions.inspect_manifest(run_dir / "manifest", material=True)
            if (checked["manifest"]["preview_sha256"] != previewed["preview_sha256"]
                    or checked["digest"] != manifest["digest"]):
                raise ValueError("Frozen Autopilot manifest differs from the admitted preview")
            workflow_meta = {"id": root_id, "version": root_version, "preset": preset_id}
            run = _build_initial_run_doc(
                run_id,
                config,
                profile_name,
                {
                    "project_revision": project_revision,
                    "workspace": pinned_workspace,
                    "workflow": workflow_meta,
                    "manifest_digest": checked["digest"],
                    "preview_sha256": checked["manifest"]["preview_sha256"],
                    "checkpoints": effective_checkpoints,
                    "leaves": preview_leaves,
                    "initial_context": initial_context,
                    "admission": admission,
                },
            )
            _dispatch.check_initial_prompt_capacity(run, checked["composition"])
            _dispatch.verify_run_binding(state, run)
            _events.append_event(
                run_dir,
                "run_started",
                {
                    "project": config["project"],
                    "workflow": workflow_meta,
                    "manifest_digest": manifest["digest"],
                    "mode": config["mode"],
                    "max_concurrency": config["budget"]["max_concurrency"],
                    "diagnostics": admission["diagnostics"],
                },
                on_event=opts.on_event,
            )
            _events.append_event(
                run_dir,
                "round_started",
                {
                    "round": 1,
                    "max_rounds": config["budget"]["max_rounds"],
                    "source": "initial",
                },
                on_event=opts.on_event,
            )
            persisted = _store.save_run_state(run_dir, run)
            state_persisted = True
        if not opts.auto_advance:
            return persisted
        ctx = ExecContext(
            state,
            run_dir,
            opts.leaf_runner,
            opts.clock,
            opts.on_event,
            opts.heartbeat_interval_seconds,
        )
        return _drive_run(ctx, run_id)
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
    on_event: EventCallback | None = None,
) -> dict[str, Any]:
    """Continue a runnable Autopilot run until completion, checkpoint, or reconciliation."""
    run_dir, _ = _store.load_run_state(state, run_id)
    ctx = ExecContext(state, run_dir, leaf_runner, clock, on_event)
    return _drive_run(ctx, run_id)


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
    run_dir, _ = _store.load_run_state(state, run_id)
    with _store.state_lock(run_dir):
        _, run = _store.load_run_state(state, run_id)
        if _checkpoints.expire_if_past_deadline(run_dir, run, opts.clock):
            _store.save_run_state(run_dir, run)
            raise ValueError(f"Autopilot run {run_id} expired: {run['stop_reason']}")
        if run["status"] in NON_EDITABLE_STATUSES:
            raise ValueError(f"Cannot modify checkpoints on run {run_id} (status={run['status']})")
        canonical = _checkpoints.resolve_checkpoint_target(target, run["leaves"])
        spec_input: Any = {"mode": mode, **({"when": opts.when} if opts.when is not None else {})}
        spec = profiles.normalize_checkpoint_spec(canonical, spec_input)
        scope = _checkpoints.checkpoint_scope(run, canonical, spec)
        released_pending = _checkpoints.release_pending_checkpoint_if_unblocked(run, canonical, spec)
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
        _events.append_event(run_dir, "checkpoint_updated", change_record)
        return _store.save_run_state(run_dir, run)


def stop_run(
    state: State,
    run_id: str,
    *,
    reason: str | None = None,
    clock: ClockFn | None = None,
) -> dict[str, Any]:
    """Explicitly register human STOP without blocking on an in-flight leaf."""
    run_dir, _ = _store.load_run_state(state, run_id)
    with _store.state_lock(run_dir):
        _, run = _store.load_run_state(state, run_id)
        if _checkpoints.expire_if_past_deadline(run_dir, run, clock):
            _store.save_run_state(run_dir, run)
            raise ValueError(f"Autopilot run {run_id} already expired: {run['stop_reason']}")
        if run["status"] in TERMINAL_STATUSES:
            raise ValueError(f"Autopilot run {run_id} is already terminal (status={run['status']})")
        cleaned = reason.strip() if isinstance(reason, str) and reason.strip() else "stopped by operator"
        stop_record = _store.write_stop_flag(run_dir, run_id, cleaned)
        run["stop_request"] = stop_record
        if run["status"] in ("running", "stopping") and _store.driver_is_active(run_dir):
            if run["status"] != "stopping":
                run["status"] = "stopping"
                run["stop_reason"] = cleaned
                _events.append_event(run_dir, "stop_requested", {"run_id": run_id, "round": run["round"], "reason": cleaned})
            return _store.save_run_state(run_dir, run)
        extra_event = _scheduler.observe_in_flight_for_stop(state, run)
        return _scheduler.finalize_stopped(run_dir, run, cleaned, extra_event=extra_event)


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
    run_dir, _ = _store.load_run_state(state, run_id)
    with _store.state_lock(run_dir):
        _, run = _store.load_run_state(state, run_id)
        if _checkpoints.expire_if_past_deadline(run_dir, run, opts.clock, on_event=opts.on_event):
            _store.save_run_state(run_dir, run)
            raise ValueError(f"Autopilot checkpoint expired for run {run_id}: {run['stop_reason']}")
        pending = run.get("pending_decision")
        if run["status"] not in ("awaiting_decision", "awaiting_acceptance") or pending is None:
            raise ValueError(f"Autopilot run {run_id} has no pending human decision (status={run['status']})")
        if opts.expected_decision_id is not None and pending["decision_id"] != opts.expected_decision_id:
            raise ValueError(
                f"Stale or duplicate decision_id {opts.expected_decision_id!r}; current pending is {pending['decision_id']!r}"
            )
        _checkpoints.apply_decision(run_dir, run, action, opts.note, on_event=opts.on_event)
        persisted = _store.save_run_state(run_dir, run)
    if persisted["status"] == "running" and opts.auto_advance:
        ctx = ExecContext(
            state,
            run_dir,
            opts.leaf_runner,
            opts.clock,
            opts.on_event,
            opts.heartbeat_interval_seconds,
        )
        return _drive_run(ctx, run_id)
    return persisted


def inspect_run(state: State, run_id: str, *, clock: ClockFn | None = None) -> dict[str, Any]:
    """Return full verified state for one Autopilot run, enforcing checkpoint expiry if elapsed."""
    run_dir, run = _store.load_run_state(state, run_id)
    pending = run.get("pending_decision")
    deadline = pending.get("expires_at_epoch") if isinstance(pending, dict) else None
    if isinstance(deadline, int | float) and current_epoch(clock) > float(deadline):
        with _store.state_lock(run_dir):
            _, locked = _store.load_run_state(state, run_id)
            if _checkpoints.expire_if_past_deadline(run_dir, locked, clock):
                return _store.save_run_state(run_dir, locked)
            return locked
    return run


def read_run_events(
    state: State,
    run_id: str,
    after_seq: int = 0,
    limit: int = DEFAULT_EVENT_READ_LIMIT,
) -> dict[str, Any]:
    """Return bounded structured progress events for an Autopilot run."""
    return _events.read_run_events(state, run_id, after_seq=after_seq, limit=limit)


def list_runs(state: State, *, project_id: str | None = None) -> list[dict[str, Any]]:
    """List valid recorded Autopilot runs, newest first, skipping corrupted entries safely."""
    base = _store.runs_dir(state, create=False)
    if not base.exists():
        return []
    rows: list[dict[str, Any]] = []
    for child in sorted(base.iterdir()):
        if RUN_ID_RE.fullmatch(child.name) is None:
            continue
        try:
            if not child.is_dir() or is_link(child) or not (child / "state.json").exists():
                continue
            _, run = _store.load_run_state(state, child.name)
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
