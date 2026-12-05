"""Offline replay and contract acceptance tests for task acceptance."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from ergora.configuration.validation import StrictValidator
from ergora.definitions.skills import metadata as skill_metadata
from ergora.graph import acceptance_contracts as records
from ergora.graph.task_acceptance import (
    CONTRACT_SCHEMA,
    DECISION_COMMAND_SCHEMA,
    EVIDENCE_REF_SCHEMA,
    TASK_CONTRACT_SCHEMA,
    apply_decision,
    apply_lifecycle_fence,
    detect_legacy_closure_gap,
    evidence_ref_id,
    initial_projection,
    record_late_evidence,
    successor_dedup_key,
    validate_decision_command,
    validate_task_contract,
)

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = ROOT / "tests" / "fixtures" / "task_acceptance_cases"


def _load_case(filename: str) -> dict[str, Any]:
    return json.loads((CASES_DIR / filename).read_text(encoding="utf-8"))


def test_task_acceptance_schema_skill_and_frozen_manifest_integrity():
    for schema in (CONTRACT_SCHEMA, TASK_CONTRACT_SCHEMA, DECISION_COMMAND_SCHEMA, EVIDENCE_REF_SCHEMA):
        StrictValidator.check_schema(schema)

    manifest = json.loads((CASES_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1
    assert manifest["business_gpu_paused"] is True
    assert len(manifest["cases"]) == 6
    for entry in manifest["cases"]:
        raw = (CASES_DIR / entry["file"]).read_bytes()
        assert len(raw) == entry["bytes"]
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
        assert b"/home/" not in raw
        assert b"/mnt/" not in raw
        assert b"/root/" not in raw

    meta = skill_metadata(ROOT / ".agents" / "skills" / "ergora-task-acceptance")
    assert meta["name"] == "ergora-task-acceptance"
    repo_manifest = json.loads((ROOT / ".agents" / "manifest.json").read_text(encoding="utf-8"))
    local_names = {item["name"] for item in repo_manifest["local_skills"]}
    assert "ergora-task-acceptance" in local_names


def test_moe_dual_negative_proof_deduplicates_successor_and_preserves_both_evidences():
    case = _load_case("moe_dual_negative_proof.json")
    two_chunk_gap = detect_legacy_closure_gap(
        case["legacy_queue_entries"]["two_chunk"],
        readback=case["evidence_facts"]["two_chunk"],
    )
    wgrad_gap = detect_legacy_closure_gap(
        case["legacy_queue_entries"]["deferred_wgrad"],
        readback=case["evidence_facts"]["deferred_wgrad"],
    )
    assert two_chunk_gap["gap_detected"] is True
    assert wgrad_gap["gap_detected"] is True

    contract = case["task_contract"]
    proj = initial_projection(contract)
    cmd_two_chunk, cmd_wgrad = case["decisions"]

    # Negative proof of an old variant cannot mark the unresolved parent bottleneck accepted.
    premature = deepcopy(cmd_two_chunk)
    premature["acceptance_decision"]["parent_outcome"] = "accepted"
    premature["continuation"]["successor_intents"] = []
    with pytest.raises(ValueError, match="cannot mark parent task accepted"):
        apply_decision(contract, proj, premature)

    proj_1, replayed_1 = apply_decision(contract, proj, cmd_two_chunk)
    assert replayed_1 is False
    assert proj_1["parent_outcome"] == "open_with_successors"
    assert len(proj_1["successors_by_key"]) == 1
    assert len(proj_1["evidence_by_id"]) == 1

    proj_2, replayed_2 = apply_decision(contract, proj_1, cmd_wgrad)
    assert replayed_2 is False
    assert proj_2["parent_outcome"] == "open_with_successors"
    assert set(proj_2["work_units"]) == set(case["expected"]["closed_work_units"])
    assert len(proj_2["evidence_by_id"]) == 2
    assert len(proj_2["successors_by_key"]) == 1

    expected_dedup = successor_dedup_key(
        {
            "project": contract["project"],
            "parent_task_id": contract["parent_task_id"],
            "contract_revision": contract["contract_revision"],
            "obligation_id": case["expected"]["successor_obligation_id"],
        }
    )
    other_project_dedup = successor_dedup_key(
        {
            "project": "other-project",
            "parent_task_id": contract["parent_task_id"],
            "contract_revision": contract["contract_revision"],
            "obligation_id": case["expected"]["successor_obligation_id"],
        }
    )
    assert expected_dedup != other_project_dedup

    assert successor_dedup_key is records.successor_dedup_key
    first_ref = cmd_two_chunk["acceptance_decision"]["evidence_refs"][0]
    assert evidence_ref_id(first_ref) == records.evidence_ref_id(first_ref)
    managed_ref = {k: v for k, v in first_ref.items() if k not in {"recorded_utc", "source_ref"}}
    records.validate_evidence_ref(managed_ref, parent_task_id=contract["parent_task_id"])
    assert records.evidence_ref_id(managed_ref) == evidence_ref_id(first_ref)

    # Conflicting scope or verifiable_endpoint on the same successor_key under a new command_id is rejected.
    scope_conflict = deepcopy(cmd_wgrad)
    scope_conflict["command_id"] = "cmd:moe-deferred-wgrad-scope-conflict"
    scope_conflict["continuation"]["successor_intents"][0]["scope"] = "different_scope_conflict"
    with pytest.raises(ValueError, match="Conflicting successor owner, scope or endpoint"):
        apply_decision(contract, proj_1, scope_conflict)

    endpoint_conflict = deepcopy(cmd_wgrad)
    endpoint_conflict["command_id"] = "cmd:moe-deferred-wgrad-endpoint-conflict"
    endpoint_conflict["continuation"]["successor_intents"][0]["verifiable_endpoint"] = "receipt://conflicting-endpoint"
    with pytest.raises(ValueError, match="Conflicting successor owner, scope or endpoint"):
        apply_decision(contract, proj_1, endpoint_conflict)

    # Mismatched project inside successor_key is rejected.
    wrong_project_cmd = deepcopy(cmd_wgrad)
    wrong_project_cmd["command_id"] = "cmd:moe-wrong-project-key"
    wrong_project_cmd["continuation"]["successor_intents"][0]["successor_key"]["project"] = "other-project"
    with pytest.raises(ValueError, match="Successor key project differs"):
        apply_decision(contract, proj_1, wrong_project_cmd)

    successor = proj_2["successors_by_key"][expected_dedup]
    assert successor["owner"] == contract["owner"]
    assert len(successor["depends_on_evidence_ref_ids"]) == 2
    assert successor["launch_permitted"] is False
    assert successor["launch_block_reason"] == "business_paused"
    assert proj_2["gpu_submissions"] == 0

    # Idempotent redelivery returns the exact same state without adding a second successor.
    proj_dup, replayed_dup = apply_decision(contract, proj_2, cmd_two_chunk)
    assert replayed_dup is True
    assert proj_dup == proj_2

    # Conflicting payload under the same command_id is rejected and preserves original state.
    conflicting = deepcopy(cmd_two_chunk)
    conflicting["acceptance_decision"]["rationale"] = "Mutated rationale under the same command_id"
    with pytest.raises(ValueError, match="Conflicting decision payload"):
        apply_decision(contract, proj_2, conflicting)
    assert proj_2["decisions_by_command"][cmd_two_chunk["command_id"]]["work_unit_disposition"] == "rejected_variant_closed"


def test_rejected_variant_closes_legitimately_without_multi_gpu_successor():
    case = _load_case("rejected_variant_legitimate_closure.json")
    gap = detect_legacy_closure_gap(
        case["legacy_queue_entries"]["variant_readback"],
        readback=case["evidence_facts"],
    )
    assert gap["gap_detected"] is False

    contract = case["task_contract"]
    proj = initial_projection(contract)
    cmd = case["decisions"][0]
    closed, replayed = apply_decision(contract, proj, cmd)
    assert replayed is False
    assert closed["parent_outcome"] == "closed_legitimately"
    assert closed["successors_by_key"] == {}
    assert closed["explicit_wait"] is None
    assert closed["gpu_submissions"] == 0
    assert len(closed["resource_releases"]) == 1
    assert closed["resource_releases"][0]["resource_kind"] == "gpu"
    assert closed["resource_releases"][0]["verified"] is True

    # Replaying identical receipt never triggers a retry or multi-GPU successor.
    closed_dup, replayed_dup = apply_decision(contract, closed, cmd)
    assert replayed_dup is True
    assert closed_dup["successors_by_key"] == {}
    assert closed_dup == closed

    # A different command_id cannot silently overwrite a committed terminal parent outcome.
    overwrite_cmd = deepcopy(cmd)
    overwrite_cmd["command_id"] = "cmd:fused-kernel-second-command"
    with pytest.raises(ValueError, match="Terminal parent outcome 'closed_legitimately' is immutable"):
        apply_decision(contract, closed, overwrite_cmd)

    # A contract that disallows legitimate negative closure rejects closed_legitimately.
    strict_contract = {**contract, "allow_legitimate_negative_closure": False}
    with pytest.raises(ValueError, match="does not permit legitimate negative parent closure"):
        validate_decision_command(strict_contract, cmd)


def test_segmented_receive_retains_separate_scopes_and_explicit_wait_without_auto_long_run():
    case = _load_case("segmented_receive_scope_mismatch.json")
    contract = case["task_contract"]
    proj = initial_projection(contract)
    cmd = case["decisions"][0]

    # Inconclusive short-window EP8 result cannot mark parent accepted.
    bad_accept = deepcopy(cmd)
    bad_accept["acceptance_decision"]["parent_outcome"] = "accepted"
    bad_accept["continuation"]["explicit_wait"] = None
    with pytest.raises(ValueError, match="cannot mark parent task accepted"):
        apply_decision(contract, proj, bad_accept)

    waiting, replayed = apply_decision(contract, proj, cmd)
    assert replayed is False
    assert waiting["parent_outcome"] == "open_waiting"
    assert waiting["successors_by_key"] == {}
    assert waiting["gpu_submissions"] == 0
    assert waiting["explicit_wait"] is not None
    assert waiting["explicit_wait"]["owner"] == contract["owner"]
    assert len(waiting["explicit_wait"]["bound_evidence_ref_ids"]) == 2
    scopes = {ref["scope"] for ref in waiting["evidence_by_id"].values()}
    assert scopes == set(case["expected"]["preserved_evidence_scopes"])

    # An explicit wait can transition to a named successor under the same contract authority.
    follow_cmd = deepcopy(cmd)
    follow_cmd["command_id"] = "cmd:segmented-ep8-approve-boundary-probe"
    follow_cmd["acceptance_decision"]["parent_outcome"] = "open_with_successors"
    follow_cmd["continuation"] = {
        "successor_intents": [
            {
                "successor_key": {
                    "project": contract["project"],
                    "parent_task_id": contract["parent_task_id"],
                    "contract_revision": contract["contract_revision"],
                    "obligation_id": "segmented-ep8-boundary-attribution",
                },
                "title": "Run bounded EP8 bank-to-first-consumer attribution probe",
                "owner": contract["owner"],
                "scope": "ep8_boundary_attribution_probe",
                "budget": {"max_gpu_submissions": 0, "max_attempts": 1},
                "verifiable_endpoint": "Per-rank bank completion to first consumer and slowest-rank fence delta",
            }
        ],
        "explicit_wait": None,
    }
    promoted, promoted_dup = apply_decision(
        contract,
        waiting,
        follow_cmd,
        authenticated_actor=contract["owner"],
    )
    assert promoted_dup is False
    assert promoted["parent_outcome"] == "open_with_successors"
    assert promoted["explicit_wait"] is None
    assert len(promoted["successors_by_key"]) == 1
    assert next(iter(promoted["successors_by_key"].values()))["launch_permitted"] is False


def test_direct_queue_expert_count_handoff_reproduces_gap_and_projects_claimable_decision():
    case = _load_case("direct_queue_expert_count_handoff.json")
    baseline = case["direct_baseline_alignment"]
    assert baseline["queue_sha256_at_snapshot"] == case["original_artifacts"]["work_queue"]["sha256"]
    assert baseline["result_record_sha256"] == case["legacy_queue_entries"]["expert_count_cpu"]["result_record_sha256"]
    assert baseline["source_dispatch_receipt_sha256"] == case["original_artifacts"]["host_route_handoff"]["sha256"]
    assert baseline["this_replay_can_launch_jobs"] is False

    # Pre-fix shared queue gap reproduction: state=done with free-text pending dispatch and no named decision.
    gap = detect_legacy_closure_gap(
        case["legacy_queue_entries"]["expert_count_cpu"],
        handoff={"dispatch": baseline["dispatch_text"]},
    )
    assert gap["gap_detected"] is True
    assert "free_text_dispatch_pending_without_named_decision_successor" in gap["reasons"]

    # Post-fix replay emits one named claimable decision successor with launch fenced under pause.
    contract = case["task_contract"]
    proj = initial_projection(contract)
    cmd = case["decisions"][0]
    after_handoff, replayed = apply_decision(contract, proj, cmd)
    assert replayed is False
    assert after_handoff["parent_outcome"] == "open_with_successors"
    assert len(after_handoff["successors_by_key"]) == 1
    successor = next(iter(after_handoff["successors_by_key"].values()))
    assert successor["successor_key"]["obligation_id"] == case["expected"]["successor_obligation_id"]
    assert successor["owner"] == contract["owner"]
    assert successor["launch_permitted"] is False
    assert successor["launch_block_reason"] == "business_paused"

    # Historical Popen attaches strictly as read-only provenance and never launches a new run.
    historical_popen_ref = {
        "producer": "observer-readonly",
        "producer_role": "observer",
        "task_id": contract["parent_task_id"],
        "work_unit_id": "wu-expert-count-executor",
        "attempt_id": "wu-expert-count-executor-r1",
        "receipt_sha256": case["original_artifacts"]["historical_popen_readonly"]["sha256"],
        "scope": "historical_popen_readonly_provenance",
        "recorded_utc": baseline["historical_popen_utc"],
    }
    after_popen = record_late_evidence(contract, after_handoff, historical_popen_ref)
    assert len(after_popen["late_evidence_by_id"]) == 1
    assert evidence_ref_id(historical_popen_ref) in after_popen["evidence_by_id"]
    assert len(after_popen["successors_by_key"]) == 1
    assert next(iter(after_popen["successors_by_key"].values()))["launch_permitted"] is False
    assert after_popen["gpu_submissions"] == 0

    # Duplicate read of the same handoff command is idempotent.
    after_dup, replayed_dup = apply_decision(contract, after_popen, cmd)
    assert replayed_dup is True
    assert after_dup == after_popen


def test_ci_fix_rejects_different_sha_green_and_accepts_same_sha_retry():
    case = _load_case("ci_fix_sha_scope.json")
    contract = case["task_contract"]
    proj = initial_projection(contract)

    # Attempt 1 fails with HTTP 503; parent stays open with a same-SHA retry successor.
    proj_1, replayed_1 = apply_decision(contract, proj, case["attempt_1_failed_503"])
    assert replayed_1 is False
    assert proj_1["parent_outcome"] == "open_with_successors"
    assert len(proj_1["successors_by_key"]) == 1
    assert next(iter(proj_1["successors_by_key"].values()))["launch_permitted"] is True

    # Green CI from a different commit SHA is hard-rejected and leaves state unchanged.
    with pytest.raises(ValueError, match="differs from the frozen target_head_sha"):
        apply_decision(contract, proj_1, case["wrong_sha_green_counterexample"])
    assert proj_1["parent_outcome"] == "open_with_successors"

    # Missing head_sha on a ci_provider receipt is also refused.
    missing_sha = deepcopy(case["attempt_2_same_sha_green"])
    del missing_sha["acceptance_decision"]["evidence_refs"][0]["head_sha"]
    with pytest.raises(ValueError, match="requires an explicit head_sha"):
        apply_decision(contract, proj_1, missing_sha)

    # Same-SHA passing retry satisfies parent acceptance while retaining both attempts in history.
    proj_2, replayed_2 = apply_decision(contract, proj_1, case["attempt_2_same_sha_green"])
    assert replayed_2 is False
    assert proj_2["parent_outcome"] == "accepted"
    attempts = proj_2["work_units"]["ci-job-required"]["attempts"]
    assert [item["attempt_id"] for item in attempts] == ["ci-job-1001", "ci-job-1003"]
    assert [item["terminal_state"] for item in attempts] == ["failed", "succeeded"]


def test_formal_delivery_refuses_reviewer_or_author_as_human_approval_and_unblocks_siblings():
    case = _load_case("delivery_human_approval_and_fixed_graph.json")["formal_delivery"]
    contract = case["task_contract"]
    proj = initial_projection(contract)

    # Neither a read-only reviewer verdict nor an author self-report can forge human approval.
    with pytest.raises(ValueError, match="cannot forge human_plan_approval"):
        apply_decision(contract, proj, case["reviewer_cannot_approve_as_human"])
    with pytest.raises(ValueError, match="cannot forge human_plan_approval"):
        apply_decision(contract, proj, case["author_self_report_cannot_approve"])

    # Attempting accepted without human_approver evidence (even with reviewer scope) is refused.
    skip_human = deepcopy(case["valid_wait_for_human_approval"])
    skip_human["command_id"] = "cmd:skip-human-approval"
    skip_human["acceptance_decision"]["parent_outcome"] = "accepted"
    skip_human["continuation"]["explicit_wait"] = None
    with pytest.raises(ValueError, match="requires authorized human approval"):
        apply_decision(contract, proj, skip_human)

    # Valid explicit wait binds exact plan_sha256 and candidate_sha while keeping sibling tasks unblocked.
    waiting, replayed = apply_decision(contract, proj, case["valid_wait_for_human_approval"])
    assert replayed is False
    assert waiting["parent_outcome"] == "open_waiting"
    assert waiting["independent_sibling_blocked"] is False
    req = waiting["explicit_wait"]["required_human_approval"]
    assert req["approver"] == contract["required_human_approval"]["approver"]
    assert req["plan_sha256"] == contract["required_human_approval"]["plan_sha256"]
    assert req["candidate_sha"] == contract["required_human_approval"]["candidate_sha"]

    # Human approval for a stale candidate SHA is refused.
    with pytest.raises(ValueError, match="requires authorized human approval"):
        apply_decision(contract, waiting, case["wrong_candidate_human_approval"])

    # Exact authorized human approval accepts the delivery and clears the explicit wait.
    accepted, replayed_acc = apply_decision(contract, waiting, case["valid_human_approval"])
    assert replayed_acc is False
    assert accepted["parent_outcome"] == "accepted"
    assert accepted["explicit_wait"] is None


def test_fixed_graph_normal_success_completes_without_extra_manual_step():
    case = _load_case("delivery_human_approval_and_fixed_graph.json")["fixed_graph_normal_success"]
    contract = case["task_contract"]
    proj = initial_projection(contract)

    # Missing a required work unit prevents acceptance.
    missing_req = deepcopy(case["decision"])
    missing_req["acceptance_decision"]["evidence_refs"] = [missing_req["acceptance_decision"]["evidence_refs"][1]]
    with pytest.raises(ValueError, match="missing required work unit evidence"):
        apply_decision(contract, proj, missing_req)

    wrong_attempt = deepcopy(case["decision"])
    wrong_attempt["acceptance_decision"]["evidence_refs"][0]["attempt_id"] = "another-attempt"
    with pytest.raises(ValueError, match="missing required work unit evidence"):
        apply_decision(contract, proj, wrong_attempt)

    # All required work units pass -> closes directly with no extra manual step; optional advisory preserved.
    done, replayed = apply_decision(contract, proj, case["decision"])
    assert replayed is False
    assert done["parent_outcome"] == "accepted"
    assert done["successors_by_key"] == {}
    assert done["explicit_wait"] is None
    assert len(done["evidence_by_id"]) == 2


def test_stop_revocation_expiry_and_unauthorized_decider_preserve_decisions_and_block_launches():
    case = _load_case("moe_dual_negative_proof.json")
    active_contract = {**case["task_contract"], "paused": False}
    proj = initial_projection(active_contract)
    cmd = case["decisions"][0]

    # Unauthorized decider, spoofed payload decided_by, and stale authority revisions are refused.
    unauth = deepcopy(cmd)
    unauth["acceptance_decision"]["decided_by"] = "untrusted-agent"
    with pytest.raises(ValueError, match="Unauthorized acceptance decider"):
        apply_decision(active_contract, proj, unauth)

    with pytest.raises(ValueError, match="differs from authenticated caller"):
        apply_decision(active_contract, proj, cmd, authenticated_actor="spoofed-caller")

    stale_auth = deepcopy(cmd)
    stale_auth["acceptance_decision"]["authority_version"] = 99
    with pytest.raises(ValueError, match="authority_version differs"):
        apply_decision(active_contract, proj, stale_auth)

    # Open parent without a named successor or wait violates the core invariant.
    empty_open = deepcopy(cmd)
    empty_open["continuation"]["successor_intents"] = []
    with pytest.raises(ValueError, match="requires at least one named successor"):
        apply_decision(active_contract, proj, empty_open)

    # Commit one valid decision on an active unpaused contract -> successor launch is permitted.
    live_proj, _ = apply_decision(active_contract, proj, cmd, now_utc="2026-11-28T00:00:00+00:00")
    live_succ = next(iter(live_proj["successors_by_key"].values()))
    assert live_succ["launch_permitted"] is True
    assert live_succ["claim_state"] == "pending_claim"

    # STOP preserves committed decision read-only while blocking successor launch.
    stopped_contract = {**active_contract, "stop_requested": True}
    stopped_proj = apply_lifecycle_fence(stopped_contract, live_proj)
    assert stopped_proj["decisions_by_command"] == live_proj["decisions_by_command"]
    stopped_succ = next(iter(stopped_proj["successors_by_key"].values()))
    assert stopped_succ["launch_permitted"] is False
    assert stopped_succ["launch_block_reason"] == "stop_requested"
    assert stopped_succ["claim_state"] == "fenced_no_launch"

    # An already-claimed successor retains claim_state='claimed' read-only under STOP while launch stays blocked.
    claimed_proj = deepcopy(live_proj)
    next(iter(claimed_proj["successors_by_key"].values()))["claim_state"] = "claimed"
    stopped_claimed = apply_lifecycle_fence(stopped_contract, claimed_proj)
    stopped_claimed_succ = next(iter(stopped_claimed["successors_by_key"].values()))
    assert stopped_claimed_succ["claim_state"] == "claimed"
    assert stopped_claimed_succ["launch_permitted"] is False
    assert stopped_claimed_succ["launch_block_reason"] == "stop_requested"

    # Late evidence after STOP remains readable and never unblocks launch.
    late_ref = case["decisions"][1]["acceptance_decision"]["evidence_refs"][0]
    after_late = record_late_evidence(stopped_contract, stopped_proj, late_ref)
    assert evidence_ref_id(late_ref) in after_late["late_evidence_by_id"]
    assert next(iter(after_late["successors_by_key"].values()))["launch_permitted"] is False

    # Deadline expiry blocks successor launch while preserving committed decision.
    expired_proj = apply_lifecycle_fence(active_contract, live_proj, now_utc="2026-12-01T00:00:01+00:00")
    expired_succ = next(iter(expired_proj["successors_by_key"].values()))
    assert expired_succ["launch_permitted"] is False
    assert expired_succ["launch_block_reason"] == "deadline_expired"

    # Authority revocation fences launches and refuses new decisions while keeping committed decisions readable.
    revoked_contract = {**active_contract, "authority_revoked": True}
    revoked_proj = apply_lifecycle_fence(revoked_contract, live_proj)
    assert next(iter(revoked_proj["successors_by_key"].values()))["launch_block_reason"] == "authority_revoked"
    with pytest.raises(ValueError, match="authority is revoked"):
        apply_decision(revoked_contract, revoked_proj, case["decisions"][1])
    assert revoked_proj["decisions_by_command"] == live_proj["decisions_by_command"]

    # Validate CI contract requires target_head_sha.
    with pytest.raises(ValueError, match="requires an exact frozen target_head_sha"):
        validate_task_contract({**active_contract, "template_kind": "ci_fix"})
