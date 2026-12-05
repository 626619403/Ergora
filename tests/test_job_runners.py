"""Process ownership and Kubernetes API contracts for the job runners."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from fixtures.gpu_support import _setup, fake_pool

from ergora.runtime import processes
from ergora.runtime.jobs import JobHandle, JobRunner, JobSpec, get_job_runner
from ergora.runtime.jobs.k8s import KubernetesJobRunner, render_manifest
from ergora.runtime.jobs.local import GpuLease


def test_public_job_contract_import_is_provider_independent():
    script = """
import sys
import ergora.runtime.jobs as jobs

expected = {"JobSpec", "JobHandle", "JobObservation", "JobArtifacts", "JobState", "JobRunner", "get_job_runner"}
assert set(jobs.__all__) == expected
assert all(hasattr(jobs, name) for name in expected)
assert not {"ergora.runtime.jobs.local", "ergora.runtime.jobs.k8s", "ergora.runtime.gpu_guard"} & sys.modules.keys()
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def terminal(runner: JobRunner, handle: JobHandle):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        observation = runner.observe(handle)
        if observation.state not in ("running", "pending", "cancelling"):
            return observation
        time.sleep(0.02)
    pytest.fail("Local owner did not publish a terminal observation")


@pytest.mark.parametrize("exit_code", [0, 3])
def test_local_exit_and_complete_output(tmp_path, exit_code):
    command = "import os,sys;print(os.getcwd());print('diagnostic',file=sys.stderr);sys.exit(" + str(exit_code) + ")"
    spec = JobSpec("Run.A", "task", (sys.executable, "-c", command), 10, working_directory=str(tmp_path))
    runner = get_job_runner("local", directory=tmp_path)
    handle = runner.submit(spec)
    with pytest.raises(FileExistsError):
        runner.submit(spec)
    with pytest.raises(ValueError, match="original"):
        runner.cancel(replace(handle, uid="different"))
    reader = get_job_runner("local", directory=tmp_path)
    observation = terminal(reader, handle)
    assert (observation.state, observation.returncode) == ("failed" if exit_code else "succeeded", exit_code)
    files = dict(reader.fetch_artifacts(handle).files)
    assert files["stdout.txt"].splitlines() == [os.fsencode(tmp_path)]
    assert files["stderr.txt"].splitlines() == [b"diagnostic"]
    assert reader.cancel(handle) == observation


def test_local_preserves_published_result_when_supervisor_exits_abnormally(tmp_path, monkeypatch):
    run = subprocess.run
    owners = []

    def lose_supervisor_exit(*args, **kwargs):
        owners.append(threading.current_thread())
        completed = run(*args, **kwargs)
        assert completed.returncode == 0
        return subprocess.CompletedProcess(completed.args, 1, completed.stdout, "lost final acknowledgement")

    monkeypatch.setattr(subprocess, "run", lose_supervisor_exit)
    runner = get_job_runner("local", directory=tmp_path)
    handle = runner.submit(JobSpec("run", "published", (sys.executable, "-c", "print('done')"), 10))
    terminal(runner, handle)
    owners[0].join(timeout=10)
    assert not owners[0].is_alive()
    assert runner.observe(handle).state == "succeeded"
    assert dict(runner.fetch_artifacts(handle).files)["stdout.txt"].splitlines() == [b"done"]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux detached descendant and wait receipt")
@pytest.mark.parametrize("stop", ["cancel", "deadline", "signal"])
def test_local_stops_and_reaps_detached_descendant(tmp_path, stop):
    child = "import time;time.sleep(60)"
    command = (
        "import os,pathlib,subprocess,sys,time;"
        f"p=subprocess.Popen([sys.executable,'-c',{child!r}],start_new_session=True);"
        "pathlib.Path('spawned').write_text(f'{p.pid} {os.getppid()}');time.sleep(60)"
    )
    runner = get_job_runner("local", directory=tmp_path)
    handle = runner.submit(
        JobSpec(
            "run",
            "owned",
            (sys.executable, "-c", command),
            2 if stop == "deadline" else 20,
            working_directory=str(tmp_path),
        )
    )
    deadline = time.monotonic() + 5
    saved = tmp_path / "spawned"
    while not saved.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    pid, owner = map(int, saved.read_text().split())
    if stop == "signal":
        os.kill(owner, signal.SIGTERM)
    if stop == "cancel":
        runner.cancel(handle)
    observation = terminal(runner, handle)
    assert observation.state == ("timed_out" if stop == "deadline" else "cancelled")
    cleanup = json.loads(dict(runner.fetch_artifacts(handle).files)["process-cleanup.json"])
    assert cleanup["remaining_children"] == [] and cleanup["model_waited"]
    assert any(item["wait_pid"] == pid for item in cleanup["descendants"])
    assert not Path(f"/proc/{pid}").exists()


def test_runner_selection_rejects_unknown_and_unbound_options(tmp_path):
    with pytest.raises(ValueError, match="Unknown job runner"):
        get_job_runner("batch")
    runner = get_job_runner("local", directory=tmp_path)
    spec = JobSpec("run", "job", ("echo",), 10)
    for unsupported in (
        replace(spec, image="example/worker"),
        replace(spec, backoff_limit=1),
        replace(spec, gpu_count=1),
    ):
        with pytest.raises(ValueError):
            runner.submit(unsupported)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform != "linux", reason="GPU leases require the Linux guard")
@pytest.mark.parametrize("revoked", [False, True])
def test_local_gpu_lease_rejects_another_command_and_releases_original_devices(tmp_path, revoked):
    with fake_pool(tmp_path / "pool", count=2) as (pool, config, _):
        devices = tuple(reversed(config["device_uuids"]))
        code = "import os;print(os.environ['CUDA_VISIBLE_DEVICES'])"
        setup, raw = _setup(tmp_path / "task", config, list(devices), code)
        value = cast(dict[str, Any], raw)
        origin = {**value["origin"], "owner_identity": processes.identity(os.getpid())}
        command = tuple(value["command"]["argv"])
        seen = []

        def authorize(current):
            assert current == origin
            seen.append(current["operation_id"])

        lease = GpuLease(
            run_id="run",
            command=command,
            working_directory=setup.parent,
            environment=value["command"]["env"],
            pool=pool,
            device_uuids=devices,
            origin=origin,
            source_refs=value["source_refs"],
            config_ref=value["config_ref"],
            guard_source_refs=value["guard_source_refs"],
            authorize=authorize,
            stop_requested=lambda: revoked,
        )
        runner = get_job_runner("local", directory=tmp_path / "jobs", gpu_lease=lambda spec: lease)
        spec = JobSpec("run", origin["operation_id"], command, 10, working_directory=str(setup.parent), gpu_count=2)
        with pytest.raises(ValueError, match="authorized"):
            runner.submit(replace(spec, command=("other",)))
        assert pool.inspect()["requests"] == []
        handle = runner.submit(spec)
        observation = terminal(runner, handle)
        files = dict(runner.fetch_artifacts(handle).files)
        if revoked:
            assert observation.state == "cancelled" and pool.inspect()["requests"] == []
            assert set(files) == {"result.json"}
            return
        assert observation.state == "succeeded", observation.reason
        assert files["stdout.txt"].decode().splitlines() == [",".join(devices)]
        request = json.loads(files["gpu-request.json"])
        release = json.loads(files["gpu-guard.json"])["resource"]
        assert seen and request["lease_id"] == release["lease_id"]
        assert release["status"] == pool.inspect()["requests"][0]["state"] == "released"


SPEC = JobSpec(
    "Run.Original",
    "train_1",
    ("python", "train.py", "$(HOME)"),
    90,
    image="registry.example:5000/ml/trainer:v1",
    gpu_count=2,
    backoff_limit=1,
)


def test_kubernetes_manifest_is_deterministic_and_binds_both_identities():
    manifest = render_manifest(SPEC, "work")
    assert manifest == render_manifest(SPEC, "work")
    assert manifest["apiVersion"] == "batch/v1" and manifest["kind"] == "Job"
    labels = {"ergora.io/run-id": SPEC.run_id, "ergora.io/job-id": SPEC.job_id}
    assert manifest["metadata"]["labels"] == manifest["spec"]["template"]["metadata"]["labels"] == labels
    assert manifest["metadata"]["name"] != render_manifest(replace(SPEC, run_id="Other"))["metadata"]["name"]
    assert (manifest["spec"]["activeDeadlineSeconds"], manifest["spec"]["backoffLimit"]) == (90, 1)
    pod = manifest["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    container = pod["containers"][0]
    assert container["command"] == ["python", "train.py", "$$(HOME)"]
    assert container["resources"] == {"requests": {"nvidia.com/gpu": "2"}, "limits": {"nvidia.com/gpu": "2"}}


@pytest.mark.parametrize(
    "changes",
    [
        {"timeout_seconds": 0},
        {"timeout_seconds": True},
        {"timeout_seconds": 2**32},
        {"backoff_limit": 7},
        {"backoff_limit": -1},
        {"gpu_count": False},
        {"gpu_count": -1},
        {"gpu_count": 1.5},
        {"job_id": "invalid/id"},
        {"run_id": "a" * 64},
        {"run_id": "-edge"},
        {"image": None},
        {"image": "-invalid"},
        {"image": "name; other"},
        {"working_directory": "relative"},
        {"command": ("",)},
    ],
)
def test_kubernetes_rejects_invalid_submissions_before_kubectl(changes):
    runner = KubernetesJobRunner(kubectl="unavailable-kubectl")
    with pytest.raises(ValueError):
        runner.submit(replace(SPEC, **changes))


class Kubectl:
    """Model one API server with separately identifiable Job and Pod objects."""

    def __init__(self):
        self.job: dict[str, Any] | None = None
        self.controller_label = "batch.kubernetes.io/controller-uid"
        self.deleted = False
        self.fail_delete = False
        self.pod_uid = "pod-uid"
        self.foreign = False
        self.calls: list[list[str]] = []
        self.pods_linger = False
        self.log = b"source output\n"

    def run(self, argv, *, input, stdout, stderr, timeout):
        assert argv[:2] == ["stub-kubectl", "--request-timeout=10s"] and timeout > 0
        args = argv[2:]
        self.calls.append(args)
        result = b""
        code = 0
        if args == ["config", "current-context"]:
            result = b"cluster-a\n"
        else:
            assert args[:4] == ["--context", "cluster-a", "--namespace", "work"]
            action = args[4:]
            if action == ["create", "-f", "-", "-o", "json"]:
                assert self.job is None
                self.job = json.loads(input)
                assert self.job is not None
                self.job["metadata"]["uid"] = "original-uid"
                self.job["spec"]["selector"] = {"matchLabels": {self.controller_label: "original-uid"}}
                result = json.dumps(self.job).encode()
            elif action[:2] == ["get", "job"]:
                assert "--ignore-not-found" in action
                if self.job is not None:
                    assert action[2] == self.job["metadata"]["name"]
                    result = json.dumps(self.job).encode()
                    if self.deleted:
                        self.job = None
            elif action[:2] == ["delete", "--raw"]:
                assert self.job
                assert action[2:] == ["/apis/batch/v1/namespaces/work/jobs/" + self.job["metadata"]["name"], "-f", "-"]
                assert json.loads(input) == {
                    "apiVersion": "v1",
                    "kind": "DeleteOptions",
                    "propagationPolicy": "Background",
                    "preconditions": {"uid": self.job["metadata"]["uid"]},
                }
                if self.fail_delete:
                    stderr.write(b"UID precondition failed")
                    code = 1
                else:
                    self.job["metadata"]["deletionTimestamp"] = "2025-01-01T00:00:00Z"
                    self.deleted = True
            elif action[:2] == ["get", "pods"]:
                assert action[2:] == ["-l", self.controller_label + "=original-uid", "-o", "json"]
                items = [
                    {
                        "metadata": {
                            "name": "original-1",
                            "namespace": "work",
                            "uid": "pod-uid",
                            "ownerReferences": [
                                {
                                    "kind": "Job",
                                    "controller": True,
                                    "uid": "foreign" if self.foreign else "original-uid",
                                }
                            ],
                        }
                    }
                ]
                result = json.dumps({"items": items if self.job is not None or self.pods_linger else []}).encode()
            elif action[:2] == ["logs", "pod/original-1"]:
                assert action[2:4] == ["-c", "job"] and action[-1].startswith("--limit-bytes=")
                result = self.log
            else:
                assert action == ["get", "pod", "original-1", "-o", "json"]
                result = json.dumps({"metadata": {"uid": self.pod_uid}}).encode()
        stdout.write(result)
        return subprocess.CompletedProcess(argv, code)


@pytest.fixture
def cluster(monkeypatch):
    server = Kubectl()
    monkeypatch.setattr(subprocess, "run", server.run)
    runner = get_job_runner("k8s", kubectl="stub-kubectl", namespace="work")
    return runner, server, runner.submit(SPEC)


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ({}, "pending"),
        ({"active": 1}, "running"),
        ({"failed": 1}, "pending"),
        ({"active": 1, "conditions": [{"type": "Complete", "status": "False"}]}, "running"),
        ({"conditions": [{"type": "Complete", "status": "True"}]}, "succeeded"),
        ({"conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"}]}, "failed"),
        ({"conditions": [{"type": "Failed", "status": "True", "reason": "DeadlineExceeded"}]}, "timed_out"),
        ({"conditions": [{"type": k, "status": "True"} for k in ("Complete", "Failed")]}, "unknown"),
    ],
)
def test_kubernetes_observations_require_terminal_conditions(cluster, status, state):
    runner, server, handle = cluster
    server.job["status"] = status
    observation = runner.observe(handle)
    assert observation.state == state and observation.returncode is None


def test_kubernetes_logs_and_cancellation_wait_for_original_deletion(cluster):
    runner, server, handle = cluster
    files = dict(runner.fetch_artifacts(handle).files)
    assert files["logs/original-1.txt"] == server.log
    assert json.loads(files["job.json"])["metadata"]["uid"] == handle.uid
    assert json.loads(files["pods.json"])["items"][0]["metadata"]["uid"] == "pod-uid"
    assert runner.cancel(handle).state == runner.observe(handle).state == "cancelled"
    assert server.job is None


def test_kubernetes_background_deletion_leaves_original_pods_draining(cluster):
    runner, server, handle = cluster
    server.pods_linger = True
    assert runner.cancel(handle).state == "cancelling"
    assert server.job is None and runner.observe(handle).state == "cancelling"
    server.pods_linger = False
    assert runner.observe(handle).state == "cancelled"


def test_kubernetes_cannot_cancel_replacement_or_treat_missing_as_success(cluster):
    runner, server, handle = cluster
    server.fail_delete = True
    with pytest.raises(RuntimeError, match="precondition"):
        runner.cancel(handle)
    assert runner.observe(handle).state == "pending"
    server.job["metadata"]["uid"] = "replacement"
    for operation in (runner.cancel, runner.observe, runner.fetch_artifacts):
        with pytest.raises(ValueError, match="UID changed"):
            operation(handle)
    server.job = None
    assert runner.cancel(handle).state == "missing"


def test_kubernetes_uses_original_controller_selector_for_pod_discovery(monkeypatch):
    server = Kubectl()
    server.controller_label = "controller-uid"
    monkeypatch.setattr(subprocess, "run", server.run)
    runner = KubernetesJobRunner(kubectl="stub-kubectl", namespace="work")
    handle = runner.submit(SPEC)
    assert handle.controller_label == "controller-uid"
    assert dict(runner.fetch_artifacts(handle).files)["logs/original-1.txt"] == server.log


def test_kubernetes_rejects_foreign_or_replaced_pod_logs(cluster):
    runner, server, handle = cluster
    server.foreign = True
    with pytest.raises(ValueError, match="original Kubernetes Job"):
        runner.fetch_artifacts(handle)
    assert all("logs" not in call for call in server.calls)
    server.foreign = False
    server.pod_uid = "replaced"
    with pytest.raises(ValueError, match="Pod UID changed"):
        runner.fetch_artifacts(handle)


def test_missing_kubectl_fails_visibly(tmp_path):
    with pytest.raises(FileNotFoundError):
        KubernetesJobRunner(kubectl=str(tmp_path / "absent")).submit(SPEC)
    with pytest.raises(ValueError, match="namespace"):
        KubernetesJobRunner(namespace="../other")
