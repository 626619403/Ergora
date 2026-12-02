"""Milestone cadence and public evaluation suite rules for RSI."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ergora.improvement import evaluation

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
