"""Temporal worker service runners, cluster adapter, and budget/execution subprocess entrypoints."""

import asyncio
import logging
import os
import signal
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import ergora.configuration.installation as native_resources
import ergora.experiments.execution_records as protocol
from ergora._paths import IMPORT_ROOT
from ergora.experiments.activity_grants import (
    _activity_operation_result,
    _cycle_capacity,
    _CycleFailureConverter,
)
from ergora.experiments.consent import _CycleCapacityError
from ergora.experiments.operation_owner import SelectionOperation
from ergora.experiments.retention import _CycleCandidate, stop_live_controller
from ergora.experiments.temporal.selection_workflow import SelectionWorkflow
from ergora.runtime import budget_clock


def create_cycle_activities(client, *, normal_permit: asyncio.Semaphore | None=None, stop_permit: asyncio.Semaphore | None=None):
    """Register current operations on the original normal and stop queues."""
    from temporalio import activity
    from temporalio.exceptions import ApplicationError, CancelledError
    names = protocol.cycle_activity_names()
    input_protocol = 'ergora-training-cycle'

    async def source_context(action, request):
        await _cycle_capacity(request, client.data_converter)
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
        cold = SelectionOperation(*arguments, 'inspect-controller-activity', ordinal=request.get('ordinal'), activity_context=context, window=inspection_window)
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
                outcome = await stop_live_controller(*arguments, reason=request['reason'], inspection=inspection, activity_context=context, operation_records=records, window=window)
            else:
                start_status = None
                binding = {'protocol': original['protocol'], **inspection['controller'], 'ordinal': request['ordinal'], 'predecessor': request['predecessor']}
                if action == 'start' and source['attempt'] == 1 and (not inspection['candidate_exists']):
                    candidate = _CycleCandidate(*arguments, snapshot=snapshot, controller=binding, activity_context=context, window=work_window)
                    outcome = await candidate.run()
                    start_status = outcome.get('status')
                    records.extend(_activity_operation_result(operation, value) for operation, value in zip(candidate.operations, candidate.results, strict=True))
                    parent_result = {key: value for key, value in outcome.items() if key not in ('preparation', 'confirmation')}
                    if parent_result != candidate.results[-1]:
                        records.append(_activity_operation_result(candidate.operation, candidate.results[-1]) | {'result': {'inline': parent_result}})
                elif action in ('start', 'reconcile'):
                    operation = SelectionOperation(*arguments, 'reconcile-candidate', snapshot=snapshot, ordinal=request['ordinal'], start_context={'controller': binding}, activity_context=context, window=work_window)
                    outcome = await operation.run()
                    records.append(_activity_operation_result(operation, outcome))
                if action in ('collect-round', 'reconcile-round'):
                    mode = 'collect-round' if action == 'collect-round' and source['attempt'] == 1 else 'reconcile-round'
                else:
                    mode = 'request-execution-candidate' if action == 'request-execution-or-observe' and source['attempt'] == 1 else 'observe-candidate'
                operation = SelectionOperation(*arguments, mode, snapshot=snapshot, ordinal=request['ordinal'], start_context={'controller': binding}, activity_context=context, window=work_window)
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
        await _cycle_capacity(envelope, client.data_converter)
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
    from temporalio.client import Client
    from temporalio.worker import Worker

    from ergora.experiments.temporal.connection import connect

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
            workflows=[SelectionWorkflow], activities=[activities[action] for action in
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
    os.environ['ERGORA_EXECUTION_INSTALLATION'] = str(root)
    from ergora.execution.registered import environment

    os.environ.update(environment())
    # H and the independent budget root must import this exact application installation.
    os.environ['PYTHONPATH'] = str(IMPORT_ROOT)
    asyncio.run(_serve_cycle())
