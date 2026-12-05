"""Task acceptance contract, template policies, and shared-queue replay adapter."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime
from typing import Any

from ergora._paths import DATA_ROOT
from ergora.configuration.validation import validate as validate_schema
from ergora.graph import acceptance_contracts as records
from ergora.storage.assets import canonical_sha256

CONTRACT_SCHEMA: dict[str, Any] = json.loads(
    (DATA_ROOT / "schemas/task-acceptance-contract.json").read_text(encoding="utf-8")
)
TASK_CONTRACT_SCHEMA: dict[str, Any] = {"$defs": CONTRACT_SCHEMA["$defs"], "$ref": "#/$defs/task_contract"}
DECISION_COMMAND_SCHEMA: dict[str, Any] = {"$defs": CONTRACT_SCHEMA["$defs"], "$ref": "#/$defs/decision_command"}
EVIDENCE_REF_SCHEMA: dict[str, Any] = {"$defs": CONTRACT_SCHEMA["$defs"], "$ref": "#/$defs/evidence_ref"}

successor_dedup_key = records.successor_dedup_key


def evidence_ref_id(ref: dict[str, Any]) -> str:
    """Validate against the contract schema and delegate identity to the acceptance records owner."""
    validate_schema(ref, EVIDENCE_REF_SCHEMA, "Task acceptance evidence reference")
    return records.evidence_ref_id(ref)


def command_digest(command: dict[str, Any]) -> str:
    """Return the exact content digest of a task acceptance decision command."""
    return canonical_sha256(command)


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def validate_task_contract(contract: dict[str, Any]) -> dict[str, Any]:
    """Validate a frozen TaskContract for managed Campaign, template, or direct-queue use."""
    validate_schema(contract, TASK_CONTRACT_SCHEMA, "Task acceptance contract")
    if contract["template_kind"] == "ci_fix" and "target_head_sha" not in contract:
        raise ValueError("CI fix task contract requires an exact frozen target_head_sha")
    overlap = set(contract["required_work_units"]) & set(contract["optional_work_units"])
    if overlap:
        raise ValueError(f"Work unit cannot be both required and optional: {sorted(overlap)}")
    return contract


def evaluate_launch_fence(contract: dict[str, Any], *, now_utc: str | None = None) -> tuple[bool, str | None]:
    """Check STOP, authority revocation, deadline expiry, and pause before any live launch."""
    if contract["stop_requested"]:
        return False, "stop_requested"
    if contract["authority_revoked"]:
        return False, "authority_revoked"
    deadline = contract["budget"].get("deadline_utc")
    if deadline is not None and now_utc is not None and _parse_utc(now_utc) >= _parse_utc(deadline):
        return False, "deadline_expired"
    if contract["paused"]:
        return False, "business_paused"
    return True, None


def _validate_authority_and_scope(
    contract: dict[str, Any],
    command: dict[str, Any],
    *,
    authenticated_actor: str | None = None,
) -> None:
    decision = command["acceptance_decision"]
    if contract["authority_revoked"]:
        raise ValueError("Task authority is revoked; existing decisions remain read-only")
    if decision["authority_version"] != contract["authority_version"]:
        raise ValueError("Acceptance decision authority_version differs from the active contract")
    if decision["contract_revision"] != contract["contract_revision"]:
        raise ValueError("Acceptance decision contract_revision differs from the active contract")
    if authenticated_actor is not None and decision["decided_by"] != authenticated_actor:
        raise ValueError(
            f"Decision payload decided_by {decision['decided_by']!r} differs from authenticated caller {authenticated_actor!r}"
        )
    effective_actor = authenticated_actor if authenticated_actor is not None else decision["decided_by"]
    if effective_actor not in contract["authorized_deciders"]:
        raise ValueError(f"Unauthorized acceptance decider: {effective_actor}")
    for ref in decision["evidence_refs"]:
        if ref["task_id"] != contract["parent_task_id"]:
            raise ValueError("Evidence reference task_id differs from the frozen parent_task_id")


def _validate_continuation_shape(contract: dict[str, Any], command: dict[str, Any]) -> None:
    decision = command["acceptance_decision"]
    continuation = command["continuation"]
    outcome = decision["parent_outcome"]
    successors = continuation["successor_intents"]
    explicit_wait = continuation["explicit_wait"]
    if outcome == "open_with_successors":
        if not successors or explicit_wait is not None:
            raise ValueError("open_with_successors requires at least one named successor and no explicit_wait")
        _validate_successor_bindings(contract, successors)
        return
    if outcome == "open_waiting":
        if explicit_wait is None or successors:
            raise ValueError("open_waiting requires an explicit_wait with owner and unblock_condition and no successors")
        return
    if successors or explicit_wait is not None:
        raise ValueError(f"Terminal parent outcome {outcome!r} cannot emit pending successors or explicit_wait")


def _validate_successor_bindings(contract: dict[str, Any], successors: list[dict[str, Any]]) -> None:
    declared = set(contract["declared_obligations"])
    seen_keys: set[str] = set()
    for intent in successors:
        key = intent["successor_key"]
        if key["project"] != contract["project"]:
            raise ValueError("Successor key project differs from the frozen contract")
        if key["parent_task_id"] != contract["parent_task_id"]:
            raise ValueError("Successor key parent_task_id differs from the frozen contract")
        if key["contract_revision"] != contract["contract_revision"]:
            raise ValueError("Successor key contract_revision differs from the frozen contract")
        if declared and key["obligation_id"] not in declared:
            raise ValueError(f"Undeclared successor obligation: {key['obligation_id']}")
        dedup_id = successor_dedup_key(key)
        if dedup_id in seen_keys:
            raise ValueError(f"Duplicate successor_key inside a single decision command: {key['obligation_id']}")
        seen_keys.add(dedup_id)


def _validate_disposition_invariants(contract: dict[str, Any], command: dict[str, Any]) -> None:
    execution = command["execution_status"]
    decision = command["acceptance_decision"]
    disposition = decision["work_unit_disposition"]
    outcome = decision["parent_outcome"]
    if disposition == "rejected_variant_closed" and not contract["allow_negative_work_unit_closure"]:
        raise ValueError("Contract does not permit negative Work Unit closure")
    if outcome == "closed_legitimately" and not contract["allow_legitimate_negative_closure"]:
        raise ValueError("Contract does not permit legitimate negative parent closure")
    if outcome == "accepted":
        if disposition in records.ACCEPTANCE_NON_ACCEPTING_DISPOSITIONS:
            raise ValueError(f"Work unit disposition {disposition!r} cannot mark parent task accepted")
        if execution["terminal_state"] != "succeeded":
            raise ValueError("Parent task acceptance requires a succeeded terminal execution state")


def _validate_ci_rules(contract: dict[str, Any], command: dict[str, Any]) -> None:
    target_sha = contract["target_head_sha"]
    decision = command["acceptance_decision"]
    ci_refs = [ref for ref in decision["evidence_refs"] if ref["producer_role"] == "ci_provider"]
    for ref in ci_refs:
        if "head_sha" not in ref:
            raise ValueError("CI provider evidence requires an explicit head_sha")
        if ref["head_sha"] != target_sha:
            raise ValueError(
                f"CI evidence head_sha {ref['head_sha']} differs from the frozen target_head_sha {target_sha}"
            )
    if decision["parent_outcome"] == "accepted" and not ci_refs:
        raise ValueError("CI fix acceptance requires a verified ci_provider receipt bound to target_head_sha")


def _matches_human_approval(ref: dict[str, Any], required: dict[str, Any]) -> bool:
    return (
        ref["producer_role"] == "human_approver"
        and ref["producer"] == required["approver"]
        and ref.get("plan_sha256") == required["plan_sha256"]
        and ref.get("candidate_sha") == required["candidate_sha"]
        and bool(ref.get("decision_id"))
    )


def _validate_formal_delivery_rules(
    contract: dict[str, Any],
    command: dict[str, Any],
    accumulated_refs: list[dict[str, Any]],
) -> None:
    decision = command["acceptance_decision"]
    claims_human_approval = decision["scope"] == "human_plan_approval"
    for ref in decision["evidence_refs"]:
        if (claims_human_approval or ref["scope"] == "human_plan_approval") and ref["producer_role"] != "human_approver":
            raise ValueError(
                f"Role {ref['producer_role']!r} cannot forge human_plan_approval; authorized human_approver required"
            )
    required = contract.get("required_human_approval")
    if required is None:
        return
    if decision["parent_outcome"] == "accepted":
        if not any(_matches_human_approval(ref, required) for ref in accumulated_refs):
            raise ValueError(
                "Formal delivery acceptance requires authorized human approval bound to exact plan_sha256 "
                "and candidate_sha with a decision_id"
            )
        return
    wait = command["continuation"]["explicit_wait"]
    if wait is not None and "required_human_approval" in wait:
        wait_req = wait["required_human_approval"]
        if (
            wait_req["approver"] != required["approver"]
            or wait_req["plan_sha256"] != required["plan_sha256"]
            or wait_req["candidate_sha"] != required["candidate_sha"]
        ):
            raise ValueError("Explicit wait human approval binding differs from the frozen contract")


def _validate_fixed_graph_rules(
    contract: dict[str, Any],
    command: dict[str, Any],
    prior_work_units: dict[str, Any] | None,
) -> None:
    if command["acceptance_decision"]["parent_outcome"] != "accepted":
        return
    execution = command["execution_status"]
    unit_id = execution["work_unit_id"]
    records.require_passed_work_units(
        contract["required_work_units"], prior_work_units, unit_id,
        records.has_work_unit_evidence(
            command["acceptance_decision"]["evidence_refs"], unit_id, attempt_id=execution["attempt_id"]),
    )


def validate_decision_command(
    contract: dict[str, Any],
    command: dict[str, Any],
    *,
    prior_evidence_refs: list[dict[str, Any]] | None = None,
    prior_work_units: dict[str, Any] | None = None,
    authenticated_actor: str | None = None,
) -> dict[str, Any]:
    """Validate one Task acceptance decision command against its frozen contract and template rules."""
    validate_task_contract(contract)
    validate_schema(command, DECISION_COMMAND_SCHEMA, "Task acceptance decision command")
    _validate_authority_and_scope(contract, command, authenticated_actor=authenticated_actor)
    _validate_continuation_shape(contract, command)
    _validate_disposition_invariants(contract, command)
    accumulated = [*(prior_evidence_refs or ()), *command["acceptance_decision"]["evidence_refs"]]
    template_kind = contract["template_kind"]
    if template_kind == "ci_fix":
        _validate_ci_rules(contract, command)
    elif template_kind == "formal_delivery":
        _validate_formal_delivery_rules(contract, command, accumulated)
    elif template_kind == "fixed_graph":
        _validate_fixed_graph_rules(contract, command, prior_work_units)
    return command


def initial_projection(contract: dict[str, Any]) -> dict[str, Any]:
    """Create the initial read-only projection for a validated TaskContract."""
    validate_task_contract(contract)
    return {
        "schema_version": 1,
        "project": contract["project"],
        "parent_task_id": contract["parent_task_id"],
        "contract_revision": contract["contract_revision"],
        "authority_version": contract["authority_version"],
        "template_kind": contract["template_kind"],
        "owner": contract["owner"],
        "parent_outcome": "open",
        "decisions_by_command": {},
        "evidence_by_id": {},
        "late_evidence_by_id": {},
        "work_units": {},
        "successors_by_key": {},
        "explicit_wait": None,
        "resource_releases": [],
        "gpu_submissions": 0,
        "independent_sibling_blocked": False,
    }


def _merge_successor(
    successors_by_key: dict[str, dict[str, Any]],
    intent: dict[str, Any],
    ref_ids: list[str],
    launch_fence: tuple[bool, str | None],
) -> None:
    dedup_id = successor_dedup_key(intent["successor_key"])
    launch_ok, block_reason = launch_fence
    claim_state = "pending_claim" if launch_ok else "fenced_no_launch"
    existing = successors_by_key.get(dedup_id)
    if existing is not None:
        records.require_same_successor(existing, intent)
        merged_refs = sorted(set(existing["depends_on_evidence_ref_ids"]) | set(ref_ids))
        existing["depends_on_evidence_ref_ids"] = merged_refs
        existing["launch_permitted"] = launch_ok
        existing["launch_block_reason"] = block_reason
        if not launch_ok and existing["claim_state"] != "claimed":
            existing["claim_state"] = "fenced_no_launch"
        return
    successors_by_key[dedup_id] = {
        "dedup_id": dedup_id,
        "successor_key": deepcopy(intent["successor_key"]),
        "title": intent["title"],
        "owner": intent["owner"],
        "scope": intent["scope"],
        "budget": deepcopy(intent["budget"]),
        "verifiable_endpoint": intent["verifiable_endpoint"],
        "depends_on_evidence_ref_ids": sorted(set(ref_ids)),
        "claim_state": claim_state,
        "launch_permitted": launch_ok,
        "launch_block_reason": block_reason,
    }


def apply_decision(
    contract: dict[str, Any],
    projection: dict[str, Any],
    command: dict[str, Any],
    *,
    now_utc: str | None = None,
    authenticated_actor: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Apply one acceptance decision with idempotency, conflict refusal, and successor dedup."""
    cmd_id = command["command_id"]
    digest = command_digest(command)
    recorded = projection["decisions_by_command"].get(cmd_id)
    if recorded is not None:
        if recorded["command_digest"] == digest:
            return deepcopy(projection), True
        raise ValueError(f"Conflicting decision payload for existing command_id: {cmd_id}")
    if projection["parent_outcome"] in records.ACCEPTANCE_TERMINAL_OUTCOMES:
        raise ValueError(
            f"Terminal parent outcome {projection['parent_outcome']!r} is immutable for contract revision "
            f"{contract['contract_revision']}; another command_id cannot overwrite it"
        )

    prior_refs = list(projection["evidence_by_id"].values())
    validate_decision_command(
        contract,
        command,
        prior_evidence_refs=prior_refs,
        prior_work_units=projection["work_units"],
        authenticated_actor=authenticated_actor,
    )
    updated = deepcopy(projection)
    decision = command["acceptance_decision"]
    execution = command["execution_status"]
    effective_now = now_utc or decision["decided_utc"]
    launch_fence = evaluate_launch_fence(contract, now_utc=effective_now)

    ref_ids: list[str] = []
    for ref in decision["evidence_refs"]:
        ref_id = evidence_ref_id(ref)
        ref_ids.append(ref_id)
        updated["evidence_by_id"][ref_id] = deepcopy(ref)

    updated["decisions_by_command"][cmd_id] = {
        "command_id": cmd_id,
        "command_digest": digest,
        "decided_by": decision["decided_by"],
        "decided_utc": decision["decided_utc"],
        "work_unit_id": execution["work_unit_id"],
        "work_unit_disposition": decision["work_unit_disposition"],
        "parent_outcome": decision["parent_outcome"],
        "evidence_ref_ids": sorted(set(ref_ids)),
    }

    unit_id = execution["work_unit_id"]
    unit_entry = updated["work_units"].setdefault(
        unit_id,
        {"work_unit_id": unit_id, "attempts": [], "latest_disposition": None, "evidence_ref_ids": []},
    )
    unit_entry["attempts"].append(deepcopy(execution))
    unit_entry["latest_disposition"] = decision["work_unit_disposition"]
    unit_entry["accepted_evidence"] = (
        decision["work_unit_disposition"] == "accepted_work_unit"
        and execution["terminal_state"] == "succeeded"
        and records.has_work_unit_evidence(decision["evidence_refs"], unit_id, attempt_id=execution["attempt_id"])
    )
    unit_entry["evidence_ref_ids"] = sorted(set(unit_entry["evidence_ref_ids"]) | set(ref_ids))

    existing_releases = {canonical_sha256(item) for item in updated["resource_releases"]}
    for release in command["resource_release"]:
        rel_digest = canonical_sha256(release)
        if rel_digest not in existing_releases:
            updated["resource_releases"].append(deepcopy(release))
            existing_releases.add(rel_digest)

    for intent in command["continuation"]["successor_intents"]:
        _merge_successor(updated["successors_by_key"], intent, ref_ids, launch_fence)

    outcome = decision["parent_outcome"]
    updated["parent_outcome"] = outcome
    if outcome == "open_waiting":
        wait_copy = deepcopy(command["continuation"]["explicit_wait"])
        wait_copy["bound_evidence_ref_ids"] = sorted(updated["evidence_by_id"].keys())
        updated["explicit_wait"] = wait_copy
        updated["independent_sibling_blocked"] = False
    else:
        updated["explicit_wait"] = None

    return updated, False


def apply_lifecycle_fence(
    contract: dict[str, Any],
    projection: dict[str, Any],
    *,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Preserve committed decisions and claimed facts read-only while fencing launches."""
    validate_task_contract(contract)
    launch_ok, block_reason = evaluate_launch_fence(contract, now_utc=now_utc)
    updated = deepcopy(projection)
    for successor in updated["successors_by_key"].values():
        successor["launch_permitted"] = launch_ok
        successor["launch_block_reason"] = block_reason
        if not launch_ok and successor["claim_state"] != "claimed":
            successor["claim_state"] = "fenced_no_launch"
    return updated


def record_late_evidence(
    contract: dict[str, Any],
    projection: dict[str, Any],
    evidence_ref: dict[str, Any],
    *,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Record factual evidence or read-only provenance after STOP/pause/revocation without launching successors."""
    validate_task_contract(contract)
    ref_id = evidence_ref_id(evidence_ref)
    if evidence_ref["task_id"] != contract["parent_task_id"]:
        raise ValueError("Late evidence task_id differs from the frozen parent_task_id")
    updated = apply_lifecycle_fence(contract, projection, now_utc=now_utc)
    updated["evidence_by_id"][ref_id] = deepcopy(evidence_ref)
    updated["late_evidence_by_id"][ref_id] = deepcopy(evidence_ref)
    return updated


def detect_legacy_closure_gap(
    queue_entry: dict[str, Any],
    *,
    handoff: dict[str, Any] | None = None,
    readback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reproduce the pre-fix shared-queue gap where a leaf marks done without a named parent continuation."""
    reasons: list[str] = []
    state = str(queue_entry.get("state", ""))
    has_structured_continuation = bool(
        queue_entry.get("acceptance_decision")
        or queue_entry.get("successor_intents")
        or queue_entry.get("explicit_wait")
    )
    if state == "done" and not has_structured_continuation:
        if isinstance(handoff, dict):
            dispatch = handoff.get("dispatch")
            if isinstance(dispatch, str) and "pending" in dispatch.lower():
                reasons.append("free_text_dispatch_pending_without_named_decision_successor")
        if isinstance(readback, dict):
            status_text = str(readback.get("status", ""))
            decision_text = str(readback.get("decision", ""))
            if "CLOSED" in status_text and (
                "require" in decision_text.lower()
                or "NO_ATTRIBUTION_OR_EXISTING_OWNER" in status_text
                or ("estimated_step_saving" in readback and readback["estimated_step_saving"] is None)
            ):
                reasons.append("narrow_negative_leaf_closed_without_structured_parent_decision")
    return {
        "task_id": queue_entry.get("task_id"),
        "recorded_work_unit_state": state,
        "structured_continuation_present": has_structured_continuation,
        "gap_detected": bool(reasons),
        "reasons": reasons,
    }
