"""Controller dispatch, candidate start operations, and isolated cycle-operation CLI."""

import asyncio
import hashlib
import json
import os
import signal
import sys
import time
from datetime import timedelta
from pathlib import Path

import ergora.native.resources as native_resources
import ergora.training.cycles as training_cycles
import ergora.training.execution_protocol as protocol
import ergora.training.runtime.evidence as execution_evidence
from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record
from ergora.storage.state import State, file_lock, now
from ergora.training.cycles import _CycleCapacityError
from ergora.training.runtime.budget import BudgetedStart
from ergora.training.runtime.context import _select_cycle_project
from ergora.training.runtime.submission import _Submission

from .common import (
    _CYCLE_LIMIT,
    _activity_active,
    _activity_binding,
    _cycle_capacity,
    _cycle_snapshot,
    _cycle_submission,
    _cycle_target,
    _round_previous,
    _RoundRetentionError,
    resolve,
)
from .rounds import (
    _execution_candidate_operation,
    _round_operation,
    _trial_operation,
)


def _candidate_operation(payload: dict, plan: dict, admission, active) -> dict:
    """Keep all candidate files, locks and SDK calls within the original H."""
    import ergora.training.application as training

    identity, context = payload['identity'], payload['start_context']
    activity = payload.get('activity_context')
    mode = identity['mode']
    if mode == 'prepare-candidate' and activity is not None:
        if activity['activity_source']['attempt'] > 1:
            raise ValueError('Retried SDK start may only reconcile existing records')
        authentication = asyncio.run(_dispatch_controller(payload, plan, admission, active))
        if authentication.get('temporal_status') != 'RUNNING':
            raise ValueError('Original controller is not authenticated RUNNING; no new offer is admitted')
    resolve('_select_cycle_project', _select_cycle_project)(admission.authorization, plan['project'])
    mode = identity['mode']
    if mode in protocol.CYCLE_START_MODES:
        protocol.cycle_start_source(payload)
    operation, intent = resolve('_cycle_submission', _cycle_submission)(plan, admission, identity['ordinal'])
    if intent is not None and intent['budget']['controller'] != context['controller']:
        raise ValueError('Candidate operation differs from its complete original controller binding')
    if (admission.authorization['schema_version'] == 5 and mode in protocol.CYCLE_START_MODES
            and (mode != 'prepare-candidate' or intent is None)):
        resolve('_round_previous', _round_previous)(payload, plan, admission, active)
    if mode == 'prepare-candidate':
        if plan['definition']['execution_scope'] == protocol.D_SCOPE:
            training_cycles._live_materials(resolve('State', State)(Path(identity['control_home'])), plan, admission.directory)
            failure = next((item for item in plan['definition']['historical_failures']
                if item['ordinal'] == identity['ordinal']), None)
            if failure is not None:
                selected = plan['admissions'][identity['ordinal']]
                operation = _Submission({'project': plan['project'], 'control_home': identity['control_home'],
                    'experiment_id': selected['experiment_id'],
                    'timeout': plan['definition']['budget']['control_timeout_seconds'], 'cycle_operation': payload})
                historical = {key: failure[key] for key in ('observation', 'diagnostics', 'cleanup')}
                return operation.skip(plan, admission.authorization, identity['ordinal'], historical)
        selected = plan['definition']['candidates'][identity['ordinal']]
        protocol.cycle_cpu_context(payload, capture=True)
        selector = {'cycle_id': identity['cycle_id'], 'authorization_sha256': identity['authorization_sha256'],
                    'controller': context['controller']}
        active()
        project, prepared = training._prepare_submission(resolve('State', State)(Path(identity['control_home'])), identity['project'],
            selected['experiment_id'], admission.authorization['project_revision'], selected['manifest_sha256'],
            'prepare', 'manifest_sha256', plan['definition']['budget']['control_timeout_seconds'],
            budget=selector, cycle_operation=payload)
        active()
        operation = _Submission({'project': project, 'control_home': identity['control_home'],
            'experiment_id': selected['experiment_id'], 'timeout': plan['definition']['budget']['control_timeout_seconds']})
        intent = operation.load()
        if not prepared['created']:
            return {'status': 'observed', 'submission': operation.status(intent)}
        # The immutable intent is the only offer. Losing any later reply never
        # grants another launch, even if this synchronization fails.
        protocol.sync_directories(operation.path('.intent.json').parent, operation.root)
        if admission.authorization['schema_version'] == 5:
            resolve('_round_previous', _round_previous)(payload, plan, admission, active)
        active()
        if 'offer_failure' in prepared:
            return prepared['offer_failure']
        return {'status': 'new_offer', 'intent_sha256': operation.sha(intent),
                'submission': prepared['submission'], 'launch': prepared['launch']}
    if intent is None:
        return {'status': 'observed', 'submission': operation.status(None), 'owner': None}
    if mode == 'reconcile-candidate':
        with file_lock(operation.path('.lock'), blocking=False):
            submitted = operation.status(intent)
            if submitted['status'] not in ('submitted', 'rejected') and submitted['attempt_saved']:
                operation.payload['timeout'] = protocol.cycle_operation_remaining(payload)

                async def reconcile():
                    async with asyncio.timeout(operation.payload['timeout']):
                        return await operation.reconcile(intent)

                submitted = asyncio.run(reconcile())
            active()
            return {'status': 'observed', 'submission': submitted}
    if operation.sha(intent) != context['intent_sha256']:
        raise ValueError('Candidate operation lost its exact original training intent')
    budget = BudgetedStart(operation, intent)
    if mode == 'confirm-candidate':
        if admission.authorization['schema_version'] == 5:
            import fcntl

            owner_path = budget.path('owner.json')
            ready = decode_record(protocol.read_raw(admission.directory / 'ready.json'))
            owner_seen = False
            while True:
                active()
                if processes.identity(context['root_process']['pid']) != context['root_process']:
                    raise ValueError('Candidate root differs from its complete original process')
                if budget.path('final.json').exists():
                    raise ValueError('Original training budget owner is unconfirmed; do not restart or resend')
                try:
                    owner = budget.owner_record()
                except FileNotFoundError as error:
                    if owner_seen or error.filename != str(owner_path):
                        raise
                    # Publication may happen during these reads. The real
                    # binding/prepare checks intentionally do not pin None as
                    # this current candidate's future owner or grant readiness.
                    protocol._match(decode_record(protocol.read_raw(operation.path('.intent.json'), 16 * protocol.LIMIT)),
                        intent, 'Complete original current candidate intent')
                    admission.bind(intent, plan)
                    protocol._round_candidate_intent(intent, plan, admission, identity['ordinal'])
                    execution_evidence.authenticate_cycle_binding(budget.binding, plan, admission, ready)
                    protocol.cycle_start_source(payload)
                    observed = training_cycles._status(resolve('State', State)(Path(identity['control_home'])), plan,
                        admission.authorization, ready)
                    if observed['status'] != 'ready':
                        raise ValueError('Original training budget cannot start work: ' + observed['status']) from error
                else:
                    owner_seen = True
                    budget.require_active()
                    if ({key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')} != context['root_process']
                            or owner['context_sha256'] != operation.sha(budget.context())):
                        raise ValueError('Candidate root differs from its complete original owner or context')
                    # The record must already exist before probing the main
                    # lock; taking it earlier could defeat root's LOCK_NB birth.
                    with os.fdopen(protocol._fd(budget.path('lock')), 'rb') as lock:
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            pass
                        else:
                            raise ValueError('Original training budget owner is unconfirmed; do not restart or resend')
                    initializing = False
                    with os.fdopen(protocol._fd(budget.path('initializing.lock')), 'rb') as lock:
                        try:
                            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        except BlockingIOError:
                            initializing = True
                    if not initializing:
                        break
                active()
                if processes.identity(context['root_process']['pid']) != context['root_process']:
                    raise ValueError('Candidate root differs from its complete original process')
                time.sleep(max(0, min(.02, protocol.cycle_operation_remaining(payload))))
            # Both transient probes are closed before SDK/archive checks. The
            # original complete owner/source/context and window gates follow.
            resolve('_round_previous', _round_previous)(payload, plan, admission, active)
        budget.require_active(owner=True)
        owner = budget.owner_record()
        if ({key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')} != context['root_process']
                or owner['context_sha256'] != operation.sha(budget.context())):
            raise ValueError('Candidate root differs from its complete original owner or context')
        if admission.authorization['schema_version'] == 5:
            # Context/source reads may block after the preceding liveness check.
            budget.require_active(owner=True)
            protocol._match(budget.owner_record(), owner, 'Original confirmed candidate owner')
        active()
        return {'status': 'owner_confirmed', 'intent_sha256': operation.sha(intent), 'owner': owner}
    operation.payload.update(operation='dispatch', intent_sha256=context['intent_sha256'],
        timeout=plan['definition']['budget']['control_timeout_seconds'], cycle_operation=payload)

    async def dispatch():
        async with asyncio.timeout(protocol.cycle_operation_remaining(payload)):
            return await operation.run()

    submitted = asyncio.run(dispatch())
    active()
    return {'status': 'observed', 'submission': submitted}


async def _dispatch_controller(payload: dict, plan: dict, admission, active) -> dict:
    """SDK orchestration belongs to H; immutable claims belong to training_cycles."""
    from temporalio.api.common.v1 import Memo
    from temporalio.common import RetryPolicy, WorkflowIDConflictPolicy, WorkflowIDReusePolicy
    from temporalio.converter import WorkflowSerializationContext
    from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
    from temporalio.service import RPCError

    from ergora.training.runtime.status import (
        lookup_controller_submission,
        observe_controller_queue_polling,
        observe_controller_worker,
    )

    state = resolve('State', State)(Path(payload['identity']['control_home']))
    saved = admission.submission()
    intent = saved['intent']
    if intent is None:
        raise ValueError('Prepare the complete original controller intent before dispatch or reconciliation')

    def observation(value, *, status=None, **facts):
        return {**{key: item for key, item in value.items() if key != 'intent'},
            'submission_status': value['status'], 'status': status or value['status'], **facts}

    activity_context = payload.get('activity_context')
    if activity_context is not None:
        _activity_binding(payload, admission)
        if (activity_context['activity_source']['activity_type'] ==
                protocol.cycle_activity_names()['stop']
                and saved['run_id'] is not None):
            return observation(saved, runtime_status='local_binding')
    if saved['status'] == 'rejected':
        return observation(saved, runtime_status='not_queried')
    context = resolve('_select_cycle_project', _select_cycle_project)(admission.authorization, plan['project'])
    installation = Path(admission.authorization['execution']['installation'])
    from perf_temporal.connection import connect

    def remaining():
        active()
        return protocol.cycle_operation_remaining(payload)

    async def check_ready(check):
        while True:
            remaining()
            try:
                return check(state, admission)
            except training_cycles._ControllerNotReady as error:
                if not error.publication_pending:
                    raise
                await asyncio.sleep(min(.05, remaining(), error.observed['work_remaining_seconds']))

    try:
        async with asyncio.timeout(remaining()):
            client = await connect()
            if activity_context is not None and client.namespace != activity_context['service_namespace']:
                raise ValueError('Actual controller query namespace differs from its SDK activity service')

            memo_values = {protocol.CYCLE_MEMO_KEY: protocol.CycleAdmission._sha(intent)}
            converter = client.data_converter.with_context(WorkflowSerializationContext(
                namespace=client.namespace, workflow_id=intent['workflow_id']))

            async def capacity():
                await resolve('_cycle_capacity', _cycle_capacity)(intent['workflow_input'], converter)
                memo = Memo(fields={key: (await converter.encode([value]))[0]
                                    for key, value in memo_values.items()})
                if memo.ByteSize() > 2048:
                    raise _CycleCapacityError('Complete controller Memo exceeds 2 KiB')

            async def reconcile():
                current = admission.submission()
                if current['status'] == 'rejected' or not current['attempt_saved']:
                    return observation(current, runtime_status='not_queried')
                actual_run = activity_context['activity_source']['workflow_run_id'] if activity_context else current['run_id']
                found = await lookup_controller_submission(client, intent, run_id=actual_run, timeout=remaining())
                if found is None:
                    return observation(current, status='unknown', runtime_status='not_found')
                handle, description = found
                if activity_context is not None and (description.run_id != actual_run
                        or description.raw_description.workflow_execution_info.type.name != protocol.cycle_workflow_type(intent['protocol'])
                        or description.status.name == 'CONTINUED_AS_NEW'):
                    raise ValueError('Actual activity run or description type differs')
                current = training_cycles._record_controller(state, admission, run_id=description.run_id)
                active()
                facts = {'runtime_status': 'queried', 'temporal_status': description.status.name}
                if payload['identity']['mode'] == 'reconcile-controller':
                    field = 'worker_delivery'
                    try:
                        available = remaining()
                        # Leave the supervised process time to exit and deliver the original receipt.
                        window = min(2, available / 2, available - .5)
                        if window <= 0:
                            facts['worker_delivery'] = {
                                'status': 'unconfirmed', 'reason': 'Remaining inspection allowance needed for receipt delivery',
                            }
                        else:
                            async with asyncio.timeout(window):
                                facts['worker_delivery'] = await observe_controller_worker(
                                    handle, intent['task_queue'], timeout=window)
                                if facts['worker_delivery']['status'] == 'scheduled' and description.status.name == 'RUNNING':
                                    field = 'queue_polling'
                                    facts[field] = await observe_controller_queue_polling(
                                        client, intent['task_queue'], timeout=window)
                    except (RPCError, TimeoutError, ValueError) as error:
                        reason = ('Original Worker delivery evidence could not be verified' if field == 'worker_delivery'
                                  else 'Original Workflow Task Queue polling could not be observed')
                        facts[field] = {
                            'status': 'unconfirmed', 'reason': reason,
                        }
                        if isinstance(error, RPCError):
                            facts[field]['rpc_status'] = error.status.name
                return observation(current, **facts)

            if payload['identity']['mode'] in ('reconcile-controller', 'inspect-controller-activity') or saved['attempt_saved']:
                return await reconcile()
            with admission.permission():
                await check_ready(training_cycles._controller_ready)
                try:
                    found = await lookup_controller_submission(client, intent, run_id=None, timeout=remaining())
                except ValueError:
                    current = training_cycles._record_controller(state, admission, run_id=None, reason='lookup_rejected')
                else:
                    current = (training_cycles._record_controller(state, admission,
                        run_id=found[1].run_id, reason='preexisting_run') if found is not None else None)
                if current is not None:
                    return await reconcile() if current['attempt_saved'] and current['status'] == 'unknown' else observation(
                        current, runtime_status='queried')
                await capacity()
                remaining()
                if not await check_ready(training_cycles._claim_controller):
                    return await reconcile()
                # Claim/fsync, source reads and the original ready observation all consume this same window.
                native_resources.validate_installation(installation, training=True)
                context.registration()
                current = admission.submission()
                if current['status'] in ('submitted', 'rejected'):
                    return await reconcile()
                if not current['attempt_saved']:
                    raise ValueError('Original controller start attempt disappeared; do not dispatch again')
                await capacity()
                await check_ready(training_cycles._controller_ready)
                timeout = remaining()
                try:
                    handle = await client.start_workflow(protocol.cycle_workflow_type(intent['protocol']), intent['workflow_input'],
                        id=intent['workflow_id'], task_queue=intent['task_queue'],
                        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                        id_conflict_policy=WorkflowIDConflictPolicy.FAIL, retry_policy=RetryPolicy(maximum_attempts=1),
                        memo=memo_values,
                        rpc_timeout=timedelta(seconds=timeout))
                except WorkflowAlreadyStartedError as error:
                    current = training_cycles._record_controller(state, admission, run_id=error.run_id or None, reason='start_conflict')
                    return observation(current, runtime_status='queried')
                current = training_cycles._record_controller(state, admission, run_id=handle.result_run_id)
                active()
                return observation(current, runtime_status='start_acknowledged')
    except (RPCError, TimeoutError, ValueError, ApplicationError) as error:
        exceeded = (isinstance(error, _CycleCapacityError)
            or (isinstance(error, ApplicationError) and error.type == 'cycle_activity_capacity_exceeded'))
        return observation(admission.submission(), status='capacity_exceeded' if exceeded else 'unknown',
                           runtime_status='unconfirmed', reason=str(error))


def _cycle_operation(payload: dict) -> dict:
    """Run inside a separately supervised H, never inside the async parent loop."""
    identity = payload['identity']
    home, project, cycle = Path(identity['control_home']), identity['project'], identity['cycle_id']
    directory = training_cycles._directory(home, project, cycle)
    plan, authorization, ready = training_cycles._load(home, project, cycle, directory)
    admission = protocol.CycleAdmission(directory, authorization)
    if authorization['sha256'] != identity['authorization_sha256']:
        raise ValueError('Cycle operation requires the complete original authorization SHA256')
    if authorization['schema_version'] != 5 or identity['protocol'] != 'ergora-training-cycle-operation':
        raise ValueError('Cycle operation protocol differs from its complete original authorization')
    snapshot = _cycle_snapshot(directory, plan, authorization)
    mode = identity['mode']
    if payload.get('activity_context') is not None:
        _activity_binding(payload, admission)
    if mode in ('inspect', 'inspect-controller-activity'):
        authentication = None
        if mode == 'inspect-controller-activity':
            if ready is None:
                raise ValueError('SDK activity requires the original durable ready record')
            authentication = asyncio.run(_dispatch_controller(payload, plan, admission, lambda: _activity_active(payload)))
            if authentication.get('runtime_status') not in ('queried', 'local_binding'):
                return authentication
        # This is only a read of original facts, including an already exhausted clock.
        total = budget_clock.remaining(authorization['clock'], snapshot['budget']['policy']['wall_seconds'])
        boot, ticks = budget_clock.read_clock()
        result = {'status': 'inspected', 'snapshot': snapshot,
            'submission': {key: value for key, value in admission.submission().items() if key != 'intent'},
            'candidate_exists': (resolve('_cycle_submission', _cycle_submission)(plan, admission, identity['ordinal'] or 0)[1] is not None
                if payload.get('activity_context', {}).get('activity_source', {}).get('activity_type')
                    == protocol.CYCLE_ACTIVITY_NAMES['start'] else None),
            'controller': ({key: authentication[key] for key in ('workflow_id', 'run_id', 'intent_sha256')}
                           if authentication is not None else None),
            'runtime_status': authentication.get('runtime_status', 'not_queried') if authentication else 'not_queried',
            'observation': {'total_remaining_seconds': total, 'boot_id': boot,
                            'boottime_ns': ticks, 'observed_at': now()}}
        if payload.get('activity_context', {}).get('activity_source', {}).get('activity_type') in (
                protocol.CYCLE_ACTIVITY_NAMES['request-execution-or-observe'],
                protocol.CYCLE_ACTIVITY_NAMES['observe-candidate']):
            candidate = _execution_candidate_operation(payload, plan, admission, lambda: _activity_active(payload))
            result['facts'] = candidate.pop('facts')
            result['candidate_observation'] = candidate
            budget = result['facts']['budget']
            result['observation'] = {key: budget[key] for key in
                ('total_remaining_seconds', 'boot_id', 'boottime_ns', 'observed_at')}
        return result
    if identity['input_sha256'] != authorization['input_sha256'] or training_cycles._sha(payload['snapshot']) != training_cycles._sha(snapshot):
        raise ValueError('Cycle operation snapshot differs from the complete original records')

    def active():
        _activity_active(payload)

    active()
    if mode in protocol.CYCLE_MEASUREMENT_MODES:
        if ready is None:
            raise ValueError('Round collection requires its original durable ready record')
        resolve('_select_cycle_project', _select_cycle_project)(authorization, plan['project'])
        return (_trial_operation(payload, plan, admission, ready, active)
            if plan['definition']['execution_scope'] == protocol.D_SCOPE else
            _round_operation(payload, plan, admission, ready, active))
    if mode in ('submit-controller', 'reconcile-controller'):
        if ready is None:
            raise ValueError('Controller delivery requires its original durable ready record')
        return asyncio.run(_dispatch_controller(payload, plan, admission, active))
    if mode == 'prepare-controller':
        prepared = training_cycles.prepare_controller(resolve('State', State)(home), project, cycle,
            authorization['sha256'], authorization['project_revision'])
        active()
        return {'status': 'prepared', 'created': prepared['created'],
            'intent_sha256': prepared['intent_sha256'], 'intent_path': str(admission.folder / 'intent.json'),
            'cycle_status': prepared['cycle']['status'],
            'work_remaining_seconds': prepared['cycle']['work_remaining_seconds'],
            'total_remaining_seconds': prepared['cycle']['total_remaining_seconds']}
    if mode in protocol.CYCLE_CANDIDATE_MODES:
        if mode in protocol.CYCLE_EXECUTION_MODES:
            resolve('_select_cycle_project', _select_cycle_project)(admission.authorization, plan['project'])
            if mode == 'request-execution-candidate':
                protocol.cycle_cpu_context(payload, capture=True)
            return _execution_candidate_operation(payload, plan, admission, active)
        return _candidate_operation(payload, plan, admission, active)
    if mode == 'stop-writer':
        return {'status': 'observed', **admission.request_stop(payload['reason'])}
    if mode == 'drain':
        while True:
            active()
            observed = admission.observe(synchronize=True, drain=True)
            if observed['admission_drained'] is True or observed['identity_matches'] is False:
                result = {'status': 'observed', **observed}
                if authorization['controller']['execution_scope'] == protocol.D_SCOPE:
                    search = training_cycles._status(resolve('State', State)(home), plan, authorization, ready)['search']
                    active()
                    result['search'] = {**search, 'source_operation_id': identity['operation_id'],
                        'authorization_sha256': authorization['sha256'], 'input_sha256': authorization['input_sha256']}
                return result
            time.sleep(.05)
    operation, intent, owner = resolve('_cycle_target', _cycle_target)(plan, admission, identity['ordinal'])
    if mode == 'notify-owner':
        if owner is None:
            return {'status': 'not_started' if intent is None else 'unconfirmed',
                    'experiment_id': operation.ident, 'executor_stop_confirmed': None}
        expected = {name: owner[name] for name in ('pid', 'start_ticks', 'boot_id')}
        active()
        processes.notify_identity(expected, signal.SIGTERM)
        return {'status': 'notified', 'experiment_id': operation.ident,
                'owner': expected, 'executor_stop_confirmed': None}
    chain = protocol.ExecutionRecords(plan['project'], operation.ident, str(home)).load()
    if training_cycles._sha(chain.intent) != training_cycles._sha(intent) or training_cycles._sha(chain.owner) != training_cycles._sha(owner):
        raise ValueError('Original cycle execution chain changed during observation')
    observed = chain.observe(durable=True)
    # Keep complete observations off the bounded response, without losing their exact identity.
    raw = (json.dumps(observed, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')
    output = home / 'operations/training-cycles' / identity['operation_id'] / 'helper/observation.json'
    with output.open('xb') as stream:
        stream.write(raw)
    return {key: observed.get(key) for key in
        ('status', 'reap_record_observed', 'durable_stop_confirmed', 'executor_stop_confirmed', 'record_sha256', 'durability_reason')} | {
        'experiment_id': operation.ident, 'observation': str(output), 'observation_sha256': hashlib.sha256(raw).hexdigest()}


def cycle_operation_main(supervisor: bool = True) -> None:
    """Keep the original entry while the production S uses its pure owner."""
    if supervisor:
        return protocol.cycle_supervisor_main()
    raw = sys.stdin.buffer.read(_CYCLE_LIMIT + 1)
    if len(raw) > _CYCLE_LIMIT:
        raise ValueError('Complete cycle operation request exceeds 32 KiB')
    payload = decode_record(raw)
    protocol.validate_cycle_operation(payload)
    identity = payload['identity']
    expected = identity['parent']
    if processes.identity(expected['pid']) != expected:
        raise ValueError('Cycle operation lost its original complete parent identity')
    protocol.read_cycle_supervisor(payload, live=True)
    sys.path[:0] = [str(native_resources.ROOT / part) for part in
                   ('platform/local', 'platform/upstream/platform', 'platform/upstream/temporal', 'platform/upstream')]
    try:
        result = resolve('_cycle_operation', _cycle_operation)(payload)
    except (OSError, ValueError, KeyError, TypeError, _RoundRetentionError) as error:
        result = {'status': 'capacity_exceeded' if isinstance(error, _CycleCapacityError) else 'unknown',
                  'reason': str(error)}
    print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)
    return
