"""Shared development, submission, budget, and composition test fixtures & helpers (ERG-TEST-01)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fixtures.full_stage_acceptance import prepare_graph
from fixtures.workflow_support import EXAMPLES, child, leaf, ref, write_bundle
from fixtures.workflow_support import definition as workflow_document

import ergora.configuration.registrations as registrations
import ergora.definitions.agents as agent_definitions
import ergora.definitions.workflows as workflows
import ergora.development.application as tasks
import ergora.native.resources as native_resources
from ergora.development import verification
from ergora.storage.assets import manifest_digest
from ergora.storage.state import State

_FIXTURES_DIR = Path(__file__).resolve().parent


def make_creation_project(registration: tuple[State, dict]) -> tuple[State, dict, dict]:
    state, definition = registration
    registrations.register(state, definition, 0)
    task = {
        "schema_version": 1,
        "task_id": "new-task",
        "task_type": "repository-governance",
        "issue_id": "1",
        "input": {
            "goal": "Preserve the creation contract",
            "allowed_paths": ["src"],
            "acceptance": ["Keep scope and evidence"],
            "constraints": [],
            "risk": "standard",
            "work_units": [{"id": "one", "depends_on": [], "paths": ["src"], "instructions": "Inspect source"}],
        },
    }
    return state, definition, task


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _replace_native_main(argv, module: str, script: str):
    entry = f"from ergora.development.runtime.{module} import main;main()"
    if len(argv) >= 2 and argv[-2] == "-c" and isinstance(argv[-1], str) and argv[-1].endswith(entry):
        return [*argv[:-1], argv[-1].removesuffix(entry) + script]
    return argv


def _inject(monkeypatch, code: str) -> None:
    original = subprocess.run
    script = "from ergora.development.runtime.creation import main, _Creation\n" + code + "\nmain()"

    def invoke(argv, **kwargs):
        return original(_replace_native_main(argv, "creation", script), **kwargs)

    monkeypatch.setattr(subprocess, "run", invoke)


def make_submitted_creation(creation_project, request):
    if sys.platform != "linux":
        pytest.skip("Formal admission uses the Linux reference runtime")
    pytest.importorskip("temporalio")
    state, registration, definition = creation_project
    template = getattr(request, "param", "repository-governance")
    definition["task_type"] = template
    definition["input"]["risk"] = "high" if template == "large-change" else "standard"
    interpreter = Path(registration["execution"]["installation"]) / ".venv"
    if not interpreter.exists():
        interpreter.symlink_to(sys.prefix, target_is_directory=True)
    preview = tasks.preview(state, "demo", definition, 1)
    result = tasks.create(state, "demo", definition, 1, preview["preview_sha256"])
    return state, registration, definition, result


def make_native_client(monkeypatch) -> None:
    if sys.platform != "linux":
        pytest.skip("Formal admission uses the Linux reference runtime")
    original = subprocess.run
    fixture = (_FIXTURES_DIR / "task_submission_client.py").read_text(encoding="utf-8")

    def invoke(argv, **kwargs):
        return original(_replace_native_main(argv, "submission", fixture), **kwargs)

    monkeypatch.setattr(subprocess, "run", invoke)


def _root(creation) -> Path:
    return Path(creation[1]["execution"]["state_directory"])


def _calls(creation) -> list[str]:
    path = _root(creation) / "sdk-fixture/calls.jsonl"
    return [json.loads(line)["event"] for line in path.read_text().splitlines()] if path.exists() else []


def _start(creation, **kwargs):
    return tasks.start(creation[0], "demo", creation[2]["task_id"], 1, creation[3]["intent_sha256"], **kwargs)


def _status(creation):
    return tasks.submission(State(creation[0].root), "demo", creation[2]["task_id"])


def _resume(creation):
    status = _status(creation)
    return tasks.resume_start(State(creation[0].root), "demo", creation[2]["task_id"], 1, status["intent_sha256"])


def make_work_graph(tmp_path: Path):
    state = State(tmp_path / "definitions")
    for path in (
        EXAMPLES / "agents/kernel-implementer",
        EXAMPLES / "agents/validation-implementer",
        EXAMPLES / "agents/architecture-reviewer",
        *sorted((EXAMPLES / "composition/agents").iterdir()),
    ):
        agent_definitions.import_bundle(state, path)
    for name in (
        "structure-review",
        "correctness-review",
        "test-value-review",
        "parallel-review",
        "specialist-work",
        "specialist-delivery",
    ):
        workflows.import_bundle(state, EXAMPLES / "composition" / name)
    grant = json.loads((EXAMPLES / "composition/preview-grant.json").read_bytes())
    graph = workflows.preview(state.root, "specialist-delivery", "1.0.0", grant)
    execution = {
        "protocol": "work-units-v2",
        "instance": "root/work",
        "mode": "workspace-task-mcp",
        "assignments": {"implementation": "root/work/implementation", "validation": "root/work/validation"},
    }
    units = [
        {"id": "implementation", "depends_on": [], "paths": ["src"], "instructions": "Implement"},
        {"id": "validation", "depends_on": ["implementation"], "paths": ["src/tests"], "instructions": "Validate"},
    ]
    return state, grant, graph, execution, units


def make_work_creation(creation_project, work_graph, tmp_path: Path):
    if sys.platform != "linux":
        pytest.skip("New workspace execution is explicitly Linux/WSL2")
    state, registration, definition = creation_project
    library, grant, _, execution, units = work_graph
    manifest = workflows.prepare_manifest(library.root, "specialist-delivery", "1.0.0", grant, tmp_path / "manifest")
    definition.update(
        composition={
            "manifest": manifest["path"],
            "manifest_digest": manifest["digest"],
            "review_protocol": "dag-v1",
            "review_instance": "root/review",
            "mode": "text-only",
            "execution": execution,
            "backend_overrides": {
                path: {
                    "binding": {"tool": "codex", "sandbox": "current-container"},
                    "reason": "Explicit trusted-container acceptance",
                }
                for path in execution["assignments"].values()
            },
            "diversity": {"policy": "allow-same"},
        }
    )
    definition["input"]["work_units"] = units
    return state, registration, definition


def _fixed_observation_checks(cases: list[dict]) -> dict:
    """Small frozen declaration; no oracle or model is executed by this fixture."""
    text = "# Frozen stdlib observation program.\n"
    entry = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest(), "executable_bits": 0}
    inventory = {"observe.py": {key: entry[key] for key in ("sha256", "executable_bits")}}
    return {
        "configuration": {
            "format": "fixed-text-observations-v1",
            "coverage": "Observe every declared configuration case without candidate-defined expected values.",
            "entrypoint": "observe.py",
            "source": {"files": {"observe.py": entry}, "digest": manifest_digest(inventory)},
            "runtime": verification.runtime_identity(Path(sys.executable).absolute()),
            "candidate_paths": ["src/config.json"],
            "cases": cases,
            "wall_seconds": 2,
        }
    }


def make_full_graph(work_graph, tmp_path: Path, request):
    library, grant, _, execution, units = work_graph
    identity, version = prepare_graph(
        tmp_path / "full-graph",
        library,
        EXAMPLES,
        concurrency=getattr(request, "param", 2),
    )
    graph = workflows.preview(library.root, identity, version, grant)

    def nested(path: str) -> str:
        return "root/development/" + path.removeprefix("root/")

    execution = {
        **execution,
        "protocol": "work-units-v2",
        "instance": nested(execution["instance"]),
        "assignments": {key: nested(path) for key, path in execution["assignments"].items()},
    }
    preparation = {
        "protocol": "preparation-dag-v1",
        "mode": "task-mcp",
        "repository_paths": ["src"],
        **{
            stage: {
                "instance": "root/development/preparation/" + stage,
                "coordinator": "root/development/preparation/" + stage + "/coordinator",
            }
            for stage in ("inventory", "plan")
        },
    }
    return library, grant, graph, execution, units, preparation


def make_full_creation(request, tmp_path: Path):
    if sys.platform != "linux":
        pytest.skip("Preparing the original native fixture requires Linux/WSL2")
    state, registered, definition = request.getfixturevalue("work_creation")
    library, grant, graph, execution, _, preparation = request.getfixturevalue("full_graph")
    manifest = workflows.prepare_manifest(
        library.root,
        graph["root"]["id"],
        graph["root"]["version"],
        grant,
        tmp_path / "full-manifest",
    )
    definition.update(schema_version=8, budget={"wall_seconds": 120, "cleanup_seconds": 5, "model_invocations": 258})
    option = definition["composition"]
    option.update(
        manifest=manifest["path"],
        manifest_digest=manifest["digest"],
        execution=execution,
        preparation=preparation,
        review_instance="root/development/review",
        native={"protocol": "six-stage-v1", "instance": "root/development"},
    )
    option["backend_overrides"] = {
        "root/development/" + path.removeprefix("root/"): value for path, value in option["backend_overrides"].items()
    }
    return state, registered, definition


def make_budget_graph(work_graph, tmp_path: Path):
    library, grant, _, execution, units = work_graph
    preparer = agent_definitions.get(library, "development-preparer", "1.0.0")
    groups = {}
    for stage, role in (("inventory", "inspector"), ("plan", "planner")):
        nodes = [
            {**leaf("expert", ref(preparer, "agent")), "role": role},
            {
                **leaf("coordinator", ref(preparer, "agent")),
                "role": role,
                "depends_on": ["expert"],
                "inputs": {"task": {"node": "expert", "output": "result"}},
            },
            {"id": "done", "join": "all", "depends_on": ["coordinator"]},
        ]
        doc = workflow_document("budget-" + stage, nodes)
        groups[stage] = workflows.import_bundle(library, write_bundle(tmp_path / stage, doc))
    saved = {}
    for name in ("preparation-guide", "prepared-delivery", "native-development"):
        target = tmp_path / name
        shutil.copytree(EXAMPLES / "composition" / name, target)
        doc = json.loads((target / "workflow.json").read_bytes())
        doc["version"] = "1.1.0"
        if name == "preparation-guide":
            doc["nodes"] = [child(stage, ref(group, "workflow")) for stage, group in groups.items()]
        else:
            doc["nodes"][0]["ref"] = ref(
                saved["preparation-guide" if name == "prepared-delivery" else "prepared-delivery"],
                "workflow",
            )
        (target / "workflow.json").write_text(json.dumps(doc))
        saved[name] = workflows.import_bundle(library, target)
    position = "root/development"

    def nested(path: str) -> str:
        return position + "/" + path.removeprefix("root/")

    execution = {
        **execution,
        "protocol": "work-units-v2",
        "instance": nested(execution["instance"]),
        "assignments": {key: nested(path) for key, path in execution["assignments"].items()},
    }
    preparation = {
        "protocol": "preparation-dag-v1",
        "mode": "task-mcp",
        "repository_paths": ["src"],
        **{
            stage: {
                "instance": position + "/preparation/" + stage,
                "coordinator": position + "/preparation/" + stage + "/coordinator",
            }
            for stage in groups
        },
    }
    return library, grant, saved["native-development"], execution, units, preparation


def make_budget_creation(work_creation, budget_graph, tmp_path: Path):
    state, registered, definition = work_creation
    library, grant, parent, execution, _, preparation = budget_graph
    manifest = workflows.prepare_manifest(
        library.root,
        parent["definition"]["id"],
        parent["definition"]["version"],
        grant,
        tmp_path / "budget-manifest",
    )
    option = definition["composition"]
    option.update(
        manifest=manifest["path"],
        manifest_digest=manifest["digest"],
        execution=execution,
        preparation=preparation,
        review_instance="root/development/review",
        native={"protocol": "six-stage-v1", "instance": "root/development"},
    )
    option["backend_overrides"] = {
        "root/development/" + path.removeprefix("root/"): value for path, value in option["backend_overrides"].items()
    }
    definition.update(schema_version=8, budget={"wall_seconds": 120, "cleanup_seconds": 5, "model_invocations": 258})
    return state, registered, definition


def _worker_injection(monkeypatch, code: str, owner_code: str = "") -> None:
    """Inject slowness at the real application worker, below the process owner."""
    original = subprocess.Popen

    def launch(argv, **kwargs):
        if argv[-1] == "from ergora.development.runtime.creation import main;main()" and (
            "/operations/task-preparations/" in kwargs.get("env", {}).get("AGENTFLOW_STATE_DIR", "")
        ):
            source = (
                "from ergora.runtime import processes\n"
                "original = processes.run\n"
                "def invoke(argv, *args, **kwargs):\n"
                "    argv = [*argv[:-1], "
                + repr(code + "\nfrom ergora.development.runtime.creation import preparation_worker;preparation_worker()")
                + "]\n"
                "    return original(argv, *args, **kwargs)\n"
                "processes.run = invoke\n"
                + owner_code
                + "\nfrom ergora.development.runtime.creation import main;main()"
            )
            argv = [*argv[:-1], source]
        return original(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)


def make_original_input(budget_creation, monkeypatch, request):
    monkeypatch.syspath_prepend(str(native_resources.ROOT / "platform/upstream/platform"))
    state, _, task = budget_creation
    if hasattr(request, "param"):
        task["task_id"] = request.param
    assert tasks.prepare(state, "demo", task, 1)["status"] == "prepared"
    return tasks.preview(state, "demo", task, 1)["files"]["task.spec.json"]


def make_prepared_composition(budget_creation, monkeypatch):
    pytest.importorskip("mcp")
    state, registered, task = budget_creation
    execution = registered["execution"]
    installation_python = Path(execution["installation"]) / ".venv"
    if not installation_python.exists():
        installation_python.symlink_to(sys.prefix, target_is_directory=True)
    config = Path(execution["config_directory"])
    for name in ("selected-codex", "claude"):
        (config / name).symlink_to(sys.executable)
    monkeypatch.setenv("PATH", os.pathsep.join((str(config), "/usr/bin", "/bin")))
    (config / "platform.json").write_text(
        json.dumps({"execution_enabled": True, "codex_bin": str(config / "selected-codex")})
    )
    (config / "codex.toml").write_text('model = "formal-test-only"\n')
    assert tasks.prepare(state, "demo", task, 1)["status"] == "prepared"
    preview = tasks.preview(state, "demo", task, 1)
    created = tasks.create(
        state,
        "demo",
        task,
        1,
        preview["preview_sha256"],
        prepare_sha256=preview["prepare_sha256"],
    )
    return state, registered, task, created


def make_task_store(registration, tmp_path: Path):
    import ergora

    state, definition = registration
    registrations.register(state, definition, 0)
    execution = definition["execution"]
    inputs = {
        "goal": "A controlled task",
        "allowed_paths": ["src"],
        "acceptance": ["Preserve the contract"],
        "constraints": [],
        "risk": "standard",
        "work_units": [{"id": "one", "depends_on": [], "paths": ["src"], "instructions": "Inspect source"}],
    }
    input_file = tmp_path / "input.json"
    environment = dict(
        os.environ,
        AGENTFLOW_CONFIG_DIR=execution["config_directory"],
        AGENTFLOW_STATE_DIR=execution["state_directory"],
        PYTHONPATH=os.pathsep.join(
            [
                str(Path(ergora.__file__).parent.parent),
                *(str(native_resources.ROOT / "platform" / p) for p in ("local", "upstream/platform")),
            ]
        ),
    )
    for task_id, template in [("first", "repository-governance"), ("second", "large-change")]:
        inputs["risk"] = "high" if template == "large-change" else "standard"
        input_file.write_text(json.dumps(inputs), encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                "-P",
                "-S",
                "-c",
                '''import os, sys
from pathlib import Path
from dev_platform import adapter, portable
if os.name == 'nt':
    from ergora.native.files import read_windows_contract
    portable._read_bytes = read_windows_contract
    adapter.read_raw = read_windows_contract
from agent_platform.projects import create_task
create_task("demo", sys.argv[1], sys.argv[2], "1", Path(sys.argv[3]))
''',
                template,
                task_id,
                str(input_file),
            ],
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
    return state, Path(execution["state_directory"]) / "tasks"


def make_cancellation_client(monkeypatch) -> None:
    original = subprocess.run
    fixture = (_FIXTURES_DIR / "task_cancellation_client.py").read_text(encoding="utf-8")

    def invoke(argv, **kwargs):
        return original(_replace_native_main(argv, "cancellation", fixture), **kwargs)

    monkeypatch.setattr(subprocess, "run", invoke)
