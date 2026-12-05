"""Shared training-cycle submission, preparation, evidence, and SDK runtime test helpers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from contextlib import suppress
from copy import deepcopy
from datetime import UTC
from pathlib import Path

import pytest
from fixtures.registrations_support import original_registration

import ergora
import ergora.configuration.installation as native_resources
import ergora.configuration.registrations as registrations
import ergora.experiments.registered_process as training_native
import ergora.runtime.processes as processes

_FIXTURES_DIR = Path(__file__).resolve().parent

def make_stop_after(monkeypatch):
    original = processes.run
    fixture = _FIXTURES_DIR / 'training_preparation_process.py'

    def select(index=None, *, sync_failure=None, trace=None, ident='gamma'):
        def invoke(argv, *args, **kwargs):
            if (index is not None or sync_failure) and argv[-1] == 'from ergora.experiments.preparation import main;main()':
                argv = [*argv[:-1], f'import runpy;runpy.run_path({str(fixture)!r},run_name="__main__")']
                kwargs['env'] = {**kwargs['env'], 'ERGORA_TEST_PREPARATION_STOP_AFTER': str(index if index is not None else -1),
                                 'ERGORA_TEST_PREPARATION_ID': ident,
                                 'ERGORA_TEST_PREPARATION_SYNC_FAILURE': sync_failure or '',
                                 'ERGORA_TEST_PREPARATION_TRACE': str(trace) if trace else ''}
            return original(argv, *args, **kwargs)
        monkeypatch.setattr(processes, 'run', invoke)
    return select


def make_archive(experiments):
    state, definition, runtime, prefix, write = experiments
    from ergora._paths import IMPORT_ROOT
    process = subprocess.run([sys.executable, '-P', str(_FIXTURES_DIR / 'training_evidence_archive.py')],
        input=json.dumps({'runtime': str(runtime), 'prefix': str(prefix)}), text=True, encoding='utf-8', capture_output=True,
        env={**os.environ, 'PYTHONPATH': str(IMPORT_ROOT)}, timeout=30)
    assert process.returncode == 0, process.stderr
    report = json.loads(process.stdout)['archive']
    return state, definition, runtime, prefix, write, Path(report['archive_path']), report


def make_f1_cpu_snapshot():
    """Data-only original OS frames for the explicitly supported narrow CPU scope."""
    import ergora.experiments.materials as materials
    model = {'vendor_id': 'GenuineIntel', 'cpu family': '6', 'model': '85', 'model name': 'Original CPU model',
        'stepping': '7', 'microcode': '0x5003605', 'flags': 'fpu sse sse2 avx avx2', 'cache size': '1024 KB',
        'clflush size': '64', 'cache_alignment': '64', 'address sizes': '46 bits physical, 48 bits virtual'}
    root_files: dict[str, str | None] = {name: None for name in materials._CPU_LIMIT_FILES}
    root_files.update({'cpuset.cpus.effective': '0-1\n', 'cpuset.mems.effective': '0\n'})
    child_files = {**root_files, 'cpu.max': '100000 100000\n', 'cpu.weight': '100\n',
                   'cpu.max.burst': '0\n', 'cpu.idle': '0\n', 'cpu.uclamp.min': '0.00\n', 'cpu.uclamp.max': 'max\n'}
    raw = {'boot_id': '12345678-1234-1234-1234-123456789abc\n', 'architecture': 'x86_64',
        'online': '0-1\n', 'affinity': [0, 1], 'models': [model],
        'cpus': [{'cpu': cpu, 'model_index': 0, 'package_id': '0\n', 'core_id': '0\n', 'thread_siblings': '0-1\n'} for cpu in (0, 1)],
        'frequency': [{'related_cpus': '0 1\n', 'driver': 'intel_pstate\n', 'governor': 'performance\n',
            'minimum_khz': '1000000\n', 'maximum_khz': '3000000\n',
            'hardware_minimum_khz': '800000\n', 'hardware_maximum_khz': '3500000\n'}],
        'cgroup_membership': '0::/jobs/run\n',
        'cgroup_mount': '27 23 0:25 / /sys/fs/cgroup rw,nosuid,nodev,noexec - cgroup2 cgroup rw',
        'cgroup_namespace': 'cgroup:[4026531835]',
        'limits': [{'relative': '/', 'files': root_files}, {'relative': '/jobs', 'files': dict(child_files)},
                   {'relative': '/jobs/run', 'files': dict(child_files)}],
        'scheduler': {'policy': 0, 'priority': 0, 'nice': 0, 'uclamp_min': '0', 'uclamp_max': '1024'}}
    def snapshot(value):
        identity = materials._cpu_identity_from_raw(value)
        return {'protocol': materials.CPU_IDENTITY_PROTOCOL, 'scope': materials.CPU_IDENTITY_SCOPE,
                'raw': value, 'identity': identity, 'raw_sha256': materials.observation_sha256(value),
                'identity_sha256': materials.observation_sha256(identity)}
    return raw, snapshot


def make_training_prepared(experiments):
    state, definition, runtime, prefix, write = experiments
    for ident in ('alpha', 'beta'):
        shutil.rmtree(runtime / 'training/jobs' / ident)
    (runtime / 'training/negative-results/alpha.json').unlink()
    manifest = json.loads((runtime / 'training/manifests/alpha.json').read_text())
    manifest['comparison_tool_sha256'] = hashlib.sha256(
        (native_resources.RESOURCE_DIRECTORY / 'compare_runs.py').read_bytes()).hexdigest()
    digest = write(runtime / 'training/manifests/alpha.json', manifest)
    write(prefix / 'experiments/alpha/manifest.json', manifest)
    spec = json.loads((runtime / 'training/specs/alpha.json').read_text())
    spec['binding']['manifest_sha'] = digest
    write(runtime / 'training/specs/alpha.json', spec)
    return state, definition, runtime, prefix, write, digest


def make_historical_execution(prepared, request):
    return synthetic_execution(prepared, omit_readback=getattr(request, 'param', False))


def synthetic_execution(prepared, *, controller=None, ident='alpha', omit_readback=False):
    """A synthetic stopped archive, deliberately carrying no live execution authority."""
    from datetime import datetime

    import ergora.experiments.consent as training_cycles
    from ergora.experiments.execution_records import GATE_SOURCES, PROTOCOL

    state, definition, runtime, _, write, _ = prepared
    project = state.project('demo')
    prefix = runtime / 'ergora/training-submissions'
    intent = {'schema_version': 1, 'operation': 'start', 'control_home': str(state.root),
        'project': project['id'], 'repo': project['repo'], 'execution': definition['execution'],
        'registration_sha256': project['registration']['sha256'], 'experiment_id': ident,
        'workflow_id': 'perf-experiment/' + ident, 'project_revision': project['revision'],
        'operation_id': '0' * 32, 'observation': training_native.training_files(project, experiment_id=ident)}
    intent['budget'] = {'cycle_id': 'historical', 'authorization_sha256': 'a' * 64,
                        'task_queue': 'ergora-training-budget'}
    if controller is not None:
        plan, admission, ready, binding = controller
        intent['budget'] = binding
        intent['observation'] = plan['admissions'][binding['controller']['ordinal']]['observation']
    if omit_readback:
        intent['observation']['experiment']['current_runner'].pop('configuration_readback')
    write(prefix / (ident + '.intent.json'), intent)
    sha = training_cycles._sha
    start = {'schema_version': 1, 'intent_sha256': sha(intent), 'workflow_id': intent['workflow_id'],
             'spec_sha256': sha(intent['observation']['experiment']['spec'])}
    receipt = {**start, 'run_id': 'historical-run'}
    write(prefix / (ident + '.attempt.json'), start)
    write(prefix / (ident + '.result.json'), receipt)
    descriptor = Path(definition['execution']['installation']) / 'ergora-native-runtime.json'
    admission_protocol = json.loads(descriptor.read_bytes())['protocol_id'] if descriptor.exists() else native_resources.TRAINING_PROTOCOL
    owner = {'schema_version': 2, 'intent_sha256': sha(intent), 'authorization_sha256': 'a' * 64,
        'pid': 1, 'start_ticks': '0', 'boot_id': '0' * 36, 'context_sha256': 'b' * 64,
        'execution_capability': {'protocol': PROTOCOL, 'admission_protocol': admission_protocol,
            'descriptor_sha256': 'c' * 64, 'installation': definition['execution']['installation'],
            'native_python': str(Path(definition['execution']['installation']) / '.venv/bin/python'),
            'cycle_ready_sha256': 'd' * 64, 'gate_sources': {name: 'e' * 64 for name in GATE_SOURCES}}}
    if controller is not None:
        from ergora.experiments.execution_records import source_capability
        owner['authorization_sha256'] = admission.authorization['sha256']
        owner['execution_capability'] = source_capability(Path(definition['execution']['installation']), ready)
        original = admission.authorization['registration']
        context = {'intent': intent, 'authorization': admission.authorization, 'policy': plan['definition']['budget'],
            'project': plan['project'], 'published_project': registrations.published_project(state.root, project['id'],
                original['operation_id'], original['intent_sha256'])}
        owner['context_sha256'] = sha(context)
    write(prefix / (ident + '.budget/owner.json'), owner)
    native = {'schema_version': 1, 'job_id': 'local-perf-' + ident,
        'experiment': intent['observation']['experiment']['spec'],
        'runner': intent['observation']['experiment']['current_runner']}
    native_sha = write(runtime / 'training/jobs' / ident / 'request.json', native)
    request = {'schema_version': 1, 'kind': 'training-execution-request', 'protocol': PROTOCOL,
        'control_home': str(state.root), 'project': 'demo', 'project_revision': intent['project_revision'],
        'registration_sha256': intent['registration_sha256'], 'execution': intent['execution'],
        'experiment_id': ident, 'job_id': native['job_id'], 'workflow_id': intent['workflow_id'],
        'run_id': receipt['run_id'], 'start_intent_sha256': sha(intent), 'start_attempt_sha256': sha(start),
        'start_receipt_sha256': sha(receipt), 'authorization_sha256': 'a' * 64, 'owner_sha256': sha(owner),
        'native_request_sha256': native_sha, 'native_request_semantic_sha256': sha(native),
        'confirmation': True, 'actor_id': 'unix:999:historical-actor'}
    if controller is not None:
        request.update(authorization_sha256=admission.authorization['sha256'],
                       actor_id=admission.authorization['controller']['actor_id'])
    launch = {'schema_version': 1, 'kind': 'training-execution-launch', 'protocol': PROTOCOL,
        'request_sha256': sha(request), 'owner_sha256': sha(owner), 'authorization_sha256': request['authorization_sha256'],
        'clock_sha256': 'f' * 64, 'launch_id': '1' * 32, 'execution_phase_id': '2' * 32}
    supervisor = {'pid': 2, 'start_ticks': '1', 'boot_id': '0' * 36}
    executor = {'pid': 3, 'start_ticks': '2', 'boot_id': '0' * 36}
    attempt = {'schema_version': 1, 'kind': 'training-execution-attempt', 'protocol': PROTOCOL,
        'launch_sha256': sha(launch), 'request_sha256': sha(request), 'owner_sha256': sha(owner),
        'run_id': receipt['run_id'], 'job_id': native['job_id'], 'native_request_sha256': native_sha,
        'supervisor': supervisor, 'executor': executor}
    ack = {'schema_version': 1, 'kind': 'training-execution-ack', 'protocol': PROTOCOL,
        'attempt_sha256': sha(attempt), 'launch_sha256': sha(launch), 'request_sha256': sha(request),
        'owner_sha256': sha(owner), 'executor': executor}
    stopped = {'schema_version': 1, 'kind': 'training-execution-stopped', 'protocol': PROTOCOL,
        'request_sha256': sha(request), 'launch_sha256': sha(launch), 'attempt_sha256': sha(attempt),
        'ack_sha256': sha(ack), 'supervisor': supervisor,
        'process': {'status': 'cancelled', 'returncode': -9,
            'output': str(prefix / (ident + '.budget/observations/execute-' + launch['execution_phase_id']) / 'helper')},
        'reaped_at': datetime.now(UTC).isoformat()}
    folder = runtime / 'training/jobs' / ident / 'managed-execution'
    for name, value in [('request', request), ('launch', launch), ('attempt', attempt), ('ack', ack), ('stopped', stopped)]:
        write(folder / (name + '.json'), value)
    return state, definition, runtime, folder


def make_training_service(prepared, monkeypatch, tmp_path):
    if sys.platform != 'linux':
        pytest.skip('Native training start uses the registered Linux/WSL2 owner')
    pytest.importorskip('temporalio')
    record = tmp_path / 'service.json'
    original = processes.run
    fixture = _FIXTURES_DIR / 'training_submission_client.py'

    def select(scenario, *, budget_scenario='', record_path=None):
        storage = record if record_path is None else record_path
        monkeypatch.setenv('ERGORA_TEST_TRAINING_SUBMISSION', scenario)
        monkeypatch.setenv('ERGORA_TEST_TRAINING_SERVICE', str(storage))
        monkeypatch.setenv('ERGORA_TEST_TRAINING_BUDGET', budget_scenario)
        def invoke(argv, *args, **kwargs):
            if ('from ergora.experiments.submission import main;main()' in argv
                    or 'from ergora.experiments.worker import execution_main;execution_main()' in argv):
                argv = list(argv)
                argv[-1] = f'import runpy;runpy.run_path({str(fixture)!r},run_name="__main__")'
                kwargs['env'] = {**kwargs['env'], 'ERGORA_TEST_TRAINING_SUBMISSION': scenario,
                                 'ERGORA_TEST_TRAINING_SERVICE': str(storage),
                                 'ERGORA_TEST_TRAINING_BUDGET': budget_scenario}
            return original(argv, *args, **kwargs)
        monkeypatch.setattr(processes, 'run', invoke)
    select('accepted')
    return select, record


def move_registration(prepared):
    state, definition, _, _, _, _ = prepared
    previous = state.project('demo')
    selected = original_registration(state, previous)
    changed = deepcopy(definition)
    for key in ('config_directory', 'state_directory'):
        changed['execution'][key] += '-new'
    current = registrations.register(state, changed, previous['revision'])
    for name in previous['registration']['files']:
        (Path(definition['execution']['config_directory']) / name).write_text('{"drift": true}')
    return selected, current


def make_cycle_selection(prepared, request):
    candidate_count = getattr(request, 'param', 2)
    state, definition, runtime, prefix, write, digest = prepared
    manifest = json.loads((runtime / 'training/manifests/beta.json').read_bytes())
    manifest.update(comparison_tool_sha256=hashlib.sha256(
        (native_resources.RESOURCE_DIRECTORY / 'compare_runs.py').read_bytes()).hexdigest(),
        track='N', allowed_changes=['Different declared intervention'], candidate_config_sha256='d' * 64)
    second = write(runtime / 'training/manifests/beta.json', manifest)
    write(prefix / 'experiments/beta/manifest.json', manifest)
    spec = json.loads((runtime / 'training/specs/beta.json').read_bytes())
    spec['binding']['manifest_sha'] = second
    write(runtime / 'training/specs/beta.json', spec)
    request = {'schema_version': 2, 'execution_scope': 'ordered-selected-native-once', 'budget': {'wall_seconds': 900, 'cleanup_seconds': 170, 'control_timeout_seconds': 7},
               'candidates': [{'experiment_id': name, 'manifest_sha256': sha,
                               'change': 'Synthetic ' + name, 'next_bottleneck': 'Unmeasured; no speedup claim'}
                              for name, sha in [('alpha', digest), ('beta', second)]]}
    for index in range(2, candidate_count):
        ident = 'candidate' + str(index)
        manifest = json.loads((runtime / 'training/manifests/beta.json').read_bytes())
        manifest['experiment_id'] = ident
        digest = write(runtime / ('training/manifests/' + ident + '.json'), manifest)
        write(prefix / ('experiments/' + ident + '/manifest.json'), manifest)
        spec = json.loads((runtime / 'training/specs/beta.json').read_bytes())
        spec['binding'].update(experiment_id=ident, manifest_sha=digest)
        spec['manifest_uri'] = (runtime / ('training/manifests/' + ident + '.json')).as_uri()
        write(runtime / ('training/specs/' + ident + '.json'), spec)
        request['candidates'].append({'experiment_id': ident, 'manifest_sha256': digest,
            'change': 'Synthetic ' + ident, 'next_bottleneck': 'Unmeasured; no speedup claim'})
    return state, definition, runtime, prefix, write, request


def native_budget_create(definition, experiment_id, *, managed, registry_marker=None):
    environment = dict(os.environ, AGENTFLOW_CONFIG_DIR=definition['execution']['config_directory'],
                       AGENTFLOW_STATE_DIR=definition['execution']['state_directory'])
    environment['PYTHONPATH'] = str(Path(ergora.__file__).parent.parent)
    program = '''import asyncio,sys
from ergora.experiments.temporal.client import load_experiment
from ergora.execution.registered import STATE
from importlib import import_module
async def run():
    experiment=load_experiment(str(STATE/'training/specs'/ (sys.argv[1]+'.json')))
    adapter=import_module(sys.argv[2]).create_adapter()
    manifest=await adapter.read_manifest(experiment.manifest_uri)
    await adapter.create_job_if_absent(experiment,manifest)
asyncio.run(run())
'''
    if registry_marker is not None:
        program = ('''from contextlib import contextmanager
from contextlib import suppress
from pathlib import Path
from typing import ClassVar
from ergora.experiments import runner as native_training
original_registry_lock = native_training.registry_lock
@contextmanager
def observed_registry_lock():
''' + f'    Path({str(registry_marker)!r}).touch()\n' + '''    with original_registry_lock() as held:
        yield held
native_training.registry_lock = observed_registry_lock
''' + program)
    if os.environ.get('ERGORA_TEST_TRAINING_CONTROLLER'):
        program = (f'import sys;sys.path.insert(0,{str(_FIXTURES_DIR)!r})\n'
                   'from ergora.experiments.temporal import connection\n'
                   'from training_controller_service import connect\nconnection.connect=connect\n' + program)
    return subprocess.run([sys.executable, '-P', '-c', program, experiment_id,
        'ergora.experiments.worker' if managed else 'ergora.experiments.runner'], env=environment,
        capture_output=True, text=True, timeout=10)


def wait_budget_stopped(runtime, seconds=15, *, ident='alpha'):
    from ergora.experiments.budget import _process_identity
    from ergora.storage.state import file_lock

    folder = runtime / f'ergora/training-submissions/{ident}.budget'
    owner = json.loads((folder / 'owner.json').read_bytes())
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            stopped = _process_identity(owner['pid']) != {key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')}
        except (OSError, ValueError):
            stopped = True
        if stopped:
            try:
                with file_lock(folder / 'lock', blocking=False):
                    return folder
            except BlockingIOError:
                pass
        time.sleep(.05)
    os.kill(owner['pid'], signal.SIGKILL)
    raise AssertionError('Original budget owner did not finish its bounded supervision')


def stop_controller_test_owner(runtime, *, ident='alpha'):
    from ergora.runtime import processes

    path = runtime / f'ergora/training-submissions/{ident}.budget/owner.json'
    if path.exists():
        owner = json.loads(path.read_bytes())
        with suppress(OSError, ValueError):
            processes.notify_identity({key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')}, signal.SIGTERM)
        wait_budget_stopped(runtime, seconds=25, ident=ident)


def assert_budget_process_stopped(identity):
    from ergora.experiments.budget import _process_identity

    until = time.monotonic() + 5
    while time.monotonic() < until:
        try:
            if _process_identity(identity['pid']) != identity:
                return
        except (OSError, ValueError):
            return
        time.sleep(.05)
    # Cleanup is restricted to this test's exact captured process identity.
    try:
        descriptor = os.pidfd_open(identity['pid'])
    except ProcessLookupError:
        return
    try:
        if _process_identity(identity['pid']) != identity:
            return
        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
    finally:
        os.close(descriptor)
    raise AssertionError('Original phase process has not stopped')


def recorded_process_is_active(value):
    from ergora.runtime import processes

    try:
        return processes.identity(value['pid']) == {key: value[key] for key in ('pid', 'start_ticks', 'boot_id')}
    except (OSError, ValueError):
        return False
