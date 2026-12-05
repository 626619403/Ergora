"""An accepted native start is never repeated after a lost acknowledgement."""

import hashlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout, suppress
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.registrations_support import make_training_runtime_installation
from fixtures.training_cycle_support import (
    assert_budget_process_stopped,
    move_registration,
    native_budget_create,
    recorded_process_is_active,
    stop_controller_test_owner,
    wait_budget_stopped,
)

import ergora
import ergora.configuration.installation as native_resources
import ergora.configuration.projects as projects
import ergora.configuration.registration_files as native_registration
import ergora.experiments.registered_process as training_native
import ergora.experiments.service as training
import ergora.runtime.processes as processes
from ergora._paths import IMPORT_ROOT, PACKAGE_ROOT


@pytest.fixture(scope='module')
def installation(tmp_path_factory):
    return make_training_runtime_installation(tmp_path_factory)


def test_original_action_observation_preserves_the_selected_owner_receipt(tmp_path, monkeypatch):
    from ergora.agents import check_operations as development_native
    from ergora.runtime import action_observations as actions

    development_native.register_action_observers()
    training_native.register_action_observers()
    project = {'id': 'demo', 'revision': 8}
    fixed = actions.FixedCheckStatus('check', 'a' * 64, verify_pending=True)
    check_receipt = {'operation_id': 'check', 'job_sha256': 'a' * 64, 'project': 'demo',
                     'project_revision': 7, 'status': 'attempted'}
    monkeypatch.setattr(development_native, 'task_fixed_candidate_check',
                        lambda *args, **kwargs: check_receipt)
    assert actions.observe(fixed, project, tmp_path) is check_receipt
    check_receipt['job_sha256'] = 'b' * 64
    with pytest.raises(ValueError, match='Fixed-check receipt differs'):
        actions.observe(fixed, project, tmp_path)

    managed = actions.TrainingExecutionStatus('alpha')
    lease = {'status': 'unknown', 'release_ref': None}
    training_receipt = {'records': {'request': {'project': 'demo', 'experiment_id': 'alpha'}},
                        'local_gpu_lease': lease, 'execution_success': None}
    monkeypatch.setattr(training_native, 'training_execution', lambda *args: training_receipt)
    assert actions.observe(managed, project, tmp_path) is training_receipt
    training_receipt['records']['request']['experiment_id'] = 'other'
    with pytest.raises(ValueError, match='Training execution request differs'):
        actions.observe(managed, project, tmp_path)
    with pytest.raises(ValueError, match='does not support a caller-owned reader window'):
        actions.observe(managed, project, tmp_path, deadline=100)
    with pytest.raises(ValueError, match='Unsupported original action observation'):
        actions.observe('stop', project, tmp_path)


def test_action_observation_fails_closed_when_observer_is_unregistered(tmp_path, monkeypatch):
    from ergora.runtime import action_observations as actions

    monkeypatch.delitem(actions._OBSERVERS, actions.FixedCheckStatus, raising=False)
    fixed = actions.FixedCheckStatus('check', 'a' * 64, verify_pending=True)
    with pytest.raises(ValueError, match='Unsupported original action observation'):
        actions.observe(fixed, {'id': 'demo', 'revision': 1}, tmp_path)


@pytest.mark.parametrize('historical_execution', [False, True], ids=['plain-runner', 'no-readback-field'], indirect=True)
def test_execution_history_is_sdk_free_and_survives_missing_installation(historical_execution, capsys):
    from ergora.interfaces.cli import main

    state, definition, runtime, _ = historical_execution
    original = Path(definition['execution']['installation'])
    moved = original.with_name(original.name + '-unavailable')
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    with state.connect() as db:
        database = list(db.iterdump())
    original.rename(moved)
    try:
        assert main(['--home', str(state.root), 'run', 'experiment', 'execution', 'demo', 'alpha']) == 0
        result = json.loads(capsys.readouterr().out)
    finally:
        moved.rename(original)
    assert result['reap_record_observed'] is True
    assert result['executor_stop_confirmed'] is (True if sys.platform == 'linux' else None)
    assert result['runtime_status'] == 'not_queried' and result['execution_authorized'] is False
    assert result['current_sources']['status'] == 'unavailable_or_changed'
    assert result['execution_success'] is None and 'local_gpu_lease' not in result
    orphan = runtime / 'training/jobs/alpha/managed-execution/gpu-lease.json'
    orphan.write_bytes(b'{}')
    try:
        observed = training.execution(state, 'demo', 'alpha')
        assert observed['executor_stop_confirmed'] is result['executor_stop_confirmed']
        lease = observed['local_gpu_lease']
        assert lease['status'] == 'unknown' and lease['release_ref'] is None and lease['read_only'] is True
        assert 'local GPU lease selection' in lease['reason']
        assert orphan.read_bytes() == b'{}'
    finally:
        orphan.unlink()
    assert all(p.read_bytes() == raw for p, raw in before.items())
    with state.connect() as db:
        assert list(db.iterdump()) == database


@pytest.mark.skipif(sys.platform != 'linux', reason='Read-only durable directory observation requires Linux')
def test_visible_stop_needs_same_file_sync_and_reread(historical_execution):
    state, _, runtime, _ = historical_execution
    entrypoint = '''import json,sys,os
from pathlib import Path
from ergora.experiments.execution_records import ExecutionRecords
p=json.load(sys.stdin)
c=ExecutionRecords(p['project'],p['experiment_id'],p['control_home']).load()
def fail(fd): raise OSError('Controlled existing-file sync failure')
os.fsync=fail
print(json.dumps(c.observe(durable=True)))
'''
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    uncertain = training_native._training_reader(state.project('demo'), entrypoint,
        {'project': state.project('demo'), 'experiment_id': 'alpha', 'control_home': str(state.root)})
    assert uncertain['reap_record_observed'] is True and uncertain['executor_stop_confirmed'] is None
    recovered = training.execution(state, 'demo', 'alpha')
    assert recovered['executor_stop_confirmed'] is True
    assert recovered['raw_sha256'] == uncertain['raw_sha256']
    assert all(p.read_bytes() == raw for p, raw in before.items())


@pytest.mark.parametrize('mutation', ['numeric-identity', 'native-runner', 'foreign-ack', 'duplicate', 'fifo'])
def test_execution_reader_rejects_inconsistent_original_chain(historical_execution, mutation):
    state, _, runtime, folder = historical_execution
    if mutation == 'fifo' and sys.platform != 'linux':
        pytest.skip('FIFO open protection is a Linux contract')
    path = folder / 'request.json'
    if mutation == 'numeric-identity':
        value = json.loads(path.read_bytes())
        value['project_revision'] = True
        path.write_text(json.dumps(value))
    elif mutation == 'native-runner':
        path = folder.parent / 'request.json'
        value = json.loads(path.read_bytes())
        value['runner']['timeout_seconds'] += 1
        path.write_text(json.dumps(value))
    elif mutation == 'foreign-ack':
        path = folder / 'ack.json'
        value = json.loads(path.read_bytes())
        value['attempt_sha256'] = '0' * 64
        path.write_text(json.dumps(value))
    elif mutation == 'duplicate':
        path.write_text(path.read_text().replace('{', '{"schema_version":1,', 1))
    else:
        path.unlink()
        os.mkfifo(path)
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    with pytest.raises(ValueError):
        training.execution(state, 'demo', 'alpha')
    assert all(p.read_bytes() == raw for p, raw in before.items())


@pytest.mark.skipif(sys.platform != 'linux', reason='Original budget publication locks require Linux')
def test_owner_observers_share_the_initialization_read_lock(historical_execution):
    state, _, _, folder = historical_execution
    entrypoint = '''import fcntl,json,os,sys
from pathlib import Path
from ergora.runtime import processes
from ergora.experiments.execution_records import owner_active
p=json.load(sys.stdin);d=Path(p['control_home'])/'observer-probe';d.mkdir()
o={"schema_version":2,"intent_sha256":"a"*64,"authorization_sha256":"b"*64,
   **processes.identity(os.getpid()),"context_sha256":"c"*64,"execution_capability":None}
(d/'owner.json').write_text(json.dumps(o))
with (d/'lock').open('w') as lock,(d/'initializing.lock').open('w') as ready:
 fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 fcntl.flock(ready,fcntl.LOCK_EX|fcntl.LOCK_NB)
 initializing=owner_active(d/'owner.json',o)
 fcntl.flock(ready,fcntl.LOCK_SH)
 shared=owner_active(d/'owner.json',o)
print(json.dumps({'initializing':initializing,'shared_observer':shared}))
'''
    observed = training_native._training_reader(state.project('demo'), entrypoint, {'control_home': str(state.root)})
    assert observed == {'initializing': False, 'shared_observer': True}


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_original_registration_unknown_start_reconciles_without_resending_or_holding_db(prepared, service, monkeypatch):
    state, definition, runtime, _, _, digest = prepared
    select, record = service
    # Registration, start and current revisions are intentionally all different.
    projects.bind(state, 'demo', 'memory', {'tool': 'sqlite'}, state.project('demo')['revision'])
    start_revision = state.project('demo')['revision']
    select('lost-ack')
    with pytest.raises(ValueError, match='UNAVAILABLE'):
        training.start(state, 'demo', 'alpha', start_revision, digest)
    selected, current = move_registration(prepared)
    (runtime / 'training/specs/alpha.json').unlink()
    (Path(definition['execution']['config_directory']) / 'training-runners/trusted.json').unlink()
    original = training_native.training_submission
    rpc_reservations = []

    def unlocked(project, *args, **kwargs):
        if args[1] == 'resume':
            with state.connect() as db:
                db.execute('BEGIN IMMEDIATE')
            rpc_reservations.append(True)
        return original(project, *args, **kwargs)

    monkeypatch.setattr(training_native, 'training_submission', unlocked)
    unknown = training.submission(state, 'demo', 'alpha', original_registration=selected)
    assert unknown['status'] == 'unknown' and unknown['submitted_revision'] == start_revision
    context = unknown['original_registration']
    assert context['registration_project_revision'] < start_revision < context['current_project_revision']
    assert unknown['project_revision'] == current['revision']
    assert context['execution'] == definition['execution']
    checkpoints = {p: p.read_bytes() for p in (runtime / 'ergora/training-submissions').glob('*')}
    for scenario, error in [('not-found', None), ('unavailable', 'UNAVAILABLE'), ('foreign-memo', 'matching intent memo'),
                            ('input-collision', 'complete original Experiment differs')]:
        select(scenario)
        if error:
            with pytest.raises(ValueError, match=error):
                training.resume_start(state, 'demo', 'alpha', current['revision'], unknown['intent_sha256'],
                                      original_registration=selected)
        else:
            missing = training.resume_start(state, 'demo', 'alpha', current['revision'], unknown['intent_sha256'],
                                            original_registration=selected)
            assert missing['status'] == 'unknown' and missing['reconciliation'] == 'not_found'
        assert all(p.read_bytes() == raw for p, raw in checkpoints.items())
    select('accepted')
    recovered = training.resume_start(state, 'demo', 'alpha', current['revision'], unknown['intent_sha256'],
                                      original_registration=selected)
    assert recovered['status'] == 'submitted' and recovered['intent_sha256'] == unknown['intent_sha256']
    assert json.loads(record.read_bytes())['starts'] == 1 and len(rpc_reservations) == 5
    assert not Path(current['registration']['definition']['execution']['state_directory']).exists()
    assert state.project('demo') == current


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_original_prepared_start_is_readable_and_fenceable_but_cannot_dispatch(prepared, monkeypatch, capsys):
    pytest.importorskip('temporalio')
    if sys.platform != 'linux':
        pytest.skip('Native training recovery requires Linux/WSL2')
    from ergora.interfaces.cli import main

    state, _, runtime, _, _, digest = prepared
    training_native.training_submission(state.project('demo'), state.root, 'prepare',
                                  {'experiment_id': 'alpha', 'manifest_sha256': digest}, timeout=20)
    selected, current = move_registration(prepared)
    args = ['--home', str(state.root), 'run', 'experiment', 'submission', 'demo', 'alpha',
            '--original-registration', selected['operation_id'], '--registration-intent-sha256', selected['intent_sha256']]
    assert main(args) == 2
    capsys.readouterr()
    assert main([*args, '--confirm']) == 0
    observed = json.loads(capsys.readouterr().out)
    assert observed['status'] == 'prepared'
    for revision in (current['revision'] - 1, current['revision']):
        with pytest.raises(ValueError, match='revision changed|without its original attempt'):
            training.resume_start(state, 'demo', 'alpha', revision, observed['intent_sha256'], original_registration=selected)
    project = training._project(state, 'demo', selected)
    for operation in ('prepare', 'check', 'dispatch'):
        with pytest.raises(ValueError, match='only original start reconciliation'):
            training_native.training_submission(project, state.root, operation,
                {'experiment_id': 'alpha', 'manifest_sha256': digest, 'intent_sha256': observed['intent_sha256']}, timeout=20)
    with pytest.raises(ValueError, match='limited to submission reconciliation'):
        training_native.training_release(project, state.root, 'status', {'experiment_id': 'alpha'}, timeout=20)
    with pytest.raises(ValueError, match='existing matching start intent'):
        training.fence_start(state, 'demo', 'beta', current['revision'], digest, confirm=True, original_registration=selected)
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None if name == 'temporalio' else original(name))
    assert training.submission(state, 'demo', 'alpha', original_registration=selected) == observed
    monkeypatch.setattr(importlib.util, 'find_spec', original)
    fenced = training.fence_start(state, 'demo', 'alpha', current['revision'], digest, confirm=True, original_registration=selected)
    assert fenced['status'] == 'fenced' and fenced['intent_sha256'] == observed['intent_sha256']
    assert not (runtime / 'training/fences/beta.json').exists()
    assert not (runtime / 'ergora/training-submissions/alpha.attempt.json').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Original training preparation requires Linux/WSL2')
def test_original_registration_is_rechecked_in_the_selected_training_process(prepared, monkeypatch):
    state, _, runtime, _, _, digest = prepared
    training_native.training_submission(state.project('demo'), state.root, 'prepare',
                                  {'experiment_id': 'alpha', 'manifest_sha256': digest}, timeout=20)
    selected, _ = move_registration(prepared)
    result = state.root / 'registrations/demo' / (selected['operation_id'] + '.result.json')
    original = processes.run

    def replace(*args, **kwargs):
        value = json.loads(result.read_bytes())
        value['status'] = 'not-published'
        result.write_text(json.dumps(value))
        return original(*args, **kwargs)

    monkeypatch.setattr(processes, 'run', replace)
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    with pytest.raises(ValueError, match='matching complete published intent'):
        training.submission(state, 'demo', 'alpha', original_registration=selected)
    assert {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()} == before


def test_local_submission_inspection_does_not_require_the_optional_sdk(prepared, monkeypatch):
    state, _, _, _, _, _ = prepared
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None if name == 'temporalio' else original(name))
    result = training.submission(state, 'demo', 'alpha')
    assert result['status'] == 'not_recorded' and result['runtime_status'] == 'not_queried'


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
def test_start_check_is_sdk_free_and_cli_preserves_original_sources(prepared, monkeypatch, capsys):
    from ergora.interfaces.cli import main

    state, definition, runtime, _, _, digest = prepared
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None if name == 'temporalio' else original(name))
    config = Path(definition['execution']['config_directory'])
    before = {path: path.read_bytes() for root in (runtime, config) for path in root.rglob('*') if path.is_file()}
    with state.connect() as db:
        database = list(db.iterdump())
    checked = training.check_start(state, 'demo', 'alpha', digest)
    assert checked['ready_for_new_start'] and checked['read_only'] and not checked['execution_authorized']
    assert checked['runtime_status'] == 'not_queried' and checked['submission'] is None
    assert checked['observation']['experiment']['binding']['manifest_sha'] == digest
    assert main(['--home', str(state.root), 'run', 'experiment', 'check-start', 'demo', 'alpha', '--manifest-sha256', digest]) == 0
    assert json.loads(capsys.readouterr().out) == checked
    with pytest.raises(ValueError, match='exact original manifest SHA'):
        training.check_start(state, 'demo', 'alpha', '0' * 64)
    assert {path: path.read_bytes() for root in (runtime, config) for path in root.rglob('*') if path.is_file()} == before
    with state.connect() as db:
        assert list(db.iterdump()) == database


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
def test_start_check_uses_original_preflight_and_rejects_project_drift(prepared, monkeypatch):
    state, definition, _, _, write, digest = prepared
    original = training_native.training_submission

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        with state.connect() as db:
            project = json.loads(db.execute("SELECT document FROM projects WHERE id='demo'").fetchone()[0])
            project['revision'] += 1
            db.execute("UPDATE projects SET document=? WHERE id='demo'", (json.dumps(project),))
        return result

    monkeypatch.setattr(training_native, 'training_submission', changed)
    with pytest.raises(ValueError, match='Project changed during'):
        training.check_start(state, 'demo', 'alpha', digest)
    monkeypatch.setattr(training_native, 'training_submission', original)
    runner = Path(definition['execution']['config_directory']) / 'training-runners/trusted.json'
    value = json.loads(runner.read_bytes())
    value['timeout_seconds'] = 0
    write(runner, value)
    with pytest.raises(ValueError, match='runner command or execution walltime'):
        training.check_start(state, 'demo', 'alpha', digest)


@pytest.mark.skipif(sys.platform != 'linux', reason='Native local training fences require Linux/WSL2')
def test_local_fence_requires_confirmation_and_preserves_sources_without_loading_credentials(prepared, monkeypatch, capsys):
    pytest.importorskip('temporalio')
    from ergora.interfaces.cli import main

    state, definition, runtime, _, _, digest = prepared
    revision = state.project('demo')['revision']
    config = Path(definition['execution']['config_directory'])
    credentials = config / 'credentials.json'
    credentials.write_text('This local operation must not load credentials', encoding='utf-8')
    before = {p: p.read_bytes() for root in (runtime, config) for p in root.rglob('*') if p.is_file()}
    with state.connect() as db:
        database = list(db.iterdump())
    for expected, sha, confirm in ((revision, digest, False), (revision + 1, digest, True), (revision, '0' * 64, True)):
        with pytest.raises(ValueError):
            training.fence_start(state, 'demo', 'alpha', expected, sha, confirm=confirm)
    original = importlib.util.find_spec
    with monkeypatch.context() as missing:
        missing.setattr(importlib.util, 'find_spec', lambda name: None if name == 'temporalio' else original(name))
        with pytest.raises(ValueError, match='optional Temporal SDK'):
            training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True)
    fence = runtime / 'training/fences/alpha.json'
    assert not fence.exists()
    args = ['--home', str(state.root), 'run', 'experiment', 'fence-start', 'demo', 'alpha',
            '--revision', str(revision), '--manifest-sha256', digest, '--confirm']
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'fenced' and result['submission_status_observed'] == 'not_recorded'
    assert result['existing_job'] is None and result['intent_sha256'] is None
    assert result['executor_stop_confirmed'] is None and result['execution_success'] is None
    assert result['runtime_status'] == 'not_queried'
    assert result['fence'] == {'path': str(fence), 'sha256': hashlib.sha256(fence.read_bytes()).hexdigest()}
    assert training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True) == result
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert not (runtime / 'ergora/training-submissions/alpha.intent.json').exists()
    with state.connect() as db:
        assert list(db.iterdump()) == database
    with pytest.raises(ValueError, match='fence records already exist'):
        training.check_start(state, 'demo', 'alpha', digest)


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('status', ['prepared', 'unknown'])
def test_local_fence_uses_frozen_start_and_never_reconciles_or_resends(prepared, service, status):
    state, definition, runtime, _, _, digest = prepared
    select, record = service
    if status == 'prepared':
        training_native.training_submission(state.project('demo'), state.root, 'prepare',
            {'experiment_id': 'alpha', 'manifest_sha256': digest}, timeout=20)
    else:
        select('lost-ack')
        with pytest.raises(ValueError, match='UNAVAILABLE'):
            training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
    before = training.submission(state, 'demo', 'alpha')
    calls = record.read_bytes() if record.exists() else None
    (runtime / 'training/specs/alpha.json').unlink()
    (Path(definition['execution']['config_directory']) / 'training-runners/trusted.json').unlink()
    checkpoints = {p: p.read_bytes() for p in (runtime / 'ergora/training-submissions').glob('*')}
    result = training.fence_start(state, 'demo', 'alpha', state.project('demo')['revision'], digest, confirm=True)
    assert result['submission_status_observed'] == status and result['intent_sha256'] == before['intent_sha256']
    assert result['binding'] == before['confirmation']['binding']
    assert result['existing_job'] is None and result['executor_stop_confirmed'] is None
    assert training.submission(state, 'demo', 'alpha') == before
    assert all(p.read_bytes() == raw for p, raw in checkpoints.items())
    assert (record.read_bytes() if record.exists() else None) == calls


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('scenario', ['accepted', 'preexisting'])
def test_local_fence_refuses_an_observed_completed_submission_without_an_existing_fence(prepared, service, scenario):
    state, _, runtime, _, _, digest = prepared
    select, record = service
    select(scenario)
    if scenario == 'preexisting':
        with pytest.raises(ValueError, match='already exists'):
            training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
    else:
        training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
    calls = record.read_bytes()
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    with pytest.raises(ValueError, match='already submitted or rejected'):
        training.fence_start(state, 'demo', 'alpha', state.project('demo')['revision'], digest, confirm=True)
    assert {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()} == before
    assert record.read_bytes() == calls


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('scenario,terminal', [('fence-observed-receipt', 'submitted'), ('fence-observed-rejection', 'rejected')])
def test_local_fence_reports_status_snapshot_when_a_writer_completes_after_the_read(prepared, service, scenario, terminal):
    state, _, runtime, _, _, digest = prepared
    select, record = service
    select(scenario)
    training_native.training_submission(state.project('demo'), state.root, 'prepare',
        {'experiment_id': 'alpha', 'manifest_sha256': digest}, timeout=20)
    revision = state.project('demo')['revision']
    first = training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True)
    assert first['submission_status_observed'] == 'prepared'
    assert training.submission(state, 'demo', 'alpha')['status'] == terminal
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    repeated = training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True)
    assert repeated == {**first, 'submission_status_observed': terminal}
    assert {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()} == before
    saved = json.loads(record.read_bytes())
    assert saved['completion_published_after_status'] and saved['starts'] == 0 and saved['calls'] == []


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('existing', [False, True])
def test_local_fence_does_not_wait_for_inflight_start_and_preserves_native_registry_order(prepared, service, monkeypatch, existing):
    state, _, runtime, _, _, digest = prepared
    select, record = service
    select('held-start-existing' if existing else 'held-start')
    original = processes.run
    lost_reply = []

    def invoke(argv, *args, **kwargs):
        result = original(argv, *args, **kwargs)
        if existing and not lost_reply and json.loads(kwargs.get('stdin', '{}')).get('operation') == 'fence':
            lost_reply.append(True)
            raise ValueError('Simulated loss of the completed local fence reply')
        return result

    monkeypatch.setattr(processes, 'run', invoke)
    revision = state.project('demo')['revision']
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(training.start, state, 'demo', 'alpha', revision, digest)
        try:
            until = time.monotonic() + 10
            while not record.with_suffix('.held').exists() and not future.done() and time.monotonic() < until:
                time.sleep(0.01)
            assert record.with_suffix('.held').exists(), 'Original SDK start never reached its held RPC'
            checkpoints = {p: p.read_bytes() for p in (runtime / 'ergora/training-submissions').glob('*')}
            if existing:
                with pytest.raises(ValueError, match='loss of the completed local fence reply'):
                    training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True)
            else:
                fenced = training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True)
                assert fenced['submission_status_observed'] == 'unknown' and fenced['existing_job'] is None
            assert not future.done() and all(p.read_bytes() == raw for p, raw in checkpoints.items())
            fence = (runtime / 'training/fences/alpha.json').read_bytes()
        finally:
            record.with_suffix('.continue').touch()
        completed = future.result(timeout=30)
    assert completed['status'] == 'submitted'
    confirmed = training.fence_start(state, 'demo', 'alpha', revision, digest, confirm=True)
    assert confirmed['submission_status_observed'] == 'submitted'
    assert confirmed['executor_stop_confirmed'] is confirmed['execution_success'] is None
    assert confirmed['runtime_status'] == 'not_queried'
    assert (runtime / 'training/fences/alpha.json').read_bytes() == fence
    saved = json.loads(record.read_bytes())
    assert saved['starts'] == 1 and [call[0] for call in saved['calls']] == ['describe', 'start']
    if existing:
        assert confirmed['existing_job'] == saved['native_job_before'] == saved['native_lookup_after']
        assert lost_reply
    else:
        assert saved['native_lookup_after'] is None and not (runtime / 'training/jobs/alpha/request.json').exists()
    assert 'fenced against further submission' in saved['native_create_error']


@pytest.mark.skipif(sys.platform != 'linux', reason='Native local training fences require Linux/WSL2')
@pytest.mark.parametrize('mutation', ['lock-symlink', 'job-symlink', 'fence-symlink', 'job-experiment', 'job-id', 'fence-binding', 'registration'])
def test_frozen_fence_rejects_unsafe_paths_and_original_identity_conflicts(prepared, tmp_path, mutation):
    pytest.importorskip('temporalio')
    state, definition, runtime, _, write, digest = prepared
    training_native.training_submission(state.project('demo'), state.root, 'prepare',
        {'experiment_id': 'alpha', 'manifest_sha256': digest}, timeout=20)
    if mutation.endswith('symlink'):
        relative = {'lock-symlink': 'training/registry.lock', 'job-symlink': 'training/jobs/alpha/request.json',
                    'fence-symlink': 'training/fences/alpha.json'}[mutation]
        outside = tmp_path / 'outside-record'
        outside.write_text('External file must remain unchanged')
        path = runtime / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(outside)
    elif mutation in ('job-experiment', 'job-id'):
        spec = json.loads((runtime / 'training/specs/alpha.json').read_bytes())
        if mutation == 'job-experiment':
            spec['poll_seconds'] += 1
        write(runtime / 'training/jobs/alpha/request.json', {'schema_version': 1, 'experiment': spec,
                                                           'job_id': None if mutation == 'job-id' else 'local-perf-alpha'})
    elif mutation == 'fence-binding':
        binding = json.loads((runtime / 'training/specs/alpha.json').read_bytes())['binding']
        write(runtime / 'training/fences/alpha.json', {'binding': {**binding, 'manifest_sha': '0' * 64}})
    else:
        registered_path, registered = next(iter(state.project('demo')['registration']['files'].items()))
        write(Path(definition['execution']['config_directory']) / registered_path, {**registered, 'drift': True})
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    if mutation == 'job-experiment':
        # The original native lock is created before lookup rejects a reused ID.
        before[runtime / 'training/registry.lock'] = b''
    with pytest.raises(ValueError):
        training.fence_start(state, 'demo', 'alpha', state.project('demo')['revision'], digest, confirm=True)
    assert {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()} == before
    if mutation.endswith('symlink'):
        assert outside.read_text() == 'External file must remain unchanged'
    elif mutation != 'fence-binding':
        assert not (runtime / 'training/fences/alpha.json').exists()


@pytest.fixture
def skip_admission_process(prepared, tmp_path):
    """Control only authority/evidence inputs; retain real locks, absence and publications."""
    state, definition, runtime, _, _, _ = prepared
    environment = dict(os.environ, AGENTFLOW_CONFIG_DIR=definition['execution']['config_directory'],
        AGENTFLOW_STATE_DIR=definition['execution']['state_directory'])
    environment['PYTHONPATH'] = str(IMPORT_ROOT)
    fixture = Path(__file__).parent / 'fixtures/training_skip_admission.py'
    marker = tmp_path / 'admission-held'

    def launch(operation='skip', *, hold=False, profiled=False, runner_state='removed'):
        request = {'operation': operation, 'marker': str(marker), 'hold_skip': hold,
            'profiled': profiled, 'runner_state': runner_state,
            'submission': {'project': state.project('demo'), 'control_home': str(state.root),
                           'experiment_id': 'alpha', 'operation': 'skip-known-failure', 'timeout': 20}}
        process = subprocess.Popen([sys.executable, '-P', str(fixture)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        process.stdin.write(json.dumps(request))
        process.stdin.close()
        process.stdin = None
        return process

    def wait(process):
        deadline = time.monotonic() + 8
        while not marker.exists():
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                raise AssertionError('Admission exited before its barrier: ' + stdout + stderr)
            if time.monotonic() >= deadline:
                raise AssertionError('Actual admission lock did not reach its barrier')
            time.sleep(.01)

    def release():
        marker.with_suffix('.release').touch()

    return launch, wait, release


@pytest.mark.skipif(sys.platform != 'linux', reason='Skip and launch share the original Linux file locks')
def test_skip_winner_permanently_blocks_rpc_native_create_and_prepare(prepared, service, skip_admission_process):
    state, definition, runtime, _, _, digest = prepared
    launch, wait, release = skip_admission_process
    skip = launch(hold=True)
    try:
        wait(skip)
        with ThreadPoolExecutor(max_workers=1) as pool:
            created = pool.submit(native_budget_create, definition, 'alpha', managed=False)
            time.sleep(.1)
            assert not created.done()
            release()
            stdout, stderr = skip.communicate(timeout=15)
            assert skip.returncode == 0, stderr
            result = json.loads(stdout)
            assert result['status'] == 'skipped_known_failure'
            rejected = created.result(timeout=15)
            assert rejected.returncode != 0 and 'skip decision is visible' in rejected.stderr
        prepared_again = launch('native-prepare')
        _, stderr = prepared_again.communicate(timeout=10)
        assert prepared_again.returncode != 0 and 'skip decision is visible' in stderr
        cli = launch('native-cli-start')
        _, stderr = cli.communicate(timeout=10)
        assert cli.returncode != 0 and 'skip decision is visible' in stderr
        before = {path: path.read_bytes() for path in (runtime / 'ergora/training-submissions').iterdir() if path.is_file()}
        with pytest.raises(ValueError, match='skip decision is visible'):
            training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
        assert {path: path.read_bytes() for path in (runtime / 'ergora/training-submissions').iterdir() if path.is_file()} == before
        assert not service[1].exists()
        assert not (runtime / 'training/jobs/alpha').exists()
        assert not (runtime / 'ergora/training-submissions/alpha.budget').exists()
        assert not (runtime / 'ergora/training-submissions/alpha.attempt.json').exists()
    finally:
        release()
        if skip.poll() is None:
            skip.communicate(timeout=20)


@pytest.mark.skipif(sys.platform != 'linux', reason='Native creation and skip share the original registry lock')
def test_native_create_winner_forbids_skip_without_rewriting_its_request(prepared, skip_admission_process):
    _, _, runtime, _, _, _ = prepared
    launch, wait, release = skip_admission_process
    native = launch('native-create')
    skip = None
    try:
        wait(native)
        request = runtime / 'training/jobs/alpha/request.json'
        original = request.read_bytes()
        skip = launch()
        time.sleep(.1)
        assert skip.poll() is None
        release()
        _, stderr = native.communicate(timeout=15)
        assert native.returncode == 0, stderr
        _, stderr = skip.communicate(timeout=15)
        assert skip.returncode != 0 and ('already exist' in stderr or 'effect opportunity' in stderr)
        assert request.read_bytes() == original
        assert not (runtime / 'ergora/training-submissions/alpha.skip.json').exists()
    finally:
        release()
        for process in (native, skip):
            if process is not None and process.poll() is None:
                process.communicate(timeout=20)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux native submission and skip share the original effect registry')
def test_rpc_winner_forbids_skip_before_a_native_job_exists(prepared, service, skip_admission_process):
    state, _, runtime, _, _, digest = prepared
    service[0]('held-start')
    launch, _, release = skip_admission_process
    with ThreadPoolExecutor(max_workers=1) as pool:
        started = pool.submit(training.start, state, 'demo', 'alpha', state.project('demo')['revision'], digest)
        try:
            deadline = time.monotonic() + 8
            while not service[1].with_suffix('.held').exists():
                if time.monotonic() >= deadline:
                    raise AssertionError('Original start RPC did not reach its barrier')
                time.sleep(.01)
            assert not (runtime / 'training/jobs/alpha').exists()
            skipped = launch()
            _, stderr = skipped.communicate(timeout=10)
            assert skipped.returncode != 0 and 'no prior or unresolved effect opportunity' in stderr
            assert 'alpha.attempt.json' in stderr and not started.done()
            assert not (runtime / 'ergora/training-submissions/alpha.skip.json').exists()
        finally:
            service[1].with_suffix('.continue').touch()
            release()
        assert started.result(timeout=15)['status'] == 'submitted'


@pytest.mark.skipif(sys.platform != 'linux', reason='Native CLI and skip share original submission admission')
def test_native_cli_start_consumes_one_durable_opportunity_before_rpc(prepared, skip_admission_process, service, tmp_path):
    state, _, runtime, _, _, digest = prepared
    launch, wait, release = skip_admission_process
    cli = launch('native-cli-start')
    try:
        wait(cli)
        job = runtime / 'training/jobs/alpha'
        assert job.is_dir() and not list(job.iterdir())
        skip = launch()
        _, stderr = skip.communicate(timeout=10)
        assert skip.returncode != 0 and 'BlockingIOError' in stderr
        release()
        _, stderr = cli.communicate(timeout=15)
        assert cli.returncode == 0, stderr
        # A successful return or a lost reply both leave this exact opportunity
        # consumed, even before the asynchronous Workflow creates request.json.
        repeated = launch('native-cli-start')
        _, stderr = repeated.communicate(timeout=10)
        assert repeated.returncode != 0 and 'opportunity' in stderr
        with pytest.raises(ValueError, match='already exist'):
            training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
        assert not service[1].exists()
        skipped_later = launch()
        _, stderr = skipped_later.communicate(timeout=10)
        assert skipped_later.returncode != 0
        assert (tmp_path / 'admission-held.calls').read_text().splitlines() == ['start']
        assert not (job / 'request.json').exists()
        assert not (runtime / 'ergora/training-submissions/alpha.skip.json').exists()
    finally:
        release()
        if cli.poll() is None:
            cli.communicate(timeout=20)


@pytest.mark.skipif(sys.platform != 'linux', reason='An unknown native CLI opportunity cannot be retried')
def test_empty_native_opportunity_prevents_a_new_cli_rpc(prepared, skip_admission_process, tmp_path):
    _, _, runtime, _, _, _ = prepared
    job = runtime / 'training/jobs/alpha'
    job.mkdir(parents=True)
    process = skip_admission_process[0]('native-cli-start')
    _, stderr = process.communicate(timeout=10)
    assert process.returncode != 0 and 'opportunity' in stderr
    assert not (tmp_path / 'admission-held.calls').exists()
    assert not list(job.iterdir())


@pytest.mark.skipif(sys.platform != 'linux', reason='Direct native executor must consume the same permanent veto')
def test_direct_nonconfiguration_executor_checks_skip_before_native_work(prepared, skip_admission_process):
    _, _, runtime, _, _, _ = prepared
    process = skip_admission_process[0]('native-executor')
    _, stderr = process.communicate(timeout=10)
    assert process.returncode != 0 and 'skip decision is visible' in stderr
    job = runtime / 'training/jobs/alpha'
    assert (job / 'request.json').is_file()
    assert set(path.name for path in job.iterdir()) == {'request.json', 'executor.lock'}
    assert not (job / 'started.json').exists() and not (job / 'run-output').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Skip must retain its real original operation parent during long reads')
def test_parent_exit_during_skip_validation_prevents_decision_publication(prepared, skip_admission_process, tmp_path):
    _, _, runtime, _, _, _ = prepared
    launch, wait, release = skip_admission_process
    process = launch('skip-parent-exits', hold=True)
    try:
        wait(process)
        identity = json.loads((tmp_path / 'admission-held.parent').read_bytes())
        assert recorded_process_is_active(identity)
        release()
        process.communicate(timeout=10)
        assert process.returncode != 0
        assert not recorded_process_is_active(identity)
        assert not (runtime / 'ergora/training-submissions/alpha.skip.json').exists()
        assert not (runtime / 'ergora/training-submissions/alpha.budget').exists()
        assert not (runtime / 'training/jobs/alpha').exists()
    finally:
        release()
        if process.poll() is None:
            process.communicate(timeout=20)


@pytest.mark.skipif(sys.platform != 'linux', reason='Full approval consumes its immutable original operation')
@pytest.mark.parametrize('profiled,runner_state', [(False, 'removed'), (True, 'removed'), (True, 'changed')])
def test_full_approval_uses_original_runner_after_current_configuration_changes(
        prepared, skip_admission_process, tmp_path, profiled, runner_state):
    process = skip_admission_process[0]('native-approve', profiled=profiled, runner_state=runner_state)
    _, stderr = process.communicate(timeout=10)
    assert process.returncode == 0, stderr
    assert (tmp_path / 'admission-held.calls').read_text().splitlines() == ['release']
    runtime = prepared[2]
    approval, = (runtime / 'training/approvals').glob('*.json')
    assert json.loads(approval.read_bytes())['decision'] == 'approve'


@pytest.mark.skipif(sys.platform != 'linux', reason='Skip recovery must confirm original immutable publication durability')
def test_visible_skip_after_sync_loss_needs_same_record_durability_before_completion(prepared, skip_admission_process):
    process = skip_admission_process[0]('skip-sync-loss')
    stdout, stderr = process.communicate(timeout=15)
    assert process.returncode == 0, stderr
    result = json.loads(stdout)
    assert result['status'] == 'skipped_known_failure' and result['failed_sync_attempts'] == 2
    runtime = prepared[2]
    assert not (runtime / 'training/jobs/alpha').exists()
    assert not (runtime / 'ergora/training-submissions/alpha.budget').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Unresolved native and submission records must survive skip checks')
@pytest.mark.parametrize('relative,is_directory', [
    ('ergora/training-submissions/alpha.attempt.json', False),
    ('ergora/training-submissions/alpha.budget', True),
    ('ergora/training-submissions/alpha.unrecognized', False),
    ('ergora/training-submissions/.pending-unresolved', False),
    ('training/jobs/alpha', True),
    ('training/fences/alpha.json', False)])
def test_skip_never_interprets_partial_or_unknown_opportunities_as_absence(
        prepared, skip_admission_process, relative, is_directory):
    _, _, runtime, _, _, _ = prepared
    path = runtime / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if is_directory:
        path.mkdir()
    else:
        path.write_bytes(b'')
    launch, _, release = skip_admission_process
    process = launch()
    try:
        _, stderr = process.communicate(timeout=10)
        assert process.returncode != 0, stderr
        assert path.exists() and (is_directory or path.read_bytes() == b'')
        assert not (runtime / 'ergora/training-submissions/alpha.skip.json').exists()
    finally:
        release()
        if process.poll() is None:
            process.communicate(timeout=20)


@pytest.mark.skipif(sys.platform != 'linux', reason='The original analyst and skip share submission admission')
def test_skip_refuses_an_existing_analyst_opportunity(prepared, skip_admission_process):
    from ergora.agents.runs import cycle_analysis_path

    state, _, runtime, _, _, _ = prepared
    opportunity = cycle_analysis_path(state.root, 'b' * 64, 0)
    opportunity.mkdir(parents=True)
    process = skip_admission_process[0]()
    _, stderr = process.communicate(timeout=10)
    assert process.returncode != 0 and 'effect opportunity' in stderr
    assert opportunity.is_dir() and not list(opportunity.iterdir())
    assert not (runtime / 'ergora/training-submissions/alpha.skip.json').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Corrupt skip is a durable veto at both actual launch owners')
def test_corrupt_skip_never_reopens_submission_or_native_creation(prepared, service):
    state, definition, runtime, _, _, digest = prepared
    decision = runtime / 'ergora/training-submissions/alpha.skip.json'
    decision.parent.mkdir(parents=True)
    decision.write_bytes(b'')
    with pytest.raises(ValueError, match='skip decision is visible'):
        training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
    created = native_budget_create(definition, 'alpha', managed=False)
    assert created.returncode != 0 and 'skip decision is visible' in created.stderr
    assert decision.read_bytes() == b'' and not service[1].exists()
    assert not (runtime / 'training/jobs/alpha').exists()
    assert not (decision.parent / 'alpha.attempt.json').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='A later corrupt admission veto cannot suppress original cleanup')
def test_corrupt_skip_still_allows_fencing_an_original_unknown_attempt(prepared, service):
    state, _, runtime, _, _, digest = prepared
    service[0]('lost-ack')
    with pytest.raises(ValueError, match='UNAVAILABLE'):
        training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
    attempt = runtime / 'ergora/training-submissions/alpha.attempt.json'
    original = attempt.read_bytes()
    decision = attempt.with_name('alpha.skip.json')
    decision.write_bytes(b'')
    fenced = training.fence_start(state, 'demo', 'alpha', state.project('demo')['revision'], digest, confirm=True)
    assert fenced['status'] == 'fenced' and fenced['submission_status_observed'] == 'unknown'
    assert attempt.read_bytes() == original and decision.read_bytes() == b''
    assert (runtime / 'training/fences/alpha.json').is_file()


def wait_budget_final(runtime, seconds=15):
    return json.loads((wait_budget_stopped(runtime, seconds) / 'final.json').read_bytes())


def authorize_budget(selection, tmp_path, *, wall=14, cleanup=4, timeout=4):
    import ergora.experiments.consent as training_cycles

    state, definition, runtime, _, _, request = selection
    request['budget'].update(wall_seconds=wall, cleanup_seconds=cleanup, control_timeout_seconds=timeout)
    source = tmp_path / 'finite-input'
    selected = training_cycles.create(state, 'demo', request, source)
    authorized = training_cycles.authorize(state, 'demo', 'budget', source, selected['sha256'],
                                          state.project('demo')['revision'], confirm=True)
    assert authorized['status'] == 'ready'
    return state, definition, runtime, authorized


@pytest.fixture
def configuration_execution(configuration_project, cycle_selection, service, tmp_path, request):
    """Original preparation/start/admission with actual Git configs and CPU evidence."""
    item = configuration_project
    state, definition, runtime, prefix, write, selection = cycle_selection
    options = dict(getattr(request, 'param', {}))
    minimum_saving = options.pop('test_minimum_saving', .001)
    profile = options.pop('test_profile_policy', None)
    if profile is not None:
        item['runner']['configuration_readback']['profile'] = {
            'protocol': 'training-profile', 'operations': ['cpu-diagnostic']}
    item['runner']['timeout_seconds'] = options.pop('test_runner_timeout_seconds', item['runner']['timeout_seconds'])
    if options.pop('test_hold_cpu', False):
        from ergora.experiments.configuration import source_reference

        item['cpu_held'] = tmp_path / 'cpu-held'
        item['cpu_release'] = tmp_path / 'cpu-release'
        driver = item['source'] / 'driver.py'
        with driver.open('a') as stream:
            stream.write(f'''
_run_original_cpu = run

def run(context, request, output):
    cutoff = time.monotonic() + 18
    Path({str(item['cpu_held'])!r}).touch()
    while not Path({str(item['cpu_release'])!r}).exists():
        if time.monotonic() >= cutoff:
            raise TimeoutError('Original CPU witness was not released')
        time.sleep(.02)
    return _run_original_cpu(context, request, output)
''')
        source_commit = item['commit'](item['source'], 'hold original test CPU work for one read')
        item['runner']['configuration_readback']['source'] = source_reference(item['source'], source_commit, 'driver.py')
    config = json.loads(item['candidate_raw'])
    config.update(options)
    item['configuration'].write_text(json.dumps(config) + '\n')
    if item['git'](Path(definition['repo']), 'status', '--porcelain'):
        item['candidate_commit'] = item['commit'](Path(definition['repo']), 'selected CPU configuration case')
    item['candidate_raw'] = item['configuration'].read_bytes()
    baseline = json.loads((prefix / 'baseline.json').read_bytes())
    baseline.update(commit=item['baseline_commit'], config_sha256=hashlib.sha256(item['baseline_raw']).hexdigest())
    write(prefix / 'baseline.json', baseline)
    item['baseline_record'] = (prefix / 'baseline.json').read_bytes()
    preview = training.preview_runner(state, 'demo', item['runner'])
    training.register_runner(state, 'demo', item['runner'], preview['project_revision'], preview['runner_sha256'])
    draft = json.loads((runtime / 'training/manifests/alpha.json').read_bytes())
    for name in ('local_project', 'runner_template_id', 'baseline_sha', 'candidate_sha', 'max_run_seconds'):
        draft.pop(name, None)
    draft.update(execution={'operation': 'full-verify'},
                 configuration_inputs={'kind': 'git-source', 'path': 'src/configuration.json'},
                 baseline_commit=item['baseline_commit'], candidate_commit=item['candidate_commit'],
                 base_config_sha256=hashlib.sha256(item['baseline_raw']).hexdigest(),
                 candidate_config_sha256=hashlib.sha256(item['candidate_raw']).hexdigest(),
                 track='E', quality_required=False, checks_required=['cpu_exact_configuration'],
                 allowed_changes=['CPU fixture batch grouping and redundant arithmetic removal'],
                 performance_policy={'normalization_source_samples': 48,
                     'statistics': {'min_pairs': 4, 'bootstrap_resamples': 1000, 'confidence': .95, 'seed': 73},
                     'thresholds': {'min_saved_seconds_at_normalization': minimum_saving,
                                    'min_speedup_percent': None, 'mode': 'all'}})
    if profile is not None:
        draft['execution']['profile'] = profile
    for path in (runtime / 'training/manifests/alpha.json', runtime / 'training/specs/alpha.json',
                 prefix / 'experiments/alpha/manifest.json'):
        path.unlink()
    proposed = training.preview_experiment(state, 'demo', draft, 'configuration-cpu', max_run_seconds=120)
    published = training.prepare_experiment(state, 'demo', draft, 'configuration-cpu',
        proposed['project_revision'], proposed['preview_sha256'], max_run_seconds=120)
    assert published['status'] == 'prepared'
    assert not item['markers'].exists(), 'Preview and preparation cannot import or run the driver'
    selection['candidates'] = [{**selection['candidates'][0],
        'manifest_sha256': hashlib.sha256((runtime / 'training/manifests/alpha.json').read_bytes()).hexdigest()}]
    service[0]('accepted', budget_scenario='configuration-full')
    item.update(state=state, definition=definition, runtime=runtime, prefix=prefix,
                selection=cycle_selection, service=service, tmp_path=tmp_path)
    return item


def run_configuration_execution(item, *, wall=60, cleanup=10, on_requested=None, stop_wait_seconds=20):
    import ergora.experiments.consent as training_cycles

    state, definition, runtime, authorized = authorize_budget(item['selection'], item['tmp_path'],
        wall=wall, cleanup=cleanup, timeout=10)
    item['authorization'] = authorized
    try:
        item['submission'] = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
        created = native_budget_create(definition, 'alpha', managed=True)
        assert created.returncode == 0, created.stderr
        job = runtime / 'training/jobs/alpha'
        item['job'] = job
        item['native_sha256'] = hashlib.sha256((job / 'request.json').read_bytes()).hexdigest()
        training.execute(state, 'demo', 'alpha', 1, item['submission']['intent_sha256'],
            item['submission']['run_id'], item['native_sha256'], confirm=True)
        if on_requested is not None:
            on_requested(item)
        until = time.monotonic() + stop_wait_seconds
        while not (job / 'managed-execution/stopped.json').exists() and time.monotonic() < until:
            time.sleep(.03)
        assert (job / 'managed-execution/stopped.json').exists(), 'Original S must reap the actual native executor'
        return training.execution(state, 'demo', 'alpha')
    finally:
        stop_controller_test_owner(runtime)


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
def test_screen_capability_oracle_and_walltime_reject_before_intent_or_import(configuration_execution):
    item = configuration_execution
    runner_path = Path(item['definition']['execution']['config_directory']) / 'training-runners/configuration-cpu.json'
    original_runner = runner_path.read_bytes()
    draft = json.loads((item['runtime'] / 'training/manifests/alpha.json').read_bytes())
    for key in ('local_project', 'runner_template_id', 'baseline_sha', 'candidate_sha', 'max_run_seconds'):
        draft.pop(key, None)
    draft['baseline_reference'] = {'experiment_id': 'original-full', 'evidence_sha256': 'a' * 64,
                                   'reference_sha256': 'b' * 64}
    draft['execution'] = {'operation': 'training-screen', 'plan': item['screen_plan']}
    try:
        for index, fault in enumerate(('capability-null', 'scheme', 'baseline', 'oracle-missing',
                                       'oracle-digest', 'walltime')):
            selected, runner = deepcopy(draft), json.loads(original_runner)
            selected['experiment_id'] = 'blocked-screen-' + str(index)
            runner['configuration_readback'].update(baseline_reference_protocol='baseline-reference',
                screen={'protocol': 'training-screen', 'scheme': 'fixture-cpu-screen-v1'})
            if fault == 'capability-null':
                runner['configuration_readback']['screen'] = None
            elif fault == 'scheme':
                selected['execution']['plan']['scheme'] = 'unsupported-cpu-scheme'
            elif fault == 'baseline':
                selected.pop('baseline_reference')
            elif fault == 'oracle-missing':
                selected['execution']['plan']['checks'][1]['source_entrypoint'] = 'missing-oracle.py'
            elif fault == 'oracle-digest':
                selected['execution']['plan']['checks'][1]['contract_sha256'] = 'f' * 64
            else:
                selected['execution']['plan']['window']['maximum_seconds'] = .5
            runner_path.write_text(json.dumps(runner) + '\n')
            for invoke in (
                lambda selected=selected: training.preview_experiment(item['state'], 'demo', selected, 'configuration-cpu'),
                lambda selected=selected: training.prepare_experiment(item['state'], 'demo', selected, 'configuration-cpu',
                    item['state'].project('demo')['revision'], '0' * 64)):
                with pytest.raises(ValueError, match='[Ss]creen|oracle|walltime|Configuration source Git'):
                    invoke()
            ident = selected['experiment_id']
            assert not (item['runtime'] / f'ergora/training-preparations/{ident}.intent.json').exists()
            assert not (item['runtime'] / f'training/manifests/{ident}.json').exists()
            assert not (item['runtime'] / f'training/jobs/{ident}').exists()
            assert not item['markers'].exists(), 'Declaration failures must not import, prepare or compute'
    finally:
        runner_path.write_bytes(original_runner)


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'global_batch': 24, 'microbatch': 6},
                                                   {'global_batch': 48, 'microbatch': 8}], indirect=True)
def test_configuration_driver_runs_actual_cpu_work_and_original_managed_archive(configuration_execution):
    item = configuration_execution
    observed = run_configuration_execution(item)
    assert observed['executor_stop_confirmed'] is True
    assert all(observed['records'][name] is not None for name in ('request', 'launch', 'attempt', 'ack', 'stopped'))
    job = item['job']
    result = json.loads((job / 'result.json').read_bytes())
    assert result['state'] == 'SUCCEEDED', result
    tracking = json.loads((job / 'managed-execution/tracking-outcome.json').read_bytes())
    assert tracking['status'] == 'returned' and tracking['run_id'] == result['gate']['mlflow_run_id']
    gate = json.loads((job / 'gate-report.json').read_bytes())
    assert gate['passed'] is True, gate
    receipt = json.loads((job / 'run-output/configuration-receipt.json').read_bytes())
    assert receipt['native_request_sha256'] == item['native_sha256']
    for name in ('request', 'launch', 'attempt', 'ack'):
        assert receipt['managed'][name + '_sha256'] == observed['record_sha256'][name]
    assert receipt['binding'] == json.loads((job / 'request.json').read_bytes())['experiment']['binding']
    assert receipt['observations']['baseline']['snapshot']['global_batch'] == 12
    assert receipt['observations']['candidate']['snapshot']['global_batch'] in (24, 48)
    assert receipt['observations']['candidate']['workload']['layout']['batch_groups'] != receipt['observations']['baseline']['workload']['layout']['batch_groups']
    prepared = [json.loads(line) for line in (item['markers'] / 'prepare.jsonl').read_text().splitlines()]
    actual = [json.loads(line) for line in (item['markers'] / 'first-work.jsonl').read_text().splitlines()]
    assert len(prepared) == len(actual) == 1 and prepared[0]['identity'] == actual[0]['identity']
    assert actual[0]['observations'] >= 2
    evidence = training.evidence(item['state'], 'demo', 'alpha')['archive']
    assert evidence['evidence_sha256'] == gate['evidence_sha256']
    archive = Path(evidence['path'])
    assert (archive / 'configuration-receipt.json').read_bytes() == (job / 'run-output/configuration-receipt.json').read_bytes()
    assert (item['prefix'] / 'baseline.json').read_bytes() == item['baseline_record']
    assert not (item['runtime'] / 'training/approvals').exists()
    before = {path: path.read_bytes() for path in (job / 'managed-execution').iterdir() if path.is_file()}
    assert training.resume_start(item['state'], 'demo', 'alpha', 1, item['submission']['intent_sha256'])['status'] == 'submitted'
    training.execution(item['state'], 'demo', 'alpha')
    with pytest.raises(ValueError):
        training.execute(item['state'], 'demo', 'alpha', 1, item['submission']['intent_sha256'],
            item['submission']['run_id'], item['native_sha256'], confirm=True)
    assert all(path.read_bytes() == raw for path, raw in before.items())
    assert len((item['markers'] / 'first-work.jsonl').read_text().splitlines()) == 1
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'test_profile_policy': {
    'protocol': 'training-profile', 'tool': 'cprofile-json', 'reader': 'cprofile-json',
    'source_operation': 'cpu-diagnostic', 'phases': ['baseline'], 'ranks': [0],
    'window': {'unit': 'source_samples', 'work': 17, 'warmup_work': 3}, 'captures': 1,
    'maximum_seconds': 5, 'max_raw_bytes': 524_288, 'max_derived_bytes': 131_072, 'required': False}}],
    indirect=True)
def test_recover_original_profile_after_derived_publication_fails(configuration_execution, monkeypatch):
    from ergora.experiments.materials import read_profile_capture

    item = configuration_execution
    monkeypatch.setenv('ERGORA_TEST_PROFILE_EXPORT_CONFLICT', '1')
    execution = run_configuration_execution(item)
    assert execution['executor_stop_confirmed'] is True
    job = item['job']
    output = job / 'run-output'
    loose_profile = output / 'profile-receipt.json'
    original_profile = json.loads(loose_profile.read_bytes())
    assert original_profile['status'] == original_profile['readback'] == 'failed'
    assert original_profile['captures'] == []
    assert (output / 'profile/baseline-0-0.txt').is_dir()
    original_native = json.loads((job / 'result.json').read_bytes())
    assert original_native['state'] == 'SUCCEEDED'
    primary = training.evidence(item['state'], 'demo', 'alpha')
    assert primary['archive_status'] == 'recorded' and primary['recorded_gate_report']['passed'] is True
    archive = Path(primary['archive']['path'])
    archived_profile = archive / loose_profile.name
    assert archived_profile.read_bytes() == loose_profile.read_bytes()
    attempt = job / 'managed-execution/attempt.json'
    raw_path = output / 'profile/baseline-0-0.json'
    raw = raw_path.read_bytes()
    attempt_sha = hashlib.sha256(attempt.read_bytes()).hexdigest()
    capture_sha = hashlib.sha256(raw).hexdigest()
    checkpoint = job / 'managed-execution/profile-captures' / (capture_sha + '.json')
    assert checkpoint.is_file(), 'The original producer must pin its durable raw bytes before the derived write'
    assert original_profile['attempts'][0]['capture'] == 'complete'
    stopped = job / 'managed-execution/stopped.json'
    _, expected_text = read_profile_capture(raw)
    roots = (job, archive, item['markers'])
    originals = {path: (path.stat().st_ino, path.read_bytes())
                 for root in roots for path in root.rglob('*') if path.is_file()}
    selection = {'profile_attempt_sha256': attempt_sha, 'profile_capture_sha256': capture_sha}
    state = item['state']
    recovered = training.evidence(state, 'demo', 'alpha', **selection)
    profile = recovered['profile_recovery']
    assert profile['status'] == 'derived_from_original_capture'
    assert profile['run_id'] == item['submission']['run_id']
    assert profile['job_id'] == original_native['job_id']
    assert profile['native_result_state'] == original_native['state']
    assert profile['capture_checkpoint_sha256'] == hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    assert profile['reap_record_sha256'] == hashlib.sha256(stopped.read_bytes()).hexdigest()
    assert profile['original_profile_receipt']['status'] == 'failed'
    assert profile['original_profile_receipt']['reason'] == original_profile['reason']
    assert profile['original_profile_receipt']['sha256'] == hashlib.sha256(archived_profile.read_bytes()).hexdigest()
    assert profile['derived']['text'] == expected_text and 'calculate' in expected_text
    assert profile['derived']['sha256'] == hashlib.sha256(expected_text.encode()).hexdigest()
    assert recovered['approval_status'] == 'not_evaluated'
    page = training.evidence(state, 'demo', 'alpha', **selection, offset=4, limit=11)
    assert page['profile_recovery']['derived']['text'] == expected_text[4:15]
    args = ['--home', str(state.root), 'run', 'experiment', 'evidence', 'demo', 'alpha',
            '--profile-attempt-sha256', attempt_sha, '--profile-capture-sha256', capture_sha]
    for _ in range(2):
        cli = subprocess.run([sys.executable, '-c', 'from ergora.interfaces.cli import main; raise SystemExit(main())',
                              *args], capture_output=True, text=True, timeout=25, check=True)
        assert json.loads(cli.stdout) == recovered
    assert training.evidence(state, 'demo', 'alpha') == primary
    with pytest.raises(ValueError, match='exact raw original attempt'):
        training.evidence(state, 'demo', 'alpha', **{**selection, 'profile_attempt_sha256': 'f' * 64})
    with pytest.raises(ValueError, match='capture checkpoint is missing'):
        training.evidence(state, 'demo', 'alpha', **{**selection, 'profile_capture_sha256': 'f' * 64})

    loose_profile.write_text(json.dumps({**original_profile, 'status': 'complete', 'readback': 'complete', 'reason': None}))
    try:
        assert training.evidence(state, 'demo', 'alpha', **selection) == recovered
        native_result = job / 'result.json'
        hidden_result = native_result.with_suffix('.hidden')
        native_result.rename(hidden_result)
        try:
            unanchored = training.evidence(state, 'demo', 'alpha', **selection)['profile_recovery']
            assert unanchored == {**profile, 'native_result_state': None, 'original_profile_receipt': None}
        finally:
            hidden_result.rename(native_result)
    finally:
        loose_profile.write_bytes(originals[loose_profile][1])
    hidden_receipt = loose_profile.with_suffix('.hidden')
    loose_profile.rename(hidden_receipt)
    try:
        assert training.evidence(state, 'demo', 'alpha', **selection) == recovered
    finally:
        hidden_receipt.rename(loose_profile)
    hidden_archive = archived_profile.with_suffix('.hidden')
    archived_profile.rename(hidden_archive)
    try:
        with pytest.raises(ValueError):
            training.evidence(state, 'demo', 'alpha', **selection)
    finally:
        hidden_archive.rename(archived_profile)

    malformed = [
        (checkpoint, b'{}', 'invalid original ordinal'),
        (job / 'configuration-request.json', b'[]', 'must be a JSON object'),
        (archived_profile, b'{}', 'digest differs'),
        (archived_profile, json.dumps({**original_profile, 'status': []}).encode(), 'digest differs'),
    ]
    for path, content, message in malformed:
        path.write_bytes(content)
        try:
            with pytest.raises(ValueError, match=message):
                training.evidence(state, 'demo', 'alpha', **selection)
        finally:
            path.write_bytes(originals[path][1])
    raw_path.write_bytes(raw + b'\n')
    try:
        with pytest.raises(ValueError, match='digest differs'):
            training.evidence(state, 'demo', 'alpha', **selection)
    finally:
        raw_path.write_bytes(raw)
    hidden = raw_path.with_suffix('.hidden')
    raw_path.rename(hidden)
    try:
        with pytest.raises(ValueError, match='capture bytes are missing'):
            training.evidence(state, 'demo', 'alpha', **selection)
    finally:
        hidden.rename(raw_path)
    assert not (job / 'managed-execution/gpu-lease.json').exists()
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1
    assert all(len((item['markers'] / name).read_text().splitlines()) == 1
               for name in ('first-work.jsonl', 'profile.jsonl'))
    assert {path: (path.stat().st_ino, path.read_bytes())
            for root in roots for path in root.rglob('*') if path.is_file()} == originals


@pytest.mark.skipif(sys.platform != 'linux', reason='Pending execution uses its original Linux live owner')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'test_hold_cpu': True}], indirect=True)
def test_observe_original_pending_managed_execution_during_cpu_work(configuration_execution):
    from ergora.experiments import registered_process as training_native
    from ergora.runtime import action_observations

    training_native.register_action_observers()

    item = configuration_execution
    project = item['state'].project('demo')
    cleanup = []

    def observe(locator, *, selected=project, stop=lambda: False):
        action = action_observations.TrainingPendingExecution(**locator)
        return action_observations.observe(action, selected, item['state'].root, deadline=time.monotonic() + 5,
                                           stop_requested=stop, supervised_cleanup=cleanup.append)

    locator = {}

    def while_cpu_is_held(selected):
        cutoff = time.monotonic() + 15
        while not selected['cpu_held'].exists() and time.monotonic() < cutoff:
            time.sleep(.02)
        assert selected['cpu_held'].exists()
        managed = item['job'] / 'managed-execution'
        originals = {name: (managed / (name + '.json')).read_bytes() for name in ('request', 'launch', 'attempt', 'ack')}
        request = json.loads(originals['request'])
        locator.update({key: request[key] for key in ('experiment_id', 'workflow_id', 'run_id', 'job_id',
                                                     'native_request_sha256')})
        locator['attempt_sha256'] = hashlib.sha256(originals['attempt']).hexdigest()
        expected = {'status': 'verified_pending', 'project': 'demo', 'project_revision': project['revision'],
                    'registration_sha256': project['registration']['sha256'], 'locator': locator,
                    'launch_sha256': hashlib.sha256(originals['launch']).hexdigest(),
                    'acknowledgement_sha256': hashlib.sha256(originals['ack']).hexdigest()}
        try:
            with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'], stdin=subprocess.PIPE) as peer:
                assert observe(locator) == observe(locator) == expected
                with pytest.raises(ValueError, match='differs'):
                    observe({**locator, 'attempt_sha256': '0' * 64})
                with pytest.raises(ValueError, match='selected registration revision'):
                    observe(locator, selected={**project, 'revision': project['revision'] + 1})
                stops = iter((False, True))
                with pytest.raises(ValueError, match='was stopped'):
                    observe(locator, stop=lambda: next(stops, True))
                assert peer.poll() is None
            assert len(cleanup) == 5 and cleanup[-1]['returncode'] != 0
            for receipt in cleanup:
                assert receipt['kind'] == 'training-record-reader-cleanup' and receipt['model_waited']
                assert not Path('/proc', str(receipt['model']['pid'])).exists()
            assert not (item['job'] / 'result.json').exists()
            assert all((managed / (name + '.json')).read_bytes() == raw for name, raw in originals.items())
        finally:
            selected['cpu_release'].touch()

    terminal = run_configuration_execution(item, on_requested=while_cpu_is_held)
    assert terminal['executor_stop_confirmed'] is True
    assert json.loads((item['job'] / 'result.json').read_bytes())['state'] == 'SUCCEEDED'
    with pytest.raises(ValueError, match='terminal observation'):
        observe(locator)
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Full result uses the original Linux supervised reader')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
def test_observe_exact_managed_full_result(configuration_execution, tmp_path, monkeypatch):
    item = configuration_execution
    diagnostic = 'Tracking diagnostic from the original executor'
    monkeypatch.setenv('ERGORA_TEST_TRAINING_TRACKING_STDOUT', diagnostic)
    execution = run_configuration_execution(item)
    job = item['job']
    managed = job / 'managed-execution'
    request = execution['records']['request']
    locator = {key: request[key] for key in ('experiment_id', 'workflow_id', 'run_id', 'job_id',
                                             'native_request_sha256')}
    locator['attempt_sha256'] = hashlib.sha256((managed / 'attempt.json').read_bytes()).hexdigest()
    stopped = execution['records']['stopped']
    terminal = Path(stopped['process']['output']) / 'stdout.txt'
    result = job / 'result.json'
    gate = job / 'gate-report.json'
    checkpoint = managed / 'tracking-attempt.json'
    archive = Path(json.loads(gate.read_bytes())['archive_report']['archive_path'])
    original = (result, gate, terminal, *managed.glob('*.json'), *(p for p in archive.rglob('*') if p.is_file()))
    before = {path: (path.stat().st_ino, path.read_bytes()) for path in original}
    program = '''import json, os, sys, time
from pathlib import Path
from ergora.runtime import action_observations as actions
from ergora.runtime import processes
from ergora.experiments import registered_process as training_native
training_native.register_action_observers()
data = json.load(sys.stdin)
fault = data['fault']
marker = Path(data['marker'])
calls, cleanup = [], []
run = processes.run

def controlled_run(argv, cwd, output, *args, **kwargs):
    calls.append(True)
    if fault in ('stop-active', 'expire-active'):
        argv = argv[:-1] + [
            "from pathlib import Path;import os,time;"
            + f"Path({str(marker)!r}).write_text(str(os.getpid()));time.sleep(6);"
            + argv[-1]]
    result = run(argv, cwd, output, *args, **kwargs)
    if fault == 'unproven-cleanup':
        proof = output / 'process-cleanup.json'
        record = json.loads(proof.read_bytes())
        proof.write_text(json.dumps({**record, 'remaining_children': ['unconfirmed']}))
    return result

def stopped():
    return (fault == 'stop-before' or fault == 'stop-active' and marker.exists()
            or fault == 'stop-after-reap' and bool(cleanup))

processes.run = controlled_run
seconds = {'expire-before': -1, 'expire-active': 2.5}.get(fault, 8)
arguments = dict(deadline=time.monotonic() + seconds, stop_requested=stopped,
                 supervised_cleanup=cleanup.append)
if fault == 'missing-cleanup-owner':
    arguments.pop('supervised_cleanup')
try:
    action = actions.TrainingFullResult(**data['locator'])
    receipt = actions.observe(action, data['project'], Path(data['home']), **arguments)
    answer = {'receipt': receipt}
except (OSError, ValueError) as error:
    answer = {'error': type(error).__name__, 'reason': str(error)}
print(json.dumps({**answer, 'cleanup': cleanup, 'calls': len(calls),
                  'started': int(marker.read_text()) if marker.exists() else None}))
'''

    def observed(*, fault=None, selected=None):
        marker = tmp_path / 'controlled-reader-start'
        marker.unlink(missing_ok=True)
        payload = {'locator': locator if selected is None else selected, 'project': item['state'].project('demo'),
                   'home': str(item['state'].root), 'fault': fault, 'marker': str(marker)}
        result = subprocess.run([sys.executable, '-P', '-c', program], input=json.dumps(payload),
                                env={**os.environ, 'PYTHONPATH': str(IMPORT_ROOT)},
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr
        observed = json.loads(result.stdout)
        for cleanup in observed['cleanup']:
            assert cleanup['model_waited'] is True and cleanup['remaining_children'] == []
            assert not recorded_process_is_active(cleanup['model'])
            if observed['started'] is not None:
                assert cleanup['model']['pid'] == observed['started']
        return observed

    @contextmanager
    def changed(path, replacement=None):
        saved = path.with_suffix('.controlled-original')
        path.rename(saved)
        try:
            if replacement is not None:
                path.write_bytes(replacement)
            yield
        finally:
            saved.replace(path)

    def rejected(reason, **options):
        checked = observed(**options)
        assert 'receipt' not in checked and reason in checked['reason'], checked
        return checked

    accepted = observed()
    assert 'receipt' in accepted, accepted
    receipt = accepted['receipt']
    assert accepted['calls'] == 1 and len(accepted['cleanup']) == 1
    assert receipt['status'] == 'verified' and receipt['locator'] == locator
    assert receipt['native_result_state'] == 'SUCCEEDED' and receipt['local_gpu_lease'] is None
    assert receipt['native_result_sha256'] == hashlib.sha256(result.read_bytes()).hexdigest()
    assert receipt['terminal_output_sha256'] == hashlib.sha256(terminal.read_bytes()).hexdigest()
    assert json.loads(terminal.read_bytes()) == json.loads(result.read_bytes())
    assert diagnostic in terminal.with_name('stderr.txt').read_text()
    assert receipt['gate_report_sha256'] == hashlib.sha256(gate.read_bytes()).hexdigest()
    assert receipt['tracking_attempt_sha256'] == hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    assert receipt['evidence_sha256'] == json.loads(gate.read_bytes())['evidence_sha256']
    assert training.execution(item['state'], 'demo', 'alpha')['execution_success'] is None

    for key, value in (('run_id', 'different-native-run'), ('native_request_sha256', '7' * 64),
                       ('attempt_sha256', '8' * 64)):
        rejected('Selected full training result differs', selected={**locator, key: value})
    for path, reason in ((managed / 'stopped.json', 'no saved terminal executor'),
                         (result, 'no successful native result'),
                         (checkpoint, 'Required original full tracking checkpoint is missing')):
        with changed(path):
            rejected(reason)
    donor = json.loads(result.read_bytes())
    with changed(result, json.dumps({**donor, 'detail': 'different result under the same Job'}).encode()):
        rejected('Original full training executor result differs')
    with changed(result, b'{"state":"FAILED",' + result.read_bytes().lstrip()[1:]):
        rejected('Duplicate execution record key: state')
    donor = json.loads(checkpoint.read_bytes())
    with changed(checkpoint, json.dumps({**donor, 'attempt_sha256': '9' * 64}).encode()):
        rejected('Original tracking checkpoint differs')
    with changed(archive / 'comparison-report.json', b'foreign comparison report'):
        rejected('original baseline reference digest differs')

    for fault, reason in (('missing-cleanup-owner', 'original reader deadline, STOP and cleanup owner'),
                          ('stop-before', 'read was stopped'), ('expire-before', 'reached its deadline')):
        blocked = rejected(reason, fault=fault)
        assert blocked['calls'] == 0 and blocked['cleanup'] == []
    for fault, reason in (('stop-active', 'read was stopped'), ('expire-active', 'reached its deadline'),
                          ('stop-after-reap', 'read was stopped')):
        blocked = rejected(reason, fault=fault)
        assert blocked['calls'] == 1 and len(blocked['cleanup']) == 1
        if fault != 'stop-after-reap':
            assert blocked['started'] is not None and blocked['cleanup'][0]['returncode'] != 0
    blocked = rejected('reader cleanup is unconfirmed', fault='unproven-cleanup')
    assert blocked['calls'] == 1 and blocked['cleanup'] == []
    assert {path: (path.stat().st_ino, path.read_bytes()) for path in original} == before
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('sync_mode', ['complete', 'artifact', 'parent', 'timeout', 'signal', 'monitor'])
def test_managed_archive_is_durable_before_tracking(configuration_execution, monkeypatch, sync_mode):
    item = configuration_execution
    monkeypatch.setenv('ERGORA_TEST_PRIMARY_SYNC', sync_mode)
    execution = run_configuration_execution(item)
    job = item['job']
    assert execution['executor_stop_confirmed'] is True
    events = [json.loads(line) for line in (job / 'test-primary-sync.jsonl').read_text().splitlines()]
    result = json.loads((job / 'result.json').read_bytes())
    destinations = [Path(event['path']) for event in events if event['operation'] == 'rename']
    if sync_mode == 'complete':
        destination, = destinations
        renamed = next(index for index, event in enumerate(events) if event['operation'] == 'rename')
        tracking = next(index for index, event in enumerate(events) if event['operation'] == 'tracking')
        synced = [Path(event['path']) for event in events[:renamed] if event['operation'] == 'sync']
        staging, = {path for path in synced if path.name.startswith('.archive-')}
        for path in destination.rglob('*'):
            assert staging / path.relative_to(destination) in synced
        assert any(event == {'operation': 'sync', 'path': str(destination.parent)}
                   for event in events[renamed + 1:tracking])
        assert result['state'] == 'SUCCEEDED' and result['gate'] is not None
        assert (job / 'managed-execution/tracking-attempt.json').is_file()
    else:
        assert bool(destinations) == (sync_mode != 'artifact')
        assert not any(event['operation'] == 'tracking' for event in events)
        assert result['state'] == 'FAILED' and result['gate'] is None
        if sync_mode in ('artifact', 'parent'):
            failed, = [event for event in events if event['operation'] == 'sync-failed']
            assert 'Primary archive durability unconfirmed' in result['detail']
            assert failed['path'] in (job / 'archive-output/execution.log').read_text()
        elif sync_mode in ('timeout', 'signal'):
            held, = [event for event in events if event['operation'] == 'sync-held']
            assert held['path'] == str(destinations[0].parent)
            expected_exit = '124' if sync_mode == 'timeout' else '-15'
            assert f'Managed archive has no verified gate (exit {expected_exit})' in result['detail']
        else:
            assert 'Original process started without a confirmed terminal' in result['detail']
        assert not (job / 'gate-report.json').exists()
        assert not (job / 'managed-execution/tracking-attempt.json').exists()
    assert len((item['markers'] / 'first-work.jsonl').read_text().splitlines()) == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'test_minimum_saving': 10_000}], indirect=True)
def test_managed_archive_retains_an_exact_evaluated_negative_gate(configuration_execution, monkeypatch):
    item = configuration_execution
    monkeypatch.setenv('ERGORA_TEST_PRIMARY_SYNC', 'complete')
    execution = run_configuration_execution(item)
    job = item['job']
    assert execution['executor_stop_confirmed'] is True
    result = json.loads((job / 'result.json').read_bytes())
    assert result['state'] == 'SUCCEEDED' and result['gate'] is not None
    gate = json.loads((job / 'gate-report.json').read_bytes())
    assert gate['passed'] is False and gate['archive_report'] is None
    failure_raw = (job / 'failure-evidence.json').read_bytes()
    assert gate['evidence_sha256'] == hashlib.sha256(failure_raw).hexdigest()
    observed = json.loads(failure_raw)['evaluated_negative_gate']
    archive_output = (job / 'archive-output/execution.log').read_bytes()
    assert observed['archive_output_sha256'] == hashlib.sha256(archive_output).hexdigest()
    assert observed['report'] == json.loads(archive_output)
    assert observed['report']['status'] == 'EVALUATED_NEGATIVE_GATE'
    assert observed['report']['performance']['status'] == 'FAIL'
    events = [json.loads(line) for line in (job / 'test-primary-sync.jsonl').read_text().splitlines()]
    assert events == [{'operation': 'tracking', 'path': None}]
    assert not (job / 'managed-execution/tracking-attempt.json').exists()
    assert training.evidence(item['state'], 'demo', 'alpha')['archive_status'] == 'no_accepted_archive'
    assert len((item['markers'] / 'first-work.jsonl').read_text().splitlines()) == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('failure, native_state, executor_returncode, tracking_status, error_type', [
    ('missing-module', None, 1, 'raised', 'ModuleNotFoundError'),
    ('service', 'FAILED', 0, 'raised', 'RuntimeError'),
    ('lost-after-send', None, 79, 'unknown', None),
    ('existing-run', 'FAILED', 0, 'raised', 'Blocked'),
])
def test_training_evidence_verifies_retained_archive_after_tracking_failure(
        configuration_execution, monkeypatch, failure, native_state, executor_returncode, tracking_status, error_type):
    item = configuration_execution
    monkeypatch.setenv('ERGORA_TEST_TRAINING_TRACKING_FAILURE', failure)
    execution = run_configuration_execution(item)
    state, job = item['state'], item['job']
    stopped_path = job / 'managed-execution/stopped.json'
    terminal = job / 'result.json'
    if native_state is None:
        assert not terminal.exists()
    else:
        saved = json.loads(terminal.read_bytes())
        assert saved['state'] == native_state and saved['gate'] is None
        assert ('reconcile tracking records' if failure == 'existing-run' else 'tracking service unavailable') in saved['detail']

    gate = json.loads((job / 'gate-report.json').read_bytes())
    assert gate['passed'] is True
    archive = Path(gate['archive_report']['archive_path'])
    originals = {path: path.read_bytes() for location in (archive, job) for path in location.rglob('*')
                 if path.is_file()}
    plain = training.evidence(state, 'demo', 'alpha')
    assert 'retained_archive' not in plain and plain['archive_status'] == 'no_accepted_archive'
    result = training.evidence(state, 'demo', 'alpha', retained_archive=True)
    retained = result['retained_archive']
    assert result['archive'] is result['recorded_gate_report'] is result['execution_success'] is None
    assert result['archive_status'] == 'no_accepted_archive'
    assert result['approval_status'] == 'not_evaluated' and result['runtime_status'] == 'not_queried'
    assert retained['status'] == 'verified' and retained['native_result_state'] == native_state
    assert retained['executor_process']['returncode'] == executor_returncode
    assert retained['attempt_sha256'] == execution['record_sha256']['attempt']
    assert retained['reap_record_sha256'] == execution['record_sha256']['stopped']
    assert retained['archive']['evidence_sha256'] == gate['evidence_sha256']
    assert retained['archive']['artifact_content_status'] == 'verified'
    checkpoint = job / 'managed-execution/tracking-attempt.json'
    tracking = retained['tracking']
    assert tracking['status'] == tracking_status and tracking.get('error_type') == error_type
    assert tracking['tracking_attempt_sha256'] == hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    original_attempt = job / 'managed-execution/attempt.json'
    expected = json.loads(checkpoint.read_bytes())
    assert expected['attempt_sha256'] == hashlib.sha256(original_attempt.read_bytes()).hexdigest()
    assert expected['clock_sha256'] == execution['records']['launch']['clock_sha256']
    assert expected['gate_report_sha256'] == retained['gate_report_sha256']
    assert expected['archive_output_sha256'] == retained['archive_output_sha256']
    artifact = archive / 'configuration-receipt.json'
    text = originals[artifact].decode('utf-8')
    selector = {'retained_archive': True, 'artifact': artifact.name, 'evidence_sha256': gate['evidence_sha256']}
    selected = training.evidence(state, 'demo', 'alpha', **selector, offset=3, limit=11)
    assert selected == {**result, 'artifact': {
        'path': artifact.name, 'sha256': hashlib.sha256(originals[artifact]).hexdigest(),
        'bytes': len(originals[artifact]), 'characters': len(text), 'offset': 3, 'limit': 11,
        'next_offset': 14, 'text': text[3:14],
    }}
    if failure == 'missing-module':
        from contextlib import redirect_stderr

        from ergora.interfaces.cli import main

        output = io.StringIO()
        with redirect_stdout(output):
            assert main(['--home', str(state.root), 'run', 'experiment', 'evidence', 'demo', 'alpha', '--retained-archive',
                         '--artifact', artifact.name, '--evidence-sha256', gate['evidence_sha256'],
                         '--offset', '3', '--limit', '11']) == 0
        assert json.loads(output.getvalue()) == selected
        if sys.platform == 'linux':
            error = io.StringIO()
            with redirect_stderr(error), redirect_stdout(io.StringIO()):
                assert main(['--home', str(state.root), 'run', 'experiment', 'tracking-observe', 'demo', 'alpha',
                    '--artifact', artifact.name, '--metric', 'gate_passed', '--mlflow-run-id', 'a' * 32,
                    '--evidence-sha256', gate['evidence_sha256'], '--tracking-attempt-sha256', 'f' * 64]) == 2
            assert 'exact original tracking attempt SHA-256' in error.getvalue()
    for options, error in (
            ({'evidence_sha256': 'f' * 64}, 'exact retained evidence SHA-256'),
            ({'artifact': '../configuration-receipt.json'}, 'absent from the original retained evidence index'),
            ({'offset': len(text) + 1}, 'offset exceeds'),
            ({'evidence_sha256': None, 'screen_result_sha256': gate['evidence_sha256']}, 'full evidence SHA-256')):
        with pytest.raises(ValueError, match=error):
            training.evidence(state, 'demo', 'alpha', **{**selector, **options})
    provider_send = job / 'test-tracking-send'
    if failure == 'lost-after-send':
        assert provider_send.read_text() == gate['manifest_sha256']
        assert not (job / 'managed-execution/tracking-outcome.json').exists()
    else:
        assert not provider_send.exists()
        outcome = job / 'managed-execution/tracking-outcome.json'
        try:
            donor = json.loads(originals[outcome])
            outcome.write_text(json.dumps({**donor, 'tracking_attempt_sha256': '0' * 64}))
            observation = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
            assert observation['status'] == 'verified' and observation['tracking']['status'] == 'unavailable'
            assert 'differs from its complete original identity' in observation['tracking']['reason']
        finally:
            outcome.write_bytes(originals[outcome])
    with pytest.raises(ValueError):
        training.baseline_reference(state, 'demo', 'alpha', evidence_sha256=gate['evidence_sha256'])
    with pytest.raises(ValueError):
        training.execute(state, 'demo', 'alpha', 1, item['submission']['intent_sha256'],
            item['submission']['run_id'], item['native_sha256'], confirm=True)

    stopped_path.unlink()
    try:
        unavailable = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert unavailable['status'] == 'unavailable' and 'reap record' in unavailable['reason']
        with pytest.raises(ValueError, match='reap record'):
            training.evidence(state, 'demo', 'alpha', **selector)
    finally:
        stopped_path.write_bytes(originals[stopped_path])
    try:
        artifact.write_bytes(b'replaced artifact')
        unavailable = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert unavailable['status'] == 'unavailable' and 'digest differs' in unavailable['reason']
        with pytest.raises(ValueError, match='digest differs'):
            training.evidence(state, 'demo', 'alpha', **selector)
        with artifact.open('wb') as stream:
            stream.truncate(16 * 1_048_576 + 1)
        unavailable = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert unavailable['status'] == 'unavailable' and 'capacity_exceeded' in unavailable['reason']
    finally:
        artifact.write_bytes(originals[artifact])
    assert all(path.read_bytes() == raw for path, raw in originals.items())
    assert terminal.exists() == (native_state is not None)
    assert len((item['markers'] / 'first-work.jsonl').read_text().splitlines()) == 1
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
def test_retained_archive_requires_the_original_archive_output(configuration_execution, monkeypatch):
    item = configuration_execution
    monkeypatch.setenv('ERGORA_TEST_TRAINING_TRACKING_FAILURE', 'missing-module')
    run_configuration_execution(item)
    state, job = item['state'], item['job']
    gate_path = job / 'gate-report.json'
    output_path = job / 'archive-output/execution.log'
    attempts = job / 'managed-execution'
    tracking_paths = [attempts / 'tracking-attempt.json', attempts / 'tracking-outcome.json']
    tracking_originals = {path: path.read_bytes() for path in tracking_paths}
    launch = attempts / 'launch.json'
    original_launch = launch.read_bytes()
    original_gate = gate_path.read_bytes()
    original_output = output_path.read_bytes()
    gate = json.loads(original_gate)

    alternate_bundle = item['tmp_path'] / 'alternate-bundle'
    shutil.copytree(job / 'run-output', alternate_bundle)
    evidence = alternate_bundle / 'evidence.json'
    evidence.write_bytes(evidence.read_bytes() + b'\n')
    proc = subprocess.run([sys.executable, '-m', 'ergora.experiments.perfctl', '--root', str(item['prefix']), 'archive', 'alpha',
                           '--bundle', str(evidence)], check=True, capture_output=True, text=True, timeout=15)
    alternate = json.loads(proc.stdout)
    assert alternate['manifest_sha256'] == gate['manifest_sha256']
    assert alternate['evidence_sha256'] != gate['evidence_sha256']
    gate_path.write_text(json.dumps({**gate, 'evidence_sha256': alternate['evidence_sha256'],
                                    'archive_report': alternate}))
    try:
        observation = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert output_path.read_bytes() == original_output
        assert observation['status'] == 'unavailable' and 'archive output differs' in observation['reason']
        assert 'archive' not in observation
        output_path.write_bytes(proc.stdout.encode('utf-8'))
        observation = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert observation['status'] == 'unavailable' and 'tracking checkpoint differs' in observation['reason']
        for path in tracking_paths:
            path.unlink()
        observation = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert observation['status'] == 'unavailable' and 'Required original full tracking checkpoint' in observation['reason']
        donor_launch = json.loads(original_launch)
        donor_launch.pop('evidence_checkpoint')
        launch.write_text(json.dumps(donor_launch))
        observation = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert observation['status'] == 'unavailable' and 'Execution attempt differs' in observation['reason']
    finally:
        launch.write_bytes(original_launch)
        for path, raw in tracking_originals.items():
            path.write_bytes(raw)
        output_path.write_bytes(original_output)
        gate_path.write_bytes(original_gate)

    output_path.unlink()
    try:
        observation = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
        assert observation['status'] == 'unavailable' and 'archive-output/execution.log' in observation['reason']
    finally:
        output_path.write_bytes(original_output)
    restored = training.evidence(state, 'demo', 'alpha', retained_archive=True)['retained_archive']
    assert restored['status'] == 'verified'
    assert restored['archive']['evidence_sha256'] == gate['evidence_sha256']
    assert restored['archive_output_sha256'] == hashlib.sha256(original_output).hexdigest()
    assert not (job / 'result.json').exists()
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'precision': 'float16'}, {'fault': 'describe-drift'},
                                                   {'fault': 'nonfinite'}, {'fault': 'oversize'},
                                                   {'fault': 'source-drift'}, {'fault': 'configuration-drift'},
                                                   {'fault': 'receipt-sync'}], indirect=True)
def test_configuration_driver_rejects_observation_divergence_before_first_work(configuration_execution):
    item = configuration_execution
    observed = run_configuration_execution(item)
    assert observed['executor_stop_confirmed'] is True
    assert not (item['markers'] / 'first-work.jsonl').exists()
    assert len((item['markers'] / 'prepare.jsonl').read_text().splitlines()) == 1
    result = json.loads((item['job'] / 'result.json').read_bytes())
    assert result['state'] == 'FAILED', result
    assert not (item['job'] / 'gate-report.json').exists()
    assert not (item['job'] / 'run-output/evidence.json').exists()
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'fault': 'last-source-fence'},
                                                   {'fault': 'last-source-deadline'}], indirect=True)
def test_configuration_driver_checks_authority_after_the_last_source_read(configuration_execution):
    item = configuration_execution
    observed = run_configuration_execution(item)
    assert observed['executor_stop_confirmed'] is True
    assert (item['markers'] / 'prepare.jsonl').is_file()
    assert (item['markers'] / 'last-source-returned.jsonl').is_file()
    assert (item['markers'] / 'last-guard-rejected.jsonl').is_file()
    assert not (item['markers'] / 'first-work.jsonl').exists()
    assert not (item['job'] / 'run-output/evidence.json').exists()
    assert len((item['markers'] / 'prepare.jsonl').read_text().splitlines()) == 1
    assert len((item['markers'] / 'describe.jsonl').read_text().splitlines()) == 2
    assert json.loads((item['job'] / 'run-output/configuration-receipt.json').read_bytes())['managed'] == {
        name + '_sha256': observed['record_sha256'][name] for name in ('request', 'launch', 'attempt', 'ack')}


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('configuration_execution', [{'fault': 'last-source-request-drift'}], indirect=True)
def test_configuration_driver_rechecks_published_request_bytes_before_first_work(configuration_execution):
    item = configuration_execution
    observed = run_configuration_execution(item)
    assert observed['executor_stop_confirmed'] is True
    drift = json.loads((item['markers'] / 'request-drift.jsonl').read_text())
    receipt = json.loads((item['job'] / 'run-output/configuration-receipt.json').read_bytes())
    original = (item['job'] / 'run-output/request-before-drift.json').read_bytes()
    changed = (item['job'] / 'configuration-request.json').read_bytes()
    assert changed == original + b'\n' and json.loads(changed) == json.loads(original)
    assert hashlib.sha256(original).hexdigest() == drift['original_sha256']
    assert drift['original_sha256'] == receipt['request_sha256']
    assert drift['changed_sha256'] != receipt['request_sha256']
    assert (item['markers'] / 'prepare.jsonl').is_file()
    assert len((item['markers'] / 'describe.jsonl').read_text().splitlines()) == 2
    assert not (item['markers'] / 'first-work.jsonl').exists()
    assert not (item['job'] / 'run-output/evidence.json').exists()
    result = json.loads((item['job'] / 'result.json').read_bytes())
    assert result['state'] == 'FAILED', result
    assert 'Configuration driver request bytes changed' in (item['job'] / 'run-output/execution.log').read_text()


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
def test_configuration_driver_wrong_raw_hash_never_constructs_or_runs(configuration_execution):
    item = configuration_execution
    runtime, prefix = item['runtime'], item['prefix']
    manifest = json.loads((runtime / 'training/manifests/alpha.json').read_bytes())
    manifest['candidate_config_sha256'] = '0' * 64
    raw = (json.dumps(manifest, indent=2) + '\n').encode()
    for path in (runtime / 'training/manifests/alpha.json', prefix / 'experiments/alpha/manifest.json'):
        path.write_bytes(raw)
    spec = json.loads((runtime / 'training/specs/alpha.json').read_bytes())
    spec['binding']['manifest_sha'] = hashlib.sha256(raw).hexdigest()
    (runtime / 'training/specs/alpha.json').write_text(json.dumps(spec) + '\n')
    item['selection'][-1]['candidates'][0]['manifest_sha256'] = spec['binding']['manifest_sha']
    observed = run_configuration_execution(item)
    assert observed['executor_stop_confirmed'] is True
    assert not item['markers'].exists()
    assert not (item['job'] / 'run-output/evidence.json').exists()
    assert json.loads((item['job'] / 'result.json').read_bytes())['state'] == 'FAILED'


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
def test_configuration_driver_manual_native_entry_has_no_execution_authority(configuration_execution):
    item = configuration_execution
    job = item['runtime'] / 'training/jobs/alpha'
    job.mkdir(parents=True)
    request = {'schema_version': 1, 'job_id': 'local-perf-alpha', 'runner': item['runner'],
               'experiment': json.loads((item['runtime'] / 'training/specs/alpha.json').read_bytes())}
    (job / 'request.json').write_text(json.dumps(request) + '\n')
    environment = {**os.environ, 'AGENTFLOW_CONFIG_DIR': item['definition']['execution']['config_directory'],
        'AGENTFLOW_STATE_DIR': item['definition']['execution']['state_directory'],
        'PYTHONPATH': str(Path(ergora.__file__).parent.parent)}
    command = [sys.executable, '-B', '-P', str(Path(__file__).parent / 'fixtures/training_executor_client.py'),
               'no-hook', str(job)]
    result = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['error_type'] == 'Blocked'
    assert not (job / 'started.json').exists() and not (job / 'result.json').exists()
    assert not item['markers'].exists()


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('boundary,configuration_execution', [
    pytest.param('explicit-fence', {'fault': 'reader-timeout'}, id='explicit-fence-configuration_execution0'),
    pytest.param('work-deadline', {'fault': 'reader-timeout', 'test_runner_timeout_seconds': 60},
                 id='work-deadline-configuration_execution0'),
], indirect=['configuration_execution'])
def test_configuration_driver_stops_the_actual_reader_without_returning_its_launch(configuration_execution, boundary):
    from datetime import datetime, timedelta

    from ergora.runtime import budget_clock

    item = configuration_execution
    work_deadline = boundary == 'work-deadline'
    # Real admission and interpreter startup consume the original clock. Leave
    # headroom for both while the fixture's runner cap stays above that clock.
    wall, cleanup = (32, 5) if work_deadline else (60, 10)
    authorization = item['state'].root / 'training-cycles/demo/budget/authorization.json'
    original_authorization = clock = reader = None

    def after_request(active):
        nonlocal original_authorization, clock, reader
        original_authorization = authorization.read_bytes()
        clock = json.loads(original_authorization)['clock']
        marker = active['markers'] / 'prepare.jsonl'
        allowance = budget_clock.remaining(clock, wall, cleanup) if work_deadline else 10
        until = time.monotonic() + allowance
        rows = []
        while not rows and time.monotonic() < until:
            if marker.exists():
                rows = marker.read_text().splitlines()
            if not rows:
                time.sleep(.02)
        assert len(rows) == 1, 'The real reader must start once before the boundary'
        prepared = json.loads(rows[0])
        original_reader = prepared['process_identity']
        reader = {**original_reader, 'start_ticks': str(original_reader['start_ticks'])}
        assert prepared['pid'] == reader['pid']
        assert processes.identity(reader['pid']) == reader
        if work_deadline:
            assert budget_clock.remaining(clock, wall, cleanup) > 0
        else:
            installation = Path(active['definition']['execution']['installation'])
            environment = {**os.environ,
                'AGENTFLOW_CONFIG_DIR': active['definition']['execution']['config_directory'],
                'AGENTFLOW_STATE_DIR': active['definition']['execution']['state_directory'],
                'PYTHONPATH': str(IMPORT_ROOT)}
            program = '''import asyncio,json,sys
from pathlib import Path
from ergora.experiments.runner import binding_from,create_adapter
from ergora.experiments.temporal.models import Job
record=json.loads(Path(sys.argv[1]).read_bytes())
asyncio.run(create_adapter().cancel_job_group(Job(binding_from(record['experiment']['binding']),record['job_id'])))
'''
            fenced = subprocess.run([str(installation / '.venv/bin/python'), '-P', '-c', program,
                str(active['job'] / 'request.json')], env=environment, capture_output=True, text=True, timeout=10)
            assert fenced.returncode == 0, fenced.stderr

    observed = run_configuration_execution(item, wall=wall, cleanup=cleanup, on_requested=after_request,
                                           stop_wait_seconds=wall if work_deadline else 20)
    assert observed['executor_stop_confirmed'] is True
    assert all(observed['records'][name] is not None for name in ('request', 'launch', 'attempt', 'ack', 'stopped'))
    if work_deadline:
        total_deadline = datetime.fromisoformat(clock['deadline_at'])
        work_cutoff = total_deadline - timedelta(seconds=cleanup)
        reaped_at = datetime.fromisoformat(observed['records']['stopped']['reaped_at'])
        assert work_cutoff <= reaped_at <= total_deadline
    assert not (item['markers'] / 'first-work.jsonl').exists()
    assert not (item['job'] / 'run-output/evidence.json').exists()
    assert len((item['markers'] / 'prepare.jsonl').read_text().splitlines()) == 1
    assert authorization.read_bytes() == original_authorization
    before = {path: path.read_bytes() for path in (item['job'] / 'managed-execution').iterdir() if path.is_file()}
    training.execution(item['state'], 'demo', 'alpha')
    training.submission(item['state'], 'demo', 'alpha')
    with pytest.raises(ValueError):
        training.execute(item['state'], 'demo', 'alpha', 1, item['submission']['intent_sha256'],
            item['submission']['run_id'], item['native_sha256'], confirm=True)
    assert all(path.read_bytes() == raw for path, raw in before.items())
    assert len((item['markers'] / 'prepare.jsonl').read_text().splitlines()) == 1
    for name in ('supervisor', 'executor'):
        assert_budget_process_stopped(observed['records']['attempt'][name])
    assert_budget_process_stopped(reader)


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.skipif(sys.platform != 'linux', reason='Native managed admission requires Linux/WSL2')
def test_execution_admission_waits_for_the_original_request_writer(cycle_selection, service, tmp_path, monkeypatch):
    import signal

    import ergora.experiments.consent as training_cycles
    from ergora.runtime import processes

    service[0]('accepted', budget_scenario='managed-no-launch')
    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=50, cleanup=10)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    owner = json.loads((runtime / 'ergora/training-submissions/alpha.budget/owner.json').read_bytes())
    expected = {key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')}
    marker = service[1]
    try:
        created = native_budget_create(definition, 'alpha', managed=True)
        assert created.returncode == 0, created.stderr
        request = runtime / 'training/jobs/alpha/request.json'
        monkeypatch.setenv('ERGORA_TEST_TRAINING_WRITER_LOCK', '1')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(training.execute, state, 'demo', 'alpha', 1, submitted['intent_sha256'],
                submitted['run_id'], hashlib.sha256(request.read_bytes()).hexdigest(), confirm=True)
            try:
                until = time.monotonic() + 10
                while not marker.with_suffix('.admission-contended').exists() and time.monotonic() < until:
                    time.sleep(.02)
                assert marker.with_suffix('.writer-held').exists() and marker.with_suffix('.admission-contended').exists()
                assert not marker.with_suffix('.execution-launch').exists()
            finally:
                marker.with_suffix('.writer-release').touch()
            assert future.result(timeout=10)['status'] == 'requested'
        until = time.monotonic() + 10
        while not marker.with_suffix('.execution-launch').exists() and time.monotonic() < until:
            time.sleep(.02)
        assert marker.with_suffix('.execution-launch').exists()
    finally:
        with suppress(OSError, ValueError):
            processes.notify_identity(expected, signal.SIGTERM)
        wait_budget_stopped(runtime, seconds=25)


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.skipif(sys.platform != 'linux', reason='Native managed admission requires Linux/WSL2')
def test_explicit_execution_consumes_one_launch_even_if_no_process_starts(cycle_selection, service, tmp_path, monkeypatch):
    import signal

    import ergora.experiments.consent as training_cycles
    from ergora.runtime import processes

    service[0]('accepted', budget_scenario='managed-no-launch')
    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=50, cleanup=10)
    revision = state.project('demo')['revision']
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], revision)
    budget = runtime / 'ergora/training-submissions/alpha.budget'
    owner = json.loads((budget / 'owner.json').read_bytes())
    expected_owner = {key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')}
    try:
        assert owner['schema_version'] == 2 and owner['execution_capability'] is not None
        created = native_budget_create(definition, 'alpha', managed=True)
        assert created.returncode == 0, created.stderr
        job = runtime / 'training/jobs/alpha'
        request_sha = hashlib.sha256((job / 'request.json').read_bytes()).hexdigest()
        training.submission(state, 'demo', 'alpha')
        assert training.resume_start(state, 'demo', 'alpha', revision, submitted['intent_sha256'])['status'] == 'submitted'
        assert training.execution(state, 'demo', 'alpha')['status'] == 'not_requested'
        assert not (job / 'managed-execution').exists()
        run = submitted['run_id']
        for scenario in ('foreign-memo', 'input-collision', 'nonqueued', 'another-job'):
            service[0](scenario, budget_scenario='managed-no-launch')
            with pytest.raises(ValueError):
                training.execute(state, 'demo', 'alpha', revision, submitted['intent_sha256'], run, request_sha, confirm=True)
            assert not (job / 'managed-execution').exists()
        service[0]('accepted', budget_scenario='managed-no-launch')
        for intent_sha, run_id, native_sha in (('0' * 64, run, request_sha),
                (submitted['intent_sha256'], 'another-run', request_sha), (submitted['intent_sha256'], run, '0' * 64)):
            with pytest.raises(ValueError):
                training.execute(state, 'demo', 'alpha', revision, intent_sha, run_id, native_sha, confirm=True)
            assert not (job / 'managed-execution').exists()

        # The real request is published, but its CLI reply is deliberately lost.
        invoke = training_native.training_execution
        def lost_reply(project, home, operation, payload, **kwargs):
            result = invoke(project, home, operation, payload, **kwargs)
            if operation == 'request':
                raise ValueError('Controlled loss of explicit request reply')
            return result
        monkeypatch.setattr(training_native, 'training_execution', lost_reply)
        with pytest.raises(ValueError, match='Controlled loss'):
            training.execute(state, 'demo', 'alpha', revision, submitted['intent_sha256'], run, request_sha, confirm=True)
        marker = service[1].with_suffix('.execution-launch')
        until = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < until:
            time.sleep(.03)
        launch = (job / 'managed-execution/launch.json').read_bytes()
        observed = training.execution(state, 'demo', 'alpha')
        assert observed['records']['launch']['execution_phase_id'] == json.loads(marker.read_bytes())['phase_id']
        assert observed['records']['attempt'] is None and observed['executor_stop_confirmed'] is None
        monkeypatch.setattr(training_native, 'training_execution', invoke)
        final = budget / 'final.json'
        until = time.monotonic() + 10
        while not final.exists() and time.monotonic() < until:
            time.sleep(.03)
        assert final.exists() and json.loads(final.read_bytes())['status'] == 'fenced'
        with pytest.raises(ValueError):
            training.execute(state, 'demo', 'alpha', revision, submitted['intent_sha256'], run, request_sha, confirm=True)
        assert (job / 'managed-execution/launch.json').read_bytes() == launch
        assert not (job / 'started.json').exists() and not (job / 'result.json').exists()
        assert json.loads(service[1].read_bytes())['starts'] == 1
    finally:
        with suppress(OSError, ValueError):
            processes.notify_identity(expected_owner, signal.SIGTERM)
        wait_budget_stopped(runtime, seconds=25)


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.skipif(sys.platform != 'linux', reason='Native managed admission requires Linux/WSL2')
def test_execute_startup_failure_keeps_the_consumed_launch_and_cleans_the_original_run(cycle_selection, service, tmp_path):
    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario='managed-launch-failed')
    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=50, cleanup=10)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    try:
        created = native_budget_create(definition, 'alpha', managed=True)
        assert created.returncode == 0, created.stderr
        job = runtime / 'training/jobs/alpha'
        request_sha = hashlib.sha256((job / 'request.json').read_bytes()).hexdigest()
        training.execute(state, 'demo', 'alpha', 1, submitted['intent_sha256'], submitted['run_id'], request_sha, confirm=True)
        budget = runtime / 'ergora/training-submissions/alpha.budget'
        final_path = budget / 'final.json'
        until = time.monotonic() + 10
        while not final_path.exists() and time.monotonic() < until:
            time.sleep(.03)
        assert final_path.exists(), 'Startup failure must enter original fence/cleanup without waiting for compute expiry'
        final = json.loads(final_path.read_bytes())
        assert final['status'] == 'fenced' and final['control']['status'] == 'requested'
        assert final['control']['signal_delivery'] == 'acknowledged'
        failed = next(item for item in final['phases'] if item['mode'] == 'execute')
        assert failed['status'] == 'unknown' and failed['stopped'] is False
        assert 'Controlled execute supervisor startup failure' in failed['reason']
        launch = (job / 'managed-execution/launch.json').read_bytes()
        assert json.loads(service[1].read_bytes())['starts'] == 1
        assert not (job / 'started.json').exists() and not (job / 'result.json').exists()
        wait_budget_stopped(runtime, seconds=15)
        with pytest.raises(ValueError):
            training.execute(state, 'demo', 'alpha', 1, submitted['intent_sha256'], submitted['run_id'], request_sha, confirm=True)
        assert (job / 'managed-execution/launch.json').read_bytes() == launch
    finally:
        wait_budget_stopped(runtime, seconds=25)


@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.skipif(sys.platform != 'linux', reason='Real native publications and callback require Linux')
@pytest.mark.parametrize('boundary,fault', [
    ('attempt', 'source'), ('ack', 'root'), ('attempt', 'clock'), ('ack', 'interpreter')])
def test_native_final_publications_recheck_sources_root_and_original_clock(
        cycle_selection, service, tmp_path, monkeypatch, boundary, fault):

    from ergora.experiments import consent

    service[0]('accepted', budget_scenario='native-publication')
    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=60, cleanup=10)
    marker = tmp_path / 'native-boundary'
    copied = tmp_path / 'native-source-package'
    shutil.copytree(PACKAGE_ROOT, copied / 'ergora', ignore=shutil.ignore_patterns('__pycache__'))
    monkeypatch.setenv('ERGORA_TEST_NATIVE_PACKAGE', str(copied))
    monkeypatch.setenv('ERGORA_TEST_TRAINING_CONTROLLER_PAUSE', boundary)
    monkeypatch.setenv('ERGORA_TEST_TRAINING_CONTROLLER_MARKER', str(marker))
    monkeypatch.setenv('ERGORA_TEST_NATIVE_BOUNDARY_FAULT', fault)
    interpreter = Path(definition['execution']['installation']) / '.venv/bin/python'
    retained_interpreter = interpreter.with_name('python.native-gate-retained')
    try:
        submitted = consent.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
        created = native_budget_create(definition, 'alpha', managed=True)
        assert created.returncode == 0, created.stderr
        job = runtime / 'training/jobs/alpha'
        native_request = (job / 'request.json').read_bytes()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(training.execute, state, 'demo', 'alpha', 1, submitted['intent_sha256'],
                submitted['run_id'], hashlib.sha256(native_request).hexdigest(), confirm=True)
            try:
                until = time.monotonic() + 15
                while not marker.exists() and time.monotonic() < until:
                    time.sleep(.02)
                assert marker.exists(), 'The actual native publication must be reached'
                if fault == 'source':
                    path = copied / 'ergora/execution/registered.py'
                    path.write_bytes(path.read_bytes() + b'\n')
                elif fault == 'root':
                    path = copied / 'ergora/data/training/compare_runs.py'
                    path.write_bytes(path.read_bytes() + b'\n')
                elif fault == 'interpreter':
                    interpreter.rename(retained_interpreter)
                    assert not interpreter.is_file()
                assert not (job / 'started.json').exists()
            finally:
                marker.with_suffix('.release').touch()
            assert future.result(timeout=12)['status'] == 'requested'
        if fault in ('interpreter', 'parent-work'):
            attempt = json.loads((job / 'managed-execution/attempt.json').read_bytes())
            until = time.monotonic() + 10
            while recorded_process_is_active(attempt['executor']) and time.monotonic() < until:
                time.sleep(.02)
            assert not recorded_process_is_active(attempt['executor'])
            if fault == 'interpreter':
                retained_interpreter.rename(interpreter)
            else:
                sampled = json.loads(marker.with_suffix('.clock').read_bytes())
                assert sampled['boot_id'] == sampled['clock']['boot_id']
                assert sampled['work_remaining'] < 0 < sampled['total_remaining']
        stop_controller_test_owner(runtime)
        records = training.execution(state, 'demo', 'alpha')['records']
        assert all(records[name] is not None for name in ('request', 'launch', 'attempt'))
        assert (records['ack'] is not None) is (boundary == 'ack')
        # A real S may record its actual reap after an ack. That stop is an
        # execution observation, even though the callback never ran the runner.
        assert (records['stopped'] is not None) is (boundary == 'ack')
        assert (job / 'request.json').read_bytes() == native_request
        assert not (job / 'started.json').exists() and not (job / 'result.json').exists()
        if fault in ('interpreter', 'parent-work'):
            output = runtime / 'ergora/training-submissions/alpha.budget/observations' / (
                'execute-' + records['launch']['execution_phase_id']) / 'helper/stderr.txt'
            expected = (b'Original native interpreter is unavailable' if fault == 'interpreter' else
                        b'Original execution fence, owner or computation deadline forbids work')
            assert expected in output.read_bytes()
        assert json.loads(service[1].read_bytes())['starts'] == 1
    finally:
        marker.with_suffix('.release').touch()
        if retained_interpreter.exists() or retained_interpreter.is_symlink():
            retained_interpreter.rename(interpreter)
        stop_controller_test_owner(runtime)


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('fault', ['final-file-blocked', 'final-directory-blocked'])
def test_cycle_final_publication_is_bounded_and_dead_owner_recovers_only_the_same_fence(cycle_selection, service, tmp_path, fault):
    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario=fault)
    # Retain the same compute window, with room to reach the injected final
    # publication fault after fence and control cleanup.
    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=14)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    prefix = runtime / 'ergora/training-submissions'
    # A fast submission can return before the full cleanup allowance elapses.
    # Wait through the selected authorization, then allow process reaping.
    wait_budget_stopped(runtime, seconds=authorized['total_remaining_seconds'] + 5)
    assert service[1].with_suffix('.final-blocked').read_text() == fault
    original = {p: p.read_bytes() for p in prefix.rglob('*') if p.is_file()}
    fence = runtime / 'training/fences/alpha.json'
    raw = fence.read_bytes()
    observed = training.submission(state, 'demo', 'alpha')
    assert observed['budget']['owner_status'] == ('unknown' if fault == 'final-file-blocked' else 'fenced')
    assert observed['budget']['local_fence']['sha256'] == hashlib.sha256(raw).hexdigest()
    assert observed['budget']['executor_stop_confirmed'] is None
    assert all(p.read_bytes() == content for p, content in original.items()) and fence.read_bytes() == raw
    assert training.resume_start(state, 'demo', 'alpha', 1, submitted['intent_sha256'])['status'] == 'submitted'
    assert json.loads(service[1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_start_returns_before_automatic_fence_blocks_a_late_native_create(cycle_selection, service, tmp_path):
    import base64

    from temporalio.api.workflowservice.v1 import StartWorkflowExecutionRequest

    import ergora.experiments.consent as training_cycles

    state, definition, runtime, _, _, request = cycle_selection
    request['budget'].update(wall_seconds=12, cleanup_seconds=3, control_timeout_seconds=4)
    source = tmp_path / 'finite-input'
    selected = training_cycles.create(state, 'demo', request, source)
    authorized = training_cycles.authorize(state, 'demo', 'budget', source, selected['sha256'], 1, confirm=True)
    assert authorized['status'] == 'ready'
    before = {p: p.read_bytes() for p in (state.root / 'training-cycles/demo/budget').iterdir()}
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    assert submitted['status'] == 'submitted' and submitted['budget']['owner_status'] == 'active'
    assert not (runtime / 'training/fences/alpha.json').exists()
    record = json.loads(service[1].read_bytes())
    encoded = StartWorkflowExecutionRequest.FromString(base64.b64decode(record['request']))
    assert encoded.task_queue.name == 'ergora-training-budget'
    prefix = runtime / 'ergora/training-submissions'
    intent = json.loads((prefix / 'alpha.intent.json').read_bytes())
    assert intent['budget']['authorization_sha256'] == authorized['authorization_sha256']
    attempt = (prefix / 'alpha.attempt.json').read_bytes()
    wait_budget_stopped(runtime)
    observed = training.submission(state, 'demo', 'alpha')['budget']
    assert observed['local_fence'] and observed['executor_stop_confirmed'] is None
    late = native_budget_create(definition, 'alpha', managed=False)
    assert late.returncode != 0 and 'fenced against further submission' in late.stderr
    assert not (runtime / 'training/jobs/alpha/request.json').exists()
    assert (prefix / 'alpha.attempt.json').read_bytes() == attempt
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert json.loads(service[1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_held_start_does_not_hold_the_deadline_owner_or_its_native_fence(cycle_selection, service, tmp_path):
    import ergora.experiments.consent as training_cycles

    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=18, cleanup=6, timeout=20)
    select, record = service
    select('held-start')
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(training_cycles.start, state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
        try:
            until = time.monotonic() + 10
            while not record.with_suffix('.held').exists() and time.monotonic() < until:
                time.sleep(.02)
            assert record.with_suffix('.held').exists()
            wait_budget_stopped(runtime)
            assert (runtime / 'training/fences/alpha.json').exists() and not future.done()
        finally:
            record.with_suffix('.continue').touch()
        assert future.result(timeout=10)['status'] == 'submitted'
    observed = json.loads(record.read_bytes())
    assert 'fenced against further submission' in observed['native_create_error']
    assert observed['native_lookup_after'] is None and observed['starts'] == 1
    assert not (runtime / 'training/jobs/alpha/request.json').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_managed_create_requires_its_live_owner_and_preserves_single_start_slot(cycle_selection, service, tmp_path):
    import ergora.experiments.consent as training_cycles

    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=5)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    created = native_budget_create(definition, 'alpha', managed=True)
    assert created.returncode == 0, created.stderr
    prefix = runtime / 'ergora/training-submissions'
    original = {name: (prefix / ('alpha.' + name + '.json')).read_bytes() for name in ('intent', 'attempt', 'result')}
    try:
        owner = json.loads((prefix / 'alpha.budget/owner.json').read_bytes())
        assert owner['schema_version'] == 2
        assert owner['execution_capability']['admission_protocol'] == native_resources.TRAINING_PROTOCOL
        assert not (runtime / 'training/jobs/alpha/managed-execution').exists()
        assert training.start(state, 'demo', 'alpha', 1, submitted['manifest_sha256'])['status'] == 'submitted'
        assert training.resume_start(state, 'demo', 'alpha', 1, submitted['intent_sha256'])['status'] == 'submitted'
        # A second cycle cannot take ownership of the original immutable intent.
        with pytest.raises(ValueError, match='cannot switch or adopt'):
            training.start(state, 'demo', 'alpha', 1, submitted['manifest_sha256'],
                budget={'cycle_id': 'another', 'authorization_sha256': authorized['authorization_sha256']})
    finally:
        import signal
        owner = json.loads((prefix / 'alpha.budget/owner.json').read_bytes())
        os.kill(owner['pid'], signal.SIGTERM)
        wait_budget_stopped(runtime)
    assert all((prefix / ('alpha.' + name + '.json')).read_bytes() == raw for name, raw in original.items())
    assert json.loads(service[1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Existing native jobs use the original Linux registry')
def test_managed_create_keeps_existing_jobs_when_the_start_intent_is_unreadable(prepared, tmp_path):
    pytest.importorskip('temporalio')
    _, definition, runtime, _, _, _ = prepared
    created = native_budget_create(definition, 'alpha', managed=False)
    assert created.returncode == 0, created.stderr
    job = runtime / 'training/jobs/alpha'
    original = (job / 'request.json').read_bytes()
    intent = runtime / 'ergora/training-submissions/alpha.intent.json'
    intent.parent.mkdir(parents=True, exist_ok=True)
    for raw in (b'{"incomplete":', b'null', b'{"budget":null}', b'[' * 10_000 + b'0' + b']' * 10_000):
        intent.write_bytes(raw)
        existing = native_budget_create(definition, 'alpha', managed=True)
        assert existing.returncode == 0, existing.stderr
        assert (job / 'request.json').read_bytes() == original and intent.read_bytes() == raw
        saved = tmp_path / 'original-job'
        job.rename(saved)
        try:
            refused = native_budget_create(definition, 'alpha', managed=True)
            assert refused.returncode != 0 and not job.exists()
        finally:
            saved.rename(job)


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_owner_death_blocks_managed_create_without_restarting_or_new_attempt(cycle_selection, service, tmp_path):
    import signal

    import ergora.experiments.consent as training_cycles

    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=30, cleanup=5)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    prefix = runtime / 'ergora/training-submissions'
    original = {p: p.read_bytes() for p in prefix.glob('alpha.*.json')}
    owner_path = prefix / 'alpha.budget/owner.json'
    owner_bytes = owner_path.read_bytes()
    owner = json.loads(owner_bytes)
    os.kill(owner['pid'], signal.SIGKILL)
    until = time.monotonic() + 5
    from ergora.experiments.budget import _process_identity
    while time.monotonic() < until:
        try:
            _process_identity(owner['pid'])
        except (OSError, ValueError):
            break
        time.sleep(.02)
    assert not (runtime / 'training/fences/alpha.json').exists()
    denied = native_budget_create(definition, 'alpha', managed=True)
    assert denied.returncode != 0 and 'owner is unconfirmed' in denied.stderr
    observed = training.resume_start(state, 'demo', 'alpha', 1, submitted['intent_sha256'])
    assert observed['budget']['owner_status'] == 'unknown'
    assert not (runtime / 'training/jobs/alpha/request.json').exists()
    assert owner_path.read_bytes() == owner_bytes and all(p.read_bytes() == raw for p, raw in original.items())
    assert json.loads(service[1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_completed_native_success_keeps_its_evidence_and_manual_release_unfenced(cycle_selection, service, tmp_path):
    import ergora.experiments.consent as training_cycles

    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=5)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    created = native_budget_create(definition, 'alpha', managed=True)
    assert created.returncode == 0, created.stderr
    write = cycle_selection[4]
    job = runtime / 'training/jobs/alpha'
    request = json.loads((job / 'request.json').read_bytes())
    detail = 'Synthetic completed CPU contract'
    native_job = {'binding': request['experiment']['binding'], 'job_id': request['job_id']}
    prior = {'schema_version': 1, 'intent_sha256': submitted['intent_sha256'],
        'authorization_sha256': authorized['authorization_sha256'], 'status': 'completed',
        'native': {'job': native_job, 'state': 'SUCCEEDED', 'detail': detail},
        'gate': {'job': native_job, 'passed': True, 'evidence_sha': 'd' * 64,
                 'report_uri': (job / 'gate-report.json').as_uri(), 'summary': ''},
        'recorded_at': '2000-01-01T00:00:00.000000+00:00', 'total_remaining_seconds': 0.0,
        'executor_stop_confirmed': None}
    # Fill the original final envelope, leaving room for its variable timestamp
    # and remaining time, but less than the new phase observation overhead.
    prior_bytes = len((json.dumps(prior, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8'))
    summary = 'A' * (training_cycles.MAX_RECORD_BYTES - prior_bytes - 128) + '训练✓'
    gate = {'binding': request['experiment']['binding'], 'manifest_sha256': submitted['manifest_sha256'],
            'passed': True, 'evidence_sha256': 'd' * 64, 'summary': summary}
    digest = write(job / 'gate-report.json', gate)
    write(job / 'result.json', {'binding': gate['binding'], 'job_id': request['job_id'],
        'state': 'SUCCEEDED', 'detail': detail, 'gate': {'report': str(job / 'gate-report.json'),
        'report_sha256': digest, 'mlflow_run_id': 'synthetic-no-training'}})
    originals = {p: p.read_bytes() for p in job.iterdir()}
    folder = wait_budget_stopped(runtime)
    diagnostic = json.loads(next((folder / 'launches').glob('*/stdout.json')).read_bytes())
    prior = {key: value for key, value in diagnostic.items() if key not in ('phases', 'overrun_seconds', 'publication')}
    current = {key: value for key, value in diagnostic.items() if key != 'publication'}
    def size(value):
        return len((json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8'))
    assert size(prior) <= training_cycles.MAX_RECORD_BYTES < size(current)
    assert next((folder / 'observations').glob('monitor-*/helper/stdout.txt')).stat().st_size <= training_cycles.MAX_RECORD_BYTES
    assert (folder / 'final.json').stat().st_size <= 2 * training_cycles.MAX_RECORD_BYTES
    final = json.loads((folder / 'final.json').read_bytes())
    assert final['status'] == 'completed' and final['gate']['passed'] is True
    assert final['gate']['summary'] == summary
    public = training.submission(state, 'demo', 'alpha')['budget']
    assert public['owner_status'] == 'completed' and public['final'] == final
    assert not (runtime / 'training/fences/alpha.json').exists()
    assert not (runtime / 'ergora/training-cancellations').exists()
    assert all(p.read_bytes() == raw for p, raw in originals.items())


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('fault', ['monitor-blocked', 'fence-flush-failed', 'fence-flush-blocked'])
def test_cycle_supervises_blocking_observation_and_recovers_only_the_original_visible_fence(cycle_selection, service, tmp_path, fault):
    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario=fault)
    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    prefix = runtime / 'ergora/training-submissions'
    attempt = (prefix / 'alpha.attempt.json').read_bytes()
    folder = wait_budget_stopped(runtime, seconds=20)
    if fault == 'monitor-blocked':
        assert_budget_process_stopped(json.loads(service[1].with_suffix('.monitor-blocked').read_bytes()))
    final_path = folder / 'final.json'
    if final_path.exists():
        assert json.loads(final_path.read_bytes())['status'] == ('fenced' if fault == 'monitor-blocked' else 'unknown')
    fence = runtime / 'training/fences/alpha.json'
    fence_bytes = fence.read_bytes()
    originals = {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    observed = training.submission(state, 'demo', 'alpha')
    assert observed['budget']['local_fence']['sha256'] == hashlib.sha256(fence_bytes).hexdigest()
    assert observed['budget']['executor_stop_confirmed'] is None
    assert training.resume_start(state, 'demo', 'alpha', 1, submitted['intent_sha256'])['status'] == 'submitted'
    assert fence.read_bytes() == fence_bytes and all(p.read_bytes() == raw for p, raw in originals.items())
    assert (prefix / 'alpha.attempt.json').read_bytes() == attempt
    assert json.loads(service[1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_registry_lock_can_exhaust_cleanup_without_claiming_a_fence(cycle_selection, service, tmp_path):
    import ergora.experiments.consent as training_cycles
    from ergora.storage.state import file_lock

    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    with file_lock(runtime / 'training/registry.lock'):
        folder = wait_budget_stopped(runtime, seconds=20)
        assert not (folder / 'final.json').exists()
    assert not (runtime / 'training/fences/alpha.json').exists()
    observed = training.submission(state, 'demo', 'alpha')['budget']
    assert observed['owner_status'] == 'unknown' and observed['executor_stop_confirmed'] is None
    assert training.resume_start(state, 'demo', 'alpha', 1, submitted['intent_sha256'])['status'] == 'submitted'
    assert json.loads(service[1].read_bytes())['starts'] == 1


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_cycle_lost_ack_and_missing_authorization_only_reconcile_the_original_start(cycle_selection, service, tmp_path):
    import signal

    import ergora.experiments.consent as training_cycles

    state, definition, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=30, cleanup=5)
    select, record = service
    select('lost-ack')
    with pytest.raises(ValueError, match='UNAVAILABLE'):
        training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    original = training.submission(state, 'demo', 'alpha')
    prefix = runtime / 'ergora/training-submissions'
    attempt = (prefix / 'alpha.attempt.json').read_bytes()
    authorization = state.root / 'training-cycles/demo/budget/authorization.json'
    raw = authorization.read_bytes()
    authorization.unlink()
    try:
        assert training.submission(state, 'demo', 'alpha')['budget']['authorization_status'] == 'unknown'
        select('not-found')
        observed = training.resume_start(state, 'demo', 'alpha', 1, original['intent_sha256'])
        # The independent cleanup may have reconciled the accepted original run
        # already. Both observations retain the one original start slot.
        assert observed['intent_sha256'] == original['intent_sha256']
        assert observed['status'] == 'submitted' or observed['reconciliation'] == 'not_found'
        assert native_budget_create(definition, 'alpha', managed=True).returncode != 0
    finally:
        authorization.write_bytes(raw)
        select('accepted')
        from contextlib import suppress
        with suppress(ProcessLookupError):
            os.kill(json.loads((prefix / 'alpha.budget/owner.json').read_bytes())['pid'], signal.SIGTERM)
        wait_budget_final(runtime)
    observed = training.resume_start(state, 'demo', 'alpha', 1, original['intent_sha256'])
    assert observed['status'] == 'submitted' and observed['intent_sha256'] == original['intent_sha256']
    assert (prefix / 'alpha.attempt.json').read_bytes() == attempt
    assert json.loads(record.read_bytes())['starts'] == 1
    cycle = authorization.parent
    originals = {path: path.read_bytes() for path in cycle.rglob('*') if path.is_file()}
    originals.update({prefix / ('alpha.' + name + '.json'): (prefix / ('alpha.' + name + '.json')).read_bytes()
                      for name in ('intent', 'attempt', 'result')})
    again = training_cycles.authorize(state, 'demo', 'budget', tmp_path / 'finite-input',
        authorized['input_sha256'], 1, confirm=True)
    assert again['authorization'] == authorized['authorization']
    assert training.submission(state, 'demo', 'alpha')['intent_sha256'] == original['intent_sha256']
    assert all(path.read_bytes() == raw for path, raw in originals.items())


@pytest.mark.skipif(sys.platform != 'linux', reason='Training phase supervision requires Linux/WSL2')
def test_execute_phase_keeps_stop_proof_within_cleanup_without_granting_more_work(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ergora.experiments.budget import _BudgetPhase

    # Exercise the real parent pipe/TERM lifecycle. The reporter substitutes only
    # the child's native work; this is not a native execution or durability test.
    started = time.monotonic()
    budget = SimpleNamespace(folder=tmp_path, cancelled=False,
        identity={'schema_version': 1, 'intent_sha256': 'a' * 64, 'authorization_sha256': 'b' * 64},
        operation=SimpleNamespace(payload={}, sha=lambda value: hashlib.sha256(json.dumps(value).encode()).hexdigest()),
        remaining=lambda context, cleanup=False: (5 if cleanup else .4) - (time.monotonic() - started))
    real_launch = subprocess.Popen
    reporter = '''import json,signal,sys,time
cancelled=False
def stop(*_):
 global cancelled
 cancelled=True
signal.signal(signal.SIGTERM,stop)
payload=json.load(sys.stdin)
phase=payload['phase']
time.sleep(.65)
process={'status':'cancelled','returncode':-15,'output':sys.argv[1]}
print(json.dumps({**phase,'event':'stopped','process':process}),flush=True)
print(json.dumps({**phase,'event':'result','result':{'status':'executed','execution':{'executor_stop_confirmed':cancelled}}}),flush=True)
'''
    phase = _BudgetPhase(budget, 'execute', {})
    monkeypatch.setattr(subprocess, 'Popen', lambda argv, **kwargs: real_launch(
        [sys.executable, '-c', reporter, str(phase.output / 'helper')], **kwargs))
    result = phase.run()
    assert budget.remaining({}) < 0 < budget.remaining({}, cleanup=True)
    assert result['execution']['executor_stop_confirmed'] is True
    assert _BudgetPhase(budget, 'execute', {}).start() is False
    assert _BudgetPhase(budget, 'admission', {}).start() is False


@pytest.mark.parametrize('trigger', ['cancel', 'monitor-failure'])
def test_managed_stop_delivers_peer_stops_before_launching_fence(trigger):
    from types import SimpleNamespace

    from ergora.experiments.execution import Execution

    events = []
    checks = 0
    def remaining(context):
        nonlocal checks
        checks += 1
        if checks > 8:
            events.append(('deadline', 'exhausted'))
            return -1
        return 10
    budget = SimpleNamespace(cancelled=False, remaining=remaining, record_phase=lambda *args: None)

    class Phase:
        def __init__(self, owner, mode, context, **kwargs):
            self.mode, self.stopping = mode, False

        def start(self):
            events.append(('start', self.mode))
            if self.mode == 'execute' and trigger == 'cancel':
                budget.cancelled = True
            return True

        def request_stop(self):
            self.stopping = True

        def poll(self):
            if self.stopping:
                events.append(('stop-delivered', self.mode))
            if self.mode == 'monitor' and trigger == 'monitor-failure' and ('start', 'execute') in events:
                return False
            return self.mode in ('monitor', 'execute') and not self.stopping

        def finish(self):
            return {'status': 'admitted', 'launch': {'execution_phase_id': 'c' * 32}} if self.mode == 'admission' else {'status': 'unknown'}

    Execution(None, budget).drive({}, Phase)
    assert events.index(('stop-delivered', 'execute')) < events.index(('start', 'fence'))
    assert ('deadline', 'exhausted') not in events


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_budget_phase_supervisors_keep_their_peer_and_reap_a_new_session_descendant(cycle_selection, service, tmp_path):
    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario='phase-isolation')
    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=8)
    training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    wait_budget_stopped(runtime, seconds=35)
    observed = json.loads(service[1].with_suffix('.isolation').read_bytes())
    assert observed == {'owner_subreaper': 0, 'peer_survived_monitor': True}
    assert service[1].with_suffix('.peer-blocked-sync').is_file()
    assert_budget_process_stopped(json.loads(service[1].with_suffix('.descendant').read_bytes()))
    for identity in json.loads(service[1].with_suffix('.peer').read_bytes()).values():
        assert_budget_process_stopped(identity)


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_budget_phase_reap_survives_total_deadline_and_catchable_owner_cancel(cycle_selection, service, tmp_path):
    import signal

    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario='phase-reap-overrun')
    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=8)
    training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    marker = service[1].with_suffix('.reap-started')
    until = time.monotonic() + 25
    while not marker.exists() and time.monotonic() < until:
        time.sleep(.05)
    supervisor = json.loads(marker.read_bytes())
    folder = runtime / 'ergora/training-submissions/alpha.budget'
    owner = json.loads((folder / 'owner.json').read_bytes())
    os.kill(owner['pid'], signal.SIGTERM)
    wait_budget_stopped(runtime, seconds=15)
    assert json.loads(service[1].with_suffix('.reap-finished').read_bytes())['remaining_seconds'] <= -.5
    assert_budget_process_stopped(supervisor)
    assert_budget_process_stopped(json.loads(service[1].with_suffix('.descendant').read_bytes()))
    observed = json.loads(next((folder / 'launches').glob('*/stdout.json')).read_bytes())
    monitor = next(item for item in observed['phases'] if item['mode'] == 'monitor')
    assert monitor['stopped'] is True and monitor['supervisor_returncode'] in (0, -signal.SIGKILL)
    assert monitor['status'] == 'unknown' and observed['overrun_seconds'] >= .5
    assert observed['publication']['status'] == 'unknown' and observed['executor_stop_confirmed'] is None
    assert not (folder / 'final.json').exists()
    fence = json.loads((runtime / 'training/fences/alpha.json').read_bytes())
    assert fence == {'binding': json.loads((runtime / 'training/specs/alpha.json').read_bytes())['binding']}
    assert {item['mode'] for item in observed['phases']} == {'monitor', 'admission', 'fence', 'cleanup'}


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('fault', ['phase-slow-reader', 'phase-held-reader'])
def test_budget_phase_large_input_is_complete_and_a_held_reader_does_not_block_the_deadline(cycle_selection, service, tmp_path, fault):
    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario=fault)
    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=8)
    training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    wait_budget_stopped(runtime, seconds=30)
    assert_budget_process_stopped(json.loads(service[1].with_suffix('.reader-delayed').read_bytes()))
    marker = service[1].with_suffix('.complete-input')
    if fault == 'phase-slow-reader':
        probe = ('训练场景' * 65_536).encode('utf-8')
        assert json.loads(marker.read_bytes()) == {'bytes': len(probe), 'sha256': hashlib.sha256(probe).hexdigest()}
    else:
        assert not marker.exists()
    observed = training.submission(state, 'demo', 'alpha')['budget']
    assert observed['local_fence'] and observed['executor_stop_confirmed'] is None


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
@pytest.mark.parametrize('fault', ['phase-result-blocked', 'phase-supervisor-killed', 'phase-stopped-incomplete'])
def test_budget_phase_interruption_preserves_the_original_fence_without_claiming_executor_stop(cycle_selection, service, tmp_path, fault):
    import ergora.experiments.consent as training_cycles

    service[0]('accepted', budget_scenario=fault)
    state, _, runtime, authorized = authorize_budget(cycle_selection, tmp_path, wall=24, cleanup=8)
    submitted = training_cycles.start(state, 'demo', 'budget', 'alpha', authorized['authorization_sha256'], 1)
    wait_budget_stopped(runtime, seconds=30)
    marker = {'phase-result-blocked': '.result-blocked', 'phase-supervisor-killed': '.killed-supervisor',
              'phase-stopped-incomplete': '.incomplete-stopped'}[fault]
    identities = json.loads(service[1].with_suffix(marker).read_bytes())
    if fault != 'phase-supervisor-killed':
        identities = {'supervisor': identities}
    for identity in identities.values():
        assert_budget_process_stopped(identity)
    prefix = runtime / 'ergora/training-submissions'
    original = {p: p.read_bytes() for p in prefix.rglob('*') if p.is_file()}
    fence = (runtime / 'training/fences/alpha.json').read_bytes()
    observed = training.resume_start(state, 'demo', 'alpha', 1, submitted['intent_sha256'])
    assert observed['budget']['local_fence']['sha256'] == hashlib.sha256(fence).hexdigest()
    assert observed['budget']['executor_stop_confirmed'] is None
    assert all(p.read_bytes() == raw for p, raw in original.items())
    if fault == 'phase-supervisor-killed':
        import signal
        monitor = next(item for item in observed['budget']['final']['phases'] if item['mode'] == 'monitor')
        assert monitor['status'] == 'unknown' and monitor['stopped'] is False
        assert monitor['supervisor_returncode'] == -signal.SIGKILL
    if fault == 'phase-stopped-incomplete':
        # Cleanup can exhaust the allowance before final is durably published.
        diagnostic = json.loads(next((prefix / 'alpha.budget/launches').glob('*/stdout.json')).read_bytes())
        monitor = next(item for item in diagnostic['phases'] if item['mode'] == 'monitor')
        assert monitor['status'] == 'unknown' and monitor['stopped'] is False


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
def test_cycle_freezes_full_admissions_and_reads_offline_without_touching_sources(cycle_selection, tmp_path, monkeypatch, capsys):
    import ergora.experiments.consent as training_cycles

    state, definition, runtime, _, _, request = cycle_selection
    before = {p: p.read_bytes() for root in (runtime, Path(definition['execution']['config_directory']))
              for p in root.rglob('*') if p.is_file()}
    with state.connect() as db:
        database = list(db.iterdump())
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, 'find_spec', lambda name: None if name == 'temporalio' else original(name))
    source, destination = tmp_path / 'selection.json', tmp_path / 'cycle'
    source.write_text(json.dumps(request), encoding='utf-8')
    created = training_cycles.create(state, 'demo', request, destination)
    observed = training_cycles.read(destination, sha256=created['sha256'])
    plan = observed['plan']
    assert plan['project'] == state.project('demo') and plan['definition'] == request
    assert plan['admissions'] == [training.check_start(state, 'demo', item['experiment_id'], item['manifest_sha256'])
                                  for item in request['candidates']]
    assert not observed['coverage']['budget_started'] and not observed['coverage']['execution_authorized']
    assert observed['coverage']['runtime_status'] == 'not_queried'
    assert all(p.read_bytes() == raw for p, raw in before.items())
    with state.connect() as db:
        assert list(db.iterdump()) == database

    def no_admission(*args, **kwargs):
        raise AssertionError('Offline cycle reads must not access the current project or native owner')

    monkeypatch.setattr(training, '_project', no_admission)
    assert training_cycles.read(destination, sha256=created['sha256']) == observed


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
def test_cycle_read_binds_full_sha_and_preserves_existing_publication(cycle_selection, tmp_path):
    import ergora.experiments.consent as training_cycles

    state, _, _, _, _, request = cycle_selection
    destination = tmp_path / 'cycle'
    training_cycles.create(state, 'demo', request, destination)
    path = destination / 'cycle.json'
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        training_cycles.create(state, 'demo', request, destination)
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match='expected complete SHA256'):
        training_cycles.read(destination, sha256='0' * 64)
    saved = json.loads(original)
    saved['definition']['candidates'] = saved['definition']['candidates'][:1]
    saved['admissions'] = saved['admissions'][:1]
    marker, scope, policy, _ = native_registration.registration_paths(saved['project']['id'])
    variants = [
        lambda plan: plan['admissions'][0].update(execution_authorized=True),
        lambda plan: plan['project']['registration'].update(files={marker: plan['project']['registration']['files'][marker]}),
        lambda plan: plan['project']['registration']['files'][scope].update(protected_paths=[]),
        lambda plan: plan['admissions'][0]['observation'].update(baseline={}),
        lambda plan: plan['admissions'][0]['observation']['experiment']['manifest'].update(baseline_id='different-baseline'),
        lambda plan: plan['admissions'][0]['observation']['experiment']['spec'].update(max_run_seconds=60),
        lambda plan: plan['admissions'][0]['observation']['experiment']['current_runner'].update(runner_template_id='other'),
        lambda plan: plan['admissions'][0]['observation']['experiment'].update(files={'unrelated': 'z'}),
        lambda plan: plan['admissions'][0]['observation']['experiment']['files'].update({'state/training/manifests/alpha.json': '0' * 64}),
    ]
    for mutation in variants:
        plan = deepcopy(saved)
        mutation(plan)
        raw = json.dumps(plan).encode('utf-8')
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            training_cycles.read(destination, sha256=hashlib.sha256(raw).hexdigest())
    # Legacy imports preserve an equivalent execution-policy list order.
    saved['project']['registration']['files'][policy]['allowed_task_types'].reverse()
    path.write_text(json.dumps(saved), encoding='utf-8')
    assert training_cycles.read(destination)['plan'] == saved


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
@pytest.mark.parametrize('field', ['dataset_manifest_sha256', 'performance_policy'])
def test_cycle_refuses_different_semantics_or_measurement_policy(cycle_selection, tmp_path, field):
    import ergora.experiments.consent as training_cycles

    state, _, runtime, prefix, write, request = cycle_selection
    manifest = json.loads((runtime / 'training/manifests/beta.json').read_bytes())
    if field == 'performance_policy':
        manifest[field]['thresholds']['min_saved_seconds_at_normalization'] *= 2
    else:
        manifest[field] = 'e' * 64
    digest = write(runtime / 'training/manifests/beta.json', manifest)
    write(prefix / 'experiments/beta/manifest.json', manifest)
    spec = json.loads((runtime / 'training/specs/beta.json').read_bytes())
    spec['binding']['manifest_sha'] = digest
    write(runtime / 'training/specs/beta.json', spec)
    request['candidates'][1]['manifest_sha256'] = digest
    assert training.check_start(state, 'demo', 'beta', digest)['ready_for_new_start']
    destination = tmp_path / 'different-contract'
    with pytest.raises(ValueError, match='initial baseline, workload, semantic and measurement contract'):
        training_cycles.create(state, 'demo', request, destination)
    assert not destination.exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
def test_cycle_rejects_cross_candidate_project_drift(cycle_selection, tmp_path, monkeypatch):
    import ergora.experiments.consent as training_cycles

    state, _, _, _, _, request = cycle_selection
    original = training.check_start

    def drift(*args):
        result = original(*args)
        with state.connect() as db:
            project = json.loads(db.execute("SELECT document FROM projects WHERE id='demo'").fetchone()[0])
            project['revision'] += 1
            db.execute("UPDATE projects SET document=? WHERE id='demo'", (json.dumps(project),))
        return result

    monkeypatch.setattr(training, 'check_start', drift)
    destination = tmp_path / 'drift'
    with pytest.raises(ValueError, match='Project changed while capturing'):
        training_cycles.create(state, 'demo', request, destination)
    assert not destination.exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Native start preflight requires Linux/WSL2 Git paths')
def test_cycle_rejects_complete_aggregate_capacity_before_publication(cycle_selection, tmp_path):
    import ergora.experiments.consent as training_cycles

    state, _, runtime, prefix, write, request = cycle_selection
    manifest = json.loads((runtime / 'training/manifests/alpha.json').read_bytes())
    spec = json.loads((runtime / 'training/specs/alpha.json').read_bytes())
    manifest['notes'] = 'x' * 900_000
    request['candidates'] = []
    for number in range(12):
        ident = 'capacity-' + str(number)
        manifest['experiment_id'] = ident
        digest = write(runtime / ('training/manifests/' + ident + '.json'), manifest)
        write(prefix / ('experiments/' + ident + '/manifest.json'), manifest)
        spec['binding'].update(experiment_id=ident, manifest_sha=digest)
        spec['manifest_uri'] = (runtime / ('training/manifests/' + ident + '.json')).as_uri()
        write(runtime / ('training/specs/' + ident + '.json'), spec)
        request['candidates'].append({'experiment_id': ident, 'manifest_sha256': digest,
                                      'change': 'Complete large native candidate', 'next_bottleneck': 'Not measured'})
    destination = tmp_path / 'oversized'
    with pytest.raises(ValueError, match='exceeds 10 MB'):
        training_cycles.create(state, 'demo', request, destination)
    assert not destination.exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Training authorization requires Linux/WSL2 clocks')
@pytest.mark.parametrize('boundary', ['first-check', 'second-check', 'input-fsync', 'ready-fsync', 'ready-directory-fsync'])
def test_cycle_admission_and_publication_consume_the_original_deadline(cycle_selection, tmp_path, monkeypatch, boundary):
    import ergora.experiments.consent as training_cycles

    state, _, _, _, _, request = cycle_selection
    request['budget'].update(wall_seconds=4, cleanup_seconds=1)
    source = tmp_path / 'input'
    selected = training_cycles.create(state, 'demo', request, source)
    saved = state.root / 'training-cycles/demo/short'
    original_check, original_fsync = training.check_start, os.fsync
    calls, delayed = [], []

    def check(*args):
        # The complete source and clock must already exist before even the first live admission.
        assert (saved / 'authorization.json').is_file() and (saved / 'cycle.json').is_file()
        calls.append(args[2])
        result = original_check(*args)
        if boundary == ('first-check' if len(calls) == 1 else 'second-check'):
            time.sleep(max(0, training_cycles.status(state, 'demo', 'short')['work_remaining_seconds']) + .05)
        return result

    def fsync(descriptor):
        path = Path('/proc/self/fd/' + str(descriptor)).resolve()
        input_present = (saved / 'cycle.json').exists()
        targeted = ((boundary == 'input-fsync' and path.parent == saved and path.name.startswith('.pending-')
                     and (saved / 'authorization.json').exists() and not input_present)
                    or (boundary == 'ready-fsync' and path.parent == saved and path.name.startswith('.pending-') and input_present)
                    or (boundary == 'ready-directory-fsync' and path == saved and (saved / 'ready.json').exists()))
        if targeted and not delayed:
            delayed.append(str(path))
            if boundary == 'ready-directory-fsync':
                concurrent = training_cycles.status(state, 'demo', 'short')
                assert concurrent['status'] == 'pending' and concurrent['ready'] is None
            time.sleep(request['budget']['wall_seconds'] - request['budget']['cleanup_seconds'] + .05)
        return original_fsync(descriptor)

    monkeypatch.setattr(training, 'check_start', check)
    monkeypatch.setattr(os, 'fsync', fsync)
    result = training_cycles.authorize(state, 'demo', 'short', source, selected['sha256'], 1, confirm=True)
    assert result['status'] == 'exhausted' and result['work_remaining_seconds'] <= 0
    assert not result['coverage']['execution_authorized']
    assert calls == ([] if boundary == 'input-fsync' else ['alpha'] if boundary == 'first-check' else ['alpha', 'beta'])
    assert len(delayed) == int(boundary.endswith('fsync'))
    original = {p: p.read_bytes() for p in saved.iterdir()}
    again = training_cycles.authorize(state, 'demo', 'short', source, selected['sha256'], 1, confirm=True)
    assert again['authorization'] == result['authorization'] and again['status'] == 'exhausted'
    assert {p: p.read_bytes() for p in saved.iterdir()} == original


@pytest.mark.skipif(sys.platform != 'linux', reason='Training authorization requires Linux/WSL2 clocks')
def test_cycle_interrupted_initial_publication_retains_the_original_id_and_clock(cycle_selection, tmp_path, monkeypatch):
    import ergora.experiments.consent as training_cycles
    from ergora.runtime import budget_clock

    state, _, _, _, _, request = cycle_selection
    source = tmp_path / 'input'
    selected = training_cycles.create(state, 'demo', request, source)
    saved = state.root / 'training-cycles/demo/interrupted'
    record, start = training_cycles._record, budget_clock.authorize
    clocks, originals = [], []

    def clock(*args):
        value = start(*args)
        clocks.append(value)
        return value

    def interrupt(path, value):
        record(path, value)
        if path.name == 'authorization.json':
            originals.append(path.read_bytes())
            raise OSError('Lost durable authorization acknowledgement')

    monkeypatch.setattr(budget_clock, 'authorize', clock)
    monkeypatch.setattr(training_cycles, '_record', interrupt)
    with pytest.raises(OSError, match='Lost durable authorization acknowledgement'):
        training_cycles.authorize(state, 'demo', 'interrupted', source, selected['sha256'], 1, confirm=True)
    assert saved.is_dir() and (saved / 'authorization.json').read_bytes() == originals[0]
    monkeypatch.setattr(training_cycles, '_record', record)
    # An incomplete original cannot be silently replaced, even when its external source is still available.
    with pytest.raises(FileNotFoundError):
        training_cycles.authorize(state, 'demo', 'interrupted', source, selected['sha256'], 1, confirm=True)
    assert len(clocks) == 1 and (saved / 'authorization.json').read_bytes() == originals[0]


@pytest.mark.skipif(sys.platform != 'linux', reason='Training authorization requires Linux/WSL2 clocks')
def test_cycle_ready_directory_failure_is_unknown_until_original_publication_is_durable(cycle_selection, tmp_path, monkeypatch):
    import ergora.experiments.consent as training_cycles

    state, _, _, _, _, request = cycle_selection
    source = tmp_path / 'input'
    selected = training_cycles.create(state, 'demo', request, source)
    saved = state.root / 'training-cycles/demo/ready-interrupted'
    fsync = os.fsync

    def failing(descriptor):
        if Path('/proc/self/fd/' + str(descriptor)).resolve() == saved and (saved / 'ready.json').exists():
            raise OSError('Original directory flush failed')
        return fsync(descriptor)

    monkeypatch.setattr(os, 'fsync', failing)
    with pytest.raises(OSError, match='Original directory flush failed'):
        training_cycles.authorize(state, 'demo', 'ready-interrupted', source, selected['sha256'], 1, confirm=True)
    originals = {p: p.read_bytes() for p in saved.iterdir()}
    unknown = training_cycles.status(state, 'demo', 'ready-interrupted')
    assert unknown['status'] == 'unknown' and 'durability' in unknown['reason']
    assert unknown['ready'] is None and not unknown['coverage']['execution_authorized']
    again = training_cycles.authorize(state, 'demo', 'ready-interrupted', source, selected['sha256'], 1, confirm=True)
    assert again['status'] == 'unknown' and again['authorization'] == unknown['authorization']
    monkeypatch.setattr(os, 'fsync', fsync)
    recovered = training_cycles.status(state, 'demo', 'ready-interrupted')
    assert recovered['status'] == 'ready' and recovered['authorization'] == unknown['authorization']
    assert {p: p.read_bytes() for p in saved.iterdir()} == originals
    operation = recovered['authorization']['registration']['operation_id']
    journal = state.root / 'registrations/demo' / (operation + '.json')
    journal_raw = journal.read_bytes()

    def lost_source(descriptor):
        result = fsync(descriptor)
        if Path('/proc/self/fd/' + str(descriptor)).resolve() == saved:
            journal.unlink()
        return result

    monkeypatch.setattr(os, 'fsync', lost_source)
    with pytest.raises(FileNotFoundError):
        training_cycles.status(state, 'demo', 'ready-interrupted')
    journal.write_bytes(journal_raw)
    assert {p: p.read_bytes() for p in saved.iterdir()} == originals


@pytest.mark.skipif(sys.platform != 'linux', reason='Training authorization requires Linux/WSL2 clocks')
def test_cycle_partial_checks_recover_concurrently_without_reauthorizing(cycle_selection, tmp_path, monkeypatch):
    import ergora.experiments.consent as training_cycles
    from ergora.storage.state import State

    state, _, _, _, _, request = cycle_selection
    source = tmp_path / 'input'
    selected = training_cycles.create(state, 'demo', request, source)
    original_check = training.check_start
    calls = []

    def interrupted(*args):
        calls.append(args[2])
        if len(calls) == 2:
            raise OSError('Interrupted admission')
        return original_check(*args)

    monkeypatch.setattr(training, 'check_start', interrupted)
    with pytest.raises(OSError, match='Interrupted admission'):
        training_cycles.authorize(state, 'demo', 'pending', source, selected['sha256'], 1, confirm=True)
    pending = training_cycles.status(state, 'demo', 'pending')
    assert pending['status'] == 'pending' and pending['ready'] is None
    saved = state.root / 'training-cycles/demo/pending'
    original = {p: p.read_bytes() for p in saved.iterdir()}
    shutil.rmtree(source)
    calls.clear()

    def recovered(*args):
        calls.append(args[2])
        return original_check(*args)

    monkeypatch.setattr(training, 'check_start', recovered)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(training_cycles.authorize, State(state.root), 'demo', 'pending', source, selected['sha256'], 1, confirm=True)
        second = pool.submit(training_cycles.authorize, State(state.root), 'demo', 'pending', source, selected['sha256'], 1, confirm=True)
        results = [first.result(timeout=30), second.result(timeout=30)]
    assert calls == ['alpha', 'beta']
    assert all(result['status'] == 'ready' and result['authorization'] == pending['authorization'] for result in results)
    assert all(p.read_bytes() == raw for p, raw in original.items())
    with pytest.raises(ValueError, match='different complete input'):
        training_cycles.authorize(state, 'demo', 'pending', source, '0' * 64, 1, confirm=True)


@pytest.mark.skipif(sys.platform != 'linux', reason='Training authorization requires Linux/WSL2 clocks')
def test_cycle_authorization_reads_its_source_and_rejects_conflicting_records(cycle_selection, tmp_path, monkeypatch):
    import ergora.experiments.consent as training_cycles
    from ergora.runtime import budget_clock

    state, _, _, _, _, request = cycle_selection
    source = tmp_path / 'input'
    selected = training_cycles.create(state, 'demo', request, source)
    result = training_cycles.authorize(state, 'demo', 'bound', source, selected['sha256'], 1, confirm=True)
    saved = state.root / 'training-cycles/demo/bound'
    registration = result['authorization']['registration']
    published = state.root / 'registrations/demo' / (registration['operation_id'] + '.result.json')
    files = {p: p.read_bytes() for p in (saved / 'authorization.json', saved / 'ready.json', saved / 'cycle.json', published)}
    mutations = [
        (saved / 'authorization.json', lambda value: value['clock'].update(boottime_ns=value['clock']['boottime_ns'] + 1)),
        (saved / 'ready.json', lambda value: value.update(admissions_sha256='0' * 64)),
        (saved / 'cycle.json', lambda value: value['definition']['budget'].update(wall_seconds=request['budget']['wall_seconds'] + 1)),
        (published, lambda value: value.update(intent_sha256='0' * 64)),
    ]
    for path, mutate in mutations:
        value = json.loads(files[path])
        mutate(value)
        path.write_text(json.dumps(value), encoding='utf-8')
        with pytest.raises(ValueError):
            training_cycles.status(state, 'demo', 'bound')
        path.write_bytes(files[path])
    path = saved / 'ready.json'
    for raw in (b'{"checked_at":NaN}', b'{"schema_version":1,"schema_version":1}', b' ' * (training_cycles.MAX_RECORD_BYTES + 1)):
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            training_cycles.status(state, 'demo', 'bound')
    path.unlink()
    linked = tmp_path / 'linked-ready.json'
    linked.write_bytes(files[path])
    path.symlink_to(linked)
    with pytest.raises(ValueError, match='symlinks'):
        training_cycles.status(state, 'demo', 'bound')
    path.unlink()
    os.mkfifo(path)
    with pytest.raises(ValueError, match='ordinary files'):
        training_cycles.status(state, 'demo', 'bound')
    path.unlink()
    path.write_bytes(files[path])
    assert training_cycles.status(state, 'demo', 'bound')['authorization'] == result['authorization']
    clock = budget_clock._clock
    _, ticks = clock()
    monkeypatch.setattr(budget_clock, '_clock', lambda: ('00000000-0000-0000-0000-000000000000', ticks))
    unknown = training_cycles.status(state, 'demo', 'bound')
    assert unknown['status'] == 'unknown' and 'across boot or host' in unknown['reason']
    assert unknown['authorization'] == result['authorization']
    monkeypatch.setattr(budget_clock, '_clock', lambda: (result['authorization']['clock']['boot_id'], 0))
    assert training_cycles.status(state, 'demo', 'bound')['status'] == 'unknown'
    assert all(p.read_bytes() == raw for p, raw in files.items())


def test_submission_read_racing_with_conflict_publication_keeps_valid_checkpoints(tmp_path):
    from ergora.experiments.submission import _Submission

    operation = _Submission.__new__(_Submission)
    operation.project = {'id': 'demo', 'revision': 1}
    operation.project_revision = operation.project['revision']
    operation.recovery_context = {}
    operation.execution = {'state_directory': str(tmp_path)}
    operation.ident = 'alpha'
    operation.identity = {'workflow_id': 'perf-experiment/alpha'}
    operation.sha = lambda value: hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    binding = {'experiment_id': operation.ident, 'manifest_sha': 'a' * 64}
    intent = {'workflow_id': operation.identity['workflow_id'], 'project_revision': 1, 'operation_id': 'a' * 32,
              'observation': {'experiment': {'experiment_id': operation.ident, 'binding': binding,
                                             'spec': {'binding': binding},
                                             'max_run_seconds': 120, 'current_runner': {}}}}
    saved = {}

    def read(suffix):
        observed = saved.get(suffix)
        if suffix == '.attempt.json':
            # Writer publishes after this read; completion must already have
            # been read, so the reader may lag but cannot invent corruption.
            saved['.attempt.json'] = operation.attempt(intent)
            saved['.rejection.json'] = operation.rejection(intent, 'start_conflict', 'original-run')
        return observed

    operation.optional = read
    assert operation.status(intent)['status'] == 'prepared'
    rejected = operation.status(intent)
    assert rejected['status'] == 'rejected' and rejected['conflicting_run_id'] == 'original-run'

    operation.path = lambda suffix: tmp_path / suffix
    saved.clear()

    def read_intent(suffix):
        observed = saved.get(suffix)
        if suffix == '.intent.json':
            saved[suffix] = intent
            operation.path('.attempt.json').touch()
        return observed

    operation.optional = read_intent
    assert operation.load() == intent


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_original_client_policies_and_repeated_requests_send_once(prepared, service):
    state, _, runtime, _, _, digest = prepared
    _, record = service
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    revision = state.project('demo')['revision']
    result = training.start(state, 'demo', 'alpha', revision, digest)
    assert result['status'] == 'submitted' and result['run_id']
    assert training.start(state, 'demo', 'alpha', revision, digest) == result
    assert training.resume_start(state, 'demo', 'alpha', revision, result['intent_sha256']) == result
    assert training.submission(state, 'demo', 'alpha') == result
    checked = training.check_start(state, 'demo', 'alpha', digest)
    assert not checked['ready_for_new_start'] and checked['submission'] == result and checked['observation'] is None
    saved = json.loads(record.read_text())
    assert saved['starts'] == 1 and [c[0] for c in saved['calls']] == ['describe', 'start']
    assert all(p.read_bytes() == value for p, value in before.items())
    assert not (runtime / 'training/jobs/alpha').exists()


@pytest.mark.skipif(sys.platform != 'linux', reason='Native training start and recovery require Linux/WSL2')
def test_valid_large_manifest_can_publish_and_reread_its_aggregate_intent(prepared, service):
    state, _, runtime, prefix, write, _ = prepared
    _, record = service
    path = runtime / 'training/manifests/alpha.json'
    manifest = json.loads(path.read_bytes())
    manifest['notes'] = 'x' * 1_044_000
    digest = write(path, manifest)
    write(prefix / 'experiments/alpha/manifest.json', manifest)
    spec_path = runtime / 'training/specs/alpha.json'
    spec = json.loads(spec_path.read_bytes())
    spec['binding']['manifest_sha'] = digest
    write(spec_path, spec)
    assert path.stat().st_size < 1_048_576
    result = training.start(state, 'demo', 'alpha', state.project('demo')['revision'], digest)
    assert result['status'] == 'submitted'
    intent = runtime / 'ergora/training-submissions/alpha.intent.json'
    assert intent.stat().st_size > 1_048_576
    assert training.submission(state, 'demo', 'alpha') == result
    assert json.loads(record.read_text())['starts'] == 1


@pytest.fixture
def local_gpu_configuration(configuration_project, request, tmp_path, monkeypatch):
    """Freeze a trusted driver binding while the genuine pool uses simulated inventory."""
    from fixtures.gpu_support import fake_pool

    from ergora.experiments.configuration import source_reference

    monkeypatch.setenv('ERGORA_TEST_GUARDED_TRAINING', '1')
    case = getattr(request, 'param', None)
    if case == 'work-expiry':
        # Leave the original budget in charge of the earlier work cutoff.
        configuration_project['runner']['timeout_seconds'] = 60
    entry = configuration_project['source'] / 'driver.py'
    entry.write_text(entry.read_text() + '''
_original_run = run

def run(context, request, output, *, run_guarded):
    launch_path = os.environ.get('ERGORA_TEST_GUARDED_CHILD_PATH')
    producer = [str(Path(__file__).with_name('guarded.py')), str(output)]
    if launch_path is None:
        result = run_guarded([sys.executable, *producer])
    else:
        launch_root = Path(launch_path)
        route = os.environ['ERGORA_TEST_GUARDED_CHILD_LOOKUP']
        argv0 = '/proc/self/cwd/bin/python3' if route == 'proc-argv' else 'python3'
        path = '/proc/self/cwd/bin' if route == 'proc-path' else 'bin'
        (output / 'guarded-exit').touch()
        marker('guard-admission', {'launcher': argv0, 'path': path,
                                   'cwd': str(launch_root), 'monotonic_ns': time.monotonic_ns()})
        env = {'PATH': path}
        if route == 'strict-resume':
            env['TRAINING_RESTORE_ROLE'] = os.environ['ERGORA_TEST_RESTORE_ROLE']
            env['TRAINING_CHECKPOINT_SHA256'] = os.environ['ERGORA_TEST_CHECKPOINT_SHA256']
            env['CUDA_VISIBLE_DEVICES'] = ''
        result = run_guarded([argv0, *producer], cwd=launch_root, env=env)
    if result['process_result']['status'] != 'succeeded':
        raise ValueError('Original guarded fixture command did not succeed')
    try:
        run_guarded([sys.executable, '-c', 'raise RuntimeError("duplicate start")'])
    except ValueError as error:
        if 'one guarded invocation' not in str(error):
            raise
    else:
        raise ValueError('Original guarded fixture accepted another invocation')
    _original_run(context, request, output)
''')
    if case == 'strict-resume':
        with entry.open('a') as stream:
            stream.write('''

def check_guarded_launch(context, request, command):
    env = command['env']
    manifest = json.loads(Path(request['manifest']).read_bytes())
    marker('resume-preflight', {'argv': command['argv'], 'cwd': command['cwd'], 'env': env})
    if env.get('TRAINING_RESTORE_ROLE') != 'resume':
        raise ValueError('Wrong strict restore role')
    if env.get('TRAINING_CHECKPOINT_SHA256') != manifest['initial_checkpoint_sha256']:
        raise ValueError('Wrong strict restore checkpoint')
    if env.get('CUDA_VISIBLE_DEVICES') != ','.join(
            request['configuration_readback']['local_gpu_pool']['ordered_device_uuids']):
        raise ValueError('Wrong physical devices in the effective launcher environment')
    # The callback may normalize its own observation. Only the original
    # inspected command belongs to the guarded child.
    command['argv'][0] = 'must-not-replace-launcher'
    env['PATH'] = 'must-not-replace-path'
    original = request['configuration_readback']
    request['configuration_readback'] = deepcopy(original)
    original['local_gpu_pool']['ordered_device_uuids'].reverse()
    authorization = request['context']['authorization']
    clock = authorization['clock']
    authorization['clock'] = deepcopy(clock)
    clock['deadline_at'] = 'must-not-replace-deadline'
''')
    (entry.parent / 'guarded.py').write_text('''
import os
from pathlib import Path
import sys
import time

output = Path(sys.argv[1])
with (output / 'guarded-start').open('a') as stream:
    stream.write('one original start\\n')
while not (output / 'guarded-exit').exists():
    time.sleep(.02)
with (output / 'guarded-output').open('x') as stream:
    stream.write(os.environ['CUDA_VISIBLE_DEVICES'])
''')
    commit = configuration_project['commit'](entry.parent, 'Fixture guarded child under the original managed run')
    capability = configuration_project['runner']['configuration_readback']
    capability['source'] = source_reference(entry.parent, commit, entry.name)
    with fake_pool(tmp_path / 'resources', count=2 if case == 'strict-resume' else 1) as (pool, configuration, owner):
        stale = case == 'stale-session'
        capability['local_gpu_pool'] = {
            'configuration': configuration,
            'session_id': '0' * 32 if stale else pool.session['session_id'],
            'ordered_device_uuids': configuration['device_uuids'],
            'runtime_sha256': pool.inspect()['runtime_sha256']}
        if case in ('strict-resume', 'missing-resume-preflight'):
            capability['guarded_launch_preflight'] = 'training-guarded-launch-preflight'
        yield request.getfixturevalue('configuration_execution'), pool, configuration, owner


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
def test_managed_training_reads_original_local_gpu_lease_without_advancing_admission(
        local_gpu_configuration, tmp_path, capsys):
    from fixtures.gpu_support import _inventory, _owner, _result, _setup, _until

    from ergora.interfaces.cli import main
    from ergora.runtime import gpu_pool

    item, pool, configuration, owner = local_gpu_configuration
    device, = configuration['device_uuids']
    session = pool.session['session_id']
    directory = Path(configuration['coordination_directory']) / 'sessions' / session
    journal = directory / 'journal.json'
    inventory_path = tmp_path / 'resources/fake-inventory.json'
    attempt_identity = {}

    def report_occupancy(pids):
        rows = _inventory(configuration)
        rows[0]['compute_pids'] = pids
        pending = inventory_path.with_suffix('.pending')
        pending.write_text(json.dumps(rows))
        pending.replace(inventory_path)

    def completed_child_before_release(current):
        job = current['job']
        output = job / 'run-output'
        _until(lambda: (output / 'guarded-start').exists())
        records = job / 'managed-execution'
        binding = json.loads((records / 'gpu-lease.json').read_bytes())
        attempt_sha = hashlib.sha256((records / 'attempt.json').read_bytes()).hexdigest()
        assert binding['attempt_sha256'] == attempt_sha
        assert binding['session_id'] == session
        stopped = directory / 'proofs' / binding['lease_id'] / 'stopped.json'
        report_occupancy([os.getpid()])
        try:
            (output / 'guarded-exit').touch()
            _until(stopped.exists)
            assert json.loads(stopped.read_bytes())['process_result']['status'] == 'succeeded'
            assert (output / 'guarded-output').read_text() == device
            raw_before = journal.read_bytes()
            observed = training.execution(current['state'], 'demo', 'alpha')
            assert observed['records']['attempt']['run_id'] == current['submission']['run_id']
            assert observed['executor_stop_confirmed'] is None and observed['execution_success'] is None
            assert observed['local_gpu_lease']['status'] == 'consumed'
            assert observed['local_gpu_lease']['release_ref'] is None
            assert observed['local_gpu_lease']['attempt_sha256'] == attempt_sha
            assert training.inspect(current['state'], 'demo', 'alpha')['experiment']['recorded_result_state'] is None
            assert journal.read_bytes() == raw_before
            attempt_identity.update(binding=binding, attempt_sha=attempt_sha)
        finally:
            report_occupancy([])

    executed = run_configuration_execution(item, on_requested=completed_child_before_release)
    job = item['job']
    assert training.inspect(item['state'], 'demo', 'alpha')['experiment']['recorded_result_state'] == 'SUCCEEDED'
    assert executed['executor_stop_confirmed'] is True and executed['execution_success'] is None
    assert executed['local_gpu_lease']['status'] == 'released'
    assert (job / 'run-output/guarded-start').read_text().splitlines() == ['one original start']

    lease = attempt_identity['binding']
    original, = pool.inspect()['requests']
    request = {name: original[name] for name in ('request_id', 'origin', 'ordered_device_uuids', 'guard_ready_ref')}
    assert pool.request(request)['release_ref'] == executed['local_gpu_lease']['release_ref']
    with pytest.raises(ValueError):
        training.execute(item['state'], 'demo', 'alpha', 1, item['submission']['intent_sha256'],
                         item['submission']['run_id'], item['native_sha256'], confirm=True)
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1
    assert (job / 'run-output/guarded-start').read_text().splitlines() == ['one original start']

    foreign, _ = _setup(tmp_path / 'foreign', configuration, [device], 'pass')
    with _owner(foreign) as foreign_owner:
        foreign_receipt = _result(foreign_owner)['resource']
    assert foreign_receipt['status'] == 'released'
    assert pool.close()['mode'] == 'closed'
    owner.wait(timeout=5)
    archived = gpu_pool.observe_closed_release(configuration, session, lease['lease_id'])
    command = ['--home', str(item['state'].root), 'run', 'experiment', 'execution', 'demo', 'alpha']
    assert main(command) == 0
    offline = json.loads(capsys.readouterr().out)
    assert offline['local_gpu_lease'] == {**archived, 'read_only': True}
    assert offline['local_gpu_lease']['attempt_sha256'] == attempt_identity['attempt_sha']

    binding_path = job / 'managed-execution/gpu-lease.json'
    original_raw = binding_path.read_bytes()
    for invalid in ({**lease, 'session_id': '0' * 32},
                    {**lease, **{name: foreign_receipt[name] for name in ('request_id', 'request_sha256', 'lease_id')}}):
        binding_path.write_text(json.dumps(invalid))
        refused = training.execution(item['state'], 'demo', 'alpha')
        assert refused['executor_stop_confirmed'] is True
        assert refused['local_gpu_lease']['status'] == 'unknown'
        assert refused['local_gpu_lease']['release_ref'] is None
        assert 'identity' in refused['local_gpu_lease']['reason']
    binding_path.write_bytes(original_raw)
    assert training.execution(item['state'], 'demo', 'alpha')['local_gpu_lease'] == offline['local_gpu_lease']


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('launcher', [
    'missing', 'inaccessible-cwd', 'relative-path-control', 'proc-argv', 'proc-path',
    'missing-shebang-interpreter', 'removed-after-ready',
])
def test_registered_guard_preflight_launch_environment(local_gpu_configuration, tmp_path, monkeypatch, launcher):
    from fixtures.gpu_support import _until

    item, pool, configuration, _ = local_gpu_configuration
    launcher_root = tmp_path / 'launch:cwd'
    bin_directory = launcher_root / 'bin'
    bin_directory.mkdir(parents=True)
    executable = bin_directory / 'python3'
    launches = launcher in ('relative-path-control', 'proc-argv', 'proc-path')
    on_requested = None
    # Launch the base interpreter even when the test venv contains a copied binary.
    if launches or launcher == 'removed-after-ready':
        executable.symlink_to(Path(sys._base_executable).resolve())
    elif launcher == 'missing-shebang-interpreter':
        missing_interpreter = '/ergora-controlled-missing-python-interpreter'
        assert not Path(missing_interpreter).exists()
        executable.write_text(f'#!{missing_interpreter}\n')
        executable.chmod(0o700)
        with pytest.raises(FileNotFoundError):
            subprocess.Popen(['python3'], cwd=launcher_root, env={'PATH': 'bin'})
    if launcher == 'removed-after-ready':
        release_ack = tmp_path / 'permit-original-guard-ack'
        monkeypatch.setenv('ERGORA_TEST_DELAY_GUARD_ACK', str(release_ack))

        def remove_executable(current):
            _until(lambda: (current['job'] / 'managed-execution/gpu-lease.json').exists())
            assert pool.inspect()['requests'] == []
            executable.unlink()
            release_ack.touch()

        on_requested = remove_executable
    monkeypatch.setenv('ERGORA_TEST_GUARDED_CHILD_PATH', str(launcher_root))
    monkeypatch.setenv('ERGORA_TEST_GUARDED_CHILD_LOOKUP', launcher)
    if launcher == 'inaccessible-cwd':
        launcher_root.chmod(0o600)
    try:
        if launcher == 'inaccessible-cwd' and os.access(launcher_root, os.X_OK):
            pytest.skip('The current identity can enter a directory without search permission')
        execution = run_configuration_execution(item, on_requested=on_requested)
    finally:
        if launcher == 'inaccessible-cwd':
            launcher_root.chmod(0o700)
    job = item['job']
    output = job / 'run-output'
    native = json.loads((job / 'result.json').read_bytes())
    managed = job / 'managed-execution'
    source_request = json.loads((job / 'configuration-request.json').read_bytes())
    proof_root = Path(configuration['coordination_directory']) / 'sessions' / pool.session['session_id'] / 'proofs'
    proofs = [json.loads(path.read_bytes()) for path in proof_root.glob('*/stopped.json')]
    lease = execution['local_gpu_lease']
    observed = {
        'launcher': launcher,
        'holder': 'configuration-cpu',
        'source_sha256': source_request['configuration_readback']['source']['inventory_sha256'],
        'runner_sha256': source_request['runner_sha256'],
        'original_run_count': json.loads(item['service'][1].read_bytes())['starts'],
        'native_request_raw_sha256': hashlib.sha256((job / 'request.json').read_bytes()).hexdigest(),
        'original_attempt_raw_sha256': hashlib.sha256((managed / 'attempt.json').read_bytes()).hexdigest(),
        'budget': dict(source_request['context']['policy']),
        'bootstrap': {name: (item['markers'] / (name + '.jsonl')).is_file()
                      for name in ('import', 'prepare', 'describe', 'guard-admission')},
        'native_started': (job / 'started.json').is_file(),
        'executable_exists_at_readback': executable.exists(),
        'guarded_child_started': (output / 'guarded-start').is_file(),
        'first_scored_work': (item['markers'] / 'first-work.jsonl').is_file(),
        'configuration_receipt': (output / 'configuration-receipt.json').is_file(),
        'native_result': native,
        'local_gpu_lease': lease,
        'lease_binding_present': (managed / 'gpu-lease.json').is_file(),
        'executor_stop_confirmed': execution['executor_stop_confirmed'],
        'pool_requests': [{name: row[name] for name in
                          ('state', 'consume_binding', 'release_ref', 'request_id', 'lease_id')}
                          for row in pool.inspect()['requests']],
        'child_output_present': (output / 'guarded-output').is_file(),
        'guard_stopped_proofs': proofs,
        'output_dirs_at_process_boundary': len(list(proof_root.glob('*/command-output'))),
        'execution_log_tail': (output / 'execution.log').read_text()[-500:],
    }
    print(json.dumps(observed, sort_keys=True), flush=True)
    assert observed['original_run_count'] == 1
    assert observed['native_started'] and all(observed['bootstrap'].values())
    assert observed['executor_stop_confirmed'] is True
    if launches:
        assert native['state'] == 'SUCCEEDED'
        assert observed['guarded_child_started'] and observed['first_scored_work']
        assert lease['status'] == 'released'
    else:
        assert native['state'] == 'FAILED'
        assert not observed['guarded_child_started'] and not observed['first_scored_work']
    if launcher in ('missing', 'inaccessible-cwd'):
        reason = ('requires an executable in the actual command environment' if launcher == 'missing'
                  else 'could not inspect the executable in the actual working directory')
        assert reason in observed['execution_log_tail']
        assert observed['pool_requests'] == [] and not proofs and not observed['lease_binding_present']
        assert not list(proof_root.glob('*/ready.json'))
        assert lease['status'] == 'unknown' and 'binding has not been observed' in lease['reason']
    elif not launches:
        assert observed['executable_exists_at_readback'] == (launcher == 'missing-shebang-interpreter')
        assert observed['output_dirs_at_process_boundary'] == 1
        request, = observed['pool_requests']
        assert request['consume_binding'] is not None and request['state'] == 'released'
        proof, = proofs
        assert proof['process_result']['status'] == 'failed' and proof['process_result']['returncode'] is None
        assert proof['lease_id'] == request['lease_id'] == lease['lease_id'] and proof['spawn_closed']
        assert lease['attempt_sha256'] == observed['original_attempt_raw_sha256']
        assert lease['status'] == 'released' and lease['release_ref'] == request['release_ref']


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize(('local_gpu_configuration', 'fault', 'reason'), [
    ('strict-resume', None, None),
    ('strict-resume', 'role', 'Wrong strict restore role'),
    ('strict-resume', 'checkpoint', 'Wrong strict restore checkpoint'),
    ('missing-resume-preflight', 'missing-callback', 'Configuration driver does not support check_guarded_launch'),
], indirect=['local_gpu_configuration'], ids=('matched', 'wrong-role', 'wrong-checkpoint', 'missing-callback'))
def test_registered_strict_resume_preflight_precedes_pool_admission(
        local_gpu_configuration, tmp_path, monkeypatch, fault, reason):
    item, pool, configuration, _ = local_gpu_configuration
    manifest = json.loads((item['runtime'] / 'training/manifests/alpha.json').read_bytes())
    checkpoint = manifest['initial_checkpoint_sha256']
    launcher = tmp_path / 'strict child'
    (launcher / 'bin').mkdir(parents=True)
    (launcher / 'bin/python3').symlink_to(Path(sys._base_executable).resolve())
    monkeypatch.setenv('ERGORA_TEST_GUARDED_CHILD_PATH', str(launcher))
    monkeypatch.setenv('ERGORA_TEST_GUARDED_CHILD_LOOKUP', 'strict-resume')
    monkeypatch.setenv('ERGORA_TEST_RESTORE_ROLE', 'donor' if fault == 'role' else 'resume')
    monkeypatch.setenv('ERGORA_TEST_CHECKPOINT_SHA256', '0' * 64 if fault == 'checkpoint' else checkpoint)

    execution = run_configuration_execution(item)
    job = item['job']
    output = job / 'run-output'
    native = json.loads((job / 'result.json').read_bytes())
    markers = item['markers'] / 'resume-preflight.jsonl'
    assert execution['executor_stop_confirmed'] is True
    assert json.loads(item['service'][1].read_bytes())['starts'] == 1
    if fault != 'missing-callback':
        checked, = markers.read_text().splitlines()
        checked = json.loads(checked)
        assert checked['cwd'] == str(launcher)
        assert checked['argv'][0] == 'python3'
        assert checked['env']['CUDA_VISIBLE_DEVICES'] == ','.join(configuration['device_uuids'])
    else:
        assert not markers.exists()
    if reason is None:
        assert native['state'] == 'SUCCEEDED'
        assert (output / 'guarded-start').read_text().splitlines() == ['one original start']
        assert (output / 'guarded-output').read_text() == ','.join(configuration['device_uuids'])
        assert execution['local_gpu_lease']['status'] == 'released'
        return
    assert native['state'] == 'FAILED'
    assert reason in (output / 'execution.log').read_text()
    assert not (output / 'guarded-start').exists()
    assert not (item['markers'] / 'first-work.jsonl').exists()
    assert not (job / 'managed-execution/gpu-lease.json').exists()
    assert pool.inspect()['requests'] == []
    proofs = Path(configuration['coordination_directory']) / 'sessions' / pool.session['session_id'] / 'proofs'
    assert not list(proofs.glob('*/ready.json'))


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('local_gpu_configuration', ['stale-session'], indirect=True)
def test_stale_managed_gpu_session_refuses_before_guard_creation(local_gpu_configuration):
    item, pool, _, _ = local_gpu_configuration
    execution = run_configuration_execution(item)
    assert execution['executor_stop_confirmed'] is True
    assert execution['local_gpu_lease']['status'] == 'unknown'
    assert execution['local_gpu_lease']['release_ref'] is None
    assert pool.inspect()['requests'] == []
    assert not (item['job'] / 'managed-execution/gpu-lease.json').exists()
    assert not (item['job'] / 'run-output/guarded-start').exists()
    assert training.inspect(item['state'], 'demo', 'alpha')['experiment']['recorded_result_state'] == 'FAILED'
    log = (item['job'] / 'run-output/execution.log').read_text()
    assert 'session' in log and 'ValueError' in log


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('changed_source', ['trusted payload', 'candidate input', 'stored request'])
def test_pending_managed_gpu_request_loses_authority_after_source_drift(local_gpu_configuration, tmp_path, changed_source):
    from fixtures.gpu_support import _owner, _result, _setup, _until

    item, pool, configuration, _ = local_gpu_configuration
    holder, _ = _setup(tmp_path / 'original-peer', configuration, configuration['device_uuids'],
        "import time\nfrom pathlib import Path\nPath('held').touch()\n"
        "while not Path('release').exists(): time.sleep(.02)\n", wall=75, reserve=5)

    def change_pending_source(current):
        _until(lambda: any(request['state'] == 'pending' for request in pool.inspect()['requests']), timeout=16)
        relative = {'trusted payload': 'configuration-driver/guarded.py',
                    'candidate input': 'candidate/src/configuration.json',
                    'stored request': 'configuration-request.json'}[changed_source]
        original = current['job'] / relative
        original.write_bytes(original.read_bytes() + b'\n')

    with _owner(holder) as peer:
        _until(lambda: (holder.parent / 'held').exists())
        try:
            execution = run_configuration_execution(item, on_requested=change_pending_source)
            assert execution['executor_stop_confirmed'] is True
            assert execution['local_gpu_lease']['status'] == 'cancelled'
            assert execution['local_gpu_lease']['release_ref'] is None
            assert not (item['job'] / 'run-output/guarded-start').exists()
            assert training.inspect(item['state'], 'demo', 'alpha')['experiment']['recorded_result_state'] == 'FAILED'
            assert peer.poll() is None
        finally:
            (holder.parent / 'release').touch()
        assert _result(peer)['resource']['status'] == 'released'


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('stop_kind,local_gpu_configuration', [
    pytest.param('original-stop', None, id='original-stop'),
    pytest.param('work-expiry', 'work-expiry', id='work-expiry'),
    pytest.param('guard-hard-loss', None, id='guard-hard-loss'),
], indirect=['local_gpu_configuration'])
def test_managed_gpu_cleanup_uses_the_original_stop_reserve(local_gpu_configuration, stop_kind, monkeypatch, tmp_path):
    import signal

    from fixtures.gpu_support import _until

    from ergora.runtime import budget_clock

    item, pool, configuration, owner = local_gpu_configuration
    wall, cleanup = 38, 10
    blocked_read = tmp_path / 'execute-supervisor-read-lease'
    monkeypatch.setenv('ERGORA_TEST_BLOCK_GPU_STOP_RECORD', str(blocked_read))

    def stop_during_original_payload(current):
        _until(lambda: (current['job'] / 'run-output/guarded-start').exists(), timeout=16)
        original = training.execution(item['state'], 'demo', 'alpha')
        assert original['local_gpu_lease']['status'] == 'consumed'
        assert original['local_gpu_lease']['release_ref'] is None
        if stop_kind in ('original-stop', 'guard-hard-loss'):
            if stop_kind == 'guard-hard-loss':
                lease_binding = current['job'] / 'managed-execution/gpu-lease.json'
                guard = json.loads(lease_binding.read_bytes())['guard_identity']
                processes.notify_identity(guard, signal.SIGKILL)
            original_owner = original['owner']
            processes.notify_identity({key: original_owner[key] for key in ('pid', 'start_ticks', 'boot_id')},
                                      signal.SIGTERM)
        else:
            native_request = json.loads((current['job'] / 'request.json').read_bytes())
            assert native_request['runner']['timeout_seconds'] >= wall - cleanup
            auth = item['state'].root / 'training-cycles/demo/budget/authorization.json'
            clock = json.loads(auth.read_bytes())['clock']
            _until(lambda: budget_clock.remaining(clock, wall, cleanup) <= 0, timeout=38)

    execution = run_configuration_execution(item, wall=wall, cleanup=cleanup, on_requested=stop_during_original_payload)
    job = item['job']
    assert execution['executor_stop_confirmed'] is True
    assert execution['execution_success'] is None
    assert not blocked_read.exists()
    if stop_kind != 'guard-hard-loss':
        assert execution['records']['stopped']['process']['status'] == 'cancelled'
    lease = execution['local_gpu_lease']
    assert lease['attempt_sha256'] == hashlib.sha256((job / 'managed-execution/attempt.json').read_bytes()).hexdigest()
    if stop_kind == 'guard-hard-loss':
        latest = _until(lambda: next((request for request in pool.inspect()['requests']
            if request['lease_id'] == lease['lease_id'] and request['state'] == 'unknown'), None))
        assert latest['release_ref'] is None
        assert training.execution(item['state'], 'demo', 'alpha')['local_gpu_lease']['status'] == 'unknown'
        return
    assert lease['status'] == 'released', lease
    path = Path(configuration['coordination_directory']) / 'sessions' / lease['session_id'] / lease['release_ref']['proof_ref']['relative_path']
    assert json.loads(path.read_bytes())['process_result']['status'] == 'cancelled'
    assert (job / 'run-output/guarded-start').read_text().splitlines() == ['one original start']
    assert not (job / 'run-output/guarded-output').exists()
    assert pool.close()['mode'] == 'closed'
    owner.wait(timeout=5)
    archived = training.execution(item['state'], 'demo', 'alpha')['local_gpu_lease']
    assert archived['status'] == 'released' and archived['mode'] == 'closed'
    assert archived['release_ref'] == lease['release_ref']


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed local GPU ownership requires Linux')
@pytest.mark.parametrize('installation', ['managed'], indirect=True)
@pytest.mark.parametrize('before_ack', ['release-ack', 'original-stop'])
def test_managed_gpu_pool_admission_waits_for_the_original_supervisor_ack(
        local_gpu_configuration, before_ack, monkeypatch, tmp_path):
    import signal

    from fixtures.gpu_support import _until

    item, pool, _, _ = local_gpu_configuration
    release_ack = tmp_path / 'permit-original-guard-ack'
    monkeypatch.setenv('ERGORA_TEST_DELAY_GUARD_ACK', str(release_ack))
    journal = pool.directory / 'journal.json'

    def wait_before_ack(current):
        job = current['job']
        _until(lambda: (job / 'managed-execution/gpu-lease.json').exists())
        time.sleep(.12)
        assert json.loads(journal.read_bytes())['requests'] == []
        assert not (job / 'run-output/guarded-start').exists()
        if before_ack == 'original-stop':
            original = item['runtime'] / 'ergora/training-submissions/alpha.budget/owner.json'
            original_owner = json.loads(original.read_bytes())
            processes.notify_identity({key: original_owner[key] for key in ('pid', 'start_ticks', 'boot_id')},
                                      signal.SIGTERM)
        else:
            release_ack.touch()
            _until(lambda: (job / 'run-output/guarded-start').exists())
            (job / 'run-output/guarded-exit').touch()

    result = run_configuration_execution(item, on_requested=wait_before_ack)
    requests = json.loads(journal.read_bytes())['requests']
    assert result['executor_stop_confirmed'] is True
    if before_ack == 'original-stop':
        assert not requests
        assert result['local_gpu_lease']['status'] == 'unknown'
        assert not (item['job'] / 'run-output/guarded-start').exists()
    else:
        original, = requests
        assert original['state'] == result['local_gpu_lease']['status'] == 'released'
        assert (item['job'] / 'run-output/guarded-start').read_text().splitlines() == ['one original start']
