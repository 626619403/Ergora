"""Tests for milestone-gated RSI and repository-disjoint public evaluation."""

from __future__ import annotations

import math

import pytest

from ergora.improvement.rsi_policy import (
    RsiCadencePolicy,
    check_milestone_rsi_admission,
    validate_disjoint_public_suite,
)


class TestMilestoneRsiGate:
    def test_default_policy_is_one_review_per_milestone(self) -> None:
        policy = RsiCadencePolicy()
        assert policy.trigger == "per_deliverable_milestone"
        assert policy.max_reviews_per_milestone == 1

    def test_strips_whitespace_and_tracks_prior_reviews_even_when_incomplete(self) -> None:
        pending = check_milestone_rsi_admission(
            " M2 ",
            completed_milestones=["M1"],
            recorded_reviews=[{"milestone_id": "M2", "run_id": "prior-0"}],
        )
        assert pending["admitted"] is False
        assert pending["milestone_id"] == "M2"
        assert pending["prior_reviews"] == 1

        first = check_milestone_rsi_admission(
            " M1 ",
            completed_milestones=["M1"],
            recorded_reviews=[],
        )
        assert first["admitted"] is True
        assert first["prior_reviews"] == 0

        second = check_milestone_rsi_admission(
            "M1",
            completed_milestones=["M1"],
            recorded_reviews=[{"milestone_id": " M1 ", "run_id": "rsi-1"}],
        )
        assert second["admitted"] is False
        assert "cadence cap" in second["reason"]


class TestDisjointPublicSuite:
    def test_accepts_repo_disjoint_three_split_suite(self) -> None:
        manifest = {
            "cases": [
                {"id": "tr-1", "split": "train", "lineage": "click-1", "input": {"repo": "pallets/click", "n": 1}},
                {
                    "id": "va-1",
                    "split": "validation",
                    "lineage": "itsd-1",
                    "input": {"repo": "pallets/itsdangerous", "n": 2},
                },
                {"id": "ho-1", "split": "holdout", "lineage": "pkg-1", "input": {"repo": "pypa/packaging", "n": 3}},
            ]
        }
        report = validate_disjoint_public_suite(manifest)
        assert report["valid"] is True
        assert report["total_cases"] == 3
        assert report["repositories_by_split"] == {
            "train": ["pallets/click"],
            "validation": ["pallets/itsdangerous"],
            "holdout": ["pypa/packaging"],
        }

    def test_rejects_identical_inputs_missing_repo_and_missing_or_bad_lineage(self) -> None:
        same_input = {
            "cases": [
                {"id": "tr-1", "split": "train", "lineage": "l1", "input": {"k": 1, "a": "x"}},
                {"id": "va-1", "split": "validation", "lineage": "l2", "input": {"a": "y", "k": 2}},
                {"id": "ho-1", "split": "holdout", "lineage": "l3", "input": {"a": "x", "k": 1.0}},
            ]
        }
        relaxed = RsiCadencePolicy(require_disjoint_repositories=False)
        with pytest.raises(ValueError, match="leaks identical case inputs across train/holdout"):
            validate_disjoint_public_suite(same_input, policy=relaxed)

        missing_repo = {
            "cases": [
                {"id": "tr-1", "split": "train", "lineage": "l1", "input": {"text": "a"}},
                {"id": "va-1", "split": "validation", "lineage": "l2", "input": {"repo": "pallets/itsdangerous"}},
                {"id": "ho-1", "split": "holdout", "lineage": "l3", "input": {"repo": "pypa/packaging"}},
            ]
        }
        with pytest.raises(ValueError, match="missing required non-empty input.repo"):
            validate_disjoint_public_suite(missing_repo)

        for bad_case in (
            {"id": "tr-1", "split": "train", "input": {"repo": "pallets/click"}},
            {"id": "tr-1", "split": "train", "lineage": None, "input": {"repo": "pallets/click"}},
            {"id": "tr-1", "split": "train", "lineage": 123, "input": {"repo": "pallets/click"}},
        ):
            manifest = {
                "cases": [
                    bad_case,
                    {"id": "va-1", "split": "validation", "lineage": "l2", "input": {"repo": "pallets/itsdangerous"}},
                    {"id": "ho-1", "split": "holdout", "lineage": "l3", "input": {"repo": "pypa/packaging"}},
                ]
            }
            with pytest.raises(ValueError, match="missing required non-empty string 'lineage'"):
                validate_disjoint_public_suite(manifest)

        non_string_id = {
            "cases": [
                {"id": None, "split": "train", "lineage": "l1", "input": {"repo": "pallets/click"}},
                {"id": "va-1", "split": "validation", "lineage": "l2", "input": {"repo": "pallets/itsdangerous"}},
                {"id": "ho-1", "split": "holdout", "lineage": "l3", "input": {"repo": "pypa/packaging"}},
            ]
        }
        with pytest.raises(ValueError, match="id must be a non-empty string"):
            validate_disjoint_public_suite(non_string_id)

        nan_input = {
            "cases": [
                {"id": "tr-1", "split": "train", "lineage": "l1", "input": {"repo": "pallets/click", "v": math.nan}},
                {"id": "va-1", "split": "validation", "lineage": "l2", "input": {"repo": "pallets/itsdangerous"}},
                {"id": "ho-1", "split": "holdout", "lineage": "l3", "input": {"repo": "pypa/packaging"}},
            ]
        }
        with pytest.raises(ValueError, match="non-finite numeric value"):
            validate_disjoint_public_suite(nan_input)

    def test_rejects_cross_split_repo_and_lineage_leakage(self) -> None:
        leaked_repo = {
            "cases": [
                {"id": "tr-1", "split": "train", "lineage": "l1", "input": {"repo": "pallets/click", "i": 1}},
                {"id": "va-1", "split": "validation", "lineage": "l2", "input": {"repo": "pallets/click", "i": 2}},
                {"id": "ho-1", "split": "holdout", "lineage": "l3", "input": {"repo": "pypa/packaging", "i": 3}},
            ]
        }
        with pytest.raises(ValueError, match="leaks repositories across train/validation"):
            validate_disjoint_public_suite(leaked_repo)

        leaked_lineage = {
            "cases": [
                {"id": "tr-1", "split": "train", "lineage": "shared-bug", "input": {"repo": "pallets/click", "i": 1}},
                {
                    "id": "va-1",
                    "split": "validation",
                    "lineage": "l2",
                    "input": {"repo": "pallets/itsdangerous", "i": 2},
                },
                {
                    "id": "ho-1",
                    "split": "holdout",
                    "lineage": "shared-bug",
                    "input": {"repo": "pypa/packaging", "i": 3},
                },
            ]
        }
        with pytest.raises(ValueError, match="leaks lineages across train/holdout"):
            validate_disjoint_public_suite(leaked_lineage)


def test_settled_verification_binds_proposal_suite_and_expected_best(tmp_path, monkeypatch):
    import hashlib
    from unittest.mock import Mock

    from ergora.improvement import rsi_policy
    from ergora.storage.assets import canonical_json_bytes, write_immutable_record
    from ergora.storage.state import State

    state = State(tmp_path / "state")
    suite = tmp_path / "suite.json"
    suite.write_bytes(b"{}")
    snapshot = "a" * 64
    stale = "b" * 64
    monkeypatch.setattr(rsi_policy, "_owner", lambda *args: tmp_path)
    monkeypatch.setattr(rsi_policy, "_best", lambda *args: snapshot)
    def proposal_for(text):
        document = {"project": "demo", "run": "run-1", "snapshot": snapshot,
                    "suite": hashlib.sha256(suite.read_bytes()).hexdigest(), "tokens": 100, "seconds": 30,
                    "candidate": {"id": "summary", "version": "1.0.1", "digest": hashlib.sha256(text.encode()).hexdigest()},
                    "patch": {"path": "instructions.md", "before": "rule", "after": text}}
        proposal = hashlib.sha256(canonical_json_bytes(document)).hexdigest()
        write_immutable_record(tmp_path / (proposal + ".json"), {**document, "proposal": proposal})
        return proposal
    proposal = proposal_for("first")
    other = proposal_for("second")
    unused = Mock(side_effect=AssertionError("Unexpected replay or telemetry read"))
    def verify(identity, expected):
        return rsi_policy.verify(state, "demo", identity, suite, expected, read=unused, replay=unused)
    ledger = tmp_path / "observer-results.jsonl"
    suite.unlink()
    with pytest.raises(ValueError, match="Cannot identify verification suite"):
        verify(proposal, stale)
    assert not ledger.exists()
    suite.write_bytes(b"{}")
    settled = verify(proposal, stale)
    original = ledger.read_bytes()
    assert settled["verdict"] == "no-change" and "Stale" in settled["reason"]
    assert verify(proposal, stale) == settled
    assert len(original.splitlines()) == 1 and ledger.read_bytes() == original
    for identity, expected in ((other, stale), (proposal, snapshot), (proposal, None)):
        with pytest.raises(ValueError, match="conflict"):
            verify(identity, expected)
        assert ledger.read_bytes() == original
    suite.write_bytes(b"{}\n")
    with pytest.raises(ValueError, match="conflict"):
        verify(proposal, stale)
    assert ledger.read_bytes() == original


def test_retrospective_budget_checks_the_same_clock_before_and_after_send(monkeypatch):
    from ergora.improvement import rsi_policy

    clock = [100.0]
    monkeypatch.setattr(rsi_policy.time, "monotonic", lambda: clock[0])
    budget = rsi_policy.ObserverBudget.from_task(10, 200, 0.2, 0.25)
    calls = []
    def send(request):
        calls.append((request["timeout_seconds"], request["max_total_tokens"]))
        clock[0] += 3
        return {"tokens": 10, "response": {}}
    for _ in range(2):
        with pytest.raises(ValueError, match="wall or cost cap"):
            budget.invoke(send, {})
    assert calls == [(2.0, 50)]


@pytest.mark.parametrize(("delta", "promote"), [
    ({"score": .1}, True), ({"score": .1, "cost": 1}, False), ({"score": .1, "latency": 1}, False),
    ({"score": -.1, "nodes": -1}, False), ({"latency": -.5}, True),
    ({"nodes": -1, "prompt_bytes": 1}, False), ({"nodes": 1, "latency": -.5}, False),
    ({"latency": -.1}, False), ({"nodes": -1, "score": -.001}, True),
])
def test_workflow_ratchet_uses_frozen_equivalence_and_pareto_ties(delta, promote):
    from ergora.improvement import evaluation

    base = dict(score=.5, cost=10, latency=2, prompt_bytes=100, nodes=2)
    candidate = {k: v + delta.get(k, 0) for k, v in base.items()}
    assert evaluation.workflow_verdict(base, candidate, {"score_tolerance": .01, "latency_tolerance_seconds": .2})[0] == promote


@pytest.mark.parametrize("defect", ["none", "duplicate", "missing", "unknown", "cross-split", "same-input",
                                    "swapped", "repo-leak", "lineage-leak", "port-leak", "wrong-lineage", "unpinned-model",
                                    "extra-quality-port", "mixed-quality-ports"])
def test_paired_suite_admission(tmp_path, defect):
    import hashlib
    import json
    from pathlib import Path

    from ergora.improvement import evaluation

    cases, pairs = [], []
    for split in ("train", "validation", "holdout"):
        pair = []
        for action in ("intervene", "preserve"):
            name = split + "-" + action
            cases.append({"id": name, "split": split, "lineage": split, "input": {"repo": split, "task": name},
                          "required": {"approval": True}, "quality": {"answer": {"summary": action}}})
            pair.append(name)
        pairs.append(pair)
    if defect == "duplicate":
        pairs.append(pairs[0])
    elif defect == "missing":
        pairs.pop()
    elif defect == "unknown":
        pairs[0][0] = "unknown"
    elif defect == "cross-split":
        pairs[0][0], pairs[1][0] = pairs[1][0], pairs[0][0]
    elif defect == "same-input":
        cases[0]["input"]["task"] = cases[1]["input"]["task"]
    elif defect == "swapped":
        pairs[0].reverse()
    elif defect == "repo-leak":
        cases[-1]["input"]["repo"] = "TRAIN"
    elif defect == "lineage-leak":
        cases[-1]["lineage"] = "train"
    elif defect == "port-leak":
        cases[0]["input"]["ports"] = cases[-1]["input"]["ports"] = {"task": "same"}
    elif defect == "extra-quality-port":
        cases[0]["quality"]["proposal"] = cases[0]["quality"]["answer"]
    elif defect == "mixed-quality-ports":
        cases[0]["quality"]["proposal"] = cases[0]["quality"].pop("answer")
    elif defect == "wrong-lineage":
        cases[0]["lineage"] = "other"
    suite = tmp_path / "suite.json"
    spec = dict(format="workflow-replay", cases=cases, pairs=pairs, score_tolerance=0, latency_tolerance_seconds=3,
                model_revision="" if defect == "unpinned-model" else "model-1",
                max_leaf_tokens=100, evaluator_sha256=hashlib.sha256(Path(evaluation.__file__).read_bytes()).hexdigest())
    suite.write_text(json.dumps(spec))
    if defect == "none":
        assert evaluation.workflow_suite(suite)[1] == spec
    else:
        with pytest.raises(ValueError):
            evaluation.workflow_suite(suite)


@pytest.mark.parametrize("repeat_latency,eligible", [(None, False), (9, False), (3, True)])
def test_latency_only_promotion_needs_matched_repeat(repeat_latency, eligible):
    from ergora.improvement import evaluation

    def arm(latency):
        return {"metrics": dict(score=1, cost=10, latency=latency, nodes=2, prompt_bytes=100),
                "failed": [], "required_failures": [], "hits": ["fault"], "false_alarms": []}
    spec = {"pairs": [["fault", "control"]], "score_tolerance": 0, "latency_tolerance_seconds": 2}
    arms = {"baseline": arm(10), "candidate": arm(5)}
    if repeat_latency is not None:
        arms["baseline"]["repeat"] = arm(10)
        arms["candidate"]["repeat"] = arm(repeat_latency)
    assert evaluation.assess_ablation(spec, arms, [])["eligible"] is eligible
    missing = evaluation.assess_ablation(spec, arms, [{"section": "Evidence"}])
    assert not missing["eligible"] and not missing["complete"]
    assert missing["units"][0]["verdict"] == "inconclusive"


@pytest.mark.parametrize("latency,valid", [
    (0.0, True), (0, True), (0.015, True),
    (-0.001, False), (float("nan"), False), (float("inf"), False), (False, False), (None, False),
])
def test_case_measurement_accepts_subtick_zero_latency_and_rejects_invalid_timing(latency, valid):
    from ergora.improvement import evaluation

    observation = {
        "status": "completed",
        "leaves": {
            "root/produce": {"prompt_bytes": 120, "tokens": 10, "result": {"summary": "preserve"}},
            "root/review": {"prompt_bytes": 140, "tokens": 10, "result": {"decision": "approve"}},
        },
        "outputs": {"answer": {"summary": "preserve"}},
    }
    case = {"id": "case-1", "split": "train", "required": {}, "quality": {"answer": {"summary": "preserve"}}}
    graph = ({"root/produce": {}, "root/review": {}}, {"root/review"}, {}, "root/produce")
    limits = {"max_prompt_bytes": 16_384, "max_leaf_tokens": 100}
    if valid:
        row = evaluation._case_measurement(observation, case, graph, limits, latency)
        assert row["latency"] == latency and row["score"] == 1.0
    else:
        with pytest.raises(ValueError, match="Incomplete graph cost, prompt or timing records"):
            evaluation._case_measurement(observation, case, graph, limits, latency)
