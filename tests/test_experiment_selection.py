"""Original Temporal activations for measured finite experiment selections."""


import asyncio
import json
import subprocess
import sys
from datetime import UTC
from pathlib import Path

import pytest

from ergora._paths import IMPORT_ROOT


@pytest.fixture(scope="module")
def installation(tmp_path_factory):
    from fixtures.registrations_support import make_training_runtime_installation

    return make_training_runtime_installation(tmp_path_factory)


@pytest.fixture
def cycle_workflow():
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

    from ergora.experiments.temporal.selection_workflow import SelectionWorkflow

    class Harness:
        def __init__(self, *, data_converter=None):
            self.original = {
                'protocol': 'ergora-training-cycle',
                'control_home': str(Path.cwd().anchor),
                'project': 'demo',
                'cycle_id': 'first',
                'input_sha256': 'a' * 64,
                'authorization_sha256': 'b' * 64,
            }
            self.workflow_type = 'TrainingCycleWorkflow'
            if data_converter is None:
                from ergora.experiments.activity_grants import _CycleFailureConverter

                data_converter = replace(DataConverter.default, failure_converter_class=_CycleFailureConverter)
            self.data_converter = data_converter
            self.converter = data_converter.payload_converter
            self.time = 0
            self.commands = []
            async def create():
                cls = SelectionWorkflow
                runner = SandboxedWorkflowRunner()
                defn = workflow._Definition.must_from_class(cls)
                assert defn.name == self.workflow_type
                runner.prepare_workflow(defn)
                return runner.create_instance(WorkflowInstanceDetails(
                    payload_converter_factory=data_converter._new_internal_payload_converter,
                    failure_converter_class=data_converter.failure_converter_class,
                    interceptor_classes=[], defn=defn,
                    info=replace(_fake_info, workflow_id='parent', run_id='parent-run',
                        workflow_type=self.workflow_type, namespace='default',
                        task_queue='ergora-training-cycle'), randomness_seed=1, extern_functions={},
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
            import ergora.experiments.execution_records as protocol

            source = '1' * 32
            value = {'schema_version': 4, 'protocol': 'ergora-training-cycle-activity', 'action': action,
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
            import ergora.experiments.execution_records as protocol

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
            suffix = '.' + action
            return [c.schedule_activity for c in self.commands if c.HasField('schedule_activity')
                    and c.schedule_activity.activity_type.endswith(suffix)]

    return Harness


@pytest.mark.parametrize('boundary', ['work', 'history-events', 'history-bytes', 'ordinary-count'])
def test_cycle_workflow_final_facts_cannot_bypass_the_stop_guard(cycle_workflow, boundary):
    h = cycle_workflow()
    cold = h.activity(h.start())
    commands = h.result(cold, h.envelope(submitted=True), at=1)
    final_ordinal = 256 if boundary == 'ordinary-count' else 2
    for ordinal in range(2, final_ordinal):
        observe = h.activity(h.timer(commands, at=ordinal))
        commands = h.result(observe, h.envelope(submitted=True), at=ordinal)
    observe = h.activity(h.timer(commands, at=final_ordinal))
    timeout = observe.schedule_activity.schedule_to_close_timeout.ToTimedelta().total_seconds()
    remaining = timeout / 4
    received = final_ordinal + remaining * 2
    assert received - final_ordinal < timeout
    final = h.envelope(completed=True, accepted=True)
    changes = {}
    if boundary == 'work':
        final['facts']['budget']['work_remaining_seconds'] = remaining
        assert received > final_ordinal + remaining
    elif boundary == 'history-events':
        changes['history_length'] = 8000
    elif boundary == 'history-bytes':
        changes['history_size'] = 8 * 1024 * 1024
    commands = h.result(observe, final, at=received, **changes)
    assert not any(c.HasField('complete_workflow_execution') for c in commands), (h.query(), len(h.scheduled('stop')))
    stop = h.activity(commands)
    assert stop.schedule_activity.task_queue == 'ergora-training-cycle-stop'
    assert stop.schedule_activity.schedule_to_close_timeout.ToTimedelta().total_seconds() > 0
    commands = h.result(stop, h.envelope('stop'), at=received + remaining)
    outcome = h.converter.from_payloads([next(c.complete_workflow_execution.result for c in commands
                                            if c.HasField('complete_workflow_execution'))])[0]
    assert outcome['outcome'] == 'needs_reconciliation' and len(h.scheduled('stop')) == 1


@pytest.mark.parametrize('cancel', [False, True])
def test_cycle_workflow_stop_bypasses_pending_normal_and_survives_repeated_cancel(cycle_workflow, cancel):
    h = cycle_workflow()
    cold = h.activity(h.start())
    commands = h.result(cold, h.envelope(submitted=True), at=1)
    normal = h.activity(h.timer(commands, at=2))
    commands = h.cancel() if cancel else h.signal({'workflow_input': h.original, 'reason': 'Stop original candidate'})
    assert any(c.HasField('request_cancel_activity') and c.request_cancel_activity.seq == normal.schedule_activity.seq for c in commands)
    stop = h.activity(commands)
    assert stop.schedule_activity.task_queue == 'ergora-training-cycle-stop'
    assert not h.cancel()
    assert not h.cancel()
    commands = h.result(stop, h.envelope('stop'), at=3)
    assert len(h.scheduled('stop')) == 1
    assert any(c.HasField('cancel_workflow_execution') for c in commands)
    assert h.query()['stop_durable'] is h.query()['admission_drained'] is None


@pytest.mark.parametrize('bounded', [False, True])
def test_cycle_workflow_evicts_after_stop_before_normal_cancellation_ack(cycle_workflow, tmp_path, bounded):

    from google.protobuf.json_format import MessageToDict
    from temporalio.api.common.v1 import Payloads

    h = cycle_workflow()
    events = []

    def payloads(value):
        return MessageToDict(Payloads(payloads=h.converter.to_payloads([value])))

    def event(kind, attributes, at=0):
        ident = len(events) + 1
        events.append({'eventId': str(ident), 'eventTime': f'2026-01-01T00:00:{at:02d}Z',
            'eventType': 'EVENT_TYPE_' + kind, **attributes})
        return ident

    def workflow_task(at):
        scheduled = event('WORKFLOW_TASK_SCHEDULED', {'workflowTaskScheduledEventAttributes': {
            'taskQueue': {'name': 'ergora-training-cycle'}, 'startToCloseTimeout': '10s', 'attempt': 1}}, at)
        started = event('WORKFLOW_TASK_STARTED', {'workflowTaskStartedEventAttributes': {
            'scheduledEventId': str(scheduled), 'identity': 'test-worker'}}, at)
        return event('WORKFLOW_TASK_COMPLETED', {'workflowTaskCompletedEventAttributes': {
            'scheduledEventId': str(scheduled), 'startedEventId': str(started),
            'sdkMetadata': {'coreUsedFlags': [2, 3, 1]}}}, at)

    def activity(action, ident, request, completed_task, timeout, at):
        return event('ACTIVITY_TASK_SCHEDULED', {'activityTaskScheduledEventAttributes': {
            'activityId': ident, 'activityType': {'name': 'ergora.training_cycle.' + action},
            'taskQueue': {'name': 'ergora-training-cycle-stop' if action == 'stop'
                          else 'ergora-training-cycle'}, 'input': payloads(request),
            'scheduleToCloseTimeout': f'{timeout}s', 'startToCloseTimeout': f'{timeout}s',
            'workflowTaskCompletedEventId': str(completed_task), 'retryPolicy': {'maximumAttempts': 1}}}, at)

    def complete_activity(scheduled, value, at):
        started = event('ACTIVITY_TASK_STARTED', {'activityTaskStartedEventAttributes': {
            'scheduledEventId': str(scheduled), 'attempt': 1}}, at)
        event('ACTIVITY_TASK_COMPLETED', {'activityTaskCompletedEventAttributes': {
            'scheduledEventId': str(scheduled), 'startedEventId': str(started), 'result': payloads(value)}}, at)

    # SDK Core, rather than a hand-authored resolve activation, owns the local
    # cancellation result. The server has not acknowledged normal cancellation.
    event('WORKFLOW_EXECUTION_STARTED', {'workflowExecutionStartedEventAttributes': {
        'workflowType': {'name': h.workflow_type}, 'workflowId': 'parent',
        'taskQueue': {'name': 'ergora-training-cycle'}, 'input': payloads(h.original),
        'workflowTaskTimeout': '10s', 'originalExecutionRunId': 'parent-run',
        'firstExecutionRunId': 'parent-run', 'attempt': 1}})
    request = {'workflow_input': h.original, 'ordinal': 0, 'predecessor': None}
    suffix = ''
    cold = activity('observe-candidate' + suffix, 'candidate-0-1', request, workflow_task(0), 10, 0)
    complete_activity(cold, h.trial_envelope() if bounded else h.envelope(), 1)
    normal = activity('start' + suffix, 'candidate-0-2', request, workflow_task(1), 30, 1)
    event('WORKFLOW_EXECUTION_CANCEL_REQUESTED', {'workflowExecutionCancelRequestedEventAttributes': {}}, 2)
    stopping = workflow_task(2)
    stop = activity('stop' + suffix, 'cycle-stop', {'workflow_input': h.original, 'reason': 'workflow_cancelled'},
                    stopping, 1098, 2)
    event('ACTIVITY_TASK_CANCEL_REQUESTED', {'activityTaskCancelRequestedEventAttributes': {
        'scheduledEventId': str(normal), 'workflowTaskCompletedEventId': str(stopping)}}, 2)
    complete_activity(stop, h.envelope('stop'), 3)
    event('WORKFLOW_EXECUTION_CANCELED', {'workflowExecutionCanceledEventAttributes': {
        'workflowTaskCompletedEventId': str(workflow_task(3))}}, 3)
    history = tmp_path / 'cancel-before-normal-ack.json'
    history.write_text(json.dumps({'events': events}), encoding='utf-8')
    # A broken eviction can leave Replayer waiting indefinitely, so isolate only
    # the real SDK replay in a bounded child and retain its exact error on failure.
    script = '''import asyncio, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from temporalio.client import WorkflowHistory
from temporalio.worker import Replayer
from ergora.experiments.temporal.selection_workflow import SelectionWorkflow
async def replay():
    history = WorkflowHistory.from_json('parent', Path(sys.argv[2]).read_text())
    await Replayer(workflows=[SelectionWorkflow]).replay_workflow(history)
    print('REPLAY_AND_EVICTION_COMPLETED', flush=True)
asyncio.run(replay())
'''
    command = [sys.executable, '-I', '-B', '-c', script, str(IMPORT_ROOT), str(history)]
    try:
        replay = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired as error:
        pytest.fail(f'SDK replay/eviction did not finish: {error.stdout!r}\n{error.stderr!r}')
    assert replay.returncode == 0, replay.stdout + replay.stderr
    assert 'REPLAY_AND_EVICTION_COMPLETED' in replay.stdout
    assert 'Eviction processed, but' not in replay.stderr


@pytest.mark.parametrize('bound', [{'history_length': 8000}, {'history_size': 8 * 1024 * 1024}])
def test_cycle_workflow_history_bound_reserves_only_stop(cycle_workflow, bound):
    h = cycle_workflow()
    cold = h.activity(h.start())
    stop = h.activity(h.result(cold, h.envelope(), at=1, **bound))
    assert stop.schedule_activity.activity_type.endswith('.stop')
    assert not h.scheduled('start') and not h.scheduled('request-execution-or-observe')


def test_cycle_workflow_counts_failed_observations_and_stops_before_257(cycle_workflow):
    h = cycle_workflow()
    cold = h.activity(h.start())
    commands = h.result(cold, h.envelope(submitted=True), at=1)
    from temporalio.api.failure.v1 import ActivityFailureInfo, Failure
    from temporalio.bridge.proto import activity_result as ar
    from temporalio.bridge.proto import workflow_activation as wa
    for count in range(2, 257):
        observe = h.activity(h.timer(commands, at=count))
        commands = h.activate(resolve_activity=wa.ResolveActivity(seq=observe.schedule_activity.seq,
            result=ar.ActivityResolution(failed=ar.Failure(failure=Failure(
                message='Read unavailable', activity_failure_info=ActivityFailureInfo())))))
    assert len(h.scheduled('observe-candidate')) == 256
    assert len(h.scheduled('stop')) == 1 and h.query()['observation_count'] == 256


def test_cycle_workflow_signal_rejections_do_not_poison_the_next_valid_stop(cycle_workflow):
    h = cycle_workflow()
    cold = h.activity(h.start())
    h.signal([])
    assert h.query()['last_signal_rejection'] == 'signal_identity_or_shape_rejected'
    oversized = {'workflow_input': h.original, 'reason': ''}
    oversized['reason'] = 'x' * (32768 - len(json.dumps(oversized, separators=(',', ':')).encode()))
    assert len(json.dumps(oversized, separators=(',', ':')).encode()) == 32768
    assert h.converter.to_payloads_wrapper([oversized]).ByteSize() > 32768
    h.signal(oversized)
    assert h.query()['last_signal_rejection'] == 'signal_capacity_exceeded'
    h.signal({'workflow_input': h.original | {'cycle_id': 'foreign'}, 'reason': 'Wrong identity'})
    assert h.query()['last_signal_rejection'] == 'signal_identity_or_shape_rejected'
    h.signal({'workflow_input': h.original, 'reason': 'First complete reason'})
    h.signal({'workflow_input': h.original, 'reason': 'Later reason'})
    stop = h.activity(h.result(cold, h.envelope(), at=1))
    request = h.converter.from_payloads(stop.schedule_activity.arguments)[0]
    assert request['reason'] == 'First complete reason' and not h.scheduled('start')
    commands = h.result(stop, h.envelope('stop'), at=2)
    outcome = h.converter.from_payloads([next(c.complete_workflow_execution.result for c in commands
                                            if c.HasField('complete_workflow_execution'))])[0]
    assert outcome['outcome'] == 'needs_reconciliation' and outcome['stop_activity_status'] == 'returned'
    assert outcome['stop_durable'] is outcome['admission_drained'] is outcome['executor_stop_confirmed'] is None


@pytest.mark.parametrize('fault', ['controller', 'source', 'project', 'budget', 'runtime-job', 'GATE_FAILED'])
def test_cycle_workflow_unconfirmed_identity_never_requests_execution(cycle_workflow, fault):
    h = cycle_workflow()
    cold = h.activity(h.start())
    value = h.envelope(submitted=True, queued=True)
    if fault == 'controller':
        value['controller']['run_id'] = 'foreign'
    elif fault == 'source':
        value['facts']['source_operation_id'] = '2' * 32
    elif fault == 'project':
        value['facts']['candidate']['current_project_matches'] = None
    elif fault == 'budget':
        value['facts']['budget']['work_remaining_seconds'] = True
    elif fault == 'runtime-job':
        value['facts']['runtime']['job_id'] = 'foreign'
    else:
        value['facts']['runtime'].update(phase=fault, terminal=True, temporal_status='COMPLETED')
    h.result(cold, value, at=1)
    assert not h.scheduled('start') and not h.scheduled('request-execution-or-observe')
    assert h.query()['confirmed_rounds'] == 0


def test_cycle_consumes_selected_rounds_with_one_opportunity_each(cycle_workflow):
    h = cycle_workflow()
    observe = h.activity(h.start())
    accepted = None
    for ordinal in range(2):
        request = h.converter.from_payloads(observe.schedule_activity.arguments)[0]
        assert request == {'workflow_input': h.original, 'ordinal': ordinal, 'predecessor': accepted}
        start = h.activity(h.result(observe, h.envelope(ordinal=ordinal), at=ordinal * 10 + 1))
        execute = h.activity(h.result(start, h.envelope('start', ordinal=ordinal, submitted=True, queued=True), at=ordinal * 10 + 2))
        collect = h.activity(h.result(execute, h.envelope('request-execution-or-observe', ordinal=ordinal, completed=True), at=ordinal * 10 + 3))
        assert collect.schedule_activity.activity_id == 'candidate-' + str(ordinal) + '-collect'
        assert collect.schedule_activity.retry_policy.maximum_attempts == 1
        value = h.envelope('collect-round', ordinal=ordinal, completed=True, accepted=True)
        accepted = {key: value['facts']['measurement'][key] for key in ('prefix', 'acceptance')}
        commands = h.result(collect, value, at=ordinal * 10 + 4)
        if ordinal == 0:
            observe = h.activity(h.timer(commands, at=5))
    outcome = h.converter.from_payloads([next(c.complete_workflow_execution.result for c in commands
        if c.HasField('complete_workflow_execution'))])[0]
    assert outcome['outcome'] == 'selected_rounds_observed'
    assert (outcome['ordinal'], outcome['confirmed_rounds'], outcome['selection_count']) == (1, 2, 2)
    assert outcome['total_observation_count'] == 8 and outcome['observation_count'] == 4
    assert all(len(h.scheduled(action)) == 2 for action in ('start', 'request-execution-or-observe', 'collect-round'))
    assert not h.scheduled('stop')


def test_cycle_bounded_skip_no_gain_promising_keeps_full_acceptance_separate(cycle_workflow):
    """Collector verdict refs drive scheduling; this does not execute those measurements."""
    h = cycle_workflow()
    observe = h.activity(h.start())
    predecessor = None
    for ordinal, kind in enumerate(('skipped_known_failure', 'executed', 'executed')):
        request = h.converter.from_payloads(observe.schedule_activity.arguments)[0]
        assert request == {'workflow_input': h.original, 'ordinal': ordinal, 'predecessor': predecessor}
        start = h.activity(h.result(observe, h.trial_envelope(ordinal=ordinal), at=ordinal * 10 + 1))
        assert start.schedule_activity.activity_type.endswith('.start')
        if kind == 'skipped_known_failure':
            collect = h.activity(h.result(start, h.trial_envelope('start', ordinal=ordinal, kind=kind), at=2))
            assert not h.scheduled('request-execution-or-observe')
        else:
            execute = h.activity(h.result(start, h.trial_envelope('start', ordinal=ordinal,
                submitted=True, queued=True), at=ordinal * 10 + 2))
            assert execute.schedule_activity.activity_type.endswith('.request-execution-or-observe')
            collect = h.activity(h.result(execute, h.trial_envelope('request-execution-or-observe',
                ordinal=ordinal, kind=kind), at=ordinal * 10 + 3))
        assert collect.schedule_activity.activity_id == 'candidate-' + str(ordinal) + '-collect'
        value = h.trial_envelope('collect-round', ordinal=ordinal, kind=kind, ready=True,
            verdict='no_gain' if ordinal == 1 else 'promising', predecessor=predecessor)
        predecessor = {key: value['facts']['measurement'][key] for key in ('prefix', 'acceptance')}
        commands = h.result(collect, value, at=ordinal * 10 + 4)
        assert h.query()['confirmed_rounds'] == 0
        if ordinal < 2:
            observe = h.activity(h.timer(commands, at=ordinal * 10 + 5))
    outcome = h.converter.from_payloads([next(command.complete_workflow_execution.result for command in commands
        if command.HasField('complete_workflow_execution'))])[0]
    assert outcome['outcome'] == 'screen_search_completed'
    assert (outcome['sequence_trials'], outcome['executed_trials'], outcome['skipped_trials']) == (3, 2, 1)
    assert outcome['promising_count'] == 1 and outcome['ordinal'] == 2
    assert outcome['confirmed_rounds'] == outcome['full_accepted_count'] == outcome['verified_gain_count'] == 0
    assert len(h.scheduled('start')) == len(h.scheduled('collect-round')) == 3
    assert len(h.scheduled('request-execution-or-observe')) == 2 and not h.scheduled('stop')


def test_cycle_bounded_all_skips_keep_full_and_execution_counts_zero(cycle_workflow):
    """The SDK consumes the H report pin; baseline receipt authentication is H's boundary."""
    h = cycle_workflow()
    observe = h.activity(h.start())
    predecessor = None
    for ordinal in range(2):
        start = h.activity(h.result(observe, h.trial_envelope(ordinal=ordinal, count=2), at=ordinal * 10 + 1))
        collect = h.activity(h.result(start, h.trial_envelope('start', ordinal=ordinal, count=2,
            kind='skipped_known_failure'), at=ordinal * 10 + 2))
        value = h.trial_envelope('collect-round', ordinal=ordinal, count=2, kind='skipped_known_failure',
            ready=True, predecessor=predecessor)
        predecessor = {key: value['facts']['measurement'][key] for key in ('prefix', 'acceptance')}
        commands = h.result(collect, value, at=ordinal * 10 + 3)
        if ordinal == 0:
            observe = h.activity(h.timer(commands, at=4))
    status = h.query()
    assert status['outcome'] == 'screen_search_completed'
    assert (status['sequence_trials'], status['skipped_trials'], status['executed_trials'], status['confirmed_rounds']) == (2, 2, 0, 0)
    assert status['promising_count'] == status['full_accepted_count'] == status['verified_gain_count'] == 0
    assert not h.scheduled('request-execution-or-observe')
    assert predecessor['acceptance']['observation'] is predecessor['acceptance']['diagnostics'] is None


def test_cycle_bounded_rejected_screen_remains_an_executed_trial(cycle_workflow):
    h = cycle_workflow()
    observe = h.activity(h.start())
    value = h.trial_envelope(kind='executed', count=1, screen_state='SCREEN_REJECTED')
    collect = h.activity(h.result(observe, value, at=1))
    value = h.trial_envelope('collect-round', kind='executed', count=1, ready=True,
        screen_state='SCREEN_REJECTED', verdict='first_failure')
    h.result(collect, value, at=2)
    status = h.query()
    assert status['outcome'] == 'screen_search_completed'
    assert status['executed_trials'] == status['sequence_trials'] == 1
    assert status['confirmed_rounds'] == status['skipped_trials'] == 0
    assert status['promising_count'] == status['full_accepted_count'] == status['verified_gain_count'] == 0
    assert not h.scheduled('start') and not h.scheduled('request-execution-or-observe')


@pytest.mark.parametrize('fault', ['unknown', 'cleanup', 'failed', 'wrong-prefix'])
def test_cycle_bounded_incomplete_trial_never_advances(cycle_workflow, fault):
    h = cycle_workflow()
    observe = h.activity(h.start())
    collect = h.activity(h.result(observe, h.trial_envelope(kind='executed'), at=1))
    value = h.trial_envelope('collect-round', kind='executed', ready=True)
    if fault == 'unknown':
        value['status'] = 'unknown'
    elif fault == 'cleanup':
        value['facts']['execution']['executor_stop_confirmed'] = None
    elif fault == 'failed':
        value['facts']['native']['state'] = value['facts']['runtime']['phase'] = 'FAILED'
    else:
        value['facts']['measurement']['prefix']['path'] += '.late'
    stop = h.activity(h.result(collect, value, at=2))
    assert stop.schedule_activity.activity_type.endswith('.stop')
    status = h.query()
    assert status['sequence_trials'] == status['executed_trials'] == status['confirmed_rounds'] == 0
    assert len(h.scheduled('collect-round')) == 1 and not h.scheduled('start')


def test_cycle_bounded_unknown_skip_does_not_consume_collect_opportunity(cycle_workflow):
    h = cycle_workflow()
    observe = h.activity(h.start())
    start = h.activity(h.result(observe, h.trial_envelope(), at=1))
    value = h.trial_envelope('start', kind='skipped_known_failure')
    value['status'] = 'unknown'
    h.result(start, value, at=2)
    assert not h.scheduled('collect-round') and not h.scheduled('request-execution-or-observe')
    assert h.query()['sequence_trials'] == h.query()['skipped_trials'] == 0


@pytest.mark.parametrize('boundary', ['work', 'history-events', 'history-bytes'])
def test_cycle_bounded_completed_trial_cannot_bypass_stop_guard(cycle_workflow, boundary):
    h = cycle_workflow()
    observe = h.activity(h.start())
    collect = h.activity(h.result(observe, h.trial_envelope(kind='executed', count=1), at=1))
    value = h.trial_envelope('collect-round', kind='executed', count=1, ready=True)
    changes = {'at': 3}
    if boundary == 'work':
        value['facts']['budget']['work_remaining_seconds'] = 1
    elif boundary == 'history-events':
        changes['history_length'] = 8000
    else:
        changes['history_size'] = 8 * 1024 * 1024
    commands = h.result(collect, value, **changes)
    assert not any(command.HasField('complete_workflow_execution') for command in commands)
    stop = h.activity(commands)
    assert stop.schedule_activity.activity_type.endswith('.stop')
    assert h.query()['sequence_trials'] == h.query()['executed_trials'] == 0


def test_cycle_bounded_stop_ignores_late_collect_completion(cycle_workflow):
    h = cycle_workflow()
    observe = h.activity(h.start())
    collect = h.activity(h.result(observe, h.trial_envelope(kind='executed'), at=1))
    stop = h.activity(h.signal({'workflow_input': h.original, 'reason': 'Stop before collect completion'}, at=2))
    h.result(collect, h.trial_envelope('collect-round', kind='executed', ready=True), at=3)
    assert h.query()['sequence_trials'] == h.query()['executed_trials'] == 0
    commands = h.result(stop, h.trial_envelope('stop'), at=4)
    assert any(command.HasField('complete_workflow_execution') for command in commands)
    assert not h.scheduled('start') and len(h.scheduled('collect-round')) == len(h.scheduled('stop')) == 1


def test_cycle_bounded_lost_collect_reconciles_same_trial_and_original_operation(cycle_workflow):
    from temporalio.api.failure.v1 import ActivityFailureInfo, Failure, TimeoutFailureInfo
    from temporalio.bridge.proto import activity_result as ar
    from temporalio.bridge.proto import workflow_activation as wa

    h = cycle_workflow()
    observe = h.activity(h.start())
    collect = h.activity(h.result(observe, h.trial_envelope(kind='executed'), at=1))
    original = h.trial_envelope('collect-round', kind='executed', ready=True, operation_id='3' * 32)
    failure = Failure(message='Lost typed completion', activity_failure_info=ActivityFailureInfo(),
        cause=Failure(message='RPC deadline', timeout_failure_info=TimeoutFailureInfo()))
    commands = h.activate(resolve_activity=wa.ResolveActivity(seq=collect.schedule_activity.seq,
        result=ar.ActivityResolution(failed=ar.Failure(failure=failure))))
    for at in (2, 4):
        reconcile = h.activity(h.timer(commands, at=at))
        assert reconcile.schedule_activity.activity_type.endswith('.reconcile-round')
        assert h.converter.from_payloads(reconcile.schedule_activity.arguments)[0] == {
            'workflow_input': h.original, 'ordinal': 0, 'predecessor': None}
        if at == 2:
            commands = h.result(reconcile, h.trial_envelope('reconcile-round', kind='executed'), at=3)
            assert h.query()['sequence_trials'] == 0
        else:
            recovered = h.trial_envelope('reconcile-round', kind='executed', ready=True,
                operation_id='4' * 32, original_operation_id='3' * 32)
            commands = h.result(reconcile, recovered, at=5)
    observe = h.activity(h.timer(commands, at=6))
    predecessor = h.converter.from_payloads(observe.schedule_activity.arguments)[0]['predecessor']
    assert predecessor['acceptance']['sources']['operation'] == original['facts']['measurement']['acceptance']['sources']['operation']
    assert h.query()['sequence_trials'] == h.query()['executed_trials'] == 1
    assert h.query()['confirmed_rounds'] == 0 and h.query()['ordinal'] == 1
    assert len(h.scheduled('collect-round')) == 1 and len(h.scheduled('reconcile-round')) == 2
    assert not h.scheduled('start') and not h.scheduled('request-execution-or-observe')


def test_cycle_lost_collect_completion_only_reconciles_existing_index(cycle_workflow):
    from temporalio.api.failure.v1 import ActivityFailureInfo, Failure, TimeoutFailureInfo
    from temporalio.bridge.proto import activity_result as ar
    from temporalio.bridge.proto import workflow_activation as wa
    h = cycle_workflow()
    observe = h.activity(h.start())
    collect = h.activity(h.result(observe, h.envelope(completed=True), at=1))
    failure = Failure(message='Lost completion', activity_failure_info=ActivityFailureInfo(),
                      cause=Failure(message='Timeout', timeout_failure_info=TimeoutFailureInfo()))
    commands = h.activate(resolve_activity=wa.ResolveActivity(seq=collect.schedule_activity.seq,
        result=ar.ActivityResolution(failed=ar.Failure(failure=failure))))
    reconcile = h.activity(h.timer(commands, at=2))
    assert reconcile.schedule_activity.activity_type.endswith('.reconcile-round')
    commands = h.result(reconcile, h.envelope('reconcile-round', completed=True), at=3)
    reconcile = h.activity(h.timer(commands, at=4))
    commands = h.result(reconcile, h.envelope('reconcile-round', completed=True, accepted=True), at=5)
    status = h.query()
    assert status['confirmed_rounds'] == status['ordinal'] == 1
    assert len(h.scheduled('collect-round')) == 1 and len(h.scheduled('reconcile-round')) == 2
    assert not h.scheduled('start') and not h.scheduled('request-execution-or-observe')


@pytest.mark.skipif(sys.platform != "linux", reason="Experiment consent and native operation identity require Linux")
def test_registered_selection_binds_the_original_plan_and_cold_native_reader(cycle_selection, tmp_path):
    from ergora.agents import workflow_tools
    from ergora.experiments import consent, selection_tool
    from ergora.experiments.operation_owner import SelectionOperation

    state, _, _, _, _, definition = cycle_selection
    source = tmp_path / "approved-selection"
    prepared = consent.create(state, "demo", definition, source)
    revision = state.project("demo")["revision"]
    authority = consent.authorize_controller(state, "demo", "original", source, prepared["sha256"], revision,
                                            confirm=True, execute_selected=True)["authorization"]
    request = {"selection_id": "original", "authorization_sha256": authority["sha256"]}
    tool = workflow_tools.resolve("experiment.selection")
    intent = tool.prepare(state, "demo", revision, request)
    assert intent == {**request, "input_sha256": prepared["sha256"], "candidate_count": len(definition["candidates"])}
    observation = asyncio.run(SelectionOperation(state.root, "demo", "original", authority["sha256"], "inspect").run())
    assert observation["operation_stopped"] and observation["supervisor_returncode"] == 0
    assert observation["status"] == "inspected", observation

    # An interrupted graph can settle STOP while the original parent is still provably unsent.
    from ergora.storage.assets import write_immutable_record

    cancelled = consent.authorize_controller(state, "demo", "unstarted", source, prepared["sha256"], revision,
                                            confirm=True, execute_selected=True)["authorization"]
    pending = {"selection_id": "unstarted", "authorization_sha256": cancelled["sha256"]}
    binding = tool.prepare(state, "demo", revision, pending)
    identity = {"operation_id": "ab" * 16, "project": "demo", "project_revision": revision, "intent": binding}
    folder = state.root / "selection-tools" / identity["operation_id"]
    write_immutable_record(folder / "intent.json", identity)
    settled = selection_tool.reconcile(state, identity, pending, cancel=True)
    assert settled["native_status"] == "not_dispatched" and settled["cleanup"]["executor_cleanup"] == "confirmed"
    assert not (folder / "output.json").exists()

    # Read a pre-relocation v5 source inventory against its own saved canonical digest.
    from ergora.storage.assets import canonical_sha256

    directory = consent.selection_directory(state.root, "demo", "original")
    historical = {key: value for key, value in authority.items() if key != "sha256"}
    sources = dict(historical["measurement_sources"])
    sources["training/runtime/release.py"] = sources.pop("experiments/release.py")
    historical["measurement_sources"] = sources
    historical["sha256"] = canonical_sha256(historical)
    (directory / "authorization.json").write_text(json.dumps(historical), encoding="utf-8")
    ready_file = directory / "ready.json"
    ready = json.loads(ready_file.read_bytes())
    ready["authorization_sha256"] = historical["sha256"]
    ready_file.write_text(json.dumps(ready), encoding="utf-8")
    old = consent.status(state, "demo", "original", authorization_sha256=historical["sha256"])
    assert old["authorization"]["measurement_sources"] == sources
    with pytest.raises(ValueError, match="sources changed"):
        consent.prepare_controller(state, "demo", "original", historical["sha256"], revision)
    assert selection_tool.observe(state, {"operation_id": "absent"}, request)["native_status"] == "unconfirmed"


@pytest.mark.parametrize("reaped", [True, False])
def test_stopped_full_selection_requires_each_original_executor_reap(monkeypatch, reaped):
    from types import SimpleNamespace

    from ergora.experiments import activity_grants, consent, execution_records, selection_tool
    from ergora.storage.assets import canonical_sha256

    authority = {"project": "demo", "cycle_id": "fixed", "sha256": "a" * 64, "control_home": "original"}
    stop = {"stop_durable": True, "admission_drained": True, "record_sha256": "c" * 64}
    admission = SimpleNamespace(authorization=authority, directory="fixed", observe=lambda **kw: stop,
                                submission=lambda: {"run_id": "original"})
    monkeypatch.setattr(consent, "stop_controller", lambda *args, **kw: stop)
    orphan = {"state": "unresolved", "unresolved": [{"ordinal": 1, "kind": "consumed_submission_opportunity"},
                                                   {"ordinal": 1, "kind": "uncompleted_native_job"}]}
    monkeypatch.setattr(execution_records, "remaining_trial_effects", lambda *args, **kw: orphan)
    intent, owner = {"attempt": "retained"}, {"pid": 1}
    selected = []
    def target(plan, original, ordinal):
        assert original is admission and ordinal == 1
        return SimpleNamespace(ident="second"), intent, owner
    def durable(plan, home, op, original_intent, original_owner):
        selected.append((home, op.ident, original_intent, original_owner))
        return {"durable_stop_confirmed": reaped, "executor_stop_confirmed": reaped, "raw_sha256": ["stop", "reap"]}
    monkeypatch.setattr(activity_grants, "_cycle_target", target)
    monkeypatch.setattr(activity_grants, "durable_execution_observation", durable)
    plan = {"definition": {"execution_scope": execution_records.FULL_SCOPE}}
    def finish():
        return selection_tool._closed_selection(None, plan, admission, True, "CANCELED", {"confirmed_rounds": 1})
    if reaped:
        complete = finish()
        assert complete["status"] == "cancelled" and complete["executor_receipts"] == {"second": canonical_sha256(["stop", "reap"])}
    else:
        with pytest.raises(ValueError, match="cleanup is unconfirmed"):
            finish()
    assert selected == [("original", "second", intent, owner)]
