"""Shared advisory-review, review-packet, and review-association test helpers (ERG-TEST-01)."""

from __future__ import annotations

import json
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

from fixtures.presets_support import _selected_engineering_review
from fixtures.workflow_support import EXAMPLES, ref

import ergora.configuration.projects as projects
import ergora.definitions.agents as agent_definitions
import ergora.definitions.workflows as workflows
import ergora.development.application as tasks
import ergora.native.resources as native_resources
from ergora.storage.state import State


def make_requirements_creation(budget_creation, budget_graph, tmp_path: Path, request):
    state, registered, definition = budget_creation
    library, grant, parent, _, _, _ = budget_graph
    source = tmp_path / "selected-review"
    shutil.copytree(EXAMPLES / "composition/review-requirements", source)
    graph = json.loads((source / "workflow.json").read_bytes())
    mode = getattr(request, "param", "parallel")
    if mode in ("serial", "unrelated"):
        structure, test_value, gather = graph["nodes"]
        test_value.update(
            depends_on=[structure["id"]],
            inputs={"task": {"node": structure["id"], "output": "result"}},
        )
        if mode == "unrelated":
            slow = {**deepcopy(structure), "id": "slow"}
            graph["nodes"].insert(0, slow)
            gather["depends_on"].append("slow")
        graph["limits"]["concurrency"] = 2
    if mode == "limited":
        graph["limits"]["concurrency"] = 1
    (source / "workflow.json").write_text(json.dumps(graph), encoding="utf-8")
    replacement = workflows.import_bundle(library, source)
    for name, child_id in (("prepared-delivery", "review"), ("native-development", "development")):
        source = tmp_path / ("requirements-" + name)
        workflows.export(library, name, "1.1.0", source)
        graph = json.loads((source / "workflow.json").read_bytes())
        graph["version"] = "1.2.0"
        next(node for node in graph["nodes"] if node["id"] == child_id)["ref"] = ref(replacement, "workflow")
        (source / "workflow.json").write_text(json.dumps(graph), encoding="utf-8")
        replacement = workflows.import_bundle(library, source)
    manifest = workflows.prepare_manifest(
        library.root,
        parent["definition"]["id"],
        "1.2.0",
        grant,
        tmp_path / "requirements",
    )
    definition["composition"].update(manifest=manifest["path"], manifest_digest=manifest["digest"])
    return state, registered, definition


def make_requirements_input(requirements_creation, monkeypatch):
    monkeypatch.syspath_prepend(str(native_resources.ROOT / "platform/upstream/platform"))
    state, _, definition = requirements_creation
    assert tasks.prepare(state, "demo", definition, 1)["status"] == "prepared"
    return tasks.preview(state, "demo", definition, 1)["files"]["task.spec.json"]


def review_run(selected):
    run = selected.workflow_type()()
    run.spec, run.admission = selected.spec, selected.document
    run.results["work:validation"] = {"actor": {"id": "author", "session_id": "author-session"}}
    return run


def make_restricted_composition_prepared(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], capture_output=True, check=True)
    state = State(tmp_path / "state")
    projects.create(state, "demo", repo)

    def build(*, binding=None, permission=None, minimum=None):
        agent_source = tmp_path / "agent"
        shutil.copytree(EXAMPLES / "agents/architecture-reviewer", agent_source)
        doc = json.loads((agent_source / "agent.json").read_text(encoding="utf-8"))
        doc["backend"] = binding or {"tool": "codex"}
        if minimum is not None:
            doc["invocation_minimum"] = minimum
        (agent_source / "agent.json").write_text(json.dumps(doc), encoding="utf-8")
        agent = agent_definitions.import_bundle(state, agent_source)
        source = tmp_path / "workflow"
        shutil.copytree(EXAMPLES / "composition/structure-review", source)
        doc = json.loads((source / "workflow.json").read_text(encoding="utf-8"))
        doc["nodes"][0]["ref"]["digest"] = agent["digest"]
        if permission:
            key, value = permission
            doc["permissions"][key] = value
            doc["nodes"][0]["permissions"][key] = value
        (source / "workflow.json").write_text(json.dumps(doc), encoding="utf-8")
        workflows.import_bundle(state, source)
        grant = {"schema_version": 1, "permissions": doc["permissions"], "limits": doc["limits"]}
        target = tmp_path / "prepared"
        workflows.prepare_input(
            state.root,
            "structure-review",
            "1.0.0",
            "root/review",
            grant,
            "Review the supplied candidate. 核对结构。\r\n".encode(),
            target,
            30000,
        )
        return state, repo, target

    return build


def packet_git(repository: Path, *arguments: str, input: bytes | None = None) -> bytes:
    result = subprocess.run(["git", "-C", str(repository), *arguments], input=input, capture_output=True)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return result.stdout


def packet_commit(repository: Path, message: str) -> str:
    packet_git(
        repository,
        "-c",
        "user.name=Packet Test",
        "-c",
        "user.email=packet@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        message,
    )
    return packet_git(repository, "rev-parse", "HEAD").decode().strip()


def make_packet_source(tmp_path: Path):
    repository = tmp_path / "source"
    repository.mkdir()
    packet_git(repository, "init", "-q", "--initial-branch=main")
    packet_git(repository, "config", "core.autocrlf", "false")
    (repository / "src").mkdir()
    files = {
        "AGENTS.md": b"Root instructions\r\n",
        "src/AGENTS.md": b"Source instructions\n",
        "src/train.py": b"VALUE = 1\r\n",
        "src/old.py": "# 原内容\r\n".encode(),
        "src/deleted.py": b"DELETE = True\n",
        "caller.py": b"from src.train import VALUE\n",
        "config.toml": b"target = 1\n",
    }
    for path, raw in files.items():
        (repository / path).write_bytes(raw)
    packet_git(repository, "add", ".")
    anchor = packet_commit(repository, "anchor")
    (repository / "config.toml").write_bytes(b"target = 2\n")
    packet_git(repository, "add", ".")
    base = packet_commit(repository, "target advanced")
    packet_git(repository, "checkout", "-qb", "candidate", anchor)
    (repository / "src/train.py").write_bytes("VALUE = 2  # 新候选\r\n".encode())
    (repository / "src/deleted.py").unlink()
    (repository / "src/old.py").rename(repository / "src/renamed.py")
    packet_git(repository, "add", "-A")
    head = packet_commit(repository, "candidate")
    requirements = tmp_path / "request.md"
    requirements.write_bytes("保留语义并核对调用者。\r\n".encode())
    evidence = tmp_path / "check.txt"
    evidence.write_bytes(b"operator supplied check output\r\n")
    options = {
        "repository_id": "example/training",
        "base": base,
        "head": head,
        "requirements": requirements,
        "context_paths": ["caller.py", "config.toml"],
        "evidence": [evidence],
    }
    return repository, anchor, options


def make_review_manifest(tmp_path: Path):
    state = State(tmp_path / "review-definitions")

    def build(domain: str, *, after_general: bool = False):
        if domain == "engineering":
            _, document = _selected_engineering_review(state)
        else:
            installed = workflows.install_preset(state, domain + "-review")
            document = workflows.get(state, installed["root"]["id"], installed["root"]["version"])
        root = document["definition"]
        if after_general:
            major, minor, patch = map(int, root["version"].split("."))
            root["version"] = f"{major}.{minor}.{patch + 1}"
            next(node for node in root["nodes"] if node["id"] == "domain")["depends_on"] = ["general"]
            bundle = tmp_path / "serial-domain"
            shutil.copytree(document["path"], bundle)
            (bundle / "workflow.json").write_text(json.dumps(root), encoding="utf-8")
            workflows.import_bundle(state, bundle)
        grant = {"schema_version": 1, "permissions": root["permissions"], "limits": root["limits"]}
        return workflows.prepare_manifest(state.root, root["id"], root["version"], grant, tmp_path / domain)

    return build


def configure_review(service):
    original = service.on_read
    branch, base, candidate_sha = service.remote_head_branch, service.remote_base_branch, service.remote_head
    stamp = "2026-11-11T00:00:00Z"
    if service.provider == "github":
        repository = {
            "id": 88,
            "node_id": "R_current_repo",
            "full_name": "team/repo",
            "url": service.url + "/repos/team/repo",
        }
        service.review_document = {
            "id": 9007,
            "node_id": "PR_existing",
            "number": 11,
            "url": service.url + "/repos/team/repo/pulls/11",
            "html_url": service.url + "/team/repo/pull/11",
            "user": {"id": 99},
            "title": "Existing review",
            "body": "/close\napproved is only context. 完整正文。",
            "state": "closed",
            "draft": False,
            "merged": False,
            "created_at": stamp,
            "updated_at": stamp,
            "head": {"ref": branch, "sha": candidate_sha, "repo": deepcopy(repository)},
            "base": {"ref": base, "sha": "b" * 40, "repo": deepcopy(repository)},
        }
        service.review_path = "/repos/team/repo/pulls/11"
    else:
        service.review_document = {
            "id": 9007,
            "iid": 11,
            "project_id": 88,
            "source_project_id": 88,
            "target_project_id": 88,
            "web_url": service.url + "/team/sub/repo/-/merge_requests/11",
            "author": {"id": 99},
            "title": "Existing review",
            "description": "/close\napproved is only context. 完整正文。",
            "state": "closed",
            "draft": False,
            "created_at": stamp,
            "updated_at": stamp,
            "source_branch": branch,
            "sha": candidate_sha,
            "target_branch": base,
            "diff_refs": None,
        }
        service.review_path = "/api/v4/projects/88/merge_requests/11"
    service.review_status = 200

    def read():
        if service.calls[-1]["path"] != service.review_path:
            return original()
        service.status = service.review_status
        service.headers = {"Location": service.url + "/must-not-follow"}
        service.raw = json.dumps(service.review_document, ensure_ascii=False).encode()

    service.on_read = read
    return service
