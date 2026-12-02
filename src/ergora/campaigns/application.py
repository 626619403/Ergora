"""Local operator entry points for one immutable campaign plan and original start."""

import asyncio
import hmac
import logging
import os
import sqlite3
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

from ergora.campaigns.records import (
    ACCEPTANCE_TERMINAL_OUTCOMES,
    ACCEPTANCE_UPDATE_PREFIX,
    ASSIGNMENT_ATTEMPT,
    CLAIM_UPDATE_PREFIX,
    EXTERNAL_NOTICE_RECORD,
    FIXED_CHECK_TERMINAL,
    FIXED_TASK_LOCATOR,
    FIXED_TASK_UPDATE_PREFIX,
    PENDING_JOB_STATES,
    READBACK_ALREADY_ADMITTED,
    ROLLOVER_UPDATE_PREFIX,
    SCREEN_OWNER_NOTICE_RECORD,
    WORKFLOW_TYPE,
    CampaignFiles,
    acceptance_contracts_by_id,
    acceptance_intent,
    acceptance_record_name,
    assignment_task,
    attempt_document,
    check_intent,
    check_record_name,
    claim_intent,
    claim_record_name,
    external_notice_scope,
    fixed_check_acceptance_decision,
    fixed_check_publisher_actor,
    fixed_owner_cutoff,
    fixed_owner_update_id,
    identity,
    local_readback_stop,
    original_check_evidence,
    project_selection,
    read_external_notice_payload,
    read_plan,
    readback_reports_terminal,
    readback_task,
    recipient_task,
    require_assignment_bindings,
    require_assignment_successor,
    require_check_project,
    require_same_successor,
    require_screen_owner_notice,
    require_training_assignment_wait,
    result_document,
    rollover_intent,
    rollover_task,
    safe_id,
    screen_owner_notice,
    screen_owner_notice_task,
    screen_owner_reap_digest,
    sha256,
    stop_intent,
    successor_dedup_key,
    tasks_by_id,
    training_assignment_task,
    training_readback_task,
    update_attempt,
    uuid_text,
    validate_acceptance_command,
    validate_claim_command,
    verified_readback_resource_releases,
    verify_registration,
    worker_queue,
    workflow_id,
)
from ergora.storage.assets import decode_record, read_regular_bytes
from ergora.storage.state import State, file_lock


def _temporal():
    try:
        from ergora.campaigns import workflow
    except ModuleNotFoundError as error:
        if error.name != 'temporalio':
            raise
        raise ValueError('Online campaign operations require the existing ergora[temporal] extra') from error
    return workflow


def _opening(files, revision, plan, plan_sha, selection, bindings=None):
    creation_id = str(uuid4())
    result = {'schema_version': 1, 'mode': 'record_only', 'control_home': str(files.home), 'project': files.project,
            'project_revision': revision, 'campaign': files.campaign, 'actor': files.actor, 'plan': plan,
            'plan_sha256': plan_sha, 'plan_document_sha256': identity(plan), 'creation_id': creation_id,
            'task_queue': worker_queue(files.project, files.campaign, selection['scheduler'], creation_id),
            'workflow_id': workflow_id(files.project, files.campaign), 'workflow_type': WORKFLOW_TYPE, **selection}
    if bindings:
        result.update(mode='codex_recipient', **bindings)
    return result


def _freeze_recipients(state, files, revision, plan):
    task = recipient_task({'plan': plan})
    if task is None:
        return {}
    from ergora.agents.runs import prepare_campaign_recipient
    from ergora.configuration.projects import native_authority_revision

    bindings = {'recipient_binding': prepare_campaign_recipient(state, files.project, revision, task['recipient'])}
    assigned = assignment_task({'plan': plan})
    if assigned is not None:
        selected = prepare_campaign_recipient(state, files.project, revision, assigned['recipient'])
        grant = plan['assignment']['assignee']
        require_assignment_bindings(bindings['recipient_binding'], selected, grant['role'])
        if native_authority_revision(state.project(files.project), grant['role']) != grant['generation']:
            raise ValueError('Campaign recipients must use the same original assignee permission generation')
        bindings['assignment_binding'] = selected
    return bindings


def _future(opening):
    remaining = opening['plan']['limits']['expires_at'] - time.time()
    if remaining <= 0:
        raise ValueError('Original campaign plan expiry has passed')
    return remaining


async def _read_training_assignment_wait(state, files, opening, task):
    from ergora.runtime.action_observations import TrainingPendingExecution, observe
    from ergora.training import native as training_native

    training_native.register_action_observers()

    project = state.project(opening['project'])
    if project['revision'] != opening['project_revision']:
        raise ValueError('Original Campaign project revision changed before its training wait was observed')
    remaining = min(opening['plan']['limits']['expires_at'], task['readback']['deadline_at']) - time.time()
    if remaining <= 0:
        raise ValueError('Original Campaign training assignment window has passed')
    deadline = time.monotonic() + remaining
    selection = TrainingPendingExecution(**task['source']['locator'])

    def read(stopped):
        try:
            return observe(selection, project, state.root, deadline=deadline,
                           stop_requested=lambda: stopped() or files._read('stop-intent') is not None,
                           supervised_cleanup=lambda _: None)
        except (KeyboardInterrupt, TimeoutError):
            raise ValueError('Original Campaign training wait observation ended before confirmation') from None

    return require_training_assignment_wait(opening, await _run_original_reader(read))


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
        require_check_project(state, opening)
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
    observed = await _observe(runtime, output, client, handle, description, opening, stop_records, read_state,
                              successor=successor, include_admission=include_release_advisory,
                              authority_revoked=authority_revoked)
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
        expired = time.time() >= opening['plan']['limits']['expires_at']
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


def _assignment_status(state, files, opening, start, result, *, history=None):
    from ergora.agents import runs
    from ergora.campaigns.recipient_gate import RecipientGate, assignment_refusal, stopped_receipt

    plan = opening['plan']['assignment']
    claim = files._read(ASSIGNMENT_ATTEMPT) if start is not None else None
    selected = plan['next_task']['recipient']
    original_id = runs._continuation_run_id(selected['session_id'], selected['intent_id'])
    if history is not None and 'outcome' in history and history['outcome'].get('native_run_id') != original_id:
        raise ValueError('Campaign independent task History names a different native turn')
    output = {'assignee': plan['assignee'], 'waiting_task_id': plan['waiting_task_id'],
              'task_id': plan['next_task']['task_id'], 'claim': None, 'native_receipt': None,
              'slot_status': 'unclaimed', 'release': None, 'history': history}
    if claim is None:
        return output
    gate = RecipientGate(files, opening, start, result, claim)
    if history is not None and 'intent' in history and history['intent'] != gate.intent:
        raise ValueError('Saved Campaign independent task claim differs from its original History')
    # A visible A1 release depends on stopped A2. Observe A2 after that dependent record.
    resumed = files._read('recipient-attempt')
    refusal = assignment_refusal(files, claim)
    native = runs.campaign_recipient_receipt(state, gate)
    release = None
    if resumed is not None:
        RecipientGate(files, opening, start, result, resumed)
        release = resumed['slot_release']
        if 'run_id' in release and (not stopped_receipt(native)
                or release['request_sha256'] != native['run']['request_sha256']):
            raise ValueError('Campaign assignment release differs from its original stopped native request')
    elif refusal is not None and native['dispatch'] == 'unrecorded':
        release = {'status': 'refused', 'attempt_sha256': identity(claim)}
    elif stopped_receipt(native):
        try:
            with runs.released_campaign_slot(state, files.project, gate.declaration['session_id'], native['run_id'],
                                             gate.binding, require_latest=False) as observed:
                release = observed
        except BlockingIOError:
            pass
        except (OSError, ValueError) as error:
            output['release_error'] = str(error)
    return {**output, 'claim': claim, 'native_receipt': native,
            'slot_status': 'released' if release is not None else 'claimed', 'release': release,
            **({'refusal': refusal} if refusal is not None else {})}


def _assignment_without_release(assignment):
    claim = assignment['claim']
    history = assignment['history'] or {}
    native = assignment['native_receipt'] or {}
    run = native.get('run') or {}
    return (claim is not None and assignment['slot_status'] == 'claimed' and assignment['release'] is None
            and 'release_error' not in assignment and 'refusal' not in assignment
            and history.get('intent') == claim['intent'] and history.get('status') not in ('blocked', 'contradictory')
            and native.get('dispatch') == 'accepted' and run.get('status') not in (None, 'unknown')
            and run.get('role') == assignment['assignee']['role'] and run.get('stop_request') is None)


def _assignment_release_unobserved(state, files, opening, attempt, result, output, original, selected):
    from ergora.agents import native_sources, runs
    from ergora.configuration.projects import native_authority_revision

    assignment = output['assignment']
    if not _assignment_without_release(assignment):
        return False
    readback = output.get('tasks', {}).get(assignment['waiting_task_id'], {}).get('readback_observation')
    if (result is None or result['run_id'] != original['intent']['run_id']
            or output['stop']['status'] != 'not_recorded' or readback != original['intent']['source']):
        return False
    try:
        session_id, parent_id = selected['session_id'], selected['parent_run_id']
        parent = native_sources.record(state, files.project, parent_id)
        session = runs.inspect_session(state, files.project, session_id, after=parent['session']['ordinal'], limit=1,
                                       verify_executable=False)
        binding = opening['recipient_binding']
        role = binding['role']
        if (session['can_continue'] is not True or session['latest_run'] != parent_id or session['role'] != role
                or len(session['turns']) != 1):
            return False
        turn = session['turns'][0]
        if (turn['id'] != parent_id or turn['execution_stopped'] is not True or turn['role'] != role
                or turn['context_digest'] != binding['context_digest']
                or turn.get('native_session', {}).get('id') != binding['native_id']):
            return False
        current = require_check_project(state, opening)
        if assignment['assignee'] != {'role': role, 'generation': native_authority_revision(current, role)}:
            return False
        payload = Path(binding['payload_executable']).stat(follow_symlinks=False)
        if (payload.st_dev, payload.st_ino, payload.st_size) != (binding['device'], binding['inode'], binding['size']):
            return False
        latest = _assignment_status(state, files, opening, attempt, result, history=assignment['history'])
        if latest['claim'] != assignment['claim'] or not _assignment_without_release(latest):
            return False
        observed = runs.continuation_receipt(state, files.project, session_id, parent_id, selected['intent_id'])
        return (observed['dispatch'] == 'unrecorded' and files._read('recipient-attempt') is None
                and files.load_stop(opening, attempt, result)[0] is None
                and time.time() < opening['plan']['limits']['expires_at'])
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def _recipient_status(state, files, opening, attempt, result, output):
    wake_conflict = output.pop('_wake_history_conflict', False)
    admission_open = output.pop('_original_admission_open', False)
    recipient_decl = recipient_task(opening) if opening is not None else None
    if opening is None or recipient_decl is None:
        return output
    if assignment_task(opening) is not None:
        output['assignment'] = _assignment_status(state, files, opening, attempt, result,
                                                  history=output.pop('assignment_history', None))
    original = output.pop('recipient_history', None) or output.get('readback_completion', {}).get('recipient')
    pending_wake = original.pop('_verified_pending_activity', False) if original is not None else False
    local_attempt = files._read('recipient-attempt') if attempt is not None else None
    selected = recipient_decl['recipient']
    wake = {'status': 'unknown' if wake_conflict else 'awaiting_readback',
            'intent': None, 'native_receipt': None, 'history': original}
    if original is not None:
        wake.update(status=original['status'], intent=original['intent'])
        if 'outcome' in original:
            from ergora.agents.runs import _continuation_run_id

            expected = _continuation_run_id(selected['session_id'], selected['intent_id'])
            if original['outcome'].get('native_run_id') != expected:
                raise ValueError('Original Campaign recipient outcome names a different native turn')
            if original['status'] == 'blocked':
                wake['reason'] = original['outcome']['reason']
    if local_attempt is not None:
        from ergora.agents.runs import continuation_receipt
        from ergora.campaigns.recipient_gate import RecipientGate

        gate = RecipientGate(files, opening, attempt, result, local_attempt)
        if original is not None and original['intent'] != gate.intent:
            raise ValueError('Saved Campaign recipient attempt differs from its original History')
        receipt = continuation_receipt(state, files.project, selected['session_id'], selected['parent_run_id'], selected['intent_id'])
        if receipt['run_id'] != local_attempt['native_run_id']:
            raise ValueError('Campaign native receipt names a different original turn')
        run = receipt['run']
        if run is not None and (run['submitted'] != gate.submission() or run['context_digest'] != gate.binding['context_digest']):
            raise ValueError('Campaign native receipt does not bind the original selected recipient')
        wake.update(intent=gate.intent, native_receipt=receipt)
        if receipt['dispatch'] in ('unrecorded', 'incomplete'):
            blocked = receipt['dispatch'] == 'unrecorded' and original is not None and original['status'] == 'blocked'
            wake['status'] = 'blocked' if blocked else 'unknown'
            if not blocked:
                wake.pop('reason', None)
        else:
            wake['status'] = 'observed'
            wake.pop('reason', None)
    elif wake['status'] in ('awaiting_readback', 'scheduled'):
        stopped = output['stop']['status'] != 'not_recorded'
        expired = time.time() >= opening['plan']['limits']['expires_at']
        if stopped or expired:
            wake.update(status='blocked' if original is None else 'unknown', reason='stopped' if stopped else 'expired')
    if (admission_open is True and pending_wake is True and not wake_conflict and local_attempt is None and 'assignment' in output
            and _assignment_release_unobserved(state, files, opening, attempt, result, output, original, selected)):
        output['assignment']['release_unobserved'] = True
    return {**output, 'recipient': wake}


def _goal_proof(output: dict, task_id: str, evidence: dict) -> str | None:
    receipt = output.get('tasks', {}).get(task_id, {}).get('receipt')
    if receipt is None:
        terminal = output.get('task_observation_history', {}).get(task_id, {}).get('terminal', {})
        if terminal.get('status') == 'verified':
            receipt = terminal.get('receipt')
    if receipt is None:
        return None
    digest = identity(receipt)
    if any(ref['work_unit_id'] == task_id and ref['receipt_sha256'] == digest for ref in evidence.values()):
        return digest
    return None


def _goal_status(output: dict) -> dict | None:
    plan = output.get('plan', {})
    if 'goal_policy' not in plan:
        return None
    parent_id = plan['goal_policy']['parent_task_id']
    task_id = plan['tasks'][0]['task_id']
    view = output.get('task_acceptance', {}).get(parent_id, {})
    goal = {'parent_task_id': parent_id, 'task_id': task_id, 'status': view.get('parent_outcome', 'unobserved')}
    for key in ('state_source', 'launch_block_reason'):
        if key in view:
            goal[key] = view[key]
    if goal['status'] == 'accepted':
        receipt_sha = _goal_proof(output, task_id, view['evidence_by_id'])
        if receipt_sha is None:
            goal['status'] = 'unverified'
        else:
            goal.update(status='completed', receipt_sha256=receipt_sha)
        return goal
    if goal['status'] in ACCEPTANCE_TERMINAL_OUTCOMES:
        return goal

    stop = output.get('stop', {}).get('receipt')
    if stop is not None and stop['decision'] == 'accepted':
        goal.update(status='stopped', launch_block_reason='stop_requested')
    elif (output.get('workflow_state', {}).get('phase') == 'expired'
          or view.get('launch_block_reason') == 'deadline_expired'):
        goal.update(status='expired', launch_block_reason='deadline_expired')
    return goal


async def status(state: State, project: str, campaign: str, *, online: bool = False, task_id: str | None = None) -> dict:
    """Read the saved evidence, optionally observing the verified original Workflow on the saved route."""
    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    stop_records = (None, None, None)
    registration = verify_registration(state, opening) if opening is not None else None
    task = None
    if task_id is not None:
        task = tasks_by_id(opening).get(task_id) if opening is not None else None
        if task is None:
            raise ValueError('Campaign task is absent from the original frozen plan')
    if attempt is not None:
        # A concurrent writer may start and stop after a prepared-only snapshot.
        stop_records = files.load_stop(opening, attempt, result)
    local_fence = opening is not None and local_readback_stop(opening)
    output = {**_snapshot(files, opening, attempt, result), 'stop': _stop_snapshot(stop_records, local_fence=local_fence)}
    if attempt is not None:
        run_id = output['run_id']
        if run_id is None and stop_records[0] is not None:
            run_id = stop_records[0]['run_id']
        run_id, check_commands = files.load_checks(opening, attempt, run_id)
        acceptance_commands: list[dict[str, Any]] = []
        if opening is not None and acceptance_contracts_by_id(opening):
            run_id, acceptance_commands = files.load_acceptances(opening, attempt, run_id)
        selected = readback_task(opening)
        if (result is not None and selected is not None and 'github_actions_notice' in selected
                and task_id in (None, selected['task_id'])):
            notice_view = {'status': 'not_received', 'task_id': selected['task_id'], 'run_id': result['run_id'],
                           'due_at': selected['readback']['due_at']}
            try:
                notice = files.load_external_notice(opening, result['run_id'], selected)
            except (OSError, ValueError):
                notice_view['status'] = 'unavailable'
            else:
                if notice is not None:
                    notice_view.update(status='received', receipt=notice)
            output['external_notice'] = notice_view
        if (result is not None and selected is not None and screen_owner_notice_task(selected)
                and task_id in (None, selected['task_id'])):
            notice_view = {'status': 'not_saved', 'task_id': selected['task_id'], 'run_id': result['run_id'],
                           'due_at': selected['readback']['due_at']}
            try:
                notice = files._read(SCREEN_OWNER_NOTICE_RECORD)
                if notice is not None:
                    require_screen_owner_notice(opening, result['run_id'], selected, notice)
                    notice_view.update(status='saved', reap_record_sha256=notice['reap_record_sha256'])
            except (OSError, ValueError):
                notice_view['status'] = 'unavailable'
            output['screen_owner_notice'] = notice_view
        if rollover_task(opening) is not None:
            command = files.load_rollover(opening, attempt, run_id)
            if command is not None:
                output['rollover'] = {'status': 'unavailable' if online else 'not_requested',
                                      'update_id': command['attempt']['update_id']}
        if online:
            assert opening is not None
            assigned_training = training_assignment_task(opening)
            revoked = _authority_revoked(state, opening) if acceptance_contracts_by_id(opening) else False
            output = await _read_original(_temporal(), output, opening, attempt, run_id, read_state=True,
                                          stop_records=stop_records, check_commands=check_commands,
                                          include_task_history=task is not None, files=files, report_history_conflict=True,
                                          include_release_advisory=(assigned_training is not None
                                              and task_id in (None, assigned_training['task_id'])),
                                          authority_revoked=revoked)
            if (check_commands and (task is not None or output['workflow_state_status'] != 'observed')
                    and 'task_observation_history' not in output):
                output['task_observation_history'] = _task_observation_history(check_commands)
            for view in output.get('tasks', {}).values():
                if view['receipt'] is None and not training_readback_task(view):
                    target = output.get('current_run_id', output['run_id'])
                    command = files.load_check(opening, attempt, target, view)
                    if command is None and view['source'].get('pending') is True and view['waiting_receipt'] is None:
                        command = files.load_check(opening, attempt, output['run_id'], view, waiting=True)
                    if command is not None:
                        update_id = command['attempt']['update_id']
                        terminal = output.get('task_observation_history', {}).get(view['task_id'], {}).get('terminal', {})
                        outcome = ('failed' if terminal.get('reason') == READBACK_ALREADY_ADMITTED else 'unknown')
                        view.update(eligible=False, attempt_status=outcome, update_id=update_id)
        elif check_commands:
            output['task_observation_history'] = _task_observation_history(check_commands, unobserved='not_requested')
        if not online and acceptance_commands:
            output['acceptance_attempts'] = [
                {
                    'update_id': command['attempt']['update_id'],
                    'run_id': command['intent']['run_id'],
                    'parent_task_id': command['intent']['decision']['parent_task_id'],
                    'work_unit_id': command['intent']['decision']['work_unit_id'],
                    'parent_outcome': command['intent']['decision']['parent_outcome'],
                    'status': 'not_requested',
                }
                for command in acceptance_commands
            ]
    if task is not None and not training_readback_task(task):
        history = output.get('task_observation_history', {}).get(task_id, {})
        readback = output.get('readback_completion') if task.get('wake_on_observe') is True else None
        view = output.get('tasks', {}).get(task_id, {})
        first_wait = (task.get('arm_wait_on_worker') is True and not history
                      and not any(view.get(field) is not None for field in ('receipt', 'waiting_receipt', 'update_id')))
        evidence = await _task_evidence(registration, state.root, task, history.get('terminal'), readback,
                                        first_wait=first_wait)
        blocker = evidence.get('first_wait_blocker')
        if blocker is not None:
            late_wait = blocker['reason'] != 'original_job_terminal'
            closed = (output['stop']['status'] != 'not_recorded'
                      or output['remote_status'] == 'original_not_found'
                      or output.get('temporal_status') not in (None, 'RUNNING'))
            if (late_wait and closed) or not _first_wait_unrecorded(
                    files, opening, attempt, output['run_id'], task_id, require_open=late_wait):
                evidence.pop('first_wait_blocker')
        output['task_evidence'] = evidence
    if online and attempt is not None and output['stop']['status'] == 'not_recorded':
        # A STOP can be published while the Workflow or original Job reader is outstanding.
        latest_stop = files.load_stop(opening, attempt, result)
        if latest_stop[0] is not None:
            output['stop'] = _stop_snapshot(latest_stop, local_fence=local_fence)
            _project_stop_admission(opening, output, local_stop=True)
    output = _recipient_status(state, files, opening, attempt, result, output)
    if opening is not None:
        _include_unobserved_tasks(opening, output)
    goal = _goal_status(output)
    if goal is not None:
        output['goal_mode'] = goal
    return output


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
        if require_open and (target_run is None or time.time() >= opening['plan']['limits']['expires_at']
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

    def read(stopped):
        installation = registration['registration']['definition']['execution']['installation']
        validate_installation(Path(installation))
        try:
            return observe(action, registration, home, deadline=time.monotonic() + 20, stop_requested=stopped)
        except KeyboardInterrupt:
            raise ValueError('Original fixed-check status read was cancelled') from None

    evidence = {'task_id': task['task_id'], 'depends_on': task['depends_on'], 'source': source,
                'native_job': None, 'correlation': 'unavailable'}
    try:
        job = await _run_original_reader(read)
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
              and time.time() >= (cutoff := fixed_owner_cutoff(task))):
            blocker = ({'reason': 'original_wait_window_elapsed', 'cutoff_at': cutoff}
                       if task.get('owner_notice_through_deadline') is True else
                       {'reason': 'original_wait_due_elapsed', 'due_at': cutoff})
        else:
            return evidence
        try:
            observed, _ = original_check_evidence({'project': registration['id']}, task, job)
        except ValueError:
            return evidence
        evidence['first_wait_blocker'] = {**blocker, 'observation_sha256': observed}
        return evidence
    correlation = 'matched' if admitted['observation_sha256'] == evidence['native_observation_sha256'] else 'different_observation'
    return {**evidence, 'correlation': correlation}


async def _check_new_plan(state, files, revision, plan):
    selected = project_selection(state, state.project(files.project), revision, plan=plan)
    candidate = {'project': files.project, 'project_revision': revision, 'plan': plan, **selected,
                 **_freeze_recipients(state, files, revision, plan)}
    _future(candidate)
    task = training_assignment_task(candidate)
    if task is not None:
        candidate['training_wait'] = await _read_training_assignment_wait(state, files, candidate, task)
        _future(candidate)
    return candidate


def _require_original_plan(opening, revision, plan_sha, plan):
    if (opening['project_revision'] != revision or opening['plan_sha256'] != plan_sha
            or opening['plan_document_sha256'] != identity(plan)):
        raise ValueError('Campaign ID already binds a different original plan or project revision')


async def preview(state: State, project: str, campaign: str, path: Path, revision: int, plan_sha: str) -> dict:
    """Check local admission inputs without saving or contacting the Campaign scheduler."""
    if type(revision) is not int or revision < 1 or not sha256(plan_sha):
        raise ValueError('Campaign preview requires a positive --revision and a lowercase --plan-sha256')
    files = CampaignFiles(state.root, project, campaign)
    plan = read_plan(path, plan_sha)
    opening, attempt, result = files.load()
    if opening is not None:
        _require_original_plan(opening, revision, plan_sha, plan)
        verify_registration(state, opening)
        original = _snapshot(files, opening, attempt, result)
        if original.pop('recipient_execution_authorized', False):
            original['original_recipient_authorized'] = True
        return {**original, 'next_action': 'read_original_status'}

    candidate = await _check_new_plan(state, files, revision, plan)
    return {**_snapshot(files, None, None, None), 'status': 'local_checks_passed', 'next_action': 'confirm_create',
            'plan_sha256': plan_sha, **candidate,
            'mode': 'codex_recipient' if 'recipient_binding' in candidate else 'record_only',
            'expires_at': plan['limits']['expires_at']}


async def create(state: State, project: str, campaign: str, path: Path, revision: int, plan_sha: str,
                 *, confirm: bool) -> dict:
    """Save one original dispatch before its bounded Start RPC; repeats only reconcile it."""
    if confirm is not True or type(revision) is not int or revision < 1 or not sha256(plan_sha):
        raise ValueError('Campaign creation requires --confirm, a positive --revision and a lowercase --plan-sha256')
    files = CampaignFiles(state.root, project, campaign)
    plan = read_plan(path, plan_sha)
    runtime = _temporal()
    opening, _, _ = files.load()
    training_wait = None
    if opening is None:
        # Reject unsupported or stale authorization before creating the campaign namespace.
        training_wait = (await _check_new_plan(state, files, revision, plan)).get('training_wait')
    files.ensure_directory()
    with file_lock(files.lock, blocking=False):
        opening, attempt, result = files.load()
        if opening is None:
            with State(state.root).connect() as db:
                db.execute('BEGIN IMMEDIATE')
                selected = project_selection(state, state.project(project), revision, plan=plan)
                opening = _opening(files, revision, plan, plan_sha, selected, _freeze_recipients(state, files, revision, plan))
                if training_wait is not None:
                    opening['training_wait'] = require_training_assignment_wait(opening, training_wait)
                _future(opening)
                files.write('start-intent', opening)
        else:
            _require_original_plan(opening, revision, plan_sha, plan)
        verify_registration(state, opening)
        output = _snapshot(files, opening, attempt, result)
        client = None
        acknowledged_run = output['run_id']
        attempted_here = attempt is None
        if attempted_here:
            try:
                async with asyncio.timeout(min(runtime.RPC_SECONDS, _future(opening))):
                    client = await runtime.connect(opening)
            except (TimeoutError, ConnectionError, runtime.RPCError):
                return {**output, 'remote_status': 'unavailable', 'remote_error': 'connection_before_attempt'}
            task = training_assignment_task(opening)
            if task is not None:
                current_wait = await _read_training_assignment_wait(state, files, opening, task)
                if current_wait != opening['training_wait']:
                    raise ValueError('Original Campaign pending training proof changed before its first attempt')
            with State(state.root).connect() as db:
                db.execute('BEGIN IMMEDIATE')
                selected = project_selection(state, state.project(project), revision, plan=plan)
                if any(opening[key] != value for key, value in selected.items()):
                    raise ValueError('Original project registration or scheduler changed before attempt')
                bindings = {key: opening[key] for key in ('recipient_binding', 'assignment_binding') if key in opening}
                if bindings and _freeze_recipients(state, files, revision, plan) != bindings:
                    raise ValueError('Frozen Campaign recipient changed before the original attempt')
                _future(opening)
                attempt = attempt_document(opening, str(uuid4()))
                files.write('start-attempt', attempt)
            output = _snapshot(files, opening, attempt, None)
            remaining = opening['plan']['limits']['expires_at'] - time.time()
            if remaining <= 0:
                return {**output, 'remote_status': 'unavailable', 'remote_error': 'expiry_after_dispatch_checkpoint'}
            try:
                async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                    received_run = await runtime.start(client, opening, attempt)
                    if uuid_text(received_run):
                        acknowledged_run = received_run
            except (TimeoutError, ConnectionError, runtime.RPCError):
                # An interrupted or ambiguous Start may already have been accepted. Never resend it.
                pass
        observed = await _read_original(runtime, output, opening, attempt, acknowledged_run, client=client)
        if observed['remote_status'] != 'original_observed':
            return observed
        if result is None:
            files.write('start-result', result_document(opening, attempt, observed['run_id']))
        return {**observed, 'status': 'created' if attempted_here and acknowledged_run else 'observed',
                'result_saved': True}


async def rollover(state: State, project: str, campaign: str, *, confirm: bool) -> dict:
    if confirm is not True:
        raise ValueError('Campaign rollover requires explicit --confirm')
    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    if result is None:
        raise ValueError('Campaign rollover requires a saved original first Run')
    task = rollover_task(opening)
    if task is None:
        raise ValueError('The original Campaign plan did not opt in to one manual fixed-check rollover')
    runtime = _temporal()
    first_run = result['run_id']
    assert opening is not None and attempt is not None
    with file_lock(files.lock, blocking=False):
        command = files.load_rollover(opening, attempt, first_run)
        if command is None:
            require_check_project(state, opening)
            if any(files.load_stop(opening, attempt, result)):
                raise ValueError('Campaign rollover is fenced by its original STOP')
            expires_at = opening['plan']['limits']['expires_at']
            _require_check_window(expires_at)
            client, handle, description, _ = await _check_run(runtime, files, opening, attempt, first_run)
            waiting = files.load_check(opening, attempt, first_run, task, waiting=True)
            if (waiting is None or files.load_check(opening, attempt, first_run, task) is not None
                    or description.status != runtime.WorkflowExecutionStatus.RUNNING):
                raise ValueError('Campaign rollover requires one unresolved original Job wait')
            receipt = await _read_check(runtime, client, handle, waiting)
            if receipt is None:
                raise ValueError('Campaign rollover requires its verified original waiting decision')
            selected = await _require_ready_check(runtime, handle, description, opening, attempt, task['task_id'])
            if selected['status'] != 'waiting_job' or selected['waiting_receipt'] != receipt:
                raise ValueError('Campaign rollover requires its exact original waiting receipt')
            if not await runtime.rollover_supported(handle, opening):
                raise ValueError('The current Campaign Worker does not support rollover')
            intent = rollover_intent(opening, identity(attempt), first_run, identity(receipt))
            command = {'intent': intent, 'attempt': update_attempt(intent, ROLLOVER_UPDATE_PREFIX + str(uuid4()))}
            with State(state.root).connect() as db:
                db.execute('BEGIN IMMEDIATE')
                require_check_project(state, opening)
                _require_check_window(expires_at)
                files.write('rollover-command', command, before_publish=lambda: _require_check_window(expires_at))
            with suppress(TimeoutError, ConnectionError, runtime.RPCError):
                await runtime.send_rollover(client, command, expires_at=expires_at)
    return await status(state, project, campaign, online=True)


async def stop(state: State, project: str, campaign: str, *, confirm: bool) -> dict:
    """Request one stop on the original Run. A saved attempt only permits readback."""
    if confirm is not True:
        raise ValueError('Campaign stop requires explicit --confirm')
    files = CampaignFiles(state.root, project, campaign)
    _, start_attempt, _ = files.load()
    if start_attempt is None:
        raise ValueError('Campaign stop requires a saved original start attempt')
    files.ensure_directory()
    with file_lock(files.lock, blocking=False):
        opening, start_attempt, start_result = files.load()
        assert opening is not None and start_attempt is not None
        verify_registration(state, opening)
        records = files.load_stop(opening, start_attempt, start_result)
        intent, attempt, result = records
        local_fence = local_readback_stop(opening)
        if local_fence and intent is None:
            original_run = start_result['run_id'] if start_result is not None else files.load_checks(opening, start_attempt, None)[0]
            if original_run is not None:
                # Stop local admission and the original native reaper before depending on the remote Worker.
                intent = stop_intent(opening, identity(start_attempt), original_run)
                files.write('stop-intent', intent)
                records = (intent, attempt, result)
        output = {**_snapshot(files, opening, start_attempt, start_result), 'stop': _stop_snapshot(records, local_fence=local_fence)}
        run_id = output['run_id'] or (intent['run_id'] if intent else None)
        runtime = _temporal()
        try:
            async with asyncio.timeout(runtime.RPC_SECONDS):
                client = await runtime.connect(opening)
                handle, description, successor = await runtime.current(client, files, opening, start_attempt, run_id)
        except runtime.RPCError as error:
            remote_status = 'original_not_found' if error.status == runtime.RPCStatusCode.NOT_FOUND else 'unavailable'
            return {**output, 'remote_status': remote_status, 'remote_error': error.status.name}
        except (TimeoutError, ConnectionError):
            return {**output, 'remote_status': 'unavailable', 'remote_error': 'connection_or_lookup'}
        if attempt is None:
            _require_no_pending_rollover(files, opening, start_attempt, handle, successor)
        if intent is not None and intent['run_id'] != handle.run_id:
            raise ValueError('Campaign STOP is saved for a Run outside its current verified authority')
        if attempt is None and description.status == runtime.WorkflowExecutionStatus.RUNNING:
            if not await runtime.stop_supported(handle, opening):
                output['stop'].update(remote_status='worker_unavailable', retryable=True)
                return await _observe(runtime, output, client, handle, description, opening, records, False, successor=successor)
            if intent is None:
                intent = stop_intent(opening, identity(start_attempt), description.run_id)
                files.write('stop-intent', intent)
            attempt = update_attempt(intent, 'ergora-campaign-stop:' + str(uuid4()))
            files.write('stop-attempt', attempt)
            command = {'intent': intent, 'attempt': attempt}
            try:
                async with asyncio.timeout(runtime.RPC_SECONDS):
                    scope = {'first_run_id': run_id} if successor is not None else {}
                    receipt = await runtime.send_stop(client, command, **scope)
            except (TimeoutError, ConnectionError, runtime.RPCError):
                receipt = None
            if receipt is not None:
                result = {'receipt': receipt}
                files.write('stop-result', result)
            records = (intent, attempt, result)
            output['stop'] = _stop_snapshot(records, local_fence=local_fence)
            observed = await _read_original(runtime, output, opening, start_attempt, run_id, client=client,
                                            read_state=True, stop_records=records, files=files)
        else:
            observed = await _observe(runtime, output, client, handle, description, opening, records, True, successor=successor)
        if result is None and observed['stop']['receipt'] is not None:
            files.write('stop-result', {'receipt': observed['stop']['receipt']})
            observed['stop']['result_saved'] = True
        return observed


class _CheckReadUnavailable(ValueError):
    """A scheduler read did not establish the current original task state."""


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
    if time.time() >= expires_at:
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
    return _check_response(opening, task, command, await _read_check(runtime, client, handle, command))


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

    monotonic_start = time.monotonic()
    remaining = expires_at - time.time()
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

    return await _run_original_reader(read)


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


async def observe_check(state: State, project: str, campaign: str, task_id: str, *, confirm: bool) -> dict:
    """Record one already-authorized original Job observation as the trusted local operator."""
    if confirm is not True:
        raise ValueError('Campaign task observation requires explicit --confirm')
    return await _observe_check(state, project, campaign, task_id, owner_scope=None)


def _acceptance_response(
    opening: dict[str, Any],
    command_id: str,
    command: dict[str, Any],
    receipt: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        'status': 'recorded' if receipt is not None else 'unknown',
        'project': opening['project'],
        'campaign': opening['campaign'],
        'workflow_id': opening['workflow_id'],
        'run_id': command['intent']['run_id'],
        'command_id': command_id,
        'update_id': command['attempt']['update_id'],
        'command_sha256': identity(command),
        'receipt': receipt,
    }


def _reconcile_live_acceptance(
    live_acceptance: Any,
    parent_id: Any,
    update_id: str,
    command_sha: str,
    decision: Any,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Check live workflow acceptance state for duplicate/conflicting commands, terminal immutability, and successor conflicts."""
    if not isinstance(live_acceptance, dict):
        return None, []
    for view in live_acceptance.values():
        if not isinstance(view, dict):
            continue
        existing = view.get('decisions_by_update_id', {}).get(update_id)
        if isinstance(existing, dict):
            if existing.get('command_sha256') != command_sha:
                raise ValueError('Campaign acceptance command conflicts with its original recorded decision')
            return existing.get('receipt'), []
    if not isinstance(parent_id, str) or parent_id not in live_acceptance:
        return None, []
    parent_view = live_acceptance[parent_id]
    if parent_view.get('parent_outcome') in ACCEPTANCE_TERMINAL_OUTCOMES:
        raise ValueError('Terminal parent task acceptance decision cannot be overwritten by another command')
    existing_successors = parent_view.get('successors_by_key', {})
    if isinstance(decision, dict) and isinstance(decision.get('successor_intents'), list):
        for item in decision['successor_intents']:
            if not isinstance(item, dict) or not isinstance(item.get('successor_key'), dict):
                continue
            key = item['successor_key']
            if key.keys() != {'project', 'parent_task_id', 'contract_revision', 'obligation_id'}:
                continue
            prior = existing_successors.get(successor_dedup_key(key))
            if isinstance(prior, dict):
                require_same_successor(prior, item)
    return None, list(parent_view.get('evidence_by_id', {}).values())


async def _reserve_campaign_command(
    files: CampaignFiles,
    state: State,
    opening: dict[str, Any],
    expires_at: int,
    record_name: str,
    command: dict[str, Any],
    *,
    load_existing: Any,
    stopped: Any,
    conflict_message: str,
    closed_message: str,
) -> tuple[dict[str, Any], bool]:
    """Acquire files.lock only for short synchronous local reservation (zero awaits while locked)."""
    files.ensure_directory()
    deadline = min(time.monotonic() + 2.0, time.monotonic() + max(0.05, expires_at - time.time()))
    while True:
        try:
            with file_lock(files.lock, blocking=False):
                saved = load_existing()
                if saved is not None:
                    if identity(saved) != identity(command):
                        raise ValueError(conflict_message)
                    return saved, True
                with State(state.root).connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    _require_check_window(expires_at)
                    require_check_project(state, opening)
                    if stopped():
                        raise ValueError(closed_message)
                    files.write(
                        record_name,
                        command,
                        before_publish=lambda: _require_check_window(expires_at),
                    )
                return command, False
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            await asyncio.sleep(0.01)


async def _submit_campaign_update(
    runtime: Any,
    client: Any,
    handle: Any,
    command: dict[str, Any],
    *,
    expires_at: int,
    first_run_id: str | None,
    successor: Any,
    send_fn: Any,
    read_fn: Any,
) -> dict[str, Any] | None:
    """Send one Campaign Update outside files.lock and reconcile via pinned History if needed."""
    receipt = None
    remaining = expires_at - time.time()
    if remaining > 0:
        with suppress(TimeoutError, ConnectionError, runtime.RPCError):
            async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                scope = {'first_run_id': first_run_id} if successor is not None else {}
                receipt = await send_fn(client, command, expires_at=expires_at, **scope)
    if receipt is None:
        receipt = await read_fn(client, handle, command)
    return receipt


async def record_acceptance(
    state: State,
    project: str,
    campaign: str,
    decision: dict[str, Any],
    *,
    command_id: str,
    confirm: bool,
    authenticated_actor: str | None = None,
    signed_origin: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Validate, atomically reserve locally, and submit one task acceptance decision outside files.lock."""
    if confirm is not True or not safe_id(command_id):
        raise ValueError('Campaign task acceptance requires --confirm and a safe command_id')
    if not isinstance(authenticated_actor, str) or not authenticated_actor.strip():
        raise ValueError('Campaign task acceptance requires an authenticated decision maker')
    parent_id = decision.get('parent_task_id') if isinstance(decision, dict) else None
    if not safe_id(parent_id):
        raise ValueError('Campaign task acceptance requires a safe parent_task_id')
    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    if opening is None or attempt is None:
        raise ValueError('Campaign task acceptance requires a saved original campaign start')
    if signed_origin is not None and (result is None or signed_origin != (identity(attempt), result['run_id'])):
        raise ValueError('Campaign acceptance publication differs from the verified original start and Run')
    if not acceptance_contracts_by_id(opening):
        raise ValueError('Campaign plan has no frozen acceptance_contracts')
    verify_registration(state, opening)
    require_check_project(state, opening)
    expires_at = opening['plan']['limits']['expires_at']
    _require_check_window(expires_at)

    def stopped() -> bool:
        stop_intent_saved, _, saved_stop = files.load_stop(opening, attempt, result)
        return stop_intent_saved is not None or (
            saved_stop is not None and saved_stop['receipt']['decision'] == 'accepted'
        )

    runtime = _temporal()
    first_run_id = result['run_id'] if result is not None else None
    client, handle, description, successor = await _check_run(runtime, files, opening, attempt, first_run_id)
    _require_no_pending_rollover(files, opening, attempt, handle, successor)
    intent = acceptance_intent(opening, identity(attempt), handle.run_id, decision)
    update_id = ACCEPTANCE_UPDATE_PREFIX + command_id
    command: dict[str, Any] = {'intent': intent, 'attempt': update_attempt(intent, update_id)}
    saved = files.load_acceptance(opening, attempt, handle.run_id, command_id)
    if saved is not None:
        if identity(saved) != identity(command):
            raise ValueError('Campaign acceptance command conflicts with its original recorded decision')
        if saved['intent']['decision']['decided_by'] != authenticated_actor:
            raise ValueError('Authenticated caller identity does not match authorized acceptance decider')
        receipt = await runtime.read_acceptance(client, handle, saved)
        if receipt is None and description.status == runtime.WorkflowExecutionStatus.RUNNING and not stopped():
            receipt = await _submit_campaign_update(
                runtime, client, handle, saved, expires_at=expires_at, first_run_id=first_run_id,
                successor=successor, send_fn=runtime.send_acceptance, read_fn=runtime.read_acceptance,
            )
        return _acceptance_response(opening, command_id, saved, receipt)
    if stopped():
        raise ValueError('Campaign no longer admits new task acceptance decisions')
    if description.status != runtime.WorkflowExecutionStatus.RUNNING:
        raise ValueError('Campaign task acceptance requires a running original Campaign Run')
    live_state = await runtime.runtime_status(
        handle, description, opening, start_attempt_sha256=identity(attempt),
        **({'rollover': successor} if successor is not None else {}),
    )
    if live_state.get('workflow_state_status') != 'observed':
        raise ValueError('Campaign task acceptance cannot verify live original workflow state')
    live_tasks = live_state.get('tasks')
    observed_receipts = (
        {
            tid: view['receipt']
            for tid, view in live_tasks.items()
            if isinstance(view, dict) and view.get('receipt') is not None
        }
        if isinstance(live_tasks, dict)
        else {}
    )
    live_acceptance = live_state.get('task_acceptance')
    existing_receipt, prior_refs = _reconcile_live_acceptance(
        live_acceptance, parent_id, update_id, identity(command), decision
    )
    if existing_receipt is not None:
        if decision['decided_by'] != authenticated_actor:
            raise ValueError('Authenticated caller identity does not match authorized acceptance decider')
        return _acceptance_response(opening, command_id, command, existing_receipt)
    validate_acceptance_command(
        opening,
        identity(attempt),
        handle.run_id,
        command,
        prior_evidence_refs=prior_refs,
        prior_work_units=live_acceptance.get(parent_id, {}).get('work_units')
        if isinstance(live_acceptance, dict) else None,
        observed_receipts=observed_receipts,
        authenticated_actor=authenticated_actor,
    )
    reserved, _ = await _reserve_campaign_command(
        files,
        state,
        opening,
        expires_at,
        acceptance_record_name(command_id),
        command,
        load_existing=lambda: files.load_acceptance(opening, attempt, handle.run_id, command_id),
        stopped=stopped,
        conflict_message='Campaign acceptance command conflicts with its original recorded decision',
        closed_message='Campaign no longer admits new task acceptance decisions',
    )
    receipt = await _submit_campaign_update(
        runtime, client, handle, reserved, expires_at=expires_at, first_run_id=first_run_id,
        successor=successor, send_fn=runtime.send_acceptance, read_fn=runtime.read_acceptance,
    )
    return _acceptance_response(opening, command_id, reserved, receipt)


async def publish_fixed_check_acceptance(
    state: State, project: str, campaign: str, payload: Path, signature_file: Path,
) -> dict[str, Any]:
    """Authenticate a named producer of a single verified fixed-check decision."""
    raw = read_regular_bytes(payload, max_bytes=8_192)
    packet = decode_record(raw)
    fields = {'schema_version', 'project', 'campaign', 'attempt_sha256', 'run_id', 'parent_task_id',
              'command_id', 'check_update_id', 'receipt_sha256'}
    if (packet.keys() != fields or type(packet['schema_version']) is not int or packet['schema_version'] != 1
            or packet['project'] != project or packet['campaign'] != campaign
            or not uuid_text(packet['run_id']) or not sha256(packet['attempt_sha256'])
            or not safe_id(packet['parent_task_id']) or not safe_id(packet['command_id'])
            or not isinstance(packet['check_update_id'], str) or not sha256(packet['receipt_sha256'])):
        raise ValueError('Campaign fixed-check publication requires the complete signed scope and receipt')

    opening, _, result = CampaignFiles(state.root, project, campaign).load()
    if opening is None or result is None:
        raise ValueError('Campaign fixed-check publication requires the verified original Campaign start')
    contract = acceptance_contracts_by_id(opening).get(packet['parent_task_id'])
    if contract is None or 'fixed_check_publisher' not in contract:
        raise ValueError('Campaign acceptance contract has no fixed-check publisher')
    publisher = contract['fixed_check_publisher']
    secret = os.environ.get(publisher['secret_env'])
    if not secret:
        raise ValueError('Campaign fixed-check publisher credential is unavailable')
    signature = read_regular_bytes(signature_file, max_bytes=80).strip()
    signed_body = b'ergora:fixed-check-acceptance:v1\n' + raw
    expected = b'sha256=' + hmac.digest(secret.encode('utf-8'), signed_body, 'sha256').hex().encode('ascii')
    if not hmac.compare_digest(expected, signature):
        raise ValueError('Campaign fixed-check publication signature is invalid')

    task = tasks_by_id(opening)[publisher['task_id']]
    decision = fixed_check_acceptance_decision(
        contract, task, update_id=packet['check_update_id'], receipt_sha256=packet['receipt_sha256'],
    )
    return await record_acceptance(
        state, project, campaign, decision, command_id=packet['command_id'], confirm=True,
        authenticated_actor=fixed_check_publisher_actor(publisher),
        signed_origin=(packet['attempt_sha256'], packet['run_id']),
    )


def _claim_response(
    opening: dict[str, Any],
    command_id: str,
    command: dict[str, Any],
    receipt: dict[str, Any] | None,
    *,
    new_reservation: bool = False,
) -> dict[str, Any]:
    status_value = receipt['decision'] if isinstance(receipt, dict) else 'unknown'
    return {
        'status': status_value,
        'launch_permitted': new_reservation and status_value == 'claimed',
        'project': opening['project'],
        'campaign': opening['campaign'],
        'workflow_id': opening['workflow_id'],
        'run_id': command['intent']['run_id'],
        'command_id': command_id,
        'update_id': command['attempt']['update_id'],
        'command_sha256': identity(command),
        'claim_receipt_sha256': identity(receipt) if isinstance(receipt, dict) else None,
        'receipt': receipt,
    }


def _reconcile_live_claim(
    live_acceptance: Any,
    opening: dict[str, Any],
    update_id: str,
    command_sha: str,
    claim: dict[str, Any],
) -> dict[str, Any] | None:
    """Check live workflow state for duplicate/conflicting claim, missing successor, or active resource fence."""
    if not isinstance(live_acceptance, dict):
        raise ValueError('Campaign claim cannot verify live task_acceptance state')
    for view in live_acceptance.values():
        if not isinstance(view, dict):
            continue
        existing = view.get('claim_attempts_by_update_id', {}).get(update_id)
        if isinstance(existing, dict):
            if existing.get('command_sha256') != command_sha:
                raise ValueError('Campaign claim command conflicts with its original recorded claim')
            return existing.get('receipt')
    parent_id = claim['parent_task_id']
    parent_view = live_acceptance.get(parent_id)
    if not isinstance(parent_view, dict):
        raise ValueError('Campaign claim references an undeclared parent_task_id')
    dedup_id = successor_dedup_key(claim['successor_key'])
    successor = parent_view.get('successors_by_key', {}).get(dedup_id)
    if not isinstance(successor, dict):
        raise ValueError('Campaign claim references a successor_key absent from recorded acceptance decisions')
    contract = acceptance_contracts_by_id(opening)[parent_id]
    if claim['executor_id'] != successor['owner'] and claim['executor_id'] not in contract['authorized_deciders']:
        raise ValueError('Campaign claim executor is not authorized for the target successor')
    if successor.get('claim') is None and not successor.get('launch_permitted'):
        raise ValueError(f"Campaign successor launch is blocked: {successor.get('launch_block_reason')}")
    return None


async def claim_successor(
    state: State,
    project: str,
    campaign: str,
    claim: dict[str, Any],
    *,
    command_id: str,
    confirm: bool,
    authenticated_actor: str | None = None,
) -> dict[str, Any]:
    """Authoritatively claim one named Campaign successor outside files.lock; Workflow serializes races."""
    if confirm is not True or not safe_id(command_id):
        raise ValueError('Campaign successor claim requires --confirm and a safe command_id')
    if not isinstance(authenticated_actor, str) or not authenticated_actor.strip():
        raise ValueError('Campaign successor claim requires an authenticated executor')
    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    if opening is None or attempt is None:
        raise ValueError('Campaign successor claim requires a saved original campaign start')
    if not acceptance_contracts_by_id(opening):
        raise ValueError('Campaign plan has no frozen acceptance_contracts')
    verify_registration(state, opening)
    require_check_project(state, opening)
    expires_at = opening['plan']['limits']['expires_at']
    _require_check_window(expires_at)

    def stopped() -> bool:
        stop_intent_saved, _, saved_stop = files.load_stop(opening, attempt, result)
        return stop_intent_saved is not None or (
            saved_stop is not None and saved_stop['receipt']['decision'] == 'accepted'
        )

    runtime = _temporal()
    first_run_id = result['run_id'] if result is not None else None
    client, handle, description, successor = await _check_run(runtime, files, opening, attempt, first_run_id)
    _require_no_pending_rollover(files, opening, attempt, handle, successor)
    intent = claim_intent(opening, identity(attempt), handle.run_id, claim)
    update_id = CLAIM_UPDATE_PREFIX + command_id
    command: dict[str, Any] = {'intent': intent, 'attempt': update_attempt(intent, update_id)}
    saved = files.load_claim(opening, attempt, handle.run_id, command_id)
    if saved is not None:
        if identity(saved) != identity(command):
            raise ValueError('Campaign claim command conflicts with its original recorded claim')
        if saved['intent']['claim']['executor_id'] != authenticated_actor:
            raise ValueError('Authenticated caller identity does not match claim executor_id')
        receipt = await runtime.read_claim(client, handle, saved)
        if receipt is None and description.status == runtime.WorkflowExecutionStatus.RUNNING and not stopped():
            receipt = await _submit_campaign_update(
                runtime, client, handle, saved, expires_at=expires_at, first_run_id=first_run_id,
                successor=successor, send_fn=runtime.send_claim, read_fn=runtime.read_claim,
            )
        return _claim_response(opening, command_id, saved, receipt)
    if stopped():
        raise ValueError('Campaign no longer admits new successor claims')
    if description.status != runtime.WorkflowExecutionStatus.RUNNING:
        raise ValueError('Campaign successor claim requires a running original Campaign Run')
    validate_claim_command(
        opening, identity(attempt), handle.run_id, command, authenticated_actor=authenticated_actor
    )
    live_state = await runtime.runtime_status(
        handle, description, opening, start_attempt_sha256=identity(attempt),
        **({'rollover': successor} if successor is not None else {}),
    )
    if live_state.get('workflow_state_status') != 'observed':
        raise ValueError('Campaign successor claim cannot verify live original workflow state')
    existing_receipt = _reconcile_live_claim(
        live_state.get('task_acceptance'), opening, update_id, identity(command), claim
    )
    if existing_receipt is not None:
        return _claim_response(opening, command_id, command, existing_receipt)
    reserved, was_reserved = await _reserve_campaign_command(
        files,
        state,
        opening,
        expires_at,
        claim_record_name(command_id),
        command,
        load_existing=lambda: files.load_claim(opening, attempt, handle.run_id, command_id),
        stopped=stopped,
        conflict_message='Campaign claim command conflicts with its original recorded claim',
        closed_message='Campaign no longer admits new successor claims',
    )
    receipt = await _submit_campaign_update(
        runtime, client, handle, reserved, expires_at=expires_at, first_run_id=first_run_id,
        successor=successor, send_fn=runtime.send_claim, read_fn=runtime.read_claim,
    )
    return _claim_response(opening, command_id, reserved, receipt,
                           new_reservation=not was_reserved and not stopped() and time.time() < expires_at)


async def _observe_check(state, project, campaign, task_id, *, owner_scope):
    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    if attempt is None:
        raise ValueError('Campaign task observation requires a saved original start attempt')
    verify_registration(state, opening)
    task = tasks_by_id(opening).get(task_id)
    if task is None:
        raise ValueError('Campaign task is absent from the original frozen plan')
    if training_readback_task(task):
        raise ValueError('Read the original guarded training result with campaign status --online')
    runtime = _temporal()
    first_run_id = result['run_id'] if result is not None else None
    owner_notice = owner_scope is not None
    if owner_notice:
        owned_opening, owned_attempt, owned_run = owner_scope
        if (task.get('wake_on_owner_notice') is not True or opening != owned_opening or attempt != owned_attempt
                or first_run_id not in (None, owned_run)):
            raise ValueError('Campaign did not select this original fixed-check owner notification')
        first_run_id = owned_run
    client, handle, description, successor = await _check_run(runtime, files, opening, attempt, first_run_id)
    if owner_notice and (handle.run_id != first_run_id or successor is not None):
        raise ValueError('Campaign owner notification requires the current original Run')
    if first_run_id is None:
        first_run_id = handle.run_id
    command = files.load_check(opening, attempt, handle.run_id, task)
    if command is not None:
        return await _check_attempt_response(runtime, client, handle, files, opening, attempt, task, command)
    source = task['source']
    pending = source.get('pending') is True
    waiting_command = files.load_check(opening, attempt, first_run_id, task, waiting=True) if pending else None
    waiting_receipt = None
    assert opening is not None
    expires_at = fixed_owner_cutoff(task) if owner_notice else opening['plan']['limits']['expires_at']
    if waiting_command is not None:
        waiting_handle = _command_handle(client, handle, successor, waiting_command)
        waiting_receipt = await _read_check(runtime, client, waiting_handle, waiting_command)
        if (waiting_receipt is None or description.status != runtime.WorkflowExecutionStatus.RUNNING
                or time.time() >= expires_at):
            return _check_response(opening, task, waiting_command, waiting_receipt)

    _require_no_pending_rollover(files, opening, attempt, handle, successor)
    require_check_project(state, opening)
    if owner_notice:
        if waiting_receipt is None:
            raise ValueError('Campaign owner notification requires its accepted original wait')
    else:
        view = await _require_ready_check(runtime, handle, description, opening, attempt, task_id, successor=successor)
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
    status = await _read_original_check(state, project, source, expires_at, stopped)
    evidence_sha256, job = original_check_evidence(opening, task, status)
    waiting = job is not None and job['status'] in PENDING_JOB_STATES
    if waiting and waiting_receipt is not None:
        return _check_response(opening, task, waiting_command, waiting_receipt)

    files.ensure_directory()
    if owner_notice:
        assert job is not None and waiting_receipt is not None
        job = {**job, 'waiting_receipt_sha256': identity(waiting_receipt)}
        intent = check_intent(opening, identity(attempt), first_run_id, task_id, evidence_sha256, job=job)
        command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}
        return await _submit_fixed_owner_check(runtime, state, files, opening, attempt, task, waiting_command,
                                               command, client)
    with file_lock(files.lock, blocking=False):
        client, handle, description, successor = await _check_run(runtime, files, opening, attempt, first_run_id, client)
        command = files.load_check(opening, attempt, handle.run_id, task)
        if command is not None:
            return await _check_attempt_response(runtime, client, handle, files, opening, attempt, task, command)
        current_wait = files.load_check(opening, attempt, first_run_id, task, waiting=True) if pending else None
        if waiting_command is not None and current_wait != waiting_command:
            raise ValueError('Campaign original waiting task attempt changed')
        if current_wait is not None and waiting_command is None:
            wait_target = _command_handle(client, handle, successor, current_wait)
            waiting_receipt = await _read_check(runtime, client, wait_target, current_wait)
        if current_wait is not None and (waiting_receipt is None or waiting):
            return _check_response(opening, task, current_wait, waiting_receipt)
        _require_no_pending_rollover(files, opening, attempt, handle, successor)
        view = await _require_ready_check(runtime, handle, description, opening, attempt, task_id, successor=successor)
        if _readback_admitted(view):
            return await _readback_check_response(runtime, client, handle, opening, view, current_wait)
        if current_wait is None and view.get('waiting_receipt') is not None:
            raise ValueError('Campaign original waiting task attempt is missing')
        if waiting_receipt is not None:
            assert job is not None
            job = {**job, 'waiting_receipt_sha256': identity(waiting_receipt)}
        intent = check_intent(opening, identity(attempt), handle.run_id, task_id, evidence_sha256, job=job)
        command = {'intent': intent, 'attempt': update_attempt(intent, FIXED_TASK_UPDATE_PREFIX + str(uuid4()))}
        with State(state.root).connect() as db:
            db.execute('BEGIN IMMEDIATE')
            _require_check_window(expires_at)
            require_check_project(state, opening)
            if stopped():
                raise ValueError('Campaign no longer admits original task observations')
            files.write(check_record_name(task_id, waiting=waiting), command,
                        before_publish=lambda: _require_check_window(expires_at))
        receipt = None
        remaining = expires_at - time.time()
        if remaining > 0:
            try:
                async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                    scope = {'first_run_id': first_run_id} if successor is not None else {}
                    receipt = await runtime.send_check(client, command, expires_at=expires_at, **scope)
            except (TimeoutError, ConnectionError, runtime.RPCError):
                pass
        if receipt is None and not waiting:
            return await _check_attempt_response(runtime, client, handle, files, opening, attempt, task, command)
        if receipt is None:
            receipt = await _read_check(runtime, client, handle, command)
        return _check_response(opening, task, command, receipt)


def _reserve_owner_notice(reservation, state, authority, files, opening):
    try:
        db = reservation.enter_context(authority.connect(timeout=0))
        db.execute('BEGIN IMMEDIATE')
    except sqlite3.OperationalError as error:
        if (getattr(error, 'sqlite_errorcode', 0) & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        return False
    require_check_project(state, opening)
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
        client, handle, description, successor = await _check_run(runtime, files, opening, attempt, run_id, client)
        if (handle.run_id != run_id or successor is not None
                or description.status != runtime.WorkflowExecutionStatus.RUNNING):
            raise ValueError('Campaign owner notification requires the current original running Run')
        if waiting is None and files.load_check(opening, attempt, run_id, task, waiting=True) is None:
            async with asyncio.timeout(max(0, cutoff - time.time())):
                view = await _require_ready_check(runtime, handle, description, opening, attempt, task['task_id'])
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
        await asyncio.sleep(min(.25, max(0, cutoff - time.time())))

    if previous is not None:
        return await _check_attempt_response(runtime, client, handle, files, opening, attempt, task, previous)
    receipt = None
    remaining = cutoff - time.time()
    if remaining > 0 and files.load_stop(opening, attempt, None)[0] is None:
        try:
            async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                receipt = await runtime.send_check(client, command, expires_at=cutoff)
        except (TimeoutError, ConnectionError, runtime.RPCError):
            pass
    if receipt is None:
        return await _check_attempt_response(runtime, client, handle, files, opening, attempt, task, command)
    return _check_response(opening, task, command, receipt)


async def receive_notice(state: State, project: str, campaign: str, path: Path, delivery_id: str, signature: str):
    """Save a source-authenticated hint for the independently authorized fixed check."""
    from ergora.campaigns.github_actions_notice import authenticate

    if not uuid_text(delivery_id):
        raise ValueError('Campaign external notice requires its delivery UUID')
    files = CampaignFiles(state.root, project, campaign)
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
        received_at = time.time_ns()
        if received_at >= due_at * 10**9 or files.load_stop(opening, start, result)[0] is not None:
            raise ValueError('Campaign no longer admits new notices before the original due time')
        record = {**external_notice_scope(opening, run_id, task), 'delivery_id': delivery_id,
                  'body_sha256': body_digest, 'received_at_ns': received_at}
        files.write(EXTERNAL_NOTICE_RECORD, record, before_publish=lambda: _require_check_window(due_at))
    return {'status': 'accepted', 'external_notice': record}


async def _observe_first_fixed_owner_check(state, files, opening, start, run_id, task, *, allow_terminal=True):
    """Bind the first Worker observation to the preauthorized original fixed check."""
    require_check_project(state, opening)

    def stopped():
        return files.load_stop(opening, start, None)[0] is not None

    cutoff = fixed_owner_cutoff(task)
    if stopped():
        return
    observation = await _read_original_check(state, files.project, task['source'], cutoff, stopped)
    if observation['status'] == 'request_not_observed':
        return
    evidence, job = original_check_evidence(opening, task, observation)
    if job is None or job['status'] not in PENDING_JOB_STATES:
        if not allow_terminal:
            return
        if task.get('admit_completed_before_first_wait') is not True:
            raise ValueError('Original fixed check is already terminal before its first waiting observation')
    intent = check_intent(opening, identity(start), run_id, task['task_id'], evidence, job=job)
    command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}
    return await _submit_fixed_owner_check(_temporal(), state, files, opening, start, task, None, command, None)


async def observe_fixed_owner_notice(state, files, opening, start, run_id, task):
    """Watch the selected original producer within its frozen owner window."""
    from ergora.development.envelopes import FIXED_CANDIDATE_CHECK
    from ergora.development.verification import fixed_check_receipt_name

    try:
        registered = verify_registration(state, opening)
        execution = registered['registration']['definition']['execution']
        root = Path(execution['state_directory'])
        name = Path(FIXED_CANDIDATE_CHECK) / fixed_check_receipt_name(task['source']['job_id'])
        receipt, request = root / 'receipts' / name, root / 'requests' / name
        cutoff = fixed_owner_cutoff(task)
        due_at = task['readback']['due_at']
        arm_wait = task.get('arm_wait_on_worker') is True
        wait_checked = False
        invalid_notice_reported = False
        while time.time() < cutoff:
            if files.load_stop(opening, start, None)[0] is not None:
                return
            if files.load_check(opening, start, run_id, task) is not None:
                return
            waiting = files.load_check(opening, start, run_id, task, waiting=True)
            allow_terminal = 'github_actions_notice' not in task or time.time() >= due_at
            if not allow_terminal:
                try:
                    allow_terminal = files.load_external_notice(opening, run_id, task) is not None
                except (OSError, ValueError):
                    if not invalid_notice_reported:
                        logging.getLogger(__name__).warning(
                            'Cannot verify the saved external notice for task %s. Its original due time still applies.',
                            task['task_id'])
                        invalid_notice_reported = True
            try:
                if waiting is None and arm_wait and request.is_file() and (allow_terminal or not receipt.is_file()):
                    armed = await _observe_first_fixed_owner_check(state, files, opening, start, run_id, task,
                                                                  allow_terminal=allow_terminal)
                    wait_checked = armed is not None and armed['status'] == 'waiting_job'
                elif waiting is not None and allow_terminal and receipt.is_file():
                    observed = await _observe_check(state, files.project, files.campaign, task['task_id'],
                                                    owner_scope=(opening, start, run_id))
                    if observed['status'] != 'unknown' or files.load_check(opening, start, run_id, task) is not None:
                        return
                elif waiting is not None and arm_wait and not wait_checked:
                    # Replacement can verify the saved wait before the producer has a result.
                    runtime = _temporal()
                    async with asyncio.timeout(max(0, cutoff - time.time())):
                        client, handle, _, successor = await _check_run(runtime, files, opening, start, run_id)
                        if handle.run_id != run_id or successor is not None:
                            raise ValueError('Campaign Worker cannot reconcile the original waiting Run')
                        await _read_check(runtime, client, handle, waiting)
                    wait_checked = True
            except _CheckReadUnavailable:
                # No new Update was reserved. Recheck STOP and the original records before retrying.
                pass
            next_boundary = cutoff if allow_terminal else min(cutoff, due_at)
            await asyncio.sleep(min(.25, max(0, next_boundary - time.time())))
    except (OSError, ValueError, sqlite3.Error) as error:
        logging.getLogger(__name__).warning('Original fixed-check owner notification unavailable: %s', error)


async def observe_screen_owner_notice(state, files, opening, start, run_id, task, client, runtime):
    """Send one original reap hint. The typed Activity remains the decision reader."""
    window = task['readback']['due_at']
    try:
        registered = verify_registration(state, opening)
        authority = State(state.root, existing_only=True)
        while time.time() < window:
            if files._read(SCREEN_OWNER_NOTICE_RECORD) is not None or files.load_stop(opening, start, None)[0] is not None:
                return
            try:
                reap = screen_owner_reap_digest(registered, task)
            except FileNotFoundError:
                pass
            else:
                notice = screen_owner_notice(opening, run_id, task, reap)
                try:
                    async with asyncio.timeout(max(0, window - time.time())):
                        client, handle, description, successor = await _check_run(
                            runtime, files, opening, start, run_id, client)
                except _CheckReadUnavailable:
                    # No notice is reserved. A replacement may still establish the same Run.
                    await asyncio.sleep(min(.25, max(0, window - time.time())))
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
            await asyncio.sleep(min(.25, max(0, window - time.time())))
        else:
            return
        if files.load_stop(opening, start, None)[0] is None:
            await runtime.send_screen_owner_notice(client, opening, notice, window)
    except (OSError, ValueError, sqlite3.Error, runtime.RPCError) as error:
        logging.getLogger(__name__).warning('Original screen owner notification unavailable: %s', error)


async def manage_worker(state: State, project: str, campaign: str, action: str, *, confirm=False, timeout=30) -> dict:
    from ergora.campaigns.worker_service import manage

    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    if result is None:
        raise ValueError('Managed Campaign Worker requires the verified original start result')
    registration = verify_registration(state, opening)
    return await manage(files, opening, attempt, result, registration, action,
                        confirm=confirm, timeout=timeout, temporal=_temporal)


async def worker(state: State, project: str, campaign: str) -> dict:
    """Run a foreground worker for an already verified original campaign."""
    files = CampaignFiles(state.root, project, campaign)
    opening, attempt, result = files.load()
    if attempt is None:
        raise ValueError('Campaign worker requires a saved original start attempt')
    registration = verify_registration(state, opening)
    from ergora.campaigns.worker_service import polling_owner

    with polling_owner(files, opening, attempt, result, registration) as poller_identity:
        return await _run_worker(state, files, opening, attempt, result, poller_identity)


async def _run_worker(state, files, opening, attempt, result, poller_identity):
    runtime = _temporal()
    local_fence = local_readback_stop(opening)
    stop_records = files.load_stop(opening, attempt, result)
    output = {**_snapshot(files, opening, attempt, result), 'stop': _stop_snapshot(stop_records, local_fence=local_fence)}
    first_run = output['run_id'] or (stop_records[0]['run_id'] if stop_records[0] is not None else None)
    try:
        client, handle, description, successor = await runtime.open_worker_run(files, opening, attempt, first_run)
    except runtime.RPCError as error:
        raise ValueError(f'Cannot verify original campaign for worker: {error.status.name}') from error
    except TimeoutError as error:
        raise ValueError('Cannot connect to or verify the original campaign for worker') from error
    first_run = first_run or (successor['predecessor_run_id'] if successor is not None else handle.run_id)
    observed = {**output, 'status': 'observed', 'run_id': first_run, 'remote_status': 'original_observed'}
    if successor is not None:
        observed['current_run_id'] = handle.run_id
    if description.status != runtime.WorkflowExecutionStatus.RUNNING:
        # A concurrent stop can close the run during the first remote observation.
        stop_records = files.load_stop(opening, attempt, result)
        output['stop'] = _stop_snapshot(stop_records, local_fence=local_fence)
        return {**await _observe(runtime, output, client, handle, description, opening, stop_records, True,
                                successor=successor),
                'worker_status': 'already_closed'}
    async def next_run(predecessor):
        selected, _, proof = await runtime.current(client, files, opening, attempt, first_run)
        if proof is None or predecessor.run_id != proof['predecessor_run_id']:
            raise ValueError('Campaign Worker cannot verify its original rollover successor')
        return selected

    scope: dict[str, Any] = {'next_run': next_run} if rollover_task(opening) is not None and successor is None else {}
    task = readback_task(opening)
    if task is not None and task.get('wake_on_owner_notice') is True:
        scope['owner_observer'] = lambda: observe_fixed_owner_notice(state, files, opening, attempt, handle.run_id, task)
    elif screen_owner_notice_task(task):
        scope['owner_observer'] = lambda: observe_screen_owner_notice(state, files, opening, attempt,
                                                                    handle.run_id, task, client, runtime)
    selected_assignment = assignment_task(opening)
    if selected_assignment is not None and 'successor' in selected_assignment:
        async def claim_assignment(claim, *, command_id):
            from ergora.campaigns.recipient_gate import assignment_acceptance_commands, save_assignment_rejection

            actor = opening['plan']['assignment']['assignee']['role']
            parent_id = claim['parent_task_id']
            original_commands = assignment_acceptance_commands(files, opening, attempt, handle.run_id, parent_id)
            grant = await claim_successor(state, files.project, files.campaign, claim, command_id=command_id,
                                          confirm=True, authenticated_actor=actor)
            if grant['status'] != 'claimed':
                return grant
            current = await status(state, files.project, files.campaign, online=True)
            view = current.get('task_acceptance', {}).get(parent_id, {})
            selected = view.get('successors_by_key', {}).get(successor_dedup_key(claim['successor_key']), {})
            original = selected.get('claim') or {}
            verified_commands = {update: row['command_sha256'] for update, row in
                                 view.get('decisions_by_update_id', {}).items()}
            rejected = {}
            if original_commands.keys() - verified_commands.keys():
                async with asyncio.timeout(runtime.RPC_SECONDS):
                    updates, _, _ = await runtime.read_acceptance_history(client, handle, opening, identity(attempt))
                rejected = {
                    update: updates[update] for update in original_commands.keys() - verified_commands.keys()
                    if (updates.get(update, {}).get('status') == 'failed'
                        and updates[update].get('kind') == 'acceptance'
                        and updates[update].get('command_sha256') == original_commands[update])
                }
            effective_commands = {update: digest for update, digest in original_commands.items() if update not in rejected}
            if (current['run_id'] != handle.run_id or not selected.get('launch_permitted')
                    or original.get('claim_receipt_sha256') != grant['claim_receipt_sha256']
                    or effective_commands != verified_commands
                    or original_commands != assignment_acceptance_commands(files, opening, attempt, handle.run_id, parent_id)):
                raise ValueError('Campaign assignment no longer matches the original accepted claim and decisions')
            require_assignment_successor(opening, selected)
            for update, row in rejected.items():
                save_assignment_rejection(files, update, row)
            return {**grant, 'acceptance_sha256': identity(effective_commands)}

        scope['claim_assignment'] = claim_assignment
    try:
        worker_status = await runtime.run_worker(client, handle, opening, files, attempt,
                                                 poller_identity=poller_identity, **scope)
    except (TimeoutError, runtime.RPCError) as error:
        raise ValueError('Campaign worker exited without observing original closure') from error
    if worker_status == 'closed':
        stop_records = files.load_stop(opening, attempt, result)
        observed = await _read_original(runtime, observed, opening, attempt, first_run, client=client,
                                        read_state=True, stop_records=stop_records, files=files)
    return {**observed, 'worker_status': worker_status}
