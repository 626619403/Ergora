"""Isolated cycle operation supervisor process and asynchronous runner."""

import asyncio
import hashlib
import json
import logging
import os
import sys
import time
import uuid
from contextlib import suppress
from pathlib import Path

from ergora.experiments.execution_context import (
    _cycle_cpu_contract,
    _cycle_cpu_frame,
    cycle_operation_remaining,
    resolve_cycle_snapshot,
    validate_cycle_operation,
)
from ergora.experiments.record_fields import (
    _CYCLE_LIMIT,
    _REQUEST_RETENTION_PROTOCOL,
    CYCLE_MEASUREMENT_MODES,
    CYCLE_OBSERVATION_MODES,
    CYCLE_WORK_MODES,
    PhaseFrames,
    _cycle_wire_bytes,
    _CycleCapacityError,
    _digest,
    _exact,
    _process,
    _read_cycle_bytes,
    _request_retention_envelope,
    read_trial_reference,
    sync_directories,
)
from ergora.experiments.trial_records import _complete_cycle_operation
from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record as _decode_record


def selection_supervisor_main() -> None:
    """Supervise one original H without loading the SDK or application owners."""
    import logging
    import signal

    limit = 32_768
    cancelled = False

    def cancel(signum, frame):
        nonlocal cancelled
        cancelled = True

    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGINT, cancel)
    raw = sys.stdin.buffer.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Complete cycle operation request exceeds 32 KiB')
    payload = _decode_record(raw)
    validate_cycle_operation(payload)
    identity = payload['identity']
    expected = identity['parent']
    if processes.identity(expected['pid']) != expected or os.getppid() != expected['pid']:
        raise ValueError('Cycle operation lost its original complete parent identity')
    if payload['snapshot'] is not None and identity['mode'] in (*CYCLE_WORK_MODES, 'reconcile-candidate'):
        resolve_cycle_snapshot(payload)
    output = Path(identity['control_home']) / 'operations/training-cycles' / identity['operation_id']
    for parent in (output, *output.parents):
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError('Cycle operation output requires original ordinary directories')
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (output / 'supervisor.stderr').open('xb') as stderr:
        os.dup2(stderr.fileno(), sys.stderr.fileno())
    with (output / 'request.json').open('xb') as request:
        request.write(raw)
        request.flush()
        os.fsync(request.fileno())
    sync_directories(output, Path(identity['control_home']) / 'operations/training-cycles')
    supervisor = {'schema_version': 1, 'kind': 'training-cycle-supervisor', 'identity': identity,
        'request_sha256': hashlib.sha256(raw).hexdigest(), 'supervisor': processes.identity(os.getpid())}
    contract = _cycle_cpu_contract(payload)
    if contract is not None:
        from ergora.experiments.materials import validate_cpu_context_observation

        parent_ref = _cycle_cpu_frame(payload, 'parent')
        assert parent_ref is not None
        validate_cpu_context_observation(read_trial_reference(parent_ref), contract=contract, role='parent',
            binding={'operation': identity}, expected_subject=expected, require_complete=False)
        supervisor['cpu_contexts'] = {'parent': parent_ref,
            'supervisor': _cycle_cpu_frame(payload, 'supervisor', capture=True)}
    from ergora.experiments.materials import publish_material
    publish_material(output / 'supervisor.json', json.dumps(supervisor, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8'), Path(identity['control_home']) / 'operations/training-cycles')

    def stopped():
        try:
            return (cancelled or processes._cancel_requested or cycle_operation_remaining(payload) <= 0
                    or processes.identity(expected['pid']) != expected)
        except (OSError, ValueError):
            return True

    def frame(event, field, value):
        encoded = json.dumps({**identity, 'event': event, field: value},
                             ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(encoded) > (65_536 if event == 'stopped' else limit):
            if event == 'stopped':
                raise ValueError('Complete cycle operation stopped frame exceeds its capacity')
            logging.error('Complete cycle operation response exceeds frame capacity: %s', value)
            failure = {'status': 'capacity_exceeded',
                       'reason': 'Complete original result exceeds the cycle frame capacity'}
            if '_stdout_ref' in value:
                failure['_stdout_ref'] = value['_stdout_ref']
            encoded = json.dumps({**identity, 'event': event, field: failure},
                ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        if len(encoded) > (65_536 if event == 'stopped' else limit):
            raise ValueError('Complete replacement cycle operation frame still exceeds its capacity')
        sys.stdout.buffer.write(encoded + b'\n')
        sys.stdout.buffer.flush()

    result = processes.run([sys.executable, '-P', '-c',
        'from ergora.interfaces.experiment_worker import run_activity;run_activity(False)'],
        Path.cwd(), output / 'helper', 60, raw.decode('utf-8'), dict(os.environ),
        supervised=True, stop_requested=stopped, record_lifecycle=True)
    frame('stopped', 'process', result)
    observed = {
        'status': 'unknown', 'reason': 'Original cycle helper did not complete within its allowance',
        'helper_status': result['status']}
    if result['status'] == 'succeeded':
        try:
            stdout = _read_cycle_bytes(output / 'helper/stdout.txt', limit)
        except _CycleCapacityError as error:
            logging.exception('Complete cycle helper stdout retained at %s', output / 'helper/stdout.txt')
            observed = {'status': 'capacity_exceeded', 'reason': str(error)}
        else:
            observed = _decode_record(stdout)
            if observed.get('facts', {}).get('measurement', {}).get('measurement_state') == 'trial_completed':
                _complete_cycle_operation(payload, raw, stdout, result, output, stopped)
            observed['_stdout_ref'] = {'file': 'helper/stdout.txt', 'bytes': len(stdout),
                                       'sha256': hashlib.sha256(stdout).hexdigest()}
    frame('result', 'result', observed)


class SelectionOperation:
    """Asynchronously supervise one isolated original-record operation."""

    def __init__(self, home: Path, project: str, cycle_id: str, authorization_sha256: str, mode: str,
                 *, snapshot: dict | None = None, ordinal: int | None = None,
                 reason: str | None = None, inspection_timeout: int = 10,
                 start_context: dict | None = None, window: dict | None = None,
                 activity_context: dict | None = None, graph_deadline: float | None = None):
        bootstrap = window
        if mode in CYCLE_OBSERVATION_MODES and window is None:
            if type(inspection_timeout) is not int or not 1 <= inspection_timeout <= 60:
                raise ValueError('Cold inspection timeout must be 1 to 60 seconds')
            boot, ticks = budget_clock.read_clock()
            seconds = min(10, inspection_timeout) if mode in ('inspect', 'inspect-controller-activity') else inspection_timeout
            bootstrap = {'boot_id': boot, 'started_ns': ticks,
                         'deadline_ns': ticks + seconds * 1_000_000_000}
        elif mode in ('prepare-controller', 'submit-controller', 'prepare-candidate', *CYCLE_MEASUREMENT_MODES) and window is None:
            assert snapshot is not None
            policy, clock = snapshot['budget']['policy'], snapshot['budget']['clock']
            boot, ticks = budget_clock.read_clock()
            seconds = min(policy['control_timeout_seconds'], budget_clock.remaining(
                clock, policy['wall_seconds'], policy['cleanup_seconds']))
            bootstrap = {'boot_id': boot, 'started_ns': ticks,
                'deadline_ns': min(ticks + int(seconds * 1_000_000_000), clock['boottime_ns']
                    + (policy['wall_seconds'] - policy['cleanup_seconds']) * 1_000_000_000)}
        if graph_deadline is not None:
            boot, ticks = budget_clock.read_clock()
            remaining = graph_deadline - time.monotonic()
            if remaining < 1:
                raise TimeoutError("Original graph operation deadline cannot admit another request")
            if bootstrap is None or bootstrap["boot_id"] != boot:
                raise ValueError("Original graph operation clock is unavailable")
            bootstrap = {**bootstrap, "deadline_ns": min(bootstrap["deadline_ns"], ticks + int(remaining * 1e9))}
        self.identity = {'protocol': 'ergora-training-cycle-operation', 'operation_id': uuid.uuid4().hex,
            'mode': mode, 'control_home': str(home), 'project': project, 'cycle_id': cycle_id,
            'input_sha256': snapshot['plan_ref']['sha256'] if snapshot is not None else None,
            'authorization_sha256': authorization_sha256, 'ordinal': ordinal, 'parent': processes.identity(os.getpid())}
        self.payload = {'identity': self.identity, 'snapshot': snapshot, 'bootstrap': bootstrap, 'reason': reason}
        if start_context is not None:
            self.payload['start_context'] = start_context
        if activity_context is not None:
            self.payload['activity_context'] = activity_context
        validate_cycle_operation(self.payload)
        self.encoded = _cycle_wire_bytes(self.payload)
        self.capacity_rejected = len(self.encoded) > _CYCLE_LIMIT
        if self.capacity_rejected and (snapshot is None or bootstrap is None):
            logging.error('Complete unsent cycle operation request: %s', self.payload)
            raise _CycleCapacityError('Complete cycle operation request exceeds 32 KiB; nothing was truncated')
        self.output = home / 'operations/training-cycles' / self.identity['operation_id']
        self.response = PhaseFrames(self.identity, self.output, _CYCLE_LIMIT)
        self.stopping, self.signalled, self.sent = False, False, False
        self.process, self.spawning, self.problem = None, None, None
        self.diagnostics = bytearray()
        self.result_ref = None
        self.request_retention = {'status': 'unknown', 'waited': False, 'returncode': None}
        self.retention_response = bytearray()
        self.request_sha256 = None

    def expired(self) -> bool:
        try:
            return cycle_operation_remaining(self.payload) <= 0
        except (OSError, ValueError):
            return True

    def request_stop(self) -> None:
        self.stopping = True

    async def _send(self) -> None:
        assert self.process is not None and self.process.stdin is not None
        stream = self.process.stdin
        try:
            if self.capacity_rejected:
                envelope = _request_retention_envelope(self.payload, len(self.encoded))
                control = json.dumps(envelope, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
                if len(control) > _CYCLE_LIMIT:
                    raise ValueError('Complete request retention envelope exceeds 32 KiB')
                stream.write(control + b'\n')
                await stream.drain()
                digest = hashlib.sha256()
                raw = memoryview(self.encoded)
                for offset in range(0, len(raw), 65_536):
                    if self.stopping or self.expired():
                        raise ValueError('Original request retention allowance ended during send')
                    chunk = raw[offset:offset + 65_536]
                    digest.update(chunk)
                    stream.write(chunk)
                    await stream.drain()
                    await asyncio.sleep(0)
                self.request_sha256 = digest.hexdigest()
            else:
                stream.write(self.encoded)
                await stream.drain()
            self.sent = True
        finally:
            stream.close()
            await stream.wait_closed()

    async def _read(self, stream, *, diagnostic=False) -> None:
        while raw := await stream.read(65_536):
            if diagnostic:
                self.diagnostics.extend(raw[:max(0, 65_536 - len(self.diagnostics))])
            elif self.capacity_rejected:
                # Keep draining after rejection without retaining unbounded output.
                self.retention_response.extend(raw[:max(0, _CYCLE_LIMIT + 2 - len(self.retention_response))])
            else:
                self.response.receive(raw)

    def observation(self, result: dict) -> dict:
        if self.capacity_rejected:
            result = {'status': 'capacity_exceeded',
                'reason': 'Complete cycle operation request exceeds 32 KiB; nothing was truncated',
                'request_retention': dict(self.request_retention)}
        return {**result, 'operation_id': self.identity['operation_id'], 'mode': self.identity['mode'],
            'ordinal': self.identity['ordinal'], 'output': str(self.output),
            'operation_stopped': bool(self.response.frames),
            'supervisor_returncode': self.process.returncode if self.process is not None and not self.capacity_rejected else None}

    async def _run(self) -> dict:
        if self.stopping or self.expired():
            return self.observation({'status': 'unknown', 'reason': 'Original cycle operation allowance is exhausted'})
        if not self.capacity_rejected:
            _cycle_cpu_frame(self.payload, 'parent', capture=True)
            if self.stopping or self.expired():
                return self.observation({'status': 'unknown', 'reason': 'Original allowance ended during CPU parent observation'})
        self.spawning = asyncio.create_task(asyncio.create_subprocess_exec(sys.executable, '-P', '-c',
            ('from ergora.experiments.retention import cycle_request_retention_main;cycle_request_retention_main()'
             if self.capacity_rejected else
             'from ergora.experiments.operation_owner import selection_supervisor_main;selection_supervisor_main()'),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=dict(os.environ), start_new_session=True))
        while self.process is None:
            try:
                self.process = await asyncio.shield(self.spawning)
            except asyncio.CancelledError:
                self.request_stop()
                if self.spawning.cancelled():
                    # The stdlib closes and waits for a cancelled creation.
                    # No request was sent, so S could not have started H.
                    return self.observation({'status': 'unknown',
                        'reason': 'Supervisor creation was cancelled before its request was sent'})
            except OSError as error:
                return self.observation({'status': 'unknown', 'reason': str(error)})
        tasks = [asyncio.create_task(self._send()), asyncio.create_task(self._read(self.process.stdout)),
                 asyncio.create_task(self._read(self.process.stderr, diagnostic=True)),
                 asyncio.create_task(self.process.wait())]
        while True:
            # Loop shutdown cancels inner tasks as well as their caller. Keep
            # draining the original pipes and waiting for the original S;
            # cancelling an observer is not proof that its H subtree stopped.
            if tasks[0].cancelled():
                self.request_stop()
                assert self.process.stdin is not None
                self.process.stdin.close()
            for index, stream in ((1, self.process.stdout), (2, self.process.stderr)):
                if tasks[index].cancelled():
                    self.request_stop()
                    tasks[index] = asyncio.create_task(self._read(stream, diagnostic=index == 2))
            if tasks[3].cancelled():
                self.request_stop()
                tasks[3] = asyncio.create_task(self.process.wait())
            for task in tasks:
                if task.done() and not task.cancelled() and task.exception() is not None and self.problem is None:
                    self.problem = str(task.exception())
            expired = self.expired()
            if ((self.stopping or self.problem is not None or self.response.problem is not None or expired)
                    and not self.signalled and self.process.returncode is None):
                with suppress(ProcessLookupError):
                    self.process.kill() if self.capacity_rejected else self.process.terminate()
                self.signalled = True
            # Only the matching first frame permits killing S after its sole H subtree is reaped.
            if self.response.frames and expired and self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.kill()
            if all(task.done() for task in tasks):
                break
            try:
                await asyncio.sleep(.05)
            except asyncio.CancelledError:
                self.request_stop()
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        if self.capacity_rejected:
            self.request_retention.update(waited=not isinstance(outcomes[3], BaseException),
                                          returncode=self.process.returncode)
            if (not self.stopping and self.process.returncode == 0 and self.sent
                    and not any(isinstance(item, BaseException) for item in outcomes) and not self.expired()):
                try:
                    raw = self.retention_response
                    if not raw.endswith(b'\n') or len(raw) - 1 > _CYCLE_LIMIT or raw.count(b'\n') != 1:
                        raise ValueError('Request retention requires exactly one bounded confirmation and EOF')
                    confirmation = _decode_record(bytes(raw[:-1]))
                    _exact(confirmation, ('protocol', 'identity', 'ref'), 'Request retention confirmation')
                    _process(confirmation['identity']['parent'])
                    ref = confirmation['ref']
                    _exact(ref, ('file', 'bytes', 'sha256'), 'Original request reference')
                    if (confirmation['protocol'] != _REQUEST_RETENTION_PROTOCOL or confirmation['identity'] != self.identity
                            or type(confirmation['identity']['ordinal']) is not type(self.identity['ordinal'])
                            or ref['file'] != 'request.json' or type(ref['bytes']) is not int
                            or ref['bytes'] != len(self.encoded) or ref['sha256'] != self.request_sha256):
                        raise ValueError('Request retention confirmation differs from the complete original request')
                    self.request_retention.update(status='durable_confirmed', ref=ref)
                except (ValueError, TypeError, KeyError) as error:
                    self.problem = str(error)
            return self.observation({})
        if (not self.stopping and self.process.returncode == 0 and self.sent and len(self.response.frames) == 2
                and not self.response.buffer and self.response.problem is None
                and not any(isinstance(item, BaseException) for item in outcomes) and not self.expired()):
            value = dict(self.response.frames[1]['result'])
            self.result_ref = value.pop('_stdout_ref', None)
            if self.result_ref is not None:
                _exact(self.result_ref, ('file', 'bytes', 'sha256'), 'Cycle stdout reference')
                if (self.result_ref['file'] != 'helper/stdout.txt' or type(self.result_ref['bytes']) is not int
                        or not 0 <= self.result_ref['bytes'] <= _CYCLE_LIMIT):
                    raise ValueError('Cycle stdout reference has invalid source or size')
                _digest(self.result_ref['sha256'])
            return self.observation(value)
        return self.observation({'status': 'unknown', 'response_rejected': self.response.problem is not None,
            'reason': self.problem or 'Original cycle operation has no complete in-budget result; inspect its operation logs'})

    async def run(self) -> dict:
        # The owned task retains the real spawn and handle even when its caller is cancelled.
        running = asyncio.create_task(self._run())
        if self.capacity_rejected:
            running.add_done_callback(lambda _: logging.error(
                'Cycle request capacity failure: operation_id=%s mode=%s ordinal=%s output=%s request_retention=%s',
                self.identity['operation_id'], self.identity['mode'], self.identity['ordinal'], self.output,
                self.request_retention))
        try:
            return await asyncio.shield(running)
        except asyncio.CancelledError:
            self.request_stop()
            finished = asyncio.gather(running, return_exceptions=True)
            while not finished.done():
                try:
                    await asyncio.shield(finished)
                except asyncio.CancelledError:
                    continue
            outcome = finished.result()[0]
            if isinstance(outcome, BaseException):
                self.problem = str(outcome)
            raise
