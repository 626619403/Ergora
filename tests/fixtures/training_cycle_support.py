"""Shared training-cycle submission, preparation, evidence, and SDK runtime test helpers (ERG-TEST-01)."""

from __future__ import annotations

import asyncio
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
from types import SimpleNamespace

import pytest
from fixtures.registrations_support import original_registration

import ergora
import ergora.configuration.registrations as registrations
import ergora.native.resources as native_resources
import ergora.runtime.processes as processes
import ergora.training.native as training_native

_FIXTURES_DIR = Path(__file__).resolve().parent

def make_stop_after(monkeypatch):
    original = processes.run
    fixture = _FIXTURES_DIR / 'training_preparation_process.py'

    def select(index=None, *, sync_failure=None, trace=None, ident='gamma'):
        def invoke(argv, *args, **kwargs):
            if (index is not None or sync_failure) and argv[-1] == 'from ergora.training.runtime.preparation import main;main()':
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
    upstream = Path(definition['execution']['installation']) / 'upstream'
    process = subprocess.run([sys.executable, '-P', str(_FIXTURES_DIR / 'training_evidence_archive.py')],
        input=json.dumps({'runtime': str(runtime), 'prefix': str(prefix)}), text=True, encoding='utf-8', capture_output=True,
        env={**os.environ, 'PYTHONPATH': str(upstream)}, timeout=30)
    assert process.returncode == 0, process.stderr
    report = json.loads(process.stdout)['archive']
    return state, definition, runtime, prefix, write, Path(report['archive_path']), report


def make_f1_cpu_snapshot():
    """Data-only original OS frames for the explicitly supported narrow CPU scope."""
    import ergora.training.materials as materials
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


def make_cycle_sdk_completion():
    """Run the SDK activity worker through its final result/failure encoder."""
    pytest.importorskip('temporalio')
    from temporalio import activity  # pyright: ignore[reportMissingImports]
    from temporalio.api.common.v1 import WorkflowExecution  # pyright: ignore[reportMissingImports]
    from temporalio.bridge.proto.activity_task import Start  # pyright: ignore[reportMissingImports]
    from temporalio.common import MetricMeter  # pyright: ignore[reportMissingImports]
    from temporalio.converter import DataConverter  # pyright: ignore[reportMissingImports]
    from temporalio.worker._activity import _ActivityWorker, _RunningActivity  # pyright: ignore[reportMissingImports]

    async def complete(fn, value, *, converter=DataConverter.default, sdk_timeout_seconds=30, **source):
        completions = []
        cancelled = source.pop('cancelled_by_request', False)
        class Bridge:
            async def complete_activity_task(self, completion):
                completions.append(completion)

        worker = _ActivityWorker(bridge_worker=Bridge, task_queue=source.pop('task_queue', 'ergora-training-cycle-v3'),
            activities=[fn], activity_executor=None, shared_state_manager=None, data_converter=converter,
            interceptors=[], metric_meter=MetricMeter.noop, client=SimpleNamespace(namespace='default'),
            encode_headers=False)
        definition = activity._Definition.must_from_callable(fn)
        start = Start(activity_id='candidate-0-1', activity_type=definition.name, attempt=1,
            workflow_namespace='default', workflow_type='TrainingCycleWorkflowV3',
            workflow_execution=WorkflowExecution(workflow_id='parent', run_id='parent-run'),
            input=await converter.encode([value]))
        from datetime import datetime
        start.scheduled_time.FromDatetime(datetime.now(UTC))
        start.started_time.CopyFrom(start.scheduled_time)
        start.schedule_to_close_timeout.FromSeconds(sdk_timeout_seconds)
        start.start_to_close_timeout.FromSeconds(sdk_timeout_seconds)
        for key, item in source.items():
            if key == 'workflow_execution':
                start.workflow_execution.CopyFrom(item)
            else:
                setattr(start, key, item)
        running = _RunningActivity(pending_heartbeats=asyncio.Queue(), cancelled_by_request=cancelled)
        token = b'local-completion'
        worker._running_activities[token] = running
        await worker._handle_start_activity_task(token, start, running)
        return completions[0]

    return complete


def make_cycle_workflow():
    """Real default sandbox and SDK activation loop, with explicit remote activity results."""
    pytest.importorskip('temporalio')
    from copy import deepcopy
    from dataclasses import replace
    from datetime import datetime

    from temporalio import workflow  # pyright: ignore[reportMissingImports]
    from temporalio.api.common.v1 import Payloads  # pyright: ignore[reportMissingImports]
    from temporalio.api.failure.v1 import Failure  # pyright: ignore[reportMissingImports]
    from temporalio.bridge.proto import activity_result as ar  # pyright: ignore[reportMissingImports]
    from temporalio.bridge.proto import workflow_activation as wa  # pyright: ignore[reportMissingImports]
    from temporalio.converter import DataConverter  # pyright: ignore[reportMissingImports]
    from temporalio.worker._workflow_instance import WorkflowInstanceDetails  # pyright: ignore[reportMissingImports]
    from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner  # pyright: ignore[reportMissingImports]
    from temporalio.worker.workflow_sandbox._runner import _fake_info  # pyright: ignore[reportMissingImports]

    from ergora.training.runtime.worker import create_cycle_workflow

    class Harness:
        def __init__(self, *, data_converter=None):
            self.original = {
                'protocol': 'ergora-training-cycle-v3',
                'control_home': str(Path.cwd().anchor),
                'project': 'demo',
                'cycle_id': 'first',
                'input_sha256': 'a' * 64,
                'authorization_sha256': 'b' * 64,
            }
            self.workflow_type = 'TrainingCycleWorkflowV3'
            if data_converter is None:
                from ergora.training.runtime.worker import _CycleFailureConverter

                data_converter = replace(DataConverter.default, failure_converter_class=_CycleFailureConverter)
            self.data_converter = data_converter
            self.converter = data_converter.payload_converter
            self.time = 0
            self.commands = []
            async def create():
                cls = create_cycle_workflow()
                assert (cls.__module__, cls.__name__, cls.__qualname__) == (
                    'ergora.training.runtime.worker', self.workflow_type, self.workflow_type)
                runner = SandboxedWorkflowRunner()
                defn = workflow._Definition.must_from_class(cls)
                runner.prepare_workflow(defn)
                return runner.create_instance(WorkflowInstanceDetails(
                    payload_converter_factory=data_converter._new_internal_payload_converter,
                    failure_converter_class=data_converter.failure_converter_class,
                    interceptor_classes=[], defn=defn,
                    info=replace(_fake_info, workflow_id='parent', run_id='parent-run',
                        workflow_type=self.workflow_type, namespace='default',
                        task_queue='ergora-training-cycle-v3'), randomness_seed=1, extern_functions={},
                    disable_eager_activity_execution=False, worker_level_failure_exception_types=[],
                    patch_activation_callback=None, last_completion_result=Payloads(), last_failure=Failure()))
            self.instance = asyncio.run(create())

        def activate(self, **job):
            history_length = job.pop('history_length', 10)
            history_size = job.pop('history_size', 1000)
            self.time = job.pop('at', self.time)
            activation = wa.WorkflowActivation(run_id='parent-run', history_length=history_length,
                history_size_bytes=history_size, jobs=[wa.WorkflowActivationJob(**job)])
            activation.timestamp.FromDatetime(datetime.fromtimestamp(self.time, UTC))
            completion = self.instance.activate(activation)
            assert completion.HasField('successful'), completion
            commands = list(completion.successful.commands)
            self.commands.extend(commands)
            return commands

        def start(self):
            return self.activate(initialize_workflow=wa.InitializeWorkflow(workflow_type=self.workflow_type,
                workflow_id='parent', arguments=self.converter.to_payloads([self.original]),
                randomness_seed=1, first_execution_run_id='parent-run', original_execution_run_id='parent-run', attempt=1))

        def result(self, command, value, **changes):
            return self.activate(resolve_activity=wa.ResolveActivity(seq=command.schedule_activity.seq,
                result=ar.ActivityResolution(completed=ar.Success(result=self.converter.to_payload(value)))), **changes)

        def timer(self, commands, **changes):
            timer = next(command.start_timer for command in commands if command.HasField('start_timer'))
            return self.activate(fire_timer=wa.FireTimer(seq=timer.seq), **changes)

        def signal(self, request, **changes):
            return self.activate(signal_workflow=wa.SignalWorkflow(signal_name='request_stop',
                input=self.converter.to_payloads([request])), **changes)

        def cancel(self):
            return self.activate(cancel_workflow=wa.CancelWorkflow(reason='fixture cancellation'))

        def query(self):
            commands = self.activate(query_workflow=wa.QueryWorkflow(query_id='status-query', query_type='status'))
            response = next(c.respond_to_query for c in commands if c.HasField('respond_to_query'))
            return self.converter.from_payloads([response.succeeded.response])[0]

        def envelope(self, action='observe-candidate', *, ordinal=0, count=2, submitted=False,
                     queued=False, completed=False, accepted=False, work=1000, total=1100):
            import ergora.training.execution_protocol as protocol

            source = '1' * 32
            value = {'schema_version': 4, 'protocol': 'ergora-training-cycle-activity-v4', 'action': action,
                'status': 'observed', 'workflow_input': deepcopy(self.original),
                'controller': {'workflow_id': 'parent', 'run_id': 'parent-run', 'intent_sha256': 'c' * 64},
                'observation': {'total_remaining_seconds': total, 'boot_id': 'original-boot'},
                'inspection': {'operation_id': source}, 'operations': [], 'runtime_status': 'queried'}
            binding = {'experiment_id': 'alpha', 'manifest_sha': 'd' * 64, 'candidate_sha': '1' * 40, 'baseline_sha': '2' * 40}
            value['facts'] = {'source_operation_id': source,
                'budget': {'state': 'valid' if work > 0 else 'exhausted', 'work_remaining_seconds': work,
                    'total_remaining_seconds': total, 'control_timeout_seconds': 30,
                    'boot_id': 'original-boot', 'boottime_ns': 123, 'observed_at': 'unused'},
                'candidate': {'ordinal': 0, 'experiment_id': 'alpha', 'manifest_sha256': 'd' * 64,
                    'project_revision': 1, 'current_project_matches': True, 'parent_stop_visible': False},
                'submission': {'state': 'submitted' if submitted or completed else 'not_recorded',
                    'intent_sha256': 'e' * 64 if submitted or completed else None, 'workflow_id': 'child',
                    'run_id': 'child-run' if submitted or completed else None, 'attempt_saved': submitted or completed, 'result_saved': submitted or completed},
                'execution': {'state': 'not_requested', 'request_sha256': None, 'record_sha256': {},
                    'reap_record_observed': False, 'durable_stop_confirmed': None, 'executor_stop_confirmed': None},
                'runtime': {'state': 'queried' if queued or completed else 'not_queried',
                    'workflow_id': 'child' if queued or completed else None, 'run_id': 'child-run' if queued or completed else None,
                    'temporal_status': 'RUNNING' if queued or completed else None, 'terminal': False if queued or completed else None,
                    'phase': 'QUEUED' if queued or completed else None, 'binding': binding if queued or completed else None,
                    'job_id': 'job' if queued or completed else None},
                'native': {'state': 'QUEUED' if queued or completed else 'not_queried', 'job_id': 'job' if queued or completed else None},
                'request_outcome': 'not_attempted'}
            value['observation'].update(boottime_ns=123, observed_at='synthetic-fixture')
            if action == 'stop':
                value['facts'] = None
                return value
            facts = value['facts']
            value['inspection'] = {'operation_id': '0' * 32, 'mode': 'inspect-controller-activity',
                'ordinal': None, 'operation_stopped': True, 'supervisor_returncode': 0,
                'result': {'inline': {'status': 'inspected'}}}
            value['operations'] = [{'operation_id': facts['source_operation_id'],
                'mode': action if action in ('collect-round', 'reconcile-round') else 'observe-candidate',
                'ordinal': ordinal, 'operation_stopped': True, 'supervisor_returncode': 0,
                'result': {'ref': {'file': 'helper/stdout.txt', 'bytes': 100, 'sha256': '1' * 64}}}]
            facts['candidate'].update(ordinal=ordinal, experiment_id='candidate' + str(ordinal))
            facts['submission']['workflow_id'] = 'child' + str(ordinal)
            if queued or completed:
                facts['runtime'].update(workflow_id='child' + str(ordinal))
                facts['runtime']['binding']['experiment_id'] = 'candidate' + str(ordinal)
            facts['selection'] = {'count': count, 'common_sha256': 'a' * 64, 'measurement_sources_sha256': 'b' * 64}
            facts['measurement'] = {'measurement_state': 'pending', 'index_state': 'absent',
                'continuation_ready': False, 'prefix': None, 'acceptance': None}
            if completed:
                facts['execution'].update(state='stopped', request_sha256='f' * 64,
                    record_sha256=dict.fromkeys(('request', 'launch', 'attempt', 'ack', 'stopped'), 'f' * 64),
                    reap_record_observed=True, durable_stop_confirmed=True, executor_stop_confirmed=True)
                facts['runtime']['phase'] = 'AWAITING_RELEASE'
                facts['native']['state'] = 'SUCCEEDED'
            if accepted:
                prefix = {'directory': str(Path(self.original['control_home']) / 'training-cycles/demo/first/controller/rounds' / str(ordinal)),
                    'sha256': '3' * 64, 'bytes': 1000 + ordinal, 'rounds': ordinal + 1,
                    'last_round_sha256': '4' * 64, 'initial_anchor_sha256': '5' * 64}
                acceptance = {'source_operation_id': facts['source_operation_id'],
                    'observation': {'path': str(Path(self.original['control_home']) / 'operations/training-cycles' /
                        facts['source_operation_id'] / 'helper/observation.json'), 'bytes': 2000, 'sha256': '6' * 64},
                    'candidate': {key: facts['candidate'][key] for key in
                                  ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision')},
                    'submission': {key: facts['submission'][key] for key in ('intent_sha256', 'workflow_id', 'run_id')},
                    'execution': {'owner_sha256': '7' * 64, 'record_sha256': facts['execution']['record_sha256'],
                                  'raw_inventory_sha256': '8' * 64},
                    'runtime': {'namespace': 'default', 'kind': 'status', 'phase': 'AWAITING_RELEASE', 'job_id': 'job',
                        'binding_sha256': protocol.CycleAdmission._sha(facts['runtime']['binding']),
                        'memo_sha256': facts['submission']['intent_sha256'], 'evidence_sha': '9' * 64, 'report_uri': None},
                    'evidence': {'evidence_sha256': '9' * 64, 'gate_report_sha256': 'a' * 64, 'files_sha256': 'b' * 64},
                    'common_sha256': facts['selection']['common_sha256'],
                    'measurement_sources_sha256': facts['selection']['measurement_sources_sha256']}
                acceptance['candidate']['registration_sha256'] = 'c' * 64
                acceptance['submission']['spec_sha256'] = 'd' * 64
                facts['measurement'] = {'measurement_state': 'accepted', 'index_state': 'durable',
                    'continuation_ready': True, 'prefix': prefix, 'acceptance': acceptance}
            return value

        def trial_envelope(self, action='observe-candidate', *, ordinal=0, count=3, kind=None,
                           ready=False, verdict='no_gain', screen_state='SCREEN_COMPLETED', predecessor=None, submitted=False,
                           queued=False, operation_id='1' * 32, original_operation_id=None, **budget):
            """Synthetic H facts for the real SDK consumer; no collector or analyst runs."""
            import ergora.training.execution_protocol as protocol

            executed = kind == 'executed'
            value = self.envelope(action, ordinal=ordinal, count=count, completed=executed,
                submitted=submitted, queued=queued, **budget)
            if action == 'stop':
                return value
            facts = value['facts']
            facts['source_operation_id'] = value['operations'][0]['operation_id'] = operation_id
            facts['selection']['execution_scope'] = protocol.D_SCOPE
            if facts['runtime']['state'] == 'queried':
                facts['runtime']['job_id'] = facts['native']['job_id'] = 'job' + str(ordinal)
            if executed:
                facts['runtime'].update(phase=screen_state, terminal=True, temporal_status='COMPLETED')
                facts['native']['state'] = screen_state
            facts['measurement']['trial'] = None
            if not ready:
                facts['measurement']['measurement_state'] = 'skipped' if kind == 'skipped_known_failure' else 'pending'
                return value
            folder = Path(self.original['control_home']) / 'training-cycles/demo/first/controller/trials' / str(ordinal)

            def ref(path, digest='a' * 64):
                return {'path': str(path), 'sha256': digest, 'bytes': 100}

            entry = {'ordinal': ordinal, 'variant_id': protocol.CycleAdmission._sha({'variant': ordinal}),
                'stage_map_sha256': '3' * 64,
                'kind': kind, 'predecessor_sha256': predecessor['acceptance']['sha256'] if predecessor else None}
            if executed:
                operation = original_operation_id or operation_id
                entry.update(sources={'operation': ref(Path(self.original['control_home']) /
                    'operations/training-cycles' / operation / 'request.json'),
                    **{key: facts['submission'][key] for key in ('intent_sha256', 'workflow_id', 'run_id')},
                    'native_binding': facts['runtime']['binding'], 'job_id': facts['native']['job_id'],
                    'managed': facts['execution']['record_sha256'], 'cleanup': ref(folder / 'cleanup.json')},
                    observation=ref(folder / 'observation.json', protocol.CycleAdmission._sha({'verdict': verdict})),
                    diagnostics={'profile': ref(folder / 'profile.json'), 'packet': ref(folder / 'packet.json'),
                        'analysis': ref(folder / 'analysis.json'), 'baseline_analysis': {
                            'packet': ref(folder.parent / 'baseline-packet.json'),
                            'analysis': ref(folder.parent / 'baseline-analysis.json')}})
            else:
                entry.update(sources={'decision': ref(folder / 'skip.json'), 'historical': ref(folder / 'historical.json')},
                    observation=None, diagnostics=None)
            entry['sha256'] = protocol.CycleAdmission._sha(entry)
            prefix = {'path': str(folder / 'trials.json'), 'sha256': protocol.CycleAdmission._sha(entry),
                'bytes': 2000 + ordinal, 'trials': ordinal + 1, 'last_trial_sha256': entry['sha256']}
            if executed:
                performance = 'unavailable' if screen_state == 'SCREEN_REJECTED' else verdict
                decision = 'rejected' if screen_state == 'SCREEN_REJECTED' else {
                    'promising': 'promising', 'no_gain': 'stop_direction',
                    'below_noise': 'stop_direction', 'unavailable': 'inconclusive'}[performance]
                trial = {'kind': kind, 'state': screen_state, 'performance_state': performance, 'decision': decision}
            else:
                trial = {'kind': kind, 'state': None, 'performance_state': None, 'decision': None}
            facts['measurement'] = {'measurement_state': 'trial_completed', 'index_state': 'durable',
                'continuation_ready': True, 'prefix': prefix, 'acceptance': entry, 'trial': trial}
            return value

        def activity(self, commands):
            return next(command for command in commands if command.HasField('schedule_activity'))

        def scheduled(self, action):
            suffix = '.' + action + '.v4'
            return [c.schedule_activity for c in self.commands if c.HasField('schedule_activity')
                    and c.schedule_activity.activity_type.endswith(suffix)]

    return Harness


def make_training_prepared(experiments):
    state, definition, runtime, prefix, write = experiments
    for ident in ('alpha', 'beta'):
        shutil.rmtree(runtime / 'training/jobs' / ident)
    (runtime / 'training/negative-results/alpha.json').unlink()
    manifest = json.loads((runtime / 'training/manifests/alpha.json').read_text())
    manifest['comparison_tool_sha256'] = hashlib.sha256(
        (native_resources.ROOT / 'platform/upstream/compare_runs.py').read_bytes()).hexdigest()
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

    import ergora.training.cycles as training_cycles
    from ergora.training.execution_protocol import GATE_SOURCES, PROTOCOL

    state, definition, runtime, _, write, _ = prepared
    project = state.project('demo')
    prefix = runtime / 'ergora/training-submissions'
    intent = {'schema_version': 1, 'operation': 'start', 'control_home': str(state.root),
        'project': project['id'], 'repo': project['repo'], 'execution': definition['execution'],
        'registration_sha256': project['registration']['sha256'], 'experiment_id': ident,
        'workflow_id': 'perf-experiment/' + ident, 'project_revision': project['revision'],
        'operation_id': '0' * 32, 'observation': training_native.training_files(project, experiment_id=ident)}
    intent['budget'] = {'cycle_id': 'historical', 'authorization_sha256': 'a' * 64,
                        'task_queue': 'ergora-training-budget-v1'}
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
        from ergora.training.execution_protocol import source_capability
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
            if ('from ergora.training.runtime.submission import main;main()' in argv
                    or 'from ergora.training.runtime.worker import execution_main;execution_main()' in argv):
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
        (native_resources.ROOT / 'platform/upstream/compare_runs.py').read_bytes()).hexdigest(),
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
    installation = Path(definition['execution']['installation'])
    environment = dict(os.environ, AGENTFLOW_CONFIG_DIR=definition['execution']['config_directory'],
                       AGENTFLOW_STATE_DIR=definition['execution']['state_directory'])
    environment['PYTHONPATH'] = os.pathsep.join(map(str, (Path(ergora.__file__).parent.parent,
        installation / 'local', installation / 'upstream/platform', installation / 'upstream/temporal', installation / 'upstream')))
    program = '''import asyncio,sys
from perf_temporal.client import load_experiment
from agent_platform.core import STATE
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
from agent_platform import training as native_training
original_registry_lock = native_training.registry_lock
@contextmanager
def observed_registry_lock():
''' + f'    Path({str(registry_marker)!r}).touch()\n' + '''    with original_registry_lock() as held:
        yield held
native_training.registry_lock = observed_registry_lock
''' + program)
    if os.environ.get('ERGORA_TEST_TRAINING_CONTROLLER'):
        program = (f'import sys;sys.path.insert(0,{str(_FIXTURES_DIR)!r})\n'
                   'from perf_temporal import connection\n'
                   'from training_controller_service import connect\nconnection.connect=connect\n' + program)
    return subprocess.run([sys.executable, '-P', '-c', program, experiment_id,
        'ergora.training.runtime.worker' if managed else 'agent_platform.training'], env=environment,
        capture_output=True, text=True, timeout=10)


def wait_budget_stopped(runtime, seconds=15, *, ident='alpha'):
    from ergora.storage.state import file_lock
    from ergora.training.runtime.budget import _process_identity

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


def make_controller_admission(cycle_selection, tmp_path, request):
    import ergora.training.cycles as training_cycles
    from ergora.training.execution_protocol import CycleAdmission

    state, _, _, _, _, selection = cycle_selection
    options = dict(getattr(request, 'param', {}))
    selection['budget'].update(options)
    source = tmp_path / 'controller-input'
    selected = training_cycles.create(state, 'demo', selection, source)
    authorized = training_cycles.authorize_controller(state, 'demo', 'controller', source, selected['sha256'],
        state.project('demo')['revision'], confirm=True, execute_selected=True)
    directory = state.root / 'training-cycles/demo/controller'
    return state, source, selected, authorized, CycleAdmission(directory, authorized['authorization'])


def saved_controller_intent(admission):
    authorization, controller = admission.authorization, admission.authorization['controller']
    workflow_input = {name: authorization[name] for name in ('control_home', 'project', 'cycle_id', 'input_sha256')}
    workflow_input.update(protocol=controller['protocol'], authorization_sha256=authorization['sha256'])
    return {**workflow_input, 'schema_version': 1, 'kind': 'training-cycle-controller-intent',
        'project_revision': authorization['project_revision'], 'workflow_id': controller['workflow_id'],
        'task_queue': controller['task_queue'], 'workflow_input': workflow_input}


def save_controller_binding(admission):
    from ergora.training.execution_protocol import BUDGET_TASK_QUEUE

    intent = saved_controller_intent(admission)
    attempt = {'schema_version': 1, 'intent_sha256': admission._sha(intent),
        'workflow_id': intent['workflow_id'], 'workflow_input_sha256': admission._sha(intent['workflow_input'])}
    receipt = {**attempt, 'run_id': '00000000-0000-4000-8000-000000000002'}
    for name, value in (('intent', intent), ('attempt', attempt), ('receipt', receipt)):
        (admission.folder / (name + '.json')).write_text(json.dumps(value))
    return {'cycle_id': admission.authorization['cycle_id'],
        'authorization_sha256': admission.authorization['sha256'], 'task_queue': BUDGET_TASK_QUEUE,
        'controller': {'protocol': intent['protocol'], 'workflow_id': intent['workflow_id'],
            'run_id': receipt['run_id'], 'intent_sha256': attempt['intent_sha256'], 'ordinal': 0,
            'predecessor': None}}


def make_cycle_candidate(controller_admission, cycle_operation_fault, service, monkeypatch, cycle_budget_root):
    import ergora.training.cycles as training_cycles
    import ergora.training.runtime.worker as worker

    state, _, _, authorized, admission = controller_admission
    binding = save_controller_binding(admission)
    plan = training_cycles._load(state.root, 'demo', 'controller', admission.directory)[0]
    snapshot = worker._cycle_snapshot(admission.directory, plan, authorized['authorization'])
    cycle_operation_fault('candidate')
    monkeypatch.setenv('ERGORA_TEST_TRAINING_CONTROLLER', str(admission.folder))
    def operation(ordinal=0):
        return worker._CycleCandidate(state.root, 'demo', 'controller', authorized['authorization_sha256'],
            snapshot=snapshot, controller={**binding['controller'], 'ordinal': ordinal})

    return operation


def run_cycle_candidate(factory, ordinal=0):

    return asyncio.run(factory(ordinal).run())


def stop_controller_test_owner(runtime, *, ident='alpha'):
    from ergora.runtime import processes

    path = runtime / f'ergora/training-submissions/{ident}.budget/owner.json'
    if path.exists():
        owner = json.loads(path.read_bytes())
        with suppress(OSError, ValueError):
            processes.notify_identity({key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')}, signal.SIGTERM)
        wait_budget_stopped(runtime, seconds=25, ident=ident)


def assert_budget_process_stopped(identity):
    from ergora.training.runtime.budget import _process_identity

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


def make_cycle_operation_fault(monkeypatch, tmp_path):

    original = asyncio.create_subprocess_exec
    fixture = _FIXTURES_DIR / 'training_cycle_operations.py'
    markers = tmp_path / 'operation-markers'
    markers.mkdir()

    async def invoke(*argv, **kwargs):
        if argv[-1] == 'from ergora.training.execution_protocol import cycle_supervisor_main;cycle_supervisor_main()':
            argv = [argv[0], '-P', str(fixture), 'S']
        elif argv[-1] == 'from ergora.training.runtime.worker import cycle_request_retention_main;cycle_request_retention_main()':
            argv = [argv[0], '-P', str(fixture), 'D']
        return await original(*argv, **kwargs)

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', invoke)
    monkeypatch.setenv('ERGORA_TEST_CYCLE_MARKERS', str(markers))

    def select(fault):
        monkeypatch.setenv('ERGORA_TEST_CYCLE_OPERATION', fault)
        return markers

    return select


def recorded_process_is_active(value):
    from ergora.runtime import processes

    try:
        return processes.identity(value['pid']) == {key: value[key] for key in ('pid', 'start_ticks', 'boot_id')}
    except (OSError, ValueError):
        return False


def make_controller_dispatch(controller_admission, cycle_operation_fault, monkeypatch, tmp_path):
    import ergora.training.cycles as training_cycles
    import ergora.training.runtime.worker as worker

    pytest.importorskip('temporalio')
    state, _, _, authorized, admission = controller_admission
    training_cycles.prepare_controller(state, 'demo', 'controller', authorized['authorization_sha256'], authorized['project_revision'])
    plan = training_cycles._load(state.root, 'demo', 'controller', admission.directory)[0]
    snapshot = worker._cycle_snapshot(admission.directory, plan, authorized['authorization'])
    storage = tmp_path / 'cycle-sdk-service'
    storage.mkdir()
    monkeypatch.setenv('ERGORA_TEST_CYCLE_DISPATCH', str(storage))

    def operation(case='accepted', mode='submit-controller', *, inspection_timeout=10):
        cycle_operation_fault(case)
        return worker._CycleOperation(state.root, 'demo', 'controller', authorized['authorization_sha256'],
            mode, snapshot=snapshot, inspection_timeout=inspection_timeout)

    return state, admission, storage, operation


def make_cycle_sdk_activity(controller_dispatch, request):
    """Actual SDK activity context and converter across the original S/H boundary."""
    from dataclasses import replace

    from fixtures.training_controller_service import DispatchService
    from temporalio.converter import DataConverter  # pyright: ignore[reportMissingImports]
    from temporalio.testing import ActivityEnvironment  # pyright: ignore[reportMissingImports]

    import ergora.training.cycles as training_cycles
    import ergora.training.runtime.worker as worker
    from ergora.runtime import budget_clock

    state, admission, storage, operation = controller_dispatch
    options = getattr(request, 'param', False)
    dispatch_parent = isinstance(options, dict) and options.get('dispatch_parent', False)
    if not dispatch_parent and not (isinstance(options, dict) and options.get('unacknowledged', False)):
        submitted = asyncio.run(operation('accepted').run())
        assert submitted['status'] == 'submitted' and admission.submission()['run_id'] == DispatchService.run_id
    else:
        submitted = asyncio.run(operation('lost-reply').run())
        assert submitted['status'] == 'unknown' and admission.submission()['attempt_saved']
        if dispatch_parent:
            submitted = asyncio.run(operation('accepted', 'reconcile-controller').run())
            assert submitted['status'] == 'submitted' and admission.submission()['run_id'] == DispatchService.run_id
    converter = replace(DataConverter.default, failure_converter_class=worker._CycleFailureConverter)
    client = SimpleNamespace(namespace='default', data_converter=converter)
    shared = options.get('shared', False) if isinstance(options, dict) else options
    activities = worker.create_cycle_activities(client, **({'normal_permit': asyncio.Semaphore(1),
        'stop_permit': asyncio.Semaphore(1)} if shared else {}))

    def environment(action, **changes):
        from datetime import datetime, timedelta

        env = ActivityEnvironment()
        env.info = replace(env.info, workflow_id=admission.submission()['workflow_id'],
            workflow_run_id=DispatchService.run_id,
            workflow_type=worker.protocol.cycle_workflow_type(admission.controller_intent()['protocol']),
            workflow_namespace='default', namespace='default',
            activity_type=worker.protocol.cycle_activity_names()[action],
            task_queue=worker.protocol.CYCLE_STOP_TASK_QUEUE_V3 if action == 'stop' else worker.protocol.CYCLE_TASK_QUEUE_V3)
        env.info = replace(env.info, **changes)
        policy = training_cycles._load(state.root, 'demo', 'controller', admission.directory)[0]['definition']['budget']
        observed = datetime.now(UTC)
        seconds = budget_clock.remaining(admission.authorization['clock'], policy['wall_seconds'],
                                        0 if action == 'stop' else policy['cleanup_seconds'])
        if action != 'stop':
            seconds = min(policy['control_timeout_seconds'], seconds, 60)
        env.info = replace(env.info, scheduled_time=observed, current_attempt_scheduled_time=observed,
            started_time=observed, schedule_to_close_timeout=timedelta(seconds=seconds),
            start_to_close_timeout=timedelta(seconds=seconds))
        return env

    return state, admission, storage, operation, activities, environment


def make_cycle_budget_root(monkeypatch):
    """Keep the same budget service double for direct and SDK-started roots."""
    launch = subprocess.Popen
    fixture = str(_FIXTURES_DIR / 'training_budget_client.py')
    entries = []

    def root(argv, *args, **kwargs):
        if argv[-1] in ('from ergora.training.runtime.worker import budget_main;budget_main()',
                       'from ergora.training.runtime.submission import cycle_root_main;cycle_root_main()'):
            entries.append(argv[-1])
            light_root = argv[-1] == 'from ergora.training.runtime.submission import cycle_root_main;cycle_root_main()'
            argv = [*argv[:-1], f'import runpy;runpy.run_path({fixture!r},run_name="__main__",'
                    f'init_globals={{"light_root":{light_root!r}}})']
        return launch(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, 'Popen', root)

    return entries
