"""Fixed-check observation, owner notice submission, external notices, and screen owner hints."""

import asyncio
import logging
import sqlite3
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from ergora.campaigns.application_impl.observation import (
    _CheckReadUnavailable,
    _command_handle,
    _local_stop_fences_check,
    _require_no_pending_rollover,
    _run_original_reader,
    gateway,
    resolve,
    resolve_temporal,
)
from ergora.campaigns.records import (
    EXTERNAL_NOTICE_RECORD,
    FIXED_TASK_UPDATE_PREFIX,
    PENDING_JOB_STATES,
    READBACK_ALREADY_ADMITTED,
    SCREEN_OWNER_NOTICE_RECORD,
    CampaignFiles,
    check_intent,
    check_record_name,
    external_notice_scope,
    fixed_owner_cutoff,
    fixed_owner_update_id,
    identity,
    original_check_evidence,
    read_external_notice_payload,
    readback_task,
    require_check_project,
    screen_owner_notice,
    screen_owner_reap_digest,
    tasks_by_id,
    training_readback_task,
    update_attempt,
    uuid_text,
    verify_registration,
)
from ergora.storage.state import State, file_lock

_LOGGER_NAME = 'ergora.campaigns.application'


async def _check_run(runtime, files, opening, attempt, run_id, client=None):
    try:
        async with asyncio.timeout(runtime.RPC_SECONDS):
            if client is None:
                client = await runtime.connect(opening)
            handle, description, successor = await runtime.current(client, files, opening, attempt, run_id)
    except runtime.RPCError as error:
        message = f'Cannot verify original campaign for task observation: {error.status.name}'
        codes = runtime.RPCStatusCode
        if error.status in (codes.UNAVAILABLE, codes.DEADLINE_EXCEEDED):
            raise _CheckReadUnavailable(message) from error
        raise ValueError(message) from error
    except (TimeoutError, ConnectionError) as error:
        raise _CheckReadUnavailable('Cannot connect to or verify the original campaign for task observation') from error
    return client, handle, description, successor


def _require_check_window(expires_at):
    if resolve('time', time).time() >= expires_at:
        raise ValueError('Campaign no longer admits original task observations')


async def _require_ready_check(runtime, handle, description, opening, attempt, task_id, *, successor=None):
    expires_at = opening['plan']['limits']['expires_at']
    if description.status != runtime.WorkflowExecutionStatus.RUNNING:
        raise ValueError('Campaign no longer admits original task observations')
    _require_check_window(expires_at)
    scope = {'rollover': successor} if successor is not None else {}
    view = await runtime.runtime_status(handle, description, opening, start_attempt_sha256=identity(attempt), **scope)
    _require_check_window(expires_at)
    if 'tasks' not in view:
        raise _CheckReadUnavailable('Original campaign task Worker is unavailable')
    task = view['tasks'][task_id]
    if task['status'] not in ('ready', 'waiting_job') and not _readback_admitted(task):
        raise ValueError('Campaign task requires readiness and original observations for all dependencies')
    if _readback_admitted(task):
        return task
    if not task['eligible']:
        raise ValueError('Campaign no longer admits original task observations')
    return task


def _readback_admitted(task):
    return (task.get('wake_on_observe') is True and task['status'] == 'observed' and task['receipt'] is None
            and task.get('readback_observation', {}).get('status') == 'available')


async def _readback_check_response(runtime, client, handle, opening, view, waiting):
    if waiting is None:
        raise ValueError('Campaign guarded result lacks its original waiting attempt')
    _, completion, _, _, _, _ = await runtime.read_task_history(client, handle, opening, [waiting])
    if completion is None or any(completion.get(key) != value for key, value in view['readback_observation'].items()
                                 if key != 'status'):
        raise ValueError('Campaign guarded result does not match its original completed Activity')
    return _readback_response(opening, handle, view, completion)


def _readback_response(opening, handle, task, completion):
    return {'status': 'observed', 'run_id': handle.run_id, 'workflow_id': opening['workflow_id'],
            'project': opening['project'], 'campaign': opening['campaign'], 'task_id': task['task_id'],
            'campaign_project_revision': opening['project_revision'], 'job_project_revision': task['source']['project_revision'],
            'update_id': None, 'receipt': None, 'readback_completion': completion}


async def _check_attempt_response(runtime, client, handle, files, opening, attempt, task, command):
    if task.get('wake_on_observe') is True and command['intent']['operation'] == 'observe_check':
        waiting = files.load_check(opening, attempt, handle.run_id, task, waiting=True)
        if waiting is not None:
            try:
                async with asyncio.timeout(runtime.RPC_SECONDS):
                    updates, completion, _, _, _, _ = await runtime.read_task_history(client, handle, opening, [waiting, command])
            except (TimeoutError, ConnectionError, runtime.RPCError):
                return _check_response(opening, task, command, None)
            update_id = command['attempt']['update_id']
            outcome = updates.get(update_id, {})
            if outcome.get('reason') == READBACK_ALREADY_ADMITTED:
                return {**_readback_response(opening, handle, task, completion),
                        'rejected_update': {'run_id': handle.run_id, 'update_id': update_id, **outcome}}
            return _check_response(opening, task, command, outcome.get('receipt'))
    return _check_response(opening, task, command, await resolve('_read_check', _read_check)(runtime, client, handle, command))


async def _read_check(runtime, client, handle, command):
    try:
        async with asyncio.timeout(runtime.RPC_SECONDS):
            return await runtime.read_check(client, handle, command)
    except (TimeoutError, runtime.RPCError):
        return None


def _check_response(opening, task, command, receipt):
    intent, attempt = command['intent'], command['attempt']
    return {'status': receipt['decision'] if receipt is not None else 'unknown', 'run_id': intent['run_id'],
            'workflow_id': opening['workflow_id'], 'project': opening['project'], 'campaign': opening['campaign'],
            'task_id': task['task_id'], 'campaign_project_revision': opening['project_revision'],
            'job_project_revision': task['source']['project_revision'], 'update_id': attempt['update_id'],
            'receipt': receipt}


async def _read_original_check(state, project, source, expires_at, stop_requested):
    """Own the bounded native reader until its subprocess returns or is reaped."""
    from ergora.development.application import candidate_check_status

    clock = resolve('time', time)
    monotonic_start = clock.monotonic()
    remaining = expires_at - clock.time()
    if remaining <= 0:
        raise ValueError('Campaign no longer admits original task observations')
    deadline = monotonic_start + remaining

    def read(stopped):
        try:
            return candidate_check_status(state, project, source['operation_id'], job_sha256=source['job_sha256'],
                verify_pending=source.get('pending') is True, deadline=deadline,
                stop_requested=lambda: stopped() or stop_requested())
        except KeyboardInterrupt:
            raise ValueError('Original fixed-check observation was cancelled') from None
        except TimeoutError:
            raise ValueError('Original fixed-check observation reached its deadline') from None

    return await resolve('_run_original_reader', _run_original_reader)(read)


async def observe_check(state: State, project: str, campaign: str, task_id: str, *, confirm: bool) -> dict:
    """Record one already-authorized original Job observation as the trusted local operator."""
    if confirm is not True:
        raise ValueError('Campaign task observation requires explicit --confirm')
    return await resolve('_observe_check', _observe_check)(state, project, campaign, task_id, owner_scope=None)


async def _observe_check(state, project, campaign, task_id, *, owner_scope):
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    if attempt is None:
        raise ValueError('Campaign task observation requires a saved original start attempt')
    resolve('verify_registration', verify_registration)(state, opening)
    task = tasks_by_id(opening).get(task_id)
    if task is None:
        raise ValueError('Campaign task is absent from the original frozen plan')
    if training_readback_task(task):
        raise ValueError('Read the original guarded training result with campaign status --online')
    runtime = resolve_temporal()
    first_run_id = result['run_id'] if result is not None else None
    owner_notice = owner_scope is not None
    if owner_notice:
        owned_opening, owned_attempt, owned_run = owner_scope
        if (task.get('wake_on_owner_notice') is not True or opening != owned_opening or attempt != owned_attempt
                or first_run_id not in (None, owned_run)):
            raise ValueError('Campaign did not select this original fixed-check owner notification')
        first_run_id = owned_run
    client, handle, description, successor = await resolve('_check_run', _check_run)(
        runtime, files, opening, attempt, first_run_id,
    )
    if owner_notice and (handle.run_id != first_run_id or successor is not None):
        raise ValueError('Campaign owner notification requires the current original Run')
    if first_run_id is None:
        first_run_id = handle.run_id
    command = files.load_check(opening, attempt, handle.run_id, task)
    if command is not None:
        return await resolve('_check_attempt_response', _check_attempt_response)(
            runtime, client, handle, files, opening, attempt, task, command,
        )
    source = task['source']
    pending = source.get('pending') is True
    waiting_command = files.load_check(opening, attempt, first_run_id, task, waiting=True) if pending else None
    waiting_receipt = None
    assert opening is not None
    expires_at = fixed_owner_cutoff(task) if owner_notice else opening['plan']['limits']['expires_at']
    if waiting_command is not None:
        waiting_handle = _command_handle(client, handle, successor, waiting_command)
        waiting_receipt = await resolve('_read_check', _read_check)(runtime, client, waiting_handle, waiting_command)
        if (waiting_receipt is None or description.status != runtime.WorkflowExecutionStatus.RUNNING
                or resolve('time', time).time() >= expires_at):
            return _check_response(opening, task, waiting_command, waiting_receipt)

    _require_no_pending_rollover(files, opening, attempt, handle, successor)
    resolve('require_check_project', require_check_project)(state, opening)
    if owner_notice:
        if waiting_receipt is None:
            raise ValueError('Campaign owner notification requires its accepted original wait')
    else:
        view = await resolve('_require_ready_check', _require_ready_check)(
            runtime, handle, description, opening, attempt, task_id, successor=successor,
        )
        if _readback_admitted(view):
            return await _readback_check_response(runtime, client, handle, opening, view, waiting_command)
        if waiting_command is None and view.get('waiting_receipt') is not None:
            raise ValueError('Campaign original waiting task attempt is missing')

    def stopped():
        stop_intent_saved, _, saved_stop = files.load_stop(opening, attempt, result)
        if _local_stop_fences_check(opening, task):
            return stop_intent_saved is not None
        return saved_stop is not None and saved_stop['receipt']['decision'] == 'accepted'

    if stopped():
        raise ValueError('Campaign no longer admits original task observations')
    status = await resolve('_read_original_check', _read_original_check)(state, project, source, expires_at, stopped)
    evidence_sha256, job = resolve('original_check_evidence', original_check_evidence)(opening, task, status)
    waiting = job is not None and job['status'] in PENDING_JOB_STATES
    if waiting and waiting_receipt is not None:
        return _check_response(opening, task, waiting_command, waiting_receipt)

    files.ensure_directory()
    if owner_notice:
        assert job is not None and waiting_receipt is not None
        job = {**job, 'waiting_receipt_sha256': identity(waiting_receipt)}
        intent = check_intent(opening, identity(attempt), first_run_id, task_id, evidence_sha256, job=job)
        command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}
        return await resolve('_submit_fixed_owner_check', _submit_fixed_owner_check)(
            runtime, state, files, opening, attempt, task, waiting_command, command, client,
        )
    while True:
        client, handle, description, successor = await resolve('_check_run', _check_run)(
            runtime, files, opening, attempt, first_run_id, client,
        )
        command = files.load_check(opening, attempt, handle.run_id, task)
        if command is not None:
            return await resolve('_check_attempt_response', _check_attempt_response)(
                runtime, client, handle, files, opening, attempt, task, command,
            )
        current_wait = files.load_check(opening, attempt, first_run_id, task, waiting=True) if pending else None
        if waiting_command is not None and current_wait != waiting_command:
            raise ValueError('Campaign original waiting task attempt changed')
        current_wait_receipt = waiting_receipt
        if current_wait is not None and waiting_command is None:
            wait_target = _command_handle(client, handle, successor, current_wait)
            current_wait_receipt = await resolve('_read_check', _read_check)(runtime, client, wait_target, current_wait)
        if current_wait is not None and (current_wait_receipt is None or waiting):
            return _check_response(opening, task, current_wait, current_wait_receipt)
        _require_no_pending_rollover(files, opening, attempt, handle, successor)
        readiness_error = None
        try:
            view = await resolve('_require_ready_check', _require_ready_check)(
                runtime, handle, description, opening, attempt, task_id, successor=successor,
            )
        except ValueError as error:
            # A concurrent observer can complete the original check while readiness is queried.
            view = {}
            readiness_error = error

        # Share the local reservation with STOP, while allowing it to proceed during Temporal calls.
        with file_lock(files.lock, blocking=False):
            saved_opening, saved_start, saved_result = files.load()
            if (saved_opening != opening or saved_start != attempt
                    or (saved_result is not None and saved_result['run_id'] != first_run_id)):
                raise ValueError('Campaign task observation differs from the saved original Run')
            _require_no_pending_rollover(files, opening, attempt, handle, successor)
            saved_command = files.load_check(opening, attempt, handle.run_id, task)
            if saved_command is not None:
                break
            if pending and files.load_check(opening, attempt, first_run_id, task, waiting=True) != current_wait:
                continue
            if readiness_error is not None:
                raise readiness_error
            if _readback_admitted(view):
                break
            if current_wait is None and view.get('waiting_receipt') is not None:
                raise ValueError('Campaign original waiting task attempt is missing')
            command_job = job
            if current_wait_receipt is not None:
                assert job is not None
                command_job = {**job, 'waiting_receipt_sha256': identity(current_wait_receipt)}
            intent = check_intent(opening, identity(attempt), handle.run_id, task_id, evidence_sha256, job=command_job)
            command = {'intent': intent, 'attempt': update_attempt(intent, FIXED_TASK_UPDATE_PREFIX + str(uuid4()))}
            with State(state.root).connect() as db:
                db.execute('BEGIN IMMEDIATE')
                _require_check_window(expires_at)
                resolve('require_check_project', require_check_project)(state, opening)
                if stopped():
                    raise ValueError('Campaign no longer admits original task observations')
                files.write(check_record_name(task_id, waiting=waiting), command,
                            before_publish=lambda: _require_check_window(expires_at))
            break
    if saved_command is not None:
        return await resolve('_check_attempt_response', _check_attempt_response)(
            runtime, client, handle, files, opening, attempt, task, saved_command,
        )
    if _readback_admitted(view):
        return await _readback_check_response(runtime, client, handle, opening, view, current_wait)

    receipt = None
    remaining = expires_at - resolve('time', time).time()
    if remaining > 0 and not stopped():
        try:
            async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                scope = {'first_run_id': first_run_id} if successor is not None else {}
                receipt = await gateway('_gw_check')(runtime, client, command, expires_at=expires_at, **scope)
        except (TimeoutError, ConnectionError, runtime.RPCError):
            pass
    if receipt is None and not waiting:
        return await resolve('_check_attempt_response', _check_attempt_response)(
            runtime, client, handle, files, opening, attempt, task, command,
        )
    if receipt is None:
        receipt = await resolve('_read_check', _read_check)(runtime, client, handle, command)
    return _check_response(opening, task, command, receipt)


def _reserve_owner_notice(reservation, state, authority, files, opening):
    try:
        db = reservation.enter_context(authority.connect(timeout=0))
        db.execute('BEGIN IMMEDIATE')
    except sqlite3.OperationalError as error:
        if (getattr(error, 'sqlite_errorcode', 0) & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        return False
    resolve('require_check_project', require_check_project)(state, opening)
    # STOP and manual observation take the Campaign lock first.
    try:
        reservation.enter_context(file_lock(files.lock, blocking=False))
    except BlockingIOError:
        return False
    return True


async def _submit_fixed_owner_check(runtime, state, files, opening, attempt, task, waiting, command, client):
    run_id = command['intent']['run_id']
    cutoff = fixed_owner_cutoff(task)
    arming = command['intent']['operation'] == 'wait_check'
    authority = State(state.root, existing_only=True)
    while True:
        _require_check_window(cutoff)
        if files.load_stop(opening, attempt, None)[0] is not None:
            raise ValueError('Campaign no longer admits original task observations')
        client, handle, description, successor = await resolve('_check_run', _check_run)(
            runtime, files, opening, attempt, run_id, client,
        )
        if (handle.run_id != run_id or successor is not None
                or description.status != runtime.WorkflowExecutionStatus.RUNNING):
            raise ValueError('Campaign owner notification requires the current original running Run')
        if waiting is None and files.load_check(opening, attempt, run_id, task, waiting=True) is None:
            async with asyncio.timeout(max(0, cutoff - resolve('time', time).time())):
                view = await resolve('_require_ready_check', _require_ready_check)(
                    runtime, handle, description, opening, attempt, task['task_id'],
                )
            if view.get('waiting_receipt') is not None and files.load_check(opening, attempt, run_id, task, waiting=True) is None:
                raise ValueError('Campaign original waiting task attempt is missing')
        with ExitStack() as reservation:
            if _reserve_owner_notice(reservation, state, authority, files, opening):
                current, current_attempt, result = files.load()
                if current != opening or current_attempt != attempt or (result is not None and result['run_id'] != run_id):
                    raise ValueError('Campaign owner notification differs from its saved original Run')
                current_wait = files.load_check(opening, attempt, run_id, task, waiting=True)
                if waiting is not None and current_wait != waiting:
                    raise ValueError('Campaign original waiting task attempt changed')
                previous = files.load_check(opening, attempt, run_id, task)
                if waiting is None and previous is None:
                    previous = current_wait
                if previous is None:
                    _require_check_window(cutoff)
                    if files.load_stop(opening, attempt, result)[0] is not None:
                        raise ValueError('Campaign no longer admits original task observations')
                    files.write(check_record_name(task['task_id'], waiting=arming), command,
                                before_publish=lambda: _require_check_window(cutoff))
                break
        await resolve('asyncio', asyncio).sleep(min(.25, max(0, cutoff - resolve('time', time).time())))

    if previous is not None:
        return await resolve('_check_attempt_response', _check_attempt_response)(
            runtime, client, handle, files, opening, attempt, task, previous,
        )
    receipt = None
    remaining = cutoff - resolve('time', time).time()
    if remaining > 0 and files.load_stop(opening, attempt, None)[0] is None:
        try:
            async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                receipt = await gateway('_gw_check')(runtime, client, command, expires_at=cutoff)
        except (TimeoutError, ConnectionError, runtime.RPCError):
            pass
    if receipt is None:
        return await resolve('_check_attempt_response', _check_attempt_response)(
            runtime, client, handle, files, opening, attempt, task, command,
        )
    return _check_response(opening, task, command, receipt)


async def receive_notice(state: State, project: str, campaign: str, path: Path, delivery_id: str, signature: str):
    """Save a source-authenticated hint for the independently authorized fixed check."""
    from ergora.campaigns.github_actions_notice import authenticate

    if not uuid_text(delivery_id):
        raise ValueError('Campaign external notice requires its delivery UUID')
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, start, result = files.load()
    if result is None:
        raise ValueError('Campaign external notice requires its verified original start')
    task = readback_task(opening)
    if task is None or 'github_actions_notice' not in task:
        raise ValueError('Campaign did not select a GitHub Actions notice source')
    body_digest = authenticate(task['github_actions_notice'], read_external_notice_payload(path), signature)
    run_id = result['run_id']
    due_at = task['readback']['due_at']
    authority = State(state.root, existing_only=True)
    with ExitStack() as reservation:
        if not _reserve_owner_notice(reservation, state, authority, files, opening):
            raise ValueError('Campaign external notice cannot reserve its original authority now')
        if files.load() != (opening, start, result):
            raise ValueError('Campaign original start changed before external notice publication')
        saved = files.load_external_notice(opening, run_id, task)
        if saved is not None:
            if saved['delivery_id'] == delivery_id and saved['body_sha256'] != body_digest:
                raise ValueError('Campaign external delivery conflicts with its original signed body')
            return {'status': 'duplicate', 'external_notice': saved}
        received_at = resolve('time', time).time_ns()
        if received_at >= due_at * 10**9 or files.load_stop(opening, start, result)[0] is not None:
            raise ValueError('Campaign no longer admits new notices before the original due time')
        record = {**external_notice_scope(opening, run_id, task), 'delivery_id': delivery_id,
                  'body_sha256': body_digest, 'received_at_ns': received_at}
        files.write(EXTERNAL_NOTICE_RECORD, record, before_publish=lambda: _require_check_window(due_at))
    return {'status': 'accepted', 'external_notice': record}


async def _observe_first_fixed_owner_check(state, files, opening, start, run_id, task, *, allow_terminal=True):
    """Bind the first Worker observation to the preauthorized original fixed check."""
    resolve('require_check_project', require_check_project)(state, opening)

    def stopped():
        return files.load_stop(opening, start, None)[0] is not None

    cutoff = fixed_owner_cutoff(task)
    if stopped():
        return
    observation = await resolve('_read_original_check', _read_original_check)(
        state, files.project, task['source'], cutoff, stopped,
    )
    if observation['status'] == 'request_not_observed':
        return
    evidence, job = resolve('original_check_evidence', original_check_evidence)(opening, task, observation)
    if job is None or job['status'] not in PENDING_JOB_STATES:
        if not allow_terminal:
            return
        if task.get('admit_completed_before_first_wait') is not True:
            raise ValueError('Original fixed check is already terminal before its first waiting observation')
    intent = check_intent(opening, identity(start), run_id, task['task_id'], evidence, job=job)
    command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}
    return await resolve('_submit_fixed_owner_check', _submit_fixed_owner_check)(
        resolve_temporal(), state, files, opening, start, task, None, command, None,
    )


async def observe_fixed_owner_notice(state, files, opening, start, run_id, task):
    """Watch the selected original producer within its frozen owner window."""
    from ergora.development.envelopes import FIXED_CANDIDATE_CHECK
    from ergora.development.verification import fixed_check_receipt_name

    try:
        registered = resolve('verify_registration', verify_registration)(state, opening)
        execution = registered['registration']['definition']['execution']
        root = Path(execution['state_directory'])
        name = Path(FIXED_CANDIDATE_CHECK) / fixed_check_receipt_name(task['source']['job_id'])
        receipt, request = root / 'receipts' / name, root / 'requests' / name
        cutoff = fixed_owner_cutoff(task)
        due_at = task['readback']['due_at']
        arm_wait = task.get('arm_wait_on_worker') is True
        wait_checked = False
        invalid_notice_reported = False
        while resolve('time', time).time() < cutoff:
            if files.load_stop(opening, start, None)[0] is not None:
                return
            if files.load_check(opening, start, run_id, task) is not None:
                return
            waiting = files.load_check(opening, start, run_id, task, waiting=True)
            allow_terminal = 'github_actions_notice' not in task or resolve('time', time).time() >= due_at
            if not allow_terminal:
                try:
                    allow_terminal = files.load_external_notice(opening, run_id, task) is not None
                except (OSError, ValueError):
                    if not invalid_notice_reported:
                        logging.getLogger(_LOGGER_NAME).warning(
                            'Cannot verify the saved external notice for task %s. Its original due time still applies.',
                            task['task_id'])
                        invalid_notice_reported = True
            try:
                if waiting is None and arm_wait and request.is_file() and (allow_terminal or not receipt.is_file()):
                    armed = await resolve('_observe_first_fixed_owner_check', _observe_first_fixed_owner_check)(
                        state, files, opening, start, run_id, task, allow_terminal=allow_terminal,
                    )
                    wait_checked = armed is not None and armed['status'] == 'waiting_job'
                elif waiting is not None and allow_terminal and receipt.is_file():
                    observed = await resolve('_observe_check', _observe_check)(
                        state, files.project, files.campaign, task['task_id'],
                        owner_scope=(opening, start, run_id),
                    )
                    if observed['status'] != 'unknown' or files.load_check(opening, start, run_id, task) is not None:
                        return
                elif waiting is not None and arm_wait and not wait_checked:
                    # Replacement can verify the saved wait before the producer has a result.
                    runtime = resolve_temporal()
                    async with asyncio.timeout(max(0, cutoff - resolve('time', time).time())):
                        client, handle, _, successor = await resolve('_check_run', _check_run)(
                            runtime, files, opening, start, run_id,
                        )
                        if handle.run_id != run_id or successor is not None:
                            raise ValueError('Campaign Worker cannot reconcile the original waiting Run')
                        await resolve('_read_check', _read_check)(runtime, client, handle, waiting)
                    wait_checked = True
            except _CheckReadUnavailable:
                # No new Update was reserved. Recheck STOP and the original records before retrying.
                pass
            next_boundary = cutoff if allow_terminal else min(cutoff, due_at)
            await resolve('asyncio', asyncio).sleep(min(.25, max(0, next_boundary - resolve('time', time).time())))
    except (OSError, ValueError, sqlite3.Error) as error:
        logging.getLogger(_LOGGER_NAME).warning('Original fixed-check owner notification unavailable: %s', error)


async def observe_screen_owner_notice(state, files, opening, start, run_id, task, client, runtime):
    """Send one original reap hint. The typed Activity remains the decision reader."""
    window = task['readback']['due_at']
    try:
        registered = resolve('verify_registration', verify_registration)(state, opening)
        authority = State(state.root, existing_only=True)
        while resolve('time', time).time() < window:
            if files._read(SCREEN_OWNER_NOTICE_RECORD) is not None or files.load_stop(opening, start, None)[0] is not None:
                return
            try:
                reap = resolve('screen_owner_reap_digest', screen_owner_reap_digest)(registered, task)
            except FileNotFoundError:
                pass
            else:
                notice = screen_owner_notice(opening, run_id, task, reap)
                try:
                    async with asyncio.timeout(max(0, window - resolve('time', time).time())):
                        client, handle, description, successor = await resolve('_check_run', _check_run)(
                            runtime, files, opening, start, run_id, client)
                except _CheckReadUnavailable:
                    # No notice is reserved. A replacement may still establish the same Run.
                    await resolve('asyncio', asyncio).sleep(min(.25, max(0, window - resolve('time', time).time())))
                    continue
                if (handle.run_id != run_id or successor is not None
                        or description.status != runtime.WorkflowExecutionStatus.RUNNING):
                    return
                with ExitStack() as reservation:
                    if _reserve_owner_notice(reservation, state, authority, files, opening):
                        current, current_start, result = files.load()
                        if current != opening or current_start != start or result is None or result['run_id'] != run_id:
                            raise ValueError('Campaign screen notice differs from its saved original Run')
                        if (files._read(SCREEN_OWNER_NOTICE_RECORD) is not None
                                or files.load_stop(opening, start, result)[0] is not None):
                            return
                        _require_check_window(window)
                        files.write(SCREEN_OWNER_NOTICE_RECORD, notice, before_publish=lambda: _require_check_window(window))
                        break
            await resolve('asyncio', asyncio).sleep(min(.25, max(0, window - resolve('time', time).time())))
        else:
            return
        if files.load_stop(opening, start, None)[0] is None:
            await gateway('_gw_screen_owner_notice')(runtime, client, opening, notice, window)
    except (OSError, ValueError, sqlite3.Error, runtime.RPCError) as error:
        logging.getLogger(_LOGGER_NAME).warning('Original screen owner notification unavailable: %s', error)
