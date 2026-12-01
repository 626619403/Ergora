"""Read-only Campaign task routes for the local control plane."""

from pathlib import Path

from fastapi import FastAPI, HTTPException

import ergora.campaigns.application as campaigns
from ergora.campaigns.records import (
    recipient_task,
    tasks_by_id,
    training_gpu_release_task,
    training_readback_task,
    training_screen_task,
)
from ergora.storage.state import State


def _campaign_task_state(observed: dict, task_id: str) -> dict:
    view = observed.get("tasks", {}).get(task_id, {})
    source = view.get("state_source")
    if source is None:
        source = "workflow" if view and observed["workflow_state_status"] == "observed" else "unavailable"
    return {"task_id": task_id, "state_source": source,
            "status": view.get("status") if source != "unavailable" else None}


def _campaign_task_list(observed: dict) -> dict:
    plan = observed.get("plan")
    if plan is None:
        raise ValueError("Campaign plan has not been recorded")
    fields = ("project", "campaign", "plan_sha256", "workflow_id", "run_id", "current_run_id",
              "remote_status", "workflow_state_status", "task_observation_history_status")
    rows = []
    task_states = observed.get("tasks", {})
    live = (observed["workflow_state_status"] == "observed"
            and observed.get("task_observation_history_status") != "contradictory")
    for task_id, task in tasks_by_id(observed).items():
        row = _campaign_task_state(observed, task_id)
        view = task_states.get(task_id, {})
        row["eligible"] = live and row["state_source"] == "workflow" and view.get("eligible") is True
        row["depends_on"] = task["depends_on"]
        source = task["source"]
        source_kind = source.get("kind", "fixed_check")
        locator = source["locator"] if training_readback_task(task) else source
        row.update(source_kind=source_kind, job_id=locator["job_id"])
        if training_gpu_release_task(task):
            row.update(session_id=locator["session_id"], lease_id=locator["lease_id"])
        row.update({key: view[key] for key in ("attempt_status", "update_id") if key in view})
        rows.append(row)
    assignment = observed.get("assignment")
    projected = None
    if assignment is not None:
        claim = assignment["claim"]
        projected = {key: assignment[key] for key in ("task_id", "waiting_task_id", "slot_status")}
        projected.update(role=assignment["assignee"]["role"], native_run_id=claim["native_run_id"] if claim else None)
    return {**{key: observed[key] for key in fields if key in observed},
            "acceptance": plan["acceptance"], "expires_at": plan["limits"]["expires_at"],
            "tasks": rows, "assignment": projected}


def _timeline_native_receipt(receipt: dict | None) -> dict | None:
    if receipt is None:
        return None
    run = receipt["run"] or {}
    start = receipt["native_start"]
    timing = start.get("payload_timing")
    sample = {}
    if start["status"] == "started" and isinstance(timing, dict) and timing.get("clock") == "linux_boottime":
        elapsed = timing.get("authorization_to_observed_exec_ns")
        if type(elapsed) is int and elapsed >= 0:
            sample["payload_timing"] = {"clock": "linux_boottime", "authorization_to_observed_exec_ns": elapsed}
    return {**{key: receipt[key] for key in ("session_id", "parent_run_id", "intent_id", "run_id", "dispatch")},
            "start_status": start["status"], **sample,
            **{key: run[key] for key in ("status", "result_sha256", "execution_stopped", "returncode",
                                       "campaign_recipient_blocker") if key in run}}


def _timeline_history_timing(history: dict) -> dict:
    timing = history.get("timing")
    if not isinstance(timing, dict) or timing.get("clock") != "temporal_history":
        return {}
    intervals = timing.get("intervals_ns")
    if not isinstance(intervals, dict):
        return {}
    selected = {}
    for name in ("ready_to_scheduled", "scheduled_to_worker_started", "worker_started_to_delivery_terminal"):
        value = intervals.get(name)
        if type(value) is int and value >= 0:
            selected[name] = value
    return {"timing": {"clock": timing["clock"], "intervals_ns": selected}} if selected else {}


def _timeline_recipient(recipient: dict) -> dict:
    history = recipient["history"]
    intent = recipient["intent"]
    projected_history = None
    if history is not None:
        projected_history = {key: history[key] for key in ("status", "scheduled_event_id", "started_event_id",
                                                          "completed_event_id") if key in history}
        projected_history.update(_timeline_history_timing(history))
    return {"status": recipient["status"], "reason": recipient.get("reason"),
            "wake_id": intent["wake_id"] if intent is not None else None,
            "history": projected_history,
            "native_receipt": _timeline_native_receipt(recipient["native_receipt"])}


_ASSIGNMENT_HISTORY_REASONS = frozenset({
    "original_native_intent_occupied", "assignment_already_resumed", "stale_parent", "session_slot_timeout",
    "stopped", "expired", "native_turn_expired", "recipient_authority_revoked", "training_pending_unavailable",
})
_ASSIGNMENT_NATIVE_BLOCKERS = frozenset({"stopped", "expired", "authority_unavailable"})


def _assignment_timeline(assignment: dict) -> dict:
    claim = assignment["claim"]
    history = assignment["history"]
    release = assignment["release"]
    refusal = assignment.get("refusal")
    native = _timeline_native_receipt(assignment["native_receipt"])
    if native is not None:
        blocker = native.get("campaign_recipient_blocker")
        if not isinstance(blocker, str) or blocker not in _ASSIGNMENT_NATIVE_BLOCKERS:
            native.pop("campaign_recipient_blocker", None)
    projected_history = None
    if history is not None:
        projected_history = {key: history[key] for key in ("status", "waiting_accepted_event_id",
                             "waiting_completed_event_id", "training_wait_started_event_id",
                             "scheduled_event_id", "started_event_id") if key in history}
        if "error" in history:
            projected_history["verification_failed"] = True
        # The History owner supplies an outcome only for a verified completed Activity.
        outcome = history.get("outcome")
        if isinstance(outcome, dict) and outcome.get("status") in ("observed", "blocked", "unknown"):
            if "completed_event_id" in history:
                projected_history["completed_event_id"] = history["completed_event_id"]
            reason = outcome.get("reason")
            if outcome["status"] == "blocked" and isinstance(reason, str) and reason in _ASSIGNMENT_HISTORY_REASONS:
                projected_history["reason"] = reason
        elif history["status"] == "unknown":
            terminal_status = history.get("terminal_status")
            terminal_event_id = history.get("completed_event_id")
            if (terminal_status in ("failed", "timed_out", "cancelled")
                    and type(terminal_event_id) is int and terminal_event_id > 0):
                projected_history.update(terminal_status=terminal_status, terminal_event_id=terminal_event_id)
        projected_history.update(_timeline_history_timing(history))
    return {"waiting_task_id": assignment["waiting_task_id"], "task_id": assignment["task_id"],
            "assignee": {key: assignment["assignee"][key] for key in ("role", "generation")},
            "slot_status": assignment["slot_status"],
            "claim": ({"native_run_id": claim["native_run_id"], "wake_id": claim["intent"]["wake_id"],
                       "waiting_receipt_sha256": claim["intent"]["source"]["waiting_receipt_sha256"]}
                      if claim is not None else None),
            "history": projected_history,
            "native_receipt": native,
            "release": ({key: release[key] for key in ("status", "session_id", "run_id", "request_sha256",
                                                        "attempt_sha256") if key in release}
                        if release is not None else None),
            **({"refusal": {key: refusal[key] for key in ("attempt_sha256", "reason")}} if refusal is not None else {}),
            **({"release_observation_failed": True} if "release_error" in assignment else {}),
            **({"release_unobserved": True} if assignment.get("release_unobserved") is True else {})}


def _campaign_task_timeline(observed: dict, task_id: str) -> dict:
    fields = ("project", "campaign", "project_revision", "operator_euid", "plan_sha256",
              "attempt_sha256", "result_saved", "workflow_id", "run_id", "current_run_id",
              "remote_status", "remote_error", "temporal_status", "workflow_state_status",
              "task_observation_history_status", "task_observation_history_error", "task_evidence")
    plan = observed["plan"]
    selected = tasks_by_id(observed)[task_id]
    task_states = observed.get("tasks", {})
    task_state = task_states.get(task_id)
    direct_dependencies = [_campaign_task_state(observed, dependency_id) for dependency_id in selected["depends_on"]]
    external_notice = None
    notice = observed.get("external_notice")
    if notice is not None and (notice["task_id"], notice["run_id"]) == (task_id, observed["run_id"]):
        external_notice = {"status": notice["status"], "due_at": notice["due_at"]}
        if (receipt := notice.get("receipt")) is not None:
            external_notice.update(kind=receipt["kind"], delivery_id=receipt["delivery_id"],
                                   body_sha256=receipt["body_sha256"],
                                   received_at_ms=receipt["received_at_ns"] // 1_000_000)
    training_task = {}
    fixed_recipient = None
    if training_readback_task(selected):
        training_task = {"task_id": task_id, "depends_on": selected["depends_on"],
                         "locator": selected["source"]["locator"]}
        if training_screen_task(selected) or training_gpu_release_task(selected):
            training_task["source_kind"] = selected["source"]["kind"]
        notice = observed.get("screen_owner_notice")
        if (training_screen_task(selected) and notice is not None
                and (notice["task_id"], notice["run_id"]) == (task_id, observed["run_id"])):
            training_task["screen_owner_notice"] = {
                key: notice[key] for key in ("status", "due_at", "reap_record_sha256") if key in notice}
        if task_state is not None:
            task_state = {key: task_state[key] for key in ("status", "eligible", "readback_observation", "state_source")
                          if key in task_state}
        if "recipient" in selected and "recipient" in observed:
            training_task["recipient"] = _timeline_recipient(observed["recipient"])
    else:
        if task_state is not None:
            task_state = {key: value for key, value in task_state.items()
                          if key not in ("recipient", "github_actions_notice")}
        owner_task = recipient_task(observed)
        recipient = observed.get("recipient")
        if owner_task is not None and owner_task["task_id"] == task_id and recipient is not None:
            awaiting_evidence = recipient["status"] == "awaiting_readback" and all(
                recipient[key] is None for key in ("intent", "history", "native_receipt"))
            if not awaiting_evidence:
                fixed_recipient = _timeline_recipient(recipient)
    stop = observed["stop"]
    stop_receipt = stop["receipt"] or {}
    rollover = observed.get("rollover")
    assignment = observed.get("assignment")
    assignment_evidence = (_assignment_timeline(assignment) if assignment is not None
                           and assignment["waiting_task_id"] == task_id else None)
    completion = observed.get("readback_completion")
    if completion is not None and completion.get("task_id") == task_id:
        completion = {name: value for name, value in completion.items() if name != "recipient"}
    else:
        completion = None
    terminal_evidence = {}
    terminal_keys = ("task_id", "status", "run_id", "activity_id", "activity_type", "source_sha256", "source_kind",
                     "waiting_receipt_sha256", "scheduled_event_id", "started_event_id", "terminal_event_id",
                     "original_timeout_event_id", "cancel_requested_event_id")
    for name in ("readback_terminal", "readback_followup_terminal"):
        terminal = observed.get(name)
        if terminal is not None and terminal.get("task_id") == task_id:
            projected = {key: terminal[key] for key in terminal_keys if key in terminal}
            cause = terminal.get("cause")
            if isinstance(cause, dict):
                projected["cause"] = {key: cause[key] for key in ("kind", "type", "non_retryable") if key in cause}
            terminal_evidence[name] = projected
    return {**{name: observed[name] for name in fields if name in observed},
            "acceptance": plan["acceptance"], "expires_at": plan["limits"]["expires_at"],
            "workflow_phase": observed.get("workflow_state", {}).get("phase"),
            "task_state": task_state,
            **({"direct_dependencies": direct_dependencies} if direct_dependencies else {}),
            **({"external_notice": external_notice} if external_notice is not None else {}),
            **({"training_task": training_task} if training_task else {}),
            **({"recipient": fixed_recipient} if fixed_recipient is not None else {}),
            **({"assignment": assignment_evidence} if assignment_evidence is not None else {}),
            **terminal_evidence,
            "stop": {"status": stop["status"], "remote_status": stop["remote_status"],
                     "update_id": stop["update_id"], "local_fence_saved": stop.get("local_fence_saved"),
                     "decision": stop_receipt.get("decision"), "receipt_run_id": stop_receipt.get("run_id")},
            "rollover": {"status": rollover["status"], "update_id": rollover["update_id"]} if rollover else None,
            "task_observation_history": observed.get("task_observation_history", {}).get(task_id, {}),
            "readback_completion": completion}


def register_campaign_routes(application: FastAPI, state_root: Path) -> None:
    @application.get("/api/projects/{project_id}/campaigns/{campaign_id}/goal")
    async def campaign_goal(project_id: str, campaign_id: str, online: bool = False):
        reader = State(state_root, read_only=True)
        observed = await campaigns.status(reader, project_id, campaign_id, online=online)
        goal = observed.get("goal_mode")
        if goal is None:
            raise HTTPException(status_code=404, detail="Campaign has no configured fixed-check goal")
        return {
            "project": observed["project"],
            "campaign": observed["campaign"],
            "project_revision": observed["project_revision"],
            "plan_sha256": observed["plan_sha256"],
            "run_id": observed["run_id"],
            "remote_status": observed["remote_status"],
            "workflow_state_status": observed["workflow_state_status"],
            **({"acceptance_history_status": observed["acceptance_history_status"]}
               if "acceptance_history_status" in observed else {}),
            "goal": {"objective": observed["plan"]["goal"], **goal},
        }

    @application.get("/api/projects/{project_id}/campaigns/{campaign_id}/tasks")
    async def campaign_task_list(project_id: str, campaign_id: str):
        reader = State(state_root, read_only=True)
        observed = await campaigns.status(reader, project_id, campaign_id, online=True)
        return _campaign_task_list(observed)

    @application.get("/api/projects/{project_id}/campaigns/{campaign_id}/tasks/{task_id}/timeline")
    async def campaign_task_timeline(project_id: str, campaign_id: str, task_id: str):
        reader = State(state_root, read_only=True)
        observed = await campaigns.status(reader, project_id, campaign_id, online=True, task_id=task_id)
        return _campaign_task_timeline(observed, task_id)
