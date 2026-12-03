"""Durable run state persistence, file locks, stop control, and context snapshotting."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ergora.autopilot import profiles
from ergora.autopilot._types import (
    MAX_CONTEXT_FILE_BYTES,
    MAX_RUN_STATE_BYTES,
    MAX_TOTAL_CONTEXT_BYTES,
    RUN_ID_RE,
    SAFE_SLUG_RE,
)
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


def validate_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or RUN_ID_RE.fullmatch(run_id) is None:
        raise ValueError(f"Invalid Autopilot run ID: {run_id!r}")
    return run_id


def runs_dir(state: State, *, create: bool = False) -> Path:
    root = profiles.autopilot_root(state, create=create)
    return profiles.ensure_safe_dir(root / "runs", create=create, label="Autopilot runs")


def run_dir(state: State, run_id: str, *, create: bool = False) -> Path:
    safe_id = validate_run_id(run_id)
    base = runs_dir(state, create=create)
    target = base / safe_id
    if target.parent != base:
        raise ValueError("Invalid Autopilot run path")
    return profiles.ensure_safe_dir(target, create=create, label="Autopilot run")


def state_lock(directory: Path):
    return file_lock(directory / ".state.lock")


def advance_lock(directory: Path):
    return file_lock(directory / ".advance.lock", blocking=False)


def driver_is_active(directory: Path) -> bool:
    try:
        with advance_lock(directory):
            return False
    except BlockingIOError:
        return True


def stop_flag_path(directory: Path) -> Path:
    return directory / "stop.json"


def stop_flag_present(directory: Path) -> bool:
    path = stop_flag_path(directory)
    return path.exists() or path.is_symlink()


def write_stop_flag(directory: Path, run_id: str, reason: str) -> dict[str, Any]:
    record = {"schema_version": 1, "run_id": run_id, "requested_at": now(), "reason": reason}
    path = stop_flag_path(directory)
    if (path.exists() or path.is_symlink()) and is_link(path):
        raise ValueError("Refusing symlink Autopilot stop control file")
    write_atomic_bytes(path, canonical_json_bytes(record) + b"\n", mode=0o600)
    return record


def read_stop_reason(directory: Path, run: dict[str, Any]) -> str | None:
    req = run.get("stop_request")
    if isinstance(req, dict) and isinstance(req.get("reason"), str) and req["reason"].strip():
        return req["reason"].strip()
    path = stop_flag_path(directory)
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


def save_run_state(directory: Path, run: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in run.items() if k != "state_sha256"}
    body["updated_at"] = now()
    digest = canonical_sha256(body)
    persisted = {**body, "state_sha256": digest}
    encoded = canonical_json_bytes(persisted) + b"\n"
    if len(encoded) > MAX_RUN_STATE_BYTES:
        raise ValueError(f"Autopilot run state exceeds {MAX_RUN_STATE_BYTES} byte limit")
    write_atomic_bytes(directory / "state.json", encoded, mode=0o600)
    return persisted


def load_run_state(state: State, run_id: str) -> tuple[Path, dict[str, Any]]:
    safe_id = validate_run_id(run_id)
    directory = run_dir(state, safe_id, create=False)
    state_path = directory / "state.json"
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
    return directory, record


def allocate_input_dir(directory: Path, run: dict[str, Any], leaf: dict[str, Any]) -> Path:
    inputs_root = profiles.ensure_safe_dir(directory / "inputs", create=True, label="Autopilot leaf inputs")
    slug = (SAFE_SLUG_RE.sub("_", leaf["short_path"]).strip("_") or "leaf")[:32]
    leaf_tag = canonical_sha256(leaf["path"])[:8]
    seq = int(run.get("input_seq", 0)) + 1
    while True:
        candidate = inputs_root / f"s{seq:04d}-r{run['round']:02d}-{leaf_tag}-{slug}"
        if not candidate.exists() and not candidate.is_symlink():
            run["input_seq"] = seq
            return candidate
        seq += 1


def read_repo_text(path_text: str, project_repo: Path, label: str) -> tuple[str, str, int]:
    rel = relative_input_path(path_text)
    candidate = project_repo / rel
    check_input_path(candidate, project_repo)
    raw = read_regular_bytes(candidate, max_bytes=MAX_CONTEXT_FILE_BYTES)
    text = raw.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError(f"{label} must be UTF-8 text without NUL bytes: {rel}")
    return rel, text, len(raw)


def _snapshot_evidence_file(path: Path) -> dict[str, Any]:
    selected = path.expanduser()
    name = SAFE_SLUG_RE.sub("_", selected.name).strip("._-")[:128] or "evidence"
    raw = read_regular_bytes(selected, max_bytes=MAX_CONTEXT_FILE_BYTES, reject_symlink_ancestors=True)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"Operator evidence must be UTF-8 text: {name}") from error
    if "\x00" in text:
        raise ValueError(f"Operator evidence cannot contain NUL bytes: {name}")
    return {"name": name, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw), "text": text}


def snapshot_initial_context(
    config: dict[str, Any], project: dict[str, Any], *, evidence_files: tuple[Path, ...] = (),
) -> dict[str, Any]:
    repo = Path(str(project["repo"])).resolve(strict=True)
    inputs = config["inputs"]
    if len(inputs["context_files"]) + len(evidence_files) > profiles.MAX_CONTEXT_FILES:
        raise ValueError(f"Combined context_files and --evidence-file exceed {profiles.MAX_CONTEXT_FILES} files")
    total_bytes = 0
    task_file_snapshot: dict[str, str] | None = None
    if inputs["task_file"]:
        rel, text, size = read_repo_text(inputs["task_file"], repo, "inputs.task_file")
        total_bytes += size
        task_file_snapshot = {"source": rel, "text": text}
    context_snapshots: list[dict[str, str]] = []
    for entry in inputs["context_files"]:
        rel, text, size = read_repo_text(entry, repo, "inputs.context_files")
        total_bytes += size
        if total_bytes > MAX_TOTAL_CONTEXT_BYTES:
            raise ValueError(f"Combined task_file and context_files exceed {MAX_TOTAL_CONTEXT_BYTES} byte limit")
        context_snapshots.append({"source": rel, "text": text})
    context = {
        "goal": config["goal"],
        "task_text": inputs["task_text"],
        "task_file": task_file_snapshot,
        "context_files": context_snapshots,
        "extra": inputs["extra"],
    }
    evidence_snapshots = []
    for path in evidence_files:
        snapshot = _snapshot_evidence_file(path)
        total_bytes += snapshot["size"]
        if total_bytes > MAX_TOTAL_CONTEXT_BYTES:
            raise ValueError(
                f"Combined task_file, context_files and --evidence-file exceed {MAX_TOTAL_CONTEXT_BYTES} byte limit"
            )
        evidence_snapshots.append(snapshot)
    if evidence_snapshots:
        context["evidence_files"] = evidence_snapshots
    return context


def admission_report(
    config: dict[str, Any],
    initial_context: dict[str, Any],
    routes: list[dict[str, Any]],
    *,
    workspace_requested: bool,
    route_diagnostics: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Describe the selected routes and the material already frozen for the run."""
    mode = config["mode"]
    task_snapshot = initial_context["task_file"]
    files = [item["source"] for item in initial_context["context_files"]]
    evidence = initial_context.get("evidence_files", [])
    diagnostics = list(route_diagnostics or [])
    if mode == "text-only" and workspace_requested and task_snapshot is None and not files and not evidence:
        diagnostics.append({
            "code": "workspace_context_unavailable",
            "severity": "info",
            "message": "Text-only uses the frozen prompt. Add inputs.task_file, inputs.context_files or --evidence-file for source evidence.",
        })
    context = {
        "access": {
            "text-only": "frozen-prompt",
            "task-mcp": "frozen-resources",
            "readonly-tools": "live-workspace",
        }[mode],
        "task_text_provided": bool(initial_context["task_text"]),
        "task_file": task_snapshot["source"] if task_snapshot else None,
        "context_files": files,
    }
    if evidence:
        context["evidence_files"] = [{key: item[key] for key in ("name", "sha256", "size")} for item in evidence]
    return {
        "mode": mode,
        "context": context,
        "routes": routes,
        "diagnostics": diagnostics,
    }


def initial_node_states(leaves: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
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
            "timeout_reason": None,
            "elapsed_seconds": None,
            "completed_round": 0,
            "before_approved_round": 0,
            "after_approved_round": 0,
        }
        for leaf in leaves
    }


def reset_node_outcome(nstate: dict[str, Any]) -> None:
    nstate["status"] = "pending"
    nstate["last_run_id"] = None
    nstate["last_input_digest"] = None
    nstate["summary"] = None
    nstate["response_excerpt"] = None
    nstate["verdict"] = None
    nstate["output_sha256"] = None
    nstate["timeout_reason"] = None
    nstate["elapsed_seconds"] = None
    nstate["completed_round"] = 0


def active_in_flight_list(run: dict[str, Any]) -> list[dict[str, Any]]:
    leaves = run.get("in_flight_leaves")
    if isinstance(leaves, list) and leaves:
        return [dict(item) for item in leaves if isinstance(item, dict)]
    single = run.get("in_flight")
    if isinstance(single, dict):
        return [dict(single)]
    return []


def set_in_flight_leaves(run: dict[str, Any], entries: list[dict[str, Any]]) -> None:
    clean = [dict(item) for item in entries]
    run["in_flight_leaves"] = clean
    run["in_flight"] = clean[0] if clean else None
