"""Explicit native facts stay separate from saved training records and adoption."""

import importlib
import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from fixtures.registrations_support import make_training_runtime_installation

import ergora.experiments.service as training
import ergora.runtime.processes as processes
from ergora._paths import IMPORT_ROOT, PACKAGE_ROOT


@pytest.fixture(scope='module')
def installation(tmp_path_factory):
    return make_training_runtime_installation(tmp_path_factory)


def test_training_start_history_can_commit_while_the_original_rpc_is_parked(prepared, service):
    import time
    from concurrent.futures import ThreadPoolExecutor

    from ergora.storage.state import file_lock

    state, _, runtime, _, _, digest = prepared
    select, record = service
    revision = state.project('demo')['revision']
    select('held-start')
    directory = runtime / 'ergora/training-submissions'
    with ThreadPoolExecutor(max_workers=1) as pool:
        sender = pool.submit(training.start, state, 'demo', 'alpha', revision, digest)
        try:
            deadline = time.monotonic() + 20
            while not record.with_suffix('.held').exists():
                assert not sender.done() and time.monotonic() < deadline
                time.sleep(.02)
            with file_lock(directory / 'alpha.lock', blocking=False):
                unknown = training.submission(state, 'demo', 'alpha')
                assert unknown['status'] == 'unknown'
            peer = training.resume_start(state, 'demo', 'alpha', revision, unknown['intent_sha256'])
            assert peer['status'] == 'submitted' and not sender.done()
            original = (directory / 'alpha.result.json').read_bytes()
        finally:
            record.with_suffix('.continue').touch()
        assert sender.result(timeout=20) == peer
    assert (directory / 'alpha.result.json').read_bytes() == original
    assert json.loads(record.read_bytes())['starts'] == 1


@pytest.mark.parametrize('action', ['run-local', 'approve'])
def test_native_cli_keeps_the_original_loader_at_each_sdk_use(
        prepared_training_installation, tmp_path, action):
    import hashlib
    import os
    import venv

    pytest.importorskip('temporalio')
    # Expose Ergora alone: an installed wheel shares its import root with the optional SDK.
    (tmp_path / 'ergora').symlink_to(PACKAGE_ROOT, target_is_directory=True)
    state = tmp_path / 'native-state'
    spec = state / 'training/specs/alpha.json'
    spec.parent.mkdir(parents=True)
    manifest = state / 'training/manifests/alpha.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({'execution': {'operation': 'full-verify'}, 'runner_template_id': 'trusted'}))
    binding = {'experiment_id': 'alpha', 'manifest_sha': hashlib.sha256(manifest.read_bytes()).hexdigest(),
               'candidate_sha': 'b' * 40, 'baseline_sha': 'c' * 40}
    value = {'binding': binding, 'manifest_uri': (tmp_path / 'manifest.json').as_uri()}
    environment = {**os.environ, 'AGENTFLOW_STATE_DIR': str(state), 'AGENTFLOW_CONFIG_DIR': str(tmp_path / 'config'),
        'PYTHONPATH': str(tmp_path)}
    program = '''import json,sys
from pathlib import Path
from types import SimpleNamespace
from ergora.experiments import runner as training
action=sys.argv[1]
calls=[]
if action=='approve' and sys.argv[2]=='sdk':
    from ergora.experiments.temporal import connection
    from ergora.experiments.temporal.models import Binding
    binding=Binding(**json.loads((training.TRAINING/'specs/alpha.json').read_bytes())['binding'])
    class Handle:
        async def query(self, *args):
            return SimpleNamespace(phase='AWAITING_RELEASE', binding=binding, evidence_sha='d'*64)
    async def connect():
        return SimpleNamespace(get_workflow_handle=lambda wid:Handle())
    connection.connect=connect
    def send(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0)
    training.subprocess.run=send
arguments=([action,'alpha','--confirm-manifest-sha','0'*64] if action=='run-local'
           else [action,'alpha','--evidence-sha','d'*64])
try:
    from ergora.experiments.job_executor import run_local
    result=run_local('alpha','0'*64) if action=='run-local' else training.approve('alpha','d'*64)
    print(json.dumps({'result':result,'calls':calls}))
except (ValueError, TypeError, RuntimeError, ModuleNotFoundError) as error:
    print(json.dumps({'error_type':type(error).__name__,'error':str(error),'calls':calls}))
'''

    def run(python, mode):
        result = subprocess.run([str(python), '-B', '-P', '-c', program, action, mode], env=environment,
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    # Both branches execute the original client's Experiment/Binding validation.
    spec.write_text(json.dumps({**value, 'binding': {**binding, 'candidate_sha': 'invalid'}}))
    rejected = run(sys.executable, 'sdk')
    assert rejected['error_type'] == 'ValueError' and 'candidate_sha' in rejected['error']
    assert not rejected['calls'] and not (state / 'training/approvals').exists()
    spec.write_text(json.dumps(value))
    loaded = run(sys.executable, 'sdk')
    if action == 'run-local':
        assert loaded['error_type'] == 'Blocked' and 'Confirm the exact immutable manifest SHA' in loaded['error']
        assert not loaded['calls'] and not (state / 'training/jobs').exists()
    else:
        assert loaded['result'] is None and len(loaded['calls']) == 1
        assert loaded['calls'][0][1:4] == ['-m', 'ergora.experiments.temporal.client', 'release']
        approval, = (state / 'training/approvals').glob('*.json')
        saved = json.loads(approval.read_bytes())
        assert saved['binding'] == binding and saved['evidence_sha256'] == 'd' * 64
        before = approval.read_bytes()
    isolated = tmp_path / 'no-sdk'
    venv.EnvBuilder(with_pip=False).create(isolated)
    missing = run(isolated / 'bin/python', 'no-sdk')
    assert missing['error_type'] == 'ModuleNotFoundError' and 'temporalio' in missing['error']
    assert not missing['calls']
    if action == 'approve':
        assert approval.read_bytes() == before


@pytest.fixture
def runtime_client(monkeypatch):
    pytest.importorskip('temporalio')
    original = processes.run
    fixture = Path(__file__).parent / 'fixtures/training_runtime_client.py'

    def select(scenario):
        def invoke(argv, *args, **kwargs):
            if 'from ergora.experiments.status import main;main()' in argv:
                argv = list(argv)
                argv[-1] = f'import runpy;runpy.run_path({str(fixture)!r},run_name="__main__")'
                kwargs['env'] = {**kwargs['env'], 'ERGORA_TEST_TRAINING_RUNTIME': scenario}
            return original(argv, *args, **kwargs)
        monkeypatch.setattr(processes, 'run', invoke)
    return select


@pytest.mark.parametrize('scenario,phase,terminal', [
    ('running', 'AWAITING_RELEASE', False), ('gate-failed', 'GATE_FAILED', True),
    ('cancel-unconfirmed', 'CANCEL_UNCONFIRMED', True), ('integrated', 'INTEGRATION_TASK_CREATED', True),
    ('terminated', 'NEEDS_RECONCILIATION', True),
])
def test_native_domain_facts_are_run_pinned_without_mutating_the_registry(experiments, runtime_client, scenario, phase, terminal):
    state, definition, runtime, _, _ = experiments
    before = {p: p.read_bytes() for root in (runtime, Path(definition['execution']['config_directory']))
              for p in root.rglob('*') if p.is_file()}
    project = state.project('demo')
    runtime_client(scenario)
    observed = training.status(state, 'demo', 'alpha', run_id='original-run', timeout=5)
    assert observed['runtime_status'] == 'queried' and observed['phase'] == phase and observed['terminal'] is terminal
    assert observed['workflow_id'] == 'perf-experiment/alpha' and observed['run_id'] == 'original-run'
    assert observed['binding'] == json.loads((runtime / 'training/specs/alpha.json').read_bytes())['binding']
    assert state.project('demo') == project
    assert all(p.read_bytes() == value for p, value in before.items())
    offline = training.inspect(state, 'demo', 'alpha')
    assert offline['runtime_status'] == 'not_queried' and offline['experiment']['recorded_gate']['passed'] is False


def test_runtime_absence_is_distinct_from_a_connection_failure(experiments, runtime_client):
    state, _, _, _, _ = experiments
    runtime_client('not-found')
    result = training.status(state, 'demo', 'alpha')
    assert result['runtime_status'] == 'not_found' and result['run_id'] is None
    assert 'phase' not in result and 'terminal' not in result
    runtime_client('unavailable')
    with pytest.raises(ValueError, match='RPC failed: UNAVAILABLE'):
        training.status(state, 'demo', 'alpha')


@pytest.mark.parametrize('scenario,error', [
    ('input-collision', 'complete original Experiment differs'), ('numeric-collision', 'complete original Experiment differs'),
    ('missing-history', 'Original training input unavailable'), ('status-binding', 'status belongs to another binding'),
    ('outcome-binding', 'outcome belongs to another binding'), ('wrong-run', 'another run ID'), ('timeout', 'timed out'),
])
def test_inconsistent_runtime_is_an_error_without_using_saved_success(experiments, runtime_client, scenario, error):
    state, _, _, _, _ = experiments
    runtime_client(scenario)
    with pytest.raises(ValueError, match=error):
        training.status(state, 'demo', 'alpha', run_id='original-run', timeout=1)


def test_query_needs_the_fixed_native_family_and_optional_sdk(experiments, runtime_client, monkeypatch):
    state, definition, _, _, _ = experiments
    runtime_client('running')
    module = Path(definition['execution']['installation']) / 'compare_runs.py'
    original_bytes = module.read_bytes()
    module.write_bytes(original_bytes + b'\n# Changed native runtime\n')
    try:
        with pytest.raises(ValueError, match='Training comparator differs'):
            training.status(state, 'demo', 'alpha')
    finally:
        module.write_bytes(original_bytes)
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None if name == 'temporalio' else original(name))
    with pytest.raises(ValueError, match=r'install ergora\[temporal\]'):
        training.status(state, 'demo', 'alpha')


def test_cli_and_http_explicitly_query_the_same_native_run(experiments, runtime_client):
    pytest.importorskip('fastapi')
    from fastapi.testclient import TestClient

    from ergora.interfaces.cli import main
    from ergora.interfaces.web import create_app

    state, _, _, _, _ = experiments
    runtime_client('running')
    expected = training.status(state, 'demo', 'alpha')
    assert expected['run_id'] == 'training-run-1'
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        code = main(['--home', str(state.root), 'run', 'experiment', 'status', 'demo', 'alpha'])
    assert code == 0 and json.loads(stdout.getvalue()) == expected
    client = TestClient(create_app(state.root), base_url='http://127.0.0.1')
    response = client.get('/api/projects/demo/training/alpha/status')
    assert response.status_code == 200 and response.json() == expected
    assert client.get('/api/projects/demo/training/alpha/status', params={'run_id': 'original-run'}).json()['run_id'] == 'original-run'
    runtime_client('unavailable')
    failed = client.get('/api/projects/demo/training/alpha/status')
    assert failed.status_code == 400 and 'UNAVAILABLE' in failed.json()['error']


@pytest.fixture
def native_executor(experiments, prepared_training_installation):
    import os
    import sys

    if sys.platform != 'linux':
        pytest.skip('Native executor uses Linux/WSL2 flock')
    pytest.importorskip('temporalio')
    _, definition, runtime, _, _ = experiments
    installation, _ = prepared_training_installation
    folder = runtime / 'training/jobs/beta'
    (folder / 'started.json').unlink()
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
        AGENTFLOW_CONFIG_DIR=definition['execution']['config_directory'],
        AGENTFLOW_STATE_DIR=definition['execution']['state_directory'],
        PYTHONPATH=str(IMPORT_ROOT))
    script = Path(__file__).parent / 'fixtures/training_executor_client.py'

    def command(mode):
        return [sys.executable, '-B', '-P', str(script), mode, str(folder)]

    def run(mode):
        return subprocess.run(command(mode), env=environment, text=True, capture_output=True, timeout=15)

    return folder, environment, command, run


def test_native_admission_holds_the_original_lock_and_rejection_has_no_business_result(native_executor):
    import select

    folder, environment, command, run = native_executor
    request = (folder / 'request.json').read_bytes()
    with subprocess.Popen(command('hold-admission'), env=environment, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as holder:
        try:
            assert select.select([holder.stdout], [], [], 15)[0], 'Admission did not become ready'
            admitted = json.loads(holder.stdout.readline())
            assert admitted == {'admitted': json.loads(request), 'folder': str(folder)}
            competitor = run('no-hook')
            assert competitor.returncode == 0, competitor.stderr
            assert json.loads(competitor.stdout)['error_type'] == 'BlockingIOError'
            stdout, stderr = holder.communicate('\n', timeout=15)
            assert holder.returncode == 0, stderr
            assert json.loads(stdout)['error'] == 'Admission declined before business execution'
        finally:
            if holder.poll() is None:
                holder.kill()
                holder.communicate()
    assert (folder / 'request.json').read_bytes() == request
    assert {p.name for p in folder.iterdir()} == {'request.json', 'executor.lock'}


def test_native_started_written_after_outer_precheck_prevents_a_second_admission(native_executor):
    import select

    folder, environment, command, run = native_executor
    request = (folder / 'request.json').read_bytes()
    with subprocess.Popen(command('prechecked'), env=environment, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as pending:
        try:
            assert select.select([pending.stdout], [], [], 15)[0], 'Outer precheck did not finish'
            assert pending.stdout.readline().strip() == 'prechecked'
            crashed = run('manual-crash')
            assert crashed.returncode == 73, crashed.stderr
            started = (folder / 'started.json').read_bytes()
            stdout, stderr = pending.communicate('\n', timeout=15)
            assert pending.returncode == 0, stderr
            assert 'earlier executor started without a result' in json.loads(stdout)['error']
        finally:
            if pending.poll() is None:
                pending.kill()
                pending.communicate()
    assert (folder / 'request.json').read_bytes() == request and (folder / 'started.json').read_bytes() == started
    assert {p.name for p in folder.iterdir()} == {'request.json', 'executor.lock', 'started.json'}


@pytest.mark.parametrize('checkpoint', ['managed-directory', 'managed-link', 'started-link'])
def test_native_manual_entry_cannot_take_over_partial_or_uncertain_execution(native_executor, checkpoint):
    folder, _, _, run = native_executor
    if checkpoint == 'managed-directory':
        (folder / 'managed-execution').mkdir()
    else:
        name = 'started.json' if checkpoint == 'started-link' else 'managed-execution'
        (folder / name).symlink_to(folder / 'missing-publication')
    original = (folder / 'request.json').read_bytes()
    result = run('no-hook')
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['error_type'] == 'Blocked'
    assert not (folder / 'result.json').exists() and not (folder / 'repo.git').exists()
    assert (folder / 'request.json').read_bytes() == original


def test_native_clean_manual_execution_preserves_git_runner_negative_gate_and_completed_read(native_executor):
    folder, _, _, run = native_executor
    request = (folder / 'request.json').read_bytes()
    completed = run('run-clean')
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)['result']
    assert result['state'] == 'SUCCEEDED'
    gate = json.loads((folder / 'gate-report.json').read_bytes())
    assert gate['passed'] is False and 'did not produce evidence.json' in gate['summary']
    assert (folder / 'baseline/.git').is_file() and (folder / 'candidate/.git').is_file()
    assert (folder / 'run-output/execution.log').is_file()
    assert (folder / 'request.json').read_bytes() == request
    (folder / 'managed-execution').mkdir()
    before = {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    observed = run('completed')
    assert observed.returncode == 0, observed.stderr
    assert json.loads(observed.stdout)['result'] == result
    assert all(p.read_bytes() == raw for p, raw in before.items())
