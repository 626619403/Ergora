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
