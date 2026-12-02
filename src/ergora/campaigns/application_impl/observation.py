"""Campaign observation snapshots, history reconciliation, and native check evidence."""

import asyncio
import time
from pathlib import Path
from threading import Event
from typing import Any, TypeVar

from ergora.campaigns.records import (
    FIXED_CHECK_TERMINAL,
    FIXED_TASK_LOCATOR,
    PENDING_JOB_STATES,
    READBACK_ALREADY_ADMITTED,
    acceptance_contracts_by_id,
    fixed_owner_cutoff,
    identity,
    original_check_evidence,
    readback_reports_terminal,
    readback_task,
    recipient_task,
    require_check_project,
    rollover_task,
    tasks_by_id,
    training_assignment_task,
    training_readback_task,
    verified_readback_resource_releases,
)
from ergora.storage.state import State

_T = TypeVar('_T')
_FACADE: Any = None


def bind_facade(module: Any) -> None:
    """Bind the public application facade module for monkeypatch-compatible lookups."""
    global _FACADE
    _FACADE = module


def resolve(name: str, default: _T) -> _T:
    """Resolve an attribute on the bound facade module, falling back to default."""
    if _FACADE is None:
        return default
    return getattr(_FACADE, name, default)


def gateway(name: str) -> Any:
    """Resolve an authoritative workflow write-gateway helper owned by the facade."""
    if _FACADE is None:
        raise RuntimeError('ergora.campaigns.application facade is not bound')
    return getattr(_FACADE, name)


def resolve_temporal() -> Any:
    """Resolve the active Temporal workflow module via the facade's _temporal hook."""
    return gateway('_temporal')()


class _CheckReadUnavailable(ValueError):
    """A scheduler read did not establish the current original task state."""


def _snapshot(files, opening, attempt, result):
    state = {'schema_version': 1, 'project': files.project, 'campaign': files.campaign,
             'mode': 'record_only', 'actor_assurance': files.actor['assurance'], 'execution_authorized': False,
             'remote_status': 'not_requested', 'workflow_state_status': 'not_observed', 'run_id': None}
    if opening is None:
        return {**state, 'status': 'not_recorded'}
    outcome = 'recorded' if result else 'unknown' if attempt else 'prepared'
    return {**state, 'status': outcome, 'project_revision': opening['project_revision'],
            'mode': opening['mode'],
            **({'recipient_execution_authorized': True} if 'recipient_binding' in opening else {}),
            'operator_euid': opening['actor']['euid'], 'registration_sha256': opening['registration']['sha256'],
            'configuration_sha256': opening['configuration_sha256'], 'plan': opening['plan'],
            'plan_sha256': opening['plan_sha256'], 'plan_document_sha256': opening['plan_document_sha256'],
            'opening_sha256': identity(opening), 'attempt_sha256': identity(attempt) if attempt else None,
            'result_saved': result is not None, 'scheduler': opening['scheduler'], 'task_queue': opening['task_queue'],
            'workflow_id': opening['workflow_id'], 'run_id': result['run_id'] if result else None}


def _stop_snapshot(records, *, local_fence=False):
    intent, attempt, result = records
    phase = 'recorded' if result else 'unknown' if attempt else 'prepared' if intent else 'not_recorded'
    snapshot = {'status': phase, 'result_saved': result is not None, 'remote_status': 'not_requested', 'retryable': False,
                'update_id': attempt['update_id'] if attempt else None, 'receipt': result['receipt'] if result else None}
    if local_fence:
        snapshot['local_fence_saved'] = intent is not None
    return snapshot


def _local_stop_fences_check(opening, task):
    return (rollover_task(opening) is not None or training_readback_task(readback_task(opening))
            or task.get('wake_on_observe') is True)


def _project_stop_admission(opening, observed, *, local_stop):
    receipt = observed.get('stop', {}).get('receipt')
    accepted_stop = receipt is not None and receipt['decision'] == 'accepted'
    if local_stop or accepted_stop:
        selected = tasks_by_id(opening)
        for task_id, view in observed.get('tasks', {}).items():
            if accepted_stop or _local_stop_fences_check(opening, selected.get(task_id, {})):
                view['eligible'] = False
        for view in observed.get('task_acceptance', {}).values():
            view['launch_permitted'] = False
            view['launch_block_reason'] = 'stop_requested'
            for successor in view.get('successors_by_key', {}).values():
                successor['launch_permitted'] = False
                successor['launch_block_reason'] = 'stop_requested'
                if successor.get('claim') is None:
                    successor['claim_state'] = 'fenced_no_launch'


def _authority_revoked(state: State, opening: dict[str, Any]) -> bool:
    try:
        resolve('require_check_project', require_check_project)(state, opening)
    except ValueError:
        return True
    return False


async def _observe(runtime, output, client, handle, description, opening, stop_records, read_state, *, successor=None,
                   include_admission=False, authority_revoked=False):
    observed = {**output, 'status': 'observed', 'run_id': description.run_id, 'remote_status': 'original_observed',
                'temporal_status': description.status.name}
    if successor is not None:
        observed.update(run_id=successor['predecessor_run_id'], current_run_id=handle.run_id,
                        rollover={'status': 'verified',
                                  'update_id': successor['rollover_command']['attempt']['update_id']})
    stop_receipt = None
    if stop_records is not None:
        intent, attempt, _ = stop_records
        if attempt is not None:
            command = {'intent': intent, 'attempt': attempt}
            if intent['run_id'] != handle.run_id:
                raise ValueError('Campaign STOP is saved for a Run outside its current verified authority')
            try:
                async with asyncio.timeout(runtime.RPC_SECONDS):
                    stop_receipt = await runtime.read_stop(client, handle, command)
            except (TimeoutError, runtime.RPCError):
                observed['stop'] = {**output['stop'], 'remote_status': 'unavailable'}
            else:
                if stop_receipt is None:
                    observed['stop'] = {**output['stop'], 'remote_status': 'not_found'}
                elif output['stop']['receipt'] is not None and output['stop']['receipt'] != stop_receipt:
                    raise ValueError('Campaign stop record and original History differ')
                else:
                    observed['stop'] = {**output['stop'], 'status': 'observed', 'remote_status': 'observed',
                                        'receipt': stop_receipt}
    if read_state:
        try:
            async with asyncio.timeout(runtime.RPC_SECONDS):
                scope: dict[str, Any] = {'rollover': successor} if successor is not None else {}
                if include_admission:
                    scope['include_admission'] = True
                if authority_revoked:
                    scope['authority_revoked'] = True
                observed.update(await runtime.runtime_status(handle, description, opening, stop_receipt,
                                                           start_attempt_sha256=output['attempt_sha256'], **scope))
                _project_stop_admission(opening, observed,
                                        local_stop=stop_records is not None and stop_records[0] is not None)
        except (TimeoutError, runtime.RPCError):
            observed['workflow_state_status'] = 'unavailable'
    return observed


def _require_no_pending_rollover(files, opening, attempt, handle, successor):
    if (rollover_task(opening) is not None and successor is None
            and files.load_rollover(opening, attempt, handle.run_id) is not None):
        raise ValueError('Campaign original rollover attempt is unresolved')


def _command_handle(client, handle, successor, command):
    run_id = command['intent']['run_id']
    if run_id == handle.run_id:
        return handle
    if successor is not None and run_id == successor['predecessor_run_id']:
        return client.get_workflow_handle(handle.id, run_id=run_id)
    raise ValueError('Campaign saved Update names a Run outside the verified rollover')


async def _read_rollover_task_history(runtime, client, handle, successor, opening, commands):
    by_run = {}
    for command in commands:
        target = _command_handle(client, handle, successor, command)
        by_run.setdefault(target.run_id, (target, []))[1].append(command)
    updates = {}
    unread = {command['attempt']['update_id'] for command in commands}
    try:
        async with asyncio.timeout(runtime.RPC_SECONDS):
            for target, selected in by_run.values():
                try:
                    decisions, _, _, _, _, _ = await runtime.read_task_history(client, target, opening, selected)
                except (TimeoutError, ConnectionError, runtime.RPCError):
                    continue
                updates.update(decisions)
                unread.difference_update(command['attempt']['update_id'] for command in selected)
    except TimeoutError:
        # The shared window expired while reading a Run. Retain all completed reads.
        pass
    return _task_observation_history(commands, updates, unread=unread)


async def _read_original(runtime, output, opening, attempt, run_id, *, client=None, read_state=False,
                         stop_records=None, check_commands=(), include_task_history=False, files=None,
                         report_history_conflict=False, include_release_advisory=False, authority_revoked=False):
    try:
        async with asyncio.timeout(runtime.RPC_SECONDS):
            if client is None:
                client = await runtime.connect(opening)
            successor = None
            if files is not None:
                handle, description, successor = await runtime.current(client, files, opening, attempt, run_id)
            else:
                handle, description = await runtime.original(client, opening, attempt, run_id)
    except runtime.RPCError as error:
        if error.status == runtime.RPCStatusCode.NOT_FOUND:
            return {**output, 'remote_status': 'original_not_found'}
        return {**output, 'remote_status': 'unavailable', 'remote_error': error.status.name}
    except (TimeoutError, ConnectionError):
        return {**output, 'remote_status': 'unavailable', 'remote_error': 'connection_or_lookup'}
    observed = await resolve('_observe', _observe)(
        runtime, output, client, handle, description, opening, stop_records, read_state,
        successor=successor, include_admission=include_release_advisory,
        authority_revoked=authority_revoked,
    )
    if files is not None and rollover_task(opening) is not None and successor is None:
        command = files.load_rollover(opening, attempt, handle.run_id)
        if command is not None:
            observed['rollover'] = {'status': 'unresolved', 'update_id': command['attempt']['update_id']}
            for task in observed.get('tasks', {}).values():
                task['eligible'] = False
    selected = readback_task(opening)
    training = training_readback_task(selected)
    terminal_evidence = readback_reports_terminal(selected)
    if training or (check_commands and (include_task_history or observed['workflow_state_status'] == 'unavailable'
                                        or recipient_task(opening) is not None)):
        try:
            if successor is not None:
                observed['task_observation_history'] = await _read_rollover_task_history(
                    runtime, client, handle, successor, opening, check_commands)
                return observed
            async with asyncio.timeout(runtime.RPC_SECONDS):
                history_scope = {'start_attempt': attempt} if training_assignment_task(opening) is not None else {}
                if observed.get('_original_admission_open') is True:
                    history_scope['check_pending_wake'] = True
                updates, completion, wake, terminal, followup_terminal, assignment = await runtime.read_task_history(
                    client, handle, opening, check_commands, **history_scope)
        except (TimeoutError, ConnectionError, runtime.RPCError):
            if terminal_evidence:
                observed['readback_history_status'] = 'unavailable'
            return observed
        except ValueError as error:
            before_wake = getattr(error, 'verified_before_wake', None)
            unavailable_state = report_history_conflict and observed['workflow_state_status'] == 'unavailable'
            if before_wake is None and not include_task_history and not terminal_evidence and not unavailable_state:
                raise
            conflict = {'task_observation_history_status': 'contradictory', 'task_observation_history_error': str(error)}
            if before_wake is None:
                original_terminal = getattr(error, 'verified_original_terminal', None)
                if terminal_evidence and original_terminal is not None:
                    observed['readback_terminal'] = original_terminal
                return {**observed, **conflict}
            observed.update(conflict)
            if report_history_conflict:
                observed['_wake_history_conflict'] = True
            updates, completion, terminal, followup_terminal = before_wake
            assignment = getattr(error, 'assignment', None)
            wake = None
        if check_commands:
            observed['task_observation_history'] = _task_observation_history(check_commands, updates)
        if completion is not None:
            observed['readback_completion'] = completion
            if training and selected is not None and observed['workflow_state_status'] == 'unavailable':
                # History attests to this original observation. Live admission remains unavailable.
                observed['tasks'] = {selected['task_id']: {**selected, 'status': 'observed',
                                     'receipt': None, 'eligible': False, 'state_source': 'history'}}
        if terminal is not None:
            observed['readback_terminal'] = terminal
        elif terminal_evidence and completion is None:
            observed['readback_history_status'] = 'unresolved'
        if followup_terminal is not None:
            observed['readback_followup_terminal'] = followup_terminal
        if wake is not None and (completion is None or 'recipient' not in completion):
            observed['recipient_history'] = wake
        if assignment is not None:
            observed['assignment_history'] = assignment
    if acceptance_contracts_by_id(opening) and 'task_acceptance' not in observed:
        local_stop = stop_records is not None and stop_records[0] is not None
        stop_receipt = observed.get('stop', {}).get('receipt')
        stopped = local_stop or (stop_receipt is not None and stop_receipt['decision'] == 'accepted')
        expired = resolve('time', time).time() >= opening['plan']['limits']['expires_at']
        observed_checks: dict[str, dict[str, Any]] = {}
        for tid, stages in observed.get('task_observation_history', {}).items():
            term = stages.get('terminal', {})
            if term.get('status') == 'verified' and term.get('receipt') is not None:
                observed_checks[tid] = term['receipt']
        completion = observed.get('readback_completion')
        releases = verified_readback_resource_releases(
            selected, {'status': 'available', **completion} if isinstance(completion, dict) else None)
        try:
            async with asyncio.timeout(runtime.RPC_SECONDS):
                acc_updates, _, projection = await runtime.read_acceptance_history(
                    client,
                    handle,
                    opening,
                    output['attempt_sha256'],
                    observed_receipts=observed_checks if observed_checks else None,
                    verified_resource_releases=releases,
                    stop_requested=stopped,
                    expired=expired,
                    authority_revoked=authority_revoked,
                )
        except (TimeoutError, ConnectionError, runtime.RPCError):
            observed['acceptance_history_status'] = 'unavailable'
        except ValueError:
            if not report_history_conflict:
                raise
            observed['acceptance_history_status'] = 'contradictory'
        else:
            observed['acceptance_history_status'] = 'verified'
            observed['acceptance_history'] = acc_updates
            observed['task_acceptance'] = projection
    return observed


def _task_observation_history(commands, updates=None, *, unobserved='unavailable', unread=()):
    """Project original attempts without interpreting live task state."""
    history = {}
    for command in commands:
        intent, attempt = command['intent'], command['attempt']
        stage = 'waiting' if intent['operation'] == 'wait_check' else 'terminal'
        update_id = attempt['update_id']
        entry = {'run_id': intent['run_id'], 'update_id': update_id, 'receipt': None,
                 'status': unobserved if updates is None or update_id in unread else 'unresolved'}
        if updates is not None and update_id in updates:
            entry.update(updates[update_id])
        history.setdefault(intent['task_id'], {})[stage] = entry
    return history


def _include_unobserved_tasks(opening, output):
    """Keep frozen tasks visible without inferring live readiness from History."""
    declared = tasks_by_id(opening)
    if not declared:
        return
    views = output.setdefault('tasks', {})
    history = output.get('task_observation_history', {})
    completion = output.get('readback_completion', {})
    for task_id, task in declared.items():
        if task_id in views:
            continue
        stages = history.get(task_id, {})
        receipts = {stage: entry['receipt'] for stage, entry in stages.items() if entry['status'] == 'verified'}
        terminal, waiting = receipts.get('terminal'), receipts.get('waiting')
        late_update = stages.get('terminal', {})
        # A completed read is evidence of admission only when the Workflow acted on it.
        admitted = (waiting is not None and task.get('wake_on_observe') is True and completion.get('task_id') == task_id
                    and ('recipient' in completion or (late_update.get('status') == 'failed'
                                                       and late_update.get('reason') == READBACK_ALREADY_ADMITTED)))
        status = 'observed' if terminal is not None or admitted else 'waiting_job' if waiting is not None else 'unknown'
        view = {**task, 'status': status, 'state_source': 'history' if receipts else 'frozen_plan',
                'eligible': False, 'receipt': terminal}
        if task['source'].get('pending') is True:
            view['waiting_receipt'] = waiting
        views[task_id] = view


async def _run_original_reader(read):
    cancelled = Event()
    reader = asyncio.create_task(asyncio.to_thread(read, cancelled.is_set))
    try:
        return await asyncio.shield(reader)
    except asyncio.CancelledError:
        cancelled.set()
        reaped = asyncio.gather(reader, return_exceptions=True)
        while not reaped.done():
            try:
                await asyncio.shield(reaped)
            except asyncio.CancelledError:
                continue
        raise


def _first_wait_unrecorded(files, opening, attempt, run_id, task_id, *, require_open):
    """Recheck the original attempts after the native observation completes."""
    try:
        selected, current_attempt, result = files.load()
        if selected != opening or current_attempt != attempt:
            return False
        if attempt is None:
            return not require_open
        target_run = result['run_id'] if result is not None else run_id
        _, commands = files.load_checks(opening, attempt, target_run)
        if require_open and (target_run is None or resolve('time', time).time() >= opening['plan']['limits']['expires_at']
                             or files.load_stop(opening, attempt, result)[0] is not None):
            return False
    except (OSError, ValueError):
        return False
    return not any(command['intent']['task_id'] == task_id for command in commands)


async def _task_evidence(registration, home, task, terminal, readback, *, first_wait=False):
    """Join one original native read with the frozen task and verified Update outcome."""
    from ergora.development import native as development_native
    from ergora.native.resources import validate_installation
    from ergora.runtime.action_observations import FixedCheckJobIdentityError, FixedCheckStatus, observe

    development_native.register_action_observers()

    source = task['source']
    action = FixedCheckStatus(source['operation_id'], source['job_sha256'])
    clock = resolve('time', time)

    def read(stopped):
        installation = registration['registration']['definition']['execution']['installation']
        validate_installation(Path(installation))
        try:
            return observe(action, registration, home, deadline=clock.monotonic() + 20, stop_requested=stopped)
        except KeyboardInterrupt:
            raise ValueError('Original fixed-check status read was cancelled') from None

    evidence = {'task_id': task['task_id'], 'depends_on': task['depends_on'], 'source': source,
                'native_job': None, 'correlation': 'unavailable'}
    try:
        job = await resolve('_run_original_reader', _run_original_reader)(read)
    except FixedCheckJobIdentityError as error:
        return {**evidence, 'correlation': 'contradictory', 'different_fields': ['job_sha256'],
                'native_read_error': str(error)}
    except (OSError, ValueError, TimeoutError) as error:
        return {**evidence, 'native_read_error': str(error)}
    evidence['native_job'] = job
    evidence['native_observation_sha256'] = identity(job)

    fields = FIXED_TASK_LOCATOR
    if job['status'] == 'request_not_observed':
        # The native owner has only the authorization when the request is missing.
        fields = tuple(key for key in fields if key in job)
    differences = [key for key in fields if job.get(key) != source[key]]
    if differences:
        return {**evidence, 'correlation': 'contradictory', 'different_fields': differences}
    if job['status'] in ('request_not_observed', 'unknown'):
        return evidence

    receipt = terminal['receipt'] if terminal is not None and terminal['status'] == 'verified' else None
    expected = receipt.get('job', source) if receipt is not None else readback or source
    if expected.get('pending') is not True:
        expected_fields = {'status': 'succeeded', 'cleanup_confirmed': True, 'stop_requested': False,
                           **{key: expected[key] for key in FIXED_CHECK_TERMINAL}}
        differences = [key for key, value in expected_fields.items() if job.get(key) != value]
        if differences:
            return {**evidence, 'correlation': 'contradictory', 'different_fields': differences}
    admitted = receipt or readback
    if admitted is None:
        evidence['correlation'] = 'pending'
        if not first_wait:
            return evidence
        if job['status'] == 'succeeded' and task.get('admit_completed_before_first_wait') is not True:
            blocker = {'reason': 'original_job_terminal'}
        elif (job['status'] in (*PENDING_JOB_STATES, 'succeeded')
              and clock.time() >= (cutoff := fixed_owner_cutoff(task))):
            blocker = ({'reason': 'original_wait_window_elapsed', 'cutoff_at': cutoff}
                       if task.get('owner_notice_through_deadline') is True else
                       {'reason': 'original_wait_due_elapsed', 'due_at': cutoff})
        else:
            return evidence
        try:
            observed, _ = resolve('original_check_evidence', original_check_evidence)(
                {'project': registration['id']}, task, job,
            )
        except ValueError:
            return evidence
        evidence['first_wait_blocker'] = {**blocker, 'observation_sha256': observed}
        return evidence
    correlation = 'matched' if admitted['observation_sha256'] == evidence['native_observation_sha256'] else 'different_observation'
    return {**evidence, 'correlation': correlation}
