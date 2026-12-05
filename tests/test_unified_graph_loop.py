"""Public graph execution, round feedback and provider identity boundaries."""

import json
import os
import subprocess
import sys

import pytest
from fixtures.workflow_support import definition, imported, leaf

from ergora.agents import graphs
from ergora.autopilot import engine
from ergora.configuration import projects
from ergora.definitions import workflows
from ergora.graph import kernel


def tool_node(provider, dependencies):
    return {"id": "measure", "operation": "tool", "capability": f"job.{provider}", "depends_on": dependencies,
            "inputs": {"request": {"input": "request"}}}


def install(base, provider, *, agents):
    state, reviewer, directory = base
    repo = directory / "workspace"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    projects.create(state, "demo", repo)
    nodes = [tool_node(provider, ["plan"] if agents else [])]
    if agents:
        nodes = [leaf("plan", reviewer), *nodes, {**leaf("feedback", reviewer), "depends_on": ["measure"]}]
    doc = definition("measure-workflow", nodes)
    doc["inputs"] = ["task", "request"] if agents else ["request"]
    doc["permissions"]["shell"] = True
    imported(base, doc)
    return doc


def card_feedback(round_number):
    return {
        "metrics": {"samples": round_number},
        "experiment_cards": [{"id": "trial", "baseline_ref": "initial", "candidate_delta": "one worker",
                              "resource_budget": {"seconds": 10}, "falsification_condition": "capacity exceeded",
                              "status": "observed"}],
        "falsified_constraints": [{"card_id": "trial", "observed_metric": {"samples": round_number},
                                   "window": "one batch", "stop_reason": "worker constraint",
                                   "hardware_bound": "cpu"}],
    }


@pytest.mark.parametrize(("target", "expected"), [(2, "target"), (3, "max_rounds")])
def test_checkpointed_agent_local_job_feedback_rounds(base, monkeypatch, target, expected):
    state, _, _ = base
    doc = install(base, "local", agents=True)
    request = {"command": [sys.executable, "-c", "print('sample measured')"], "timeout_seconds": 10}
    config = {"project": "demo", "workflow": doc["id"], "goal": "Measure sample count", "auto_accept": True,
              "loop": {"feedback_node": "root/feedback", "metric": "samples", "comparison": "at_least", "target": target},
              "inputs": {"extra": {"request": request}}, "budget": {"max_rounds": 2}}
    calls = []
    used = []
    drive = kernel.run_window

    def window(*args, **kwargs):
        used.append(True)
        return drive(*args, **kwargs)

    monkeypatch.setattr(kernel, "run_window", window)

    def respond(ticket):
        name, number = ticket["leaf"]["short_path"], ticket["round"]
        calls.append((name, number))
        if number == 2:
            assert "worker constraint" in ticket["task_text"]
        if name == "feedback":
            assert "sample measured" in ticket["task_text"]
        return {"status": "succeeded", "result": {"summary": name, "decision": "approve",
                "artifacts": {"response": json.dumps(card_feedback(number)) if name == "feedback" else "plan"}}}

    with pytest.raises(ValueError, match="allow-tool"):
        engine.start_run(state, raw_config=config)
    options = engine.StartOptions(leaf_runner=respond, allowed_tools=("job.local",), human_gates=("plan",))
    run = engine.start_run(state, raw_config=config, options=options)
    while run.get("pending_decision") and run["pending_decision"]["node"] == "root/plan":
        decision = run["pending_decision"]["decision_id"]
        run = engine.decide_run(state, run["run_id"], "approve", options=engine.DecisionOptions(
            expected_decision_id=decision, leaf_runner=respond))
    assert run["status"] == "completed", run.get("stop_reason") or run.get("acceptance_report")
    assert run["loop_stop_reason"] == expected and run["round"] == 2 and used
    assert calls == [("plan", 1), ("feedback", 1), ("plan", 2), ("feedback", 2)]
    assert run["round_history"][0]["loop_feedback"]["falsified_constraints"] == card_feedback(1)["falsified_constraints"]
    assert len(list((state.root / "graph-jobs").glob("*/terminal.json"))) == 2


def test_stop_before_tool_prevents_submission(base):
    state, _, _ = base
    doc = install(base, "local", agents=True)
    config = {"project": "demo", "workflow": doc["id"], "goal": "Measure", "inputs": {"extra": {
        "request": {"command": [sys.executable, "-c", "print(1)"], "timeout_seconds": 10}}}}
    run = engine.start_run(state, raw_config=config, options=engine.StartOptions(
        human_gates=("plan",), allowed_tools=("job.local",)))
    stopped = engine.stop_run(state, run["run_id"])
    assert stopped["status"] == "stopped" and not (state.root / "graph-jobs").exists()


@pytest.mark.skipif(os.name == "nt", reason="Unix kubectl executable fixture")
@pytest.mark.parametrize("valid", [True, False])
def test_single_shot_kubernetes_from_frozen_graph(base, monkeypatch, valid):
    state, _, directory = base
    doc = install(base, "k8s", agents=False)
    grant = {"schema_version": 1, "permissions": doc["permissions"], "limits": doc["limits"]}
    frozen = workflows.prepare_manifest(state.root, doc["id"], doc["version"], grant, directory / "manifest")
    request = {"command": ["measure"], "timeout_seconds": 10, "namespace": "work", "context": "cluster",
               "image": "example/measure:1"}
    stub = directory / "kubectl"
    stub.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
from pathlib import Path
p = Path(__file__).with_suffix(".json")
args = sys.argv[1:]
assert "--context" in args and args[args.index("--context")+1] == "cluster"
if "create" in args:
    job = json.load(sys.stdin)
    job["metadata"]["uid"] = "first"
    job["spec"]["selector"] = {"matchLabels": {"controller-uid": "first"}}
    job["status"] = {"conditions": [{"type":"Complete", "status":"True"}]}
    p.write_text(json.dumps(job))
elif "pods" in args:
    job = {"items": []}
else:
    job = json.loads(p.read_text())
    if os.environ["JOB_REPLACED"] == "1":
        job["metadata"]["uid"] = "another"
print(json.dumps(job))
""")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("JOB_REPLACED", "0" if valid else "1")
    args = (state, "demo", directory / "manifest", frozen["digest"], {"request": request},
            directory / "output", 65536, 30)
    windows = []
    drive = kernel.run_window

    def observed_window(*args, **kwargs):
        windows.append(args[0])
        return drive(*args, **kwargs)

    monkeypatch.setattr(kernel, "run_window", observed_window)
    if valid:
        run = graphs.run_graph(*args, allowed_tools=("job.k8s",))
        assert run["status"] == "succeeded"
        observed = graphs.inspect_graph(state, "demo", args[5], frozen["digest"])
        assert observed["tool_runs"][0]["result_evidence"] == {"status": "corroborated"}
    else:
        run = graphs.run_graph(*args, allowed_tools=("job.k8s",))
        assert run["status"] == "failed" and "UID changed" in run["error"]
        assert not list((state.root / "graph-jobs").glob("*/output.json"))
    assert windows


@pytest.mark.skipif(not os.environ.get("ERGORA_TEST_TEMPORAL_BIN"), reason="Requires a local Temporal CLI")
def test_durable_round_survives_worker_replacement():
    import asyncio
    import uuid

    pytest.importorskip("temporalio")
    from fixtures.temporal_loop import Wait
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import UnsandboxedWorkflowRunner, Worker

    async def verify():
        async with await WorkflowEnvironment.start_local(dev_server_existing_path=os.environ["ERGORA_TEST_TEMPORAL_BIN"]) as env:
            queue = uuid.uuid4().hex

            def worker():
                return Worker(env.client, task_queue=queue, workflows=[Wait], workflow_runner=UnsandboxedWorkflowRunner())

            async with worker():
                handle = await env.client.start_workflow(Wait.run, {}, id=queue, task_queue=queue)
                assert await handle.query(Wait.armed)
            async with worker():
                result = await asyncio.wait_for(handle.result(), timeout=35)
            assert result["decision"] == "continue" and result["round"] == 2
            assert result["evidence"] == ["trial"] and result["first_run_id"] == handle.first_execution_run_id

    asyncio.run(verify())


@pytest.mark.skipif(sys.platform != "linux", reason="Owner receipts use the original Linux clock domain")
def test_owner_backed_mixed_graph_handoff_requires_original_tool_output(base, monkeypatch):
    from pathlib import Path

    from ergora.autopilot import handoff
    from ergora.runtime import processes

    state, _, _ = base
    doc = install(base, "local", agents=True)
    request = {"command": [sys.executable, "-c", "print('original measurement')"], "timeout_seconds": 10}
    config = {"project": "demo", "workflow": doc["id"], "goal": "Verify original job output",
              "inputs": {"extra": {"request": request}}, "budget": {"max_rounds": 1}}

    def respond(argv, _cwd, output, _timeout, stdin, *_args, **_kwargs):
        if "Target Leaf: root/feedback" in stdin:
            assert "original measurement" in stdin
        result = {"summary": "Checked", "decision": "approve", "artifacts": {"response": "Checked the receipt"}}
        Path(argv[argv.index("--output-last-message") + 1]).write_text(json.dumps(result), encoding="utf-8")
        output.mkdir()
        return {"status": "succeeded", "returncode": 0, "output": str(output)}

    monkeypatch.setattr(processes, "run", respond)
    run = engine.start_run(state, raw_config=config, options=engine.StartOptions(
        owner_receipts=True, allowed_tools=("job.local",)))
    assert run["status"] == "awaiting_acceptance", run["stop_reason"]
    run = engine.decide_run(state, run["run_id"], "approve", options=engine.DecisionOptions(
        expected_decision_id=run["pending_decision"]["decision_id"]))
    assert run["status"] == "completed"
    assert handoff.export_execution_handoff(state, run["run_id"], kind="development-work")["run_id"] == run["run_id"]
    output, = (state.root / "graph-jobs").glob("*/output.json")
    output.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="digest|receipt|result"):
        handoff.export_execution_handoff(state, run["run_id"], kind="development-work")


def test_failed_local_job_is_terminal_and_cannot_be_dispatched_again(base):
    state, _, _ = base
    doc = install(base, "local", agents=False)
    request = {"command": [sys.executable, "-c", "raise SystemExit(7)"], "timeout_seconds": 10}
    config = {"project": "demo", "workflow": doc["id"], "goal": "Measure", "inputs": {"extra": {"request": request}}}
    run = engine.start_run(state, raw_config=config, options=engine.StartOptions(allowed_tools=("job.local",)))
    assert run["status"] == "failed" and run["node_states"]["root/measure"]["status"] == "failed"
    reread = engine.advance_run(state, run["run_id"])
    assert reread["status"] == "failed" and len(list((state.root / "graph-jobs").iterdir())) == 1


def test_single_shot_independent_local_jobs_fill_two_slots(base):
    state, _, root = base
    workspace = root / "workspace"
    workspace.mkdir()
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    projects.create(state, "demo", workspace)
    ports = ["left", "right"]
    nodes = [{**tool_node("local", []), "id": port, "inputs": {"request": {"input": port}}} for port in ports]
    doc = definition("parallel-jobs", nodes)
    doc["inputs"] = ports
    doc["permissions"]["shell"] = True
    imported(base, doc)
    grant = {"schema_version": 1, "permissions": doc["permissions"], "limits": doc["limits"]}
    frozen = workflows.prepare_manifest(state.root, doc["id"], doc["version"], grant, root / "manifest")
    program = """from pathlib import Path
import time, sys
Path(sys.argv[1]).touch()
until = time.monotonic() + 6
while not Path(sys.argv[2]).exists():
    if time.monotonic() >= until:
        raise SystemExit(1)
    time.sleep(.025)
"""
    requests = {port: {"command": [sys.executable, "-c", program, port, ports[1-i]], "timeout_seconds": 10}
                for i, port in enumerate(ports)}
    run = graphs.run_graph(state, "demo", root / "manifest", frozen["digest"], requests, root / "graph",
                           65536, 25, allowed_tools=("job.local",))
    assert run["status"] == "succeeded" and [r["status"] for r in run["tool_runs"]] == ["succeeded"] * 2


def test_new_kubernetes_reader_observes_original_pods_after_cancel_attempt(monkeypatch):
    from ergora.runtime.jobs.contract import JobHandle
    from ergora.runtime.jobs.k8s import KubernetesJobRunner

    handle = JobHandle("k8s", "run", "job", "original", "work", "context", "controller-uid")
    runner = KubernetesJobRunner(namespace="work", context="context")
    pods = [{"metadata": {"name": "worker", "namespace": "work", "uid": "pod",
                          "ownerReferences": [{"kind": "Job", "uid": "original", "controller": True}]}}]

    def kubectl(args, **kwargs):
        assert "delete" not in args and "create" not in args
        return json.dumps({"items": pods}).encode() if "pods" in args else b""

    monkeypatch.setattr(runner, "_command", kubectl)
    assert runner.observe(handle).state == "missing"
    assert runner.observe(handle, cancellation_requested=True).state == "cancelling"
    pods.clear()
    assert runner.observe(handle, cancellation_requested=True).state == "cancelled"


def test_lost_local_result_publication_recovers_the_original_single_job(base, monkeypatch):
    from ergora.agents import job_tool

    state, _, _ = base
    doc = install(base, "local", agents=False)
    request = {"command": [sys.executable, "-c", "print('measurement')"], "timeout_seconds": 10}
    config = {"project": "demo", "workflow": doc["id"], "goal": "Measure", "inputs": {"extra": {"request": request}}}
    write = job_tool.write_immutable_record

    def interrupt(path, value):
        if path.name == "terminal.json":
            raise OSError("Lost terminal publication")
        write(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(job_tool, "write_immutable_record", interrupt)
        run = engine.start_run(state, raw_config=config, options=engine.StartOptions(allowed_tools=("job.local",)))
    assert run["status"] == "needs_reconciliation"
    operation, = (state.root / "graph-jobs").iterdir()
    original = (operation / "handle.json").read_bytes()
    (operation / "handle.json").unlink()
    recovered = engine.advance_run(state, run["run_id"])
    assert recovered["status"] == "awaiting_acceptance"
    assert recovered["node_states"]["root/measure"]["attempts"] == 1
    assert (operation / "terminal.json").is_file()
    assert json.loads((operation / "output.json").read_bytes())["handle"] == json.loads(original)


def test_lost_parent_stop_retains_draining_handle_and_never_repeats_cancel(base, monkeypatch):
    from ergora.agents import job_tool
    from ergora.runtime.jobs.contract import JobObservation

    state, _, _ = base
    doc = install(base, "local", agents=False)
    config = {"project": "demo", "workflow": doc["id"], "goal": "Measure", "inputs": {"extra": {
        "request": {"command": [sys.executable, "-c", "print(1)"], "timeout_seconds": 10}}}}
    # Lose the coordinator's terminal publication after obtaining its original provider UID.
    write = job_tool.write_immutable_record
    with monkeypatch.context() as patch:
        def lose_terminal(path, value):
            if path.name == "terminal.json":
                raise OSError("Lost reply")
            write(path, value)
        patch.setattr(job_tool, "write_immutable_record", lose_terminal)
        run = engine.start_run(state, raw_config=config, options=engine.StartOptions(allowed_tools=("job.local",)))

    cancel_uids = []

    class Draining:
        def cancel(self, handle):
            cancel_uids.append(handle.uid)
            return JobObservation("cancelling")

        def observe(self, handle, *, cancellation_requested=False):
            assert cancellation_requested and cancel_uids == [handle.uid]
            return JobObservation("cancelled", reason="Original process drained")

    monkeypatch.setattr(job_tool, "get_job_runner", lambda *a, **kw: Draining())
    closing = engine.stop_run(state, run["run_id"])
    assert closing["status"] == "stopping" and closing["in_flight_leaves"]
    closed = engine.stop_run(state, run["run_id"])
    assert closed["status"] == "stopped" and not closed["in_flight_leaves"]
    assert len(cancel_uids) == 1


@pytest.mark.skipif(sys.platform != "linux", reason="Verifies elapsed time against the original Linux boot clock")
def test_driver_loss_charges_original_job_deadline_before_feedback(base, monkeypatch):
    from datetime import timedelta

    from ergora.agents import job_tool
    from ergora.runtime import budget_clock

    state, _, _ = base
    doc = install(base, "local", agents=True)
    config = {"project": "demo", "workflow": doc["id"], "goal": "Measure", "budget": {"wall_seconds": 10},
              "inputs": {"extra": {"request": {"command": [sys.executable, "-c", "print(2)"], "timeout_seconds": 8}}}}
    leaves = []

    def agent(ticket):
        leaves.append(ticket["leaf"]["path"])
        return {"status": "succeeded", "result": {"summary": "Plan", "decision": "approve"}}

    with monkeypatch.context() as patch:
        write = job_tool.write_immutable_record
        def lose_terminal(path, value):
            if path.name == "terminal.json":
                raise OSError("Driver interrupted")
            write(path, value)
        patch.setattr(job_tool, "write_immutable_record", lose_terminal)
        run = engine.start_run(state, raw_config=config, options=engine.StartOptions(
            allowed_tools=("job.local",), leaf_runner=agent))
    assert run["status"] == "needs_reconciliation"
    original = budget_clock._clock
    monkeypatch.setattr(budget_clock, "_clock", lambda: (original()[0], original()[1] + 12_000_000_000))

    class Later(budget_clock.datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + timedelta(seconds=12)

    monkeypatch.setattr(budget_clock, "datetime", Later)
    resumed = engine.advance_run(state, run["run_id"], leaf_runner=agent)
    assert resumed["status"] == "failed" and "budget" in resumed["stop_reason"]
    assert leaves == ["root/plan"]


def test_stop_between_job_send_marker_and_submission_prevents_native_launch(base, monkeypatch):
    from ergora.agents import job_tool

    state, _, _ = base
    install(base, "local", agents=False)
    project = state.project("demo")
    command = {"command": [sys.executable, "-c", "raise SystemExit(3)"], "timeout_seconds": 10}
    intent = job_tool.prepare("local", state, "demo", project["revision"], command)
    identity = {"project": "demo", "project_revision": project["revision"], "operation_id": "a" * 32, "intent": intent}
    stopped = False
    write = job_tool.write_atomic_bytes

    def fence(path, data, **kwargs):
        nonlocal stopped
        write(path, data, **kwargs)
        if path.name == "submit-attempt.json":
            stopped = True

    monkeypatch.setattr(job_tool, "write_atomic_bytes", fence)
    import time
    result = job_tool.run(state, identity, 10, lambda: stopped, deadline=time.monotonic() + 10)
    assert result["status"] == "not_dispatched"
    assert not list((state.root / "graph-jobs").rglob("handle.json"))
    assert job_tool.reconcile(state, identity, command)["native_status"] == "not_dispatched"
