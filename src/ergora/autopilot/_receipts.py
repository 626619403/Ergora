"""Read original Agent receipts and derive verdicts bound to the frozen leaf input."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ergora.agents import native_sources
from ergora.agents import runs as agent_runs
from ergora.autopilot import tool_nodes
from ergora.autopilot._types import (
    APPROVE_TOKENS,
    MAX_RESPONSE_EXCERPT_CHARS,
    MAX_SUMMARY_CHARS,
    REQUEST_CHANGES_TOKENS,
    RunVerificationPolicy,
)
from ergora.definitions import workflows as workflow_definitions
from ergora.storage.assets import parse_json, read_regular_bytes
from ergora.storage.state import State

_AGENT_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_MAX_RESULT_BYTES = 8_388_608


class ReceiptVerificationError(ValueError):
    """A completed leaf lacks its matching original receipt."""

    def __init__(self, leaf_path: str, reason: str) -> None:
        self.leaf_path = leaf_path
        self.reason = reason
        super().__init__(f"Leaf {leaf_path} {reason}")


@dataclass(frozen=True)
class VerifiedLeafReceipt:
    receipt: dict[str, Any]
    document: dict[str, Any]
    supplied_input: dict[str, Any]
    task: bytes
    dispatch_round: int


def response_text(document: dict[str, Any]) -> str | None:
    artifacts = document.get("artifacts")
    response = artifacts.get("response") if isinstance(artifacts, dict) else None
    return response if isinstance(response, str) and response.strip() not in ("", "null") else None


def classify_verdict_token(raw_value: Any) -> str | None:
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    token = raw_value.strip().lower()
    if token in REQUEST_CHANGES_TOKENS:
        return "request-changes"
    if token in APPROVE_TOKENS:
        return "approve"
    return None


def extract_dict_fields(document: dict[str, Any]) -> tuple[str, str | None, str | None]:
    summary = next(
        (
            str(document[k]).strip()[:MAX_SUMMARY_CHARS]
            for k in ("summary", "response", "message", "conclusion", "report")
            if isinstance(document.get(k), str) and document[k].strip()
        ),
        "",
    )
    resp = response_text(document)
    response_excerpt = resp.strip() if resp is not None else None
    if response_excerpt is not None and len(response_excerpt) > MAX_RESPONSE_EXCERPT_CHARS:
        notice = f"\n[Response excerpt. Original length {len(response_excerpt)} characters.]"
        response_excerpt = response_excerpt[:MAX_RESPONSE_EXCERPT_CHARS - len(notice)] + notice
    if not summary:
        summary = (response_excerpt or json.dumps(document, sort_keys=True, ensure_ascii=False))[:MAX_SUMMARY_CHARS]
    verdict = next(
        (v for k in ("decision", "verdict", "review_verdict") if (v := classify_verdict_token(document.get(k))) is not None),
        None,
    )
    return summary, verdict, response_excerpt


def extract_structured_fields(document: Any, role: str) -> tuple[str, str | None, str | None]:
    if isinstance(document, dict):
        summary, verdict, response_excerpt = extract_dict_fields(document)
    elif isinstance(document, str) and document.strip():
        summary = document.strip()[:MAX_SUMMARY_CHARS]
        verdict = None
        response_excerpt = summary[:MAX_RESPONSE_EXCERPT_CHARS]
    else:
        summary, verdict, response_excerpt = "", None, None
    if verdict is None and role == "reviewer":
        verdict = "unknown"
    return summary, verdict, response_excerpt


def effective_leaf_mode(config: dict[str, Any], leaf_path: str) -> str:
    """Return the explicit mode for this instance, inheriting the run mode when omitted."""
    override = config.get("routing", {}).get("node_overrides", {}).get(leaf_path)
    if isinstance(override, dict) and isinstance(override.get("mode"), str):
        return override["mode"]
    return str(config["mode"])


def uses_scoped_rendering(run: dict) -> bool:
    return workflow_definitions.uses_scoped_rendering(run.get("render_policy"), latest=workflow_definitions.RENDER_POLICY_V3)


def scoped_evidence(run: dict[str, Any], leaf_path: str) -> tuple[workflow_definitions.OperatorEvidence, ...]:
    if (
        not uses_scoped_rendering(run)
        or effective_leaf_mode(run["config"], leaf_path) != "task-mcp"
    ):
        return ()
    return tuple(
        workflow_definitions.OperatorEvidence.from_snapshot(item)
        for item in run["initial_context"].get("evidence_files", ())
    )


def verify_operator_evidence(run: dict[str, Any], request: dict[str, Any], leaf_path: str | None = None) -> None:
    target = leaf_path if leaf_path is not None else str(request.get("instance") or "")
    expected = workflow_definitions.operator_evidence_index(scoped_evidence(run, target))
    if request.get("operator_evidence", []) != expected:
        raise ReceiptVerificationError(target, "sealed operator evidence differs from the original Autopilot run")


def task_header(run: dict[str, Any], leaf: dict[str, Any], dispatch_round: int) -> list[str]:
    run_line = f"Autopilot Run: {run['run_id']} (round {dispatch_round}/{run['config']['budget']['max_rounds']})"
    lines = [f"Target Leaf: {leaf['path']} (role={leaf['role']})"]
    if uses_scoped_rendering(run) and len(run["leaves"]) > 1:
        lines.append(workflow_definitions.LEAF_SCOPE_NOTE.removesuffix("\n"))
    if run.get("render_policy") == workflow_definitions.RENDER_POLICY_V3:
        lines.append(run_line)
    else:
        lines = [run_line, f"Project: {run['project']}", *lines]
    return lines


def read_bound_leaf_task(supplied: dict, run: dict, leaf: dict, dispatch_round: Any) -> tuple[int, bytes]:
    """Read the authenticated task and bind its original parent, instance and dispatch round."""
    path = leaf["path"]
    request = supplied["request"]
    verify_operator_evidence(run, request, path)
    try:
        task = read_regular_bytes(
            Path(supplied["path"]) / "task.txt", max_bytes=request["max_prompt_bytes"], reject_symlink_ancestors=True,
        )
    except (FileNotFoundError, ValueError) as error:
        raise ReceiptVerificationError(path, f"original frozen task could not be read: {error}") from error
    if hashlib.sha256(task).hexdigest() != request["task_sha256"]:
        raise ReceiptVerificationError(path, "frozen task SHA-256 mismatch")
    envelope = supplied.get("leaf_envelope")
    if "owner_clock" in run:
        if not isinstance(envelope, dict) or (envelope["parent_run_id"], envelope["instance"], envelope["dispatch_round"]) != (
            run["run_id"], path, dispatch_round,
        ):
            raise ReceiptVerificationError(path, "frozen input differs from its original owner, instance or dispatch round")
    elif envelope is not None:
        raise ReceiptVerificationError(path, "owner-bound input requires its original owner receipts")
    elif dispatch_round is None:
        # Early receipts can identify their round in the frozen task alone.
        match = re.search(rb" \(round ([0-9]{1,9})/[0-9]+\)$", task.partition(b"\n")[0])
        dispatch_round = int(match[1]) if match else None
    if type(dispatch_round) is not int or not 1 <= dispatch_round <= run["round"]:
        raise ReceiptVerificationError(path, "has no valid original dispatch round")
    header = ("\n".join(task_header(run, leaf, dispatch_round)) + "\n").encode("utf-8")
    shared_size = request.get("shared_task_bytes")
    if (shared_size is not None) != (run.get("render_policy") == workflow_definitions.RENDER_POLICY_V3):
        raise ReceiptVerificationError(path, "frozen input differs from its original render policy")
    project_matches = shared_size is None or task.startswith(f"Project: {run['project']}\n".encode())
    if not project_matches or not task.startswith(header, shared_size or 0):
        raise ReceiptVerificationError(path, "frozen task differs from its Autopilot parent, instance or dispatch round")
    return dispatch_round, task


def _result_document(state: State, run_id: str, digest: str, path: str) -> tuple[int, dict[str, Any]]:
    try:
        raw = read_regular_bytes(
            state.root / "runs" / run_id / "result.json", max_bytes=_MAX_RESULT_BYTES, reject_symlink_ancestors=True,
        )
    except FileNotFoundError as error:
        raise ReceiptVerificationError(path, f"original result receipt is missing (result.json does not exist for {run_id})") from error
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ReceiptVerificationError(path, f"result receipt SHA-256 mismatch on disk for {run_id}")
    document = parse_json(raw.decode("utf-8"), "Original Agent result", finite=True, bounded=True)
    if not isinstance(document, dict):
        raise ReceiptVerificationError(path, "result receipt must decode to a JSON object")
    return len(raw), document


def _verified_input(observed: dict, run: dict, leaf: dict, node: dict) -> dict:
    path = leaf["path"]
    original = observed["run"]
    for name in ("input", "prompt", "result"):
        observation = observed[name]
        if not observation.get("available"):
            reason = observation.get("error", "unavailable")
            if observation.get("state") == "unknown":
                raise OSError(f"Leaf {path} original {name} could not be read: {reason}")
            raise ReceiptVerificationError(path, f"failed independent agent_runs.inspect_run verification of {name}: {reason}")
    supplied = observed["input"]
    request = supplied["request"]
    instance = next((item for item in supplied["composition"]["instances"] if item["path"] == path), {})
    if (
        original.get("id") != node["last_run_id"] or original.get("project") != run["project"]
        or original.get("status") != "succeeded" or original.get("role") != leaf["role"]
        or original.get("input_digest") != node["last_input_digest"] or supplied["digest"] != node["last_input_digest"]
        or original.get("result_sha256") != node["output_sha256"] or observed["result"]["sha256"] != node["output_sha256"]
        or request.get("instance") != path or request.get("preview_sha256") != run["preview_sha256"]
        or instance.get("kind") != "agent" or instance.get("ref") != leaf["ref"]
    ):
        raise ReceiptVerificationError(path, f"failed independent agent_runs.inspect_run verification ({node['last_run_id']})")
    return supplied


def matches_policy(run_meta: dict[str, Any], policy: RunVerificationPolicy | None) -> bool:
    if policy is None:
        return True
    observed_policy = run_meta.get("policy")
    if isinstance(observed_policy, dict):
        if policy.mode is not None and observed_policy.get("mode") != policy.mode:
            return False
        return not (
            policy.mode == "readonly-tools"
            and observed_policy.get("workspace") != policy.expected_workspace
        )
    return policy.mode != "readonly-tools"


def _verify_provenance(original: dict, run: dict, path: str, required: bool) -> None:
    required = required or "owner_clock" in run or uses_scoped_rendering(run)
    mode = effective_leaf_mode(run["config"], path)
    expected_ws = run.get("workspace") if mode == "readonly-tools" else None
    policy = RunVerificationPolicy(mode=mode, expected_workspace=expected_ws)
    missing_policy = (required or "policy" in original) and not isinstance(original.get("policy"), dict)
    if missing_policy or not matches_policy(original, policy):
        raise ReceiptVerificationError(path, "original Agent policy differs from the admitted mode or workspace")
    revision = run.get("project_revision")
    if required or (revision is not None and "project_revision" in original):
        observed = original.get("project_revision")
        if observed != revision or (required and type(observed) is not int):
            raise ReceiptVerificationError(path, "original Agent project revision differs from admission")


def _inspect_original(state: State, project: str, run_id: str, path: str) -> dict:
    try:
        return agent_runs.inspect_run(state, project, run_id)
    except (native_sources.RunNotFound, native_sources.ArtifactIdentityError, FileNotFoundError) as error:
        raise ReceiptVerificationError(path, f"original Agent receipt could not be verified: {error}") from error
    except ValueError as error:
        # The native reader reports a mismatched record kind as an ordinary ValueError.
        if native_sources.record(state, project, run_id).get("kind") != "composition-agent-run":
            raise ReceiptVerificationError(path, "original record is not a composition Agent run") from error
        raise


def verify_leaf(state: State, run: dict, leaf: dict, *, require_policy: bool = False) -> VerifiedLeafReceipt:
    """Verify a leaf against its original result bytes and independently inspected frozen input."""
    path = leaf["path"]
    node = run["node_states"].get(path)
    if not isinstance(node, dict) or node.get("status") != "completed":
        raise ReceiptVerificationError(path, "is missing its completed leaf receipt")
    run_id = node.get("last_run_id")
    if not isinstance(run_id, str) or not _AGENT_RUN_ID.fullmatch(run_id):
        raise ReceiptVerificationError(path, "has missing or invalid agent_run_id")
    for field in ("last_input_digest", "output_sha256"):
        if not isinstance(node.get(field), str) or not _SHA256.fullmatch(node[field]):
            raise ReceiptVerificationError(path, f"has missing or invalid {field}")
    if "capability" in leaf:
        try:
            record, result = tool_nodes.inspect(state, run, leaf, node["tool_attempt"])
            document = tool_nodes.document(record, result)
            digest = native_sources.sha(document)
            if node["tool_attempt"]["agent_run_id"] != run_id or node["tool_attempt"]["input_digest"] != node["last_input_digest"] or digest != node["output_sha256"]:
                raise ValueError("Tool receipt differs from its original attempt")
        except (KeyError, ValueError, OSError) as error:
            raise ReceiptVerificationError(path, str(error)) from error
        receipt = {"node": path, "short_node": leaf["short_path"], "role": "tool", "agent_run_id": run_id,
                   "input_digest": node["last_input_digest"], "result_sha256": digest, "verdict": None,
                   "summary": document["summary"], "verified": True, "capability": leaf["capability"]}
        return VerifiedLeafReceipt(receipt, document, {"request": {"task_sha256": node["last_input_digest"]},
                                   "leaf_envelope": {"upstream": record["upstream"]}}, b"", record["round"])
    try:
        size, document = _result_document(state, run_id, node["output_sha256"], path)
    except ReceiptVerificationError:
        raise
    except (ValueError, RecursionError, FileNotFoundError) as error:
        raise ReceiptVerificationError(path, f"original Agent receipt could not be verified: {error}") from error
    observed = _inspect_original(state, run["project"], run_id, path)
    supplied = _verified_input(observed, run, leaf, node)
    _verify_provenance(observed["run"], run, path, require_policy)
    summary, verdict, _ = extract_structured_fields(document, leaf["role"])
    if node.get("verdict") != verdict:
        raise ReceiptVerificationError(path, f"recorded verdict {node.get('verdict')!r} differs from on-disk result verdict {verdict!r}")
    dispatch_round, task = read_bound_leaf_task(supplied, run, leaf, node.get("completed_round"))
    binding = observed["run"].get("binding") or {}
    receipt = {
        "node": path, "short_node": leaf["short_path"], "role": leaf["role"], "agent_ref": dict(leaf["ref"]),
        "agent_run_id": run_id, "input_digest": supplied["digest"], "prompt_sha256": observed["prompt"]["sha256"],
        "result_sha256": observed["result"]["sha256"], "result_bytes": size, "result_relpath": f"runs/{run_id}/result.json",
        "backend": binding.get("tool"), "model": binding.get("model"), "verdict": verdict, "summary": summary or "(completed)",
        "verified": True,
    }
    return VerifiedLeafReceipt(receipt, document, supplied, task, dispatch_round)


def review_row(receipt: dict, leaf: dict) -> dict[str, Any]:
    return {
        "node": receipt["short_node"], "verdict": receipt["verdict"],
        "review_requirement": leaf.get("review_requirement", "required"),
    }


@dataclass(frozen=True)
class SpecialistSelection:
    allowed_optional_paths: set[str]
    min_specialists: int
    selected_groups: set[str]
    skipped_groups: set[str]
    skipped_paths: set[str]


def _authoritative_required_paths(
    coverage: dict[str, Any],
    manifest_agents: dict[str, dict[str, Any]],
) -> set[str]:
    required: set[str] = {
        path for path, inst in manifest_agents.items() if inst.get("role") == "reviewer"
    }
    for entry in coverage.get("required_leaves") or ():
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            required.add(entry["path"])
    for key in ("probe_leaf", "design_leaf", "review_leaf"):
        entry = coverage.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            required.add(entry["path"])
    return required


def _authoritative_optional_groups(
    coverage: dict[str, Any],
    manifest_agents: dict[str, dict[str, Any]],
    run_id: str,
) -> tuple[dict[str, str], int]:
    optional_groups = coverage.get("optional_domain_groups")
    if not isinstance(optional_groups, dict) or not optional_groups:
        raise ValueError(f"Autopilot run {run_id} authoritative coverage lacks optional_domain_groups")
    min_specialists = coverage.get("min_specialists")
    if type(min_specialists) is not int or not (1 <= min_specialists <= len(optional_groups)):
        raise ValueError(f"Autopilot run {run_id} authoritative coverage has invalid min_specialists")
    required_paths = _authoritative_required_paths(coverage, manifest_agents)
    group_to_leaf: dict[str, str] = {}
    for group_id, spec in optional_groups.items():
        if not isinstance(group_id, str) or not isinstance(spec, dict) or not isinstance(spec.get("leaf_path"), str):
            raise ValueError(f"Autopilot run {run_id} authoritative coverage has malformed optional group {group_id!r}")
        leaf_path = spec["leaf_path"]
        if leaf_path not in manifest_agents or leaf_path in required_paths:
            raise ValueError(f"Autopilot run {run_id} authoritative optional group points to invalid leaf: {leaf_path!r}")
        group_to_leaf[group_id] = leaf_path
    return group_to_leaf, min_specialists


def _resolve_specialist_selection(
    raw_groups: Any,
    auth_coverage: dict[str, Any],
    manifest_agents: dict[str, dict[str, Any]],
    run_id: str,
) -> SpecialistSelection:
    group_to_leaf, min_specialists = _authoritative_optional_groups(
        auth_coverage, manifest_agents, run_id
    )
    if not isinstance(raw_groups, list) or not raw_groups:
        raise ValueError(f"Autopilot run {run_id} config.specialist_groups must be a non-empty list")
    selected: set[str] = set()
    for entry in raw_groups:
        if not isinstance(entry, str) or entry not in group_to_leaf or entry in selected:
            raise ValueError(
                f"Autopilot run {run_id} config.specialist_groups contains invalid or duplicate group: {entry!r}"
            )
        selected.add(entry)
    if len(selected) < min_specialists:
        raise ValueError(
            f"Autopilot run {run_id} selects {len(selected)} specialist group(s), "
            f"below authoritative minimum {min_specialists}"
        )
    allowed_optional_paths = set(group_to_leaf.values())
    skipped_groups = set(group_to_leaf) - selected
    skipped_paths = {group_to_leaf[group] for group in skipped_groups}
    if len(allowed_optional_paths - skipped_paths) < min_specialists:
        raise ValueError(
            f"Autopilot run {run_id} leaves fewer active specialists than authoritative minimum {min_specialists}"
        )
    return SpecialistSelection(
        allowed_optional_paths=allowed_optional_paths,
        min_specialists=min_specialists,
        selected_groups=selected,
        skipped_groups=skipped_groups,
        skipped_paths=skipped_paths,
    )


def historical_selection(run: dict, manifest_agents: dict, manifest_root: dict) -> SpecialistSelection:
    """Identify exactly which optional leaves an original full manifest allowed a run to omit."""
    run_id = run["run_id"]
    workflow_meta = run.get("workflow")
    declared_preset = workflow_meta.get("preset") if isinstance(workflow_meta, dict) else None
    if declared_preset is not None and not isinstance(declared_preset, str):
        raise ValueError(f"Autopilot run {run_id} has invalid workflow.preset metadata")
    auth_coverage = workflow_definitions.preset_coverage_for_root(
        manifest_root, preset_id=declared_preset, include_historical=True,
    )
    if not isinstance(auth_coverage, dict) or auth_coverage.get("kind") != "specialist-fanout":
        raise ValueError(
            f"Autopilot run {run_id} declares specialist_groups outside an authoritative specialist-fanout preset"
        )

    return _resolve_specialist_selection(run["config"]["specialist_groups"], auth_coverage, manifest_agents, run_id)
