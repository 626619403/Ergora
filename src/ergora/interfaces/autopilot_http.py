"""HTTP routes for Autopilot profiles, DAG runs, checkpoint decisions, and Supervisor chat."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field

from ergora.autopilot import engine, profiles, supervisor
from ergora.interfaces.http_models import Payload
from ergora.storage.assets import is_link, parse_json
from ergora.storage.state import State

_MAX_EVENT_TAIL_BYTES = 524_288

_NOT_FOUND_RE = re.compile(
    r"^(?:Unknown Autopilot profile:|Unknown Autopilot run:|Unknown Supervisor session:) "
)
_CONFLICT_RE = re.compile(
    r"^(?:"
    r"Stale or duplicate decision_id\b"
    r"|Autopilot profile already exists: "
    r"|Autopilot checkpoint expired for run [a-f0-9]{12,64}:"
    r"|Autopilot run [a-f0-9]{12,64} ("
    r"has no pending human decision\b"
    r"|is currently advancing in another process$"
    r"|is already terminal\b"
    r"|already expired:"
    r"|expired:"
    r")"
    r"|Cannot modify checkpoints on run [a-f0-9]{12,64}\b"
    r")"
)


class AutopilotPayload(Payload):
    model_config = ConfigDict(extra="forbid", strict=True)


class SaveProfilePayload(AutopilotPayload):
    name: str = Field(min_length=1, max_length=64)
    content: str | None = Field(default=None, max_length=profiles.MAX_CONFIG_BYTES)
    format: Literal["yaml", "yml", "toml", "json"] = "yaml"
    config: dict[str, Any] | None = None
    overwrite: bool = True


class StartRunPayload(AutopilotPayload):
    profile: str | None = Field(default=None, min_length=1, max_length=64)
    config: dict[str, Any] | None = None
    content: str | None = Field(default=None, max_length=profiles.MAX_CONFIG_BYTES)
    format: Literal["yaml", "yml", "toml", "json"] = "yaml"
    goal: str | None = Field(default=None, max_length=16_384)
    human_gates: list[str] = Field(default_factory=list, max_length=128)
    auto_accept: bool | None = None
    wall_seconds: int | None = Field(default=None, ge=10, le=86_400)
    max_rounds: int | None = Field(default=None, ge=1, le=20)
    checkpoint_ttl_seconds: int | None = Field(default=None, ge=1, le=604_800)
    advance: bool = False


class AdvanceRunPayload(AutopilotPayload):
    pass


class DecideRunPayload(AutopilotPayload):
    action: Literal["approve", "revise", "abort"]
    decision_id: str = Field(min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=16_384)
    advance: bool = False


class CheckpointPayload(AutopilotPayload):
    node: str = Field(min_length=1, max_length=256)
    mode: Literal["auto", "human"]
    when: Literal["before", "after", "both"] | None = None


class StopRunPayload(AutopilotPayload):
    reason: str | None = Field(default=None, max_length=2048)


class SupervisorChatPayload(AutopilotPayload):
    message: str = Field(min_length=1, max_length=supervisor.MAX_MESSAGE_CHARS)
    session_id: str | None = Field(default=None, min_length=1, max_length=64)
    profile: str | None = Field(default=None, min_length=1, max_length=64)
    run_id: str | None = Field(default=None, min_length=1, max_length=64)
    project: str | None = Field(default=None, min_length=1, max_length=128)


def _map_value_error(error: ValueError) -> JSONResponse:
    message = str(error)
    if _NOT_FOUND_RE.match(message):
        return JSONResponse({"error": message}, status_code=404)
    if _CONFLICT_RE.match(message):
        return JSONResponse({"error": message}, status_code=409)
    return JSONResponse({"error": message}, status_code=400)


def _run_route(action: Callable[[], Any]) -> Any:
    try:
        return action()
    except ValueError as error:
        return _map_value_error(error)


def _parse_inline_content(content: str, fmt: str) -> dict[str, Any]:
    raw_bytes = content.encode("utf-8")
    if len(raw_bytes) > profiles.MAX_CONFIG_BYTES:
        raise ValueError(f"Autopilot config exceeds {profiles.MAX_CONFIG_BYTES} byte limit")
    return profiles.parse_config_bytes(raw_bytes, f".{fmt}", require_goal=False)


def _resolve_events_path(state: State, run_id: str) -> Path | None:
    try:
        root = profiles.autopilot_root(state, create=False)
        runs_dir = profiles.ensure_safe_dir(root / "runs", create=False, label="Autopilot runs")
        candidate_run_dir = runs_dir / run_id
        if candidate_run_dir.parent != runs_dir:
            return None
        run_dir = profiles.ensure_safe_dir(candidate_run_dir, create=False, label="Autopilot run")
        events_path = run_dir / "events.jsonl"
        if not events_path.exists() or is_link(events_path):
            return None
    except (OSError, ValueError):
        return None
    return events_path


def _read_tail_bytes(path: Path, max_bytes: int) -> tuple[bytes, bool] | None:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        offset = max(0, st.st_size - max_bytes)
        if offset > 0:
            os.lseek(fd, offset, os.SEEK_SET)
        chunks: list[bytes] = []
        remaining = max_bytes
        while remaining > 0:
            chunk = os.read(fd, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks), offset > 0
    except OSError:
        return None
    finally:
        os.close(fd)


def _parse_jsonl_events(raw_bytes: bytes, *, drop_first: bool, limit: int) -> list[dict[str, Any]]:
    lines = raw_bytes.decode("utf-8", errors="replace").split("\n")
    if drop_first and lines:
        lines = lines[1:]
    events: list[dict[str, Any]] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = parse_json(stripped, "Autopilot event", finite=True, bounded=True)
        except (ValueError, RecursionError):
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events[-limit:] if limit > 0 else []


def _read_recent_events(state: State, run_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    """Read up to ``limit`` recent JSONL progress events gracefully, returning [] when absent."""
    events_path = _resolve_events_path(state, run_id)
    if events_path is None:
        return []
    tail = _read_tail_bytes(events_path, _MAX_EVENT_TAIL_BYTES)
    if tail is None:
        return []
    raw_bytes, drop_first = tail
    return _parse_jsonl_events(raw_bytes, drop_first=drop_first, limit=limit)


def _run_payload(state: State, run: dict[str, Any], *, event_limit: int = 100) -> dict[str, Any]:
    return {
        **run,
        "events": _read_recent_events(state, str(run["run_id"]), limit=event_limit),
    }


def _profile_payload(record: dict[str, Any]) -> dict[str, Any]:
    return {
        **record,
        "yaml": profiles.export_profile_yaml(record),
    }


def _save_profile_action(state: State, body: SaveProfilePayload) -> dict[str, Any]:
    if (body.content is None) == (body.config is None):
        raise ValueError("Provide exactly one of 'content' or 'config'")
    safe_name = profiles.validate_profile_name(body.name)
    raw_config = _parse_inline_content(body.content, body.format) if body.content is not None else body.config
    assert raw_config is not None
    saved = profiles.save_profile(state, safe_name, raw_config, overwrite=body.overwrite)
    return _profile_payload(saved)


def _start_run_action(state: State, body: StartRunPayload) -> dict[str, Any]:
    sources = sum(item is not None for item in (body.profile, body.config, body.content))
    if sources != 1:
        raise ValueError("Provide exactly one of 'profile', 'config', or 'content'")
    profile_name: str | None = None
    raw_config: dict[str, Any] | None = None
    if body.profile is not None:
        profile_name = profiles.validate_profile_name(body.profile)
    elif body.content is not None:
        raw_config = _parse_inline_content(body.content, body.format)
    else:
        raw_config = body.config
    options = engine.StartOptions(
        goal=body.goal,
        human_gates=tuple(body.human_gates),
        auto_accept=body.auto_accept,
        wall_seconds=body.wall_seconds,
        max_rounds=body.max_rounds,
        checkpoint_ttl_seconds=body.checkpoint_ttl_seconds,
        auto_advance=body.advance,
    )
    run = engine.start_run(state, profile_name=profile_name, raw_config=raw_config, options=options)
    return _run_payload(state, run)


def _chat_action(state: State, body: SupervisorChatPayload) -> dict[str, Any]:
    if not body.message.strip():
        raise ValueError("Supervisor message must be non-empty")
    session = supervisor.open_session(
        state,
        supervisor.OpenSessionOptions(
            session_id=body.session_id,
            profile_name=body.profile,
            run_id=body.run_id,
            project=body.project,
        ),
    )
    session_id = str(session["session_id"])
    turn = supervisor.handle_message(state, session_id, body.message)
    latest = supervisor.load_session(state, session_id)
    return {
        **turn,
        "project": latest.get("project"),
        "transcript": latest.get("transcript", []),
    }


def _register_profile_routes(router: APIRouter, state: State) -> None:
    @router.get("/api/autopilot/profiles")
    def list_autopilot_profiles():
        return _run_route(lambda: {"schema_version": 1, "profiles": profiles.list_profiles(state)})

    @router.get("/api/autopilot/profiles/{name}")
    def get_autopilot_profile(name: str):
        return _run_route(lambda: _profile_payload(profiles.load_profile(state, name)))

    @router.post("/api/autopilot/profiles")
    def save_autopilot_profile(body: SaveProfilePayload):
        return _run_route(lambda: _save_profile_action(state, body))

    @router.delete("/api/autopilot/profiles/{name}")
    def delete_autopilot_profile(name: str):
        return _run_route(lambda: profiles.delete_profile(state, name))


def _register_run_routes(router: APIRouter, state: State) -> None:
    @router.get("/api/autopilot/runs")
    def list_autopilot_runs(project: str | None = None, status: str | None = None):
        def _action() -> dict[str, Any]:
            runs = engine.list_runs(state, project_id=project)
            if status is not None:
                runs = [item for item in runs if item.get("status") == status]
            return {"schema_version": 1, "runs": runs}

        return _run_route(_action)

    @router.get("/api/autopilot/runs/{run_id}")
    def get_autopilot_run(
        run_id: str,
        event_limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ):
        return _run_route(lambda: _run_payload(state, engine.inspect_run(state, run_id), event_limit=event_limit))

    @router.post("/api/autopilot/runs")
    def create_autopilot_run(body: StartRunPayload):
        return _run_route(lambda: _start_run_action(state, body))

    @router.post("/api/autopilot/runs/{run_id}/advance")
    def advance_autopilot_run(run_id: str, body: AdvanceRunPayload | None = None):
        _ = body
        return _run_route(lambda: _run_payload(state, engine.advance_run(state, run_id)))

    @router.post("/api/autopilot/runs/{run_id}/decide")
    def decide_autopilot_run(run_id: str, body: DecideRunPayload):
        return _run_route(
            lambda: _run_payload(
                state,
                engine.decide_run(
                    state,
                    run_id,
                    body.action,
                    engine.DecisionOptions(
                        note=body.note,
                        expected_decision_id=body.decision_id,
                        auto_advance=body.advance,
                    ),
                ),
            )
        )

    @router.post("/api/autopilot/runs/{run_id}/checkpoint")
    def update_autopilot_checkpoint(run_id: str, body: CheckpointPayload):
        return _run_route(
            lambda: _run_payload(
                state,
                engine.set_checkpoint(
                    state,
                    run_id,
                    body.node,
                    mode=body.mode,
                    options=engine.CheckpointOptions(when=body.when),
                ),
            )
        )

    @router.post("/api/autopilot/runs/{run_id}/stop")
    def stop_autopilot_run(run_id: str, body: StopRunPayload | None = None):
        reason = body.reason if body is not None else None
        return _run_route(lambda: _run_payload(state, engine.stop_run(state, run_id, reason=reason)))


def _register_supervisor_routes(router: APIRouter, state: State) -> None:
    @router.get("/api/autopilot/sessions")
    def list_autopilot_sessions(project: str | None = None):
        def _action() -> dict[str, Any]:
            sessions = supervisor.list_sessions(state)
            if project is not None:
                sessions = [item for item in sessions if item.get("project") == project]
            return {"schema_version": 1, "sessions": sessions}

        return _run_route(_action)

    @router.get("/api/autopilot/sessions/{session_id}")
    def get_autopilot_session(session_id: str):
        return _run_route(lambda: supervisor.load_session(state, session_id))

    @router.post("/api/autopilot/chat")
    def autopilot_supervisor_chat(body: SupervisorChatPayload):
        return _run_route(lambda: _chat_action(state, body))


def build_autopilot_router(state: State) -> APIRouter:
    """Build local control-plane routes for Autopilot profiles, runs, checkpoints, and Supervisor chat."""
    router = APIRouter()
    _register_profile_routes(router, state)
    _register_run_routes(router, state)
    _register_supervisor_routes(router, state)
    return router
