"""Temporal runtime for an active Campaign and its bounded deadline."""

import asyncio
import signal
import time
from contextlib import suppress
from datetime import timedelta
from typing import Any, cast

from temporalio import workflow
from temporalio.api.common.v1 import WorkflowExecution, WorkflowType
from temporalio.api.enums.v1 import (
    ContinueAsNewInitiator,
    EventType,
    UpdateWorkflowExecutionLifecycleStage,
)
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.update.v1 import Input, Meta, Request, WaitPolicy
from temporalio.api.workflowservice.v1 import (
    SignalWorkflowExecutionRequest,
    StartWorkflowExecutionRequest,
    UpdateWorkflowExecutionRequest,
)
from temporalio.client import (
    Client,
    WorkflowContinuedAsNewError,
    WorkflowExecutionStatus,
    WorkflowFailureError,
    WorkflowQueryFailedError,
    WorkflowQueryRejectedError,
)
from temporalio.common import QueryRejectCondition, RetryPolicy, WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.converter import WorkflowSerializationContext
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.exceptions import TimeoutError as ActivityTimeoutError
from temporalio.exceptions import TimeoutType as ActivityTimeoutType
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Worker

with workflow.unsafe.imports_passed_through():
    from ergora.campaigns.history import (
        ACCEPTANCE_UPDATE,
        CHECK_UPDATE,
        CLAIM_UPDATE,
        ROLLOVER_UPDATE,
        RPC_SECONDS,
        RPC_TIMEOUT,
        STOP_UPDATE,
        FollowupHistoryConflict,
        WakeHistoryConflict,
        _read_recipient_history,
        _read_update,
        _read_update_event,
        _readback_followup_history,
        _readback_history,
        _require_screen_notice_check,
        _update_entry,
        _update_outcome,
        _verify_start_event,
        _wake_is_closing,
        memo,
        read_acceptance_history,
        read_task_history,
    )
    from ergora.campaigns.records import (
        ATTEMPT_MEMO,
        FIXED_CHECK_RECOVERY_ACTIVITY,
        FIXED_OWNER_UPDATE_PREFIX,
        MAX_ACCEPTANCE_CLAIMS,
        MAX_ACCEPTANCE_DECISIONS,
        OPENING_MEMO,
        READBACK_ALREADY_ADMITTED,
        READBACK_CLEANUP_SECONDS,
        RECIPIENT_ACTIVITY,
        SCREEN_OWNER_NOTICE_ACTIVITY,
        SCREEN_OWNER_NOTICE_SIGNAL,
        SCREEN_RESULT_RECOVERY_ACTIVITY,
        WORKFLOW_TYPE,
        acceptance_contracts_by_id,
        acceptance_projection,
        acceptance_receipt,
        assignment_intent,
        assignment_task,
        check_receipt,
        check_wake_source,
        checked_readback,
        claim_receipt,
        fixed_owner_cutoff,
        fixed_task_state,
        has_pending_checks,
        identity,
        is_completed_first_owner_notice,
        readback_activity,
        readback_followup_activity,
        readback_followup_id,
        readback_followup_result,
        readback_grant,
        readback_id,
        readback_proof,
        readback_ready_tasks,
        readback_reference,
        readback_result,
        readback_task,
        recipient_delivery_attempts,
        recipient_task,
        reobservation_task,
        require_acceptance_receipt,
        require_check_receipt,
        require_claim_receipt,
        require_rollover_receipt,
        require_screen_owner_notice,
        require_stop_receipt,
        restore_rollover,
        rollover_checkpoint,
        rollover_task,
        same_check_observation,
        screen_owner_notice_activity_id,
        screen_owner_notice_task,
        sha256,
        stop_intent,
        successor_dedup_key,
        tasks_by_id,
        training_readback_task,
        update_receipt,
        uuid_text,
        validate_acceptance_command,
        validate_check_command,
        validate_claim_command,
        validate_rollover_command,
        validate_stop_attempt,
        verified_readback_resource_releases,
        wake_intent,
    )


UPDATE_COMPLETED = UpdateWorkflowExecutionLifecycleStage.UPDATE_WORKFLOW_EXECUTION_LIFECYCLE_STAGE_COMPLETED

_REEXPORTED_HISTORY = (
    FollowupHistoryConflict,
    WakeHistoryConflict,
    _read_recipient_history,
    _readback_followup_history,
    _readback_history,
    _require_screen_notice_check,
    _wake_is_closing,
    read_acceptance_history,
    read_task_history,
)


def record_state(opening, run_id, phase):
    return {'phase': phase, 'opening_sha256': identity(opening), 'workflow_id': opening['workflow_id'],
            'run_id': run_id, 'expires_at': opening['plan']['limits']['expires_at']}


@workflow.defn(name=WORKFLOW_TYPE)
class Campaign:
    @workflow.init
    def __init__(self, opening: dict, checkpoint: dict | None = None):
        self.opening = opening
        self.stop_decision = None
        self.rollover_command = None
        self.expiry_timer = None
        self.check_receipts = {}
        self.check_waits = {}
        self.acceptance_commands: list[dict[str, Any]] = []
        self.acceptance_by_update_id: dict[str, dict[str, Any]] = {}
        self.acceptance_receipts: dict[str, dict[str, Any]] = {}
        self.claim_commands: list[dict[str, Any]] = []
        self.claim_by_update_id: dict[str, dict[str, Any]] = {}
        self.claim_receipts: dict[str, dict[str, Any]] = {}
        self.ready_source = None
        self.screen_notice = None
        self.screen_notice_seen = False
        self.readback = {'status': 'not_armed'} if readback_task(opening) is not None else None
        info = workflow.info()
        start_sha = workflow.memo_value(ATTEMPT_MEMO, default=None)
        if (info.workflow_id != opening['workflow_id'] or info.namespace != opening['scheduler']['namespace']
                or workflow.memo_value(OPENING_MEMO, default=None) != identity(opening) or not sha256(start_sha)):
            raise ApplicationError('Campaign worker input does not match the original start', non_retryable=True)
        if info.run_id == info.first_execution_run_id:
            if checkpoint is not None:
                raise ApplicationError('Campaign original first Run cannot restore a rollover checkpoint', non_retryable=True)
        else:
            if info.continued_run_id != info.first_execution_run_id:
                raise ApplicationError('Campaign successor does not continue its original first Run', non_retryable=True)
            try:
                self.check_waits = restore_rollover(opening, start_sha, info.first_execution_run_id, checkpoint)
            except (ValueError, TypeError, KeyError) as error:
                raise ApplicationError(str(error), non_retryable=True) from error

    @workflow.run
    async def run(self, opening: dict, checkpoint: dict | None = None) -> dict:
        task = readback_task(opening)
        readback = asyncio.create_task(self._one_readback(task)) if task is not None else None
        try:
            remaining = opening['plan']['limits']['expires_at'] - workflow.time()
            if remaining > 0 and self.stop_decision is None and self.rollover_command is None:
                self.expiry_timer = asyncio.create_task(workflow.sleep(remaining))
                try:
                    await self.expiry_timer
                except asyncio.CancelledError:
                    if self.stop_decision is None and self.rollover_command is None:
                        raise
        finally:
            if readback is not None:
                readback.cancel()
                await asyncio.gather(readback, return_exceptions=True)
                if self.readback is not None and self.readback['status'] in ('armed', 'scheduled'):
                    self._readback_unknown('campaign_closed')
        if self.rollover_command is not None:
            await workflow.wait_condition(workflow.all_handlers_finished)
            task = rollover_task(opening)
            assert task is not None
            start_sha = workflow.memo_value(ATTEMPT_MEMO)
            handoff = rollover_checkpoint(opening, start_sha, workflow.info().run_id,
                                          self.check_waits[task['task_id']], self.rollover_command)
            workflow.continue_as_new(args=[opening, handoff],
                                     memo={OPENING_MEMO: identity(opening), ATTEMPT_MEMO: start_sha})
        if self.stop_decision is not None:
            await workflow.wait_condition(workflow.all_handlers_finished)
            return {**self._state('stopped'), 'stop_receipt_sha256': identity(self.stop_decision)}
        return self._state('expired')

    def _readback_unknown(self, reason):
        assert self.readback is not None
        self.readback = {'status': 'unknown', 'reason': reason, 'activity_id': self.readback['activity_id'],
                         **readback_reference(self.readback)}

    async def _one_readback(self, task):
        task_id = task['task_id']
        training = training_readback_task(task)
        if not training:
            await workflow.wait_condition(lambda: task_id in self.check_waits or task_id in self.check_receipts)
        shared = task.get('wake_on_observe') is True
        if self.stop_decision is not None or (task_id in self.check_receipts and not shared):
            return
        waiting = self.check_waits.get(task_id)
        if not training and waiting is None:
            if self.ready_source is not None:
                await self._deliver_result(task, self.ready_source, None)
            return
        grant = readback_grant(self.opening, workflow.info().run_id, task, waiting)
        activity_id = readback_id(grant)
        self.readback = {'status': 'armed', 'activity_id': activity_id, **readback_reference(grant)}
        assigned = None
        if assignment_task(self.opening) is not None:
            intent = assignment_intent(self.opening, workflow.info().run_id, waiting)
            assigned = asyncio.create_task(self._deliver_recipient(intent))
        try:
            await self._time_readback(task, grant, activity_id, shared, assigned)
            if assigned is not None:
                await assigned
        finally:
            if assigned is not None and not assigned.done():
                assigned.cancel()
                await asyncio.gather(assigned, return_exceptions=True)

    async def _time_readback(self, task, grant, activity_id, shared, assigned):
        delay = grant['due_at'] - workflow.time()
        if delay > 0:
            if task.get('wake_on_owner_notice') is True or screen_owner_notice_task(task):
                with suppress(TimeoutError):
                    await workflow.wait_condition(lambda: self.screen_notice is not None
                        if screen_owner_notice_task(task) else self.ready_source is not None
                        and self.ready_source.get('kind') == 'owner_update', timeout=delay)
            else:
                await workflow.sleep(delay)
        if self.screen_notice is not None:
            accepted = await self._check_screen_notice(grant['due_at'])
            if accepted is not True or workflow.time() >= grant['due_at']:
                self.screen_notice = None
                delay = grant['due_at'] - workflow.time()
                if delay > 0 and self.stop_decision is None:
                    await workflow.sleep(delay)
        remaining = grant['deadline_at'] - workflow.time()
        if shared:
            await self._run_shared_intake(task, grant, activity_id, remaining, assigned)
            return
        if self.stop_decision is not None:
            self._readback_unknown('campaign_closed')
        elif task['task_id'] in self.check_receipts:
            self._readback_unknown('task_already_observed')
        elif remaining <= READBACK_CLEANUP_SECONDS:
            self._readback_unknown('read_window_expired')
        else:
            await self._observe_readback(task, grant, activity_id, remaining)
        if 'recipient' in task and self.readback is not None and self.readback['status'] == 'available':
            await self._deliver_result(task, self.readback, assigned)

    async def _check_screen_notice(self, due_at):
        remaining = due_at - workflow.time()
        if remaining <= 0 or self.stop_decision is not None:
            return False
        try:
            return await workflow.execute_activity(SCREEN_OWNER_NOTICE_ACTIVITY, self.screen_notice,
                activity_id=screen_owner_notice_activity_id(self.screen_notice),
                schedule_to_close_timeout=timedelta(seconds=remaining), retry_policy=RetryPolicy(maximum_attempts=1),
                cancellation_type=workflow.ActivityCancellationType.TRY_CANCEL, result_type=bool)
        except ActivityError:
            return False

    async def _run_shared_intake(self, task, grant, activity_id, remaining, assigned):
        if self.stop_decision is not None:
            self._readback_unknown('campaign_closed')
            return
        read = None
        if self.ready_source is not None:
            self._readback_unknown('task_already_observed')
        elif remaining > READBACK_CLEANUP_SECONDS:
            read = asyncio.create_task(self._observe_readback(task, grant, activity_id, remaining))
        else:
            self._readback_unknown('read_window_expired')
        try:
            if self.ready_source is None and remaining > 0:
                try:
                    await workflow.wait_condition(lambda: self.ready_source is not None, timeout=remaining)
                except TimeoutError:
                    if self.readback is not None and self.readback['status'] == 'scheduled':
                        self._readback_unknown('read_window_expired')
                    return
            if self.ready_source is not None and self.stop_decision is None and workflow.time() < grant['deadline_at']:
                await self._deliver_result(task, self.ready_source, assigned)
            if read is not None:
                await read
        finally:
            if read is not None and not read.done():
                read.cancel()
                await asyncio.gather(read, return_exceptions=True)

    async def _observe_readback(self, task, grant, activity_id, remaining):
        assert self.readback is not None
        self.readback['status'] = 'scheduled'
        recovery = {}
        result_activity_id = activity_id
        try:
            activity_kwargs: dict[str, Any] = {
                'activity_id': activity_id,
                'schedule_to_close_timeout': timedelta(seconds=remaining),
                'start_to_close_timeout': timedelta(seconds=remaining),
                'heartbeat_timeout': timedelta(seconds=min(2, remaining)),
                'retry_policy': RetryPolicy(maximum_attempts=1),
                'cancellation_type': workflow.ActivityCancellationType.TRY_CANCEL,
                'result_type': dict,
            }
            if self.screen_notice is not None:
                activity_kwargs['args'] = [grant, self.screen_notice]
            else:
                activity_kwargs['arg'] = grant
            result = await workflow.execute_activity(readback_activity(task), **activity_kwargs)
        except ActivityError as error:
            cause = error.cause
            remaining = grant['deadline_at'] - workflow.time()
            recovery_activity = readback_followup_activity(task)
            reobservation = reobservation_task(task)
            requires_started_read = reobservation or recovery_activity in (
                FIXED_CHECK_RECOVERY_ACTIVITY, SCREEN_RESULT_RECOVERY_ACTIVITY)
            if (recovery_activity is None or self.stop_decision is not None
                    or not isinstance(cause, ActivityTimeoutError) or cause.type != ActivityTimeoutType.HEARTBEAT
                    or (requires_started_read and (error.activity_id != activity_id
                          or error.activity_type != readback_activity(task)
                          or not 0 < error.scheduled_event_id < error.started_event_id))
                    or remaining <= READBACK_CLEANUP_SECONDS):
                self._readback_unknown('original_read_unavailable')
                return
            try:
                followup_kwargs: dict[str, Any] = {
                    'activity_id': readback_followup_id(task, grant),
                    'schedule_to_close_timeout': timedelta(seconds=remaining),
                    'retry_policy': RetryPolicy(maximum_attempts=1),
                    'cancellation_type': workflow.ActivityCancellationType.TRY_CANCEL,
                    'result_type': dict,
                }
                if reobservation:
                    followup_kwargs['heartbeat_timeout'] = timedelta(seconds=min(2, remaining))
                reply = await workflow.execute_activity(recovery_activity, grant, **followup_kwargs)
                recovery, result, result_activity_id = readback_followup_result(task, grant, reply)
            except (ActivityError, ValueError):
                self._readback_unknown('original_read_unavailable')
                return
        if self.stop_decision is not None:
            self._readback_unknown('campaign_closed')
            return
        if workflow.time() >= grant['deadline_at']:
            self._readback_unknown('read_window_expired')
            return
        if task['task_id'] in self.check_receipts and task.get('wake_on_observe') is not True:
            self._readback_unknown('task_already_observed')
            return
        try:
            evidence, job = readback_result(self.opening, task, result_activity_id, result)
        except (KeyError, TypeError, ValueError):
            self._readback_unknown('original_read_unavailable')
            return
        if job is None or job['status'] != 'succeeded':
            self._readback_unknown('original_still_pending')
            return
        self.readback = {**self.readback, 'status': 'available', **readback_proof(evidence, job, result), **recovery}
        if task.get('wake_on_observe') is True:
            if self.ready_source is None:
                self.ready_source = self.readback
            elif not same_check_observation(self.ready_source, self.readback):
                self._readback_unknown('contradictory_evidence')

    async def _deliver_result(self, task, source, assigned):
        if assigned is not None:
            await assigned
        await self._deliver_recipient(wake_intent(self.opening, workflow.info().run_id, task, source))

    async def _deliver_recipient(self, intent):
        allowance = intent['expires_at'] - workflow.time()
        if allowance > 0 and self.stop_decision is None:
            # A bound assignment can recover the original claim. Its native reservation still allows one launch.
            with suppress(ActivityError):
                await workflow.execute_activity(RECIPIENT_ACTIVITY, intent, activity_id=intent['wake_id'],
                    schedule_to_close_timeout=timedelta(seconds=allowance),
                    start_to_close_timeout=timedelta(seconds=allowance),
                    heartbeat_timeout=timedelta(seconds=min(3, allowance)),
                    retry_policy=RetryPolicy(maximum_attempts=recipient_delivery_attempts(self.opening, intent)),
                    cancellation_type=workflow.ActivityCancellationType.TRY_CANCEL, result_type=dict)

    def _state(self, phase):
        result = record_state(self.opening, workflow.info().run_id, phase)
        if 'tasks' in self.opening['plan']:
            result['check_receipts'] = self.check_receipts.copy()
        if has_pending_checks(self.opening):
            result['check_waits'] = self.check_waits.copy()
        if self.readback is not None:
            result['timer_readback'] = self.readback.copy()
        if 'acceptance_contracts' in self.opening['plan']:
            result['acceptance_commands'] = list(self.acceptance_commands)
            result['acceptance_receipts'] = self.acceptance_receipts.copy()
            if self.claim_commands:
                result['claim_commands'] = list(self.claim_commands)
                result['claim_receipts'] = self.claim_receipts.copy()
        return result

    @workflow.update(name=CHECK_UPDATE)
    def observe_check(self, command: dict) -> dict:
        receipt = check_receipt(command)
        waiting = receipt['decision'] == 'waiting_job'
        receipts = self.check_waits if waiting else self.check_receipts
        previous = receipts.get(receipt['task_id'])
        if previous is not None:
            if previous != receipt:
                raise ApplicationError('Campaign task already has different original evidence', non_retryable=True)
            return previous
        task = tasks_by_id(self.opening)[receipt['task_id']]
        if (self.stop_decision is not None or self.rollover_command is not None
                or workflow.time() >= self.opening['plan']['limits']['expires_at']):
            raise ApplicationError('Campaign no longer admits new task observations', non_retryable=True)
        if (receipt['update_id'].startswith(FIXED_OWNER_UPDATE_PREFIX)
                and workflow.time() >= fixed_owner_cutoff(task)):
            reason = ('original owner notice cutoff' if task.get('owner_notice_through_deadline') is True
                      else 'original fallback read time')
            raise ApplicationError(f'Campaign owner notice reached its {reason}', non_retryable=True)
        automatic = readback_ready_tasks(readback_task(self.opening), self.readback or {})
        if not set(task['depends_on']) <= self.check_receipts.keys() | automatic:
            raise ApplicationError('Campaign task dependencies lack an original observation', non_retryable=True)
        if waiting and receipt['task_id'] in self.check_receipts:
            raise ApplicationError('Campaign task already has original terminal evidence', non_retryable=True)
        if not waiting and 'job' in receipt:
            prior_wait = self.check_waits.get(receipt['task_id'])
            if receipt['job'].get('waiting_receipt_sha256') != (identity(prior_wait) if prior_wait is not None else None):
                raise ApplicationError('Campaign terminal check differs from its original waiting receipt', non_retryable=True)
            if receipt['task_id'] in automatic:
                if not same_check_observation(
                        self.readback, {'observation_sha256': receipt['observation_sha256'], **receipt['job']}):
                    raise ApplicationError('Campaign original fixed-check observations contradict each other', non_retryable=True)
                raise ApplicationError('Campaign already admitted its original guarded result',
                                       type=READBACK_ALREADY_ADMITTED, non_retryable=True)
            if (task.get('wake_on_observe') is True and workflow.time() < task['readback']['deadline_at']
                    and (prior_wait is not None or is_completed_first_owner_notice(task, receipt['update_id'], receipt['job']))):
                self.ready_source = check_wake_source(task, prior_wait, receipt)
        receipts[receipt['task_id']] = receipt
        return receipt

    @observe_check.validator
    def validate_observe_check(self, command: dict):
        try:
            validate_check_command(self.opening, workflow.memo_value(ATTEMPT_MEMO), workflow.info().run_id, command)
            update_info = workflow.current_update_info()
            if update_info is None or update_info.id != command['attempt']['update_id']:
                raise ValueError('Campaign check does not bind its original Update ID')
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error

    @workflow.update(name=ACCEPTANCE_UPDATE)
    def record_acceptance(self, command: dict) -> dict:
        update_id = command['attempt']['update_id']
        existing = self.acceptance_by_update_id.get(update_id)
        if existing is not None:
            if identity(existing) != identity(command):
                raise ApplicationError('Campaign acceptance command conflicts with its original recorded decision',
                                       non_retryable=True)
            return self.acceptance_receipts[update_id]
        if (self.stop_decision is not None or self.rollover_command is not None
                or workflow.time() >= self.opening['plan']['limits']['expires_at']):
            raise ApplicationError('Campaign no longer admits new task acceptance decisions', non_retryable=True)
        if len(self.acceptance_commands) >= MAX_ACCEPTANCE_DECISIONS:
            raise ApplicationError('Campaign reached its frozen task acceptance decision limit', non_retryable=True)
        start_sha = workflow.memo_value(ATTEMPT_MEMO)
        try:
            acceptance_projection(
                self.opening,
                start_sha,
                workflow.info().run_id,
                [*self.acceptance_commands, command],
                observed_receipts=self.check_receipts,
            )
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error
        receipt = acceptance_receipt(command)
        self.acceptance_commands.append(command)
        self.acceptance_by_update_id[update_id] = command
        self.acceptance_receipts[update_id] = receipt
        return receipt

    @record_acceptance.validator
    def validate_record_acceptance(self, command: dict):
        try:
            start_sha = workflow.memo_value(ATTEMPT_MEMO)
            validate_acceptance_command(self.opening, start_sha, workflow.info().run_id, command)
            update_info = workflow.current_update_info()
            if update_info is None or update_info.id != command['attempt']['update_id']:
                raise ValueError('Campaign acceptance does not bind its original Update ID')
            existing = self.acceptance_by_update_id.get(update_info.id)
            if existing is not None and identity(existing) != identity(command):
                raise ValueError('Campaign acceptance command conflicts with its original recorded decision')
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error

    @workflow.update(name=CLAIM_UPDATE)
    def claim_successor(self, command: dict) -> dict:
        update_id = command['attempt']['update_id']
        existing = self.claim_by_update_id.get(update_id)
        if existing is not None:
            if identity(existing) != identity(command):
                raise ApplicationError('Campaign claim command conflicts with its original recorded claim',
                                       non_retryable=True)
            return self.claim_receipts[update_id]
        if (self.stop_decision is not None or self.rollover_command is not None
                or workflow.time() >= self.opening['plan']['limits']['expires_at']):
            raise ApplicationError('Campaign no longer admits new successor claims', non_retryable=True)
        if len(self.claim_commands) >= MAX_ACCEPTANCE_CLAIMS:
            raise ApplicationError('Campaign reached its frozen successor claim limit', non_retryable=True)
        start_sha = workflow.memo_value(ATTEMPT_MEMO)
        try:
            projection = acceptance_projection(
                self.opening,
                start_sha,
                workflow.info().run_id,
                self.acceptance_commands,
                claim_commands=self.claim_commands,
                observed_receipts=self.check_receipts,
                verified_resource_releases=verified_readback_resource_releases(readback_task(self.opening), self.readback),
            )
            claim = command['intent']['claim']
            parent_id = claim['parent_task_id']
            contract = acceptance_contracts_by_id(self.opening)[parent_id]
            dedup_id = successor_dedup_key(claim['successor_key'])
            successor = projection[parent_id]['successors_by_key'].get(dedup_id)
            if successor is None:
                raise ValueError('Campaign claim references a successor_key absent from recorded acceptance decisions')
            if claim['executor_id'] != successor['owner'] and claim['executor_id'] not in contract['authorized_deciders']:
                raise ValueError('Campaign claim executor is not authorized for the target successor')
            if successor['claim'] is not None:
                receipt = claim_receipt(command, 'already_claimed', winner=successor['claim']['receipt'])
            elif not successor['launch_permitted']:
                raise ValueError(f"Campaign successor launch is blocked: {successor['launch_block_reason']}")
            else:
                receipt = claim_receipt(command, 'claimed')
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error
        self.claim_commands.append(command)
        self.claim_by_update_id[update_id] = command
        self.claim_receipts[update_id] = receipt
        return receipt

    @claim_successor.validator
    def validate_claim_successor(self, command: dict):
        try:
            start_sha = workflow.memo_value(ATTEMPT_MEMO)
            validate_claim_command(self.opening, start_sha, workflow.info().run_id, command)
            update_info = workflow.current_update_info()
            if update_info is None or update_info.id != command['attempt']['update_id']:
                raise ValueError('Campaign claim does not bind its original Update ID')
            existing = self.claim_by_update_id.get(update_info.id)
            if existing is not None and identity(existing) != identity(command):
                raise ValueError('Campaign claim command conflicts with its original recorded claim')
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error

    @workflow.signal(name=SCREEN_OWNER_NOTICE_SIGNAL)
    def notify_screen_owner(self, *notices):
        if len(notices) != 1:
            return
        notice, = notices
        task = readback_task(self.opening)
        if (task is None or not screen_owner_notice_task(task) or self.stop_decision is not None or self.screen_notice_seen
                or workflow.time() >= task['readback']['due_at']):
            return
        try:
            self.screen_notice = require_screen_owner_notice(self.opening, workflow.info().run_id, task, notice)
        except ValueError:
            return
        self.screen_notice_seen = True

    @workflow.update(name=ROLLOVER_UPDATE)
    def rollover(self, command: dict) -> dict:
        intent, attempt = command['intent'], command['attempt']
        if self.rollover_command is None:
            self.rollover_command = command
            if self.expiry_timer is not None:
                self.expiry_timer.cancel()
        return update_receipt(intent, attempt, 'committed')

    @rollover.validator
    def validate_rollover(self, command: dict):
        info = workflow.info()
        try:
            validate_rollover_command(self.opening, workflow.memo_value(ATTEMPT_MEMO), info.run_id, command)
            update_info = workflow.current_update_info()
            if (info.run_id != info.first_execution_run_id or self.stop_decision is not None
                    or workflow.time() >= self.opening['plan']['limits']['expires_at']
                    or self.check_receipts or update_info is None or update_info.id != command['attempt']['update_id']
                    or (self.rollover_command is not None and self.rollover_command != command)):
                raise ValueError('Campaign rollover no longer admits a new decision')
            task = rollover_task(self.opening)
            if task is None:
                raise ValueError('Campaign rollover requires its exact original waiting receipt')
            wait = self.check_waits.get(task['task_id'])
            if wait is None or identity(wait) != command['intent']['waiting_receipt_sha256']:
                raise ValueError('Campaign rollover requires its exact original waiting receipt')
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error

    @workflow.update(name=STOP_UPDATE)
    def stop(self, command: dict) -> dict:
        intent, attempt = command['intent'], command['attempt']
        if self.stop_decision is not None:
            if self.stop_decision['attempt_sha256'] != identity(attempt):
                raise ApplicationError('Campaign already has a different stop decision', non_retryable=True)
            return self.stop_decision
        if workflow.time() >= self.opening['plan']['limits']['expires_at']:
            return update_receipt(intent, attempt, 'expired')
        self.stop_decision = update_receipt(intent, attempt, 'accepted')
        if self.expiry_timer is not None:
            self.expiry_timer.cancel()
        return self.stop_decision

    @stop.validator
    def validate_stop(self, command: dict):
        info = workflow.info()
        expected = stop_intent(self.opening, workflow.memo_value(ATTEMPT_MEMO), info.run_id)
        try:
            if self.rollover_command is not None:
                raise ValueError('Campaign first Run is closing for its original rollover')
            if (not isinstance(command, dict) or command.keys() != {'intent', 'attempt'}
                    or identity(command['intent']) != identity(expected) or not isinstance(command['attempt'], dict)):
                raise ValueError('Campaign stop does not bind its original opening and first Run')
            validate_stop_attempt(expected, command['attempt'])
            update_info = workflow.current_update_info()
            if (update_info is None or update_info.id != command['attempt']['update_id']
                    or (self.stop_decision is not None
                        and self.stop_decision['attempt_sha256'] != identity(command['attempt']))):
                raise ValueError('Campaign stop does not bind its original Update attempt')
        except ValueError as error:
            raise ApplicationError(str(error), non_retryable=True) from error

    @workflow.query
    def state(self) -> dict:
        result = self._state('waiting_for_expiry')
        if 'tasks' in self.opening['plan']:
            result['check_admission_open'] = self.stop_decision is None and self.rollover_command is None
        return result

    @workflow.query(name='ergora_campaign_stop_capability')
    def stop_capability(self) -> dict:
        return record_state(self.opening, workflow.info().run_id, 'stop_supported')

    @workflow.query(name='ergora_campaign_rollover_capability')
    def rollover_capability(self) -> dict:
        return record_state(self.opening, workflow.info().run_id, 'rollover_supported')


async def connect(opening):
    scheduler = opening['scheduler']
    try:
        return await Client.connect(scheduler['address'], namespace=scheduler['namespace'])
    except (OSError, RuntimeError) as error:
        raise ConnectionError('Original Temporal connection failed') from error


async def send_screen_owner_notice(client, opening, notice, cutoff):
    if client.namespace != opening['scheduler']['namespace']:
        raise ValueError('Screen owner notice requires the original Temporal namespace')
    workflow_id = opening['workflow_id']
    request = SignalWorkflowExecutionRequest(namespace=client.namespace,
        workflow_execution=WorkflowExecution(workflow_id=workflow_id, run_id=notice['run_id']),
        signal_name=SCREEN_OWNER_NOTICE_SIGNAL, request_id=identity(notice), identity=client.identity)
    converter = client.data_converter.with_context(WorkflowSerializationContext(client.namespace, workflow_id))
    request.input.payloads.extend(await converter.encode([notice]))
    remaining = cutoff - time.time()
    if remaining <= 0:
        return
    await client.workflow_service.signal_workflow_execution(request, retry=False,
        timeout=timedelta(seconds=min(RPC_SECONDS, remaining)))


async def start(client, opening, attempt):
    namespace = opening['scheduler']['namespace']
    if client.namespace != namespace:
        raise ValueError('Temporal client does not use the original campaign namespace')
    request = StartWorkflowExecutionRequest(
        namespace=namespace, workflow_id=opening['workflow_id'], workflow_type=WorkflowType(name=WORKFLOW_TYPE),
        task_queue=TaskQueue(name=opening['task_queue']), identity=client.identity,
        request_id=attempt['attempt_id'], workflow_id_conflict_policy=cast(Any, WorkflowIDConflictPolicy.FAIL),
        workflow_id_reuse_policy=cast(Any, WorkflowIDReusePolicy.REJECT_DUPLICATE),
    )
    converter = client.data_converter.with_context(WorkflowSerializationContext(namespace, request.workflow_id))
    request.input.payloads.extend(await converter.encode([opening]))
    for key, digest in memo(opening, attempt).items():
        request.memo.fields[key].CopyFrom((await converter.encode([digest]))[0])
    # Client.start_workflow always enables SDK transport retries. The saved
    # attempt permits one Start send, then original-History reconciliation.
    response = await client.workflow_service.start_workflow_execution(request, retry=False, timeout=RPC_TIMEOUT)
    if response.started:
        return response.first_execution_run_id or response.run_id
    return None


async def _supports_update(handle, opening, query, phase):
    try:
        async with asyncio.timeout(2):
            observed = await handle.query(query, reject_condition=QueryRejectCondition.NOT_OPEN,
                                          rpc_timeout=timedelta(seconds=2))
    except (RPCError, TimeoutError, WorkflowQueryFailedError, WorkflowQueryRejectedError):
        return False
    require_state(observed, opening, handle.run_id, phase)
    return True


async def stop_supported(handle, opening):
    return await _supports_update(handle, opening, Campaign.stop_capability, 'stop_supported')


async def rollover_supported(handle, opening):
    return await _supports_update(handle, opening, Campaign.rollover_capability, 'rollover_supported')


async def send_stop(client, command, *, first_run_id=None):
    return await _send_update(client, command, STOP_UPDATE, require_stop_receipt, first_run_id=first_run_id)


async def send_check(client, command, *, expires_at, first_run_id=None):
    return await _send_update(client, command, CHECK_UPDATE, require_check_receipt, expires_at=expires_at,
                              first_run_id=first_run_id)


async def send_rollover(client, command, *, expires_at):
    return await _send_update(client, command, ROLLOVER_UPDATE, require_rollover_receipt, expires_at=expires_at)


async def send_acceptance(client, command, *, expires_at, first_run_id=None):
    return await _send_update(client, command, ACCEPTANCE_UPDATE, require_acceptance_receipt,
                              expires_at=expires_at, first_run_id=first_run_id)


async def read_acceptance(client, handle, command):
    return await _read_update(client, handle, command, ACCEPTANCE_UPDATE, require_acceptance_receipt)


async def send_claim(client, command, *, expires_at, first_run_id=None):
    return await _send_update(client, command, CLAIM_UPDATE, require_claim_receipt,
                              expires_at=expires_at, first_run_id=first_run_id)


async def read_claim(client, handle, command):
    return await _read_update(client, handle, command, CLAIM_UPDATE, require_claim_receipt)


async def _send_update(client, command, update_name, require_receipt, *, expires_at=None, first_run_id=None):
    intent, attempt = command['intent'], command['attempt']
    run = WorkflowExecution(workflow_id=intent['workflow_id'], run_id=intent['run_id'])
    converter = client.data_converter.with_context(WorkflowSerializationContext(client.namespace, run.workflow_id))
    request = UpdateWorkflowExecutionRequest(
        namespace=client.namespace, workflow_execution=run, first_execution_run_id=first_run_id or run.run_id,
        wait_policy=WaitPolicy(lifecycle_stage=UPDATE_COMPLETED),
        request=Request(meta=Meta(update_id=attempt['update_id'], identity=client.identity),
                        input=Input(name=update_name)),
    )
    request.request.input.args.payloads.extend(await converter.encode([command]))
    timeout = RPC_TIMEOUT
    if expires_at is not None:
        remaining = expires_at - time.time()
        if remaining <= 0:
            return None
        timeout = timedelta(seconds=min(RPC_SECONDS, remaining))
        if not timeout:
            return None
    response = await client.workflow_service.update_workflow_execution(request, retry=False, timeout=timeout)
    if (response.stage != UPDATE_COMPLETED or response.update_ref.workflow_execution != run
            or response.update_ref.update_id != attempt['update_id'] or not response.outcome.HasField('success')):
        return None
    try:
        return await _update_outcome(converter, command, response.outcome, require_receipt)
    except (ValueError, RuntimeError):
        # A mismatched acknowledgement cannot witness a decision. Read the
        # original History with the same attempt ID instead.
        return None


async def read_stop(client, handle, command):
    return await _read_update(client, handle, command, STOP_UPDATE, require_stop_receipt)


async def read_check(client, handle, command):
    return await _read_update(client, handle, command, CHECK_UPDATE, require_check_receipt)


async def original(client, opening, attempt, run_id):
    """Verify the first start event on a pinned run, without following resets or successors."""
    if client.namespace != opening['scheduler']['namespace']:
        raise ValueError('Temporal client does not use the original campaign namespace')
    handle = client.get_workflow_handle(opening['workflow_id'], run_id=run_id)
    description = await handle.describe(rpc_timeout=RPC_TIMEOUT)
    first = description.raw_description.workflow_execution_info.first_run_id
    if first != description.run_id or (run_id is not None and description.run_id != run_id):
        raise ValueError('Campaign observation did not select its original first run')
    run_id = description.run_id
    handle = client.get_workflow_handle(opening['workflow_id'], run_id=run_id)
    expected_memo = memo(opening, attempt)
    if description.id != opening['workflow_id'] or await description.memo() != expected_memo:
        raise ValueError('Campaign workflow ID or original dispatch memo differs')
    async for event in handle.fetch_history_events(page_size=1, rpc_timeout=RPC_TIMEOUT):
        await _verify_start_event(client.data_converter, event, opening, run_id, expected_memo)
        return handle, description
    raise ValueError('Campaign original start History is missing its first event')


async def current(client, files, opening, attempt, first_run_id):
    handle, description = await original(client, opening, attempt, first_run_id)
    task = rollover_task(opening)
    if task is None or description.status != WorkflowExecutionStatus.CONTINUED_AS_NEW:
        return handle, description, None
    command = files.load_rollover(opening, attempt, handle.run_id)
    waiting = files.load_check(opening, attempt, handle.run_id, task, waiting=True)
    return await rollover_successor(client, handle, opening, attempt, waiting, command)


async def rollover_successor(client, first, opening, attempt, waiting_command, rollover_command):
    if waiting_command is None or rollover_command is None:
        raise ValueError('Campaign predecessor lacks its saved waiting or rollover command')
    start_sha = identity(attempt)
    validate_rollover_command(opening, start_sha, first.run_id, rollover_command)
    converter = client.data_converter.with_context(WorkflowSerializationContext(client.namespace, first.id))
    commands = {CHECK_UPDATE: (waiting_command, require_check_receipt),
                ROLLOVER_UPDATE: (rollover_command, require_rollover_receipt)}
    entries = {name: {command['attempt']['update_id']: _update_entry(first, command)}
               for name, (command, _) in commands.items()}
    last = None
    async for event in first.fetch_history_events(rpc_timeout=RPC_TIMEOUT):
        if event.HasField('workflow_execution_update_accepted_event_attributes'):
            accepted = event.workflow_execution_update_accepted_event_attributes
            name = accepted.accepted_request.input.name
            if name in (CHECK_UPDATE, STOP_UPDATE, ROLLOVER_UPDATE) and (
                    name not in entries or accepted.protocol_instance_id not in entries[name]):
                raise ValueError('Campaign predecessor contains another accepted task or control command')
        for name, (_, require_receipt) in commands.items():
            await _read_update_event(converter, event, entries[name], name, require_receipt)
        last = event
    if (last is None or last.event_type != EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CONTINUED_AS_NEW
            or not last.HasField('workflow_execution_continued_as_new_event_attributes')):
        raise ValueError('Campaign predecessor lacks its native rollover close event')
    waiting, = entries[CHECK_UPDATE].values()
    committed, = entries[ROLLOVER_UPDATE].values()
    if (waiting.get('receipt') is None or committed.get('receipt') is None
            or not waiting['accepted_event_id'] < waiting['completed_event_id'] < committed['accepted_event_id']
            < committed['completed_event_id'] < last.event_id):
        raise ValueError('Campaign rollover lacks its exact ordered predecessor Update decisions')
    close = last.workflow_execution_continued_as_new_event_attributes
    successor_id = close.new_execution_run_id
    if (not uuid_text(successor_id) or successor_id == first.run_id or close.workflow_type.name != WORKFLOW_TYPE
            or close.task_queue.name != opening['task_queue']
            or close.initiator not in (ContinueAsNewInitiator.CONTINUE_AS_NEW_INITIATOR_UNSPECIFIED,
                                       ContinueAsNewInitiator.CONTINUE_AS_NEW_INITIATOR_WORKFLOW)):
        raise ValueError('Campaign predecessor rollover link differs from its original route')
    checkpoint = rollover_checkpoint(opening, start_sha, first.run_id, waiting['receipt'], rollover_command)
    restore_rollover(opening, start_sha, first.run_id, checkpoint)
    if identity(await converter.decode(close.input.payloads)) != identity([opening, checkpoint]):
        raise ValueError('Campaign predecessor rollover carried a different checkpoint')
    for key, digest in memo(opening, attempt).items():
        if key not in close.memo.fields or await converter.decode([close.memo.fields[key]]) != [digest]:
            raise ValueError('Campaign predecessor rollover dispatch memo differs')
    if set(close.memo.fields) != set(memo(opening, attempt)):
        raise ValueError('Campaign predecessor rollover has unexpected dispatch memo fields')
    current = client.get_workflow_handle(first.id, run_id=successor_id)
    description = await current.describe(rpc_timeout=RPC_TIMEOUT)
    if (description.run_id != successor_id or description.id != first.id
            or description.raw_description.workflow_execution_info.first_run_id != first.run_id
            or description.status == WorkflowExecutionStatus.CONTINUED_AS_NEW):
        raise ValueError('Campaign observation did not select its one original rollover successor')
    first_event = await anext(current.fetch_history_events(page_size=1, rpc_timeout=RPC_TIMEOUT), None)
    if (first_event is None or first_event.event_id != 1
            or first_event.event_type != EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED
            or not first_event.HasField('workflow_execution_started_event_attributes')):
        raise ValueError('Campaign rollover successor lacks its native start event')
    started = first_event.workflow_execution_started_event_attributes
    if (started.workflow_id != first.id or started.continued_execution_run_id != first.run_id
            or started.first_execution_run_id != first.run_id or started.original_execution_run_id != successor_id
            or started.attempt != 1 or started.initiator != ContinueAsNewInitiator.CONTINUE_AS_NEW_INITIATOR_WORKFLOW
            or started.workflow_type.name != WORKFLOW_TYPE or started.task_queue.name != opening['task_queue']
            or started.memo != close.memo or started.input != close.input):
        raise ValueError('Campaign rollover successor start differs from its verified predecessor')
    return current, description, checkpoint


def require_state(observed, opening, run_id, phase):
    if identity(observed) != identity(record_state(opening, run_id, phase)):
        raise ValueError('Campaign Workflow state differs from the original plan or run')
    return observed


async def runtime_status(handle, description, opening, stop=None, *, start_attempt_sha256=None, rollover=None,
                         include_admission=False, authority_revoked=False):
    temporal_status = description.status
    if temporal_status == WorkflowExecutionStatus.RUNNING:
        try:
            async with asyncio.timeout(2):
                observed = await handle.query(Campaign.state, rpc_timeout=timedelta(seconds=2))
        except (RPCError, TimeoutError, WorkflowQueryFailedError, WorkflowQueryRejectedError):
            return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
        if 'tasks' in opening['plan'] and (not isinstance(observed, dict) or 'check_receipts' not in observed):
            return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
        expected = record_state(opening, description.run_id, 'waiting_for_expiry')
        return _observed_state(observed, expected, opening, start_attempt_sha256, temporal_status,
                               stop=stop, rollover=rollover, include_admission=include_admission,
                               authority_revoked=authority_revoked)
    if temporal_status == WorkflowExecutionStatus.COMPLETED:
        observed = await handle.result(follow_runs=False, rpc_timeout=RPC_TIMEOUT)
        if isinstance(observed, dict) and observed.get('phase') == 'stopped':
            if stop is None or stop['decision'] != 'accepted':
                return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
            expected = {**record_state(opening, description.run_id, 'stopped'), 'stop_receipt_sha256': identity(stop)}
        else:
            if stop is not None and stop['decision'] == 'accepted':
                raise ValueError('Campaign completion does not reflect its original stop decision')
            if description.close_time is None or description.close_time.timestamp() < opening['plan']['limits']['expires_at']:
                raise ValueError('Campaign Workflow completion preceded its original expiry')
            expected = record_state(opening, description.run_id, 'expired')
        return _observed_state(observed, expected, opening, start_attempt_sha256, temporal_status,
                               stop=stop, rollover=rollover, authority_revoked=authority_revoked)
    return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}


def _observed_state(observed, expected, opening, start_attempt_sha256, temporal_status, *, stop=None, rollover=None,
                    include_admission=False, authority_revoked=False):
    extra: dict[str, Any] = {}
    observed_checks: dict[str, dict[str, Any]] | None = None
    observed_readback: dict[str, Any] | None = None
    if isinstance(observed, dict):
        observed = dict(observed)
    if 'tasks' in opening['plan'] and isinstance(observed, dict) and 'check_receipts' in observed:
        if has_pending_checks(opening) and not isinstance(observed.get('check_waits'), dict):
            return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
        waits = observed.pop('check_waits') if has_pending_checks(opening) else None
        waiting_run = None
        if rollover is not None:
            waiting = rollover['waiting_receipt']
            if waits != {waiting['task_id']: waiting}:
                raise ValueError('Campaign successor state differs from its verified predecessor wait')
            waiting_run = rollover['predecessor_run_id']
        selected = readback_task(opening)
        readback = (checked_readback(opening, expected['run_id'], waits, observed.pop('timer_readback', None))
                    if selected is not None else None)
        observed_readback = readback
        observed_checks = observed.pop('check_receipts')
        tasks = fixed_task_state(opening, start_attempt_sha256, expected['run_id'], observed_checks,
                                 waits, waiting_run=waiting_run, readback=readback)
        active = False
        if temporal_status == WorkflowExecutionStatus.RUNNING:
            admitting = observed.pop('check_admission_open', None)
            if type(admitting) is not bool:
                return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
            active = (admitting and time.time() < expected['expires_at']
                      and (stop is None or stop['decision'] != 'accepted'))
            if active and include_admission:
                extra['_original_admission_open'] = True
        if selected is not None:
            tasks[selected['task_id']]['readback_observation'] = readback
        extra['tasks'] = {task_id: {**task, 'eligible': active and not training_readback_task(task) and task['status'] in ('ready', 'waiting_job')}
                          for task_id, task in tasks.items()}
    elif 'tasks' in opening['plan']:
        return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
    if acceptance_contracts_by_id(opening):
        if (not isinstance(observed, dict) or not isinstance(observed.get('acceptance_commands'), list)
                or not isinstance(observed.get('acceptance_receipts'), dict)):
            return {'temporal_status': temporal_status.name, 'workflow_state_status': 'unavailable'}
        acc_commands = observed.pop('acceptance_commands')
        acc_receipts = observed.pop('acceptance_receipts')
        if len(acc_commands) != len(acc_receipts):
            raise ValueError('Campaign acceptance state commands and receipts differ')
        for cmd in acc_commands:
            if not isinstance(cmd, dict) or not isinstance(cmd.get('attempt'), dict):
                raise ValueError('Campaign acceptance state contains malformed command')
            uid = cmd['attempt'].get('update_id')
            if uid not in acc_receipts:
                raise ValueError('Campaign acceptance state is missing its command receipt')
            require_acceptance_receipt(cmd['intent'], cmd['attempt'], acc_receipts[uid])
        claim_cmds: list[dict[str, Any]] = []
        if 'claim_commands' in observed or 'claim_receipts' in observed:
            raw_claims = observed.pop('claim_commands', None)
            raw_claim_receipts = observed.pop('claim_receipts', None)
            if (not isinstance(raw_claims, list) or not isinstance(raw_claim_receipts, dict)
                    or len(raw_claims) != len(raw_claim_receipts)):
                raise ValueError('Campaign claim state commands and receipts differ')
            for cmd in raw_claims:
                if not isinstance(cmd, dict) or not isinstance(cmd.get('attempt'), dict):
                    raise ValueError('Campaign claim state contains malformed command')
                uid = cmd['attempt'].get('update_id')
                if uid not in raw_claim_receipts:
                    raise ValueError('Campaign claim state is missing its command receipt')
                require_claim_receipt(cmd['intent'], cmd['attempt'], raw_claim_receipts[uid])
            claim_cmds = raw_claims
        stopped = (stop is not None and stop['decision'] == 'accepted') or expected.get('phase') == 'stopped'
        expired = expected.get('phase') == 'expired' or time.time() >= expected['expires_at']
        extra['task_acceptance'] = acceptance_projection(
            opening,
            start_attempt_sha256,
            expected['run_id'],
            acc_commands,
            claim_commands=claim_cmds,
            observed_receipts=observed_checks,
            verified_resource_releases=verified_readback_resource_releases(readback_task(opening), observed_readback),
            stop_requested=stopped,
            expired=expired,
            authority_revoked=authority_revoked,
            state_source='workflow',
        )
    if identity(observed) != identity(expected):
        raise ValueError('Campaign Workflow state differs from the original plan or run')
    return {'temporal_status': temporal_status.name, 'workflow_state_status': 'observed', 'workflow_state': observed, **extra}


async def _retry_worker_read(read, *args, **options):
    """Retry transient reads within the caller's existing Worker deadline."""
    while True:
        try:
            return await read(*args, **options)
        except RPCError as error:
            if error.status not in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise
        except (TimeoutError, ConnectionError):
            pass
        await asyncio.sleep(.25)


async def open_worker_run(files, opening, attempt, first_run):
    """Bind the Worker to a verified original Run within one startup window."""
    async with asyncio.timeout(RPC_SECONDS):
        client = await _retry_worker_read(connect, opening)
        handle, description, successor = await _retry_worker_read(current, client, files, opening, attempt, first_run)
    return client, handle, description, successor


async def run_worker(client, handle, opening, files, attempt, *, poller_identity=None, next_run=None,
                     owner_observer=None, claim_assignment=None):
    """Poll only the saved queue until the original run closes, or the foreground worker stops."""
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous = signal.getsignal(signal.SIGTERM)
    if previous is not None:
        signal.signal(signal.SIGTERM, lambda *_: loop.call_soon_threadsafe(stopped.set))

    async def wait_for_completion():
        # Only a bounded final poll is needed if the operator starts a worker after expiry.
        after_expiry = max(0, opening['plan']['limits']['expires_at'] - time.time())
        selected = handle
        async with asyncio.timeout(after_expiry + RPC_SECONDS):
            while True:
                try:
                    return await _retry_worker_read(selected.result, follow_runs=False)
                except WorkflowContinuedAsNewError:
                    if next_run is None or selected.run_id != handle.run_id:
                        raise
                    selected = await _retry_worker_read(next_run, selected)

    try:
        activities = []
        task = readback_task(opening)
        if task is not None:
            from ergora.campaigns.readback import CampaignReadback

            reader = CampaignReadback(files, opening, attempt, handle.run_id)
            activities.append(reader.activity_for(task))
            if screen_owner_notice_task(task):
                activities.append(reader.check_screen_owner_notice)
            recovery = reader.recovery_activity_for(task)
            if recovery is not None:
                activities.append(recovery)
        if recipient_task(opening) is not None:
            from ergora.campaigns.recipient import CodexRecipient

            async def read_wake_history(commands, *, independent=False):
                async with asyncio.timeout(RPC_SECONDS):
                    history_client = await connect(opening)
                    original = history_client.get_workflow_handle(opening['workflow_id'], run_id=handle.run_id)
                    wake = None
                    try:
                        _, _, wake, _, _, assignment = await read_task_history(
                            history_client, original, opening, commands, start_attempt=attempt)
                    except WakeHistoryConflict as error:
                        if not independent:
                            raise
                        assignment = error.assignment
                return assignment if independent else wake

            options = {'claim_assignment': claim_assignment} if claim_assignment is not None else {}
            activities.append(CodexRecipient(
                files, opening, attempt, handle.run_id, read_wake_history=read_wake_history, **options).deliver)
        worker = Worker(client, task_queue=opening['task_queue'], workflows=[Campaign], activities=activities,
                        identity=poller_identity,
                        graceful_shutdown_timeout=timedelta(seconds=READBACK_CLEANUP_SECONDS if activities else 0))
        async with worker:
            closing = asyncio.create_task(wait_for_completion())
            stopping = asyncio.create_task(stopped.wait())
            owned = [closing, stopping]
            if owner_observer is not None:
                owned.append(asyncio.create_task(owner_observer()))
            try:
                await asyncio.wait((closing, stopping), return_when=asyncio.FIRST_COMPLETED)
                if closing.done():
                    # The caller reads this pinned run again and reports its actual terminal status.
                    with suppress(WorkflowFailureError, WorkflowContinuedAsNewError):
                        closing.result()
                    return 'closed'
                return 'interrupted'
            finally:
                for task in owned:
                    task.cancel()
                await asyncio.gather(*owned, return_exceptions=True)
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
