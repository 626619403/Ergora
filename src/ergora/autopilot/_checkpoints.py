"""Human checkpoint resolution, expiry, acceptance reports, and decision transitions."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ergora.autopilot import (
    _agent_receipts,
    _events,
    _receipts,
    _store,
    benchmark,
    experiment_cards,
    profiles,
    tool_nodes,
)
from ergora.autopilot._types import (
    ClockFn,
    EventCallback,
    ExecContext,
    current_epoch,
    format_epoch,
)
from ergora.graph.loop import LoopNode
from ergora.storage.assets import canonical_sha256, decode_record, read_raw, write_immutable_record
from ergora.storage.state import now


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


def resolve_checkpoint_map(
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


def gate_for_leaf(run: dict[str, Any], leaf_path: str) -> dict[str, str]:
    specific = run["checkpoints"].get(leaf_path)
    if specific is not None:
        return specific
    return {"mode": run["config"]["default_gate"], "when": "before"}


def needs_before_checkpoint(run: dict[str, Any], leaf: dict[str, Any], nstate: dict[str, Any]) -> bool:
    gate = gate_for_leaf(run, leaf["path"])
    return (
        gate["mode"] == "human"
        and gate["when"] in ("before", "both")
        and int(nstate.get("before_approved_round", 0)) < int(run["round"])
    )


def needs_after_checkpoint(run: dict[str, Any], leaf: dict[str, Any], nstate: dict[str, Any]) -> bool:
    gate = gate_for_leaf(run, leaf["path"])
    completed_round = int(nstate.get("completed_round") or run["round"])
    return (
        gate["mode"] == "human"
        and gate["when"] in ("after", "both")
        and int(nstate.get("after_approved_round", 0)) < completed_round
    )


def sync_cursor(run: dict[str, Any]) -> int:
    """Advance run['cursor'] over the contiguous completed and after-approved prefix."""
    leaves = run["leaves"]
    cursor = max(0, int(run.get("cursor", 0)))
    while cursor < len(leaves):
        leaf = leaves[cursor]
        nstate = run["node_states"][leaf["path"]]
        if nstate["status"] != "completed" or needs_after_checkpoint(run, leaf, nstate):
            break
        cursor += 1
    run["cursor"] = cursor
    return cursor


def _select_carryover_blockers(
    run: dict[str, Any],
    carryover_ids: Sequence[str] | None,
) -> list[dict[str, Any]]:
    current = run.get("advisory_blocker_handoffs")
    items = [item for item in current if isinstance(item, dict)] if isinstance(current, list) else []
    if carryover_ids is None:
        return []
    requested = [str(item).strip() for item in carryover_ids if isinstance(item, str) and item.strip()]
    by_id = {str(item.get("id")): item for item in items if isinstance(item.get("id"), str)}
    unknown = [bid for bid in requested if bid not in by_id]
    if unknown:
        raise ValueError(f"Unknown advisory_blocker_handoffs ID(s) for carryover: {', '.join(unknown)}")
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for bid in requested:
        if bid in seen:
            continue
        seen.add(bid)
        selected.append({**by_id[bid], "authority_effect": "none", "source": "carryover"})
    return selected


def reviews_approved(review_verdicts: Sequence[dict[str, Any]]) -> bool:
    required_reviews = [item for item in review_verdicts if item.get("review_requirement", "required") == "required"]
    return bool(required_reviews) and all(item["verdict"] == "approve" for item in required_reviews)


def _acceptance_leaf_row(ctx: ExecContext, run: dict, leaf: dict) -> dict[str, Any]:
    path = leaf["path"]
    saved = run["node_states"].get(path)
    node = saved if isinstance(saved, dict) else {}
    row = {
        "node": path, "short_node": leaf["short_path"], "role": leaf["role"], "status": "completed",
        "agent_run_id": node.get("last_run_id"), "input_digest": node.get("last_input_digest"),
        "output_sha256": node.get("output_sha256"),
    }
    synthetic = _store.live_runner_outcome(ctx, run, path) if node.get("status") == "completed" else None
    if synthetic is not None:
        return {**row, "summary": synthetic.summary, "verdict": synthetic.verdict}
    try:
        receipt = _receipts.verify_leaf(ctx.state, run, leaf).receipt
    except (ValueError, OSError) as error:
        return {**row, "status": "unverified", "verdict": None, "summary": f"Original receipt verification failed for {path}: {error}"}
    return {**row, "summary": receipt["summary"], "verdict": receipt["verdict"]}


def _receipt_failure(report: dict) -> str | None:
    return next((row["summary"] for row in report["leaf_results"] if row["status"] != "completed"), None)


def build_acceptance_report(
    ctx: ExecContext, run: dict[str, Any], leaves: Sequence[dict], *, evidence_trust: dict[str, Any] | None = None,
) -> dict[str, Any]:
    leaf_rows = [_acceptance_leaf_row(ctx, run, leaf) for leaf in leaves]
    review_verdicts = [
        _receipts.review_row(row, leaf) for row, leaf in zip(leaf_rows, leaves, strict=True) if leaf["role"] == "reviewer"
    ]
    report: dict[str, Any] = {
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
        "all_reviews_approved": all(row["status"] == "completed" for row in leaf_rows) and reviews_approved(review_verdicts),
        "review_verdicts": review_verdicts,
        "leaf_results": leaf_rows,
    }
    if evidence_trust is not None:
        report["review_stage"] = evidence_trust["review_stage"]
        report["evidence_trust_level"] = evidence_trust["evidence_trust_level"]
        report["verified_by_training_readback"] = bool(evidence_trust["verified_by_training_readback"])
        report["measured_adoption_eligible"] = bool(evidence_trust["measured_adoption_eligible"])
        report["measured_adoption_status"] = evidence_trust["measured_adoption_status"]
        report["evidence_trust"] = dict(evidence_trust)
    return report


def checkpoint_expiry(run: dict[str, Any], clock: ClockFn | None) -> tuple[float | None, str | None]:
    ttl = run["config"]["budget"].get("checkpoint_ttl_seconds")
    if ttl is None:
        return None, None
    deadline = current_epoch(clock) + float(ttl)
    return deadline, format_epoch(deadline)


def new_decision_id(run: dict[str, Any], node: str, phase: str) -> str:
    seq = len(run["decision_history"]) + 1
    seed = {"run_id": run["run_id"], "seq": seq, "round": run["round"], "node": node, "phase": phase}
    return canonical_sha256(seed)[:16]


class InvalidCheckpointExpiry(ValueError):
    """A saved expiry exists but cannot be interpreted as a deadline."""


def require_checkpoint_clock(run: dict, clock: ClockFn | None) -> None:
    if "owner_clock" in run and clock is not None:
        raise ValueError("Owner-backed Autopilot decisions require the authoritative clock")


def checkpoint_is_due(run: dict, clock: ClockFn | None) -> bool:
    require_checkpoint_clock(run, clock)
    pending = run.get("pending_decision")
    deadline = pending.get("expires_at_epoch") if isinstance(pending, dict) else None
    if deadline is None:
        return False
    if type(deadline) is not int and (type(deadline) is not float or not math.isfinite(deadline)):
        raise InvalidCheckpointExpiry("Saved Autopilot checkpoint expires_at_epoch must be a finite number or null")
    return current_epoch(clock) > deadline


def expire_if_past_deadline(
    run_dir: Path,
    run: dict[str, Any],
    clock: ClockFn | None,
    *,
    on_event: EventCallback | None = None,
) -> bool:
    if not checkpoint_is_due(run, clock):
        return False
    pending = run["pending_decision"]
    run["status"] = "expired"
    run["stop_reason"] = f"Checkpoint {pending['short_node']} ({pending['phase']}) expired at {pending['expires_at']}"
    run["pending_decision"] = None
    run["finished_at"] = now()
    _events.append_event(
        run_dir,
        "run_expired",
        {"decision_id": pending["decision_id"], "node": pending["node"], "short_node": pending["short_node"]},
        on_event=on_event,
    )
    return True


def begin_next_round(
    run: dict[str, Any],
    *,
    source: str,
    note: str,
    carryover_blockers: Sequence[str] | None = None,
) -> dict[str, Any]:
    carried = _select_carryover_blockers(run, carryover_blockers)
    history_entry: dict[str, Any] = {
        "round": run["round"],
        "partial": False,
        "completed_at": now(),
        "node_states": {k: dict(v) for k, v in run["node_states"].items()},
    }
    if "benchmark_sha256" in run:
        history_entry["benchmark_sha256"] = run.pop("benchmark_sha256")
    if "loop_feedback" in run:
        history_entry["loop_feedback"] = run["loop_feedback"]
    if run.get("advisory_blocker_handoffs"):
        history_entry["advisory_blocker_handoffs"] = [dict(item) for item in run["advisory_blocker_handoffs"]]
    run["round_history"].append(history_entry)
    run["round"] += 1
    run["cursor"] = 0
    run["acceptance_report"] = None
    run["advisory_blocker_handoffs"] = carried
    run["feedback_notes"].append({"round": run["round"], "source": source, "note": note})
    for nstate in run["node_states"].values():
        _store.reset_node_outcome(nstate)
    return _round_started_details(run, source, note)


def _round_started_details(run: dict[str, Any], source: str, note: str) -> dict[str, Any]:
    return {"round": run["round"], "max_rounds": run["config"]["budget"]["max_rounds"], "source": source, "note": note}


def finalize_stopped(
    run_dir: Path,
    run: dict[str, Any],
    reason: str,
    *,
    extra_event: dict[str, Any] | None = None,
    on_event: EventCallback | None = None,
) -> dict[str, Any]:
    run["status"] = "stopped"
    run["stop_reason"] = reason
    run["pending_decision"] = None
    _store.set_in_flight_leaves(run, [])
    run["finished_at"] = now()
    event_data: dict[str, Any] = {"run_id": run["run_id"], "round": run["round"], "reason": reason}
    if extra_event:
        event_data.update(extra_event)
    _events.append_event(run_dir, "run_stopped", event_data, on_event=on_event)
    return _store.save_run_state(run_dir, run)


def _benchmark_verdict(state, run, leaves, previous):
    rule = run["config"]["loop"]
    receipts = {leaf["path"]: _receipts.verify_leaf(state, run, leaf, require_policy=True)
                for leaf in leaves if leaf["path"] in (benchmark.JOB, benchmark.DESIGN, benchmark.REVIEW)}
    if any(original.dispatch_round != run["round"] for original in receipts.values()):
        raise ValueError("Benchmark verdict requires receipts from the current round")
    reviewer = receipts[benchmark.REVIEW]
    required = next(leaf for leaf in leaves if leaf["path"] == benchmark.REVIEW)["review_requirement"] == "required"
    design = _agent_receipts.benchmark_response(receipts[benchmark.DESIGN])
    review = _agent_receipts.benchmark_response(reviewer)
    observed = _agent_receipts.benchmark_response(receipts[benchmark.JOB])
    responses = benchmark.RoundReview(design, review, required and reviewer.receipt["verdict"] == "approve",
                                      receipts[benchmark.DESIGN].task, reviewer.task)
    result = benchmark.verdict(rule, run["round"], previous, observed, responses)
    loop = LoopNode(run["config"]["budget"]["max_rounds"], rule["metric"], rule["comparison"], rule["target"])
    best = result["current_best"]
    if result["reason"] in ("metric_mismatch", "review_rejected"):
        reason = result["reason"]
    elif result["decision_card"]:
        reason = "ceiling_reached"
    elif not best:
        reason = "no_incumbent"
    else:
        reason = None
    result["decision"] = loop.decide(run["round"], stopped=False, repeat=True,
                                     metrics={rule["metric"]: best["value"]} if best else {},
                                     verified_stop_reason=reason)
    if result["decision"] != "continue":
        result["next_candidate"] = None
    detail = result.pop("review_error", None)
    return {**result, "round": run["round"], "run_id": run["run_id"],
            "sources": {path: orig.receipt["result_sha256"] for path, orig in receipts.items()}}, detail


def verify_benchmark_history(state, directory, run):
    """Verify published decisions from original measurements on cold readback."""
    tool_nodes.verify_grant(directory, run)
    if "benchmark" not in run.get("config", {}).get("loop", {}):
        if "decision_card" in run or run.get("loop_stop_reason") == "ceiling_reached":
            raise ValueError("Ceiling decision lacks its original benchmark grant")
        return
    if len(run["round_history"]) != run["round"] - 1:
        raise ValueError("Benchmark history is incomplete")
    if run["status"] in ("completed", "awaiting_acceptance") and "benchmark_sha256" not in run:
        raise ValueError("Benchmark final status lacks a committed verdict")
    previous = _replay_benchmark_rounds(state, directory, run)
    if previous and (canonical_sha256(run.get("current_best")) != canonical_sha256(previous["current_best"])
                     or run.get("decision_card") != previous["decision_card"]
                     or run.get("committed_loop_round", previous["round"]) != previous["round"]
                     or run.get("loop_stop_reason") != previous["decision"]):
        raise ValueError("Benchmark status differs from its committed round")
    return previous["round"] if previous else None


def _replay_benchmark_rounds(state, directory, run):
    previous = None
    for number, snapshot in enumerate([*run["round_history"], run], 1):
        unpublished = snapshot is run and "benchmark_sha256" not in run
        path = directory / "benchmark" / f"round-{number}.json"
        if unpublished and not path.exists():
            break
        if snapshot["round"] != number:
            raise ValueError("Benchmark round order changed")
        saved = decode_record(read_raw(path, 65_536)) if unpublished else benchmark.read_round(directory, run, number)
        expected, _ = _benchmark_verdict(state, {**run, **snapshot}, run["leaves"], previous)
        _schedule_diagnostic(run["config"]["loop"], expected, saved["available_seconds"])
        if canonical_sha256(saved) != canonical_sha256(expected):
            raise ValueError("Benchmark history differs from its original job and decision receipts")
        if snapshot is not run and saved["decision"] != "continue":
            raise ValueError("Benchmark history extends a terminal grant")
        if not unpublished:
            previous = saved
    return previous


def _schedule_diagnostic(rule, verdict, available):
    diag = rule["benchmark"].get("diagnostic")
    verdict["available_seconds"] = available
    verdict["next_diagnostic"] = bool(verdict["stall"] and diag and available >= 180 and verdict["decision"] == "continue")
    if verdict["stall"] and not verdict["next_diagnostic"]:
        verdict["missing_evidence"] = "Diagnostic authorization, time or rounds exhausted"


def _commit_benchmark(ctx, run, leaves):
    number = run["round"]
    rule = run["config"]["loop"]
    previous = benchmark.read_round(ctx.run_dir, run, number - 1) if number > 1 else None
    verdict, detail = _benchmark_verdict(ctx.state, run, leaves, previous)
    path = ctx.run_dir / "benchmark" / f"round-{number}.json"
    available = tool_nodes.remaining_budget(run)
    cap = run["config"]["budget"]["leaf_timeout_seconds"]
    if cap is not None:
        available = min(available, cap)
    if path.exists():
        saved = decode_record(read_raw(path, 65_536))
        available = saved["available_seconds"]
    _schedule_diagnostic(rule, verdict, max(0, int(available)))
    seed = benchmark.read_round(ctx.run_dir, run, 1) if previous else verdict
    write_immutable_record(path, verdict)
    run["benchmark_sha256"] = canonical_sha256(verdict)
    run["loop_stop_reason"] = verdict["decision"]
    run["committed_loop_round"] = number
    run["current_best"] = verdict["current_best"]
    if verdict["decision_card"]:
        run["decision_card"] = verdict["decision_card"]
    run["loop_feedback"] = {
        **{k: verdict[k] for k in ("round", "reason", "receipt", "experiment_cards", "falsified_constraints")},
        **({"missing_evidence": verdict["missing_evidence"]} if "missing_evidence" in verdict else {}),
        **({"review_error": detail} if detail else {}),
        **benchmark.seed_reference(rule, seed),
    }
    return verdict["decision"], "See the committed benchmark round " + run["benchmark_sha256"]


def _round_decision(ctx, run, leaves, report, rejected):
    if "benchmark" in run["config"].get("loop", {}):
        if failure := _receipt_failure(report):
            raise ValueError(failure)
        return _commit_benchmark(ctx, run, leaves)
    if _receipt_failure(report):
        return "unverified", ""
    rule = run["config"].get("loop", {})
    loop = LoopNode(run["config"]["budget"]["max_rounds"], **{k: v for k, v in rule.items() if k != "feedback_node"})
    if not rule:
        return loop.decide(run["round"], stopped=False, repeat=rejected), ""
    leaf = next(item for item in leaves if item["path"] == rule["feedback_node"])
    custom = _store.live_runner_outcome(ctx, run, leaf["path"])
    response = (custom.response_excerpt if custom else
                _agent_receipts.response_text(_receipts.verify_leaf(ctx.state, run, leaf).document))
    feedback, carried = loop.feedback(response, experiment_cards.parse_loop_feedback)
    decision = loop.decide(run["round"], stopped=False, repeat=True, metrics=feedback["metrics"])
    run["loop_feedback"] = {"round": run["round"], **feedback}
    run["loop_stop_reason"] = decision
    run["committed_loop_round"] = run["round"]
    return decision, carried


def finish_round_or_loop(ctx: ExecContext, run: dict[str, Any]) -> dict[str, Any]:
    """Persist a new auto-revision round or the final acceptance state."""
    leaves = _store.bind_frozen_review_requirements(ctx.run_dir, run, complete=True)
    evidence_trust = _store.evaluate_run_evidence_trust(run)
    report = build_acceptance_report(ctx, run, leaves, evidence_trust=evidence_trust)
    rejected = {row["node"] for row in report["review_verdicts"]
                if row["review_requirement"] == "required" and row["verdict"] == "request-changes"}
    stop = _store.read_stop_reason(ctx.run_dir, run)
    if stop is not None:
        return finalize_stopped(ctx.run_dir, run, stop, on_event=ctx.on_event)
    try:
        decision, carried = _round_decision(ctx, run, leaves, report, bool(rejected))
        if decision in ("review_rejected", "metric_mismatch", "no_incumbent"):
            detail = run["loop_feedback"].get("review_error")
            raise ValueError(f"{decision}: {detail}" if detail else decision)
    except (OSError, ValueError, RecursionError) as error:
        run.update(status="failed", stop_reason=f"Invalid loop feedback: {error}", finished_at=now())
        _events.append_event(ctx.run_dir, "run_failed", {"reason": run["stop_reason"]}, on_event=ctx.on_event)
        return _store.save_run_state(ctx.run_dir, run)
    rule = run["config"].get("loop")
    if decision == "continue":
        notes = "; ".join(f"{row['short_node']}: {row['summary']}" for row in report["leaf_results"] if row["short_node"] in rejected)
        details = begin_next_round(run, source="loop-feedback" if rule else "independent-reviewer",
                                   note=carried if rule else notes)
        persisted = _store.save_run_state(ctx.run_dir, run)
        _events.append_event(ctx.run_dir, "round_started", details, on_event=ctx.on_event)
        return persisted
    final_gate = run["checkpoints"].get(profiles.FINAL_ACCEPT_GATE, {"mode": "human", "when": "after"})
    run["acceptance_report"] = report
    adoption_blocked = evidence_trust is not None and not evidence_trust["measured_adoption_eligible"]
    if final_gate["mode"] == "human" or rejected or not report["all_reviews_approved"] or adoption_blocked:
        _pause_final_acceptance(ctx, run, report, rejected=bool(rejected), evidence_trust=evidence_trust)
        return _store.save_run_state(ctx.run_dir, run)
    run["status"] = "completed"
    run["pending_decision"] = None
    run["finished_at"] = now()
    persisted = _store.save_run_state(ctx.run_dir, run)
    _events.append_event(ctx.run_dir, "run_completed", {"round": run["round"], "auto_accepted": True}, on_event=ctx.on_event)
    return persisted


def _final_acceptance_reason_and_options(
    run: dict[str, Any],
    report: dict[str, Any],
    *,
    rejected: bool,
    evidence_trust: dict[str, Any] | None,
) -> tuple[str, list[str]]:
    at_max = "benchmark_sha256" in run or run["round"] >= run["config"]["budget"]["max_rounds"]
    failure = _receipt_failure(report)
    if evidence_trust is not None and not evidence_trust["measured_adoption_eligible"]:
        reason = (
            f"Measured-adoption review retained evidence_trust_level={evidence_trust['evidence_trust_level']} "
            f"(measured_adoption_eligible=false); {evidence_trust['reason']}"
        )
        return (f"{failure}. {reason}" if failure else reason), (["abort"] if at_max else ["revise", "abort"])
    if failure is not None:
        return failure, (["abort"] if at_max else ["revise", "abort"])
    if evidence_trust is not None and not report["all_reviews_approved"]:
        reason = "Measured-adoption acceptance requires independent reviewer approval."
        return reason, (["abort"] if at_max else ["revise", "abort"])
    if rejected:
        reason = "Independent review requested changes and max_rounds was reached; operator decision required."
    elif not report["all_reviews_approved"]:
        reason = "Required reviewer approval is missing. Operator acceptance required."
    else:
        reason = "All workflow nodes completed; ready for final human acceptance."
    options = ["approve", "abort"] if at_max else ["approve", "revise", "abort"]
    return reason, options


def _pause_final_acceptance(
    ctx: ExecContext,
    run: dict[str, Any],
    report: dict[str, Any],
    *,
    rejected: bool,
    evidence_trust: dict[str, Any] | None = None,
) -> None:
    run["status"] = "awaiting_acceptance"
    reason, options = _final_acceptance_reason_and_options(
        run, report, rejected=rejected, evidence_trust=evidence_trust
    )
    expires_epoch, expires_iso = checkpoint_expiry(run, ctx.clock)
    decision_id = new_decision_id(run, profiles.FINAL_ACCEPT_GATE, "after")
    pending: dict[str, Any] = {
        "decision_id": decision_id,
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
    if evidence_trust is not None:
        pending["review_stage"] = evidence_trust["review_stage"]
        pending["evidence_trust_level"] = evidence_trust["evidence_trust_level"]
        pending["measured_adoption_eligible"] = bool(evidence_trust["measured_adoption_eligible"])
        pending["measured_adoption_status"] = evidence_trust["measured_adoption_status"]
    run["pending_decision"] = pending
    _events.append_event(
        ctx.run_dir,
        "checkpoint_waiting",
        {
            "kind": "final_acceptance",
            "node": profiles.FINAL_ACCEPT_GATE,
            "short_node": profiles.FINAL_ACCEPT_GATE,
            "phase": "after",
            "round": run["round"],
            "decision_id": decision_id,
            "all_reviews_approved": report["all_reviews_approved"],
            "options": options,
            "summary": reason,
        },
        on_event=ctx.on_event,
    )


def pause_at_leaf(
    ctx: ExecContext,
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
            "beyond read-only Autopilot execution. Abort this run and obtain authorization through the project's "
            "development workflow before executing that leaf."
        )
        options = ["abort"]
    elif phase == "before":
        summary = f"Human checkpoint before node {leaf['short_path']} (role={leaf['role']}, round {run['round']})."
        options = ["approve", "revise", "abort"]
    else:
        summary = f"Human checkpoint after node {leaf['short_path']}: {nstate.get('summary') or '(completed)'}"
        options = ["approve", "abort"] if run["round"] >= run["config"]["budget"]["max_rounds"] else ["approve", "revise", "abort"]
    expires_epoch, expires_iso = checkpoint_expiry(run, ctx.clock)
    decision_id = new_decision_id(run, leaf["path"], phase)
    if phase == "after" and "benchmark" in run["config"].get("loop", {}):
        options = [v for v in options if v != "revise"]
    run["pending_decision"] = {
        "decision_id": decision_id,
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
    _events.append_event(
        ctx.run_dir,
        "checkpoint_waiting",
        {
            "kind": kind,
            "node": leaf["path"],
            "short_node": leaf["short_path"],
            "phase": phase,
            "round": run["round"],
            "decision_id": decision_id,
            "options": options,
            "summary": summary,
        },
        on_event=ctx.on_event,
    )


def checkpoint_still_gates_pending(pending: dict[str, Any], spec: dict[str, str]) -> bool:
    if spec["mode"] != "human":
        return False
    if pending["kind"] == "final_acceptance":
        return True
    return spec["when"] in (pending["phase"], "both")


def _completed_node_checkpoint_scope(
    run: dict[str, Any],
    canonical: str,
    node_state: dict[str, Any],
    spec: dict[str, str],
) -> str:
    pending = run.get("pending_decision")
    if isinstance(pending, dict) and pending.get("node") == canonical and pending.get("phase") == "after":
        return "current_round"
    completed_round = int(node_state.get("completed_round") or run["round"])
    if int(node_state.get("after_approved_round", 0)) >= completed_round:
        return "next_round"
    if spec["when"] in ("after", "both"):
        cursor = int(run.get("cursor", 0))
        leaf_idx = next((idx for idx, item in enumerate(run["leaves"]) if item["path"] == canonical), -1)
        if leaf_idx >= cursor:
            return "current_round"
    return "next_round"


def checkpoint_scope(run: dict[str, Any], canonical: str, spec: dict[str, str]) -> str:
    if canonical == profiles.FINAL_ACCEPT_GATE:
        return "current_round"
    node_state = run["node_states"][canonical]
    node_status = node_state["status"]
    if node_status == "dispatched":
        return "next_round" if spec["when"] == "before" else "current_round"
    if node_status == "completed":
        return _completed_node_checkpoint_scope(run, canonical, node_state, spec)
    return "current_round"


def _approve_node_checkpoint(ctx: ExecContext, run: dict) -> None:
    pending = run["pending_decision"]
    path = pending["node"]
    node = run["node_states"][path]
    if pending["phase"] == "before":
        node["before_approved_round"] = run["round"]
    else:
        leaf = next((item for item in run["leaves"] if item["path"] == path), None)
        if leaf is None:
            raise ValueError(f"Checkpoint leaf {path} is missing from the admitted run")
        result = _acceptance_leaf_row(ctx, run, leaf)
        if result["status"] != "completed":
            raise ValueError(result["summary"])
        node["after_approved_round"] = int(node.get("completed_round") or run["round"])
        sync_cursor(run)
    run["pending_decision"] = None
    run["status"] = "running"


def release_pending_checkpoint_if_unblocked(
    ctx: ExecContext, run: dict[str, Any], canonical: str, spec: dict[str, str],
) -> bool:
    leaves = _store.bind_frozen_review_requirements(ctx.run_dir, run, complete=canonical == profiles.FINAL_ACCEPT_GATE)
    pending = run.get("pending_decision")
    if (
        not isinstance(pending, dict)
        or pending.get("kind") not in ("node_checkpoint", "final_acceptance")
        or pending.get("node") != canonical
        or checkpoint_still_gates_pending(pending, spec)
    ):
        return False
    if pending["kind"] == "node_checkpoint":
        _approve_node_checkpoint(ctx, run)
        return True
    evidence_trust = _store.evaluate_run_evidence_trust(run)
    report = build_acceptance_report(ctx, run, leaves, evidence_trust=evidence_trust)
    run["acceptance_report"] = report
    adoption_blocked = evidence_trust is not None and not evidence_trust["measured_adoption_eligible"]
    if report["all_reviews_approved"] and not adoption_blocked:
        run["pending_decision"] = None
        run["status"] = "running"
        return True
    rejected = any(
        row["review_requirement"] == "required" and row["verdict"] == "request-changes"
        for row in report["review_verdicts"]
    )
    reason, options = _final_acceptance_reason_and_options(
        run, report, rejected=rejected, evidence_trust=evidence_trust
    )
    pending.update(summary=reason, options=options, all_reviews_approved=report["all_reviews_approved"])
    return False


@dataclass(frozen=True)
class DecisionRequest:
    action: str
    note: str | None
    carryover_blockers: tuple[str, ...]

    @classmethod
    def normalized(cls, action: str, note: str | None, blockers: Sequence[str] | None) -> DecisionRequest:
        if action not in ("approve", "revise", "abort"):
            raise ValueError("Decision action must be 'approve', 'revise', or 'abort'")
        cleaned = (note.strip() or None) if isinstance(note, str) else None
        if cleaned and len(cleaned) > 16_384:
            raise ValueError("Decision note exceeds 16384 characters")
        ids = tuple(sorted({item.strip() for item in blockers or () if isinstance(item, str) and item.strip()}))
        if len(ids) > profiles.MAX_CARRYOVER_BLOCKERS or any(len(item) > 256 for item in ids):
            raise ValueError("Decision carryover blocker IDs exceed their count or length limit")
        return cls(action, cleaned, ids)

    def require_match(self, entry: dict) -> None:
        conflict = f"Conflicting request for committed decision_id {entry['decision_id']!r}"
        if entry["action"] == "revise" and "carryover_blockers" not in entry:
            raise ValueError(f"{conflict}. The original revision has no recorded carryover selection")
        if (self.action, self.note, list(self.carryover_blockers)) != (
            entry["action"], entry.get("note"), entry.get("carryover_blockers", []),
        ):
            raise ValueError(conflict)


def apply_final_decision(ctx: ExecContext, run: dict, request: DecisionRequest, leaves: Sequence[dict]) -> tuple[str, dict]:
    action, note = request.action, request.note
    if action == "approve":
        evidence_trust = _store.evaluate_run_evidence_trust(run)
        report = build_acceptance_report(ctx, run, leaves, evidence_trust=evidence_trust)
        failure = _receipt_failure(report)
        if evidence_trust is not None and not evidence_trust["measured_adoption_eligible"]:
            reason = (
                f"Cannot approve measured-adoption acceptance (tier={evidence_trust['tier']}, "
                f"evidence_trust_level={evidence_trust['evidence_trust_level']!r}, "
                f"measured_adoption_eligible=false, status={evidence_trust['measured_adoption_status']!r}): "
                f"{evidence_trust['reason']}"
            )
            raise ValueError(f"{failure}. {reason}" if failure else reason)
        if failure is not None:
            raise ValueError(failure)
        if evidence_trust is not None and not report["all_reviews_approved"]:
            raise ValueError("Cannot approve measured-adoption acceptance without independent reviewer approval")
        run["acceptance_report"] = report
        run["status"] = "completed"
        run["acceptance_note"] = note
        run["pending_decision"] = None
        run["finished_at"] = now()
        return "run_completed", {"round": run["round"], "auto_accepted": False, "note": note}
    if note is None:
        raise ValueError("Action 'revise' requires a non-empty --note describing what to change")
    if run["round"] >= run["config"]["budget"]["max_rounds"]:
        raise ValueError("Cannot start another revision round: budget.max_rounds reached")
    run["pending_decision"] = None
    run["status"] = "running"
    details = begin_next_round(
        run,
        source="operator-acceptance",
        note=note,
        carryover_blockers=request.carryover_blockers,
    )
    return "round_started", details


def apply_node_decision(ctx: ExecContext, run: dict, request: DecisionRequest) -> tuple[str, dict[str, Any]] | None:
    pending = run["pending_decision"]
    target_path = pending["node"]
    nstate = run["node_states"][target_path]
    note = request.note
    if request.action == "approve":
        _approve_node_checkpoint(ctx, run)
        if note is not None:
            run["feedback_notes"].append({"round": run["round"], "source": "operator-checkpoint", "note": note})
        return None
    if note is None:
        raise ValueError("Action 'revise' requires a non-empty --note describing what to adjust")
    source = f"operator-revise:{pending['short_node']}"
    event = None
    if pending["phase"] == "before":
        run["feedback_notes"].append({"round": run["round"], "source": source, "note": note})
        nstate["before_approved_round"] = run["round"]
    else:
        if run["round"] >= run["config"]["budget"]["max_rounds"]:
            raise ValueError("Cannot re-run node after revision: budget.max_rounds reached")
        carried = _select_carryover_blockers(run, request.carryover_blockers)
        history_entry: dict[str, Any] = {
            "round": run["round"],
            "partial": True,
            "revised_node": pending["short_node"],
            "completed_at": now(),
            "node_states": {k: dict(v) for k, v in run["node_states"].items()},
        }
        if run.get("advisory_blocker_handoffs"):
            history_entry["advisory_blocker_handoffs"] = [dict(item) for item in run["advisory_blocker_handoffs"]]
        run["round_history"].append(history_entry)
        run["round"] += 1
        run["acceptance_report"] = None
        run["advisory_blocker_handoffs"] = carried
        run["feedback_notes"].append({"round": run["round"], "source": source, "note": note})
        _store.reset_node_outcome(nstate)
        nstate["before_approved_round"] = run["round"]
        target_idx = next((idx for idx, item in enumerate(run["leaves"]) if item["path"] == target_path), 0)
        run["cursor"] = min(int(run.get("cursor", 0)), target_idx)
        event = "round_started", _round_started_details(run, source, note)
    run["pending_decision"] = None
    run["status"] = "running"
    return event


def _apply_transition(ctx: ExecContext, run: dict, request: DecisionRequest) -> tuple[str, dict] | None:
    final = run["pending_decision"]["kind"] == "final_acceptance"
    leaves = _store.bind_frozen_review_requirements(ctx.run_dir, run, complete=final and request.action == "approve")
    if request.action == "revise" and "benchmark" in run["config"].get("loop", {}) and (
        final or run["pending_decision"]["phase"] == "after"
    ):
        raise ValueError("A benchmark round requires its committed design and review before another job")
    if request.action == "abort":
        run["status"] = "aborted"
        run["stop_reason"] = request.note or "aborted by operator"
        run["pending_decision"] = None
        run["finished_at"] = now()
        return "run_aborted", {"reason": run["stop_reason"], "round": run["round"]}
    if run["pending_decision"]["kind"] == "workspace_handoff_required":
        raise ValueError("Abort this Autopilot run. The leaf requires formal workspace authorization through the project's development workflow.")
    if final:
        return apply_final_decision(ctx, run, request, leaves)
    return apply_node_decision(ctx, run, request)


def apply_decision(ctx: ExecContext, run: dict, request: DecisionRequest) -> dict[str, Any]:
    if request.carryover_blockers and request.action != "revise":
        raise ValueError("carryover_blockers is only supported with action='revise'")
    pending = run["pending_decision"]
    entry = {
        "decision_id": pending["decision_id"], "recorded_at": now(), "action": request.action,
        "node": pending["node"], "short_node": pending["short_node"], "phase": pending["phase"],
        "round": run["round"], "note": request.note, "carryover_blockers": list(request.carryover_blockers),
    }
    event = _apply_transition(ctx, run, request)
    planned: list[dict[str, Any]] = [{"event": "decision_recorded"}]
    if event is not None:
        name, details = event
        planned.insert(1 if request.action == "abort" else 0, {"event": name, "details": details})
    entry["planned_events"] = planned
    run["decision_history"].append(entry)
    return entry


def publish_decision_events(ctx: ExecContext, entry: dict[str, Any]) -> None:
    for slot, plan in enumerate(entry.get("planned_events", ())):
        if plan["event"] == "decision_recorded":
            details = {key: value for key, value in entry.items() if key not in ("planned_events", "carryover_blockers")}
        else:
            details = plan["details"]
        _events.append_event(ctx.run_dir, plan["event"], details, on_event=ctx.on_event,
                             decision_slot=(entry["decision_id"], slot))
