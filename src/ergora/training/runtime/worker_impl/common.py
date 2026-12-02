"""Shared Temporal imports, activity bindings, round I/O helpers, and facade binding for training worker."""

import asyncio
import json
import logging
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType
from typing import Any, TypeVar

try:
    from temporalio import workflow
except ModuleNotFoundError as error:
    if error.name != 'temporalio':
        raise
    workflow = None

with workflow.unsafe.imports_passed_through() if workflow is not None else nullcontext():
    import ergora.training.cycles as training_cycles
    import ergora.training.execution_protocol as protocol
    from ergora.runtime import processes
    from ergora.storage.assets import decode_record
    from ergora.training.cycles import _CycleCapacityError
    from ergora.training.runtime.budget import TASK_QUEUE, check_cycle_predecessors
    from ergora.training.runtime.submission import _Submission
    if workflow is not None:
        from temporalio.common import RetryPolicy
        from temporalio.converter import DefaultFailureConverter, FailureConverter
        from temporalio.exceptions import ActivityError, ApplicationError
    else:
        RetryPolicy: Any = None
        DefaultFailureConverter: Any = None
        FailureConverter: Any = object
        ActivityError: Any = Exception
        ApplicationError: Any = Exception

_T = TypeVar('_T')
_FACADE: ModuleType | None = None


def bind_facade(module: ModuleType) -> None:
    """Register the public worker facade for runtime attribute resolution."""
    global _FACADE
    _FACADE = module


def resolve(name: str, default: _T) -> _T:
    """Return a symbol from the bound public facade when available, falling back to default."""
    if _FACADE is not None:
        return getattr(_FACADE, name, default)
    return default


_CYCLE_LIMIT = protocol._CYCLE_LIMIT
_REQUEST_RETENTION_PROTOCOL = protocol._REQUEST_RETENTION_PROTOCOL
_CycleOperation = protocol._CycleOperation
_request_retention_envelope = protocol._request_retention_envelope
_cycle_snapshot = protocol._cycle_snapshot


if workflow is not None:
    class _CycleFailureConverter(FailureConverter):
        """Bound the complete SDK failure after the default converter builds its tree."""

        def __init__(self):
            self._default = DefaultFailureConverter()

        def to_failure(self, exception, payload_converter, failure):
            # Delegate the entire tree. Default recursion must never reenter this
            # boundary and hide aggregate overflow by replacing individual causes.
            self._default.to_failure(exception, payload_converter, failure)
            if failure.ByteSize() > _CYCLE_LIMIT:
                failure.Clear()
                failure.message = 'Complete cycle SDK failure exceeds 32 KiB'
                failure.application_failure_info.type = 'cycle_failure_capacity_exceeded'
                failure.application_failure_info.non_retryable = True
                if failure.ByteSize() > _CYCLE_LIMIT:
                    raise _CycleCapacityError('Complete cycle SDK capacity failure cannot be encoded')

        def from_failure(self, failure, payload_converter):
            return self._default.from_failure(failure, payload_converter)
else:
    _CycleFailureConverter = None  # type: ignore[assignment]


class _RoundRetentionError(RuntimeError):
    pass


def _retain_round_reader(payload: dict, name: str, value: dict) -> None:
    if payload['identity']['mode'] not in protocol.CYCLE_MEASUREMENT_MODES:
        return
    try:
        raw = (json.dumps({'reader': name, 'value': value}, ensure_ascii=False, sort_keys=True,
                          separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
        if sys.stderr.buffer.write(raw) != len(raw):
            raise OSError('Complete original reader diagnostic was only partially written')
        sys.stderr.buffer.flush()
    except (OSError, ValueError, TypeError, UnicodeError) as error:
        raise _RoundRetentionError('Complete original round reader diagnostic was not flushed: ' + str(error)) from error


def _cycle_submission(plan: dict, admission, ordinal: int):
    """Locate the original bound intent independently of its live owner."""
    authorization = admission.authorization
    ident = plan['definition']['candidates'][ordinal]['experiment_id']
    operation = _Submission({'project': plan['project'], 'control_home': authorization['control_home'],
                             'experiment_id': ident})
    intent = operation.load()
    if intent is None:
        return operation, None
    admission.bind(intent, plan)
    if (intent['project_revision'] != authorization['project_revision']
            or intent['budget']['controller']['ordinal'] != ordinal):
        raise ValueError('Cycle notification differs from the original selected revision or ordinal')
    return operation, intent


def _cycle_target(plan: dict, admission, ordinal: int):
    """Resolve the exact original owner for notification or execution observation."""
    operation, intent = resolve('_cycle_submission', _cycle_submission)(plan, admission, ordinal)
    if intent is None:
        return operation, None, None
    try:
        owner = protocol.owner_record(decode_record(
            protocol.read_raw(operation.path('.budget/owner.json'))))
    except FileNotFoundError:
        return operation, intent, None
    if (owner['intent_sha256'] != training_cycles._sha(intent)
            or owner['authorization_sha256'] != admission.authorization['sha256']):
        raise ValueError('Cycle target owner differs from its complete original intent or authorization')
    return operation, intent, owner


def _activity_active(payload):
    protocol.read_cycle_supervisor(payload, live=True)
    identity = payload['identity']
    if (protocol.cycle_operation_remaining(payload) <= 0
            or processes.identity(identity['parent']['pid']) != identity['parent']):
        raise ValueError('Original activity observation window or parent ended')


def _activity_binding(payload, admission):
    context = payload['activity_context']
    protocol.validate_cycle_activity_context(context, measurement_action=payload['identity']['mode']
        if payload['identity']['mode'] in protocol.CYCLE_MEASUREMENT_MODES else None)
    saved = admission.submission()
    intent = saved['intent']
    if (intent is None or not saved['attempt_saved'] or saved['status'] == 'rejected'
            or intent['workflow_input'] != context['workflow_input']
            or intent['workflow_id'] != context['activity_source']['workflow_id']
            or (saved['run_id'] is not None and saved['run_id'] != context['activity_source']['workflow_run_id'])):
        raise ValueError('SDK activity differs from its complete original controller attempt or run')
    if payload['identity']['mode'] != 'inspect-controller-activity' and saved['run_id'] is None:
        raise ValueError('SDK activity requires its authenticated original receipt')
    controller = payload.get('start_context', {}).get('controller')
    if controller is not None and any(controller[key] != value for key, value in {
            'workflow_id': intent['workflow_id'], 'run_id': context['activity_source']['workflow_run_id'],
            'intent_sha256': protocol.CycleAdmission._sha(intent)}.items()):
        raise ValueError('Candidate source differs from its authenticated activity controller')
    return saved


def _round_sync_file(path: Path, root: Path, active, *, raw: bytes | None = None, validate=None) -> bytes:
    """Confirm the same ordinary fd, directory chain and reopened raw/inode."""
    active()
    if raw is not None:
        # Check all ancestors using the original nonblocking safe-file owner.
        for parent in (path.parent, *path.parent.parents):
            if parent.is_symlink() or not parent.is_dir():
                raise ValueError('Round observation requires ordinary original directories')
        stream = path.open('x+b')
    else:
        stream = os.fdopen(protocol._fd(path), 'rb')
    with stream:
        if raw is not None:
            stream.write(raw)
            stream.flush()
        else:
            raw = stream.read(protocol.ARTIFACT_LIMIT + 1)
            if not 0 < len(raw) <= protocol.ARTIFACT_LIMIT:
                raise _CycleCapacityError('Complete original round index exceeds its artifact capacity')
        original = os.fstat(stream.fileno())
        if validate is not None:
            validate(raw)
        active()
        os.fsync(stream.fileno())
        active()
        protocol.sync_directories(path.parent, root)
    active()
    with os.fdopen(protocol._fd(path), 'rb') as reopened:
        current = os.fstat(reopened.fileno())
        if ((original.st_dev, original.st_ino) != (current.st_dev, current.st_ino)
                or reopened.read(len(raw) + 1) != raw):
            raise ValueError('Original round artifact changed inode or complete raw bytes during synchronization')
    active()
    return raw


def _round_read_evidence(payload, state, project, experiment, active):
    import ergora.training.application as training

    active()
    observed = training.evidence(state, project, experiment, artifact=None)
    _retain_round_reader(payload, 'evidence', observed)
    active()
    return observed


def _round_previous(payload, plan, admission, active):
    """H checks a real selected binding before or after child-intent birth."""
    from perf_temporal.connection import connect

    authorization = admission.authorization
    ready = decode_record(protocol.read_raw(admission.directory / 'ready.json'))
    binding = {'cycle_id': authorization['cycle_id'], 'authorization_sha256': authorization['sha256'],
               'task_queue': TASK_QUEUE, 'controller': payload['start_context']['controller']}

    def remaining():
        active()
        return protocol.cycle_operation_remaining(payload)

    async def check():
        async with asyncio.timeout(remaining()):
            client = await connect()
            context = payload.get('activity_context')
            if context is not None and client.namespace != context['service_namespace']:
                raise ValueError('Candidate runtime namespace differs from its authenticated SDK activity service')
            return await check_cycle_predecessors(plan, admission, ready, binding, client, remaining)

    previous = asyncio.run(check())
    active()
    return previous


def _activity_operation_result(operation, result):
    identity = operation.identity
    return {'operation_id': identity['operation_id'], 'mode': identity['mode'], 'ordinal': identity['ordinal'],
        'operation_stopped': result['operation_stopped'], 'supervisor_returncode': result['supervisor_returncode'],
        'result': {'ref': operation.result_ref} if operation.result_ref is not None else {'inline': result}}


async def _cycle_capacity(value, converter):
    from temporalio.api.common.v1 import Payloads
    from temporalio.exceptions import ApplicationError

    encoded = await converter.encode([value])
    if Payloads(payloads=encoded).ByteSize() > _CYCLE_LIMIT:
        logging.error('Complete cycle activity capacity failure; full unsent value: %s', value)
        raise ApplicationError('Complete cycle activity payload exceeds 32 KiB; no facts were truncated',
                               type='cycle_activity_capacity_exceeded', non_retryable=True)
