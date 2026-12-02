"""CLI subcommands for config-driven Autopilot runs, saved profiles, and Supervisor chat."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any

from ergora.autopilot import engine, handoff, profiles, supervisor
from ergora.storage.assets import parse_json, read_raw
from ergora.storage.state import State, resolve_home


def _emit_json(payload: Any, code: int = 0) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code


def _build_stream_callback(enabled: bool, stream_format: str) -> engine.EventCallback | None:
    if not enabled:
        return None
    lock = threading.Lock()

    def _emit_progress(entry: dict[str, Any]) -> None:
        line = (
            json.dumps(entry, ensure_ascii=False, sort_keys=True)
            if stream_format == "ndjson"
            else engine.format_event_line(entry)
        )
        with lock:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()

    return _emit_progress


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


def _register_handoff_parser(ops: Any) -> None:
    group = ops.add_parser("handoff", help="Export proposal handoffs and record operator-attested evidence")
    commands = group.add_subparsers(dest="handoff_op", required=True)

    export = commands.add_parser("export", help="Export a non-authorizing handoff from an accepted run")
    export.add_argument("run_id", help="Autopilot run ID")
    export.add_argument("--kind", choices=sorted(handoff.HANDOFF_KINDS), required=True)
    export.add_argument("--output-dir", type=Path, help="Also write a copy as handoff.json in this directory")
    export.add_argument("--notes", default="", help="Operator notes for the handoff")

    listing = commands.add_parser("list", help="List recorded handoffs for one run")
    listing.add_argument("run_id", help="Autopilot run ID")

    inspect = commands.add_parser("inspect", help="Read and validate a recorded handoff")
    inspect.add_argument("run_id", help="Autopilot run ID")
    inspect.add_argument("handoff_id", help="Recorded handoff ID")

    attach = commands.add_parser("attach-evidence", help="Attach evidence files with an explicit operator attestation")
    attach.add_argument("run_id", help="Autopilot run ID")
    attach.add_argument("handoff_id", help="Recorded handoff ID")
    attach.add_argument("--evidence-file", type=Path, action="append", required=True, help="Evidence file (repeatable)")
    attach.add_argument("--correctness", choices=("passed", "failed"), required=True, help="Operator-attested outcome")
    attach.add_argument("--metrics", type=Path, metavar="FILE", help="UTF-8 JSON object of operator-supplied metrics")
    attach.add_argument("--summary", default="", help="Operator summary of the evidence")

    verify = commands.add_parser("verify", help="Verify an evidence packet and its referenced file digests")
    verify.add_argument("packet", type=Path, help="Path to the recorded evidence packet")


def _add_stream_arguments(parser: Any) -> None:
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Stream live structured progress events to stderr while stdout stays clean JSON",
    )
    parser.add_argument(
        "--stream-format",
        choices=("human", "ndjson"),
        default="human",
        help="Format for --stream stderr progress output (default: human)",
    )


def _register_run_parsers(ops: Any) -> None:
    start_cmd = ops.add_parser("start", help="Launch an Autopilot run from a config file or saved profile")
    start_cmd.add_argument("config", nargs="?", type=Path, help="Optional YAML/TOML/JSON config file")
    start_cmd.add_argument("--profile", help="Saved Autopilot profile name")
    start_cmd.add_argument("--goal", help="Override or supply the run objective")
    start_cmd.add_argument(
        "--mode",
        choices=sorted(profiles.VALID_MODES),
        help="Override leaf execution mode (text-only, task-mcp, or readonly-tools)",
    )
    start_cmd.add_argument(
        "--human-gate",
        action="append",
        default=[],
        metavar="NODE",
        help="Insert a manual checkpoint on a DAG node path/suffix (repeatable)",
    )
    start_cmd.add_argument("--auto-accept", action="store_true", help="Auto-complete without pausing at final_accept")
    start_cmd.add_argument("--wall-seconds", type=int, help="Override execution wall_seconds budget")
    start_cmd.add_argument("--inactivity-timeout", type=int, help="Override leaf idle inactivity timeout in seconds")
    start_cmd.add_argument("--max-concurrency", type=int, help="Override max concurrent independent DAG leaves (1-8)")
    start_cmd.add_argument("--max-rounds", type=int, help="Override max proposal/review revision rounds")
    start_cmd.add_argument("--checkpoint-ttl", type=int, help="Optional checkpoint expiration window in seconds")
    start_cmd.add_argument("--no-advance", action="store_true", help="Freeze manifest and stop before advancing leaves")
    _add_stream_arguments(start_cmd)

    status_cmd = ops.add_parser("status", help="Inspect full state and pending decision card for an Autopilot run")
    status_cmd.add_argument("run_id", help="Autopilot run ID")
    status_cmd.add_argument("--events", action="store_true", help="Include recent structured progress events")
    status_cmd.add_argument("--events-limit", type=int, default=50, help="Max recent events when --events is set")

    events_cmd = ops.add_parser("events", help="Read structured progress events for an Autopilot run")
    events_cmd.add_argument("run_id", help="Autopilot run ID")
    events_cmd.add_argument("--after", type=int, default=0, help="Return events with seq strictly greater than SEQ")
    events_cmd.add_argument("--limit", type=int, default=200, help="Maximum number of events to return (1-1000)")
    events_cmd.add_argument("--ndjson", action="store_true", help="Emit one JSON event per line instead of an envelope")

    advance_cmd = ops.add_parser("advance", help="Continue a runnable (--no-advance) Autopilot run")
    advance_cmd.add_argument("run_id", help="Autopilot run ID")
    _add_stream_arguments(advance_cmd)

    runs_cmd = ops.add_parser("runs", help="List recorded Autopilot runs")
    runs_cmd.add_argument("--project", help="Filter runs by project ID")


def register_autopilot_parser(commands: Any) -> None:
    """Register the ``ergora workflow autopilot`` single-command entry point."""
    ap = commands.add_parser(
        "autopilot",
        help="Run config-driven workflows automatically with pluggable checkpoints and Supervisor chat",
    )
    ap.set_defaults(command="autopilot")
    ops = ap.add_subparsers(dest="operation", required=True)

    _register_profile_parser(ops)
    _register_handoff_parser(ops)
    _register_run_parsers(ops)

    decide_cmd = ops.add_parser("decide", help="Approve, revise, or abort a paused Autopilot checkpoint")
    decide_cmd.add_argument("run_id", help="Autopilot run ID")
    decide_cmd.add_argument("action", choices=("approve", "revise", "abort"))
    decide_cmd.add_argument("--note", help="Operator feedback or acceptance note (required for revise)")
    decide_cmd.add_argument("--decision-id", help="Expected pending decision_id to prevent duplicate approvals")
    decide_cmd.add_argument("--no-advance", action="store_true", help="Record decision without auto-resuming")
    _add_stream_arguments(decide_cmd)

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


def _handle_attach_evidence(state: State, args: Any) -> int:
    metrics = None
    if args.metrics is not None:
        raw = read_raw(args.metrics, handoff.MAX_METRICS_BYTES)
        metrics = parse_json(raw.decode("utf-8-sig"), "Evidence metrics", finite=True, bounded=True)
        if not isinstance(metrics, dict):
            raise ValueError("--metrics must contain a JSON object")
    submission = handoff.EvidenceSubmission(
        evidence_files=args.evidence_file,
        correctness_passed=args.correctness == "passed",
        metrics=metrics,
        summary=args.summary,
    )
    return _emit_json(handoff.attach_execution_evidence(state, args.run_id, args.handoff_id, submission))


def _handle_handoff(args: Any) -> int:
    op = args.handoff_op
    if op == "verify":
        result = handoff.verify_evidence_packet(args.packet)
        return _emit_json(result, 0 if result["verified"] else 1)

    state = State(getattr(args, "home", None), existing_only=True)
    if op == "export":
        return _emit_json(
            handoff.export_execution_handoff(
                state, args.run_id, kind=args.kind, output_dir=args.output_dir, notes=args.notes
            )
        )
    if op == "list":
        return _emit_json({"schema_version": 1, "handoffs": handoff.list_handoffs(state, args.run_id)})
    if op == "inspect":
        return _emit_json(handoff.inspect_handoff(state, args.run_id, args.handoff_id))
    if op == "attach-evidence":
        return _handle_attach_evidence(state, args)
    raise ValueError(f"Unsupported autopilot handoff operation: {op!r}")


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
    on_event = _build_stream_callback(bool(getattr(args, "stream", False)), str(getattr(args, "stream_format", "human")))
    options = engine.StartOptions(
        goal=args.goal,
        mode=getattr(args, "mode", None),
        human_gates=tuple(args.human_gate or ()),
        auto_accept=True if args.auto_accept else None,
        wall_seconds=args.wall_seconds,
        inactivity_timeout_seconds=getattr(args, "inactivity_timeout", None),
        max_concurrency=getattr(args, "max_concurrency", None),
        max_rounds=args.max_rounds,
        checkpoint_ttl_seconds=args.checkpoint_ttl,
        auto_advance=not bool(args.no_advance),
        on_event=on_event,
    )
    run = engine.start_run(state, profile_name=args.profile, config_path=args.config, options=options)
    return _emit_json(run)


def _handle_status(state: State, args: Any) -> int:
    run = engine.inspect_run(state, args.run_id)
    if getattr(args, "events", False):
        events_doc = engine.read_run_events(state, args.run_id, after_seq=0, limit=int(args.events_limit))
        return _emit_json({
            **run,
            "events": events_doc["events"],
            "latest_event_seq": events_doc["latest_seq"],
        })
    return _emit_json(run)


def _handle_events(state: State, args: Any) -> int:
    doc = engine.read_run_events(state, args.run_id, after_seq=int(args.after), limit=int(args.limit))
    if getattr(args, "ndjson", False):
        for entry in doc["events"]:
            print(json.dumps(entry, ensure_ascii=False, sort_keys=True))
        return 0
    return _emit_json(doc)


def _handle_advance(state: State, args: Any) -> int:
    on_event = _build_stream_callback(bool(getattr(args, "stream", False)), str(getattr(args, "stream_format", "human")))
    return _emit_json(engine.advance_run(state, args.run_id, on_event=on_event))


def _handle_decide(state: State, args: Any) -> int:
    on_event = _build_stream_callback(bool(getattr(args, "stream", False)), str(getattr(args, "stream_format", "human")))
    run = engine.decide_run(
        state,
        args.run_id,
        args.action,
        engine.DecisionOptions(
            note=args.note,
            expected_decision_id=args.decision_id,
            auto_advance=not bool(args.no_advance),
            on_event=on_event,
        ),
    )
    return _emit_json(run)


def handle_autopilot(args: Any) -> int:
    """Dispatch ``ergora workflow autopilot`` subcommands."""
    if args.operation == "handoff":
        return _handle_handoff(args)
    state = State(resolve_home(getattr(args, "home", None)))
    handlers = {
        "profile": _handle_profile,
        "start": _handle_start,
        "status": _handle_status,
        "events": _handle_events,
        "advance": _handle_advance,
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
