"""Temporal worker service runners, cluster adapter, and budget/execution subprocess entrypoints."""

import asyncio
import json
import logging
import os
import signal
import sys
from contextvars import ContextVar
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import ergora.native.resources as native_resources
import ergora.training.cycles as training_cycles
import ergora.training.execution_protocol as protocol
from ergora._paths import IMPORT_ROOT
from ergora.runtime import budget_clock
from ergora.storage.state import State
from ergora.training.cycles import _CycleCapacityError
from ergora.training.runtime.budget import TASK_QUEUE, BudgetedStart, _controller_owner, validate_binding
from ergora.training.runtime.execution import Execution
from ergora.training.runtime.submission import _Submission

from .common import (
    _CYCLE_LIMIT,
    _activity_operation_result,
    _cycle_capacity,
    _CycleFailureConverter,
    _CycleOperation,
    resolve,
)
from .retention import _CycleCandidate, stop_live_controller


def _missing_cycle_workflow() -> Any:
    raise RuntimeError('Training cycle Workflow facade is not bound')


_CREATING: ContextVar[tuple[Any, Any] | None] = ContextVar('ergora_training_budget_create', default=None)


def create_adapter():
    """Use the pinned native create algorithm; gate its final lookup under its lock."""
    from agent_platform.training import STATE, LocalTrainingAdapter

    class BudgetAdapter(LocalTrainingAdapter):
        def budget_for(self, experiment, intent=None):
            ident = experiment.binding.experiment_id
            if intent is None:
                path = STATE / 'ergora/training-submissions' / (ident + '.intent.json')
                intent = json.loads(training_cycles._read_bytes(path, 16 * 1_048_576))
            validate_binding(intent.get('budget'))
            state = resolve('State', State)(Path(intent['control_home']))
            directory = training_cycles._directory(state.root, intent['project'], intent['budget']['cycle_id'])
            plan, _, _ = training_cycles._load(state.root, intent['project'], intent['budget']['cycle_id'], directory)
            operation = _Submission({'project': plan['project'], 'control_home': str(state.root),
                                     'experiment_id': ident, 'operation': 'status',
                                     'timeout': plan['definition']['budget']['control_timeout_seconds']})
            original = operation.load()
            if (operation.root != STATE or original is None or operation.sha(original) != operation.sha(intent)
                    or operation.sha(original['observation']['experiment']['spec']) != operation.sha(asdict(experiment))):
                raise ValueError('Budget worker input differs from its original native state or complete Experiment')
            return BudgetedStart(operation, original)

        async def create_job_if_absent(self, experiment, manifest):
            path = STATE / 'ergora/training-submissions' / (experiment.binding.experiment_id + '.intent.json')
            try:
                intent = json.loads(training_cycles._read_bytes(path, 16 * 1_048_576))
            except (OSError, ValueError, RecursionError):
                intent = None
            binding = intent.get('budget') if isinstance(intent, dict) else None
            if not isinstance(binding, dict) or 'controller' not in binding:
                # Preserve the original manual gate: existing jobs are returned
                # without rereading start authority. An absent job still reaches
                # budget_for under the original lock and fails on unreadable intent.
                token = _CREATING.set((None, None))
                try:
                    return await super().create_job_if_absent(experiment, manifest)
                finally:
                    _CREATING.reset(token)
            budget = self.budget_for(experiment, intent)
            with budget.permission() as parent:
                await budget.check_controller_history()
                token = _CREATING.set((budget, parent))
                try:
                    return await super().create_job_if_absent(experiment, manifest)
                finally:
                    _CREATING.reset(token)

        async def lookup_job(self, experiment):
            job = await super().lookup_job(experiment)
            creating = _CREATING.get()
            if creating is not None and job is None:
                budget, parent = creating
                if budget is None:
                    budget = self.budget_for(experiment)
                budget.require_active(owner=True)
                if parent is not None:
                    parent.check()
            return job

    return BudgetAdapter()


def create_cycle_activities(client, *, normal_permit: asyncio.Semaphore | None=None, stop_permit: asyncio.Semaphore | None=None):
    """Register current operations on the original normal and stop queues."""
    from temporalio import activity
    from temporalio.exceptions import ApplicationError, CancelledError
    names = protocol.cycle_activity_names()
    input_protocol = 'ergora-training-cycle'

    async def source_context(action, request):
        await resolve('_cycle_capacity', _cycle_capacity)(request, client.data_converter)
        try:
            protocol.validate_cycle_activity_request(request, action)
            if request['workflow_input']['protocol'] != input_protocol:
                raise ValueError('Activity request differs from its registered current protocol')
            info = activity.info()
            if getattr(info, 'is_local', False):
                raise ValueError('Local activities cannot control a training cycle')
            source = {name: getattr(info, name, None) for name in ('workflow_id', 'workflow_run_id', 'workflow_type', 'workflow_namespace', 'namespace', 'activity_id', 'activity_type', 'task_queue', 'attempt')}
            context = {'workflow_input': request['workflow_input'], 'activity_source': source, 'service_namespace': client.namespace}
            protocol.validate_cycle_activity_context(context)
            if source['activity_type'] != names[action]:
                raise ValueError('SDK source differs from the registered activity action')
        except (ValueError, TypeError, KeyError) as error:
            raise ApplicationError(str(error), type='cycle_activity_request_rejected', non_retryable=True) from error
        return context

    async def invoke(action, request, window, context):
        source = context['activity_source']
        original = request['workflow_input']
        arguments = (Path(original['control_home']), original['project'], original['cycle_id'], original['authorization_sha256'])
        _, inspection_started = budget_clock.read_clock()
        inspection_window = {**window, 'deadline_ns': min(window['deadline_ns'], inspection_started + 10000000000)}
        cold = resolve('_CycleOperation', _CycleOperation)(*arguments, 'inspect-controller-activity', ordinal=request.get('ordinal'), activity_context=context, window=inspection_window)
        inspection = await cold.run()
        if inspection['status'] == 'capacity_exceeded':
            raise ApplicationError(inspection['reason'], type='cycle_activity_capacity_exceeded', non_retryable=True)
        if cold.expired():
            raise ApplicationError('Original readonly inspection window ended', type='cycle_activity_request_rejected', non_retryable=True)
        records = [_activity_operation_result(cold, inspection)]
        outcome = inspection
        if inspection['status'] == 'inspected':
            snapshot = inspection['snapshot']
            policy, clock = (snapshot['budget']['policy'], snapshot['budget']['clock'])
            work_window = dict(window)
            work_window['deadline_ns'] = min(work_window['deadline_ns'], work_window['started_ns'] + policy['control_timeout_seconds'] * 1000000000, clock['boottime_ns'] + (policy['wall_seconds'] - policy['cleanup_seconds']) * 1000000000)
            if action == 'stop':
                outcome = await resolve('stop_live_controller', stop_live_controller)(*arguments, reason=request['reason'], inspection=inspection, activity_context=context, operation_records=records, window=window)
            else:
                start_status = None
                binding = {'protocol': original['protocol'], **inspection['controller'], 'ordinal': request['ordinal'], 'predecessor': request['predecessor']}
                if action == 'start' and source['attempt'] == 1 and (not inspection['candidate_exists']):
                    candidate = resolve('_CycleCandidate', _CycleCandidate)(*arguments, snapshot=snapshot, controller=binding, activity_context=context, window=work_window)
                    outcome = await candidate.run()
                    start_status = outcome.get('status')
                    records.extend(_activity_operation_result(operation, value) for operation, value in zip(candidate.operations, candidate.results, strict=True))
                    parent_result = {key: value for key, value in outcome.items() if key not in ('preparation', 'confirmation')}
                    if parent_result != candidate.results[-1]:
                        records.append(_activity_operation_result(candidate.operation, candidate.results[-1]) | {'result': {'inline': parent_result}})
                elif action in ('start', 'reconcile'):
                    operation = resolve('_CycleOperation', _CycleOperation)(*arguments, 'reconcile-candidate', snapshot=snapshot, ordinal=request['ordinal'], start_context={'controller': binding}, activity_context=context, window=work_window)
                    outcome = await operation.run()
                    records.append(_activity_operation_result(operation, outcome))
                if action in ('collect-round', 'reconcile-round'):
                    mode = 'collect-round' if action == 'collect-round' and source['attempt'] == 1 else 'reconcile-round'
                else:
                    mode = 'request-execution-candidate' if action == 'request-execution-or-observe' and source['attempt'] == 1 else 'observe-candidate'
                operation = resolve('_CycleOperation', _CycleOperation)(*arguments, mode, snapshot=snapshot, ordinal=request['ordinal'], start_context={'controller': binding}, activity_context=context, window=work_window)
                outcome = await operation.run()
                records.append(_activity_operation_result(operation, outcome))
                if start_status in ('unknown', 'capacity_exceeded') and outcome.get('status') != 'capacity_exceeded':
                    outcome = {**outcome, 'status': start_status}
        if outcome.get('status') == 'capacity_exceeded' or any(item.get('status') == 'capacity_exceeded' for item in outcome.get('operations', [])):
            logging.error('Complete cycle operation capacity failure; outcome: %s; operations: %s', outcome, records)
            raise ApplicationError('Complete original operation result exceeded its frame capacity', type='cycle_activity_capacity_exceeded', non_retryable=True)
        envelope = {'schema_version': 4, 'protocol': 'ergora-training-cycle-activity', 'action': action, 'status': 'observed' if inspection['status'] == 'inspected' and outcome.get('status') != 'unknown' else 'unknown', 'workflow_input': original, 'controller': inspection.get('controller'), 'observation': inspection.get('observation'), 'inspection': records[0], 'operations': records[1:], 'runtime_status': outcome.get('runtime_status', inspection.get('runtime_status', 'not_queried'))}
        envelope['facts'] = None if action == 'stop' else outcome.get('facts')
        if action == 'stop' and outcome.get('search') is not None:
            envelope['search'] = outcome['search']
        if outcome.get('candidate_observation', {}).get('status') == 'unknown':
            envelope['status'] = 'unknown'
        if envelope['facts'] is not None:
            budget = envelope['facts']['budget']
            envelope['observation'] = {key: budget[key] for key in ('total_remaining_seconds', 'boot_id', 'boottime_ns', 'observed_at')}
        await resolve('_cycle_capacity', _cycle_capacity)(envelope, client.data_converter)
        return envelope
    registered = {}
    for action, name in names.items():

        def build(selected):
            permit = stop_permit if selected == 'stop' else normal_permit

            async def execute(request: dict) -> dict:
                try:
                    context = await source_context(selected, request)
                    loop_started = asyncio.get_running_loop().time()
                    boot, ticks = budget_clock.read_clock()
                    observed = datetime.now(UTC)
                    info = activity.info()
                    remaining = min(((start + timeout - observed).total_seconds() for start, timeout in ((info.scheduled_time, info.schedule_to_close_timeout), (info.started_time, info.start_to_close_timeout)) if timeout is not None), default=None)
                    if remaining is not None and remaining < 1:
                        raise ApplicationError('Original SDK activity allowance cannot admit a cold observation', type='cycle_activity_request_rejected', non_retryable=True)
                    if remaining is None:
                        raise ApplicationError('Cycle activity requires its original SDK activity deadline', type='cycle_activity_request_rejected', non_retryable=True)
                    activity_seconds = remaining
                    window = {'boot_id': boot, 'started_ns': ticks, 'deadline_ns': ticks + int(activity_seconds * 1000000000)}
                    sdk_timeout = asyncio.timeout_at(loop_started + remaining)
                    waiting_timeout = asyncio.timeout_at(loop_started + activity_seconds)
                    try:
                        async with sdk_timeout:
                            async with waiting_timeout:
                                if permit is not None:
                                    await permit.acquire()
                            try:
                                current_boot, current_ticks = budget_clock.read_clock()
                                if current_boot != boot or current_ticks < ticks or current_ticks >= window['deadline_ns']:
                                    raise ApplicationError('Original cycle observation window ended while queuing', type='cycle_activity_request_rejected', non_retryable=True)
                                return await invoke(selected, request, window, context)
                            finally:
                                if permit is not None:
                                    permit.release()
                    except TimeoutError:
                        if not sdk_timeout.expired() and (not waiting_timeout.expired()):
                            raise
                        raise ApplicationError('Original cycle activity allowance ended', type='cycle_activity_request_rejected', non_retryable=True) from None
                except CancelledError:
                    raise
                except Exception as error:
                    logging.exception('Complete original cycle activity failure')
                    error_type = 'cycle_activity_capacity_exceeded' if isinstance(error, _CycleCapacityError) else error.type if isinstance(error, ApplicationError) and error.type in ('cycle_activity_request_rejected', 'cycle_activity_capacity_exceeded') else 'cycle_activity_failed'
                    message = {'cycle_activity_request_rejected': 'Cycle activity request rejected', 'cycle_activity_capacity_exceeded': 'Complete cycle activity capacity exceeded', 'cycle_activity_failed': 'Cycle activity failed'}[error_type]
                    raise ApplicationError(message, type=error_type, non_retryable=True) from None
            return execute
        registered[action] = activity.defn(name=name)(build(action))
    return registered


async def _serve_cycle() -> None:
    from perf_temporal.connection import connect
    from temporalio.client import Client
    from temporalio.worker import Worker

    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stopped.set)
    workers, running, normal_workers, stop_workers = [], [], [], []
    waiting = asyncio.create_task(stopped.wait())

    async def connect_bounded():
        async with asyncio.timeout(60):
            while True:
                try:
                    return await connect()
                except (OSError, RuntimeError):
                    await asyncio.sleep(1)

    connecting = asyncio.create_task(connect_bounded())
    failure = None

    async def fatal(error):
        nonlocal failure
        if failure is None:
            failure = error
        # SDK calls this before waiting for active activities to finish cleanup.
        stopped.set()

    try:
        await asyncio.wait((connecting, waiting), return_when=asyncio.FIRST_COMPLETED)
        if stopped.is_set():
            return
        client = connecting.result()
        config = client.config()
        config['data_converter'] = replace(client.data_converter, failure_converter_class=_CycleFailureConverter)
        client = Client(**config)
        normal_permit, stop_permit = asyncio.Semaphore(1), asyncio.Semaphore(1)
        activities = create_cycle_activities(client, normal_permit=normal_permit, stop_permit=stop_permit)
        normal = Worker(client, task_queue=protocol.CYCLE_TASK_QUEUE,
            workflows=[resolve('create_cycle_workflow', _missing_cycle_workflow)()], activities=[activities[action] for action in
                protocol.cycle_activity_names() if action != 'stop'], max_concurrent_activities=1,
            graceful_shutdown_timeout=timedelta(0), on_fatal_error=fatal)
        stop = Worker(client, task_queue=protocol.CYCLE_STOP_TASK_QUEUE,
            activities=[activities['stop']], max_concurrent_activities=1,
            graceful_shutdown_timeout=timedelta(0), on_fatal_error=fatal)
        workers.extend((normal, stop))
        normal_workers.append(normal)
        stop_workers.append(stop)
        running = [asyncio.create_task(worker.run()) for worker in workers]
        done, _ = await asyncio.wait((*running, waiting), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task in running and not task.cancelled() and failure is None:
                failure = task.exception()
    finally:
        async def finish_worker(worker, task):
            nonlocal failure
            shutdown = None
            while not task.done():
                if shutdown is None or shutdown.cancelled():
                    shutdown = asyncio.create_task(worker.shutdown())
                try:
                    await asyncio.wait((task, shutdown), return_when=asyncio.FIRST_COMPLETED)
                except asyncio.CancelledError:
                    continue
            if not task.cancelled() and task.exception() is not None and failure is None:
                failure = task.exception()
            if shutdown is not None:
                if not shutdown.done():
                    shutdown.cancel()
                while not shutdown.done():
                    try:
                        await asyncio.shield(shutdown)
                    except asyncio.CancelledError:
                        continue
                if not shutdown.cancelled():
                    shutdown.result()
            if worker.is_running and not worker.is_shutdown:
                # SDK run cancellation can interrupt shutdown itself. Public
                # shutdown cannot resume it, so task completion proves no drain.
                raise RuntimeError('Cycle worker cleanup is incomplete; running state is unknown')

        # All normal pollers drain before any stop poller closes. The permits
        # remain shared across every registered version through actual cleanup.
        async def finish():
            for group in (normal_workers, stop_workers):
                finishing = asyncio.gather(*(finish_worker(worker, task)
                    for worker, task in zip(workers, running, strict=True) if worker in group),
                    return_exceptions=True)
                while not finishing.done():
                    try:
                        await asyncio.shield(finishing)
                    except asyncio.CancelledError:
                        continue
                # An aborted SDK run must not interrupt its peer's actual drain
                # or advance shutdown to the stop group.
                for result in finishing.result():
                    if isinstance(result, BaseException):
                        raise result
        cleanup = asyncio.create_task(finish())
        try:
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
            cleanup.result()
        finally:
            connecting.cancel()
            waiting.cancel()
            settled = asyncio.gather(connecting, waiting, return_exceptions=True)
            try:
                while not settled.done():
                    try:
                        await asyncio.shield(settled)
                    except asyncio.CancelledError:
                        continue
                settled.result()
            finally:
                for signum in (signal.SIGTERM, signal.SIGINT):
                    loop.remove_signal_handler(signum)
    if failure is not None:
        raise failure


def cycle_main(installation: str) -> None:
    try:
        import temporalio.worker  # noqa: F401 -- validate the optional dependency before native loading
    except ImportError as error:
        raise SystemExit('Training cycle service requires ergora[temporal]') from error
    root = native_resources.validate_installation(Path(installation), training=True)
    sys.path[:0] = [str(root / part) for part in ('local', 'upstream/platform', 'upstream/temporal', 'upstream')]
    from agent_platform.core import environment

    os.environ.update(environment())
    # H and the independent budget root must import this exact application installation.
    os.environ['PYTHONPATH'] = os.pathsep.join([str(IMPORT_ROOT),
        *[str(root / part) for part in ('local', 'upstream/platform', 'upstream/temporal', 'upstream')]])
    asyncio.run(_serve_cycle())


async def _serve() -> None:
    from perf_temporal.activities import Activities
    from perf_temporal.adapter import load_adapter
    from perf_temporal.connection import connect, task_queue
    from perf_temporal.workflow import ExperimentWorkflow
    from temporalio.worker import Worker

    adapter = load_adapter()
    loop = asyncio.get_running_loop()
    try:
        stopped = asyncio.Event()
        loop.add_signal_handler(signal.SIGTERM, stopped.set)

        async def connected():
            async with asyncio.timeout(60):
                while True:
                    try:
                        return await connect()
                    except (OSError, RuntimeError):
                        await asyncio.sleep(1)

        connecting, stopping = asyncio.create_task(connected()), asyncio.create_task(stopped.wait())
        try:
            await asyncio.wait((connecting, stopping), return_when=asyncio.FIRST_COMPLETED)
            if not stopped.is_set():
                async with Worker(connecting.result(), task_queue=task_queue(), workflows=[ExperimentWorkflow],
                                  activities=Activities(adapter).registered(), max_concurrent_activities=8):
                    await stopped.wait()
        finally:
            for pending in (connecting, stopping):
                pending.cancel()
            await asyncio.gather(connecting, stopping, return_exceptions=True)
    finally:
        try:
            await adapter.close()
        finally:
            loop.remove_signal_handler(signal.SIGTERM)


def main(installation: str) -> None:
    root = native_resources.validate_installation(Path(installation), training=True)
    sys.path[:0] = [str(root / part) for part in ('local', 'upstream/platform', 'upstream/temporal', 'upstream')]
    from agent_platform.core import environment

    os.environ.update(environment())
    os.environ.update(PERF_CLUSTER_ADAPTER='ergora.training.runtime.worker:create_adapter', PERF_TASK_QUEUE=TASK_QUEUE)
    asyncio.run(_serve())


async def _cleanup(budget, context: dict) -> dict:
    budget.validate_cached(context)
    from ergora.training.runtime.cancellation import _Cancellation

    timeout = min(context['policy']['control_timeout_seconds'], budget.remaining(context, cleanup=True))
    if timeout <= 0:
        return {'status': 'unknown', 'reason': 'Original cleanup allowance is exhausted'}
    budget.operation.payload['timeout'] = timeout
    submitted = budget.operation.status(budget.intent)
    if submitted.get('attempt_saved') and not submitted.get('result_saved'):
        await asyncio.wait_for(budget.operation.reconcile(budget.intent), timeout)
        submitted = budget.operation.status(budget.intent)
    if submitted['status'] != 'submitted':
        return {'status': 'unknown', 'reason': 'Original start run is unconfirmed; no cancel was sent'}
    original = context['authorization']['registration']
    project = {**context['published_project'], '_original_registration': {
        **original, 'current_project_revision': budget.intent['project_revision']}}
    payload = {**budget.operation.payload, 'project': project, 'operation': 'prepare',
               'request_id': 'budget-' + budget.identity['intent_sha256'][:32],
               'run_id': submitted['run_id'], 'reason': 'Original training computation budget ended'}
    prepared = await _Cancellation(payload).run()
    result = prepared['cancellation']
    payload.update(operation='resume', intent_sha256=result['intent_sha256'])
    return await _Cancellation(payload).run()


def budget_main() -> None:
    """Dedicated budget process; preserve the original submission context and records."""
    payload = json.load(sys.stdin)
    if payload.get('protocol') == 'ergora-training-cycle-root':
        if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')) > _CYCLE_LIMIT:
            raise ValueError('Complete controller root request exceeds 32 KiB')
        result = _controller_owner(payload, operation_factory=_Submission)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return
    operation = _Submission(payload)
    if payload['mode'] == 'owner':
        intent = operation.load()
        if intent is None or operation.sha(intent) != payload['intent_sha256']:
            raise ValueError('Independent budget owner requires the complete original training intent')
        result = BudgetedStart(operation, intent).own()
    else:
        context = payload['cached']
        if operation.sha(context['intent']) != payload['intent_sha256']:
            raise ValueError('Supervised budget phase differs from its original training intent')
        budget = BudgetedStart(operation, context['intent'])
        if payload['mode'] == 'phase-supervisor':
            budget.supervise_phase(context)
            return
        result = asyncio.run(resolve('_cleanup', _cleanup)(budget, context) if payload['mode'] == 'cleanup'
                             else budget.helper(payload['mode'], context))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


def execution_main() -> None:
    """Prepare an explicit request; business execution belongs to the born owner."""
    from agent_platform.core import Blocked, environment
    from temporalio.service import RPCError

    try:
        payload = json.load(sys.stdin)
        os.environ.update(environment())
        operation = _Submission(payload)
        intent = operation.load()
        if intent is None or 'budget' not in intent:
            raise ValueError('Managed execution requires the original budget-bound submission')
        result = asyncio.run(asyncio.wait_for(Execution(operation, BudgetedStart(operation, intent)).request(), payload['timeout']))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, ImportError, TimeoutError, RPCError, Blocked) as error:
        raise SystemExit('BLOCKED: ' + str(error) + '; observe the original execution request without resending start') from error
