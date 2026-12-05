"""Milestone cadence and public evaluation suite rules for RSI."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ergora.definitions import bundles, workflows
from ergora.improvement import evaluation, retrospectives
from ergora.storage.assets import canonical_json_bytes, check_input_path, fsync_directory, write_immutable_record
from ergora.storage.state import State, file_lock

RsiTrigger = Literal["per_deliverable_milestone"]

PROPOSER_INACTIVITY_SECONDS = 300


@dataclass(frozen=True)
class RsiCadencePolicy:
    """Bounded cadence and evaluation suite rules for RSI retrospectives."""

    trigger: RsiTrigger = "per_deliverable_milestone"
    max_reviews_per_milestone: int = 1
    require_disjoint_repositories: bool = True

    def __post_init__(self) -> None:
        if self.trigger != "per_deliverable_milestone":
            raise ValueError(f"Unsupported RSI trigger mode: {self.trigger!r}")
        if (
            not isinstance(self.max_reviews_per_milestone, int)
            or isinstance(self.max_reviews_per_milestone, bool)
            or self.max_reviews_per_milestone < 1
        ):
            raise ValueError("max_reviews_per_milestone must be an integer >= 1")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "trigger": self.trigger,
            "max_reviews_per_milestone": self.max_reviews_per_milestone,
            "require_disjoint_repositories": self.require_disjoint_repositories,
        }


def check_milestone_rsi_admission(
    milestone_id: str,
    *,
    completed_milestones: Sequence[str],
    recorded_reviews: Sequence[Mapping[str, Any]],
    policy: RsiCadencePolicy | None = None,
) -> dict[str, Any]:
    """Authorize at most ``policy.max_reviews_per_milestone`` RSI reviews for a completed milestone."""
    active_policy = policy or RsiCadencePolicy()
    if not isinstance(milestone_id, str) or not milestone_id.strip():
        raise ValueError("milestone_id must be a non-empty string")
    clean_id = milestone_id.strip()
    completed_set = {item.strip() for item in completed_milestones if isinstance(item, str) and item.strip()}
    prior = sum(
        1
        for row in recorded_reviews
        if isinstance(row.get("milestone_id"), str) and row["milestone_id"].strip() == clean_id
    )
    if clean_id not in completed_set:
        return {
            "admitted": False,
            "milestone_id": clean_id,
            "prior_reviews": prior,
            "reason": f"Milestone {clean_id!r} is not marked completed; RSI runs only after deliverable completion",
        }
    if prior >= active_policy.max_reviews_per_milestone:
        return {
            "admitted": False,
            "milestone_id": clean_id,
            "prior_reviews": prior,
            "reason": (
                f"Milestone {clean_id!r} already reached its RSI cadence cap "
                f"({prior}/{active_policy.max_reviews_per_milestone})"
            ),
        }
    return {
        "admitted": True,
        "milestone_id": clean_id,
        "prior_reviews": prior,
        "policy": active_policy.to_dict(),
        "reason": f"Admitted RSI review #{prior + 1} for completed milestone {clean_id!r}",
    }


def _canonical_input_key(case_input: Any) -> str:
    try:
        return evaluation.case_input_sha256(case_input)
    except ValueError as error:
        raise ValueError(f"Evaluation case input contains non-finite numeric value: {error}") from None


def _extract_case_identity(
    case: Any,
    seen_ids: set[str],
    valid_splits: frozenset[str],
    *,
    require_repo: bool,
) -> tuple[str, str, str | None, str]:
    if not isinstance(case, Mapping):
        raise ValueError("Each evaluation case must be a mapping")
    raw_id = case.get("id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError(f"Evaluation case id must be a non-empty string: {raw_id!r}")
    case_id = raw_id.strip()
    if case_id in seen_ids:
        raise ValueError(f"Duplicate evaluation case id: {case_id!r}")
    raw_split = case.get("split")
    if not isinstance(raw_split, str) or raw_split.strip() not in valid_splits:
        raise ValueError(f"Case {case_id!r} has invalid split {raw_split!r}")
    split = raw_split.strip()
    if "input" not in case:
        raise ValueError(f"Case {case_id!r} is missing required 'input' field")
    seen_ids.add(case_id)

    raw_lin = case.get("lineage")
    if not isinstance(raw_lin, str) or not raw_lin.strip():
        raise ValueError(f"Case {case_id!r} is missing required non-empty string 'lineage': {raw_lin!r}")
    lineage = raw_lin.strip()

    case_input = case["input"]
    repo: str | None = None
    if isinstance(case_input, Mapping) and "repo" in case_input and case_input["repo"] is not None:
        raw_repo = case_input["repo"]
        if not isinstance(raw_repo, str) or not raw_repo.strip():
            raise ValueError(f"Case {case_id!r} has malformed input.repo: {raw_repo!r}")
        repo = raw_repo.strip().lower()
    elif require_repo:
        raise ValueError(f"Case {case_id!r} is missing required non-empty input.repo for disjoint public suites")

    return split, _canonical_input_key(case_input), repo, lineage


def validate_disjoint_public_suite(
    manifest: Mapping[str, Any],
    *,
    policy: RsiCadencePolicy | None = None,
) -> dict[str, Any]:
    """Verify public RSI evaluation cases are strictly disjoint by input, repository, and lineage."""
    active_policy = policy or RsiCadencePolicy()
    raw_cases = manifest.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError("Evaluation manifest must contain a non-empty cases list")

    valid_splits = frozenset({"train", "validation", "holdout"})
    split_inputs: dict[str, set[str]] = {name: set() for name in valid_splits}
    split_repos: dict[str, set[str]] = {name: set() for name in valid_splits}
    split_lineages: dict[str, set[str]] = {name: set() for name in valid_splits}
    split_counts: dict[str, int] = {name: 0 for name in valid_splits}
    seen_ids: set[str] = set()

    for case in raw_cases:
        split, input_key, repo, lineage = _extract_case_identity(
            case,
            seen_ids,
            valid_splits,
            require_repo=active_policy.require_disjoint_repositories,
        )
        split_counts[split] += 1
        split_inputs[split].add(input_key)
        if repo is not None:
            split_repos[split].add(repo)
        if lineage is not None:
            split_lineages[split].add(lineage)

    for left, right in (("train", "validation"), ("train", "holdout"), ("validation", "holdout")):
        if split_inputs[left] & split_inputs[right]:
            raise ValueError(f"Public RSI suite leaks identical case inputs across {left}/{right}")
        if active_policy.require_disjoint_repositories and (split_repos[left] & split_repos[right]):
            overlap = sorted(split_repos[left] & split_repos[right])
            raise ValueError(f"Public RSI suite leaks repositories across {left}/{right}: {overlap}")
        if split_lineages[left] & split_lineages[right]:
            overlap = sorted(split_lineages[left] & split_lineages[right])
            raise ValueError(f"Public RSI suite leaks lineages across {left}/{right}: {overlap}")

    missing_splits = [name for name, count in split_counts.items() if count == 0]
    if missing_splits:
        raise ValueError(f"Public RSI suite is missing required splits: {missing_splits}")

    return {
        "valid": True,
        "total_cases": len(seen_ids),
        "split_counts": split_counts,
        "repositories_by_split": {k: sorted(v) for k, v in split_repos.items()},
    }


@dataclass
class ObserverBudget:
    """A single active-time and provider-token allowance shared by observation and both replays."""

    deadline: float
    tokens: int

    @classmethod
    def from_task(cls, wall_seconds, tokens, wall_share, cost_share):
        for share in (wall_share, cost_share):
            if type(share) not in (int, float) or not 0 < share <= 1:
                raise ValueError("Explicit wall and cost shares must be greater than zero and at most one")
        if type(tokens) is not int or tokens <= 0:
            raise ValueError("Original provider token cost is incomplete")
        if type(wall_seconds) not in (int, float) or not math.isfinite(wall_seconds) or wall_seconds <= 0:
            raise ValueError("Original task wall time is incomplete")
        budget = cls(time.monotonic() + wall_seconds * wall_share, int(tokens * cost_share))
        budget.remaining()
        return budget

    def remaining(self) -> float:
        seconds = self.deadline - time.monotonic()
        if seconds <= 0 or self.tokens <= 0:
            raise ValueError("Retrospective wall or cost cap exhausted")
        return seconds

    def reserve(self, tokens: int):
        self.remaining()
        if not 0 < tokens <= self.tokens:
            raise ValueError("Retrospective cost cap cannot fund the frozen replay leaf allowance")
        self.tokens -= tokens
        return ObserverBudget(self.deadline, tokens)

    def invoke(self, send, request: dict) -> dict:
        # The trusted data-only transport owns metering and enforces the total request cap.
        reply = send({**request, "max_total_tokens": self.tokens, "timeout_seconds": self.remaining()})
        if not isinstance(reply, dict) or set(reply) != {"response", "tokens"} or type(reply["tokens"]) is not int:
            raise ValueError("Incomplete data-only service cost receipt")
        if not 0 < reply["tokens"] <= self.tokens or not isinstance(reply["response"], dict):
            raise ValueError("Invalid data-only service response or token cost")
        self.tokens -= reply["tokens"]
        if time.monotonic() >= self.deadline:
            raise ValueError("Retrospective wall or cost cap exhausted")
        return reply["response"]


def _suite(path, digest=None):
    identity, spec = evaluation.workflow_suite(path, digest)
    validate_disjoint_public_suite(spec)
    return identity, spec


def _observer_rows(owner: Path) -> list[dict]:
    ledger = owner / "observer-results.jsonl"
    if not ledger.exists():
        return []
    with ledger.open("rb") as stream:
        return [bundles.parse_json(line.decode(), "Observer result") for line in stream]


def _finish_append(state: State, owner: Path) -> dict | None:
    """Complete the single committed selection even after a short append or a lost reply."""
    pending = owner / "pending.json"
    if not pending.exists():
        return
    intent = json.loads(pending.read_bytes())
    row = intent["row"]
    if row["verdict"] == "promote" and "frozen_incumbent" not in row:
        # Selection is committed by the ledger. Finish the immutable import first, including on recovery.
        ref = row["selected_digest"]
        library = workflows.library(state.root)
        existing = library.lookup(row["workflow"], row["version"])
        if existing is not None and existing["digest"] != ref:
            row.update(verdict="no-change", reason="Immutable workflow version already has different content",
                       selected_digest=row["snapshot"])
            del row["version"]
        else:
            staged = workflows.library(owner / (row["proposal"] + "-replay") / "assets")
            bundle = staged.get(row["workflow"], row["version"])
            library.import_bundle(Path(bundle["path"]), expected_digest=ref)
    _confirm_replay_selection(owner, row)
    data = canonical_json_bytes(row) + b"\n"
    with (owner / "observer-results.jsonl").open("a+b") as stream:
        if os.fstat(stream.fileno()).st_nlink != 1 or stream.seek(0, os.SEEK_END) < intent["offset"]:
            raise ValueError("Observer ledger changed since the publication receipt")
        stream.seek(intent["offset"])
        tail = stream.read()
        if not data.startswith(tail) or stream.tell() != intent["offset"] + len(tail):
            raise ValueError("Observer ledger differs from the committed publication receipt")
        stream.write(data[len(tail):])
        stream.flush()
        os.fsync(stream.fileno())
    fsync_directory(owner)
    pending.unlink()
    fsync_directory(owner)
    return row


def _record(state: State, owner: Path, row: dict, budget: ObserverBudget | None = None) -> dict:
    ledger = owner / "observer-results.jsonl"
    offset = ledger.stat().st_size if ledger.exists() else 0
    def commit():
        write_immutable_record(owner / "pending.json", {"offset": offset, "row": row})
    if row["verdict"] == "promote":
        # Bind the durable selection to the incumbent under the ordinary immutable library writer lock.
        assert budget is not None
        try:
            with file_lock(state.root / ".workflow-definitions.lock", timeout=budget.remaining()):
                selected = _best(state, owner, row)
                if selected != row["snapshot"]:
                    row["selected_digest"] = selected
                    raise ValueError("Incumbent changed before publication")
                budget.remaining()
                commit()
        except (ValueError, BlockingIOError) as error:
            row.update(verdict="no-change", selected_digest=_best(state, owner, row),
                       reason=str(error))
            del row["version"]
            row.pop("replay_selection", None)
            commit()
    else:
        commit()
    result = _finish_append(state, owner)
    assert result is not None
    return result


def _confirm_replay_selection(owner: Path, row: dict) -> None:
    if row["verdict"] != "promote" or "frozen_incumbent" not in row:
        return
    if not re.fullmatch("[a-f0-9]{64}", row["proposal"]):
        raise ValueError("Invalid archived replay proposal")
    # The selected topology and its benchmark grant belong to the original run.
    path = owner / (row["proposal"] + "-replay") / "candidate-manifest"
    checked = workflows.inspect_manifest(check_input_path(path, owner))
    root = checked["manifest"]["root"]
    if (row.get("replay_selection") != {"path": path.relative_to(owner).as_posix(), "sha256": checked["digest"]}
            or root["id"] != row["workflow"] or root["version"] != row["version"] or root["digest"] != row["selected_digest"]):
        raise ValueError("Selected replay manifest differs from its archived benchmark revision")


def _best(state: State, owner: Path, selection: dict) -> str:
    workflow = selection["workflow"]
    for row in reversed(_observer_rows(owner)):
        if row["workflow"] == workflow and row["verdict"] == "promote":
            if "frozen_incumbent" in row:
                _confirm_replay_selection(owner, row)
                return row["selected_digest"]
            return workflows.library(state.root).get(workflow, row["version"])["digest"]
    installed = [d for d in workflows.library(state.root).documents() if d["definition"]["id"] == workflow]
    if not installed:
        if selection.get("frozen_incumbent") == selection["snapshot"]:
            return selection["snapshot"]
        raise ValueError("Workflow has no installed incumbent")
    return max(installed, key=lambda d: tuple(map(int, d["definition"]["version"].split("."))))["digest"]


def _receipt(run, snapshot, suite, workflow, selected) -> dict:
    return {"milestone_id": run, "run": run, "snapshot": snapshot, "suite": suite, "workflow": workflow,
            "proposal": None, "patch": None, "baseline_replay": None, "candidate_replay": None, "deltas": None,
            "selected_digest": selected, "verdict": "no-change"}


def _owner(state, project):
    state.project(project)
    owner = state.root / "retrospectives" / hashlib.sha256(project.encode()).hexdigest()
    check_input_path(owner / "observer-results.jsonl", state.root)
    owner.mkdir(mode=0o700, parents=True, exist_ok=True)
    return owner


def observe(state: State, project: str, run: str, snapshot: str, suite: Path, *, wall_share: float, cost_share: float,
            read, send) -> dict:
    owner = _owner(state, project)
    attempt = owner / hashlib.sha256(run.encode()).hexdigest()
    with file_lock(owner / ".lock"):
        _finish_append(state, owner)
        rows = _observer_rows(owner)
        prior = next((r for r in rows if r["run"] == run), None)
        if prior:
            _confirm_replay_selection(owner, prior)
            return prior
        proposal_file = attempt / "proposal.json"
        if proposal_file.exists():
            result = json.loads(proposal_file.read_bytes())
            write_immutable_record(owner / (result["proposal"] + ".json"), result)
            return result
        reservation = attempt / "reservation.json"
        if reservation.exists():
            original = json.loads(reservation.read_bytes())
            original["selected_digest"] = _best(state, owner, original)
            return _record(state, owner, {**original, "reason": "Reserved observer invocation has no confirmed reply"})
        row = _receipt(run, snapshot, None, None, snapshot)
        try:
            started = time.monotonic()
            row["suite"] = evaluation.workflow_suite_digest(suite)
            suite_digest, spec = _suite(suite, row["suite"])
            row["workflow"] = spec["workflow"]
            telemetry, checked = retrospectives.observer_source(state, project, run, snapshot, spec, read)
            if "frozen_incumbent" in telemetry:
                row["frozen_incumbent"] = snapshot
            selected = _best(state, owner, row)
            row["selected_digest"] = selected
            if selected != snapshot:
                raise ValueError("Stale selected workflow head")
            admission = check_milestone_rsi_admission(run, completed_milestones=[telemetry["run"]], recorded_reviews=rows)
            if not admission["admitted"]:
                raise ValueError(admission["reason"])
            # Only metered Agent calls fund data-only inference. A Job contributes no allowance.
            tokens = telemetry.get("agent_tokens", telemetry["tokens"])
            budget = ObserverBudget.from_task(telemetry["wall_seconds"], tokens, wall_share, cost_share)
            budget.deadline = started + telemetry["wall_seconds"] * wall_share
            budget.remaining()
            source = Path(telemetry["manifest"])
            files = retrospectives.read_baseline_files(source, checked["inventory"])
            request = {"operation": "observe", "run": run, "snapshot": snapshot, "telemetry": {
                       k: v for k, v in telemetry.items() if k != "manifest"}, "files": files, "history": rows,
                       "editable_text": spec["editable_text"], "optional_nodes": spec["optional_nodes"],
                       "response_contract": {"run": run, "snapshot": snapshot, "patch":
                           "null, {path,before,after}, or {operation:add|remove,optional_node}"}}
            if len(canonical_json_bytes(request)) > retrospectives.RESULT_LIMIT:
                raise ValueError("Complete observer input exceeds capacity")
            if attempt.exists():
                raise ValueError("Previous reserved observer invocation has no confirmed reply")
            _suite(suite, suite_digest)
            if _best(state, owner, row) != snapshot:
                raise ValueError("Incumbent changed during observer admission")
            attempt.mkdir()
            write_immutable_record(reservation, row)
            fsync_directory(owner)
            response = budget.invoke(send, request)
            if (set(response) != {"run", "snapshot", "patch"} or response["run"] != run or response["snapshot"] != snapshot):
                raise ValueError("Observer response differs from its run, snapshot or patch contract")
            budget.remaining()
            patch = response["patch"]
            if patch is None:
                raise ValueError("Observer proposed no change")
            if not isinstance(patch, dict):
                raise ValueError("Observer must return at most one patch")
            row["patch"] = hashlib.sha256(canonical_json_bytes(patch)).hexdigest()
            with tempfile.TemporaryDirectory(dir=attempt) as temp:
                candidate = retrospectives.observer_candidate(state, source, Path(temp) / "assets", patch, spec)
            document = {"project": project, "run": run, "snapshot": snapshot, "suite": suite_digest, "patch": patch,
                        "telemetry": hashlib.sha256(canonical_json_bytes(telemetry)).hexdigest(),
                        "candidate": candidate["manifest"]["root"], "tokens": budget.tokens}
            if "frozen_incumbent" in row:
                document["frozen_incumbent"] = snapshot
            _suite(suite, suite_digest)
            if hashlib.sha256(canonical_json_bytes(read(state, project, run, snapshot))).hexdigest() != document["telemetry"]:
                raise ValueError("Original run telemetry changed during observation")
            document["seconds"] = budget.remaining()
            sha = hashlib.sha256(canonical_json_bytes(document)).hexdigest()
            result = {"proposal": sha, **document}
            write_immutable_record(proposal_file, result)
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
            return _record(state, owner, {**row, "reason": str(error)})
        write_immutable_record(owner / (sha + ".json"), result)
        return result


def verify(state: State, project: str, proposal: str, suite: Path, expected_best: str, *, read, replay) -> dict:
    if not re.fullmatch("[a-f0-9]{64}", proposal):
        raise ValueError("Invalid observer proposal digest")
    owner = _owner(state, project)
    with file_lock(owner / ".lock"):
        _finish_append(state, owner)
        rows = _observer_rows(owner)
        document = json.loads((owner / (proposal + ".json")).read_bytes())
        if (document.pop("proposal") != proposal or document["project"] != project
                or hashlib.sha256(canonical_json_bytes(document)).hexdigest() != proposal):
            raise ValueError("Proposal differs from the original reserved response")
        run, snapshot = document["run"], document["snapshot"]
        prior = next((r for r in rows if r["run"] == run), None)
        if prior:
            _confirm_replay_selection(owner, prior)
            return prior
        workflow = document["candidate"]["id"]
        row = _receipt(run, snapshot, document["suite"], workflow, snapshot)
        if "frozen_incumbent" in document:
            row["frozen_incumbent"] = snapshot
        selected = _best(state, owner, row)
        row.update(selected_digest=selected, proposal=proposal, patch=hashlib.sha256(canonical_json_bytes(document["patch"])).hexdigest())
        scratch = owner / (proposal + "-replay")
        budget = ObserverBudget(time.monotonic() + document["seconds"], document["tokens"])
        try:
            if expected_best != selected or snapshot != selected:
                raise ValueError("Stale expected incumbent")
            _, spec = _suite(suite, document["suite"])
            telemetry, _ = retrospectives.observer_source(state, project, run, snapshot, spec, read)
            if hashlib.sha256(canonical_json_bytes(telemetry)).hexdigest() != document["telemetry"]:
                raise ValueError("Original run telemetry changed after observation")
            if scratch.exists():
                raise ValueError("Original replay reservation ended without a committed selection")
            scratch.mkdir()
            fsync_directory(owner)
            source = Path(telemetry["manifest"])
            candidate = retrospectives.observer_candidate(state, source, scratch / "assets", document["patch"], spec)
            if candidate["manifest"]["root"] != document["candidate"]:
                raise ValueError("Candidate differs from the original atomic patch")
            limits = {"max_prompt_bytes": telemetry["max_prompt_bytes"], "max_concurrency": telemetry["max_concurrency"],
                      "max_leaf_tokens": spec["max_leaf_tokens"], "endpoint": spec["replay_endpoint"]}
            results = []
            for label, manifest in (("baseline", source), ("candidate", Path(candidate["path"]))):
                _suite(suite, document["suite"])
                result = evaluation.workflow_replay(manifest, spec, scratch / label, replay, budget, limits,
                                                    tool_attempts=telemetry["attempts"])
                results.append(result)
                row[label + "_replay"] = {"sha256": result["ref"], "path": str(Path(result["path"]).relative_to(owner))}
                if not result["complete"]:
                    raise ValueError(result["reason"] or "Incomplete replay")
            _suite(suite, document["suite"])
            baseline, candidate_result = results
            promote, reason, deltas = evaluation.workflow_verdict(baseline["metrics"], candidate_result["metrics"], spec)
            if baseline["reason"] or candidate_result["reason"]:
                promote, reason = False, baseline["reason"] or candidate_result["reason"]
            elif any(new < old - spec["score_tolerance"] for old, new in
                     zip(baseline["scores"], candidate_result["scores"], strict=True)):
                promote, reason = False, "End-to-end case quality regressed"
            row.update(reason=reason, deltas=deltas)
            if promote:
                budget.remaining()
                ref = document["candidate"]
                evaluation.confirm_workflow_replay(baseline, spec, snapshot)
                evaluation.confirm_workflow_replay(candidate_result, spec, ref["digest"])
                if workflows.inspect_manifest(Path(candidate["path"]))["digest"] != candidate["digest"]:
                    raise ValueError("Replayed candidate manifest changed before publication")
                if hashlib.sha256(canonical_json_bytes(read(state, project, run, snapshot))).hexdigest() != document["telemetry"]:
                    raise ValueError("Source telemetry changed during replay")
                _suite(suite, document["suite"])
                budget.remaining()
                row.update(verdict="promote", selected_digest=ref["digest"], version=ref["version"])
                if "frozen_incumbent" in row:
                    row["replay_selection"] = {"path": Path(candidate["path"]).relative_to(owner).as_posix(),
                                               "sha256": candidate["digest"]}
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
            row.update(reason=str(error))
        return _record(state, owner, row, budget)
