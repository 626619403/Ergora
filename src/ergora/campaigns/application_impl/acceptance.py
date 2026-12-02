"""Campaign task acceptance recording, signed fixed-check publication, and successor claims."""

import asyncio
import hmac
import os
import time
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Any

from ergora.campaigns.application_impl.checks import _check_run, _require_check_window
from ergora.campaigns.application_impl.observation import (
    _require_no_pending_rollover,
    gateway,
    resolve,
    resolve_temporal,
)
from ergora.campaigns.records import (
    ACCEPTANCE_TERMINAL_OUTCOMES,
    ACCEPTANCE_UPDATE_PREFIX,
    CLAIM_UPDATE_PREFIX,
    CampaignFiles,
    acceptance_contracts_by_id,
    acceptance_intent,
    acceptance_record_name,
    claim_intent,
    claim_record_name,
    fixed_check_acceptance_decision,
    fixed_check_publisher_actor,
    identity,
    require_check_project,
    require_same_successor,
    safe_id,
    sha256,
    successor_dedup_key,
    tasks_by_id,
    update_attempt,
    uuid_text,
    validate_acceptance_command,
    validate_claim_command,
    verify_registration,
)
from ergora.storage.assets import decode_record, read_regular_bytes
from ergora.storage.state import State, file_lock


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
    clock = resolve('time', time)
    deadline = min(clock.monotonic() + 2.0, clock.monotonic() + max(0.05, expires_at - clock.time()))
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
                    resolve('require_check_project', require_check_project)(state, opening)
                    if stopped():
                        raise ValueError(closed_message)
                    files.write(
                        record_name,
                        command,
                        before_publish=lambda: _require_check_window(expires_at),
                    )
                return command, False
        except BlockingIOError:
            if clock.monotonic() >= deadline:
                raise
            await resolve('asyncio', asyncio).sleep(0.01)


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
    remaining = expires_at - resolve('time', time).time()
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
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    if opening is None or attempt is None:
        raise ValueError('Campaign task acceptance requires a saved original campaign start')
    if signed_origin is not None and (result is None or signed_origin != (identity(attempt), result['run_id'])):
        raise ValueError('Campaign acceptance publication differs from the verified original start and Run')
    if not acceptance_contracts_by_id(opening):
        raise ValueError('Campaign plan has no frozen acceptance_contracts')
    resolve('verify_registration', verify_registration)(state, opening)
    resolve('require_check_project', require_check_project)(state, opening)
    expires_at = opening['plan']['limits']['expires_at']
    _require_check_window(expires_at)

    def stopped() -> bool:
        stop_intent_saved, _, saved_stop = files.load_stop(opening, attempt, result)
        return stop_intent_saved is not None or (
            saved_stop is not None and saved_stop['receipt']['decision'] == 'accepted'
        )

    runtime = resolve_temporal()
    first_run_id = result['run_id'] if result is not None else None
    client, handle, description, successor = await resolve('_check_run', _check_run)(
        runtime, files, opening, attempt, first_run_id,
    )
    _require_no_pending_rollover(files, opening, attempt, handle, successor)
    intent = acceptance_intent(opening, identity(attempt), handle.run_id, decision)
    update_id = ACCEPTANCE_UPDATE_PREFIX + command_id
    command: dict[str, Any] = {'intent': intent, 'attempt': update_attempt(intent, update_id)}
    send_acceptance = partial(gateway('_gw_acceptance'), runtime)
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
                successor=successor, send_fn=send_acceptance, read_fn=runtime.read_acceptance,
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
        successor=successor, send_fn=send_acceptance, read_fn=runtime.read_acceptance,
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

    opening, _, result = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign).load()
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
    return await resolve('record_acceptance', record_acceptance)(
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
    files = resolve('CampaignFiles', CampaignFiles)(state.root, project, campaign)
    opening, attempt, result = files.load()
    if opening is None or attempt is None:
        raise ValueError('Campaign successor claim requires a saved original campaign start')
    if not acceptance_contracts_by_id(opening):
        raise ValueError('Campaign plan has no frozen acceptance_contracts')
    resolve('verify_registration', verify_registration)(state, opening)
    resolve('require_check_project', require_check_project)(state, opening)
    expires_at = opening['plan']['limits']['expires_at']
    _require_check_window(expires_at)

    def stopped() -> bool:
        stop_intent_saved, _, saved_stop = files.load_stop(opening, attempt, result)
        return stop_intent_saved is not None or (
            saved_stop is not None and saved_stop['receipt']['decision'] == 'accepted'
        )

    runtime = resolve_temporal()
    first_run_id = result['run_id'] if result is not None else None
    client, handle, description, successor = await resolve('_check_run', _check_run)(
        runtime, files, opening, attempt, first_run_id,
    )
    _require_no_pending_rollover(files, opening, attempt, handle, successor)
    intent = claim_intent(opening, identity(attempt), handle.run_id, claim)
    update_id = CLAIM_UPDATE_PREFIX + command_id
    command: dict[str, Any] = {'intent': intent, 'attempt': update_attempt(intent, update_id)}
    send_claim = partial(gateway('_gw_claim'), runtime)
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
                successor=successor, send_fn=send_claim, read_fn=runtime.read_claim,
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
        successor=successor, send_fn=send_claim, read_fn=runtime.read_claim,
    )
    return _claim_response(opening, command_id, reserved, receipt,
                           new_reservation=not was_reserved and not stopped() and resolve('time', time).time() < expires_at)
