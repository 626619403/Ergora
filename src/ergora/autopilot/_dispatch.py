"""Leaf prompt compilation, timeout/inactivity enforcement, heartbeats, and result verification."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import ergora.agents.backends as agent_backends
import ergora.agents.runs as agent_runs
import ergora.definitions.workflows as workflow_definitions
import ergora.evidence.agent_sources as agent_sources
from ergora.agents import flow_map
from ergora.autopilot import (
    _agent_receipts,
    _checkpoints,
    _events,
    _owner_receipts,
    _receipts,
    _store,
    benchmark,
    profiles,
    tool_nodes,
)
from ergora.autopilot._types import (
    DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    MAX_SUMMARY_CHARS,
    DispatchTicket,
    ExecContext,
    LeafOutcome,
    RunVerificationPolicy,
    measure_tick,
)
from ergora.configuration import catalog
from ergora.configuration import routing as model_routing
from ergora.configuration import validation as contracts
from ergora.storage.assets import canonical_sha256, parse_json
from ergora.storage.state import State, now

_SHA256_HEX_RE = re.compile(r"^[a-f0-9]{64}$")
_ADVISORY_OPEN_RE = re.compile(
    r"^```(advisory[-_]?blocker[-_]?handoffs|blocker[-_]?handoffs|json)[ \t]*\r?$",
    re.IGNORECASE | re.MULTILINE,
)
_ADVISORY_CLOSE_RE = re.compile(r"^```[ \t]*\r?$", re.MULTILINE)
_MAX_ADVISORY_BLOCK_BYTES = 16_384
_MAX_ADVISORY_ITEMS_PER_LEAF = 16
_REQUIRED_ADVISORY_KEYS = frozenset({"blocker", "suggested_direction", "evidence_ref"})
_EVIDENCE_REF_KEYS = frozenset({"producer_leaf", "leaf", "run", "run_id", "round", "local_id", "id"})
_MAX_EVIDENCE_REF_CHARS = 256
_MAX_EVIDENCE_REF_PART_CHARS = 128
_COMPOSITION_PROMPT_CEILING = contracts.COMPOSITION_INPUT["properties"]["max_prompt_bytes"]["maximum"]
_COMPILED_OVERFLOW_RE = re.compile(r"Complete composition prompt exceeds the input byte limit: (\d+) > \d+")
_CODEX_CONFIG_REMEDIATION = "Set routing.codex_config or routing.backend_configs.codex to the intended config.toml."
UPSTREAM_HEADING = "Completed Upstream Evidence:"
_ADVISORY_HEADING = "Advisory Blocker Handoffs (read-only; authority_effect=none):"
_FEEDBACK_HEADING = "Feedback & Revision Notes:"


@dataclass(frozen=True)
class LeafVerificationTarget:
    """Identity and policy expectations for inspecting a completed or reconciled agent run."""

    project_id: str
    agent_run_id: str
    expected_input_digest: str
    role: str
    policy: RunVerificationPolicy | None = None


effective_leaf_mode = _agent_receipts.effective_leaf_mode
_scoped_evidence = _agent_receipts.scoped_evidence


def verify_run_binding(state: State, run: dict[str, Any]) -> None:
    """Re-verify pinned project revision and readonly-tools workspace identity before dispatch/resume."""
    project = state.project(run["project"])
    expected_rev = run.get("project_revision")
    if expected_rev is not None and project.get("revision") != expected_rev:
        raise ValueError("Project revision changed before Autopilot leaf admission")
    if any(effective_leaf_mode(run["config"], leaf["path"]) == "readonly-tools" for leaf in run["leaves"]):
        expected_ws = run.get("workspace")
        if not isinstance(expected_ws, dict):
            raise ValueError("Read-only tools Autopilot run is missing its pinned workspace identity")
        current_ws = agent_runs.readonly_tools_workspace(project)
        if current_ws != expected_ws:
            raise ValueError("Registered checkout changed before Autopilot leaf admission")


class LeafAdmissionRejectionError(ValueError):
    """A particular consumer cannot be admitted with its upstream evidence."""

    def __init__(self, leaf_path: str, reason: str) -> None:
        self.leaf_path = leaf_path
        self.reason = reason
        super().__init__(f"Autopilot leaf {leaf_path} {reason}")


def _original_upstream_evidence(
    state: State, run: dict[str, Any], leaf: dict[str, Any], nstate: dict[str, Any], consumer: str,
) -> tuple[_agent_receipts.VerifiedLeafReceipt, dict[str, str]]:
    run_id = nstate.get("last_run_id")
    detail = f"cannot verify upstream evidence from {leaf['path']} (Run {run_id})"
    try:
        original = _receipts.verify_leaf(state, run, leaf, require_policy=True)
    except _agent_receipts.ReceiptVerificationError as error:
        raise LeafAdmissionRejectionError(consumer, f"{detail}: {error}") from error
    ref = original.receipt
    return original, {
        "instance": ref["node"], "run_id": ref["agent_run_id"],
        "input_digest": ref["input_digest"], "result_sha256": ref["result_sha256"],
    }


def _original_upstream_document(
    state: State, run: dict[str, Any], leaf: dict[str, Any], nstate: dict[str, Any], consumer: str,
) -> dict[str, Any]:
    original, _ = _original_upstream_evidence(state, run, leaf, nstate, consumer)
    return original.document


def extract_flow_map_identities(initial_context: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Extract canonical original baseline/source SHA identities required by ``required_flow_map``."""
    extra = initial_context.get("extra") if isinstance(initial_context, dict) else None
    if not isinstance(extra, dict):
        return None, "missing-original-identities"
    baseline = extra.get("baseline")
    source = extra.get("source")
    if not isinstance(baseline, dict) or not isinstance(source, dict):
        return None, "missing-original-identities"
    raw_sha = baseline.get("raw_sha256")
    source_sha = source.get("source_sha256")
    if (
        not isinstance(raw_sha, str)
        or _SHA256_HEX_RE.fullmatch(raw_sha) is None
        or not isinstance(source_sha, str)
        or _SHA256_HEX_RE.fullmatch(source_sha) is None
    ):
        return None, "missing-original-identities"
    return {"baseline": dict(baseline), "source": dict(source)}, None


class FlowMapBlockError(flow_map.FlowMapBlocked):
    """Autopilot pre-dispatch FlowMap block preserving canonical reason and producer metadata."""

    def __init__(self, message: str, *, reason: str, producer: dict[str, Any] | None = None) -> None:
        super().__init__(message, producer)
        self.reason = reason


def _validate_required_flow_map_response(
    run: dict[str, Any],
    leaf: dict[str, Any],
    producer_leaf: dict[str, Any],
    nstate: dict[str, Any],
    verified_payload: tuple[dict[str, Any], str | None],
) -> None:
    document, producer_task_sha256 = verified_payload
    producer = {
        "instance": producer_leaf["path"],
        "run_id": str(nstate.get("last_run_id") or ""),
        "input_digest": str(nstate.get("last_input_digest") or ""),
        "result_sha256": str(nstate.get("output_sha256") or ""),
    }
    expected_task_sha256 = str(nstate.get("last_task_sha256") or "")
    initial_context = run.get("initial_context")
    original: Any = initial_context.get("extra") if isinstance(initial_context, dict) else None
    try:
        flow_map.validate_flow_map_payload(
            original,
            document,
            expected_task_sha256=expected_task_sha256,
            producer_task_sha256=producer_task_sha256,
            producer=producer,
        )
    except flow_map.FlowMapBlocked as error:
        reason = str(error)
        run_label = producer["run_id"] or "custom-runner"
        raise FlowMapBlockError(
            f"Autopilot leaf {leaf['path']} FlowMap check blocked ({reason}) "
            f"from {producer_leaf['path']} (Run {run_label})",
            reason=reason,
            producer=producer,
        ) from error


def _check_required_flow_map_producer(run: dict[str, Any], leaf: dict[str, Any], by_path: dict[str, dict[str, Any]]) -> str | None:
    port = leaf.get("required_flow_map")
    if not isinstance(port, str) or not port:
        return None
    producer = leaf.get("flow_map_producer")
    dependencies = set(leaf.get("depends_on") or ())
    if not isinstance(producer, str) or producer not in by_path or producer not in dependencies:
        raise FlowMapBlockError(
            f"Autopilot leaf {leaf['path']} requires FlowMap port {port!r}, "
            "but no upstream FlowMap producer leaf exists in its depends_on graph",
            reason="unverified-producer",
            producer=None,
        )
    pstate = run["node_states"].get(producer)
    if pstate is None or pstate.get("status") != "completed":
        raise FlowMapBlockError(
            f"Autopilot leaf {leaf['path']} requires completed FlowMap producer {producer}",
            reason="unverified-producer",
            producer=None,
        )
    return producer


def _selected_route(run: dict[str, Any], path: str) -> dict[str, Any] | None:
    routes = (run.get("admission") or {}).get("routes", ())
    return next((route for route in routes if isinstance(route, dict) and route.get("path") == path), None)


def _effective_compiled_limit(run: dict[str, Any], path: str) -> int:
    config_limit = int(run["config"]["budget"]["max_prompt_bytes"])
    selected = _selected_route(run, path)
    if selected is None:
        return config_limit
    adapter = agent_backends.for_binding({"tool": selected["tool"]})
    transport_limit = adapter.max_prompt_bytes(effective_leaf_mode(run["config"], path))
    return config_limit if transport_limit is None else min(config_limit, transport_limit)


@dataclass(frozen=True)
class LeafTask:
    content: bytes
    shared_size: int | None


def _compiled_prompt_bytes(composition: dict[str, Any], path: str, task: LeafTask) -> int:
    if len(task.content) > _COMPOSITION_PROMPT_CEILING:
        # Measure the same resource framing with a short task when the original exceeds the parser ceiling.
        sample = LeafTask(b"xy", 1 if task.shared_size is not None else None)
        framing = _compiled_prompt_bytes(composition, path, sample) - len(sample.content)
        return framing + len(task.content.removeprefix(b"\xef\xbb\xbf"))
    try:
        request, _ = workflow_definitions.compile_input(
            composition, path, task.content, _COMPOSITION_PROMPT_CEILING, shared_task_bytes=task.shared_size,
        )
    except workflow_definitions.PromptCapacityError as error:
        overflow = _COMPILED_OVERFLOW_RE.fullmatch(str(error))
        if overflow is None:
            raise
        return int(overflow[1])
    return request["prompt_bytes"]


def _backend_overflow_detail(run: dict[str, Any], path: str, compiled_bytes: int) -> str:
    selected = _selected_route(run, path)
    if selected is None:
        return ""
    adapter = agent_backends.for_binding({"tool": selected["tool"]})
    try:
        adapter.check_prompt_size(effective_leaf_mode(run["config"], path), compiled_bytes)
    except ValueError as error:
        return f" ({error})"
    return ""


def compute_leaf_prompt_budget(
    run: dict[str, Any],
    composition: dict[str, Any],
    leaf: dict[str, Any],
) -> dict[str, int]:
    """Compute exact compiled prompt byte headroom available for upstream evidence on one leaf."""
    config_limit = int(run["config"]["budget"]["max_prompt_bytes"])
    effective_limit = _effective_compiled_limit(run, leaf["path"])
    base_bytes = _compiled_prompt_bytes(composition, leaf["path"], build_leaf_task(run, leaf))
    headroom = effective_limit - base_bytes
    budget = {
        "config_limit_bytes": config_limit,
        "effective_limit_bytes": effective_limit,
        "base_compiled_bytes": base_bytes,
        "remaining_upstream_bytes": max(0, headroom),
        "exact_base_bytes": base_bytes,
        "base_headroom_bytes": headroom,
    }
    upstream_count = len(leaf.get("depends_on", ()))
    if upstream_count > 1:
        budget.update(
            upstream_count=upstream_count,
            estimated_per_upstream_headroom_bytes=headroom // upstream_count,
        )
    return budget


def compute_initial_prompt_budgets(
    run: dict[str, Any],
    composition: dict[str, Any],
) -> dict[str, dict[str, int]]:
    """Compute dynamic compiled-byte upstream budgets for every admitted read-only leaf."""
    return {
        leaf["path"]: compute_leaf_prompt_budget(run, composition, leaf)
        for leaf in run["leaves"]
        if "capability" not in leaf and (leaf["readonly_safe"] or leaf["path"] in run["config"].get("leaf_skills", {}))
    }


def prompt_headroom_diagnostics(budgets: dict[str, dict[str, int]]) -> list[dict[str, str]]:
    diagnostics = []
    for path, budget in budgets.items():
        estimate = budget.get("estimated_per_upstream_headroom_bytes")
        if estimate is None or (estimate >= 24 * 1024 and budget["base_headroom_bytes"] >= 48 * 1024):
            continue
        diagnostics.append({
            "code": "low_fan_in_prompt_headroom",
            "severity": "warning",
            "leaf_path": path,
            "message": (
                f"Leaf {path} has {budget['base_headroom_bytes']:,} bytes of base prompt headroom. "
                f"Pre-run estimate: {estimate:,} bytes per upstream leaf across {budget['upstream_count']} "
                "upstream leaves. Dispatch checks the complete prompt with actual upstream evidence."
            ),
        })
    return diagnostics


def _render_single_upstream_entry(
    ctx: ExecContext,
    run: dict[str, Any],
    leaf: dict[str, Any],
    producer_leaf: dict[str, Any],
    required_flow_producer: str | None,
) -> tuple[list[str], dict[str, str] | None, _agent_receipts.VerifiedLeafReceipt | None]:
    path = producer_leaf["path"]
    nstate = run["node_states"][path]
    run_id = nstate.get("last_run_id")
    synthetic = _store.live_runner_outcome(ctx, run, path)
    if synthetic is not None:
        if required_flow_producer == path:
            _validate_required_flow_map_response(run, leaf, producer_leaf, nstate, ({}, None))
        evidence = [
            f"- {path} [custom runner attempt={run_id}]",
            f"  Unverified Custom Runner Summary: {synthetic.summary or '(no summary)'}",
        ]
        excerpt = synthetic.response_excerpt
        if isinstance(excerpt, str) and excerpt.strip() not in ("", "null"):
            evidence.extend(["  Unverified Custom Runner Response Excerpt:", excerpt])
        return evidence, None, None
    original, reference = _original_upstream_evidence(
        ctx.state, run, producer_leaf, nstate, leaf["path"],
    )
    if required_flow_producer == path:
        task_digest = original.supplied_input["request"].get("task_sha256")
        _validate_required_flow_map_response(run, leaf, producer_leaf, nstate, (original.document, task_digest))
    return render_original_upstream(reference, original.document, producer_leaf["role"]), reference, original


def render_original_upstream(reference: dict[str, str], document: dict[str, Any], role: str) -> list[str]:
    summary, verdict, _ = _agent_receipts.extract_structured_fields(document, role)
    verdict_text = f" verdict={verdict}" if verdict is not None else ""
    evidence = [
        f"- {reference['instance']} [run={reference['run_id']} input_sha256={reference['input_digest']} "
        f"result_sha256={reference['result_sha256']}{verdict_text}]",
        f"  Verified Summary: {summary or '(no summary)'}",
    ]
    response = _agent_receipts.response_text(document)
    if response is None:
        evidence.append("  Structured Response Unavailable (original result has no response body).")
    else:
        evidence.extend(["  Verified Response (artifacts.response):", response, "  End Verified Response"])
    return evidence


def _check_upstream_byte_quota(
    run: dict[str, Any],
    leaf: dict[str, Any],
    lines: list[str],
    producer_info: tuple[str, Any],
    composition: dict[str, Any] | None,
) -> None:
    producer_path, run_id = producer_info
    effective_limit = _effective_compiled_limit(run, leaf["path"])
    if composition is not None:
        task = build_leaf_task(run, leaf, upstream=lines)
        actual_bytes = _compiled_prompt_bytes(composition, leaf["path"], task)
    else:
        actual_bytes = sum(len(line.encode("utf-8")) + 1 for line in lines)
    if actual_bytes > effective_limit:
        shortfall = actual_bytes - effective_limit
        backend_detail = _backend_overflow_detail(run, leaf["path"], actual_bytes)
        raise workflow_definitions.PromptCapacityError(
            f"Autopilot leaf {leaf['path']} cannot fit its complete prompt and exceeds its {effective_limit} byte "
            f"prompt limit with upstream evidence from {producer_path} (Run {run_id}): "
            f"compiled {actual_bytes} UTF-8 bytes > {effective_limit} limit (shortfall {shortfall} bytes){backend_detail}"
        )


def format_upstream_evidence(
    ctx: ExecContext,
    run: dict[str, Any],
    leaf: dict[str, Any],
    *,
    composition: dict[str, Any] | None = None,
) -> tuple[list[str], list[dict[str, str]], dict]:
    by_path = {item["path"]: item for item in run["leaves"]}
    required_flow_producer = _check_required_flow_map_producer(run, leaf, by_path)
    dependencies = list(leaf.get("depends_on", ()))
    if required_flow_producer is not None and required_flow_producer not in dependencies:
        raise FlowMapBlockError(
            f"Autopilot leaf {leaf['path']} omits required FlowMap producer {required_flow_producer} from depends_on",
            reason="unverified-producer",
            producer=None,
        )
    lines = ["", UPSTREAM_HEADING] if dependencies else []
    references = []
    benchmark_receipts = {}
    validated_flow_map = False
    for path in dependencies:
        nstate = run["node_states"].get(path)
        if path not in by_path or nstate is None or nstate["status"] != "completed":
            raise LeafAdmissionRejectionError(leaf["path"], f"has no completed upstream evidence from {path}")
        evidence, reference, original = _render_single_upstream_entry(
            ctx,
            run,
            leaf,
            by_path[path],
            required_flow_producer,
        )
        if required_flow_producer == path:
            validated_flow_map = True
        if reference is not None:
            references.append(reference)
        if original is not None and path in (benchmark.JOB, benchmark.DESIGN):
            benchmark_receipts[path] = original
        lines.extend(evidence)
        _check_upstream_byte_quota(run, leaf, lines, (path, nstate.get("last_run_id")), composition)
    if required_flow_producer is not None and not validated_flow_map:
        raise FlowMapBlockError(
            f"Autopilot leaf {leaf['path']} did not verify required FlowMap producer {required_flow_producer}",
            reason="unverified-producer",
            producer=None,
        )
    return lines, references, _benchmark_diagnostic_context(run, leaf["path"], benchmark_receipts)


def _render_source_excerpt_lines(excerpts: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for item in excerpts:
        start = int(item["start_line"])
        end = int(item["end_line"])
        numbered = [f"{lineno}| {line}" for lineno, line in enumerate(str(item["text"]).split("\n"), start=start)]
        lines.extend([
            "",
            f"Source Excerpt ({item['path']} L{start}-L{end}):",
            f"Source-Commit: {item['source_commit']}",
            f"File-SHA-256: {item['file_sha256']}",
            *numbered,
            "End Source Excerpt",
        ])
    return lines


def _render_advisory_blocker_lines(blockers: list[dict[str, Any]]) -> list[str]:
    if not blockers:
        return []
    lines = ["", _ADVISORY_HEADING]
    for item in blockers:
        needed = f" | needed={item['needed_result']}" if item.get("needed_result") else ""
        lines.append(
            f"- [{item.get('source', 'current_round')} r{item['round']} a{item['attempt']}] "
            f"{item['producer_leaf']} -> {item['suggested_direction']}: {item['blocker']}"
            f"{needed} (evidence_ref={item['evidence_ref']}, authority_effect=none)"
        )
    return lines


def _operator_evidence_lines(run: dict, leaf_path: str) -> list[str]:
    if items := _scoped_evidence(run, leaf_path):
        index = workflow_definitions.operator_evidence_index(items)
        return ["", "Operator Evidence (read by URI through task-mcp):",
                *(json.dumps(entry, separators=(",", ":")) for entry in index)]
    lines = []
    for item in run["initial_context"].get("evidence_files", ()):
        lines.extend(["", f"Operator Evidence ({item['name']}):", f"SHA-256: {item['sha256']}",
                      item["text"], "End Operator Evidence"])
    return lines


def _context_lines(run: dict, path: str) -> list[str]:
    ctx = run["initial_context"]
    lines: list[str] = []
    if ctx["goal"]:
        lines.extend(["", "Objective:", ctx["goal"]])
    if ctx["task_text"]:
        lines.extend(["", "Task Instructions:", ctx["task_text"]])
    if ctx["task_file"]:
        lines.extend(["", f"Task File ({ctx['task_file']['source']}):", ctx["task_file"]["text"]])
    for item in ctx["context_files"]:
        lines.extend(["", f"Context File ({item['source']}):", item["text"]])
    lines.extend(_render_source_excerpt_lines(list(ctx.get("source_excerpts") or ())))
    if ctx["extra"]:
        lines.extend(["", "Structured Parameters:", json.dumps(ctx["extra"], sort_keys=True, ensure_ascii=False)])
    lines.extend(_operator_evidence_lines(run, path))
    return lines


def shared_task_prefix(run: dict, path: str) -> bytes:
    if run.get("render_policy") != workflow_definitions.RENDER_POLICY_V3:
        return b""
    return ("\n".join([f"Project: {run['project']}", *_context_lines(run, path)]) + "\n\n").encode("utf-8")


def _opening_task(run: dict, leaf: dict, dispatch_round: int) -> LeafTask:
    header = _agent_receipts.task_header(run, leaf, dispatch_round)
    shared = shared_task_prefix(run, leaf["path"])
    if not shared:
        header.extend(_context_lines(run, leaf["path"]))
    return LeafTask(shared + _task_bytes(header), len(shared) or None)


def _task_bytes(lines: list[str]) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def _benchmark_diagnostic_context(run, path, receipts):
    rule = run["config"].get("loop", {})
    if "benchmark" not in rule or path not in (benchmark.DESIGN, benchmark.REVIEW):
        return {}
    required = (benchmark.JOB, benchmark.DESIGN) if path == benchmark.REVIEW else (benchmark.JOB,)
    if any(key not in receipts or receipts[key].dispatch_round != run["round"] for key in required):
        raise LeafAdmissionRejectionError(path, "benchmark context requires original receipts from the current round")
    observed = _agent_receipts.benchmark_response(receipts[benchmark.JOB])
    diagnostic = observed["trial"]["parameters"]["mode"] == "diagnostic"
    grant = rule["benchmark"]
    context = {}
    if diagnostic:
        context = {"diagnostic_stdout_sha256": observed["receipt"], "candidates_sha256": benchmark.candidates_sha256(grant)}
    if path == benchmark.REVIEW:
        original = receipts[benchmark.DESIGN]
        try:
            design = _agent_receipts.benchmark_response(original)
        except ValueError as error:
            raise LeafAdmissionRejectionError(path, f"invalid design artifacts.response: {error}") from error
        key_error = None if diagnostic else benchmark.trial_key_error(original.task, benchmark.DESIGN, design)
        if problem := key_error or benchmark.design_error(design, grant["candidates"]):
            raise LeafAdmissionRejectionError(path, problem)
        if diagnostic and "ceiling_reached" in design:
            _, context["diagnostic_card_verification"] = benchmark.diagnostic_card_verification(
                rule, run["current_best"], observed, design["ceiling_reached"],
            )
    return context


def _benchmark_context(run, diagnostic):
    rule = run["config"]["loop"]
    recent = run.get("loop_feedback")
    previous = [entry["loop_feedback"] for entry in run["round_history"]
                if entry.get("loop_feedback", {}).get("falsified_constraints") and entry["round"] != recent["round"]]
    return json.dumps({
        "candidates": rule["benchmark"]["candidates"], "metric": rule["metric"], "target": rule["target"],
        "scoring": "Mean of candidate values (second column of paired_samples). Empty metrics for unscored trials. "
                   "Compare the mean of the first column to the seed: "
                   "abs(paired_baseline_mean - reference_baseline) <= baseline_relative_tolerance * reference_baseline.",
        "comparison": rule["comparison"], "current_best": run.get("current_best"),
        "recent_trial": recent, "previous_falsifications": previous[-2:], **diagnostic,
    }, separators=(",", ":"))


def build_leaf_task(run: dict[str, Any], leaf: dict[str, Any], *, upstream: list[str] | None = None,
                    diagnostic: dict | None = None) -> LeafTask:
    opening = _opening_task(run, leaf, run["round"])
    lines = list(upstream or ())
    lines.extend(_render_advisory_blocker_lines(list(run.get("advisory_blocker_handoffs") or ())))
    notes = run["feedback_notes"]
    receipt_backed = "benchmark" in run.get("config", {}).get("loop", {})
    response_contract = receipt_backed and leaf["path"] in (benchmark.DESIGN, benchmark.REVIEW)
    if receipt_backed:
        lines.extend(["", _FEEDBACK_HEADING, _benchmark_context(run, diagnostic or {})])
        if response_contract:
            lines.append(
                'Set artifacts.response to a JSON-encoded string containing one object with exactly the fields below. '
                'This benchmark contract overrides generic Skill card fields. Omit prose, fences and wrappers. '
                r'A trial design result looks like {"artifacts":{"response":"{\"candidate\":\"<64-hex-sha256>\"}"}}. '
                'Select the granted successor '
                'for the next Job. The review object is {"candidate":"<same successor>","metrics":{...}}. '
                'Score the Job that just ran under the configured metric. Use {} for unscored trials. '
                'In diagnostic mode use those same objects to continue. To report a ceiling, design supplies '
                '{"ceiling_reached":<decision card>} and review supplies {"metrics":{...},"verdict":"ceiling-reached",'
                '"ceiling_sha256":"<card digest>","evidence":"<raw stream digest>"}. Both may also include the same '
                'candidate as a fallback successor. The card contains current_best (copy the incumbent), '
                'physical_bottleneck (observed_bound, unit, model, evidence), and a nonempty relaxations array '
                '(constraint, proposed_change, expected_headroom, unit, assumptions, source per entry). '
                'The reviewer sets the outer decision to "approve" when the measurement, comparison and successor '
                'selection (or verified ceiling) are valid, including seed, OOM and regression rounds. '
                'Use "request-changes" for an invalid measurement, mismatched metric or invalid successor.'
            )
        if diagnostic:
            lines.append("Use diagnostic_stdout_sha256 (the host-verified SHA-256 of raw diagnostic stdout) for physical_bottleneck.evidence. "
                         "job_output_sha256 identifies the whole Job result. candidates_sha256 identifies the frozen sorted candidate list.")
        if diagnostic and "diagnostic_card_verification" in diagnostic:
            lines.append("Read diagnostic_card_verification as a read-only check. The host computed and verified these "
                         "cryptographic digests over the frozen grant, diagnostic "
                         "stdout stream, and designer's exact proposed card. Independently verify the physical assumptions, "
                         "bound value vs target, incumbent, candidate coverage, and falsified constraints. To certify the "
                         "ceiling, require a null card_validation_error and an independently warranted bound. Then set "
                         "decision='approve' and echo proposed_ceiling_sha256 as ceiling_sha256 and diagnostic_stdout_sha256 "
                         "as evidence. To approve only a valid measurement and confirmed fallback successor, set "
                         "decision='approve' with just candidate and metrics. Otherwise set decision='request-changes'. "
                         "A verified digest alone confers zero approval.")
        notes = [note for note in notes if note["source"] != "loop-feedback"][-1:]
    if notes:
        lines.extend(["", _FEEDBACK_HEADING])
        lines.extend(f"- [round {note['round']} / {note['source']}] {note['note']}" for note in notes)
    if response_contract:
        lines.append(benchmark.trial_response_contract(leaf["path"]).decode())
    return LeafTask(opening.content + _task_bytes(lines), opening.shared_size) if lines else opening


def verify_opening_rendering(task: bytes, run: dict, leaf: dict, dispatch_round: int, request: dict) -> None:
    """Check the frozen task and its sealed layout against the original opening."""
    if not _agent_receipts.uses_scoped_rendering(run):
        return
    # The receipt reader has already bound the header at the sealed byte offset.
    # Rebuild the opening when corroborating operator evidence or an owner reservation.
    if not run["initial_context"].get("evidence_files") and "owner_clock" not in run:
        return
    opening = _opening_task(run, leaf, dispatch_round)
    if request.get("shared_task_bytes") != opening.shared_size or (
        task != opening.content and not task.startswith(opening.content + b"\n")
    ):
        raise ValueError(f"Leaf {leaf['path']} frozen task differs from its opening header or operator evidence")


def verify_leaf_task_prefix(
    task: bytes, run: dict[str, Any], leaf: dict[str, Any], dispatch_round: int, upstream: list[str],
) -> None:
    """Check the generated bytes at their original position, leaving round notes opaque."""
    expected = _opening_task(run, leaf, dispatch_round).content + (_task_bytes(upstream) if upstream else b"")
    tail = task[len(expected):]
    if not task.startswith(expected) or (
        tail and not tail.startswith((_task_bytes(["", _ADVISORY_HEADING]), _task_bytes(["", _FEEDBACK_HEADING])))
    ):
        raise ValueError(f"Leaf {leaf['path']} frozen task differs from its generated parameters or upstream evidence")


def _is_advisory_candidate_dict(item: object) -> bool:
    return isinstance(item, dict) and _REQUIRED_ADVISORY_KEYS.issubset(item)


def _advisory_candidates_from_parsed(parsed: Any, fence_tag: str) -> list[dict[str, Any]]:
    if isinstance(parsed, list):
        if fence_tag != "json":
            return [item for item in parsed if isinstance(item, dict)]
        if parsed and all(_is_advisory_candidate_dict(item) for item in parsed):
            return parsed
        return []
    if isinstance(parsed, dict):
        nested = parsed.get("advisory_blocker_handoffs")
        if not isinstance(nested, list):
            nested = parsed.get("blocker_handoffs")
        if isinstance(nested, list):
            return [item for item in nested if isinstance(item, dict)]
    return []


def _iter_advisory_fence_blocks(text: str) -> Iterator[tuple[str, str]]:
    pos = 0
    while True:
        opened = _ADVISORY_OPEN_RE.search(text, pos)
        if opened is None or not text.startswith("\n", opened.end()):
            return
        body_start = opened.end() + 1
        closed = _ADVISORY_CLOSE_RE.search(text, body_start)
        if closed is None:
            return
        yield opened.group(1), text[body_start:closed.start()]
        pos = closed.end()


def _extract_advisory_candidates_from_text(text: str | None) -> list[dict[str, Any]]:
    if not isinstance(text, str) or not text.strip():
        return []
    candidates: list[dict[str, Any]] = []
    for raw_tag, raw_body in _iter_advisory_fence_blocks(text):
        fence_tag = raw_tag.lower()
        raw_block = raw_body.strip()
        try:
            if not raw_block or len(raw_block.encode("utf-8")) > _MAX_ADVISORY_BLOCK_BYTES:
                continue
            parsed = parse_json(raw_block, "Advisory blocker handoffs", finite=True, bounded=True)
        except (ValueError, RecursionError):
            continue
        candidates.extend(_advisory_candidates_from_parsed(parsed, fence_tag))
    return candidates


def _has_ascii_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _extract_ref_str_field(raw_ref: dict[str, Any], primary: str, alias: str) -> str | None:
    has_primary, has_alias = primary in raw_ref, alias in raw_ref
    if not has_primary and not has_alias:
        return None
    if has_primary and has_alias and raw_ref[primary] != raw_ref[alias]:
        return None
    val = raw_ref[primary] if has_primary else raw_ref[alias]
    if not isinstance(val, str) or _has_ascii_control(val):
        return None
    cleaned = val.strip()
    if not cleaned or len(cleaned) > _MAX_EVIDENCE_REF_PART_CHARS:
        return None
    return cleaned


def _extract_ref_round_field(raw_ref: dict[str, Any]) -> str | None:
    if "round" not in raw_ref:
        return None
    val = raw_ref["round"]
    if type(val) is int:
        return str(val) if 1 <= val <= 10_000 else None
    if isinstance(val, str) and not _has_ascii_control(val):
        cleaned = val.strip()
        if cleaned and len(cleaned) <= 32 and cleaned.isascii() and cleaned.isdigit():
            parsed = int(cleaned)
            if 1 <= parsed <= 10_000:
                return str(parsed)
    return None


def _normalize_evidence_ref(raw_ref: object) -> str | None:
    if isinstance(raw_ref, str):
        if _has_ascii_control(raw_ref):
            return None
        cleaned = raw_ref.strip()
        return cleaned if cleaned and len(cleaned) <= _MAX_EVIDENCE_REF_CHARS else None
    if not isinstance(raw_ref, dict) or not raw_ref or not (raw_ref.keys() <= _EVIDENCE_REF_KEYS):
        return None
    producer = _extract_ref_str_field(raw_ref, "producer_leaf", "leaf")
    run_ref = _extract_ref_str_field(raw_ref, "run", "run_id")
    round_ref = _extract_ref_round_field(raw_ref)
    local_id = _extract_ref_str_field(raw_ref, "local_id", "id")
    if producer is None or run_ref is None or round_ref is None or local_id is None:
        return None
    canonical = f"{producer}@{run_ref}/{round_ref}:{local_id}"
    return canonical if len(canonical) <= _MAX_EVIDENCE_REF_CHARS else None


def _normalize_extracted_advisory_items(
    raw_items: list[dict[str, Any]],
    producer_leaf: str,
    attempt: int,
    round_num: int,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_items:
        if len(result) >= _MAX_ADVISORY_ITEMS_PER_LEAF:
            break
        blocker = raw.get("blocker")
        direction = raw.get("suggested_direction")
        needed = raw.get("needed_result")
        if (
            not isinstance(blocker, str) or not blocker.strip() or "\x00" in blocker
            or not isinstance(direction, str) or not direction.strip() or "\x00" in direction
            or (needed is not None and (not isinstance(needed, str) or "\x00" in needed))
        ):
            continue
        evidence_ref = _normalize_evidence_ref(raw.get("evidence_ref"))
        if evidence_ref is None:
            continue
        item = _store.build_advisory_blocker_item(
            producer_leaf=producer_leaf,
            attempt=attempt,
            round_num=round_num,
            payload={**raw, "evidence_ref": evidence_ref},
            source="current_round",
        )
        if item is not None and item["id"] not in seen:
            seen.add(item["id"])
            result.append(item)
    return result


def extract_advisory_blockers_for_leaf(
    state: State,
    run: dict[str, Any],
    leaf: dict[str, Any],
    nstate: dict[str, Any],
) -> list[dict[str, Any]]:
    """Safely project optional read-only advisory blocker handoffs from a completed leaf result."""
    raw_items: list[dict[str, Any]] = []
    if nstate.get("used_custom_runner") is True:
        raw_items.extend(_extract_advisory_candidates_from_text(nstate.get("response_excerpt")))
    else:
        try:
            document = _original_upstream_document(state, run, leaf, nstate, leaf["path"])
        except (OSError, ValueError):
            return []
        direct = document.get("advisory_blocker_handoffs") or document.get("blocker_handoffs")
        if isinstance(direct, list):
            raw_items.extend(item for item in direct if isinstance(item, dict))
        raw_items.extend(_extract_advisory_candidates_from_text(_agent_receipts.response_text(document)))
    if not raw_items:
        return []
    attempt = max(1, int(nstate.get("attempts") or 1))
    return _normalize_extracted_advisory_items(raw_items, leaf["path"], attempt, int(run["round"]))


def _codex_config_path(routing: dict[str, Any]) -> str | None:
    return routing.get("backend_configs", {}).get("codex") or routing.get("codex_config")


def _apply_leaf_routing_override(
    backend: str | None,
    model: str | None,
    effort: str | None,
    role: str,
    override: dict[str, Any],
) -> tuple[str | None, str | None, str | None]:
    eff_backend = override.get("backend", backend)
    switched_backend = "backend" in override and eff_backend != backend
    if "model" in override:
        eff_model: str | None = override["model"]
    elif switched_backend:
        eff_model = None
    else:
        eff_model = model
    if "effort" in override:
        eff_effort: str | None = override["effort"]
    elif switched_backend:
        eff_effort = (
            profiles.GEMINI_REVIEW_DEFAULT_EFFORT
            if eff_backend == "antigravity-cli" and role in ("reviewer", "supervisor")
            else None
        )
    else:
        eff_effort = effort
    return eff_backend, eff_model, eff_effort


def routing_for_leaf(routing: dict[str, Any], role: str, *, leaf_path: str | None = None) -> dict[str, Any]:
    if role == "reviewer":
        backend = routing["review_backend"] or routing["backend"]
        same_backend = backend == routing["backend"]
        model = routing["review_model"] or (routing["model"] if same_backend else None)
        inherited_effort = routing["effort"] if same_backend else None
        effort = routing["review_effort"] or (
            profiles.GEMINI_REVIEW_DEFAULT_EFFORT if backend == "antigravity-cli" else inherited_effort
        )
    else:
        backend = routing["backend"]
        model = routing["model"]
        effort = routing["effort"]
        if effort is None and role == "supervisor" and backend == "antigravity-cli":
            effort = profiles.GEMINI_REVIEW_DEFAULT_EFFORT
    override = routing.get("node_overrides", {}).get(leaf_path, {}) if leaf_path is not None else {}
    eff_backend, eff_model, eff_effort = _apply_leaf_routing_override(backend, model, effort, role, override)
    codex_cfg = _codex_config_path(routing)
    return {
        "backend": eff_backend,
        "model": eff_model,
        "effort": eff_effort,
        "routing_profile": routing["routing_profile"],
        "use_project_bindings": routing["use_project_bindings"],
        "codex_config": Path(codex_cfg).expanduser() if codex_cfg else None,
        "allow_provider_switch": routing["allow_provider_switch"],
        "backend_reason": routing["backend_reason"],
    }


def _check_compiled_prompt_capacity(
    run: dict[str, Any], composition: dict[str, Any], path: str, task: LeafTask, limit: int,
) -> None:
    request, _ = workflow_definitions.compile_input(composition, path, task.content, limit, shared_task_bytes=task.shared_size)
    routes = (run.get("admission") or {}).get("routes", ())
    selected = next((route for route in routes if route["path"] == path), None)
    if selected is not None:
        adapter = agent_backends.for_binding({"tool": selected["tool"]})
        try:
            adapter.check_prompt_size(effective_leaf_mode(run["config"], path), request["prompt_bytes"])
        except ValueError as error:
            raise workflow_definitions.PromptCapacityError(str(error)) from error


def check_initial_prompt_capacity(
    run: dict[str, Any], composition: dict[str, Any], budgets: dict[str, dict[str, int]],
) -> None:
    """Check the frozen task against each read-only leaf's initial prompt limit."""
    limit = run["config"]["budget"]["max_prompt_bytes"]
    for leaf in run["leaves"]:
        budget = budgets.get(leaf["path"])
        if budget is None or budget["base_headroom_bytes"] >= 0:
            continue
        try:
            _check_compiled_prompt_capacity(run, composition, leaf["path"], build_leaf_task(run, leaf), limit)
        except workflow_definitions.PromptCapacityError as error:
            raise ValueError(
                f"Autopilot leaf {leaf['path']}: {error} (base_headroom_bytes={budget['base_headroom_bytes']})"
            ) from error


def preflight_readonly_leaves(
    project: dict[str, Any],
    composition: dict[str, Any],
    leaves: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Admit the same routes that dispatch will use for the read-only leaves."""
    overrides = config["routing"].get("node_overrides", {})
    mode_paths = {path for path, fields in overrides.items() if "mode" in fields}
    preflight_paths = {leaf["path"] for leaf in leaves if leaf["readonly_safe"] or leaf["path"] in mode_paths}
    selections = []
    for leaf in composition["instances"]:
        path = leaf["path"]
        if leaf["kind"] != "agent" or path not in preflight_paths:
            continue
        role = leaf["role"]
        mode = effective_leaf_mode(config, path)
        route = routing_for_leaf(config["routing"], role, leaf_path=path)
        try:
            binding, source = model_routing.resolve_leaf_binding(
                project,
                leaf,
                model_routing.LeafBindingRequest(
                    backend=route["backend"], model=route["model"], effort=route["effort"],
                    routing_profile=route["routing_profile"], use_project_bindings=route["use_project_bindings"],
                ),
            )
            if not agent_backends.supports_mode(binding["tool"], mode):
                raise ValueError(f"{binding['tool']} does not support {mode} composition calls")
        except ValueError as error:
            raise ValueError(f"Autopilot leaf {path} (role={role}) cannot use {mode}: {error}") from error
        selections.append((leaf, route, binding, source, mode))

    # Check every mode before local runtime prerequisites can hide an incompatible downstream leaf.
    admitted = []
    for leaf, route, binding, source, mode in selections:
        path, tool = leaf["path"], binding["tool"]
        try:
            agent_runs.preflight_graph_leaf(
                leaf, route["codex_config"], binding=binding,
                allow_provider_switch=route["allow_provider_switch"], mode=mode,
            )
        except (OSError, ValueError) as error:
            raise ValueError(f"Autopilot leaf {path} (role={leaf['role']}) cannot use {tool} in {mode}: {error}") from error
        row: dict[str, Any] = {"path": path, "tool": tool, "source": source, "mode": mode}
        if overrides:
            spec = catalog.tool_effort_spec(tool)
            row.update(requested_effort=route["effort"], effective_effort=binding.get(spec[0]) if spec else None)
        if mode_paths:
            row["mode_source"] = "routing.node_overrides" if path in mode_paths else "mode"
        if "model" in binding:
            row["model"] = binding["model"]
        admitted.append(row)
    return admitted


def route_admission_diagnostics(
    config: dict[str, Any], routes: list[dict[str, Any]],
) -> list[dict[str, str]]:
    if _codex_config_path(config["routing"]):
        return []
    codex_modes = dict.fromkeys(row["mode"] for row in routes if row["tool"] == "codex")
    routings = [
        agent_backends.attach_inference_routing({"binding": {"tool": "codex"}}, mode=mode)
        for mode in codex_modes
    ]
    if not any(route.get("inference_routing", {}).get("ambient_custom_provider_ignored") for route in routings):
        return []
    # Keep user-specific paths and arbitrary environment values out of stored diagnostics.
    ambient_path = "$CODEX_HOME/config.toml" if os.environ.get("CODEX_HOME", "").strip() else "~/.codex/config.toml"
    return [{
        "code": "codex_ambient_provider_ignored",
        "severity": "warning",
        "ambient_config_path": ambient_path,
        "message": f"Restricted Codex leaves ignore the ambient custom provider configured in {ambient_path}.",
        "remediation": _CODEX_CONFIG_REMEDIATION,
    }]


def _timeout_outcome_details(
    result_doc: dict[str, Any],
    *,
    inactivity_timeout: int | None = None,
    explicit_timeout: int | None = None,
    has_leaf_timeout_cap: bool = False,
) -> tuple[str, str]:
    raw_reason = result_doc.get("timeout_reason")
    reason = str(raw_reason).strip() if isinstance(raw_reason, str) and raw_reason.strip() else None
    raw_error = result_doc.get("error")
    err_text = str(raw_error).strip() if isinstance(raw_error, str) and raw_error.strip() else None
    if reason == "inactivity":
        suffix = f" after {inactivity_timeout}s without output" if inactivity_timeout is not None else ""
        return "inactivity", err_text or f"inactivity timeout{suffix}"
    if reason is not None:
        return reason, err_text or f"timed_out ({reason})"
    if has_leaf_timeout_cap:
        suffix = f" after {explicit_timeout}s" if explicit_timeout is not None else ""
        return "leaf_timeout", err_text or f"leaf timeout{suffix}"
    return "wall_timeout", err_text or "wall_seconds budget timeout"


def outcome_from_custom_runner(
    result_doc: dict[str, Any],
    role: str,
    *,
    inactivity_timeout: int | None = None,
    explicit_timeout: int | None = None,
    has_leaf_timeout_cap: bool = False,
) -> LeafOutcome:
    status = str(result_doc.get("status", "failed"))
    if status == "timed_out":
        timeout_reason, err = _timeout_outcome_details(
            result_doc,
            inactivity_timeout=inactivity_timeout,
            explicit_timeout=explicit_timeout,
            has_leaf_timeout_cap=has_leaf_timeout_cap,
        )
        return LeafOutcome(
            status="timed_out",
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=err,
            timeout_reason=timeout_reason,
        )
    if status != "succeeded":
        err = str(result_doc.get("error") or status)
        return LeafOutcome(status=status, summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    payload = result_doc.get("result")
    summary, verdict, excerpt = _agent_receipts.extract_structured_fields(payload, role)
    if not summary and isinstance(result_doc.get("summary"), str) and result_doc["summary"].strip():
        summary = result_doc["summary"].strip()[:MAX_SUMMARY_CHARS]
    if verdict in (None, "unknown"):
        direct_v = _agent_receipts.classify_verdict_token(result_doc.get("verdict") or result_doc.get("decision"))
        if direct_v is not None:
            verdict = direct_v
    sha = str(result_doc.get("result_sha256") or canonical_sha256({"summary": summary, "verdict": verdict}))
    return LeafOutcome(
        status="succeeded",
        summary=summary or "(completed)",
        verdict=verdict,
        output_sha256=sha,
        response_excerpt=excerpt,
    )


def _reconciliation_outcome(status: str, message: str) -> LeafOutcome:
    return LeafOutcome(
        status=status,
        summary=message,
        verdict=None,
        output_sha256=None,
        response_excerpt=None,
        needs_reconciliation=True,
        error=message,
    )


def _verified_result_document(observed: dict[str, Any], target: LeafVerificationTarget) -> dict[str, Any] | None:
    run_meta = observed.get("run") or {}
    result_obs = observed.get("result") or {}
    input_obs = observed.get("input") or {}
    prompt_obs = observed.get("prompt") or {}
    result_document = result_obs.get("document")
    if (
        not result_obs.get("available")
        or not isinstance(result_document, dict)
        or not input_obs.get("available")
        or not prompt_obs.get("available")
        or run_meta.get("input_digest") != target.expected_input_digest
        or result_obs.get("sha256") != run_meta.get("result_sha256")
        or not _agent_receipts.matches_policy(run_meta, target.policy)
    ):
        return None
    return result_document


def _verified_succeeded_outcome(observed: dict[str, Any], target: LeafVerificationTarget) -> LeafOutcome:
    result_document = _verified_result_document(observed, target)
    if result_document is None:
        msg = (
            f"Original agent run {target.agent_run_id} succeeded without verified structured result/input/policy receipt; "
            f"inspect via `ergora run graph leaf {target.project_id} {target.agent_run_id}`"
        )
        return _reconciliation_outcome("needs_reconciliation", msg)
    summary, verdict, excerpt = _agent_receipts.extract_structured_fields(result_document, target.role)
    return LeafOutcome(
        status="succeeded",
        summary=summary or "(completed)",
        verdict=verdict,
        output_sha256=str(observed["result"]["sha256"]),
        response_excerpt=excerpt,
    )


def _verified_failed_outcome(observed: dict[str, Any], target: LeafVerificationTarget) -> LeafOutcome:
    run_meta = observed["run"]
    if run_meta.get("input_digest") != target.expected_input_digest or not _agent_receipts.matches_policy(run_meta, target.policy):
        return _reconciliation_outcome(
            "needs_reconciliation",
            f"Original agent run {target.agent_run_id} failure differs from its dispatched input or policy",
        )
    timing = observed.get("stage_timing") or {}
    terminal = timing.get("terminal_error") if timing.get("state") == "available" and timing.get("available") else None
    summary = str(run_meta.get("error") or terminal or "failed")
    routing = run_meta.get("inference_routing") or {}
    if "workspace routing discovery failed" in summary and routing.get("source") == "default-ignore-user-config":
        summary += f". {_CODEX_CONFIG_REMEDIATION}"
    summary = summary[:MAX_SUMMARY_CHARS]
    return LeafOutcome(status="failed", summary=summary, verdict=None, output_sha256=None, response_excerpt=None, error=summary)


def inspect_verified_leaf_outcome(state: State, target: LeafVerificationTarget) -> LeafOutcome:
    """Inspect an original agent run against both input/result digests and admission policy."""
    try:
        observed = agent_runs.inspect_run(state, target.project_id, target.agent_run_id)
    except (OSError, ValueError) as error:
        return _reconciliation_outcome(
            "needs_reconciliation",
            f"Original agent run {target.agent_run_id} could not be verified: {error}",
        )
    run_meta = observed.get("run") or {}
    status = str(run_meta.get("status", "unknown"))
    if status in ("preparing", "running", "unknown"):
        return _reconciliation_outcome(
            status,
            f"Original agent run {target.agent_run_id} is non-terminal (status={status}); "
            f"inspect via `ergora run graph leaf {target.project_id} {target.agent_run_id}`",
        )
    if status == "timed_out":
        inact = run_meta.get("inactivity_timeout") if type(run_meta.get("inactivity_timeout")) is int else None
        has_cap = target.policy.has_leaf_timeout_cap if target.policy is not None else False
        timeout_reason, err = _timeout_outcome_details(
            run_meta,
            inactivity_timeout=inact,
            has_leaf_timeout_cap=has_cap,
        )
        return LeafOutcome(
            status="timed_out",
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=err,
            timeout_reason=timeout_reason,
        )
    if status == "failed":
        return _verified_failed_outcome(observed, target)
    if status != "succeeded":
        err = str(run_meta.get("error") or status)
        return LeafOutcome(status=status, summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
    return _verified_succeeded_outcome(observed, target)


def outcome_from_inspected_run(
    state: State,
    project_id: str,
    agent_run_id: str,
    expected_input_digest: str,
    role: str,
) -> LeafOutcome:
    """Backward-compatible wrapper around ``inspect_verified_leaf_outcome``."""
    return inspect_verified_leaf_outcome(
        state,
        LeafVerificationTarget(project_id, agent_run_id, expected_input_digest, role),
    )


def leaf_cap_is_binding(budget: dict[str, Any], remaining: float) -> bool:
    """Return True when an explicit per-leaf hard cap is at least as tight as remaining wall budget."""
    leaf_cap = budget.get("leaf_timeout_seconds")
    return leaf_cap is not None and float(leaf_cap) <= remaining


def compute_leaf_timeouts(budget: dict[str, Any], remaining: float) -> tuple[int | None, float, int]:
    """Return ``(explicit_timeout, hard_timeout_seconds, inactivity_timeout)`` for one leaf."""
    inactivity_timeout = int(budget.get("inactivity_timeout_seconds") or profiles.DEFAULT_INACTIVITY_TIMEOUT_SECONDS)
    leaf_cap = budget.get("leaf_timeout_seconds")
    if leaf_cap is None:
        return None, remaining, inactivity_timeout
    hard_cap = min(float(leaf_cap), remaining)
    explicit_timeout = min(int(leaf_cap), max(1, int(remaining)))
    return explicit_timeout, hard_cap, inactivity_timeout


def _merge_in_flight_entries(run: dict[str, Any], new_entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    new_nodes = {entry["node"] for entry in new_entries}
    existing = [entry for entry in _store.active_in_flight_list(run) if entry.get("node") not in new_nodes]
    return [*existing, *new_entries]


def _remaining_wall_seconds(
    run: dict[str, Any],
    ctx: ExecContext,
    window_started: float | None = None,
) -> float:
    wall_seconds = float(run["config"]["budget"]["wall_seconds"])
    active_elapsed = max(0.0, measure_tick(ctx.clock) - window_started) if window_started is not None else 0.0
    live_elapsed = float(run.get("execution_elapsed_seconds", 0.0)) + active_elapsed
    remaining = wall_seconds - live_elapsed
    if "tool_clock" in run.get("admission", {}):
        remaining = min(remaining, tool_nodes.remaining_budget(run))
    return max(0.0, remaining)


def _cleanup_staged_input_dirs(staged_dirs: list[Path], run: dict[str, Any], initial_input_seq: int) -> None:
    for directory in staged_dirs:
        shutil.rmtree(directory, ignore_errors=True)
    run["input_seq"] = initial_input_seq


def _compile_leaf_tasks(
    ctx: ExecContext,
    run: dict[str, Any],
    leaves: list[dict[str, Any]],
    composition: dict[str, Any],
    limit: int,
) -> list[tuple[dict[str, Any], LeafTask, dict[str, Any] | None]]:
    tasks: list[tuple[dict[str, Any], LeafTask, dict[str, Any] | None]] = []
    rule = run["config"].get("loop", {})
    if "benchmark" in rule and run["round"] > 1:
        seed = benchmark.read_round(ctx.run_dir, run, 1)
        run["loop_feedback"].update(benchmark.seed_reference(rule, seed))
    for leaf in leaves:
        if "capability" in leaf:
            for path in leaf["depends_on"]:
                if _store.live_runner_outcome(ctx, run, path) is None:
                    producer = next(item for item in run["leaves"] if item["path"] == path)
                    _receipts.verify_leaf(ctx.state, run, producer, require_policy=True)
            tasks.append((leaf, LeafTask(b"", None), None))
            continue
        upstream, references, diagnostic = format_upstream_evidence(ctx, run, leaf, composition=composition)
        task = build_leaf_task(run, leaf, upstream=upstream, diagnostic=diagnostic)
        try:
            _check_compiled_prompt_capacity(run, composition, leaf["path"], task, limit)
        except workflow_definitions.PromptCapacityError as error:
            actual_bytes = _compiled_prompt_bytes(composition, leaf["path"], task)
            eff_limit = _effective_compiled_limit(run, leaf["path"])
            shortfall = max(0, actual_bytes - eff_limit)
            sources = ", ".join(
                f"{path} (Run {run['node_states'][path]['last_run_id']})"
                for path in leaf.get("depends_on", ())
            )
            detail = f" including upstream evidence from {sources}" if sources else ""
            raise workflow_definitions.PromptCapacityError(
                f"Autopilot leaf {leaf['path']} cannot fit its complete prompt{detail} "
                f"(compiled {actual_bytes} UTF-8 bytes > {eff_limit} limit, shortfall {shortfall} bytes): {error}"
            ) from error
        envelope = None
        if "owner_clock" in run:
            if len(references) != len(leaf.get("depends_on", ())):
                raise LeafAdmissionRejectionError(leaf["path"], "requires verified original upstream evidence")
            envelope = {
                "parent_run_id": run["run_id"],
                "instance": leaf["path"],
                "dispatch_round": run["round"],
                "inputs_extra": run["initial_context"]["extra"],
                "upstream": references,
            }
        tasks.append((leaf, task, envelope))
    return tasks


def _stage_prepared_inputs(
    ctx: ExecContext,
    run: dict[str, Any],
    tasks: list[tuple[dict[str, Any], LeafTask, dict[str, Any] | None]],
    manifest: dict[str, Any],
    window_started: float | None,
) -> tuple[list[tuple[dict[str, Any], Path, bytes, dict[str, Any], str]], float] | None:
    limit = int(run["config"]["budget"]["max_prompt_bytes"])
    initial_input_seq = int(run.get("input_seq", 0))
    staged_dirs: list[Path] = []
    prepared_items: list[tuple[dict[str, Any], Path, bytes, dict[str, Any], str]] = []
    try:
        for leaf, task, envelope in tasks:
            if _remaining_wall_seconds(run, ctx, window_started) < 1.0:
                _cleanup_staged_input_dirs(staged_dirs, run, initial_input_seq)
                return None
            input_dir = _store.allocate_input_dir(ctx.run_dir, run, leaf)
            staged_dirs.append(input_dir)
            if "capability" in leaf:
                operation_id = uuid.uuid4().hex
                prepared = tool_nodes.prepare(input_dir, tool_nodes.request(ctx.state, run, leaf, operation_id))
                prepared_items.append((leaf, input_dir, b"", prepared, operation_id))
                continue
            route = _selected_route(run, leaf["path"])
            # Antigravity's task MCP Landlock policy grants individual files in the native leaf snapshot.
            local_files = effective_leaf_mode(run["config"], leaf["path"]) == "task-mcp" and (
                route is None or route["tool"] == "antigravity-cli"
            )
            # Shared inputs recheck the run manifest before publication. A standalone copy verifies its own tree.
            checked = workflow_definitions.inspect_manifest(ctx.run_dir / "manifest", material=True) if local_files else manifest
            prepared = workflow_definitions._stage_manifest_input(
                checked,
                leaf["path"],
                task.content,
                input_dir,
                limit,
                manifest_digest=run["manifest_digest"],
                inventory_root=None if local_files else ctx.run_dir,
                leaf_envelope=envelope,
                shared_task_bytes=task.shared_size,
                operator_evidence=_scoped_evidence(run, leaf["path"]),
            )
            prepared_items.append((leaf, input_dir, task.content, prepared, uuid.uuid4().hex))
        remaining = _remaining_wall_seconds(run, ctx, window_started)
        if remaining < 1.0:
            _cleanup_staged_input_dirs(staged_dirs, run, initial_input_seq)
            return None
    except BaseException:
        _cleanup_staged_input_dirs(staged_dirs, run, initial_input_seq)
        raise
    return prepared_items, remaining


def _seal_completed_dependencies(run: dict[str, Any], leaf: dict[str, Any]) -> None:
    for dep_path in leaf.get("depends_on", ()):
        dep_state = run["node_states"].get(dep_path)
        if dep_state is not None and dep_state.get("status") == "completed":
            completed_round = int(dep_state.get("completed_round") or run["round"])
            dep_state["after_approved_round"] = max(
                int(dep_state.get("after_approved_round", 0)),
                completed_round,
            )


def _dispatch_ticket(
    run: dict[str, Any], leaf: dict[str, Any], entry: dict[str, Any], task: bytes,
) -> DispatchTicket:
    budget = run["config"]["budget"]
    mode = effective_leaf_mode(run["config"], leaf["path"])
    remaining = entry["remaining_seconds"]
    timeout, hard_timeout, inactivity = compute_leaf_timeouts(budget, remaining)
    revision = run.get("project_revision")
    workspace = run.get("workspace") if mode == "readonly-tools" else None
    return DispatchTicket(
        leaf=leaf,
        agent_run_id=entry["agent_run_id"],
        input_dir=Path(entry["input_dir"]),
        input_digest=entry["input_digest"],
        task_text=task.decode("utf-8"),
        timeout=timeout,
        hard_timeout_seconds=hard_timeout,
        inactivity_timeout=inactivity,
        mode=mode,
        routing=routing_for_leaf(run["config"]["routing"], leaf["role"], leaf_path=leaf["path"]),
        round_num=run["round"],
        project=run["project"],
        run_id=run["run_id"],
        expected_revision=revision if type(revision) is int else None,
        expected_workspace=dict(workspace) if isinstance(workspace, dict) else None,
        leaf_cap_enforced=leaf_cap_is_binding(budget, remaining),
        window_deadline=entry["window_deadline"],
        owner_manifest_digest=run["manifest_digest"] if "owner_clock" in run else None,
        leaf_skill_manifest_digest=run["manifest_digest"] if run.get("admission", {}).get("leaf_skills") else None,
    )


def _mark_reserved_leaf(run: dict[str, Any], leaf: dict[str, Any], entry: dict[str, Any], task_sha: str) -> None:
    _seal_completed_dependencies(run, leaf)
    node = run["node_states"][leaf["path"]]
    node["status"] = "dispatched"
    node["attempts"] = int(node["attempts"]) + 1
    node["last_run_id"] = entry["agent_run_id"]
    node["last_input_digest"] = entry["input_digest"]
    node["last_task_sha256"] = task_sha
    if "prompt_bytes" in entry:
        node["prompt_bytes"] = entry["prompt_bytes"]
    node["used_custom_runner"] = entry["used_custom_runner"]
    node["timeout_reason"] = None


def _book_prepared_tickets(
    ctx: ExecContext,
    run: dict[str, Any],
    prepared_items: list[tuple[dict[str, Any], Path, bytes, dict[str, Any], str]],
    remaining: float,
    window_deadline: float | None,
) -> list[DispatchTicket]:
    budget = run["config"]["budget"]
    _, hard_timeout_seconds, _ = compute_leaf_timeouts(budget, remaining)
    cap_enforced = leaf_cap_is_binding(budget, remaining)
    in_flight_entries: list[dict[str, Any]] = []
    tickets: list[DispatchTicket] = []
    dispatched_at = now()
    used_custom_runner = ctx.leaf_runner is not None
    owner_recorded = "owner_clock" in run
    booked_at = measure_tick(ctx.clock) if owner_recorded else None
    if owner_recorded:
        assert booked_at is not None
        reservation_deadline = booked_at + hard_timeout_seconds
        window_deadline = reservation_deadline if window_deadline is None else min(window_deadline, reservation_deadline)
    for leaf, input_dir, task_bytes, prepared, agent_run_id in prepared_items:
        in_flight_entries.append({
            "node": leaf["path"],
            "short_node": leaf["short_path"],
            "role": leaf["role"],
            "round": run["round"],
            "agent_run_id": agent_run_id,
            "input_digest": str(prepared["digest"]),
            "prompt_bytes": prepared["request"]["prompt_bytes"],
            "input_dir": str(input_dir),
            "dispatched_at": dispatched_at,
            "used_custom_runner": used_custom_runner and "capability" not in leaf,
            "has_leaf_timeout_cap": cap_enforced,
        })
        if owner_recorded:
            in_flight_entries[-1]["remaining_seconds"] = remaining
            in_flight_entries[-1]["window_deadline"] = window_deadline
            in_flight_entries[-1]["hard_timeout_seconds"] = hard_timeout_seconds
            in_flight_entries[-1]["owner_clock"] = run["owner_clock"]
            in_flight_entries[-1]["booked_monotonic"] = booked_at
            in_flight_entries[-1]["task_sha256"] = prepared["request"]["task_sha256"]
        _mark_reserved_leaf(run, leaf, in_flight_entries[-1], str(prepared["request"]["task_sha256"]))
        ticket_entry = {**in_flight_entries[-1], "remaining_seconds": remaining, "window_deadline": window_deadline}
        tickets.append(_dispatch_ticket(run, leaf, ticket_entry, task_bytes))
    merged_in_flight = _merge_in_flight_entries(run, in_flight_entries)
    _store.set_in_flight_leaves(run, merged_in_flight)
    active_short = [entry["short_node"] for entry in merged_in_flight]
    for ticket in tickets:
        _events.append_event(
            ctx.run_dir,
            "leaf_dispatched",
            {
                "node": ticket.leaf["path"],
                "short_node": ticket.leaf["short_path"],
                "round": ticket.round_num,
                "role": ticket.leaf["role"],
                "agent_run_id": ticket.agent_run_id,
                "input_digest": ticket.input_digest,
                "mode": ticket.mode,
                "batch_size": len(tickets),
                "active_leaves": active_short,
            },
            on_event=ctx.on_event,
        )
    _store.save_run_state(ctx.run_dir, run)
    return tickets


def _verify_frozen_flow_map_bindings(composition: dict[str, Any], leaves: list[dict[str, Any]]) -> None:
    """Match saved FlowMap declarations to the verified manifest before dispatch."""
    nodes = {node["path"]: node for node in composition["instances"]}
    producers = flow_map.flow_map_producers(nodes)
    for leaf in leaves:
        path = leaf["path"]
        frozen_leaf = nodes.get(path)
        if frozen_leaf and frozen_leaf["kind"] == "tool" and leaf.get("capability") == frozen_leaf["capability"]:
            continue
        if frozen_leaf is None or frozen_leaf["kind"] != "agent":
            raise FlowMapBlockError(
                f"Autopilot leaf {path} is not an Agent leaf in the frozen manifest",
                reason="unverified-producer",
            )
        frozen_port = frozen_leaf.get("required_flow_map")
        frozen_producer = producers.get(path)
        if (leaf.get("required_flow_map"), leaf.get("flow_map_producer")) != (frozen_port, frozen_producer):
            raise FlowMapBlockError(
                f"Autopilot leaf {path} FlowMap binding differs from the frozen manifest "
                f"(expected port {frozen_port!r}, producer {frozen_producer!r})",
                reason="unverified-producer",
            )


def _require_unsent_attempt(state: State, attempt: dict[str, Any]) -> None:
    ident = attempt.get("agent_run_id")
    if not isinstance(ident, str) or re.fullmatch(r"[a-f0-9]{32}", ident) is None:
        raise ValueError("Uncommitted Autopilot reservation lacks an original Agent ID")
    storage = state.root / "runs"
    native_paths = [storage / (ident + suffix) for suffix in ("", ".input", ".inventory.json", ".protocol", ".scope.json")]
    if agent_sources.run_id_exists(state, ident) or any(path.exists() or path.is_symlink() for path in native_paths):
        raise ValueError(f"Uncommitted Autopilot reservation {ident} already has native Agent evidence")


def _pending_ticket(
    ctx: ExecContext, run: dict[str, Any], leaf: dict[str, Any], attempt: dict[str, Any],
) -> DispatchTicket:
    _require_unsent_attempt(ctx.state, attempt)
    if attempt.get("owner_clock") != run["owner_clock"]:
        raise ValueError("Cannot recover the original Autopilot deadline outside its recorded clock domain")
    return _pending_input_ticket(ctx, run, leaf, attempt)


def _pending_input_ticket(
    ctx: ExecContext, run: dict[str, Any], leaf: dict[str, Any], attempt: dict[str, Any],
) -> DispatchTicket:
    path = Path(attempt["input_dir"])
    if path.parent != ctx.run_dir / "inputs" or attempt["role"] != leaf["role"] or attempt["round"] != run["round"]:
        raise ValueError("Uncommitted Autopilot reservation differs from its original leaf or input location")
    if "capability" in leaf:
        record = tool_nodes.original(path, attempt["input_digest"])
        if record != tool_nodes.request(ctx.state, run, leaf, attempt["agent_run_id"]) or (path / "dispatch.json").exists():
            raise ValueError("Uncommitted tool reservation differs from its original pending attempt")
        return _pending_budget_ticket(run, leaf, attempt, b"")
    prepared = workflow_definitions.inspect_input(
        path, material=True, expected_digest=attempt["input_digest"], expected_owner=str(ctx.run_dir),
    )
    request = prepared["request"]
    if (
        request["preview_sha256"] != run["preview_sha256"]
        or request["instance"] != leaf["path"] or prepared.get("leaf_envelope") is None
        or request["task_sha256"] != attempt.get("task_sha256")
    ):
        raise ValueError("Uncommitted Autopilot reservation differs from its original prepared input")
    _, task = _agent_receipts.read_bound_leaf_task(prepared, run, leaf, run["round"], ctx.run_dir)
    return _pending_budget_ticket(run, leaf, attempt, task)


def _pending_budget_ticket(run: dict[str, Any], leaf: dict[str, Any], attempt: dict[str, Any], task: bytes) -> DispatchTicket:
    remaining = attempt.get("remaining_seconds")
    deadline = attempt.get("window_deadline")
    booked = attempt.get("booked_monotonic")
    if (
        not isinstance(remaining, int | float) or not isinstance(deadline, int | float)
        or not isinstance(booked, int | float) or any(type(item) is bool for item in (remaining, deadline, booked))
        or remaining <= 0 or deadline <= booked
        or remaining > float(run["config"]["budget"]["wall_seconds"]) - run["execution_elapsed_seconds"]
    ):
        raise ValueError("Uncommitted Autopilot reservation lacks its original bounded deadline")
    ticket = _dispatch_ticket(run, leaf, attempt, task)
    if (
        deadline > booked + ticket.hard_timeout_seconds or ticket.hard_timeout_seconds != attempt["hard_timeout_seconds"]
        or ticket.leaf_cap_enforced is not attempt["has_leaf_timeout_cap"]
    ):
        raise ValueError("Uncommitted Autopilot reservation differs from its original budget policy")
    return ticket


def _verify_pending_projection(
    run: dict[str, Any], leaves: list[dict[str, Any]], pending: _owner_receipts.PendingReservation,
) -> None:
    expected = {**run, "node_states": {path: dict(node) for path, node in run["node_states"].items()}}
    _checkpoints.sync_cursor(expected)
    input_seq = run["input_seq"]
    for leaf, attempt in zip(leaves, pending.attempts, strict=True):
        if run["node_states"][leaf["path"]]["status"] != "pending" or attempt["round"] != run["round"]:
            raise ValueError("Uncommitted Autopilot reservation does not extend the original pending leaves")
        name = Path(attempt["input_dir"]).name
        sequence = re.match(r"s([0-9]+)-r", name)
        if sequence is None or int(sequence[1]) <= input_seq:
            raise ValueError("Uncommitted Autopilot reservation differs from its original input order")
        input_seq = int(sequence[1])
        _mark_reserved_leaf(expected, leaf, attempt, attempt["task_sha256"])
    expected["input_seq"] = input_seq
    _store.set_in_flight_leaves(expected, _merge_in_flight_entries(run, pending.attempts))
    if any(
        pending.snapshot[key] != expected[key]
        for key in ("cursor", "input_seq", "node_states", "in_flight", "in_flight_leaves")
    ):
        raise ValueError("Uncommitted Autopilot reservation changes state outside its original leaf batch")


def discard_uncommitted_backfill_locked(ctx: ExecContext, run: dict[str, Any]) -> None:
    pending = _owner_receipts.pending_reservation(ctx.run_dir, run)
    if pending is None:
        return
    leaves_by_path = {leaf["path"]: leaf for leaf in run["leaves"]}
    leaves: list[dict[str, Any]] = []
    for attempt in pending.attempts:
        _require_unsent_attempt(ctx.state, attempt)
        leaf = leaves_by_path.get(attempt["node"])
        if leaf is None:
            raise ValueError("Uncommitted Autopilot backfill references an unknown leaf")
        leaves.append(leaf)
    _verify_pending_projection(run, leaves, pending)
    _owner_receipts.discard_backfill(pending)


def _recover_reservation_locked(
    ctx: ExecContext, run: dict[str, Any], leaves: list[dict[str, Any]], pending: _owner_receipts.PendingReservation,
) -> list[DispatchTicket]:
    if [item["node"] for item in pending.attempts] != [leaf["path"] for leaf in leaves]:
        raise ValueError("Uncommitted Autopilot reservations differ from the original ready leaf batch")
    tickets = [
        _pending_ticket(ctx, run, leaf, attempt)
        for leaf, attempt in zip(leaves, pending.attempts, strict=True)
    ]
    _verify_pending_projection(run, leaves, pending)
    verify_run_binding(ctx.state, run)
    _owner_receipts.require_clock(run.get("owner_clock"))
    if _store.read_stop_reason(ctx.run_dir, run) is not None:
        raise ValueError("Cannot recover a stopped original Autopilot reservation")
    started = measure_tick(ctx.clock)
    for ticket, attempt in zip(tickets, pending.attempts, strict=True):
        if started < attempt["booked_monotonic"] or _ticket_at_launch(ticket, started) is None:
            raise ValueError("The original Autopilot reservation deadline expired or its clock changed")
    _store.recommit_run_reservation(ctx.run_dir, pending)
    return tickets


def prepare_tickets_locked(
    ctx: ExecContext,
    run: dict[str, Any],
    leaves: list[dict[str, Any]],
    *,
    verify_leaves: Callable[[dict[str, Any], dict[str, Any], list[dict[str, Any]]], list[dict[str, Any]]],
    window_started: float | None = None,
) -> list[DispatchTicket] | None:
    """Persist durable pre-dispatch identity under .state.lock for one or more independent leaves."""
    tool_nodes.verify_open_round(ctx.run_dir, run)
    if _remaining_wall_seconds(run, ctx, window_started) < 1.0:
        return None
    owner_recorded = "owner_clock" in run
    if owner_recorded:
        _require_owner_dispatch(ctx, run)
    verify_run_binding(ctx.state, run)
    manifest_dir = ctx.run_dir / "manifest"
    manifest = workflow_definitions.inspect_manifest(manifest_dir, material=True, include_inventory=True)
    if manifest["digest"] != run["manifest_digest"] or manifest.get("owner_run_id") != (
        run["run_id"] if owner_recorded else None
    ):
        raise ValueError("Frozen Autopilot manifest differs from the original admission")
    _store.verify_leaf_skill_bindings(manifest, run)
    verified_leaves = verify_leaves(manifest, run, leaves)
    composition = manifest["composition"]
    _verify_frozen_flow_map_bindings(composition, leaves)
    leaves = verified_leaves
    for leaf in leaves:
        if "capability" not in leaf:
            agent_runs.check_restricted_permissions(leaf["permissions"], effective_leaf_mode(run["config"], leaf["path"]))
    pending = _owner_receipts.pending_reservation(ctx.run_dir, run) if owner_recorded else None
    if pending is not None:
        if window_started is not None:
            raise ValueError("Cannot recover an uncommitted Autopilot backfill inside an active window")
        return _recover_reservation_locked(ctx, run, leaves, pending)
    limit = int(run["config"]["budget"]["max_prompt_bytes"])
    tasks = _compile_leaf_tasks(ctx, run, leaves, composition, limit)
    staged = _stage_prepared_inputs(ctx, run, tasks, manifest, window_started)
    if staged is None:
        return None
    prepared_items, remaining = staged
    window_deadline = (
        window_started + float(run["config"]["budget"]["wall_seconds"]) - float(run["execution_elapsed_seconds"])
        if window_started is not None else None
    )
    if "tool_clock" in run["admission"] or (window_deadline is None and run["admission"].get("leaf_skills")):
        window_deadline = measure_tick(ctx.clock) + remaining
    return _book_prepared_tickets(ctx, run, prepared_items, remaining, window_deadline)


def _require_owner_dispatch(ctx: ExecContext, run: dict[str, Any]) -> None:
    if ctx.leaf_runner is not None or ctx.clock is not None:
        raise ValueError("Owner-backed dispatch requires its native runner and clock")
    _owner_receipts.require_clock(run.get("owner_clock"))


def _start_heartbeat_worker(
    ctx: ExecContext,
    ticket: DispatchTicket,
    started: float,
    stop_fn: Callable[[], bool],
) -> tuple[threading.Event, threading.Thread | None]:
    done = threading.Event()
    interval = (
        DEFAULT_HEARTBEAT_INTERVAL_SECONDS
        if ctx.heartbeat_interval_seconds is None
        else float(ctx.heartbeat_interval_seconds)
    )
    if interval <= 0:
        return done, None

    def _beat() -> None:
        while not done.wait(timeout=interval):
            if stop_fn():
                return
            elapsed = round(max(0.0, measure_tick(ctx.clock) - started), 2)
            _events.append_event(
                ctx.run_dir,
                "leaf_heartbeat",
                {
                    "node": ticket.leaf["path"],
                    "short_node": ticket.leaf["short_path"],
                    "round": ticket.round_num,
                    "agent_run_id": ticket.agent_run_id,
                    "elapsed_seconds": elapsed,
                    "inactivity_timeout_seconds": ticket.inactivity_timeout,
                    "hard_timeout_seconds": round(ticket.hard_timeout_seconds, 2),
                },
                on_event=ctx.on_event,
            )

    worker = threading.Thread(target=_beat, name=f"ergora-hb-{ticket.agent_run_id[:8]}", daemon=True)
    worker.start()
    return done, worker


def _invoke_custom_runner(
    ctx: ExecContext,
    ticket: DispatchTicket,
    stop_fn: Callable[[], bool],
) -> LeafOutcome:
    assert ctx.leaf_runner is not None
    try:
        result_doc = ctx.leaf_runner({
            "run_id": ticket.run_id,
            "agent_run_id": ticket.agent_run_id,
            "round": ticket.round_num,
            "project": ticket.project,
            "leaf": ticket.leaf,
            "input_dir": ticket.input_dir,
            "input_digest": ticket.input_digest,
            "task_text": ticket.task_text,
            "timeout": ticket.timeout,
            "hard_timeout_seconds": ticket.hard_timeout_seconds,
            "inactivity_timeout": ticket.inactivity_timeout,
            "mode": ticket.mode,
            "expected_revision": ticket.expected_revision,
            "expected_workspace": ticket.expected_workspace,
            "routing": ticket.routing,
            "stop_requested": stop_fn,
        })
    except (OSError, ValueError, RuntimeError) as error:
        result_doc = {"status": "failed", "error": str(error)}
    outcome = outcome_from_custom_runner(
        result_doc,
        ticket.leaf["role"],
        inactivity_timeout=ticket.inactivity_timeout,
        explicit_timeout=ticket.timeout,
        has_leaf_timeout_cap=ticket.leaf_cap_enforced,
    )
    if outcome.status == "succeeded":
        _store.remember_runner_outcome(ctx, ticket, outcome)
    return outcome


def _invoke_agent_backend(
    ctx: ExecContext,
    ticket: DispatchTicket,
    stop_fn: Callable[[], bool],
) -> LeafOutcome:
    extra_kwargs: dict[str, Any] = {}
    if ticket.mode == "readonly-tools":
        if ticket.expected_workspace is None:
            err = "Read-only tools leaf dispatch requires a pinned workspace identity"
            return LeafOutcome(status="failed", summary=err, verdict=None, output_sha256=None, response_excerpt=None, error=err)
        extra_kwargs["expected_workspace"] = ticket.expected_workspace
    deadline = time.monotonic() + ticket.hard_timeout_seconds
    if ctx.clock is None and ticket.window_deadline is not None:
        deadline = min(deadline, ticket.window_deadline)
    try:
        _owner_receipts.require_ticket(ctx.run_dir, ticket)
        result_doc = agent_runs.run_input(
            ctx.state,
            ticket.project,
            ticket.input_dir,
            timeout=ticket.timeout,
            inactivity_timeout=ticket.inactivity_timeout,
            backend=ticket.routing["backend"],
            model=ticket.routing["model"],
            effort=ticket.routing["effort"],
            reason=ticket.routing["backend_reason"],
            codex_config=ticket.routing["codex_config"],
            mode=ticket.mode,
            use_project_bindings=ticket.routing["use_project_bindings"],
            routing_profile=ticket.routing["routing_profile"],
            allow_provider_switch=ticket.routing["allow_provider_switch"],
            input_digest=ticket.input_digest,
            run_id=ticket.agent_run_id,
            expected_revision=ticket.expected_revision,
            stop_requested=stop_fn,
            deadline=deadline,
            **extra_kwargs,
        )
    except (OSError, ValueError, RuntimeError) as error:
        return LeafOutcome(
            status="failed",
            summary=str(error),
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=str(error),
        )
    status = str(result_doc.get("status", "failed"))
    if status == "timed_out":
        timeout_reason, err = _timeout_outcome_details(
            result_doc,
            inactivity_timeout=ticket.inactivity_timeout,
            explicit_timeout=ticket.timeout,
            has_leaf_timeout_cap=ticket.leaf_cap_enforced,
        )
        return LeafOutcome(
            status="timed_out",
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            error=err,
            timeout_reason=timeout_reason,
        )
    has_failed_timing = status == "failed" and isinstance(result_doc.get("stage_timing_sha256"), str)
    if status != "succeeded" and not has_failed_timing:
        err = str(result_doc.get("error") or status)
        return LeafOutcome(
            status=status,
            summary=err,
            verdict=None,
            output_sha256=None,
            response_excerpt=None,
            needs_reconciliation=status in ("preparing", "running", "unknown"),
            error=err,
        )
    return inspect_verified_leaf_outcome(
        ctx.state,
        LeafVerificationTarget(
            project_id=ticket.project,
            agent_run_id=ticket.agent_run_id,
            expected_input_digest=ticket.input_digest,
            role=ticket.leaf["role"],
            policy=RunVerificationPolicy(
                mode=ticket.mode,
                expected_workspace=ticket.expected_workspace,
                has_leaf_timeout_cap=ticket.leaf_cap_enforced,
            ),
        ),
    )


def _ticket_at_launch(ticket: DispatchTicket, started: float) -> DispatchTicket | None:
    if ticket.window_deadline is None:
        return ticket
    remaining = ticket.window_deadline - started
    if remaining <= 0:
        return None
    if remaining >= ticket.hard_timeout_seconds:
        return ticket
    timeout = min(ticket.timeout, max(1, int(remaining))) if ticket.timeout is not None else None
    return replace(ticket, timeout=timeout, hard_timeout_seconds=remaining, leaf_cap_enforced=False)


def _verify_launch_skills(ctx: ExecContext, ticket: DispatchTicket, stop_requested: Callable[[], bool]) -> None:
    if ticket.leaf_skill_manifest_digest is not None and not stop_requested():
        checked = workflow_definitions.inspect_manifest(ctx.run_dir / "manifest")
        if checked["digest"] != ticket.leaf_skill_manifest_digest:
            raise ValueError("Frozen shared Skill manifest differs from admission at launch")


def execute_dispatch_unlocked(
    ctx: ExecContext,
    ticket: DispatchTicket,
    *,
    abort_event: threading.Event | None = None,
) -> tuple[LeafOutcome, float]:
    """Run one pre-dispatched leaf OUTSIDE .state.lock so STOP and checkpoint edits never block."""

    def stop_fn() -> bool:
        return _store.stop_flag_present(ctx.run_dir) or (abort_event is not None and abort_event.is_set())

    try:
        _verify_launch_skills(ctx, ticket, stop_fn)
    except (OSError, ValueError) as error:
        return LeafOutcome(status="failed", summary=str(error), verdict=None, output_sha256=None,
                           response_excerpt=None, error=str(error)), 0.0
    if stop_fn():
        return (
            LeafOutcome(
                status="cancelled",
                summary="stopped before leaf dispatch",
                verdict=None,
                output_sha256=None,
                response_excerpt=None,
                error="stopped before leaf dispatch",
            ),
            0.0,
        )
    started = measure_tick(ctx.clock)
    current_ticket = _ticket_at_launch(ticket, started)
    if current_ticket is None:
        error = "Autopilot execution wall_seconds budget exhausted before leaf launch"
        return LeafOutcome(status="timed_out", summary=error, verdict=None, output_sha256=None,
                           response_excerpt=None, error=error, timeout_reason="wall_timeout"), 0.0
    hb_done, hb_worker = _start_heartbeat_worker(ctx, current_ticket, started, stop_fn)
    try:
        outcome = (
            tool_nodes.execute(ctx, current_ticket, stop_fn) if "capability" in current_ticket.leaf else
            _invoke_custom_runner(ctx, current_ticket, stop_fn)
            if ctx.leaf_runner is not None
            else _invoke_agent_backend(ctx, current_ticket, stop_fn)
        )
    finally:
        hb_done.set()
        if hb_worker is not None:
            hb_worker.join(timeout=1.0)
    elapsed = max(0.0, measure_tick(ctx.clock) - started)
    return outcome, elapsed
