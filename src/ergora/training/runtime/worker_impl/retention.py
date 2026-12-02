"""Cycle request retention subprocess, candidate supervision, and live controller stop helpers."""

import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import ergora.training.execution_protocol as protocol
from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record
from ergora.training.cycles import _CycleCapacityError

from .common import (
    _CYCLE_LIMIT,
    _REQUEST_RETENTION_PROTOCOL,
    _activity_operation_result,
    _CycleOperation,
    resolve,
)

_ROOT_OBSERVERS: set[Any] = set()


def _request_retention_remaining(envelope: dict) -> float:
    window, budget = envelope['bootstrap'], envelope['budget']
    boot, ticks = budget_clock.read_clock()
    if boot != window['boot_id'] or ticks < window['started_ns']:
        raise ValueError('Request retention lost its original boot clock')
    return min((min(window['deadline_ns'], envelope['deadline_ns']) - ticks) / 1_000_000_000,
        budget_clock.remaining(budget['clock'], budget['policy']['wall_seconds'], budget['policy']['cleanup_seconds']))


def cycle_request_retention_main() -> None:
    """Save only one rejected original request; no H, business dispatch or descendants."""
    source = sys.stdin.buffer
    raw = source.readline(_CYCLE_LIMIT + 2)
    if not raw.endswith(b'\n') or len(raw) - 1 > _CYCLE_LIMIT:
        raise ValueError('Request retention requires one bounded control envelope')
    envelope = decode_record(raw[:-1])
    protocol._exact(envelope, ('protocol', 'identity', 'bytes', 'bootstrap', 'budget', 'deadline_ns'),
                    'Request retention envelope')
    identity, window, budget = envelope['identity'], envelope['bootstrap'], envelope['budget']
    protocol._exact(identity, ('protocol', 'operation_id', 'mode', 'control_home', 'project', 'cycle_id',
        'input_sha256', 'authorization_sha256', 'ordinal', 'parent'), 'Request retention identity')
    if (envelope['protocol'] != _REQUEST_RETENTION_PROTOCOL
            or identity['protocol'] != 'ergora-training-cycle-operation'
            or identity['mode'] not in (*protocol.CYCLE_WORK_MODES, 'reconcile-candidate', 'reconcile-controller')
            or not isinstance(identity['operation_id'], str) or re.fullmatch('[a-f0-9]{32}', identity['operation_id']) is None
            or (identity['mode'] in (*protocol.CYCLE_CANDIDATE_MODES, *protocol.CYCLE_MEASUREMENT_MODES)
                and (type(identity['ordinal']) is not int or not 0 <= identity['ordinal'] < 32))
            or (identity['mode'] in ('prepare-controller', 'submit-controller', 'reconcile-controller')
                and identity['ordinal'] is not None)
            or type(envelope['bytes']) is not int or envelope['bytes'] <= _CYCLE_LIMIT):
        raise ValueError('Request retention requires an oversized original operation request')
    for name, maximum in (('project', 63), ('cycle_id', 79)):
        if not isinstance(identity[name], str) or re.fullmatch(
                '[A-Za-z0-9][A-Za-z0-9_-]{0,' + str(maximum) + '}', identity[name]) is None:
            raise ValueError('Request retention requires portable original IDs')
    home = identity['control_home']
    if not isinstance(home, str) or not Path(home).is_absolute() or '..' in Path(home).parts:
        raise ValueError('Request retention requires its original absolute control directory')
    for name in ('input_sha256', 'authorization_sha256'):
        protocol._digest(identity[name])
    protocol._process(identity['parent'])
    protocol._exact(window, ('boot_id', 'started_ns', 'deadline_ns'), 'Original request retention window')
    protocol._exact(budget, ('clock', 'policy'), 'Original request retention budget')
    clock, policy = budget['clock'], budget['policy']
    protocol._exact(clock, budget_clock.FIELDS, 'Original request retention clock')
    protocol._exact(policy, ('wall_seconds', 'cleanup_seconds'), 'Original request retention policy')
    if (type(policy['wall_seconds']) is not int or type(policy['cleanup_seconds']) is not int
            or not 1 <= policy['cleanup_seconds'] < policy['wall_seconds']):
        raise ValueError('Invalid original request retention policy')
    budget_clock.validate(clock, policy['wall_seconds'])
    if (window['boot_id'] != identity['parent']['boot_id'] or window['boot_id'] != clock['boot_id']
            or type(window['started_ns']) is not int or window['started_ns'] < clock['boottime_ns']
            or type(window['deadline_ns']) is not int or window['deadline_ns'] <= window['started_ns']
            or type(envelope['deadline_ns']) is not int
            or envelope['deadline_ns'] > min(window['deadline_ns'], clock['boottime_ns']
                + (policy['wall_seconds'] - policy['cleanup_seconds']) * 1_000_000_000)):
        raise ValueError('Request retention cannot enlarge the original work allowance')
    cancelled = threading.Event()
    finished = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: cancelled.set())
    signal.signal(signal.SIGINT, lambda *_: cancelled.set())

    def active():
        expected = identity['parent']
        if (cancelled.is_set() or _request_retention_remaining(envelope) <= 0
                or os.getppid() != expected['pid'] or processes.identity(expected['pid']) != expected):
            raise ValueError('Original request retention supervision ended')

    def watch():
        while not finished.wait(.05):
            try:
                active()
            except (OSError, ValueError):
                os.kill(os.getpid(), signal.SIGKILL)

    active()
    watchdog = threading.Thread(target=watch, name='ergora-request-retention-watchdog', daemon=True)
    watchdog.start()
    home = Path(home)
    output = home / 'operations/training-cycles' / identity['operation_id']
    try:
        active()
        for parent in (output, *output.parents):
            try:
                details = parent.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISDIR(details.st_mode) or getattr(details, 'st_file_attributes', 0) & 0x400):
                raise ValueError('Request retention requires original ordinary directories')
        output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        active()
        output.mkdir(mode=0o700)
        active()
        path = output / 'request.json'
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            original = os.fstat(descriptor)
            if not stat.S_ISREG(original.st_mode):
                raise ValueError('Request retention requires an ordinary exclusive file')
            digest = hashlib.sha256()
            remaining = envelope['bytes']
            while remaining:
                active()
                chunk = source.read(min(65_536, remaining))
                active()
                if not chunk:
                    raise ValueError('Original request ended before its complete byte count')
                pending = memoryview(chunk)
                while pending:
                    active()
                    written = os.write(descriptor, pending)
                    if written <= 0:
                        raise OSError('Original request write made no progress')
                    pending = pending[written:]
                digest.update(chunk)
                remaining -= len(chunk)
            active()
            if source.read(1):
                raise ValueError('Original request contains data after its complete byte count')
            active()
            os.fsync(descriptor)
            active()
            protocol.sync_directories(output, home)
            active()
            with os.fdopen(protocol._fd(path), 'rb') as saved:
                details = os.fstat(saved.fileno())
                if ((details.st_dev, details.st_ino) != (original.st_dev, original.st_ino)
                        or details.st_size != envelope['bytes']):
                    raise ValueError('Original request file identity or byte count changed')
                reread = hashlib.sha256()
                count = 0
                while True:
                    active()
                    chunk = saved.read(65_536)
                    active()
                    if not chunk:
                        break
                    count += len(chunk)
                    reread.update(chunk)
                current = path.lstat()
                if ((current.st_dev, current.st_ino) != (original.st_dev, original.st_ino)
                        or count != envelope['bytes'] or reread.digest() != digest.digest()):
                    raise ValueError('Original request changed during synchronized raw verification')
            active()
            confirmation = json.dumps({'protocol': _REQUEST_RETENTION_PROTOCOL, 'identity': identity,
                'ref': {'file': 'request.json', 'bytes': count, 'sha256': digest.hexdigest()}},
                ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
            if len(confirmation) > _CYCLE_LIMIT:
                raise ValueError('Complete request retention confirmation exceeds 32 KiB')
            active()
            if sys.stdout.buffer.write(confirmation + b'\n') != len(confirmation) + 1:
                raise OSError('Request retention confirmation was only partially written')
            sys.stdout.buffer.flush()
            active()
        finally:
            os.close(descriptor)
    except (OSError, ValueError) as error:
        # Neither raw nor paths/errors are printed: only the original small identity.
        logging.error('Request retention unknown: operation_id=%s mode=%s', identity['operation_id'], identity['mode'])
        raise SystemExit(1) from error
    finally:
        finished.set()
        watchdog.join()


class _CycleCandidate:
    """Own one in-memory offer until the complete original owner is confirmed."""

    def __init__(self, home: Path, project: str, cycle_id: str, authorization_sha256: str,
                 *, snapshot: dict, controller: dict, activity_context: dict | None = None,
                 window: dict | None = None):
        self.preparation = resolve('_CycleOperation', _CycleOperation)(home, project, cycle_id, authorization_sha256, 'prepare-candidate',
            snapshot=snapshot, ordinal=controller['ordinal'], start_context={'controller': controller},
            activity_context=activity_context, window=window)
        self.operation = self.preparation
        self.operations, self.results = [self.preparation], []
        self.stopping, self.handed_off = False, False
        self.spawning, self.root, self.root_identity = None, None, None
        self.cleanup_problem = None

    def stopping_now(self) -> bool:
        return self.stopping or self.preparation.expired()

    def next_operation(self, mode: str, **facts):
        identity, payload = self.preparation.identity, self.preparation.payload
        self.operation = resolve('_CycleOperation', _CycleOperation)(Path(identity['control_home']), identity['project'], identity['cycle_id'],
            identity['authorization_sha256'], mode, snapshot=payload['snapshot'], ordinal=identity['ordinal'],
            window=payload['bootstrap'], start_context={**payload['start_context'],
                'origin_operation_id': identity['operation_id'], **facts},
            activity_context=payload.get('activity_context'))
        self.operations.append(self.operation)
        return self.operation

    async def transfer(self, raw: bytes) -> None:
        class InputClosed(asyncio.Protocol):
            def __init__(self):
                self.closed = asyncio.get_running_loop().create_future()

            def connection_lost(self, exc: Exception | None) -> None:
                if not self.closed.done():
                    if exc is None:
                        self.closed.set_result(None)
                    else:
                        self.closed.set_exception(exc)

        assert self.root is not None and self.root.stdin is not None
        transport, closing = await asyncio.get_running_loop().connect_write_pipe(InputClosed, self.root.stdin)
        try:
            # The complete request is bounded; close flushes its asynchronous
            # pipe buffer before notifying connection_lost.
            transport.write(raw)
            transport.close()
            await asyncio.shield(closing.closed)
        finally:
            if not closing.closed.done():
                transport.abort()

    async def observe_root(self) -> None:
        # Cancellation on normal loop shutdown only drops this observation.
        # poll() reaps an exited child and never terminates a live budget root.
        assert self.root is not None
        while self.root.poll() is None:
            await asyncio.sleep(.05)

    async def discard_root(self) -> None:
        if self.spawning is None:
            return
        # The concurrent Future survives asyncio.run's cancellation of every
        # Task. Retain its actual OS handle even if loop teardown interrupts us.
        while not self.spawning.done():
            try:
                await asyncio.sleep(.02)
            except asyncio.CancelledError:
                self.stopping = True
        try:
            self.root = self.spawning.result()
        except (OSError, ValueError, KeyError, TypeError):
            # A failed original-source gate in this retained Future occurs
            # before Popen. There is no child handle to notify or reap.
            return
        assert self.root is not None and self.root.stdin is not None
        if not self.root.stdin.closed:
            self.root.stdin.close()
        if self.root.poll() is None:
            try:
                expected = self.root_identity or processes.identity(self.root.pid)
                processes.notify_identity(expected, signal.SIGTERM)
            except (OSError, ValueError) as error:
                # EOF can win the poll/notify race. A failed notification of a
                # still-live root must retain the actual handle and exit wait.
                if self.root.poll() is None:
                    self.cleanup_problem = 'Original root notification is unconfirmed: ' + str(error)
        while self.root.poll() is None:
            try:
                await asyncio.sleep(.05)
            except asyncio.CancelledError:
                self.stopping = True
        self.root.wait()

    async def run_operation(self, operation):
        try:
            result = await operation.run()
        except (OSError, ValueError, TypeError, KeyError) as error:
            result = operation.observation({'status': 'capacity_exceeded' if isinstance(error, _CycleCapacityError)
                                           else 'unknown', 'reason': str(error)})
        self.results.append(result)
        return result

    async def _run(self) -> dict:
        prepared = await self.run_operation(self.preparation)
        if prepared['status'] != 'new_offer':
            return prepared
        result = {'status': 'unknown', 'preparation': prepared, 'intent_sha256': prepared['intent_sha256']}
        if self.stopping_now():
            return {**result, 'reason': 'Original start ended after prepare; its intent remains occupied'}
        try:
            launch = prepared['launch']
            if set(launch) != {'request', 'environment'} or set(launch['environment']) != {
                    'PYTHONPATH', 'AGENTFLOW_CONFIG_DIR', 'AGENTFLOW_STATE_DIR'}:
                raise ValueError('Controller root offer has unexpected launch fields')
            request = launch['request']
            protocol.validate_cycle_root_request(request)
            if (request['origin_operation_id'] != self.preparation.identity['operation_id']
                    or request['parent'] != self.preparation.identity['parent']
                    or request['window'] != self.preparation.payload['bootstrap']
                    or request['submission']['intent_sha256'] != prepared['intent_sha256']):
                raise ValueError('Controller root offer differs from its complete prepare response')
            encoded = json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
            if len(encoded) > _CYCLE_LIMIT:
                raise _CycleCapacityError('Complete controller root request exceeds 32 KiB; intent remains occupied')
            entry = 'from ergora.training.runtime.submission import cycle_root_main;cycle_root_main()'
            # Only OS creation runs in the thread. Its public concurrent Future
            # cannot be cancelled by the loop's global Task shutdown.
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ergora-budget-spawn')
            def spawn_root():
                contract = protocol._cycle_cpu_contract(self.preparation.payload)
                if contract is not None:
                    binding = {'intent_sha256': request['submission']['intent_sha256'],
                        'authorization_sha256': self.preparation.identity['authorization_sha256']}
                    protocol.publish_cpu_process_context(contract, 'parent', binding,
                        self.preparation.output / 'cpu-budget-parent.json',
                        Path(self.preparation.identity['control_home']) / 'operations/training-cycles')
                if self.stopping_now():
                    raise OSError('Original start ended before the budget spawn thread could create its child')
                return subprocess.Popen([sys.executable, '-P', '-c', entry],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env={**os.environ, **launch['environment']}, start_new_session=True)
            try:
                self.spawning = executor.submit(spawn_root)
            finally:
                executor.shutdown(wait=False)
            while not self.spawning.done():
                if self.stopping_now():
                    return {**result, 'reason': 'Original start ended while OS process creation was pending'}
                await asyncio.sleep(.02)
            self.root = self.spawning.result()
            self.root_identity = processes.identity(self.root.pid)
            if self.stopping_now():
                return {**result, 'reason': 'Original start ended before root input was sent'}
            sending = asyncio.create_task(self.transfer(encoded))
            try:
                while not sending.done():
                    if self.stopping_now():
                        return {**result, 'reason': 'Original start ended during root input transfer'}
                    await asyncio.sleep(.02)
                sending.result()
            finally:
                if not sending.done():
                    sending.cancel()
                await asyncio.gather(sending, return_exceptions=True)
            while not self.stopping_now() and self.root.poll() is None:
                confirmed = await self.run_operation(self.next_operation('confirm-candidate',
                    intent_sha256=prepared['intent_sha256'], root_process=self.root_identity))
                result['confirmation'] = confirmed
                if confirmed['status'] == 'owner_confirmed' and not self.stopping_now():
                    owner = protocol.owner_record(confirmed['owner'])
                    if (confirmed['intent_sha256'] != prepared['intent_sha256']
                            or owner['intent_sha256'] != prepared['intent_sha256']
                            or {key: owner[key] for key in ('pid', 'start_ticks', 'boot_id')} != self.root_identity):
                        raise ValueError('Root confirmation differs from its complete original offer or process')
                    self.handed_off = True
                    observer = asyncio.create_task(self.observe_root())
                    _ROOT_OBSERVERS.add(observer)
                    observer.add_done_callback(_ROOT_OBSERVERS.discard)
                    dispatched = await self.run_operation(self.next_operation('dispatch-candidate',
                        intent_sha256=prepared['intent_sha256'], owner=owner))
                    return {**dispatched, 'preparation': prepared, 'confirmation': confirmed}
                await asyncio.sleep(.05)
            return {**result, 'reason': 'Original root was not completely confirmed in its one start window'}
        except (OSError, ValueError, TimeoutError) as error:
            return {**result, 'status': 'capacity_exceeded' if isinstance(error, _CycleCapacityError) else 'unknown',
                    'reason': str(error)}
        finally:
            if not self.handed_off:
                await self.discard_root()

    async def run(self) -> dict:
        running = asyncio.create_task(self._run())
        try:
            result = await asyncio.shield(running)
            if self.cleanup_problem is not None:
                return {**result, 'status': 'unknown', 'cleanup_problem': self.cleanup_problem}
            return result
        except asyncio.CancelledError:
            self.stopping = True
            self.operation.request_stop()
            # Retain pending Popen and the exact root until its real handle and
            # pre-handoff cleanup are complete, even under repeated cancellation.
            finished = asyncio.gather(running, return_exceptions=True)
            while not finished.done():
                try:
                    await asyncio.shield(finished)
                except asyncio.CancelledError:
                    continue
            outcome = finished.result()[0]
            if isinstance(outcome, BaseException):
                self.cleanup_problem = str(outcome)
            raise


async def start_cycle_candidate(home: Path, project: str, cycle_id: str, authorization_sha256: str,
                                *, snapshot: dict, controller: dict) -> dict:
    """Start only this call's sole new offer; existing intents are observations."""
    return await resolve('_CycleCandidate', _CycleCandidate)(home, project, cycle_id, authorization_sha256,
                                 snapshot=snapshot, controller=controller).run()


async def stop_live_controller(home: Path, project_id: str, cycle_id: str, authorization_sha256: str,
                               *, reason: str, inspection_timeout: int = 10,
                               activity_context: dict | None = None, inspection: dict | None = None,
                               operation_records: list | None = None, window: dict | None = None) -> dict:
    """Observe every independent branch, retaining each real task through cleanup."""
    if inspection is None:
        inspection = await resolve('_CycleOperation', _CycleOperation)(home, project_id, cycle_id, authorization_sha256, 'inspect',
                                          inspection_timeout=inspection_timeout).run()
    if inspection['status'] != 'inspected':
        return {'status': 'unknown', 'inspection': inspection, 'operations': [], 'runtime_status': 'not_queried'}
    snapshot = inspection['snapshot']
    clock, policy = snapshot['budget']['clock'], snapshot['budget']['policy']
    if window is None:
        if activity_context is not None:
            raise ValueError('SDK stop requires its original activity deadline')
        boot, ticks = budget_clock.read_clock()
        window = {'boot_id': boot, 'started_ns': ticks,
                  'deadline_ns': clock['boottime_ns'] + policy['wall_seconds'] * 1_000_000_000}
    window = {**window, 'deadline_ns': min(window['deadline_ns'],
        clock['boottime_ns'] + policy['wall_seconds'] * 1_000_000_000)}
    branches: list[tuple[str, int | None]] = [('stop-writer', None), ('drain', None)]
    branches.extend((mode, ordinal) for ordinal in range(snapshot['candidate_count'])
                    for mode in ('notify-owner', 'observe-execution'))
    operations, tasks = [], []
    results: list[dict[str, Any] | None] = [None] * len(branches)

    async def run_branch(index, operation):
        try:
            value = await operation.run()
        except (OSError, ValueError, TypeError, KeyError) as error:
            value = operation.observation({'status': 'capacity_exceeded' if isinstance(error, _CycleCapacityError)
                                           else 'unknown', 'reason': str(error)})
        results[index] = value
        if operation_records is not None:
            operation_records.append(_activity_operation_result(operation, value))

    try:
        for index, (mode, ordinal) in enumerate(branches):
            try:
                operation = resolve('_CycleOperation', _CycleOperation)(home, project_id, cycle_id, authorization_sha256, mode,
                    snapshot=snapshot, reason=reason if mode == 'stop-writer' else None,
                    ordinal=ordinal, activity_context=activity_context, window=window)
            except (OSError, ValueError, TypeError, KeyError) as error:
                value = {'operation_id': uuid.uuid4().hex, 'mode': mode, 'ordinal': ordinal,
                    'operation_stopped': False, 'supervisor_returncode': None,
                    'status': 'capacity_exceeded' if isinstance(error, _CycleCapacityError) else 'unknown',
                    'reason': str(error)}
                results[index] = value
                if operation_records is not None:
                    operation_records.append({key: value[key] for key in ('operation_id', 'mode', 'ordinal',
                        'operation_stopped', 'supervisor_returncode')} | {'result': {'inline': value}})
                continue
            operations.append(operation)
            tasks.append(asyncio.create_task(run_branch(index, operation)))
        await asyncio.gather(*tasks)
    finally:
        for operation in operations:
            operation.request_stop()
        finishing = asyncio.gather(*tasks, return_exceptions=True)
        while not finishing.done():
            try:
                await asyncio.shield(finishing)
            except asyncio.CancelledError:
                continue
    result = {'status': 'stop_observations', 'cycle_id': cycle_id, 'project': project_id,
        'input_sha256': snapshot['plan_ref']['sha256'], 'authorization_sha256': authorization_sha256,
        'inspection': inspection, 'operations': results, 'runtime_status': 'not_queried'}
    for branch in results:
        if (branch is not None and branch.get('mode') == 'drain' and branch.get('operation_stopped') is True
                and branch.get('supervisor_returncode') == 0 and branch.get('search') is not None):
            result['search'] = branch['search']
    return result
