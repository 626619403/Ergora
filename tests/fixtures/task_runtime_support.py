"""Shared formal task runtime, export, plan, evidence, and budget-job test helpers (ERG-TEST-01)."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from fixtures.development_support import _replace_native_main, _root, _start

import ergora.development.application as tasks
import ergora.development.runtime.approval as reference_task_approval
import ergora.development.runtime.evidence as reference_task_evidence
import ergora.development.runtime.reconciliation as reference_task_reconciliation
import ergora.native.resources as native_resources
from ergora.development.inputs import execution_input
from ergora.development.runtime.creation import _Creation

_FIXTURES_DIR = Path(__file__).resolve().parent


def make_task_runtime_client(monkeypatch):
    pytest.importorskip("temporalio")
    original = subprocess.run
    fixture = _FIXTURES_DIR / "task_runtime_client.py"

    def select(scenario: str):
        def invoke(argv, **kwargs):
            if "from ergora.development.runtime.status import main;main()" in argv:
                argv = list(argv)
                argv[-1] = f'import runpy;runpy.run_path({str(fixture)!r},run_name="__main__")'
                kwargs["env"] = {**kwargs["env"], "ERGORA_TEST_RUNTIME_SCENARIO": scenario}
            return original(argv, **kwargs)

        monkeypatch.setattr(subprocess, "run", invoke)

    return select


def launch_budget_job(state, path: Path, environment: dict, *, worker: str = "", owner: str = "", service=False, job_owner: bool = False):
    body_prefix = worker
    owner_source = (
        """
from ergora.runtime import processes
original_run = processes.run
def instrument(argv, *args, **kwargs):
    if argv[-1] == 'from ergora.development.runtime.executor import pending_job;pending_job()':
        argv = [*argv[:-1], PREFIX + '\\n' + argv[-1]]
    return original_run(argv, *args, **kwargs)
processes.run = instrument
""".replace("PREFIX", repr(body_prefix))
        + owner
        + "\nfrom ergora.development.runtime.jobs import main;main()"
    )
    source = """
import json,subprocess,sys
from pathlib import Path
original_launch = subprocess.Popen
def launch(argv, **kwargs):
    if argv[-1] == 'from ergora.development.runtime.jobs import main;main()':
        argv = [*argv[:-1], OWNER]
    return original_launch(argv, **kwargs)
subprocess.Popen = launch
from ergora.development.runtime.executor import process
print(json.dumps(process(Path(sys.argv[1]), Path(sys.argv[2]))))
""".replace("OWNER", repr(owner_source))
    if job_owner:
        source = source.replace(
            "from ergora.development.runtime.executor import process",
            "from ergora.development.runtime.jobs import BudgetedJob\n"
            "def process(path, home):\n"
            '    runtime = Path(__import__("os").environ["AGENTFLOW_STATE_DIR"])\n'
            '    document = json.loads((runtime / "tasks" / path.parent.name / "task.spec.json").read_bytes())\n'
            "    return BudgetedJob(path, home, document).run()",
        )
    if service:
        source = source.replace(
            "from ergora.development.runtime.executor import process\nprint(json.dumps(process(Path(sys.argv[1]), Path(sys.argv[2]))))",
            "from ergora.development.runtime.executor import main\nmain(Path(sys.argv[2])"
            + (", request=Path(sys.argv[1]))" if service == "request" else ")"),
        )
    return subprocess.Popen(
        [sys.executable, "-P", "-c", source, str(path), str(state.root)],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def budget_job_result(process):
    stdout, stderr = process.communicate(timeout=20)
    assert process.returncode == 0, stdout + stderr
    return json.loads(stdout)


PENDING_BUDGET_BODY = """
import ergora.development.runtime.executor as reference_executor
from agent_platform import executor as original
from agent_platform.core import read,STATE
def pending(envelope, home):
    context = envelope['context']
    session = original.claim(envelope['job_id'], envelope['job_sha256'])
    return {'schema_version': 1, 'job_id': envelope['job_id'], 'job_sha256': envelope['job_sha256'],
        'state': 'SUCCEEDED', 'actor': {'id': 'controlled-body', 'session_id': session, 'role': 'inspector', 'kind': 'agent'},
        'candidate_sha': context['expected_candidate_sha'], 'artifacts': [], 'checks': []}
reference_executor._execute = pending
"""


def export_git(repo: Path, *args: str, stdin: str | None = None, check: bool = True) -> str:
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.test",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.test",
    )
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args],
        input=stdin,
        check=check,
        env=env,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_export_task(creation_project, native_client, request):
    if sys.platform != "linux":
        pytest.skip("Formal export uses the Linux reference runtime")
    pytest.importorskip("temporalio")
    state, registration, definition = creation_project
    template = getattr(request, "param", "repository-governance")
    definition["task_type"] = template
    definition["input"]["risk"] = "high" if template == "large-change" else "standard"
    interpreter = Path(registration["execution"]["installation"]) / ".venv"
    if not interpreter.exists():
        interpreter.symlink_to(sys.prefix, target_is_directory=True)
    preview = tasks.preview(state, "demo", definition, 1)
    created = tasks.create(state, "demo", definition, 1, preview["preview_sha256"])
    creation = state, registration, definition, created
    _start(creation)
    root = _root(creation)
    source = root / "workspaces/new-task/repo.git"
    source.parent.mkdir(parents=True)
    export_git(root, "clone", "--bare", registration["repo"], str(source))
    base = export_git(source, "rev-parse", "HEAD")
    tree = export_git(source, "mktree", stdin="")
    candidate = export_git(source, "commit-tree", tree, "-p", base, stdin="Candidate\n")
    spec = json.loads((root / "sdk-fixture/server.json").read_text(encoding="utf-8"))["spec"]
    outcome_doc = {
        "status": "REVIEW_READY",
        "task_id": "new-task",
        "task_type": template,
        "request_sha256": spec["request_sha256"],
        "profile_sha256": spec["profile_sha256"],
        "base_sha": base,
        "candidate_sha": candidate,
        "fixture_evidence": "original-result",
    }
    (root / "sdk-fixture/outcome.json").write_text(json.dumps(outcome_doc), encoding="utf-8")
    return creation


def make_export_client(export_task, monkeypatch):
    original = subprocess.run
    fixture = (_FIXTURES_DIR / "task_export_client.py").read_text(encoding="utf-8")

    def invoke(argv, **kwargs):
        return original(_replace_native_main(argv, "export", fixture), **kwargs)

    monkeypatch.setattr(subprocess, "run", invoke)


def export_outcome(creation) -> dict:
    return json.loads((_root(creation) / "sdk-fixture/outcome.json").read_text(encoding="utf-8"))


def export_candidate_task(creation, revision: int = 1, **kwargs) -> dict:
    return tasks.export(
        creation[0],
        "demo",
        "new-task",
        revision,
        **{
            "run_id": "original-run",
            "candidate_sha": export_outcome(creation)["candidate_sha"],
            "branch": "agent/exported",
            "confirm": True,
            **kwargs,
        },
    )


def export_lease(creation):
    with closing(sqlite3.connect(_root(creation) / "ingress/leases.sqlite3")) as db:
        return (
            db.execute("SELECT released_at, evidence_digest FROM claims").fetchone(),
            db.execute("SELECT count(*) FROM active").fetchone()[0],
        )


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def make_external_task(submitted_creation, native_client, monkeypatch):
    monkeypatch.syspath_prepend(str(native_resources.ROOT / "platform/upstream/platform"))
    from dev_platform.adapter import sha
    from dev_platform.workflow import DevelopmentWorkflow

    _start(submitted_creation)
    root = _root(submitted_creation)
    config = Path(submitted_creation[1]["execution"]["config_directory"]) / "adapter.json"
    write_json(
        config,
        {
            **{key: str(root / key) for key in ("requests", "receipts", "artifacts", "approvals", "fences")},
            "trusted_receipts": True,
        },
    )
    workflow = DevelopmentWorkflow()
    workflow.spec = json.loads((root / "tasks/new-task/task.spec.json").read_text(encoding="utf-8"))
    spec = workflow.spec
    base = spec["request"]["repository"]["base_sha"]
    write_json(
        root / "sdk-fixture/outcome.json",
        {
            "status": "REVIEW_READY",
            "task_id": "new-task",
            "task_type": spec["request"]["task_type"],
            "request_sha256": spec["request_sha256"],
            "profile_sha256": spec["profile_sha256"],
            "base_sha": base,
            "candidate_sha": base,
            "fixture_evidence": "original-result",
        },
    )
    contexts = [workflow.context(stage) for stage in ("inspect", "plan", "verify")]
    write_json(root / "sdk-fixture/jobs.json", contexts)
    for context in contexts:
        job_id = context["job_id"]
        write_json(
            root / "requests/new-task" / (job_id + ".json"),
            {"schema_version": 1, "job_id": job_id, "job_sha256": sha(context), "context": context},
        )
        artifact = (job_id + "\n").encode()
        path = root / "artifacts/new-task" / (job_id + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(artifact)
        write_json(
            root / "receipts/new-task" / (job_id + ".json"),
            {
                "schema_version": 1,
                "job_id": job_id,
                "job_sha256": sha(context),
                "state": "SUCCEEDED",
                "actor": {"id": "fixture-ci", "session_id": job_id, "role": context["stage"], "kind": "ci"},
                "candidate_sha": export_outcome(submitted_creation)["candidate_sha"],
                "artifacts": [
                    {
                        "name": "evidence",
                        "path": "new-task/" + job_id + ".txt",
                        "sha256": hashlib.sha256(artifact).hexdigest(),
                    }
                ],
                "checks": [{"id": "fixture-check", "status": "pass", "artifact": "evidence"}],
            },
        )
    write_json(
        root / "fences/new-task.json",
        {"schema_version": 1, "task_id": "new-task", "request_sha256": workflow.spec["request_sha256"]},
    )
    return submitted_creation


def make_external_client(external_task, monkeypatch):
    original = subprocess.run
    fixture = (_FIXTURES_DIR / "task_external_status_client.py").read_text(encoding="utf-8")

    def invoke(argv, **kwargs):
        return original(_replace_native_main(argv, "reconciliation", fixture), **kwargs)

    monkeypatch.setattr(subprocess, "run", invoke)


def external_paths(creation, key: str) -> list[Path]:
    return sorted((_root(creation) / key / "new-task").glob("*"))


def external_snapshot(creation) -> dict[str, bytes]:
    return {
        p.relative_to(_root(creation)).as_posix(): p.read_bytes()
        for p in _root(creation).rglob("*")
        if p.is_file() and "sdk-fixture" not in p.parts
    }


def make_pending_plan(tmp_path: Path, monkeypatch):
    pytest.importorskip("temporalio")
    tmp_path = tmp_path / "pending-plan"
    tmp_path.mkdir()
    from temporalio.api.common.v1 import Payload  # pyright: ignore[reportMissingImports]
    from temporalio.api.history.v1 import History, HistoryEvent  # pyright: ignore[reportMissingImports]
    from temporalio.api.workflowservice.v1 import (  # pyright: ignore[reportMissingImports]
        GetWorkflowExecutionHistoryResponse,
    )
    from temporalio.client import (  # pyright: ignore[reportMissingImports]
        FetchWorkflowHistoryEventsInput,
        WorkflowExecutionStatus,
        WorkflowHistoryEventAsyncIterator,
    )
    from temporalio.converter import DataConverter, PayloadCodec  # pyright: ignore[reportMissingImports]

    monkeypatch.syspath_prepend(str(native_resources.ROOT / "platform/upstream/platform"))
    from dev_platform import adapter
    from dev_platform.contracts import canonical_sha

    creation = _Creation.__new__(_Creation)
    creation.root, creation.task_id, creation.adapter, creation.sha = tmp_path, "task-one", adapter, canonical_sha
    creation.project = {"id": "demo", "revision": 3}
    creation.config = tmp_path / "config"
    spec = {
        "request": {"task_id": creation.task_id},
        "request_sha256": "a" * 64,
        "profile_sha256": "b" * 64,
        "profile": {"artifacts_by_stage": {"plan": ["execution-plan", "ownership-map", "rollback-plan"]}},
    }
    context = {
        "task_id": "task-one",
        "stage": "plan",
        "request_sha256": spec["request_sha256"],
        "profile_sha256": spec["profile_sha256"],
        "spec": deepcopy(spec),
        "job_id": "task-one-plan",
    }
    data = SimpleNamespace(
        creation=creation,
        spec=spec,
        context=context,
        pages=[],
        decoded=0,
        history="normal",
        values=None,
        queried=0,
        looked_up=0,
    )
    data.write = write_json
    write_json(
        creation.config / "adapter.json",
        {
            **{name: str(creation.path(name)) for name in ("requests", "receipts", "artifacts", "approvals", "fences")},
            "trusted_receipts": True,
        },
    )
    data.receipt_path = tmp_path / "receipts/task-one/task-one-plan.json"
    data.envelope_path = tmp_path / "requests/task-one/task-one-plan.json"
    data.receipt = {
        "schema_version": 1,
        "job_id": context["job_id"],
        "job_sha256": canonical_sha(context),
        "state": "SUCCEEDED",
        "artifacts": [],
    }
    for name in spec["profile"]["artifacts_by_stage"]["plan"]:
        raw = ("审阅 " + name + "\n").encode("utf-8")
        path = tmp_path / ("artifacts/task-one/" + name + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        data.receipt["artifacts"].append(
            {"name": name, "path": "task-one/" + name + ".txt", "sha256": hashlib.sha256(raw).hexdigest()}
        )
    write_json(
        data.envelope_path,
        {"schema_version": 1, "job_id": context["job_id"], "job_sha256": canonical_sha(context), "context": context},
    )
    data.status = {"phase": "AWAITING_PLAN_APPROVAL", "request_sha256": spec["request_sha256"]}
    data.payload = {"run_id": "original-run", "plan_sha256": ""}

    def save_receipt():
        write_json(data.receipt_path, data.receipt)
        data.payload["plan_sha256"] = data.status["plan_sha256"] = canonical_sha(data.receipt)

    data.save_receipt = save_receipt
    save_receipt()

    class Codec(PayloadCodec):
        async def encode(self, payloads):
            return [Payload(metadata={"encoding": b"test/codec"}, data=p.SerializeToString()) for p in payloads]

        async def decode(self, payloads):
            data.decoded += 1
            return [Payload.FromString(p.data) for p in payloads]

    converter = DataConverter(payload_codec=Codec())

    async def events():
        result = [HistoryEvent(event_id=i) for i in range(1, 8)]
        result[0].workflow_execution_started_event_attributes.SetInParent()
        result[1].timer_started_event_attributes.SetInParent()
        submit = getattr(data, "submit_activity", data.input.submit_activity)
        for event, name, values in (
            (result[2], submit, [{"stage": "inventory"}]),
            (result[3], "dev_validate", [spec]),
            (result[4], submit, data.values if data.values is not None else [data.context]),
        ):
            scheduled = event.activity_task_scheduled_event_attributes
            scheduled.activity_type.name = name
            scheduled.input.payloads.extend(await converter.encode(values))
        if data.history == "gap":
            result.pop(1)
        elif data.history == "no-start":
            result[0].ClearField("workflow_execution_started_event_attributes")
        elif data.history == "no-plan":
            result = result[:4]
        return result

    class HistoryService:
        async def get_workflow_execution_history(self, request, **kwargs):
            assert request.execution.workflow_id == "dev-task/task-one"
            assert request.execution.run_id == "original-run"
            assert request.maximum_page_size == 100 and request.history_event_filter_type == 1
            assert kwargs["timeout"].total_seconds() == 20
            data.pages.append(request.next_page_token)
            index = int(request.next_page_token or b"0")
            history = await events()
            return GetWorkflowExecutionHistoryResponse(
                history=History(events=history[index : index + 2]),
                next_page_token=str(index + 2).encode() if index + 2 < len(history) else b"",
            )

    client = SimpleNamespace(namespace="test", workflow_service=HistoryService())

    class Handle:
        async def query(self, query, **kwargs):
            from dev_platform.workflow import DevelopmentWorkflow

            assert query is DevelopmentWorkflow.status and kwargs["rpc_timeout"].total_seconds() == 20
            data.queried += 1
            return data.status

        def fetch_history_events(self, **kwargs):
            return WorkflowHistoryEventAsyncIterator(
                client,
                FetchWorkflowHistoryEventsInput(
                    id="dev-task/task-one",
                    run_id="original-run",
                    page_size=kwargs["page_size"],
                    next_page_token=None,
                    wait_new_event=False,
                    event_filter_type=1,
                    skip_archival=False,
                    rpc_metadata={},
                    rpc_timeout=kwargs["rpc_timeout"],
                ),
            )

    intent = {"workflow_id": "dev-task/task-one"}
    data.description = SimpleNamespace(status=WorkflowExecutionStatus.RUNNING)

    async def lookup(saved_intent, run_id):
        assert saved_intent is intent and run_id == "original-run"
        data.looked_up += 1
        return Handle(), data.description, converter

    data.input = execution_input(spec)
    submission = SimpleNamespace(
        creation=creation,
        spec=spec,
        input=data.input,
        submitted=lambda: (intent, "original-run"),
        lookup_run=lookup,
    )
    data.submission = submission
    monkeypatch.setattr(reference_task_approval, "_Submission", lambda payload: submission)
    return data


def plan_snapshot(root: Path) -> dict[Path, bytes]:
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def make_original_job(pending_plan, monkeypatch):
    data = pending_plan
    data.receipt.update(
        actor={"id": "trusted", "session_id": "job-session", "kind": "ci", "role": "planner"},
        candidate_sha="a" * 40,
        checks=[],
    )
    data.save_receipt()
    data.payload = {
        "run_id": "original-run",
        "event_id": 5,
        "artifact": None,
        "receipt_sha256": None,
        "offset": 0,
        "limit": 8192,
    }
    monkeypatch.setattr(reference_task_evidence, "_Submission", reference_task_approval._Submission)
    return data


def make_closed_evidence(original_job, converter, monkeypatch):
    from temporalio.api.history.v1 import HistoryEvent  # pyright: ignore[reportMissingImports]
    from temporalio.client import WorkflowExecutionStatus  # pyright: ignore[reportMissingImports]

    data = original_job
    data.spec["profile"].update(
        limits={"max_work_units": 4, "max_parallel_units": 2},
        stage_timeout_seconds=180,
        approval_timeout_seconds=1200,
        poll_seconds=5,
    )
    data.spec["request"]["input"] = {"work_units": [{"id": "one"}, {"id": "two"}]}
    data.context["spec"] = deepcopy(data.spec)
    digest = data.creation.sha(data.context)
    data.write(
        data.envelope_path,
        {"schema_version": 1, "job_id": data.context["job_id"], "job_sha256": digest, "context": data.context},
    )
    data.receipt["job_sha256"] = digest
    data.save_receipt()
    data.contexts = [data.context]
    data.outcome = {
        "status": "REVIEW_READY",
        "task_id": data.creation.task_id,
        "request_sha256": data.spec["request_sha256"],
        "candidate_sha": "a" * 40,
    }
    data.intent = {"workflow_id": "dev-task/task-one", "creation_sha256": "c" * 64}
    data.selection = {"reference_project": "demo", "project_revision": 2, "bindings": {"reviewer": {"tool": "codex"}}}
    data.description = SimpleNamespace(status=WorkflowExecutionStatus.COMPLETED, run_id="original-run")
    data.lookup_ids, data.successor, data.history = [], False, "normal"
    data.extra_events, data.event_times = [], {}

    class Handle:
        async def fetch_history_events(self, **kwargs):
            assert kwargs["page_size"] == 100
            assert kwargs["rpc_timeout"].total_seconds() == 20
            start = HistoryEvent(event_id=1)
            start.workflow_execution_started_event_attributes.SetInParent()
            events = [start]
            for context in data.contexts:
                event = HistoryEvent(event_id=len(events) + 1)
                event.activity_task_scheduled_event_attributes.activity_type.name = getattr(
                    data, "submit_activity", data.input.submit_activity
                )
                values = [context, context] if data.history == "multiple" else [context]
                event.activity_task_scheduled_event_attributes.input.payloads.extend(await converter.encode(values))
                events.append(event)
            for extra in data.extra_events:
                event = deepcopy(extra)
                event.event_id = len(events) + 1
                events.append(event)
            end = HistoryEvent(event_id=len(events) + 1)
            terminal = {"COMPLETED": "completed", "FAILED": "failed", "CANCELED": "canceled"}[
                data.description.status.name
            ]
            getattr(end, "workflow_execution_" + terminal + "_event_attributes").SetInParent()
            events.append(end)
            for event in events:
                if event.event_id in data.event_times:
                    event.event_time.FromJsonString(data.event_times[event.event_id])
            if data.history == "gap":
                events.pop(0)
            elif data.history == "no-terminal":
                events.pop()
            for event in events:
                yield event

        async def result(self, **kwargs):
            assert kwargs["follow_runs"] is False
            return deepcopy(data.outcome)

    async def lookup(intent, run_id=None):
        assert intent is data.intent
        data.lookup_ids.append(run_id)
        if run_id is None and data.successor:
            return Handle(), SimpleNamespace(run_id="successor-run"), converter
        return Handle(), data.description, converter

    submission = SimpleNamespace(
        creation=data.creation,
        spec=data.spec,
        input=data.input,
        creation_record={"files": {"agent-bindings.json": data.selection}},
        submitted=lambda: (data.intent, "original-run"),
        lookup_run=lookup,
    )
    monkeypatch.setattr(reference_task_reconciliation, "_Submission", lambda payload: submission)
    data.closed_submission = submission
    data.payload = {"operation": "inspect-index", "run_id": "original-run", "timeout": 20}
    return data
