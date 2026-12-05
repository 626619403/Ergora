"""Deterministic Temporal durable workflow definitions for finite training cycles."""

import asyncio
import math
import re
from contextlib import nullcontext, suppress
from datetime import timedelta
from pathlib import PurePath
from typing import Any

from ergora.graph.loop import LoopNode

try:
    from temporalio import workflow
except ModuleNotFoundError as error:
    if error.name != 'temporalio':
        raise
    workflow = None

with workflow.unsafe.imports_passed_through() if workflow is not None else nullcontext():
    import ergora.experiments.execution_records as protocol
    if workflow is not None:
        from temporalio.common import RetryPolicy
        from temporalio.exceptions import ActivityError, ApplicationError
    else:
        RetryPolicy: Any = None
        ActivityError: Any = Exception
        ApplicationError: Any = Exception

_CYCLE_LIMIT = protocol._CYCLE_LIMIT


if workflow is not None:
    class _CycleWorkflowBase:
        """Observe one original candidate; history owns its two effect opportunities."""

        @workflow.init
        def __init__(self, original: dict):
            # init receives the original input before any early signal handler runs.
            self._input = original
            self._controller = self._candidate = self._binding = self._job = None
            self._submission, self._records = {}, {}
            self._boot = self._control = self._work = self._total = None
            self._normal = self._stop_handle = None
            self._stop_reason = None
            self._cancelled = self._existing_execution = self._reconciled = False
            self._state = {'phase': 'COLD_OBSERVING', 'outcome': None, 'observation_count': 0,
                'start_scheduled': False, 'request_scheduled': False, 'last_normal_activity_id': None,
                'stop_activity_id': None, 'stop_activity_status': 'not_scheduled',
                'last_facts_operation_id': None, 'last_signal_rejection': None,
                'candidate_executor_stop_confirmed': None}

        def _capacity(self, value):
            assert workflow is not None
            if workflow.payload_converter().to_payloads_wrapper([value]).ByteSize() > _CYCLE_LIMIT:
                raise ApplicationError('Complete cycle Workflow payload exceeds 32 KiB; nothing was truncated',
                                       type='cycle_workflow_capacity_exceeded', non_retryable=True)


        @workflow.signal
        def request_stop(self, request):
            try:
                self._capacity(request)
                protocol.validate_cycle_activity_request(request, 'stop')
                if request['workflow_input'] != self._input:
                    raise ValueError('Stop signal differs from the complete original Workflow input')
            except ApplicationError:
                self._state['last_signal_rejection'] = 'signal_capacity_exceeded'
                return
            except (ValueError, KeyError, TypeError):
                self._state['last_signal_rejection'] = 'signal_identity_or_shape_rejected'
                return
            if self._stop_reason is None:
                self._stop_reason = request['reason']

        def _guard(self):
            assert workflow is not None
            info = workflow.info()
            if self._state['observation_count'] >= 256:
                self._stop_reason = self._stop_reason or 'ordinary_activity_limit'
            elif info.get_current_history_length() >= 8000 or info.get_current_history_size() >= 8 * 1024 * 1024:
                self._stop_reason = self._stop_reason or 'history_capacity_limit'
            elif self._work is not None and workflow.now() >= self._work:
                self._stop_reason = self._stop_reason or 'work_budget_exhausted'
            return self._stop_reason is None


        @staticmethod
        def _number(value):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError('Cycle budget requires a finite number')
            return value

        def _narrow_total(self, sample, scheduled):
            total = self._number(sample['total_remaining_seconds'])
            boot = sample['boot_id']
            if not isinstance(boot, str) or not boot or (self._boot is not None and boot != self._boot):
                raise ValueError('Cycle budget lost its original BOOT identity')
            deadline = scheduled + timedelta(seconds=total)
            self._total = min(self._total, deadline) if self._total is not None else deadline
            self._boot = boot


        def _consume_facts(self, facts, value, scheduled, ordinal):
            protocol._exact(facts, ('source_operation_id', 'budget', 'candidate', 'submission',
                'execution', 'runtime', 'native', 'request_outcome'), 'Cycle candidate facts')
            records = [value['inspection'], *value['operations']]
            if (not isinstance(facts['source_operation_id'], str)
                    or re.fullmatch('[a-f0-9]{32}', facts['source_operation_id']) is None
                    or not any(isinstance(item, dict) and item.get('operation_id') == facts['source_operation_id'] for item in records)):
                raise ValueError('Candidate facts have no original operation in this envelope')
            candidate = facts['candidate']
            protocol._exact(candidate, ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision',
                'current_project_matches', 'parent_stop_visible'), 'Cycle candidate projection')
            protocol._digest(candidate['manifest_sha256'])
            identity = {key: candidate[key] for key in ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision')}
            if (type(candidate['ordinal']) is not int or candidate['ordinal'] != ordinal
                    or not isinstance(candidate['experiment_id'], str) or not candidate['experiment_id']
                    or type(candidate['project_revision']) is not int or candidate['project_revision'] < 1
                    or candidate['current_project_matches'] is not True or candidate['parent_stop_visible'] is not False
                    or (self._candidate is not None and identity != self._candidate)):
                raise ValueError('Candidate identity, project or parent stop is not confirmed')
            submitted, execution, runtime, native = (facts[key] for key in ('submission', 'execution', 'runtime', 'native'))
            protocol._exact(submitted, ('state', 'intent_sha256', 'workflow_id', 'run_id',
                'attempt_saved', 'result_saved'), 'Candidate submission projection')
            if (submitted['state'] not in ('not_recorded', 'prepared', 'unknown', 'submitted', 'rejected')
                    or type(submitted['attempt_saved']) is not bool or type(submitted['result_saved']) is not bool
                    or not isinstance(submitted['workflow_id'], str) or not submitted['workflow_id']):
                raise ValueError('Candidate submission has no complete original identity')
            for key in ('intent_sha256', 'workflow_id', 'run_id'):
                previous = self._submission.get(key)
                current = submitted[key]
                if previous is not None and previous != current:
                    raise ValueError('Candidate submission original identity changed')
                if current is not None:
                    if not isinstance(current, str) or not current:
                        raise ValueError('Candidate submission identity is incomplete')
                    if key == 'intent_sha256':
                        protocol._digest(current)
            for key in ('attempt_saved', 'result_saved'):
                if self._submission.get(key) is True and submitted[key] is not True:
                    raise ValueError('Candidate submission lost an immutable checkpoint')
            if ((submitted['state'] == 'not_recorded' and (submitted['intent_sha256'] is not None
                    or submitted['run_id'] is not None or submitted['attempt_saved'] or submitted['result_saved']))
                    or (submitted['state'] != 'not_recorded' and submitted['intent_sha256'] is None)
                    or (submitted['state'] == 'submitted' and (not submitted['attempt_saved']
                        or not submitted['result_saved'] or submitted['run_id'] is None))):
                raise ValueError('Candidate submission state conflicts with its checkpoints')
            protocol._exact(execution, ('state', 'request_sha256', 'record_sha256', 'reap_record_observed',
                'durable_stop_confirmed', 'executor_stop_confirmed'), 'Candidate execution projection')
            if not isinstance(execution['record_sha256'], dict) or execution['state'] not in (
                    'unknown', 'not_requested', 'requested', 'launch_consumed', 'attempted', 'acknowledged', 'stop_observed', 'stopped'):
                raise ValueError('Candidate execution projection is incomplete')
            for key, digest in execution['record_sha256'].items():
                if key not in ('request', 'launch', 'attempt', 'ack', 'stopped'):
                    raise ValueError('Unknown candidate execution record')
                protocol._digest(digest)
            if any(execution['record_sha256'].get(key) != digest for key, digest in self._records.items()):
                raise ValueError('Candidate execution lost an original immutable record')
            if (execution['request_sha256'] != execution['record_sha256'].get('request')
                    or (execution['state'] == 'not_requested' and execution['record_sha256'])):
                raise ValueError('Candidate request differs from its original execution chain')
            for key in ('reap_record_observed', 'durable_stop_confirmed', 'executor_stop_confirmed'):
                if execution[key] is not None and type(execution[key]) is not bool:
                    raise ValueError('Candidate execution stop fact is not typed')
            protocol._exact(runtime, ('state', 'workflow_id', 'run_id', 'temporal_status', 'terminal',
                'phase', 'binding', 'job_id'), 'Candidate runtime projection')
            protocol._exact(native, ('state', 'job_id'), 'Candidate native projection')
            if (runtime['state'] not in ('not_queried', 'queried', 'unconfirmed', 'not_found')
                    or native['state'] not in ('not_queried', 'unconfirmed', 'QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'SCREEN_COMPLETED', 'SCREEN_REJECTED')):
                raise ValueError('Unsupported candidate runtime or native state')
            if runtime['state'] == 'queried':
                if (runtime['workflow_id'] != submitted['workflow_id'] or runtime['run_id'] != submitted['run_id']
                        or submitted['state'] != 'submitted' or type(runtime['terminal']) is not bool):
                    raise ValueError('Candidate runtime differs from the fixed submitted run')
                binding = runtime['binding']
                if binding is not None:
                    protocol._exact(binding, ('experiment_id', 'manifest_sha', 'candidate_sha', 'baseline_sha'), 'Candidate Binding')
                    if (binding['experiment_id'] != candidate['experiment_id'] or binding['manifest_sha'] != candidate['manifest_sha256']
                            or (self._binding is not None and binding != self._binding)):
                        raise ValueError('Candidate runtime Binding changed')
                    for key in ('candidate_sha', 'baseline_sha'):
                        if not isinstance(binding[key], str) or re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}', binding[key]) is None:
                            raise ValueError('Candidate Binding requires full Git object IDs')
                    self._binding = binding
            if runtime['job_id'] is not None and native['job_id'] is not None and runtime['job_id'] != native['job_id']:
                raise ValueError('Candidate runtime and native job differ')
            for job in (runtime['job_id'] if runtime['state'] == 'queried' else None,
                        native['job_id'] if native['state'] not in ('not_queried', 'unconfirmed') else None):
                if job is not None:
                    if not isinstance(job, str) or not job or (self._job is not None and job != self._job):
                        raise ValueError('Candidate lost its original job identity')
                    self._job = job
            budget = facts['budget']
            protocol._exact(budget, ('state', 'work_remaining_seconds', 'total_remaining_seconds',
                'control_timeout_seconds', 'boot_id', 'boottime_ns', 'observed_at'), 'Candidate budget projection')
            work = self._number(budget['work_remaining_seconds'])
            control = self._number(budget['control_timeout_seconds'])
            if (budget['state'] not in ('valid', 'exhausted') or control <= 0
                    or (self._control is not None and control != self._control)):
                raise ValueError('Candidate budget is not its original valid policy')
            self._narrow_total(budget, scheduled)
            deadline = scheduled + timedelta(seconds=work)
            self._work = min(self._work, deadline) if self._work is not None else deadline
            self._control, self._candidate, self._submission = control, identity, submitted
            self._records = execution['record_sha256']
            self._existing_execution |= bool(self._records) or execution['state'] not in ('unknown', 'not_requested')
            self._state.update(last_facts_operation_id=facts['source_operation_id'],
                candidate_executor_stop_confirmed=execution['executor_stop_confirmed'])
            return facts

        def _next(self, facts, observed):
            if not self._guard():
                return None
            candidate, submitted, execution, runtime, native = (facts[key] for key in
                ('candidate', 'submission', 'execution', 'runtime', 'native'))
            if (submitted['state'] == 'rejected' or execution['state'] == 'unknown'
                    or runtime['state'] == 'not_found' or native['state'] in ('FAILED', 'CANCELLED')
                    or (runtime['state'] == 'queried' and (runtime['phase'] in (
                        'GATE_FAILED', 'NEEDS_RECONCILIATION', 'CANCELLED', 'CANCEL_UNCONFIRMED', 'FAILED')
                        or (runtime['terminal'] and runtime['phase'] not in ('RELEASE_EXPIRED', 'INTEGRATION_TASK_CREATED'))))):
                self._stop_reason = 'candidate_needs_reconciliation'
                return None
            same_job = (isinstance(runtime['job_id'], str) and bool(runtime['job_id'])
                        and native['job_id'] == runtime['job_id'])
            if (observed and submitted['state'] == 'submitted' and runtime['state'] == 'queried'
                    and runtime['binding'] is not None and same_job and native['state'] == 'SUCCEEDED'
                    and execution['durable_stop_confirmed'] is True and execution['executor_stop_confirmed'] is True
                    and ((runtime['phase'] == 'AWAITING_RELEASE' and runtime['terminal'] is False)
                        or (runtime['phase'] in ('RELEASE_EXPIRED', 'INTEGRATION_TASK_CREATED') and runtime['terminal'] is True))):
                self._state.update(phase='FIRST_ROUND_OBSERVED', outcome='full_round_ready_for_collection')
                return None
            positive = (observed and facts['budget']['state'] == 'valid'
                        and candidate['current_project_matches'] is True and candidate['parent_stop_visible'] is False)
            if submitted['state'] == 'not_recorded':
                if positive and not self._state['start_scheduled'] and not self._existing_execution:
                    return 'start'
                self._stop_reason = self._stop_reason or 'submission_not_confirmed'
                return None
            if submitted['state'] in ('prepared', 'unknown'):
                if submitted['attempt_saved'] and not self._reconciled:
                    return 'reconcile'
                self._stop_reason = 'submission_not_confirmed'
                return None
            self._state['phase'] = 'OBSERVING_EXECUTION' if self._existing_execution or self._state['request_scheduled'] else 'WAITING_FOR_QUEUED'
            if (positive and not self._existing_execution and not self._state['request_scheduled']
                    and execution['state'] == 'not_requested' and runtime['state'] == 'queried'
                    and runtime['terminal'] is False and runtime['phase'] == 'QUEUED'
                    and runtime['binding'] is not None and native['state'] == 'QUEUED' and same_job):
                return 'request-execution-or-observe'
            return 'observe-candidate'


    @workflow.defn(name='TrainingCycleWorkflow')
    class SelectionWorkflow(_CycleWorkflowBase):
        """Consume the born selection; history owns each round's three opportunities."""

        @workflow.init
        def __init__(self, original: dict):
            super().__init__(original)
            self._input_protocol = 'ergora-training-cycle'
            self._activity_names = protocol.CYCLE_ACTIVITY_NAMES
            self._normal_queue = protocol.CYCLE_TASK_QUEUE
            self._stop_queue = protocol.CYCLE_STOP_TASK_QUEUE
            self._envelope_schema = 4
            self._envelope_protocol = 'ergora-training-cycle-activity'
            self._status_schema = 3
            self._status_protocol = 'ergora-training-cycle-workflow'
            self._ordinal, self._confirmed = 0, 0
            self._bounded = False
            self._sequence = self._executed = self._skipped = self._promising = 0
            self._selection = self._prefix = self._predecessor = None
            self._project_revision = self._registration_sha256 = None
            self._advanced = False
            self._local_search = None
            self._state.update(collect_scheduled=False, total_observation_count=0)

        @workflow.query
        def status(self) -> dict:
            assert workflow is not None
            info = workflow.info()
            value = {'schema_version': self._status_schema, 'protocol': self._status_protocol,
                'workflow_id': info.workflow_id, 'run_id': info.run_id,
                'input_sha256': self._input.get('input_sha256'),
                'authorization_sha256': self._input.get('authorization_sha256'),
                'ordinal': self._ordinal, 'selection_count': self._selection['count'] if self._selection else None,
                'confirmed_rounds': self._confirmed, 'prefix': self._prefix, **self._state,
                **({'execution_scope': protocol.D_SCOPE, 'sequence_trials': self._sequence,
                    'executed_trials': self._executed, 'skipped_trials': self._skipped, 'promising_count': self._promising,
                    'verified_gain_count': 0, 'full_accepted_count': 0} if self._bounded else {}),
                'stop_durable': None, 'admission_drained': None, 'executor_stop_confirmed': None}
            if self._local_search is not None:
                value['search'] = self._local_search
                value.update({key: self._local_search[key] for key in ('selection_count', 'sequence_trials',
                    'executed_trials', 'skipped_trials', 'promising_count', 'verified_gain_count', 'full_accepted_count', 'prefix')})
                value['stop_durable'] = self._local_search['local_stop']['stop_durable']
                value['admission_drained'] = self._local_search['local_stop']['admission_drained']
                value['executor_stop_confirmed'] = self._local_search['coverage']['executor_stop_confirmed']
            self._capacity(value)
            return value

        @workflow.signal
        def request_stop(self, request):
            super().request_stop(request)

        async def _ordinary(self, action, *, cold=False):
            assert workflow is not None
            if not self._guard():
                return None, None
            scheduled = workflow.now()
            if cold:
                seconds = 10
            else:
                assert self._work is not None and self._control is not None
                seconds = min((self._work - scheduled).total_seconds(), self._control)
            if seconds <= 0:
                self._stop_reason = 'work_budget_exhausted'
                return None, None
            request = {'workflow_input': self._input, 'ordinal': self._ordinal, 'predecessor': self._predecessor}
            self._capacity(request)
            self._state['observation_count'] += 1
            self._state['total_observation_count'] += 1
            ident = 'candidate-' + str(self._ordinal) + '-' + (
                'collect' if action == 'collect-round' else str(self._state['observation_count']))
            self._state['last_normal_activity_id'] = ident
            if action == 'start':
                self._state.update(start_scheduled=True, phase='STARTING')
            elif action == 'reconcile':
                self._reconciled = True
                self._state['phase'] = 'RECONCILING'
            elif action == 'request-execution-or-observe':
                self._state.update(request_scheduled=True, phase='REQUESTING')
            elif action == 'collect-round':
                self._state.update(collect_scheduled=True, phase='COLLECTING_ROUND')
            elif action == 'reconcile-round':
                self._state['phase'] = 'RECONCILING_ROUND'
            self._normal = workflow.start_activity(self._activity_names[action], request,
                activity_id=ident, task_queue=self._normal_queue,
                schedule_to_close_timeout=timedelta(seconds=seconds),
                start_to_close_timeout=timedelta(seconds=seconds), retry_policy=RetryPolicy(maximum_attempts=1),
                cancellation_type=workflow.ActivityCancellationType.TRY_CANCEL)
            self._normal.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            await workflow.wait_condition(lambda: self._normal.done() or (not cold and self._stop_reason is not None))
            if not self._normal.done():
                return None, scheduled
            try:
                return self._normal.result(), scheduled
            except ActivityError as error:
                cause = error.cause
                if isinstance(cause, ApplicationError) and getattr(cause, 'type', None) in (
                        'cycle_activity_request_rejected', 'cycle_activity_capacity_exceeded'):
                    self._stop_reason = self._stop_reason or 'activity_rejected'
                return None, scheduled

        def _consume(self, value, action, scheduled):
            assert workflow is not None
            self._capacity(value)
            protocol._exact(value, ('schema_version', 'protocol', 'action', 'status', 'workflow_input',
                'controller', 'observation', 'inspection', 'operations', 'runtime_status', 'facts',
                *(('search',) if action == 'stop' and 'search' in value else ())), 'Cycle envelope')
            if (type(value['schema_version']) is not int or value['schema_version'] != self._envelope_schema
                    or value['protocol'] != self._envelope_protocol or value['action'] != action
                    or value['status'] not in ('observed', 'unknown') or value['workflow_input'] != self._input):
                raise ValueError('Cycle activity lost its complete original wire or input')
            controller = value['controller']
            protocol._exact(controller, ('workflow_id', 'run_id', 'intent_sha256'), 'Cycle controller projection')
            info = workflow.info()
            protocol._digest(controller['intent_sha256'])
            if (controller['workflow_id'] != info.workflow_id or controller['run_id'] != info.run_id
                    or (self._controller is not None and controller != self._controller)):
                raise ValueError('Cycle activity lost its original controller run')
            self._controller = controller
            observation = value['observation']
            protocol._exact(observation, ('total_remaining_seconds', 'boot_id', 'boottime_ns', 'observed_at'),
                            'Cycle budget observation')
            self._narrow_total(observation, scheduled)
            if action == 'stop' and value['facts'] is not None:
                raise ValueError('Stop observations cannot assert candidate acceptance')
            if action == 'stop' and value.get('search') is not None:
                search = protocol.validate_search_stop_projection(value['search'], self._input)
                source = next((record for record in value['operations'] if record.get('operation_id') == search['source_operation_id']), None)
                if (value['status'] != 'observed' or source is None or source.get('mode') != 'drain'
                        or source.get('operation_stopped') is not True or type(source.get('supervisor_returncode')) is not int
                        or source.get('supervisor_returncode') != 0
                        or (self._selection is not None and (not self._bounded or search['selection_count'] != self._selection['count']))):
                    raise ValueError('Local search termination has no completed original D drain observation')
                self._bounded, self._local_search = True, search
                if search['status'] in ('partial', 'screen_search_completed'):
                    self._state['outcome'] = search['status']
            if value['facts'] is None:
                if value['status'] != 'unknown' and action != 'stop':
                    raise ValueError('An observed ordinary activity requires complete facts')
                return None
            if action == 'stop':
                raise ValueError('Stop observations cannot assert candidate acceptance')
            facts = value['facts']
            base = ('source_operation_id', 'budget', 'candidate', 'submission', 'execution', 'runtime', 'native', 'request_outcome')
            protocol._exact(facts, (*base, 'selection', 'measurement'), 'Candidate facts')
            if not isinstance(value['operations'], list):
                raise ValueError('Cycle activity requires its complete operation records')
            source_record = None
            for record in [value['inspection'], *value['operations']]:
                protocol._exact(record, ('operation_id', 'mode', 'ordinal', 'operation_stopped',
                    'supervisor_returncode', 'result'), 'Cycle operation projection')
                if (not isinstance(record['operation_id'], str) or re.fullmatch('[a-f0-9]{32}', record['operation_id']) is None
                        or type(record['operation_stopped']) is not bool
                        or (record['supervisor_returncode'] is not None and type(record['supervisor_returncode']) is not int)):
                    raise ValueError('Cycle operation projection lost its original identity or stop observation')
                result = record['result']
                if not isinstance(result, dict) or set(result) not in ({'ref'}, {'inline'}):
                    raise ValueError('Cycle operation result must retain its complete original reference or inline value')
                if 'inline' in result and not isinstance(result['inline'], dict):
                    raise ValueError('Inline operation result requires its complete object')
                if 'ref' in result:
                    ref = result['ref']
                    protocol._exact(ref, ('file', 'bytes', 'sha256'), 'Cycle stdout reference')
                    if ref['file'] != 'helper/stdout.txt' or type(ref['bytes']) is not int or not 0 < ref['bytes'] <= _CYCLE_LIMIT:
                        raise ValueError('Cycle stdout reference differs from its original bounded result')
                    protocol._digest(ref['sha256'])
                if record['operation_id'] == facts['source_operation_id']:
                    source_record = record
            modes = {'start': ('observe-candidate',), 'reconcile': ('observe-candidate',),
                'request-execution-or-observe': ('request-execution-candidate', 'observe-candidate'),
                'observe-candidate': ('observe-candidate',), 'collect-round': ('collect-round', 'reconcile-round'),
                'reconcile-round': ('reconcile-round',)}[action]
            if (source_record is None or source_record['mode'] not in modes
                    or type(source_record['ordinal']) is not int or source_record['ordinal'] != self._ordinal
                    or source_record['operation_stopped'] is not True or source_record['supervisor_returncode'] != 0):
                raise ValueError('Cycle facts have no matching completed original round operation')
            selection = facts['selection']
            bounded = selection.get('execution_scope') == protocol.D_SCOPE
            protocol._exact(selection, ('count', 'common_sha256', 'measurement_sources_sha256',
                *(('execution_scope',) if bounded else ())), 'Cycle selection')
            if self._selection is not None and bounded != self._bounded:
                raise ValueError('Cycle changed its immutable execution scope')
            if type(selection['count']) is not int or not self._ordinal < selection['count'] <= 32:
                raise ValueError('Cycle selection lost its original complete count')
            for key in ('common_sha256', 'measurement_sources_sha256'):
                protocol._digest(selection[key])
            if self._selection is not None and self._selection != selection:
                raise ValueError('Cycle selection changed across observations or rounds')
            if self._project_revision is not None and facts['candidate']['project_revision'] != self._project_revision:
                raise ValueError('Cycle candidate changed the original project revision')
            measurement = facts['measurement']
            protocol._exact(measurement, ('measurement_state', 'index_state', 'continuation_ready', 'prefix', 'acceptance',
                *(('trial',) if bounded else ())),
                            'Cycle measurement')
            if (measurement['measurement_state'] not in (('pending', 'skipped', 'trial_completed', 'unknown') if bounded else
                    ('pending', 'accepted', 'rejected', 'unknown'))
                    or measurement['index_state'] not in ('absent', 'published_unconfirmed', 'durable', 'unknown')
                    or type(measurement['continuation_ready']) is not bool
                    or facts['request_outcome'] not in ('not_attempted', 'requested', 'unconfirmed', 'existing_only')):
                raise ValueError('Cycle measurement or request outcome is not typed')
            if measurement['prefix'] is not None:
                (protocol.validate_trial_prefix if bounded else protocol.validate_round_prefix)(measurement['prefix'])
            if measurement['acceptance'] is not None:
                (protocol.validate_trial_entry if bounded else protocol.validate_round_acceptance)(measurement['acceptance'])
            self._consume_facts({key: facts[key] for key in base}, value, scheduled, self._ordinal)
            self._selection = selection
            self._bounded = bounded
            self._project_revision = facts['candidate']['project_revision']
            ready = measurement['continuation_ready']
            if bounded and not ready and measurement['trial'] is not None:
                raise ValueError('An unconfirmed trial cannot claim a typed completion verdict')
            if bounded and ready:
                if not self._guard():
                    return facts
                prefix, entry = measurement['prefix'], measurement['acceptance']
                verdict = measurement['trial']
                protocol.validate_trial_verdict(verdict)
                if verdict['kind'] != entry['kind']:
                    raise ValueError('Typed trial verdict changed its original completion kind')
                protocol.validate_round_predecessor({'prefix': prefix, 'acceptance': entry}, self._ordinal + 1)
                root = PurePath(self._input['control_home']) / 'training-cycles' / self._input['project'] / self._input['cycle_id']
                if (action not in protocol.CYCLE_MEASUREMENT_MODES or value['status'] != 'observed'
                        or measurement['measurement_state'] != 'trial_completed' or measurement['index_state'] != 'durable'
                        or not self._state['collect_scheduled'] or prefix['path'] != str(root / 'controller/trials' / str(self._ordinal) / 'trials.json')
                        or entry['predecessor_sha256'] != (self._predecessor['acceptance']['sha256'] if self._predecessor else None)):
                    raise ValueError('Bounded completion differs from its unique collect opportunity and original prefix')
                if entry['kind'] == 'executed':
                    sources = entry['sources']
                    if (sources['workflow_id'] != facts['submission']['workflow_id'] or sources['run_id'] != facts['submission']['run_id']
                            or sources['intent_sha256'] != facts['submission']['intent_sha256']
                            or sources['managed'] != facts['execution']['record_sha256']
                            or sources['native_binding'] != facts['runtime']['binding'] or sources['job_id'] != facts['native']['job_id']
                            or facts['native']['state'] not in ('SCREEN_COMPLETED', 'SCREEN_REJECTED')
                            or facts['runtime']['phase'] != facts['native']['state'] or verdict['state'] != facts['native']['state']
                            or facts['runtime']['terminal'] is not True
                            or facts['execution']['durable_stop_confirmed'] is not True
                            or facts['execution']['executor_stop_confirmed'] is not True):
                        raise ValueError('Bounded executed completion lost original typed screen, run or actual cleanup')
                    self._executed += 1
                    self._promising += int(verdict['performance_state'] == 'promising')
                else:
                    if (facts['submission']['attempt_saved'] or facts['submission']['result_saved']
                            or facts['execution']['record_sha256'] or facts['runtime']['state'] != 'not_queried'
                            or facts['native']['state'] != 'not_queried' or facts['request_outcome'] != 'not_attempted'):
                        raise ValueError('Skipped logical trial cannot claim any current execution effects')
                    self._skipped += 1
                self._sequence += 1
                self._prefix = prefix
                if LoopNode(selection['count']).decide(self._sequence, stopped=False, repeat=True) == 'max_rounds':
                    self._state.update(phase='CYCLE_OBSERVED', outcome='screen_search_completed')
                else:
                    self._predecessor = {'prefix': prefix, 'acceptance': entry}
                    self._ordinal += 1
                    self._candidate = self._binding = self._job = None
                    self._submission, self._records = {}, {}
                    self._existing_execution = self._reconciled = False
                    self._state.update(observation_count=0, start_scheduled=False, request_scheduled=False,
                        collect_scheduled=False, last_normal_activity_id=None, last_facts_operation_id=None,
                        candidate_executor_stop_confirmed=None, phase='OBSERVING_EXECUTION')
                    self._advanced = True
                return facts
            if ready:
                prefix, acceptance = measurement['prefix'], measurement['acceptance']
                protocol.validate_round_predecessor({'prefix': prefix, 'acceptance': acceptance}, self._ordinal + 1)
                root = PurePath(self._input['control_home'])
                expected_directory = str(root / 'training-cycles' / self._input['project'] / self._input['cycle_id'] / 'controller/rounds' / str(self._ordinal))
                expected_observation = str(root / 'operations/training-cycles' / facts['source_operation_id'] / 'helper/observation.json')
                candidate, submitted, execution, runtime, native = (facts[key] for key in
                    ('candidate', 'submission', 'execution', 'runtime', 'native'))
                accepted_runtime = acceptance['runtime']
                terminal = runtime['terminal'] is True
                if (action not in protocol.CYCLE_MEASUREMENT_MODES or value['status'] != 'observed'
                        or measurement['measurement_state'] != 'accepted' or measurement['index_state'] != 'durable'
                        or not self._state['collect_scheduled'] or prefix['directory'] != expected_directory
                        or (self._prefix is not None and prefix['initial_anchor_sha256'] != self._prefix['initial_anchor_sha256'])
                        or (self._registration_sha256 is not None and acceptance['candidate']['registration_sha256'] != self._registration_sha256)
                        or acceptance['observation']['path'] != expected_observation
                        or acceptance['source_operation_id'] != facts['source_operation_id']
                        or any(acceptance['candidate'][key] != candidate[key] for key in
                            ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision'))
                        or any(acceptance['submission'][key] != submitted[key] for key in ('intent_sha256', 'workflow_id', 'run_id'))
                        or submitted['state'] != 'submitted' or acceptance['execution']['record_sha256'] != execution['record_sha256']
                        or execution['durable_stop_confirmed'] is not True or execution['executor_stop_confirmed'] is not True
                        or runtime['state'] != 'queried' or runtime['binding'] is None
                        or runtime['job_id'] is None or native != {'state': 'SUCCEEDED', 'job_id': runtime['job_id']}
                        or accepted_runtime['namespace'] != info.namespace or accepted_runtime['job_id'] != runtime['job_id']
                        or accepted_runtime['phase'] != runtime['phase']
                        or accepted_runtime['kind'] != ('outcome' if terminal else 'status')
                        or runtime['temporal_status'] != ('COMPLETED' if terminal else 'RUNNING')
                        or accepted_runtime['binding_sha256'] != protocol.CycleAdmission._sha(runtime['binding'])
                        or accepted_runtime['memo_sha256'] != submitted['intent_sha256']
                        or (accepted_runtime['kind'] == 'status' and accepted_runtime['evidence_sha'] != acceptance['evidence']['evidence_sha256'])
                        or any(acceptance[key] != selection[key] for key in ('common_sha256', 'measurement_sources_sha256'))):
                    raise ValueError('Round acceptance differs from the complete current candidate facts')
                if not self._guard():
                    return facts
                self._prefix, self._confirmed = prefix, self._ordinal + 1
                self._registration_sha256 = acceptance['candidate']['registration_sha256']
                if LoopNode(selection['count']).decide(self._confirmed, stopped=False, repeat=True) == 'max_rounds':
                    self._state.update(phase='CYCLE_OBSERVED', outcome='selected_rounds_observed')
                else:
                    self._predecessor = {'prefix': prefix, 'acceptance': acceptance}
                    self._ordinal += 1
                    self._candidate = self._binding = self._job = None
                    self._submission, self._records = {}, {}
                    self._existing_execution = self._reconciled = False
                    self._state.update(observation_count=0, start_scheduled=False, request_scheduled=False,
                        collect_scheduled=False, last_normal_activity_id=None, last_facts_operation_id=None,
                        candidate_executor_stop_confirmed=None, phase='OBSERVING_EXECUTION')
                    self._advanced = True
            elif measurement['acceptance'] is not None:
                raise ValueError('Unconfirmed measurement cannot carry an acceptance')
            elif measurement['measurement_state'] == 'rejected':
                self._stop_reason = 'measurement_rejected'
            return facts

        def _next(self, facts, observed):
            if self._advanced:
                self._advanced = False
                return 'observe-candidate'
            if self._state['outcome'] in ('selected_rounds_observed', 'screen_search_completed'):
                return None
            if self._state['collect_scheduled']:
                return 'reconcile-round' if self._guard() else None
            if self._bounded:
                measurement = facts['measurement']
                if measurement['measurement_state'] == 'skipped':
                    return 'collect-round' if observed else 'observe-candidate'
                runtime, native, execution = (facts[key] for key in ('runtime', 'native', 'execution'))
                if (observed and native['state'] in ('SCREEN_COMPLETED', 'SCREEN_REJECTED')
                        and runtime['state'] == 'queried' and runtime['phase'] == native['state']
                        and runtime['terminal'] is True and runtime['job_id'] == native['job_id']
                        and execution['durable_stop_confirmed'] is True and execution['executor_stop_confirmed'] is True):
                    return 'collect-round'
            action = super()._next(facts, observed)
            if self._state['outcome'] == 'full_round_ready_for_collection':
                self._state.update(outcome=None, phase='COLLECTING_ROUND')
                return 'collect-round'
            return action

        async def _stop(self):
            assert workflow is not None
            self._state.update(phase='STOPPING', outcome='needs_reconciliation')
            if self._normal is not None and not self._normal.done():
                self._normal.cancel()
            scheduled = workflow.now()
            seconds = (self._total - scheduled).total_seconds() if self._total is not None else 0
            if seconds <= 0:
                self._state.update(phase='NEEDS_RECONCILIATION', stop_activity_status='budget_unconfirmed_or_exhausted')
                return
            request = {'workflow_input': self._input, 'reason': self._stop_reason}
            self._capacity(request)
            self._state.update(stop_activity_id='cycle-stop', stop_activity_status='scheduled')
            self._stop_handle = workflow.start_activity(self._activity_names['stop'], request,
                activity_id='cycle-stop', task_queue=self._stop_queue,
                schedule_to_close_timeout=timedelta(seconds=seconds), start_to_close_timeout=timedelta(seconds=seconds),
                retry_policy=RetryPolicy(maximum_attempts=1),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED)
            while True:
                try:
                    result = await asyncio.shield(self._stop_handle)
                    self._state['stop_activity_status'] = 'returned'
                    self._consume(result, 'stop', scheduled)
                    break
                except asyncio.CancelledError:
                    self._cancelled = True
                except ActivityError:
                    self._state['stop_activity_status'] = 'failed'
                    break
                except (ValueError, KeyError, TypeError, OverflowError, ApplicationError):
                    self._state['stop_activity_status'] = 'observation_rejected'
                    break
            self._state['phase'] = ('PARTIAL' if self._state['outcome'] == 'partial' else
                'CYCLE_OBSERVED' if self._state['outcome'] == 'screen_search_completed' else 'NEEDS_RECONCILIATION')

        @workflow.run
        async def run(self, original: dict) -> dict:
            try:
                protocol.validate_cycle_activity_request({'workflow_input': original, 'ordinal': 0, 'predecessor': None},
                                                         'observe-candidate')
                if original['protocol'] != self._input_protocol:
                    raise ValueError('Finite Workflow requires its original born input protocol')
                self._capacity(original)
            except (ValueError, KeyError, TypeError) as error:
                raise ApplicationError(str(error), type='cycle_workflow_input_rejected', non_retryable=True) from error
            async def measured_round(round_number):
                ordinal = round_number - 1
                cold = ordinal == 0
                action = 'observe-candidate'
                while self._ordinal == ordinal and self._guard():
                    value, scheduled = await self._ordinary(action, cold=cold)
                    if value is not None:
                        facts = self._consume(value, action, scheduled)
                        action = self._next(facts, value['status'] == 'observed') if facts is not None else (
                            'reconcile-round' if self._state['collect_scheduled'] else 'observe-candidate')
                    else:
                        action = 'reconcile-round' if self._state['collect_scheduled'] else 'observe-candidate'
                    if self._state['outcome'] in ('selected_rounds_observed', 'screen_search_completed'):
                        return False, None
                    if cold and self._work is None:
                        self._stop_reason = self._stop_reason or 'cold_budget_unconfirmed'
                    cold = False
                    if not self._guard():
                        return False, None
                    if action in ('observe-candidate', 'reconcile-round'):
                        assert workflow is not None and self._work is not None
                        with suppress(TimeoutError):
                            await workflow.wait_condition(lambda: self._stop_reason is not None,
                                timeout=timedelta(seconds=min(1, (self._work - workflow.now()).total_seconds())))
                return self._ordinal == ordinal + 1, None

            try:
                await LoopNode(32).run_rounds(measured_round, stopped=lambda: not self._guard())
                if self._state['outcome'] in ('selected_rounds_observed', 'screen_search_completed'):
                    return self.status()
            except asyncio.CancelledError:
                self._cancelled = True
                self._stop_reason = self._stop_reason or 'workflow_cancelled'
            except ApplicationError:
                self._stop_reason = self._stop_reason or 'workflow_payload_rejected'
            except (ValueError, KeyError, TypeError, OverflowError):
                self._stop_reason = self._stop_reason or 'activity_observation_rejected'
            await self._stop()
            if self._cancelled:
                raise asyncio.CancelledError()
            return self.status()
else:
    _CycleWorkflowBase = None  # type: ignore[assignment]
    SelectionWorkflow = None  # type: ignore[assignment]
