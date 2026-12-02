import asyncio
import configparser
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import xmlrpc.client
from contextlib import nullcontext
from pathlib import Path

import pytest

import ergora.configuration.registrations as registrations
import ergora.native.resources as native_resources
import ergora.operations.services as services
from ergora.storage.state import State


def wait_for_fixture_log(runtime):
    deadline = time.monotonic() + 5
    path = runtime / "logs/temporal.log"
    while time.monotonic() < deadline:
        if path.exists():
            with path.open("rb") as stream:
                if b"fixture service ready" in stream.read(256):
                    return
        time.sleep(.05)
    raise AssertionError("The controlled service did not write its readiness marker")


@pytest.fixture
def stack(request):
    if sys.platform != "linux":
        pytest.skip("Supervisor services run in Linux/WSL2")
    pytest.importorskip("supervisor")
    # Unix socket paths have a platform byte limit; no persistent user data is stored here.
    with tempfile.TemporaryDirectory(prefix="ergora-svc-") as temporary:
        root = Path(temporary)
        installation = root / "installation with space 项目"
        for part in ("local", "upstream/platform"):
            shutil.copytree(native_resources.ROOT / "platform" / part, installation / part)
        binary = installation / ".venv/bin"
        binary.mkdir(parents=True)
        (binary / "python").symlink_to(sys.executable)
        (binary / "supervisord").symlink_to(Path(sys.executable).parent / "supervisord")
        runtime, config = root / "runtime", root / "config"
        if socket_bytes := getattr(request, "param", None):
            room = socket_bytes - len(os.fsencode(root / "ergora-services/s.sock")) - 1
            runtime = root / ("é" * (room // 2) + "x" * (room % 2))
            assert len(os.fsencode(runtime / "ergora-services/s.sock")) == socket_bytes
        (runtime / "logs").mkdir(parents=True)
        config.mkdir()
        (config / "supervisor.d").mkdir()
        (config / "platform.json").write_text('{"execution_enabled": false}', encoding="utf-8")
        env = dict(os.environ, AGENTFLOW_CONFIG_DIR=str(config), AGENTFLOW_STATE_DIR=str(runtime),
                   PYTHONPATH=str(installation / "local"))
        subprocess.run([sys.executable, "-c", "from agent_platform.setup import supervisor_config; supervisor_config()"], env=env, check=True)
        for path in (config / "supervisor.d").glob("*.ini"):
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(path)
            for section in parser.sections():
                parser[section].update(startsecs="0", stopwaitsecs="1", autorestart="false")
            with path.open("w", encoding="utf-8") as stream:
                parser.write(stream)
        (installation / "bin").mkdir()
        program = installation / "bin/temporal"
        program.write_text(f"#!{sys.executable}\n" + '''import os,signal,time
from pathlib import Path
root=Path(os.environ['AGENTFLOW_STATE_DIR'])
(root/'temporal.started').write_text(str(os.getpid()))
signal.signal(signal.SIGTERM,signal.SIG_IGN if (root/'ignore-term').exists() else lambda *_: exit(0))
print('fixture service ready',flush=True)
while True: time.sleep(.1)
''', encoding="utf-8")
        program.chmod(0o700)
        repo = root / "repo"
        repo.mkdir()
        env = dict(os.environ, GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.test",
                   GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.test")
        for argv in (["init"], ["-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "baseline"]):
            subprocess.run(["git", "-C", str(repo), *argv], env=env, check=True, capture_output=True)
        state = State(root / "control")
        definition = {"schema_version": 1, "id": "demo", "repo": str(repo), "templates": ["repository-governance"],
                      "execution": {"installation": str(installation), "config_directory": str(config), "state_directory": str(runtime)},
                      "tracker": {"kind": "local", "project": "local/demo"}, "allowed_paths": ["src"],
                      "checks": {key: [sys.executable, "-c", "pass"] for key in ("behavior", "architecture", "knowledge")},
                      "scope_policy": {"schema_version": 1, "protected_paths": [".git"]}}
        registrations.register(state, definition, 0)
        try:
            yield state, runtime, config
        finally:
            folder = runtime / "ergora-services"
            if (folder / "s.sock").exists():
                try:
                    services._rpc(folder / "s.sock", "shutdown")
                except xmlrpc.client.Fault as error:
                    if error.faultCode != 6:  # Supervisor has already entered SHUTDOWN_STATE.
                        raise
                deadline = time.monotonic() + 10
                while (folder / "s.sock").exists() and time.monotonic() < deadline:
                    time.sleep(.1)
                assert not (folder / "s.sock").exists(), "Fixture Supervisor did not stop"


def test_selected_start_is_idempotent_and_does_not_autostart_other_programs(stack, monkeypatch):
    state, runtime, config = stack
    original = (config / "supervisord.ini").read_bytes()
    result = services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    assert result["outcome"] == "confirmed" and result["task_readiness"] == "not_checked"
    states = {p["name"]: p for p in result["services"]}
    assert states["temporal"]["statename"] == "RUNNING"
    assert all(p["statename"] == "STOPPED" for name, p in states.items() if name != "temporal")
    managed = configparser.ConfigParser(interpolation=None)
    managed.read(runtime / "ergora-services/supervisord.ini")
    assert "from ergora.training.runtime.worker import main;main(" in managed["program:training-budget-worker"]["command"]
    assert "agent_platform.service training-worker" in managed["program:training-worker"]["command"]
    assert managed["program:training-budget-worker"]["stdout_logfile"] != managed["program:training-worker"]["stdout_logfile"]

    def refuse_launch_check(*_):
        pytest.fail("An existing Supervisor does not bind a temporary socket")

    monkeypatch.setattr(services, "_require_launch_socket_path", refuse_launch_check)
    assert services.status(state, "demo")["daemon"] == "running"
    again = services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    assert next(p for p in again["services"] if p["name"] == "temporal")["pid"] == states["temporal"]["pid"]
    assert (config / "supervisord.ini").read_bytes() == original
    stopped = services.control(state, "demo", "stop", ["temporal"], 1, confirm=True, timeout=5)
    assert stopped["outcome"] == "confirmed"
    assert next(p for p in stopped["services"] if p["name"] == "temporal")["statename"] == "STOPPED"
    assert services.control(state, "demo", "start", ["temporal"], 1, timeout=5)["outcome"] == "confirmed"
    assert services.control(state, "demo", "shutdown", [], 1, confirm=True, timeout=5)["outcome"] == "confirmed"


@pytest.mark.parametrize("stack", [103], indirect=True)
def test_shared_supervisor_refuses_socket_without_room_for_pid_suffix(stack, monkeypatch):
    state, runtime, _ = stack
    monkeypatch.setattr(services, "_PID_MAX_PATH", runtime / "unavailable-pid-max")
    with pytest.raises(ValueError, match=r"temporary \.PID suffix \(103 bytes, at most 99.*state_directory"):
        services.control(state, "demo", "start", ["temporal"], 1)
    folder = runtime / "ergora-services"
    assert {path.name for path in folder.iterdir()} <= {"lock"}
    assert services.status(state, "demo")["daemon"] == "not_running"
    assert not (runtime / "temporal.started").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux UNIX socket and PID allocation limits")
def test_campaign_supervisor_refuses_socket_without_room_for_pid_suffix(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="ergora-svc-") as temporary:
        root = Path(temporary)
        pid_max = root / "pid-max"
        pid_max.write_text("100000\n", encoding="ascii")
        monkeypatch.setattr(services, "_PID_MAX_PATH", pid_max)
        room = 103 - len(os.fsencode(root / "svc/s.sock")) - 1
        folder = root / ("é" * (room // 2) + "x" * (room % 2)) / "svc"
        folder.parent.mkdir()
        binding = {"project": "demo", "installation": str(root), "campaign": "one", "control_home": str(root)}
        with pytest.raises(ValueError, match=r"temporary \.PID suffix \(103 bytes, at most 101.*Campaign ID"):
            services.control_campaign_worker(folder, binding, "start", timeout=2, admit_start=nullcontext)
        assert not folder.exists()
        assert services.campaign_worker_status(folder, binding)["daemon"] == "not_running"
        assert services.control_campaign_worker(folder, binding, "stop", timeout=2,
                                                admit_start=nullcontext)["outcome"] == "confirmed"


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux process evidence for the managed Campaign Worker')
def test_campaign_worker_reports_a_real_unreaped_process_exit():
    from ergora.campaigns.worker_service import _generation

    with subprocess.Popen([sys.executable, '-c', 'pass']) as process:
        os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
        state, generation = _generation({'statename': 'RUNNING', 'pid': process.pid})
        assert state == 'exited' and generation['pid'] == process.pid


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux process evidence for the managed Campaign Worker')
@pytest.mark.parametrize('interruption', ['run', 'queue', 'worker_query'])
def test_managed_campaign_health_retains_earlier_verified_observations(tmp_path, monkeypatch, interruption):
    from types import SimpleNamespace

    pytest.importorskip('temporalio')
    from temporalio.client import WorkflowExecutionStatus, WorkflowQueryFailedError
    from temporalio.service import RPCError

    from ergora.campaigns import worker_service, workflow
    from ergora.runtime import processes

    scheduler = {'address': '127.0.0.1:1234', 'namespace': 'fixture'}
    opening = {'scheduler': scheduler, 'task_queue': 'original-campaign'}
    attempt = {'attempt_id': 'original-start'}
    files = SimpleNamespace(directory=tmp_path, home=tmp_path, project='demo', campaign='fixture',
                            load_stop=lambda *_: (None, None, None))
    registration = {'registration': {'definition': {'execution': {'installation': str(tmp_path)}}}}
    worker = {'name': services.CAMPAIGN_WORKER, 'pid': os.getpid(), 'statename': 'RUNNING'}
    poller = worker_service._poller(opening, processes.identity(os.getpid()))
    monkeypatch.setattr(services, 'campaign_worker_status',
                        lambda *_: {'daemon': 'running', 'services': [worker]})
    calls = []

    async def current(client, owner, original, start, run_id):
        assert (owner, original, start, run_id) == (files, opening, attempt, 'original-run')
        calls.append('run')
        if interruption == 'run':
            raise ConnectionError('Original Run read unavailable')
        status = WorkflowExecutionStatus.COMPLETED if interruption == 'queue' else WorkflowExecutionStatus.RUNNING
        return SimpleNamespace(run_id='verified-successor', query=query), SimpleNamespace(status=status), object()

    async def describe(request, **kwargs):
        calls.append('queue')
        assert request.task_queue.name == opening['task_queue'] and request.namespace == 'fixture'
        if interruption == 'queue':
            raise TimeoutError('Original Task Queue description unavailable')
        return SimpleNamespace(pollers=[SimpleNamespace(identity=poller)])

    async def query(handler, **kwargs):
        assert handler == workflow.Campaign.stop_capability
        calls.append('worker_query')
        raise WorkflowQueryFailedError('Original Worker readiness query unavailable')

    async def connect(selected):
        assert selected == opening
        return SimpleNamespace(namespace='fixture',
                               workflow_service=SimpleNamespace(describe_task_queue=describe))

    runtime = SimpleNamespace(connect=connect, current=current, stop_supported=workflow.stop_supported, RPCError=RPCError,
                              RPC_SECONDS=2, WorkflowExecutionStatus=WorkflowExecutionStatus)
    result = asyncio.run(worker_service.manage(files, opening, attempt, {'run_id': 'original-run'},
        registration, 'status', confirm=False, timeout=2, temporal=lambda: runtime))

    assert result['run_id'] == 'original-run' and result['start_attempt_id'] == 'original-start'
    assert result['worker'] == worker and result['outcome'] == 'observed'
    queue = result['queue']
    if interruption == 'run':
        assert calls == ['run']
        assert 'temporal_status' not in queue and 'current_run_id' not in queue
    else:
        assert queue['current_run_id'] == 'verified-successor'
        assert queue['temporal_status'] == ('COMPLETED' if interruption == 'queue' else 'RUNNING')
    if interruption in ('run', 'queue'):
        assert calls == (['run'] if interruption == 'run' else ['run', 'queue'])
        assert queue['status'] == 'unavailable' and 'poller_count' not in queue
        assert queue['managed_poller_report'] == 'unavailable'
        assert queue['reason'] == 'original_queue_unavailable'
        assert queue['managed_polling'] == ('unavailable' if interruption == 'run' else 'closed')
    else:
        assert calls == ['run', 'queue', 'worker_query']
        assert queue['status'] == 'observed' and queue['poller_count'] == 1
        assert queue['managed_poller_report'] == 'reported'
        assert queue['reason'] == 'original_worker_query_unavailable'
        assert queue['managed_polling'] == 'unavailable'


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the pinned local Temporal CLI')
def test_managed_campaign_worker_uses_original_run_and_drains(stack, monkeypatch):
    pytest.importorskip('temporalio')
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.testing import WorkflowEnvironment

    from ergora.campaigns import application, workflow
    from ergora.configuration import projects
    from ergora.runtime import processes
    from ergora.storage.state import file_lock

    state, runtime, _ = stack
    directory = state.root / 'campaigns/demo/one'
    folder = directory / 'svc'
    command = [sys.executable, '-m', 'ergora', '--home', str(state.root), 'run', 'campaign']

    async def cli(operation, *arguments, code=0):
        result = await asyncio.to_thread(subprocess.run, [*command, operation, 'demo', 'one', *map(str, arguments)],
                                         timeout=35, capture_output=True, text=True)
        expected = (code,) if isinstance(code, int) else code
        assert result.returncode in expected, result.stderr or result.stdout
        return json.loads(result.stdout) if result.stdout else result.stderr

    async def until(condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            result = await cli('worker-service', 'status')
            if condition(result):
                return result
            await asyncio.sleep(.1)
        pytest.fail(f'The original Campaign Worker state did not arrive: {result}')

    def ready(view):
        return view['queue']['managed_polling'] == 'observed'

    async def race_start(action):
        entered, released = threading.Event(), threading.Event()
        control = services.control_campaign_worker

        def park(*args, **kwargs):
            entered.set()
            assert released.wait(15)
            return control(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(services, 'control_campaign_worker', park)
            start = asyncio.create_task(application.manage_worker(state, 'demo', 'one', 'start'))
            try:
                if not await asyncio.to_thread(entered.wait, 10):
                    if start.done():
                        start.result()
                    pytest.fail('Worker start never reached its original control boundary')
                await action()
            finally:
                released.set()
                await asyncio.gather(start, return_exceptions=True)
            return start.result()

    async def reject_overtaking_stop():
        stop = await cli('worker-service', 'stop', '--confirm', code=1)
        assert stop['outcome'] == 'unconfirmed' and stop['control_reason'] == 'worker_control_busy'
        assert stop['daemon'] == 'not_running'

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(runtime / 'campaign-temporal.sqlite'),
        ) as env:
            scheduler = {'tool': 'temporal', 'address': env.client.service_client.config.target_host,
                         'namespace': env.client.namespace, 'task_queue': 'original-scheduler'}
            projects.bind(state, 'demo', 'scheduler', scheduler, 1)
            baseline = subprocess.check_output(['git', '-C', state.project('demo')['repo'], 'rev-parse', 'HEAD'],
                                               text=True).strip()
            plan = runtime / 'plan.json'
            plan.write_text(json.dumps({'schema_version': 1, 'goal': 'Read the original Worker',
                'acceptance': 'Observe a single original Run', 'evidence_format': 'Original History',
                'baseline_commit': baseline, 'limits': {'expires_at': int(time.time()) + 120}}))
            created = await cli('create', plan, '--revision', 2, '--plan-sha256', hashlib.sha256(plan.read_bytes()).hexdigest(),
                                '--confirm')
            projects.bind(state, 'demo', 'scheduler', {**scheduler, 'task_queue': 'different-current-queue'}, 2)
            start_evidence = {path: path.read_bytes() for path in directory.glob('start-*.json')}
            stopped = await cli('worker-service', 'status')
            assert stopped['queue']['poller_count'] == 0 and stopped['queue']['managed_polling'] == 'unavailable'
            try:
                started = await cli('worker-service', 'start', code=(0, 1))
                assert started['control_outcome'] == 'confirmed'
                first = await until(ready)
                assert first['queue']['scheduler'] == scheduler and first['queue']['task_queue'] == created['task_queue']
                duplicate = await cli('worker-service', 'start')
                assert duplicate['worker']['pid'] == first['worker']['pid']
                assert 'managed service owns the original' in await cli('worker', code=2)
                with file_lock(directory / '.start.lock', blocking=False):
                    busy = await cli('worker-service', 'stop', '--confirm', code=1)
                assert busy['outcome'] == 'unconfirmed' and busy['control_reason'] == 'campaign_control_busy'
                assert busy['worker']['pid'] == first['worker']['pid']
                daemon = (folder / 'supervisord.pid').read_bytes()
                original_worker = processes.identity(first['worker']['pid'])
                processes.notify_identity(original_worker, signal.SIGSTOP)
                try:
                    paused = await until(lambda view: view['queue']['managed_polling'] == 'suspended')
                    assert paused['worker']['statename'] == 'RUNNING'
                    assert paused['queue']['managed_poller_report'] == 'reported'
                finally:
                    processes.notify_identity(original_worker, signal.SIGCONT)
                await until(ready)
                processes.notify_identity(original_worker, signal.SIGKILL)
                new = await until(lambda view: ready(view) and view['worker']['pid'] != first['worker']['pid'])
                assert new['run_id'] == created['run_id'] and new['start_attempt_id'] == first['start_attempt_id']
                assert (folder / 'supervisord.pid').read_bytes() == daemon
                assert 'requires explicit --confirm' in await cli('worker-service', 'stop', code=2)
                stopped = await cli('worker-service', 'stop', '--confirm')
                assert stopped['daemon'] == 'not_running' and stopped['queue']['managed_polling'] == 'unavailable'
                assert stopped['queue']['temporal_status'] == 'RUNNING' and not (directory / 'stop-attempt.json').exists()

                original_current = workflow.current
                preflight_runs = []

                async def interrupt_preflight(client, files, opening, attempt, run_id):
                    preflight_runs.append(run_id)
                    if len(preflight_runs) == 1:
                        assert not (folder / 's.sock').exists()
                        raise RPCError('Temporary managed Worker preflight loss', RPCStatusCode.UNAVAILABLE, b'')
                    return await original_current(client, files, opening, attempt, run_id)

                with monkeypatch.context() as patch:
                    patch.setattr(workflow, 'current', interrupt_preflight)
                    assert (await race_start(reject_overtaking_stop))['control_outcome'] == 'confirmed'
                assert len(preflight_runs) > 1 and set(preflight_runs) == {created['run_id']}
                await until(ready)
                logs = folder / 'supervisord.log'
                before = None

                async def close_original():
                    nonlocal before
                    decision = await cli('stop', '--confirm')
                    assert decision['run_id'] == created['run_id'] and decision['stop']['receipt']['decision'] == 'accepted'
                    await until(lambda view: view['queue']['temporal_status'] == 'COMPLETED'
                                and view['worker']['statename'] == 'EXITED')
                    before = logs.read_bytes()

                with pytest.raises(ValueError, match='original Campaign Run has closed'):
                    await race_start(close_original)
                assert before is not None and logs.read_bytes() == before
                drained = await until(lambda view: view['queue']['temporal_status'] == 'COMPLETED'
                                      and view['worker']['statename'] == 'EXITED')
                assert drained['queue']['managed_polling'] == 'closed'
                assert 'original Campaign Run has closed' in await cli('worker-service', 'start', code=2)
                history = await env.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id']).fetch_history()
                assert sum(event.HasField('workflow_execution_started_event_attributes') for event in history.events) == 1
                assert sum(event.HasField('workflow_execution_update_accepted_event_attributes') for event in history.events) == 1
                assert not any(event.HasField('activity_task_scheduled_event_attributes') for event in history.events)
                assert all(path.read_bytes() == raw for path, raw in start_evidence.items())
            finally:
                final = await cli('worker-service', 'stop', '--confirm')
                assert final['daemon'] == 'not_running'

    asyncio.run(exercise())


def test_cycle_configuration_reuses_training_owner_without_autostart(stack):
    state, runtime, config = stack
    source = configparser.ConfigParser(interpolation=None)
    source.read(config / "supervisor.d/training-worker.ini")
    source["program:training-worker"]["environment"] = 'CYCLE_OWNER_MARKER="inherited"'
    with (config / "supervisor.d/training-worker.ini").open("w") as stream:
        source.write(stream)
    result = services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    cycle = next(item for item in result["services"] if item["name"] == "training-cycle-worker")
    assert cycle["statename"] == "STOPPED" and result["task_readiness"] == "not_checked"
    managed = configparser.ConfigParser(interpolation=None)
    managed.read(runtime / "ergora-services/supervisord.ini")
    program = managed["program:training-cycle-worker"]
    assert program["environment"] == source["program:training-worker"]["environment"]
    assert program["stdout_logfile"] != managed["program:training-budget-worker"]["stdout_logfile"]
    assert program["stderr_logfile"] != managed["program:training-worker"]["stderr_logfile"]


def test_old_running_supervisor_requires_explicit_restart_for_cycle_service(stack, monkeypatch):
    state, runtime, _ = stack
    # Start a real daemon with the pre-cycle program set, then restore the new client.
    with monkeypatch.context() as old:
        old.setattr(services, "NAMES", tuple(name for name in services.NAMES if name != "training-cycle-worker"))
        services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    original = (runtime / "ergora-services/supervisord.ini").read_bytes()
    monkeypatch.setattr(services.importlib.util, "find_spec", lambda _: object())
    with pytest.raises(ValueError, match="explicitly stop services, shutdown"):
        services.control(state, "demo", "start", ["training-cycle-worker"], 1, timeout=5)
    assert (runtime / "ergora-services/supervisord.ini").read_bytes() == original
    assert services.status(state, "demo")["daemon"] == "running"
    services.control(state, "demo", "shutdown", [], 1, confirm=True, timeout=5)
    restarted = services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    assert any(item["name"] == "training-cycle-worker" for item in restarted["services"])


def test_missing_sdk_rejects_cycle_start_but_keeps_offline_services_readable(stack, monkeypatch):
    state, runtime, _ = stack
    monkeypatch.setattr(services.importlib.util, "find_spec", lambda _: None)
    with pytest.raises(ValueError, match=r"ergora\[temporal\]"):
        services.control(state, "demo", "start", ["training-cycle-worker"], 1)
    assert services.status(state, "demo")["daemon"] == "not_running"
    assert not (runtime / "ergora-services/supervisord.ini").exists()
    assert services.control(state, "demo", "start", ["temporal"], 1, timeout=5)["outcome"] == "confirmed"


def test_logs_are_bounded_and_return_native_cursor_for_large_files(stack):
    state, runtime, _ = stack
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    # Sparse large file distinguishes seeking from loading the entire log.
    path = runtime / "logs/temporal.log"
    with path.open("r+b") as stream:
        tail = b"end of large fixture log\n"
        stream.seek(64 * 1024 * 1024 - 128)
        stream.write(b"x" * (128 - len(tail)) + tail)
    first = services.logs(state, "demo", "temporal", limit=128)
    assert len(first["text"].encode()) <= 128 and first["text"].endswith("end of large fixture log\n")
    assert first["overflow"] is True
    with path.open("ab") as stream:
        stream.write(b"next chunk\n")
    following = services.logs(state, "demo", "temporal", offset=first["next_offset"], limit=128)
    assert following["text"] == "next chunk\n" and following["next_offset"] > first["next_offset"]
    assert services.logs(state, "demo", "temporal", offset=following["next_offset"], limit=128)["text"] == ""
    path.write_text("rotated log\n", encoding="utf-8")
    rotated = services.logs(state, "demo", "temporal", offset=following["next_offset"], limit=128)
    assert rotated["rotated"] is True and rotated["text"] == "rotated log\n"


def test_shutdown_reconciles_a_daemon_already_shutting_down(stack):
    state, runtime, _ = stack
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    services._rpc(runtime / "ergora-services/s.sock", "shutdown")
    result = services.control(state, "demo", "shutdown", [], 1, confirm=True, timeout=5)
    assert result["outcome"] == "confirmed" and result["daemon"] == "not_running"


def test_non_utf8_bytes_are_visible_with_replacement(stack):
    state, runtime, _ = stack
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    with (runtime / "logs/temporal.log").open("ab") as stream:
        stream.write(b"\xffbinary log bytes")
    assert "\ufffdbinary log bytes" in services.logs(state, "demo", "temporal")["text"]


def test_utf8_default_window_and_partial_append_keep_character_boundaries(stack):
    state, runtime, _ = stack
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    path = runtime / "logs/temporal.log"
    path.write_text("文" * 4000, encoding="utf-8")
    report = services.logs(state, "demo", "temporal")
    assert report["text"] == "文" * 2730 and report["next_offset"] == 12000
    assert report["bytes_read"] == 8192 and report["pending_bytes"] == 0
    with path.open("ab") as stream:
        stream.write("中".encode()[:2])
    partial = services.logs(state, "demo", "temporal", offset=12000, limit=4)
    assert partial["text"] == "" and partial["pending_bytes"] == 2 and partial["next_offset"] == 12000
    with path.open("ab") as stream:
        stream.write("中".encode()[2:])
    complete = services.logs(state, "demo", "temporal", offset=partial["next_offset"], limit=4)
    assert complete["text"] == "中" and complete["next_offset"] == 12003
    with path.open("ab") as stream:
        stream.write("文".encode() + "😀".encode()[:1])
    first = services.logs(state, "demo", "temporal", offset=12003, limit=4)
    assert first["text"] == "文" and first["pending_bytes"] == 1 and first["next_offset"] == 12006
    with path.open("ab") as stream:
        stream.write("😀".encode()[1:])
    second = services.logs(state, "demo", "temporal", offset=first["next_offset"], limit=4)
    assert second["text"] == "😀" and second["pending_bytes"] == 0 and second["next_offset"] == 12010
    overflow = services.logs(state, "demo", "temporal", offset=12003, limit=4)
    assert overflow["overflow"] is True and overflow["text"] == "😀" and overflow["next_offset"] == 12010


def test_nonregular_native_log_cannot_block_reader(stack):
    state, runtime, _ = stack
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    path = runtime / "logs/temporal.log"
    path.unlink()
    os.mkfifo(path)
    with pytest.raises(ValueError, match="regular native file"):
        services.logs(state, "demo", "temporal")


def test_symlinked_native_log_is_rejected(stack):
    state, runtime, _ = stack
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    secret = runtime / "outside-secret.txt"
    secret.write_text("do-not-read", encoding="utf-8")
    path = runtime / "logs/temporal.log"
    path.unlink()
    path.symlink_to(secret)
    with pytest.raises(ValueError, match="regular native file"):
        services.logs(state, "demo", "temporal")


def test_stop_retry_waits_for_real_stopping_process(stack, monkeypatch):
    state, runtime, config = stack
    (runtime / "ignore-term").touch()
    path = config / "supervisor.d/temporal.ini"
    path.write_text(path.read_text().replace("stopwaitsecs = 1", "stopwaitsecs = 3"))
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    wait_for_fixture_log(runtime)
    original = services._rpc
    calls = []
    def rpc(path, method, *args, **kwargs):
        if method == "stopProcess":
            calls.append(method)
        return original(path, method, *args, **kwargs)
    monkeypatch.setattr(services, "_rpc", rpc)
    first = services.control(state, "demo", "stop", ["temporal"], 1, confirm=True, timeout=1)
    assert first["outcome"] == "unconfirmed"
    assert next(p for p in first["services"] if p["name"] == "temporal")["statename"] == "STOPPING"
    second = services.control(state, "demo", "stop", ["temporal"], 1, confirm=True, timeout=5)
    assert second["outcome"] == "confirmed" and calls == ["stopProcess"]


def test_mutations_require_revision_confirmation_and_consistent_registration(stack):
    state, _, config = stack
    with pytest.raises(ValueError, match="confirmation"):
        services.control(state, "demo", "stop", ["temporal"], 1)
    with pytest.raises(ValueError, match="revision"):
        services.control(state, "demo", "start", ["temporal"], 0)
    with pytest.raises(ValueError, match="revision"):
        services.control(state, "demo", "start", ["temporal"], 1.0)
    with pytest.raises(ValueError, match="explicit distinct"):
        services.control(state, "demo", "start", [], 1)
    path = config / "projects/demo.json"
    path.write_text('{}', encoding="utf-8")
    with pytest.raises(ValueError, match="registration files differ"):
        services.control(state, "demo", "start", ["temporal"], 1)


def test_legacy_stack_and_wrong_control_owner_are_not_taken_over(stack):
    state, runtime, _ = stack
    legacy = runtime / "supervisor.sock"
    legacy.touch()
    with pytest.raises(ValueError, match="original Supervisor"):
        services.control(state, "demo", "start", ["temporal"], 1)
    with pytest.raises(ValueError, match="original Supervisor"):
        services.control(state, "demo", "stop", ["temporal"], 1, confirm=True)
    assert services.status(state, "demo")["legacy_socket_present"] is True
    legacy.unlink()
    folder = runtime / "ergora-services"
    (folder / "owner.json").write_text('{}', encoding="utf-8")
    with pytest.raises(ValueError, match="different control"):
        services.control(state, "demo", "start", ["temporal"], 1)


def test_stale_pid_and_stopping_service_are_not_treated_as_restartable(stack, monkeypatch):
    state, runtime, _ = stack
    folder = runtime / "ergora-services"
    folder.mkdir()
    (folder / "supervisord.pid").write_text("123", encoding="utf-8")
    result = services.control(state, "demo", "start", ["temporal"], 1, timeout=1)
    assert result["outcome"] == "unconfirmed"
    (folder / "supervisord.pid").unlink()
    services.control(state, "demo", "start", ["temporal"], 1, timeout=5)
    original = services._snapshot
    def stopping(folder):
        result = original(folder)
        for item in result["services"]:
            if item["name"] == "temporal":
                item["statename"] = "STOPPING"
        return result
    monkeypatch.setattr(services, "_snapshot", stopping)
    with pytest.raises(ValueError, match="Stop is not confirmed"):
        services.control(state, "demo", "start", ["temporal"], 1)
    stopped = services.control(state, "demo", "stop", ["temporal"], 1, confirm=True, timeout=1)
    assert stopped["outcome"] == "unconfirmed"


def test_absent_selected_program_does_not_partially_start_other_selection(stack):
    state, runtime, config = stack
    (config / "supervisor.d/mlflow.ini").unlink()
    with pytest.raises(ValueError, match="absent"):
        services.control(state, "demo", "start", ["temporal", "mlflow"], 1, timeout=5)
    assert all(item["statename"] == "STOPPED" for item in services.status(state, "demo")["services"])
    assert not (runtime / "temporal.started").exists()


def test_api_and_cli_share_status_and_protected_mutations(stack):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from ergora.interfaces.web import create_app
    state, _, _ = stack
    client = TestClient(create_app(state.root), base_url="http://127.0.0.1")
    uri = "/api/projects/demo/services"
    assert client.get(uri).json() == services.status(state, "demo")
    body = {"action": "start", "names": ["temporal"], "revision": 1, "timeout": 5}
    assert client.post(uri, json=body).status_code == 403
    result = client.post(uri, json=body, headers={"X-Ergora-Request": "1"})
    assert result.status_code == 200 and result.json()["outcome"] == "confirmed"
    response = client.get(uri + "/temporal/logs?limit=1024")
    assert response.status_code == 200 and response.json()["requested_bytes"] == 1024
    observed = subprocess.run([sys.executable, "-m", "ergora", "--home", str(state.root), "ops", "services", "status", "demo"], capture_output=True, text=True, timeout=10)
    assert observed.returncode == 0, observed.stderr
    assert json.loads(observed.stdout) == services.status(state, "demo")


@pytest.mark.skipif(sys.platform == "linux", reason="Native unsupported-platform check")
def test_native_windows_reports_wsl_requirement(tmp_path):
    with pytest.raises(ValueError, match="WSL2"):
        services.status(State(tmp_path), "unused")


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_text_window_rejects_sizes_smaller_than_a_utf8_character(tmp_path, limit):
    with pytest.raises(ValueError, match="4–65536"):
        services.logs(State(tmp_path), "unused", "temporal", limit=limit)


@pytest.mark.skipif(sys.platform != "linux", reason="Unix Supervisor transport")
def test_lost_mutating_rpc_response_is_not_automatically_replayed():
    with tempfile.TemporaryDirectory(prefix="ergora-rpc-") as temporary:
        path = Path(temporary) / "s.sock"
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            server.listen()
            server.settimeout(.5)
            received = []
            def consume():
                while True:
                    try:
                        connection, _ = server.accept()
                    except TimeoutError:
                        return
                    with connection, connection.makefile("rb") as stream:
                        length = 0
                        while line := stream.readline():
                            if line == b"\r\n":
                                break
                            if line.lower().startswith(b"content-length:"):
                                length = int(line.split(b":", 1)[1])
                        received.append(stream.read(length))
                        # The request reached the server, but its response is lost.
            worker = threading.Thread(target=consume)
            worker.start()
            try:
                with pytest.raises(http.client.RemoteDisconnected):
                    services._rpc(path, "startProcess", "temporal", False, timeout=.2)
            finally:
                worker.join(timeout=2)
            assert not worker.is_alive() and len(received) == 1


@pytest.mark.skipif(sys.platform != "linux", reason="POSIX symlink and managed state directory checks")
def test_services_owner_rejects_symlink_and_logs_confined_to_state_directory(tmp_path, monkeypatch):
    real = tmp_path / "real-owner.json"
    real.write_text("{}", encoding="utf-8")
    link = tmp_path / "owner.json"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="symlink"):
        services._read_owner(link)

    state_dir = tmp_path / "managed-state"
    folder = state_dir / "services"
    folder.mkdir(parents=True)
    outside = tmp_path / "outside.log"
    outside.write_text("secret\n", encoding="utf-8")
    execution = {"state_directory": str(state_dir)}
    monkeypatch.setattr(services, "_context", lambda state, project_id: (None, execution, folder))
    monkeypatch.setattr(services, "_rpc", lambda sock, method, name: {"stdout_logfile": str(outside)})
    with pytest.raises(ValueError, match="inside the managed state directory"):
        services.logs(State(tmp_path / "home"), "demo", "temporal")
