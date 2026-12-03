"""Campaign admission preview, original creation, rollover, stop, and worker execution."""

import asyncio
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from ergora.campaigns.application_impl.acceptance import claim_successor
from ergora.campaigns.application_impl.checks import (
    _check_run,
    _read_check,
    _require_check_window,
    _require_ready_check,
    observe_fixed_owner_notice,
    observe_screen_owner_notice,
)
from ergora.campaigns.application_impl.observation import (
    _observe,
    _read_original,
    _require_no_pending_rollover,
    _run_original_reader,
    _snapshot,
    _stop_snapshot,
    gateway,
    resolve,
    resolve_temporal,
)
from ergora.campaigns.application_impl.status import status
from ergora.campaigns.records import (
    ROLLOVER_UPDATE_PREFIX,
    WORKFLOW_TYPE,
    CampaignFiles,
    assignment_task,
    attempt_document,
    identity,
    local_readback_stop,
    project_selection,
    read_plan,
    readback_task,
    recipient_task,
    require_assignment_bindings,
    require_assignment_successor,
    require_check_project,
    require_training_assignment_wait,
    result_document,
    rollover_intent,
    rollover_task,
    screen_owner_notice_task,
    sha256,
    stop_intent,
    successor_dedup_key,
    training_assignment_task,
    update_attempt,
    uuid_text,
    verify_registration,
    worker_queue,
    workflow_id,
)
from ergora.storage.state import State, file_lock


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
    remaining = opening['plan']['limits']['expires_at'] - resolve('time', time).time()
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
    clock = resolve('time', time)
    remaining = min(opening['plan']['limits']['expires_at'], task['readback']['deadline_at']) - clock.time()
    if remaining <= 0:
        raise ValueError('Original Campaign training assignment window has passed')
    deadline = clock.monotonic() + remaining
    selection = TrainingPendingExecution(**task['source']['locator'])

    def read(stopped):
        try:
            return observe(selection, project, state.root, deadline=deadline,
                           stop_requested=lambda: stopped() or files._read('stop-intent') is not None,
                           supervised_cleanup=lambda _: None)
        except (KeyboardInterrupt, TimeoutError):
            raise ValueError('Original Campaign training wait observation ended before confirmation') from None

    return require_training_assignment_wait(opening, await resolve('_run_original_reader', _run_original_reader)(read))


async def _check_new_plan(state, files, revision, plan):
    selected = project_selection(state, state.project(files.project), revision, plan=plan)
    candidate = {'project': files.project, 'project_revision': revision, 'plan': plan, **selected,
                 **resolve('_freeze_recipients', _freeze_recipients)(state, files, revision, plan)}
    _future(candidate)
    task = training_assignment_task(candidate)
    if task is not None:
        candidate['training_wait'] = await resolve(
            '_read_training_assignment_wait', _read_training_assignment_wait,
        )(state, files, candidate, task)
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
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    plan = read_plan(path, plan_sha)
    opening, attempt, result = files.load()
    if opening is not None:
        _require_original_plan(opening, revision, plan_sha, plan)
        resolve('verify_registration', verify_registration)(state, opening)
        original = resolve('_snapshot', _snapshot)(files, opening, attempt, result)
        if original.pop('recipient_execution_authorized', False):
            original['original_recipient_authorized'] = True
        return {**original, 'next_action': 'read_original_status'}

    candidate = await _check_new_plan(state, files, revision, plan)
    return {**resolve('_snapshot', _snapshot)(files, None, None, None),
            'status': 'local_checks_passed', 'next_action': 'confirm_create',
            'plan_sha256': plan_sha, **candidate,
            'mode': 'codex_recipient' if 'recipient_binding' in candidate else 'record_only',
            'expires_at': plan['limits']['expires_at']}


async def create(state: State, project: str, campaign: str, path: Path, revision: int, plan_sha: str,
                 *, confirm: bool) -> dict:
    """Save one original dispatch before its bounded Start RPC; repeats only reconcile it."""
    if confirm is not True or type(revision) is not int or revision < 1 or not sha256(plan_sha):
        raise ValueError('Campaign creation requires --confirm, a positive --revision and a lowercase --plan-sha256')
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    plan = read_plan(path, plan_sha)
    runtime = resolve_temporal()
    opening, _, _ = files.load()
    training_wait = None
    if opening is None:
        # Reject unsupported or stale authorization before creating the campaign namespace.
        training_wait = (await _check_new_plan(state, files, revision, plan)).get('training_wait')
    files.ensure_directory()
    with ExitStack() as dispatch:
        dispatch.enter_context(file_lock(files.lock, blocking=False))
        opening, attempt, result = files.load()
        if opening is None:
            with State(state.root).connect() as db:
                db.execute('BEGIN IMMEDIATE')
                selected = project_selection(state, state.project(project), revision, plan=plan)
                opening = resolve('_opening', _opening)(
                    files, revision, plan, plan_sha, selected,
                    resolve('_freeze_recipients', _freeze_recipients)(state, files, revision, plan),
                )
                if training_wait is not None:
                    opening['training_wait'] = require_training_assignment_wait(opening, training_wait)
                _future(opening)
                files.write('start-intent', opening)
        else:
            _require_original_plan(opening, revision, plan_sha, plan)
        resolve('verify_registration', verify_registration)(state, opening)
        output = resolve('_snapshot', _snapshot)(files, opening, attempt, result)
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
                current_wait = await resolve(
                    '_read_training_assignment_wait', _read_training_assignment_wait,
                )(state, files, opening, task)
                if current_wait != opening['training_wait']:
                    raise ValueError('Original Campaign pending training proof changed before its first attempt')
            with State(state.root).connect() as db:
                db.execute('BEGIN IMMEDIATE')
                selected = project_selection(state, state.project(project), revision, plan=plan)
                if any(opening[key] != value for key, value in selected.items()):
                    raise ValueError('Original project registration or scheduler changed before attempt')
                bindings = {key: opening[key] for key in ('recipient_binding', 'assignment_binding') if key in opening}
                if bindings and resolve('_freeze_recipients', _freeze_recipients)(state, files, revision, plan) != bindings:
                    raise ValueError('Frozen Campaign recipient changed before the original attempt')
                _future(opening)
                attempt = attempt_document(opening, str(uuid4()))
                files.write('start-attempt', attempt)
            output = resolve('_snapshot', _snapshot)(files, opening, attempt, None)
            remaining = opening['plan']['limits']['expires_at'] - resolve('time', time).time()
            if remaining <= 0:
                return {**output, 'remote_status': 'unavailable', 'remote_error': 'expiry_after_dispatch_checkpoint'}
            try:
                async with asyncio.timeout(min(runtime.RPC_SECONDS, remaining)):
                    received_run = await gateway('_gw_start')(runtime, client, opening, attempt)
                    if uuid_text(received_run):
                        acknowledged_run = received_run
            except (TimeoutError, ConnectionError, runtime.RPCError):
                # An interrupted or ambiguous Start may already have been accepted. Never resend it.
                pass
        if result is not None:
            # The original Start result is immutable. Its readback must leave the lock available for STOP.
            dispatch.close()
        observed = await resolve('_read_original', _read_original)(
            runtime, output, opening, attempt, acknowledged_run, client=client,
        )
        if observed['remote_status'] != 'original_observed':
            return observed
        if result is None:
            files.write('start-result', result_document(opening, attempt, observed['run_id']))
        return {**observed, 'status': 'created' if attempted_here and acknowledged_run else 'observed',
                'result_saved': True}


def _check_rollover_fences(
    files: CampaignFiles,
    origin: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    task: dict[str, Any],
    waiting: dict[str, Any] | None = None,
) -> bool:
    """Return True if a rollover command is already saved; raise if fenced by STOP or check resolution."""
    opening, attempt, result = origin
    first_run = result['run_id']
    if files.load_rollover(opening, attempt, first_run) is not None:
        return True
    if any(files.load_stop(opening, attempt, result)):
        raise ValueError('Campaign rollover is fenced by its original STOP')
    if waiting is not None and (
        files.load_check(opening, attempt, first_run, task, waiting=True) != waiting
        or files.load_check(opening, attempt, first_run, task) is not None
    ):
        raise ValueError('Campaign rollover requires one unresolved original Job wait')
    return False


async def _probe_rollover(
    runtime: Any,
    files: CampaignFiles,
    origin: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    task: dict[str, Any],
) -> tuple[Any, dict[str, Any], dict[str, Any]] | None:
    opening, attempt, result = origin
    first_run = result['run_id']
    client, handle, description, successor = await resolve('_check_run', _check_run)(
        runtime, files, opening, attempt, first_run,
    )
    if _check_rollover_fences(files, origin, task):
        return None
    waiting = files.load_check(opening, attempt, first_run, task, waiting=True)
    if (successor is not None or waiting is None or files.load_check(opening, attempt, first_run, task) is not None
            or description.status != runtime.WorkflowExecutionStatus.RUNNING):
        raise ValueError('Campaign rollover requires one unresolved original Job wait')
    try:
        receipt = await resolve('_read_check', _read_check)(runtime, client, handle, waiting)
        if receipt is None:
            raise ValueError('Campaign rollover requires its verified original waiting decision')
        selected = await resolve('_require_ready_check', _require_ready_check)(
            runtime, handle, description, opening, attempt, task['task_id'],
        )
        if selected['status'] != 'waiting_job' or selected['waiting_receipt'] != receipt:
            raise ValueError('Campaign rollover requires its exact original waiting receipt')
        if not await runtime.rollover_supported(handle, opening):
            raise ValueError('The current Campaign Worker does not support rollover')
    except ValueError:
        if _check_rollover_fences(files, origin, task, waiting):
            return None
        raise
    return client, waiting, receipt


def _reserve_rollover(
    state: State,
    files: CampaignFiles,
    origin: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    task: dict[str, Any],
    probe: tuple[dict[str, Any], dict[str, Any]],
) -> dict[str, Any] | None:
    opening, attempt, result = origin
    first_run = result['run_id']
    waiting, receipt = probe
    expires_at = opening['plan']['limits']['expires_at']
    # Share the local reservation with STOP, while allowing it to proceed during Temporal calls.
    with file_lock(files.lock, blocking=False):
        saved_opening, saved_attempt, saved_result = files.load()
        if (saved_opening != opening or saved_attempt != attempt
                or saved_result is None or saved_result['run_id'] != first_run):
            raise ValueError('Campaign rollover differs from the saved original Run')
        if _check_rollover_fences(files, (opening, attempt, saved_result), task, waiting):
            return None
        intent = rollover_intent(opening, identity(attempt), first_run, identity(receipt))
        command = {'intent': intent, 'attempt': update_attempt(intent, ROLLOVER_UPDATE_PREFIX + str(uuid4()))}
        with State(state.root).connect() as db:
            db.execute('BEGIN IMMEDIATE')
            resolve('require_check_project', require_check_project)(state, opening)
            _require_check_window(expires_at)
            files.write('rollover-command', command, before_publish=lambda: _require_check_window(expires_at))
        return command


async def rollover(state: State, project: str, campaign: str, *, confirm: bool) -> dict:
    if confirm is not True:
        raise ValueError('Campaign rollover requires explicit --confirm')
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    if result is None:
        raise ValueError('Campaign rollover requires a saved original first Run')
    task = rollover_task(opening)
    if task is None:
        raise ValueError('The original Campaign plan did not opt in to one manual fixed-check rollover')
    runtime = resolve_temporal()
    first_run = result['run_id']
    assert opening is not None and attempt is not None
    if files.load_rollover(opening, attempt, first_run) is None:
        resolve('require_check_project', require_check_project)(state, opening)
        if any(files.load_stop(opening, attempt, result)):
            raise ValueError('Campaign rollover is fenced by its original STOP')
        expires_at = opening['plan']['limits']['expires_at']
        _require_check_window(expires_at)
        origin = (opening, attempt, result)
        probed = await _probe_rollover(runtime, files, origin, task)
        if probed is not None:
            client, waiting, receipt = probed
            reserved = _reserve_rollover(state, files, origin, task, (waiting, receipt))
            if reserved is not None:
                with suppress(TimeoutError, ConnectionError, runtime.RPCError):
                    await gateway('_gw_rollover')(runtime, client, reserved, expires_at=expires_at)
    return await resolve('status', status)(state, project, campaign, online=True)


async def stop(state: State, project: str, campaign: str, *, confirm: bool) -> dict:
    """Request one stop on the original Run. A saved attempt only permits readback."""
    if confirm is not True:
        raise ValueError('Campaign stop requires explicit --confirm')
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    _, start_attempt, _ = files.load()
    if start_attempt is None:
        raise ValueError('Campaign stop requires a saved original start attempt')
    files.ensure_directory()
    with file_lock(files.lock, blocking=False):
        opening, start_attempt, start_result = files.load()
        assert opening is not None and start_attempt is not None
        resolve('verify_registration', verify_registration)(state, opening)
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
        output = {
            **resolve('_snapshot', _snapshot)(files, opening, start_attempt, start_result),
            'stop': resolve('_stop_snapshot', _stop_snapshot)(records, local_fence=local_fence),
        }
        run_id = output['run_id'] or (intent['run_id'] if intent else None)
        runtime = resolve_temporal()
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
                return await resolve('_observe', _observe)(
                    runtime, output, client, handle, description, opening, records, False, successor=successor,
                )
            if intent is None:
                intent = stop_intent(opening, identity(start_attempt), description.run_id)
                files.write('stop-intent', intent)
            attempt = update_attempt(intent, 'ergora-campaign-stop:' + str(uuid4()))
            files.write('stop-attempt', attempt)
            command = {'intent': intent, 'attempt': attempt}
            try:
                async with asyncio.timeout(runtime.RPC_SECONDS):
                    scope = {'first_run_id': run_id} if successor is not None else {}
                    receipt = await gateway('_gw_stop')(runtime, client, command, **scope)
            except (TimeoutError, ConnectionError, runtime.RPCError):
                receipt = None
            if receipt is not None:
                result = {'receipt': receipt}
                files.write('stop-result', result)
            records = (intent, attempt, result)
            output['stop'] = resolve('_stop_snapshot', _stop_snapshot)(records, local_fence=local_fence)
            observed = await resolve('_read_original', _read_original)(
                runtime, output, opening, start_attempt, run_id, client=client,
                read_state=True, stop_records=records, files=files,
            )
        else:
            observed = await resolve('_observe', _observe)(
                runtime, output, client, handle, description, opening, records, True, successor=successor,
            )
        if result is None and observed['stop']['receipt'] is not None:
            files.write('stop-result', {'receipt': observed['stop']['receipt']})
            observed['stop']['result_saved'] = True
        return observed


async def manage_worker(state: State, project: str, campaign: str, action: str, *, confirm=False, timeout=30) -> dict:
    from ergora.campaigns.worker_service import manage

    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    if result is None:
        raise ValueError('Managed Campaign Worker requires the verified original start result')
    registration = resolve('verify_registration', verify_registration)(state, opening)
    return await manage(files, opening, attempt, result, registration, action,
                        confirm=confirm, timeout=timeout, temporal=resolve_temporal)


async def worker(state: State, project: str, campaign: str) -> dict:
    """Run a foreground worker for an already verified original campaign."""
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    if attempt is None:
        raise ValueError('Campaign worker requires a saved original start attempt')
    registration = resolve('verify_registration', verify_registration)(state, opening)
    from ergora.campaigns.worker_service import polling_owner

    with polling_owner(files, opening, attempt, result, registration) as poller_identity:
        return await resolve('_run_worker', _run_worker)(state, files, opening, attempt, result, poller_identity)


async def _run_worker(state, files, opening, attempt, result, poller_identity):
    runtime = resolve_temporal()
    local_fence = local_readback_stop(opening)
    stop_records = files.load_stop(opening, attempt, result)
    output = {
        **resolve('_snapshot', _snapshot)(files, opening, attempt, result),
        'stop': resolve('_stop_snapshot', _stop_snapshot)(stop_records, local_fence=local_fence),
    }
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
        output['stop'] = resolve('_stop_snapshot', _stop_snapshot)(stop_records, local_fence=local_fence)
        return {**await resolve('_observe', _observe)(
                    runtime, output, client, handle, description, opening, stop_records, True,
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
        scope['owner_observer'] = lambda: resolve('observe_fixed_owner_notice', observe_fixed_owner_notice)(
            state, files, opening, attempt, handle.run_id, task,
        )
    elif screen_owner_notice_task(task):
        scope['owner_observer'] = lambda: resolve('observe_screen_owner_notice', observe_screen_owner_notice)(
            state, files, opening, attempt, handle.run_id, task, client, runtime,
        )
    selected_assignment = assignment_task(opening)
    if selected_assignment is not None and 'successor' in selected_assignment:
        async def claim_assignment(claim, *, command_id):
            from ergora.campaigns.recipient_gate import assignment_acceptance_commands, save_assignment_rejection

            actor = opening['plan']['assignment']['assignee']['role']
            parent_id = claim['parent_task_id']
            original_commands = assignment_acceptance_commands(files, opening, attempt, handle.run_id, parent_id)
            grant = await resolve('claim_successor', claim_successor)(
                state, files.project, files.campaign, claim, command_id=command_id,
                confirm=True, authenticated_actor=actor,
            )
            if grant['status'] != 'claimed':
                return grant
            current = await resolve('status', status)(state, files.project, files.campaign, online=True)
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
        observed = await resolve('_read_original', _read_original)(
            runtime, observed, opening, attempt, first_run, client=client,
            read_state=True, stop_records=stop_records, files=files,
        )
    return {**observed, 'worker_status': worker_status}
