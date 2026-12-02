"""Campaign status inspection, assignment/recipient status, and Goal Mode projection."""

import sqlite3
import time
from pathlib import Path
from typing import Any

from ergora.campaigns.application_impl.observation import (
    _authority_revoked,
    _first_wait_unrecorded,
    _include_unobserved_tasks,
    _project_stop_admission,
    _read_original,
    _snapshot,
    _stop_snapshot,
    _task_evidence,
    _task_observation_history,
    resolve,
    resolve_temporal,
)
from ergora.campaigns.records import (
    ACCEPTANCE_TERMINAL_OUTCOMES,
    ASSIGNMENT_ATTEMPT,
    READBACK_ALREADY_ADMITTED,
    SCREEN_OWNER_NOTICE_RECORD,
    CampaignFiles,
    acceptance_contracts_by_id,
    assignment_task,
    identity,
    local_readback_stop,
    readback_task,
    recipient_task,
    require_check_project,
    require_screen_owner_notice,
    rollover_task,
    screen_owner_notice_task,
    tasks_by_id,
    training_assignment_task,
    training_readback_task,
    verify_registration,
)
from ergora.storage.state import State


def _assignment_status(state, files, opening, start, result, *, history=None):
    from ergora.agents import runs
    from ergora.campaigns.recipient_gate import RecipientGate, assignment_refusal, stopped_receipt

    plan = opening['plan']['assignment']
    claim = files._read(ASSIGNMENT_ATTEMPT) if start is not None else None
    selected = plan['next_task']['recipient']
    original_id = runs.continuation_run_id(selected['session_id'], selected['intent_id'])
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
        current = resolve('require_check_project', require_check_project)(state, opening)
        if assignment['assignee'] != {'role': role, 'generation': native_authority_revision(current, role)}:
            return False
        payload = Path(binding['payload_executable']).stat(follow_symlinks=False)
        if (payload.st_dev, payload.st_ino, payload.st_size) != (binding['device'], binding['inode'], binding['size']):
            return False
        latest = resolve('_assignment_status', _assignment_status)(
            state, files, opening, attempt, result, history=assignment['history'],
        )
        if latest['claim'] != assignment['claim'] or not _assignment_without_release(latest):
            return False
        observed = runs.continuation_receipt(state, files.project, session_id, parent_id, selected['intent_id'])
        return (observed['dispatch'] == 'unrecorded' and files._read('recipient-attempt') is None
                and files.load_stop(opening, attempt, result)[0] is None
                and resolve('time', time).time() < opening['plan']['limits']['expires_at'])
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def _recipient_status(state, files, opening, attempt, result, output):
    wake_conflict = output.pop('_wake_history_conflict', False)
    admission_open = output.pop('_original_admission_open', False)
    recipient_decl = recipient_task(opening) if opening is not None else None
    if opening is None or recipient_decl is None:
        return output
    if assignment_task(opening) is not None:
        output['assignment'] = resolve('_assignment_status', _assignment_status)(
            state, files, opening, attempt, result, history=output.pop('assignment_history', None),
        )
    original = output.pop('recipient_history', None) or output.get('readback_completion', {}).get('recipient')
    pending_wake = original.pop('_verified_pending_activity', False) if original is not None else False
    local_attempt = files._read('recipient-attempt') if attempt is not None else None
    selected = recipient_decl['recipient']
    wake = {'status': 'unknown' if wake_conflict else 'awaiting_readback',
            'intent': None, 'native_receipt': None, 'history': original}
    if original is not None:
        wake.update(status=original['status'], intent=original['intent'])
        if 'outcome' in original:
            from ergora.agents.runs import continuation_run_id

            expected = continuation_run_id(selected['session_id'], selected['intent_id'])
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
        expired = resolve('time', time).time() >= opening['plan']['limits']['expires_at']
        if stopped or expired:
            wake.update(status='blocked' if original is None else 'unknown', reason='stopped' if stopped else 'expired')
    if (admission_open is True and pending_wake is True and not wake_conflict and local_attempt is None and 'assignment' in output
            and resolve('_assignment_release_unobserved', _assignment_release_unobserved)(
                state, files, opening, attempt, result, output, original, selected)):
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
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    stop_records = (None, None, None)
    registration = resolve('verify_registration', verify_registration)(state, opening) if opening is not None else None
    task = None
    if task_id is not None:
        task = tasks_by_id(opening).get(task_id) if opening is not None else None
        if task is None:
            raise ValueError('Campaign task is absent from the original frozen plan')
    if attempt is not None:
        # A concurrent writer may start and stop after a prepared-only snapshot.
        stop_records = files.load_stop(opening, attempt, result)
    local_fence = opening is not None and local_readback_stop(opening)
    output = {
        **resolve('_snapshot', _snapshot)(files, opening, attempt, result),
        'stop': resolve('_stop_snapshot', _stop_snapshot)(stop_records, local_fence=local_fence),
    }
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
            revoked = resolve('_authority_revoked', _authority_revoked)(state, opening) if acceptance_contracts_by_id(opening) else False
            output = await resolve('_read_original', _read_original)(
                resolve_temporal(), output, opening, attempt, run_id, read_state=True,
                stop_records=stop_records, check_commands=check_commands,
                include_task_history=task is not None, files=files, report_history_conflict=True,
                include_release_advisory=(assigned_training is not None
                                          and task_id in (None, assigned_training['task_id'])),
                authority_revoked=revoked,
            )
            if (check_commands and (task is not None or output['workflow_state_status'] != 'observed')
                    and 'task_observation_history' not in output):
                output['task_observation_history'] = resolve('_task_observation_history', _task_observation_history)(check_commands)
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
            output['task_observation_history'] = resolve('_task_observation_history', _task_observation_history)(
                check_commands, unobserved='not_requested',
            )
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
        evidence = await resolve('_task_evidence', _task_evidence)(
            registration, state.root, task, history.get('terminal'), readback, first_wait=first_wait,
        )
        blocker = evidence.get('first_wait_blocker')
        if blocker is not None:
            late_wait = blocker['reason'] != 'original_job_terminal'
            closed = (output['stop']['status'] != 'not_recorded'
                      or output['remote_status'] == 'original_not_found'
                      or output.get('temporal_status') not in (None, 'RUNNING'))
            if (late_wait and closed) or not resolve('_first_wait_unrecorded', _first_wait_unrecorded)(
                    files, opening, attempt, output['run_id'], task_id, require_open=late_wait):
                evidence.pop('first_wait_blocker')
        output['task_evidence'] = evidence
    if online and attempt is not None and output['stop']['status'] == 'not_recorded':
        # A STOP can be published while the Workflow or original Job reader is outstanding.
        latest_stop = files.load_stop(opening, attempt, result)
        if latest_stop[0] is not None:
            output['stop'] = resolve('_stop_snapshot', _stop_snapshot)(latest_stop, local_fence=local_fence)
            _project_stop_admission(opening, output, local_stop=True)
    output = resolve('_recipient_status', _recipient_status)(state, files, opening, attempt, result, output)
    if opening is not None:
        resolve('_include_unobserved_tasks', _include_unobserved_tasks)(opening, output)
    goal = resolve('_goal_status', _goal_status)(output)
    if goal is not None:
        output['goal_mode'] = goal
    return output
