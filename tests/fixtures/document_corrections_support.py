"""Shared document-correction test helpers and project factory (ERG-TEST-01)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

from ergora.configuration import projects
from ergora.definitions import workflows
from ergora.improvement import document_corrections as documents
from ergora.storage.state import State


def git(repo: Path | str, *arguments: str) -> bytes:
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "init.templateDir=",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            *arguments,
        ],
        check=True,
        capture_output=True,
        timeout=10,
        env=environment,
    ).stdout


def make_document_project(tmp_path: Path) -> tuple[State, Path, bytes]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    before = b"\xef\xbb\xbf# Project rules\r\nTemporary assumption.\r\n"
    (repo / "AGENTS.md").write_bytes(before)
    (repo / "docs").mkdir()
    (repo / "docs/guide.md").write_bytes(b"# Existing guide\nKeep the useful context.")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Temporary fixture baseline")
    state = State(tmp_path / "home-a")
    projects.create(state, "demo", repo)
    return state, repo, before


def author_manifest(state: State, directory: Path) -> Path:
    root = workflows.install_preset(state, "document-correction")["root"]
    definition = workflows.get(state, root["id"], root["version"])["definition"]
    grant = {"schema_version": 1, "permissions": definition["permissions"], "limits": definition["limits"]}
    return Path(workflows.prepare_manifest(state.root, root["id"], root["version"], grant, directory)["path"])


def prepare(
    state: State,
    directory: Path,
    *,
    path: str = "AGENTS.md",
    parent=None,
    max_material_bytes: int = 8000,
) -> dict:
    return documents.prepare(
        state,
        "demo",
        path,
        b"Check the current contract rather than assume one.",
        source="operator-submitted deterministic fixture; no authenticated human or model",
        revision=state.project("demo")["revision"],
        manifest=author_manifest(state, directory / "manifest"),
        instance="root/propose",
        destination=directory / "input",
        max_prompt_bytes=100000,
        max_material_bytes=max_material_bytes,
        parent_preview=parent,
    )


def proposal(
    state: State,
    directory: Path,
    *,
    path: str = "AGENTS.md",
    parent=None,
    replacement: str | None = None,
    null: bool = False,
) -> dict:
    prepared = prepare(state, directory, path=path, parent=parent)
    source = Path(prepared["path"])
    task = json.loads((source / "task.txt").read_bytes())
    replacement = (
        replacement
        if replacement is not None
        else task["baseline"]["file"]["text"].replace(
            "Temporary assumption.",
            "Verify the current contract before changing it.",
        )
    )
    response = {
        "schema_version": 1,
        "request_sha256": task["request_sha256"],
        "candidate": None
        if null
        else {
            "lesson": "Verify the currently supported contract.",
            "applicability": "This project only.",
            "replacement_text": replacement,
        },
    }
    result = directory / "result.json"
    result.write_text(
        json.dumps(
            {
                "summary": "Deterministic proposal fixture, not a model call.",
                "artifacts": {"response": json.dumps(response)},
            }
        )
    )
    return documents.preview(
        state,
        "demo",
        source,
        result,
        revision=task["revision"],
        result_sha256=hashlib.sha256(result.read_bytes()).hexdigest(),
        input_digest=prepared["digest"],
    )


def consent(value: dict) -> dict:
    return {
        "revision": value["request"]["revision"],
        "candidate_digest": value["candidate_digest"],
        "base_sha256": value["change"]["before"]["sha256"],
        "scope_sha256": value["scope_sha256"],
        "confirm": True,
    }
