"""CLI subcommands for config-driven Autopilot runs, saved profiles, and Supervisor chat."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from ergora.autopilot import engine, profiles, supervisor
from ergora.storage.state import State, resolve_home


def _emit_json(payload: Any, code: int = 0) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code


def _register_profile_parser(ops: Any) -> None:
    prof = ops.add_parser("profile", help="Save, list, inspect, or delete reusable Autopilot profiles")
    prof_ops = prof.add_subparsers(dest="profile_op", required=True)

    save_cmd = prof_ops.add_parser("save", help="Validate and save a YAML/TOML/JSON config as a reusable profile")
    save_cmd.add_argument("name", help="Profile name (e.g. train-opt)")
    save_cmd.add_argument("config", type=Path, help="Path to .yaml, .yml, .toml, or .json Autopilot config")
    save_cmd.add_argument("--no-overwrite", action="store_true", help="Fail if the profile already exists")

    prof_ops.add_parser("list", help="List saved Autopilot profiles")

    show_cmd = prof_ops.add_parser("show", help="Show a saved Autopilot profile")
    show_cmd.add_argument("name", help="Profile name")
    show_cmd.add_argument("--yaml", action="store_true", dest="as_yaml", help="Render profile as YAML")

    del_cmd = prof_ops.add_parser("delete", help="Delete a saved Autopilot profile")
    del_cmd.add_argument("name", help="Profile name")


def register_autopilot_parser(commands: Any) -> None:
    """Register the ``ergora workflow autopilot`` single-command entry point."""
    ap = commands.add_parser(
        "autopilot",
        help="Run config-driven workflows automatically with pluggable checkpoints and Supervisor chat",
    )
    ap.set_defaults(command="autopilot")
    ops = ap.add_subparsers(dest="operation", required=True)

    _register_profile_parser(ops)

    start_cmd = ops.add_parser("start", help="Launch an Autopilot run from a config file or saved profile")
    start_cmd.add_argument("config", nargs="?", type=Path, help="Optional YAML/TOML/JSON config file")
    start_cmd.add_argument("--profile", help="Saved Autopilot profile name")
    start_cmd.add_argument("--goal", help="Override or supply the run objective")
    start_cmd.add_argument(
        "--human-gate",
        action="append",
        default=[],
        metavar="NODE",
        help="Insert a manual checkpoint on a DAG node path/suffix (repeatable)",
    )
    start_cmd.add_argument("--auto-accept", action="store_true", help="Auto-complete without pausing at final_accept")
    start_cmd.add_argument("--wall-seconds", type=int, help="Override execution wall_seconds budget")
    start_cmd.add_argument("--max-rounds", type=int, help="Override max proposal/review revision rounds")
    start_cmd.add_argument("--checkpoint-ttl", type=int, help="Optional checkpoint expiration window in seconds")
    start_cmd.add_argument("--no-advance", action="store_true", help="Freeze manifest and stop before advancing leaves")

    status_cmd = ops.add_parser("status", help="Inspect full state and pending decision card for an Autopilot run")
    status_cmd.add_argument("run_id", help="Autopilot run ID")

    advance_cmd = ops.add_parser("advance", help="Continue a runnable (--no-advance) Autopilot run")
    advance_cmd.add_argument("run_id", help="Autopilot run ID")

    runs_cmd = ops.add_parser("runs", help="List recorded Autopilot runs")
    runs_cmd.add_argument("--project", help="Filter runs by project ID")

    decide_cmd = ops.add_parser("decide", help="Approve, revise, or abort a paused Autopilot checkpoint")
    decide_cmd.add_argument("run_id", help="Autopilot run ID")
    decide_cmd.add_argument("action", choices=("approve", "revise", "abort"))
    decide_cmd.add_argument("--note", help="Operator feedback or acceptance note (required for revise)")
    decide_cmd.add_argument("--decision-id", help="Expected pending decision_id to prevent duplicate approvals")
    decide_cmd.add_argument("--no-advance", action="store_true", help="Record decision without auto-resuming")

    stop_cmd = ops.add_parser("stop", help="Stop an active or paused Autopilot run immediately")
    stop_cmd.add_argument("run_id", help="Autopilot run ID")
    stop_cmd.add_argument("--reason", help="Explicit operator stop reason")

    cp_cmd = ops.add_parser("checkpoint", help="Add or remove a human checkpoint on any DAG node of a run")
    cp_cmd.add_argument("run_id", help="Autopilot run ID")
    cp_cmd.add_argument("node", help="DAG node path, unique suffix (e.g. kernel/assess), or final_accept")
    cp_cmd.add_argument("--mode", choices=("human", "auto"), required=True)
    cp_cmd.add_argument("--when", choices=("before", "after", "both"), help="Pause timing relative to node execution")

    chat_cmd = ops.add_parser("chat", help="Converse with the persistent Template Supervisor")
    chat_cmd.add_argument("--session", dest="session_id", help="Resume or name a Supervisor session ID")
    chat_cmd.add_argument("--profile", help="Bind a saved Autopilot profile")
    chat_cmd.add_argument("--config", type=Path, help="Bind a YAML/TOML/JSON config file")
    chat_cmd.add_argument("--run", dest="run_id", help="Attach to an existing Autopilot run ID")
    chat_cmd.add_argument("-m", "--message", help="Send a single non-interactive Supervisor message")
    chat_cmd.add_argument("--json", action="store_true", dest="as_json", help="Emit structured JSON output")


def _handle_profile(state: State, args: Any) -> int:
    op = args.profile_op
    if op == "save":
        cfg = profiles.load_config_file(args.config, require_goal=False)
        saved = profiles.save_profile(state, args.name, cfg, overwrite=not bool(args.no_overwrite))
        return _emit_json(saved)
    if op == "list":
        return _emit_json({"schema_version": 1, "profiles": profiles.list_profiles(state)})
    if op == "show":
        record = profiles.load_profile(state, args.name)
        if args.as_yaml:
            print(profiles.export_profile_yaml(record), end="")
            return 0
        return _emit_json(record)
    if op == "delete":
        return _emit_json(profiles.delete_profile(state, args.name))
    raise ValueError(f"Unsupported autopilot profile operation: {op!r}")


def _handle_chat(state: State, args: Any) -> int:
    session = supervisor.open_session(
        state,
        supervisor.OpenSessionOptions(
            session_id=args.session_id,
            profile_name=args.profile,
            config_path=args.config,
            run_id=args.run_id,
        ),
    )
    session_id = session["session_id"]
    if args.message is not None:
        turn = supervisor.handle_message(state, session_id, args.message)
        if args.as_json:
            return _emit_json(turn)
        print(turn["reply"])
        return 0
    if args.as_json:
        return _emit_json(session)
    print(f"Supervisor session {session_id} ready. Type 'help' for commands or 'exit' to leave.")
    while True:
        if sys.stdin.isatty():
            sys.stdout.write("supervisor> ")
            sys.stdout.flush()
        raw = sys.stdin.readline()
        if raw == "":
            return 0
        line = raw.strip()
        if not line:
            continue
        if line.lower() in ("exit", "quit"):
            return 0
        try:
            turn = supervisor.handle_message(state, session_id, line)
            print(turn["reply"])
        except (ValueError, OSError) as error:
            print(f"Error: {error}")


def _handle_start(state: State, args: Any) -> int:
    if bool(args.config is not None) == bool(args.profile is not None):
        raise ValueError("Provide either a config file path or --profile NAME (not both)")
    options = engine.StartOptions(
        goal=args.goal,
        human_gates=tuple(args.human_gate or ()),
        auto_accept=True if args.auto_accept else None,
        wall_seconds=args.wall_seconds,
        max_rounds=args.max_rounds,
        checkpoint_ttl_seconds=args.checkpoint_ttl,
        auto_advance=not bool(args.no_advance),
    )
    run = engine.start_run(state, profile_name=args.profile, config_path=args.config, options=options)
    return _emit_json(run)


def _handle_decide(state: State, args: Any) -> int:
    run = engine.decide_run(
        state,
        args.run_id,
        args.action,
        engine.DecisionOptions(
            note=args.note,
            expected_decision_id=args.decision_id,
            auto_advance=not bool(args.no_advance),
        ),
    )
    return _emit_json(run)


def handle_autopilot(args: Any) -> int:
    """Dispatch ``ergora workflow autopilot`` subcommands."""
    state = State(resolve_home(getattr(args, "home", None)))
    handlers = {
        "profile": _handle_profile,
        "start": _handle_start,
        "status": lambda st, a: _emit_json(engine.inspect_run(st, a.run_id)),
        "advance": lambda st, a: _emit_json(engine.advance_run(st, a.run_id)),
        "runs": lambda st, a: _emit_json({"schema_version": 1, "runs": engine.list_runs(st, project_id=a.project)}),
        "decide": _handle_decide,
        "stop": lambda st, a: _emit_json(engine.stop_run(st, a.run_id, reason=a.reason)),
        "checkpoint": lambda st, a: _emit_json(
            engine.set_checkpoint(
                st,
                a.run_id,
                a.node,
                mode=a.mode,
                options=engine.CheckpointOptions(when=a.when),
            )
        ),
        "chat": _handle_chat,
    }
    handler = handlers.get(args.operation)
    if handler is None:
        raise ValueError(f"Unsupported autopilot operation: {args.operation!r}")
    return handler(state, args)
