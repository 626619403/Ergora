"""Human checkpoint resolution, expiry, acceptance reports, and decision transitions."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ergora.autopilot import _events, _store, profiles
from ergora.autopilot._types import (
    ClockFn,
    EventCallback,
    ExecContext,
    current_epoch,
    format_epoch,
)
from ergora.storage.assets import canonical_sha256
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


def build_acceptance_report(
    run: dict[str, Any],
    leaves: Sequence[dict[str, Any]],
    *,
    evidence_trust: dict[str, Any] | None = None,
) -> dict[str, Any]:
    leaf_rows: list[dict[str, Any]] = []
    review_verdicts: list[dict[str, Any]] = []
    for leaf in leaves:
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
            verdict = nstate["verdict"] if nstate["status"] == "completed" else None
            review_verdicts.append({
                "node": leaf["short_path"],
                "verdict": verdict,
                "review_requirement": leaf["review_requirement"],
            })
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
        "all_reviews_approved": reviews_approved(review_verdicts),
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


def checkpoint_is_due(pending: Any, clock: ClockFn | None) -> bool:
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
    pending = run.get("pending_decision")
    if not isinstance(pending, dict) or not checkpoint_is_due(pending, clock):
        return False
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


def finish_round_or_loop(ctx: ExecContext, run: dict[str, Any]) -> dict[str, Any]:
    """Persist a new auto-revision round or the final acceptance state."""
    leaves = _store.bind_frozen_review_requirements(ctx.run_dir, run)
    rejected = [
        (leaf, run["node_states"][leaf["path"]])
        for leaf in leaves
        if leaf["role"] == "reviewer"
        and leaf["review_requirement"] == "required"
        and run["node_states"][leaf["path"]]["verdict"] == "request-changes"
    ]
    if rejected and run["round"] < run["config"]["budget"]["max_rounds"]:
        notes = "; ".join(f"{leaf['short_path']}: {nstate.get('summary') or 'request-changes'}" for leaf, nstate in rejected)
        details = begin_next_round(run, source="independent-reviewer", note=notes)
        persisted = _store.save_run_state(ctx.run_dir, run)
        _events.append_event(ctx.run_dir, "round_started", details, on_event=ctx.on_event)
        return persisted
    final_gate = run["checkpoints"].get(profiles.FINAL_ACCEPT_GATE, {"mode": "human", "when": "after"})
    evidence_trust = _store.evaluate_run_evidence_trust(run)
    report = build_acceptance_report(run, leaves, evidence_trust=evidence_trust)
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
    at_max = run["round"] >= run["config"]["budget"]["max_rounds"]
    if evidence_trust is not None and not evidence_trust["measured_adoption_eligible"]:
        reason = (
            f"Measured-adoption review retained evidence_trust_level={evidence_trust['evidence_trust_level']} "
            f"(measured_adoption_eligible=false); {evidence_trust['reason']}"
        )
        return reason, (["abort"] if at_max else ["revise", "abort"])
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
    expires_epoch, expires_iso = checkpoint_expiry(run, ctx.clock)
    decision_id = new_decision_id(run, leaf["path"], phase)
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


def release_pending_checkpoint_if_unblocked(
    run: dict[str, Any], canonical: str, spec: dict[str, str], *, leaves: Sequence[dict[str, Any]],
) -> bool:
    pending = run.get("pending_decision")
    if (
        not isinstance(pending, dict)
        or pending.get("kind") not in ("node_checkpoint", "final_acceptance")
        or pending.get("node") != canonical
        or checkpoint_still_gates_pending(pending, spec)
    ):
        return False
    if pending["kind"] == "node_checkpoint":
        nstate = run["node_states"][canonical]
        if pending["phase"] == "before":
            nstate["before_approved_round"] = run["round"]
        else:
            nstate["after_approved_round"] = int(nstate.get("completed_round") or run["round"])
            sync_cursor(run)
        run["pending_decision"] = None
        run["status"] = "running"
        return True
    evidence_trust = _store.evaluate_run_evidence_trust(run)
    report = build_acceptance_report(run, leaves, evidence_trust=evidence_trust)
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


def apply_final_decision(
    run: dict[str, Any],
    action: str,
    note: str | None,
    *,
    leaves: Sequence[dict[str, Any]],
    carryover_blockers: Sequence[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    if action == "approve":
        evidence_trust = _store.evaluate_run_evidence_trust(run)
        report = build_acceptance_report(run, leaves, evidence_trust=evidence_trust)
        if evidence_trust is not None:
            if not evidence_trust["measured_adoption_eligible"]:
                raise ValueError(
                    f"Cannot approve measured-adoption acceptance (tier={evidence_trust['tier']}, "
                    f"evidence_trust_level={evidence_trust['evidence_trust_level']!r}, "
                    f"measured_adoption_eligible=false, status={evidence_trust['measured_adoption_status']!r}): "
                    f"{evidence_trust['reason']}"
                )
            if not report["all_reviews_approved"]:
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
        carryover_blockers=carryover_blockers,
    )
    return "round_started", details


def apply_node_decision(
    run: dict[str, Any],
    action: str,
    note: str | None,
    *,
    carryover_blockers: Sequence[str] | None = None,
) -> tuple[str, dict[str, Any]] | None:
    pending = run["pending_decision"]
    target_path = pending["node"]
    nstate = run["node_states"][target_path]
    if action == "approve":
        if note is not None:
            run["feedback_notes"].append({"round": run["round"], "source": "operator-checkpoint", "note": note})
        if pending["phase"] == "before":
            nstate["before_approved_round"] = run["round"]
        else:
            nstate["after_approved_round"] = int(nstate.get("completed_round") or run["round"])
            sync_cursor(run)
        run["pending_decision"] = None
        run["status"] = "running"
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
        carried = _select_carryover_blockers(run, carryover_blockers)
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


def apply_decision(
    run: dict[str, Any],
    action: str,
    note: str | None,
    *,
    leaves: Sequence[dict[str, Any]],
    carryover_blockers: Sequence[str] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    if carryover_blockers is not None and action != "revise":
        raise ValueError("carryover_blockers is only supported with action='revise'")
    pending = run["pending_decision"]
    cleaned_note = note.strip() if isinstance(note, str) and note.strip() else None
    history_entry = {
        "decision_id": pending["decision_id"],
        "recorded_at": now(),
        "action": action,
        "node": pending["node"],
        "short_node": pending["short_node"],
        "phase": pending["phase"],
        "round": run["round"],
        "note": cleaned_note,
    }
    recorded = "decision_recorded", history_entry
    if action == "abort":
        run["decision_history"].append(history_entry)
        run["status"] = "aborted"
        run["stop_reason"] = cleaned_note or "aborted by operator"
        run["pending_decision"] = None
        run["finished_at"] = now()
        return [recorded, ("run_aborted", {"reason": run["stop_reason"], "round": run["round"]})]
    if pending["kind"] == "workspace_handoff_required":
        raise ValueError("Leaf requires formal workspace authorization; abort autopilot or execute via ergora run development")
    if pending["kind"] == "final_acceptance":
        event = apply_final_decision(run, action, cleaned_note, leaves=leaves, carryover_blockers=carryover_blockers)
    else:
        event = apply_node_decision(run, action, cleaned_note, carryover_blockers=carryover_blockers)
    run["decision_history"].append(history_entry)
    return [recorded] if event is None else [event, recorded]
