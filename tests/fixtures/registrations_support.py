"""Shared registration and installation fixture factories."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

import ergora.configuration.registrations as registrations
from ergora.configuration import role_contracts
from ergora.execution import verification
from ergora.storage.assets import manifest_digest
from ergora.storage.state import State


def make_reference_installation(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("registered-installation")


def make_registration(tmp_path: Path, installation: Path) -> tuple[State, dict]:
    repo = tmp_path / "repo"
    repo.mkdir()
    environment = dict(
        os.environ,
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.test",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.test",
    )
    for argv in (["init"], ["-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "baseline"]):
        subprocess.run(["git", "-C", str(repo), *argv], check=True, capture_output=True, env=environment)
    definition = {
        "schema_version": 1,
        "id": "demo",
        "repo": str(repo),
        "templates": list(role_contracts.TEMPLATES),
        "execution": {
            "installation": str(installation),
            "config_directory": str(tmp_path / "config"),
            "state_directory": str(tmp_path / "runtime"),
        },
        "tracker": {"kind": "local", "project": "local/demo"},
        "allowed_paths": ["src"],
        "checks": {
            key: [sys.executable, "-c", "pass"]
            for key in ("behavior", "architecture", "knowledge", "integration", "compatibility", "migration-rollback")
        },
        "scope_policy": {"schema_version": 1, "protected_paths": [".git"], "max_changed_files": 20},
    }
    return State(tmp_path / "control"), definition


def original_registration(state: State, project: dict) -> dict:
    operation = project["registration"]["operation_id"]
    result = json.loads((state.root / "registrations" / project["id"] / (operation + ".result.json")).read_bytes())
    return {"operation_id": operation, "intent_sha256": result["intent_sha256"], "confirm": True}


def fixed_checks(installation: Path | str) -> dict:
    """Freeze a real stdlib observer independently of the candidate's tests."""
    if sys.platform != "linux":
        pytest.skip("Live fixed verification registration requires the Linux/WSL2 installation Python")
    installation = Path(installation)
    if not (installation / ".venv").exists():
        try:
            (installation / ".venv").symlink_to(Path(sys.prefix), target_is_directory=True)
        except OSError as error:
            pytest.skip("Fixed verification fixture requires an installation Python symlink: " + str(error))
    text = '''import json
import pathlib
import sys

document = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
repository = document["repository"]
item = repository["candidate"]["files"]["src/config.json"]
configuration = json.loads(repository["blobs"][item["git_object"]]["text"])
ids = [item["id"] for item in configuration["nodes"]]
valid = len(ids) == len(set(ids)) and all(
    edge["source"] in ids and edge["target"] in ids for edge in configuration["edges"])
result = {"observations": [{"case_id": case["id"], "value": valid} for case in document["cases"]]}
pathlib.Path(sys.argv[2]).write_text(json.dumps(result), encoding="utf-8")
'''
    item = {"text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "executable_bits": 0}
    return {
        "configuration-integrity": {
            "format": "fixed-text-observations",
            "coverage": "Every node ID is unique and every edge endpoint names an existing node.",
            "entrypoint": "oracle.py",
            "source": {
                "files": {"oracle.py": item},
                "digest": manifest_digest({"oracle.py": {key: item[key] for key in ("sha256", "executable_bits")}}),
            },
            "runtime": verification.runtime_identity(installation / ".venv/bin/python"),
            "candidate_paths": ["src/config.json"],
            "cases": [{"id": "integrity", "input": {}, "expected": True}],
            "wall_seconds": 3,
        }
    }


def design_policy() -> dict:
    """Nondefault requirements, not a human identity or executable profile."""
    profile = {
        "schema_version": 1,
        "kind": "task-design-policy-profile",
        "id": "fixture-policy-v1",
        "protocol": "design-knowledge",
        "change_kinds": ["structural-refactoring", "ordinary-repair"],
        "required_sections": ["design-and-tradeoffs", "acceptance"],
        "minimum_questions": [
            {
                "id": "fixture:design",
                "body": "Which interface preserves 完整原文?\r\nCompare its cost.",
                "why_required": "The actual owner must choose the interface.",
            }
        ],
        "minimum_knowledge_requirements": [
            {
                "id": "fixture:contract",
                "missing_information": "Original contract revision",
                "why_needed": "Compatibility depends on its exact scope.",
                "allowed_source_types": ["company_document"],
                "access_scope_ref": "authorized:fixture",
                "freshness_rule": {"max_age_seconds": 8640, "required_version": "contract-r7"},
            }
        ],
        "required_actor_assurance": "protected-owner-channel",
        "limits": {
            "artifact_bytes": 64000,
            "inspection_bytes": 256000,
            "source_records": 11,
            "questions": 17,
            "knowledge_requirements": 13,
            "revisions": 9,
            "journal_records": 41,
            "journal_bytes": 512000,
        },
    }
    policy = {
        "schema_version": 1,
        "protocol": "design-knowledge",
        "profile": profile,
        "profile_sha256": registrations._sha(profile),
        "owner_source": {"owner_id": "fixture:owner", "source_requirement": "protected-owner-channel"},
        "applicable_task_types": ["repository-governance"],
        "change_kinds": ["important-data"],
        "required_sections": ["data-and-recovery"],
        "minimum_questions": [
            deepcopy(profile["minimum_questions"][0]),
            {
                "id": "project:acceptance",
                "body": "Which oracle decides acceptance?",
                "why_required": "A visible outcome is required.",
            },
        ],
        "minimum_knowledge_requirements": [],
    }
    policy["sha256"] = registrations._sha(policy)
    return policy
