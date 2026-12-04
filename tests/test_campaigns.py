import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from ergora.campaigns import application
from ergora.configuration import projects, registrations
from ergora.interfaces.cli import main
from ergora.storage.state import State

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux CI for the Unix local operator entry')


def plan_file(path, expiry, **fields):
    value = {'schema_version': 1, 'goal': 'Keep the fixed baseline', 'acceptance': 'Read the original plan',
             'evidence_format': 'original Temporal History', 'baseline_commit': 'f' * 40,
             'limits': {'expires_at': expiry}, **fields}
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def campaign_args(state, operation, campaign, *extra):
    return ['--home', str(state.root), 'run', 'campaign', operation, 'demo', campaign, *map(str, extra)]


def create_args(state, campaign, path, revision, sha):
    return campaign_args(state, 'create', campaign, path, '--revision', revision, '--plan-sha256', sha, '--confirm')


def files(root):
    return {str(item.relative_to(root)): item.read_bytes() for item in root.rglob('*') if item.is_file()}


def test_static_campaign_failures_leave_no_start_intent(registration, tmp_path, monkeypatch, capsys):
    state, definition = registration
    registrations.register(state, definition, 0)
    path = tmp_path / 'plan.json'
    sha = plan_file(path, int(time.time()) + 180)
    # Static failures are useful even on a source test interpreter without the optional SDK.
    monkeypatch.setattr(application, '_temporal', lambda: None)
    for args, error in (
        (create_args(state, 'test', path, 1, 'a' * 64), 'does not match --plan-sha256'),
        (create_args(state, 'test', path, 2, sha), 'Project revision changed'),
        (create_args(state, 'test', path, 1, sha)[:-1], 'requires --confirm'),
        (create_args(state, 'test', path, 1, sha), 'explicitly bound Temporal scheduler'),
    ):
        assert main(args) == 2
        assert error in capsys.readouterr().err
    projects.bind(state, 'demo', 'scheduler', {'tool': 'temporal', 'address': 'localhost:1',
                                             'namespace': 'default', 'task_queue': 'research'}, 1)
    assert main(create_args(state, 'expired', path, 2, plan_file(path, 1))) == 2
    assert 'expiry has passed' in capsys.readouterr().err
    assert main(create_args(state, 'closed', path, 2, plan_file(path, 1, owner_id='fake'))) == 2
    assert 'complete record-only fields' in capsys.readouterr().err
    assert not (state.root / 'campaigns').exists()
    before = files(state.root)
    assert main(campaign_args(state, 'status', 'test')) == 0
    assert json.loads(capsys.readouterr().out)['status'] == 'not_recorded'
    assert files(state.root) == before


def test_campaign_preview_checks_local_inputs_without_recording_or_loading_temporal(
        registration, tmp_path, monkeypatch, capsys):
    from ergora.campaigns.records import FIXED_TASK_LOCATOR

    state, definition = registration
    registrations.register(state, definition, 0)
    path = tmp_path / 'plan.json'
    expiry = int(time.time()) + 180
    sha = plan_file(path, expiry)

    def unexpected(*_):
        pytest.fail('Preview must not prepare a Start or load Temporal')

    monkeypatch.setattr(application, '_temporal', unexpected)
    monkeypatch.setattr(application, '_opening', unexpected)

    def preview(revision, digest):
        return main(campaign_args(state, 'preview', 'planned', path, '--revision', revision, '--plan-sha256', digest))

    before = files(tmp_path)
    assert preview(1, sha) == 2
    assert 'explicitly bound Temporal scheduler' in capsys.readouterr().err
    assert files(tmp_path) == before
    scheduler = {'tool': 'temporal', 'address': 'localhost:1', 'namespace': 'default', 'task_queue': 'research'}
    projects.bind(state, 'demo', 'scheduler', scheduler, 1)
    before = files(tmp_path)
    assert preview(2, sha) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'local_checks_passed' and result['next_action'] == 'confirm_create'
    assert result['plan_sha256'] == sha and result['project_revision'] == 2 and result['expires_at'] == expiry
    assert result['plan'] == json.loads(path.read_bytes()) and result['scheduler'] == scheduler
    assert result['registration']['sha256'] == state.project('demo')['registration']['sha256']
    assert result['remote_status'] == 'not_requested' and result['run_id'] is None
    assert result['execution_authorized'] is False
    assert {'opening_sha256', 'attempt_sha256', 'task_queue', 'recipient_binding', 'training_wait'}.isdisjoint(result)
    assert files(tmp_path) == before

    for revision, digest, error in ((3, sha, 'Project revision changed'), (2, 'a' * 64, 'does not match --plan-sha256')):
        assert preview(revision, digest) == 2
        assert error in capsys.readouterr().err
    assert preview(2, plan_file(path, 1)) == 2
    assert 'expiry has passed' in capsys.readouterr().err

    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=2, candidate_sha='a' * 40, operation_id='check', pending=True,
                  job_id='check-' + 'a' * 40 + '-' + 'a' * 24)
    task = {'task_id': 'wait', 'depends_on': [], 'source': source,
            'readback': {'due_at': expiry - 10, 'deadline_at': expiry},
            'recipient': {'session_id': 'missing', 'parent_run_id': 'missing', 'intent_id': 'next',
                          'prompt': 'Read the result', 'timeout_seconds': 20}}
    assert preview(2, plan_file(path, expiry, tasks=[task])) == 2
    assert 'Unknown session' in capsys.readouterr().err
    assert not (state.root / 'campaigns').exists()
    assert files(tmp_path) == {**before, path.name: path.read_bytes()}


def test_campaign_start_sends_one_native_request_without_retry():
    pytest.importorskip('temporalio')
    from temporalio.api.workflowservice.v1 import StartWorkflowExecutionResponse
    from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
    from temporalio.converter import DataConverter

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import attempt_document, identity

    opening = {'workflow_id': 'ergora-campaign:demo:original', 'task_queue': 'saved-campaign-queue',
               'scheduler': {'namespace': 'saved-namespace'}, 'plan': {'goal': 'Exact original'}}
    attempt = attempt_document(opening, 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8')
    run_id = '76b46055-eca1-42e6-9649-0f9adc562720'
    converter = DataConverter.default
    calls = []

    async def start_workflow_execution(request, **options):
        calls.append((request, options))
        return StartWorkflowExecutionResponse(started=True, run_id=run_id, first_execution_run_id=run_id)

    client = SimpleNamespace(namespace='saved-namespace', identity='fixture', data_converter=converter,
                             workflow_service=SimpleNamespace(start_workflow_execution=start_workflow_execution))

    async def exercise():
        assert await runtime.start(client, opening, attempt) == run_id
        (request, options), = calls
        assert options == {'retry': False, 'timeout': runtime.RPC_TIMEOUT}
        assert request.namespace == client.namespace and request.identity == client.identity
        assert request.request_id == attempt['attempt_id'] and request.workflow_id == opening['workflow_id']
        assert request.task_queue.name == opening['task_queue'] and request.workflow_type.name == runtime.WORKFLOW_TYPE
        assert request.workflow_id_conflict_policy == WorkflowIDConflictPolicy.FAIL
        assert request.workflow_id_reuse_policy == WorkflowIDReusePolicy.REJECT_DUPLICATE
        assert not request.HasField('retry_policy') and not request.request_eager_execution
        assert await converter.decode(request.input.payloads) == [opening]
        assert {key: (await converter.decode([payload]))[0] for key, payload in request.memo.fields.items()} == {
            runtime.OPENING_MEMO: identity(opening), runtime.ATTEMPT_MEMO: identity(attempt),
        }

    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_campaign_cli_uses_one_original_start_and_worker_after_scheduler_drift(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from google.protobuf.duration_pb2 import Duration
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.workflowservice.v1 import RegisterNamespaceRequest
    from temporalio.client import Client
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer

    from ergora.campaigns import workflow as runtime

    state, definition = registration
    registrations.register(state, definition, 0)
    path = tmp_path / 'plan.json'
    db = tmp_path / 'campaign-temporal.sqlite'
    start = runtime.start

    async def cli(args, code=0):
        result = await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'ergora', *args],
                                         capture_output=True, text=True, timeout=30)
        assert result.returncode == code, result.stderr or result.stdout
        return json.loads(result.stdout) if result.stdout else result.stderr

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(db),
        ) as env:
            address = env.client.service_client.config.target_host
            await env.client.workflow_service.register_namespace(RegisterNamespaceRequest(
                namespace='drift', workflow_execution_retention_period=Duration(seconds=86400)))
            binding = {'tool': 'temporal', 'address': address, 'namespace': env.client.namespace,
                       'task_queue': 'first-research-queue'}
            projects.bind(state, 'demo', 'scheduler', binding, 1)
            expiry = int(time.time()) + 24
            sha = plan_file(path, expiry)
            created = await cli(create_args(state, 'original', path, 2, sha))
            assert created['status'] == 'created'
            assert created['scheduler'] == binding and created['task_queue'] != binding['task_queue']
            assert created['mode'] == 'record_only' and created['execution_authorized'] is False
            handle = env.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id'])

            async def worker():
                return await asyncio.create_subprocess_exec(sys.executable, '-m', 'ergora',
                    *campaign_args(state, 'worker', 'original'), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)

            first = await worker()
            try:
                async with asyncio.timeout(12):
                    while not any(event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
                                  for event in (await handle.fetch_history()).events):
                        assert first.returncode is None
                        await asyncio.sleep(.1)
                first.terminate()
                out, err = await asyncio.wait_for(first.communicate(), 8)
                assert first.returncode == 0, err.decode()
                assert json.loads(out)['worker_status'] == 'interrupted'
            finally:
                if first.returncode is None:
                    first.kill()
                    await first.wait()

            # Lose the actual Start acknowledgement and contemporaneous readback, then change both
            # namespace and queue. A peer can only read back the occupied attempt.
            entered, release = asyncio.Event(), asyncio.Event()
            dispatches = []

            async def lose_start(client, opening, attempt):
                dispatches.append(await start(client, opening, attempt))
                entered.set()
                await release.wait()
                raise RPCError('Controlled loss of the Start reply', RPCStatusCode.UNAVAILABLE, b'')

            async def lookup_unavailable(*args):
                raise ConnectionError

            with monkeypatch.context() as patch:
                patch.setattr(runtime, 'start', lose_start)
                patch.setattr(runtime, 'original', lookup_unavailable)
                control = asyncio.create_task(application.create(state, 'demo', 'ambiguous', path, 2, sha, confirm=True))
                try:
                    await asyncio.wait_for(entered.wait(), 8)
                    concurrent = await application.create(state, 'demo', 'ambiguous', path, 2, sha, confirm=True)
                    assert concurrent['status'] == 'unknown' and concurrent['remote_status'] == 'unavailable'
                    changed_address = '127.0.0.1:' + address.rsplit(':', 1)[1]
                    if changed_address == address:
                        changed_address = 'localhost:' + address.rsplit(':', 1)[1]
                    projects.bind(state, 'demo', 'scheduler', {**binding, 'address': changed_address,
                                                               'namespace': 'drift',
                                                               'task_queue': 'changed-research-queue'}, 2)
                finally:
                    release.set()
                    unknown = await control
            assert unknown['status'] == 'unknown' and unknown['remote_status'] == 'unavailable'
            assert len(dispatches) == 1
            offline = await cli(campaign_args(state, 'status', 'ambiguous'))
            assert offline['status'] == 'unknown' and offline['scheduler'] == binding
            snapshot = files(state.root)
            shown = await cli(campaign_args(state, 'preview', 'ambiguous', path, '--revision', 2,
                                            '--plan-sha256', sha))
            assert shown['next_action'] == 'read_original_status'
            for key in ('status', 'opening_sha256', 'attempt_sha256', 'plan_sha256', 'scheduler', 'run_id'):
                assert shown[key] == offline[key]
            refused = await cli(campaign_args(state, 'preview', 'ambiguous', path, '--revision', 3,
                                              '--plan-sha256', sha), code=2)
            assert 'already binds a different original plan or project revision' in refused
            assert files(state.root) == snapshot
            observed = await cli(campaign_args(state, 'status', 'ambiguous', '--online'))
            assert observed['run_id'] == dispatches[0] and not observed['result_saved']
            assert files(state.root) == snapshot
            replay = await cli(create_args(state, 'ambiguous', path, 2, sha))
            assert replay['status'] == 'observed' and replay['run_id'] == dispatches[0] and replay['result_saved']
            ambiguous_history = await env.client.get_workflow_handle(replay['workflow_id'],
                                                                      run_id=replay['run_id']).fetch_history()
            assert sum(e.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED
                       for e in ambiguous_history.events) == 1
            altered = tmp_path / 'altered.json'
            other = plan_file(altered, expiry, goal='Changed goal')
            assert 'different original plan' in await cli(create_args(state, 'ambiguous', altered, 2, other), code=2)
            copied = tmp_path / 'copied'
            shutil.copytree(state.root, copied)
            assert 'original project, control home or operator' in await cli(
                campaign_args(State(copied, read_only=True), 'worker', 'original'), code=2)
            drift = await Client.connect(address, namespace='drift')
            assert [item.id async for item in drift.list_workflows()] == []

            second = await worker()
            try:
                out, err = await asyncio.wait_for(second.communicate(), 35)
                assert second.returncode == 0, err.decode()
                closed = json.loads(out)
                assert closed['worker_status'] == 'closed' and closed['run_id'] == created['run_id']
                assert closed['workflow_state']['phase'] == 'expired'
                assert closed['workflow_state']['expires_at'] == expiry
                assert first.pid != second.pid
            finally:
                if second.returncode is None:
                    second.kill()
                    await second.wait()
            history = await handle.fetch_history()
            types = [event.event_type for event in history.events]
            for observed in (EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED, EventType.EVENT_TYPE_TIMER_STARTED,
                             EventType.EVENT_TYPE_TIMER_FIRED, EventType.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED):
                assert types.count(observed) == 1
            assert EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED not in types
            assert EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CONTINUED_AS_NEW not in types
            await Replayer(workflows=[runtime.Campaign], namespace=env.client.namespace).replay_workflow(history)
            before_stop = files(state.root)
            expired = await cli(campaign_args(state, 'stop', 'original', '--confirm'), code=1)
            assert expired['workflow_state']['phase'] == 'expired' and expired['stop']['status'] == 'not_recorded'
            assert files(state.root) == before_stop

            # A post-attempt not-found stays held even when there was no successful send.
            opened_from = int(time.time()) + 90
            sha_next = plan_file(path, opened_from)

            async def unsent(*args):
                raise TimeoutError

            with monkeypatch.context() as patch:
                patch.setattr(runtime, 'start', unsent)
                refused = await application.create(state, 'demo', 'held', path, 3, sha_next, confirm=True)
            assert refused['status'] == 'unknown' and refused['remote_status'] == 'original_not_found'
            held = await cli(create_args(state, 'held', path, 3, sha_next), code=1)
            assert held['remote_status'] == 'original_not_found'
            assert [item.id async for item in drift.list_workflows()] == []

            # An independently pre-existing ID must never be adopted by the product worker.
            foreign = await drift.start_workflow(runtime.Campaign.run, {'fake': True},
                id='ergora-campaign:demo:foreign', task_queue='foreign-queue', execution_timeout=timedelta(seconds=30))
            assert 'dispatch memo differs' in await cli(create_args(state, 'foreign', path, 3, sha_next), code=2)
            await foreign.terminate('Test fixture cleanup')
            late = await cli(campaign_args(state, 'worker', 'ambiguous'))
            assert late['run_id'] == replay['run_id'] and late['worker_status'] == 'closed'
            assert late['workflow_state']['phase'] == 'expired' and late['workflow_state']['expires_at'] == expiry
        ps = await asyncio.to_thread(subprocess.run, ['ps', '-eo', 'args'], capture_output=True, text=True, check=True)
        assert str(db) not in ps.stdout
        snapshot = files(state.root)
        offline = await cli(campaign_args(state, 'status', 'original'))
        unavailable = await cli(campaign_args(state, 'status', 'original', '--online'), code=1)
        assert unavailable['remote_status'] == 'unavailable'
        assert unavailable['run_id'] == offline['run_id'] == created['run_id']
        assert files(state.root) == snapshot

    asyncio.run(exercise())


@pytest.mark.parametrize('valid_ack', (True, False), ids=('matching-receipt', 'mismatched-receipt'))
def test_campaign_stop_sends_one_pinned_native_update_without_retry(valid_ack):
    pytest.importorskip('temporalio')
    from temporalio.api.update.v1 import Outcome, UpdateRef
    from temporalio.api.workflowservice.v1 import UpdateWorkflowExecutionResponse
    from temporalio.converter import DataConverter

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import stop_intent, update_attempt, update_receipt

    opening = {'workflow_id': 'ergora-campaign:demo:plan'}
    intent = stop_intent(opening, 'c' * 64, '76b46055-eca1-42e6-9649-0f9adc562720')
    attempt = update_attempt(intent, 'ergora-campaign-stop:ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8')
    command = {'intent': intent, 'attempt': attempt}
    receipt = update_receipt(intent, attempt, 'accepted')
    converter = DataConverter.default
    calls = []

    async def update_workflow_execution(request, **options):
        calls.append((request, options))
        response = UpdateWorkflowExecutionResponse(stage=runtime.UPDATE_COMPLETED, outcome=Outcome(),
            update_ref=UpdateRef(workflow_execution=request.workflow_execution, update_id=attempt['update_id']))
        observed = receipt if valid_ack else {**receipt, 'attempt_sha256': '0' * 64}
        response.outcome.success.payloads.extend(await converter.encode([observed]))
        return response

    client = SimpleNamespace(namespace='saved-namespace', identity='fixture', data_converter=converter,
        workflow_service=SimpleNamespace(update_workflow_execution=update_workflow_execution))

    async def exercise():
        assert await runtime.send_stop(client, command) == (receipt if valid_ack else None)
        (request, options), = calls
        assert options == {'retry': False, 'timeout': runtime.RPC_TIMEOUT}
        assert request.namespace == client.namespace and request.request.meta.identity == client.identity
        assert request.workflow_execution.workflow_id == intent['workflow_id']
        assert request.workflow_execution.run_id == request.first_execution_run_id == intent['run_id']
        assert request.request.meta.update_id == attempt['update_id'] and request.request.input.name == runtime.STOP_UPDATE
        assert request.wait_policy.lifecycle_stage == runtime.UPDATE_COMPLETED
        assert await converter.decode(request.request.input.args.payloads) == [command]

    asyncio.run(exercise())


@pytest.mark.parametrize('held_rpc', ['connect', 'lost_connect', 'start', 'readback'])
def test_campaign_create_readback_does_not_block_the_original_local_stop(registration, tmp_path, monkeypatch, held_rpc):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent, WorkflowExecutionStartedEventAttributes
    from temporalio.api.workflowservice.v1 import StartWorkflowExecutionResponse
    from temporalio.converter import DataConverter

    from ergora.campaigns import records
    from ergora.campaigns import workflow as runtime

    state, definition = registration
    registrations.register(state, definition, 0)
    scheduler = {'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'original', 'task_queue': 'original'}
    revision = projects.bind(state, 'demo', 'scheduler', scheduler, 1)['revision']
    saved = records.CampaignFiles(state.root, 'demo', 'repeat-create')
    original_run_id = '51432d2b-a061-4e30-bd39-20c4e13f2905'
    now = int(time.time())
    source = {'operation_id': 'original', 'request_file_sha256': 'b' * 64, 'job_sha256': 'c' * 64,
              'candidate_sha': 'd' * 40, 'project_revision': revision, 'job_id': 'check-' + 'd' * 40 + '-' + 'e' * 24,
              'authorization_sha256': 'f' * 64, 'verification_sha256': '1' * 64, 'pending': True}
    task = {'task_id': 'fixed', 'depends_on': [], 'source': source,
            'readback': {'due_at': now + 60, 'deadline_at': now + 100},
            'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'intent',
                          'prompt': 'Read the original fixed check.', 'timeout_seconds': 5}}
    path = tmp_path / 'plan.json'
    digest = plan_file(path, now + 120, tasks=[task])
    binding = {'context_digest': '2' * 64, 'role': 'performance-analyst',
               'native_id': 'f5793490-32e4-4b6a-a8ef-37a273cd9443', 'payload_sha256': '3' * 64,
               'source_executable': '/original', 'payload_executable': '/payload', 'device': 1, 'inode': 2, 'size': 3}
    monkeypatch.setattr(application, '_freeze_recipients', lambda *_: {'recipient_binding': binding})

    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()
        stop_operator = asyncio.current_task()
        starts = []
        describes = 0
        converter = DataConverter.default

        async def start_rpc(request, **options):
            opening, attempt, result = saved.load()
            assert result is None and attempt['attempt_id'] == request.request_id
            assert opening['plan']['limits']['expires_at'] == now + 120
            assert options == {'retry': False, 'timeout': runtime.RPC_TIMEOUT}
            starts.append(request)
            if held_rpc == 'start':
                entered.set()
                await release.wait()
            return StartWorkflowExecutionResponse(started=True, run_id=original_run_id, first_execution_run_id=original_run_id)

        async def memo():
            return {key: (await converter.decode([value], [str]))[0] for key, value in starts[0].memo.fields.items()}

        async def describe(*, rpc_timeout):
            nonlocal describes
            assert rpc_timeout == runtime.RPC_TIMEOUT
            describes += 1
            if held_rpc == 'readback' and describes == 1:
                entered.set()
                await release.wait()
            return SimpleNamespace(
                id=starts[0].workflow_id, run_id=original_run_id, status=runtime.WorkflowExecutionStatus.RUNNING, memo=memo,
                raw_description=SimpleNamespace(workflow_execution_info=SimpleNamespace(first_run_id=original_run_id)),
            )

        async def history(*, page_size, rpc_timeout):
            assert page_size == 1 and rpc_timeout == runtime.RPC_TIMEOUT
            request = starts[0]
            yield HistoryEvent(
                event_id=1, event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED,
                workflow_execution_started_event_attributes=WorkflowExecutionStartedEventAttributes(
                    workflow_type=request.workflow_type, task_queue=request.task_queue, input=request.input,
                    memo=request.memo, first_execution_run_id=original_run_id, original_execution_run_id=original_run_id, attempt=1,
                ),
            )

        def handle(workflow_id, *, run_id):
            assert workflow_id == starts[0].workflow_id and run_id in (None, original_run_id)
            return SimpleNamespace(describe=describe, fetch_history_events=history)

        async def connect(opening):
            assert opening['scheduler'] == scheduler
            if held_rpc in ('connect', 'lost_connect') and asyncio.current_task() is first_call:
                entered.set()
                await release.wait()
                if held_rpc == 'lost_connect':
                    raise ConnectionError('Stale preflight reply')
            if entered.is_set() and asyncio.current_task() is stop_operator:
                raise ConnectionError('Controlled unavailable STOP scheduler')
            return SimpleNamespace(namespace='original', identity='controlled', data_converter=converter,
                workflow_service=SimpleNamespace(start_workflow_execution=start_rpc), get_workflow_handle=handle)

        def create():
            return application.create(state, 'demo', saved.campaign, path, revision, digest, confirm=True)

        monkeypatch.setattr(runtime, 'connect', connect)
        first_call = asyncio.create_task(create())
        try:
            async with asyncio.timeout(5):
                await entered.wait()
                opening, attempt, result = saved.load()
                assert (attempt is None) == (held_rpc in ('connect', 'lost_connect')) and result is None
                peer = await asyncio.create_task(create())
                assert peer['status'] == ('created' if held_rpc in ('connect', 'lost_connect') else 'observed')
                assert peer['run_id'] == original_run_id
                opening, attempt, _ = saved.load()
                result = records.result_document(opening, attempt, original_run_id)
                assert saved.load()[2] == result
                original_bytes = {item.name: item.read_bytes() for item in saved.directory.glob('start-*.json')}
                expected_stop = records.stop_intent(opening, records.identity(attempt), original_run_id)
                stopped = await application.stop(state, 'demo', saved.campaign, confirm=True)
                assert stopped['remote_status'] == 'unavailable'
                assert stopped['stop']['status'] == 'prepared' and stopped['stop']['local_fence_saved']
                assert saved.load_stop(opening, attempt, result) == (expected_stop, None, None)
                assert not first_call.done()
        finally:
            release.set()
            async with asyncio.timeout(5):
                first = await first_call
        assert first['status'] == ('observed' if held_rpc in ('connect', 'lost_connect') else 'created')
        assert peer['attempt_sha256'] == first['attempt_sha256']
        observed = await create()
        assert observed['result_saved'] and observed['remote_status'] == 'not_requested'
        assert len(starts) == 1 and describes == (1 if held_rpc in ('connect', 'lost_connect') else 2)
        assert {item.name: item.read_bytes() for item in saved.directory.glob('start-*.json')} == original_bytes
        assert saved.load_stop(opening, attempt, result) == (expected_stop, None, None)

    asyncio.run(exercise())


@pytest.mark.parametrize('held_rpc', ('lookup', 'readiness', 'send'))
def test_campaign_manual_check_does_not_block_the_original_local_stop(
        registration, tmp_path, monkeypatch, held_rpc):
    from uuid import UUID

    from ergora.campaigns import records
    from ergora.campaigns.application_impl import checks

    pytest.importorskip('temporalio')
    from ergora.campaigns import workflow as runtime

    state, definition = registration
    registrations.register(state, definition, 0)
    project = projects.bind(state, 'demo', 'scheduler',
        {'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'default', 'task_queue': 'original'}, 1)
    revision = project['revision']
    campaign = 'fixed-check-stop'
    files = records.CampaignFiles(state.root, 'demo', campaign)
    files.ensure_directory()
    now = int(time.time())
    expires_at = now + 120
    locator = {'operation_id': 'original', 'request_file_sha256': 'b' * 64, 'job_sha256': 'c' * 64,
               'candidate_sha': 'd' * 40, 'project_revision': revision, 'job_id': 'check-' + 'd' * 40 + '-' + 'e' * 24,
               'authorization_sha256': 'f' * 64, 'verification_sha256': '1' * 64, 'pending': True}
    task = {'task_id': 'fixed', 'depends_on': [], 'source': locator, 'wake_on_observe': True,
            'readback': {'due_at': now + 60, 'deadline_at': now + 100},
            'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'intent',
                          'prompt': 'Read the original fixed check.', 'timeout_seconds': 5}}
    binding = {'context_digest': '2' * 64, 'role': 'performance-analyst',
               'native_id': 'f5793490-32e4-4b6a-a8ef-37a273cd9443', 'payload_sha256': '3' * 64,
               'source_executable': '/original', 'payload_executable': '/payload', 'device': 1, 'inode': 2, 'size': 3}
    path = tmp_path / 'plan.json'
    digest = plan_file(path, expires_at, tasks=[task])
    plan = records.read_plan(path, digest)
    selection = records.project_selection(state, project, revision, plan=plan)
    opening = application._opening(files, revision, plan, digest, selection, {'recipient_binding': binding})
    start = records.attempt_document(opening, 'cb38dad2-1800-4de9-b959-613dc9499897')
    run_id = '51432d2b-a061-4e30-bd39-20c4e13f2905'
    result = records.result_document(opening, start, run_id)
    for label, record in (('intent', opening), ('attempt', start), ('result', result)):
        files.write('start-' + label, record)
    expected_stop = records.stop_intent(opening, records.identity(start), run_id)
    check_uuid = UUID('6901a130-5d2b-4114-9819-7ee4d0805034')
    check_id = records.FIXED_TASK_UPDATE_PREFIX + str(check_uuid)
    monkeypatch.setattr(checks, 'uuid4', lambda: check_uuid)

    async def exercise():
        rpc_entered = asyncio.Event()
        release_rpc = asyncio.Event()
        stop_operator = asyncio.current_task()
        lookups = 0
        readiness_reads = 0
        sends = []
        history_reads = []
        client = object()
        handle = SimpleNamespace(run_id=run_id)
        description = SimpleNamespace(run_id=run_id, status=runtime.WorkflowExecutionStatus.RUNNING)

        async def connect(saved_opening):
            assert saved_opening == opening
            if asyncio.current_task() is stop_operator:
                raise ConnectionError('Controlled unavailable STOP scheduler')
            return client

        async def current(actual_client, _, saved_opening, saved_start, first_run_id):
            nonlocal lookups
            assert (actual_client, saved_opening, saved_start, first_run_id) == (client, opening, start, run_id)
            lookups += 1
            if held_rpc == 'lookup' and lookups == 2:
                rpc_entered.set()
                await release_rpc.wait()
            return handle, description, None

        async def runtime_status(*args, **kwargs):
            nonlocal readiness_reads
            if held_rpc == 'readiness' and asyncio.current_task() is observer:
                readiness_reads += 1
                if readiness_reads == 2:
                    rpc_entered.set()
                    await release_rpc.wait()
                    return {'tasks': {'fixed': {'status': 'observed', 'eligible': False}}}
            return {'tasks': {'fixed': {'status': 'ready', 'eligible': True}}}

        async def original_check(selected, project_id, source, cutoff, stopped):
            assert (selected.root, project_id, source, cutoff) == (state.root, 'demo', locator, expires_at)
            assert not stopped()
            return {**locator, 'project': 'demo', 'status': 'succeeded', 'cleanup_confirmed': True,
                    'stop_requested': False, 'receipt_sha256': '4' * 64, 'fixed_results_sha256': '5' * 64}

        async def send_check(actual_client, command, *, expires_at):
            assert actual_client is client and expires_at == plan['limits']['expires_at']
            assert command['attempt']['update_id'] == check_id
            sends.append(command)
            if held_rpc == 'send':
                rpc_entered.set()
                await release_rpc.wait()
            raise runtime.RPCError('Controlled lost check acknowledgement', runtime.RPCStatusCode.UNAVAILABLE, b'')

        async def read_check(actual_client, selected_handle, command):
            assert actual_client is client and selected_handle is handle
            assert command == sends[0]
            history_reads.append(command['attempt']['update_id'])
            return records.check_receipt(command)

        monkeypatch.setattr(runtime, 'connect', connect)
        monkeypatch.setattr(runtime, 'current', current)
        monkeypatch.setattr(runtime, 'runtime_status', runtime_status)
        monkeypatch.setattr(runtime, 'send_check', send_check)
        monkeypatch.setattr(runtime, 'read_check', read_check)
        monkeypatch.setattr(application, '_read_original_check', original_check)

        def observe():
            return application.observe_check(state, 'demo', campaign, 'fixed', confirm=True)

        observer = asyncio.create_task(observe())
        try:
            async with asyncio.timeout(3):
                await rpc_entered.wait()
                assert not observer.done()
                before = files.load_check(opening, start, run_id, task)
                if held_rpc == 'send':
                    assert before == sends[0]
                    duplicate = await asyncio.create_task(observe())
                    assert duplicate['update_id'] == check_id
                    assert sends == [before]
                else:
                    assert before is None and sends == []
                assert files.load_stop(opening, start, result) == (None, None, None)
                if held_rpc == 'readiness':
                    winner = await asyncio.create_task(observe())
                    assert winner['update_id'] == check_id
                    before = files.load_check(opening, start, run_id, task)
                    assert sends == [before]
                stopped = await application.stop(state, 'demo', campaign, confirm=True)
                assert stopped['remote_status'] == 'unavailable'
                assert stopped['stop']['status'] == 'prepared' and stopped['stop']['local_fence_saved']
                assert files.load_stop(opening, start, result) == (expected_stop, None, None)
                assert files.load_check(opening, start, run_id, task) == before
                assert not observer.done()
        finally:
            release_rpc.set()
            async with asyncio.timeout(3):
                observed, = await asyncio.gather(observer, return_exceptions=True)

        assert files.load() == (opening, start, result)
        if held_rpc == 'lookup':
            assert isinstance(observed, ValueError) and 'no longer admits original task observations' in str(observed)
            assert files.load_check(opening, start, run_id, task) is None
            assert sends == history_reads == []
        else:
            assert observed['status'] == 'observed' and observed['update_id'] == check_id
            assert await asyncio.create_task(observe()) == observed
            assert sends == [before] and history_reads == [check_id, check_id, check_id]

    asyncio.run(exercise())


def _seed_rollover_campaign(registration, tmp_path, campaign='rollover-race', *, rollover=True):
    from ergora.campaigns import records

    state, definition = registration
    registrations.register(state, definition, 0)
    project = projects.bind(
        state,
        'demo',
        'scheduler',
        {'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'default', 'task_queue': 'original'},
        1,
    )
    revision = project['revision']
    files = records.CampaignFiles(state.root, 'demo', campaign)
    files.ensure_directory()
    expires_at = int(time.time()) + 120
    locator = {
        'operation_id': 'original',
        'request_file_sha256': 'b' * 64,
        'job_sha256': 'c' * 64,
        'candidate_sha': 'd' * 40,
        'project_revision': revision,
        'job_id': 'check-' + 'd' * 40 + '-' + 'e' * 24,
        'authorization_sha256': 'f' * 64,
        'verification_sha256': '1' * 64,
        'pending': True,
    }
    task = {'task_id': 'wait', 'depends_on': [], 'source': locator}
    path = tmp_path / f'{campaign}-plan.json'
    digest = plan_file(path, expires_at, tasks=[task], **({'rollover': True} if rollover else {}))
    plan = records.read_plan(path, digest)
    selection = records.project_selection(state, project, revision, plan=plan)
    opening = application._opening(files, revision, plan, digest, selection)
    start = records.attempt_document(opening, 'cb38dad2-1800-4de9-b959-613dc9499897')
    first_run = '51432d2b-a061-4e30-bd39-20c4e13f2905'
    result = records.result_document(opening, start, first_run)
    for label, record in (('intent', opening), ('attempt', start), ('result', result)):
        files.write('start-' + label, record)
    waiting_status = {
        **locator,
        'project': 'demo',
        'status': 'queued',
        'stop_requested': False,
        'cleanup_confirmed': None,
        'receipt_sha256': None,
        'fixed_results_sha256': None,
    }
    wait_evidence, wait_job = records.original_check_evidence(opening, task, waiting_status)
    wait_intent = records.check_intent(opening, records.identity(start), first_run, 'wait', wait_evidence, job=wait_job)
    waiting_command = {
        'intent': wait_intent,
        'attempt': records.update_attempt(wait_intent, records.FIXED_TASK_UPDATE_PREFIX + '22222222-2222-4222-8222-222222222222'),
    }
    files.write(records.check_record_name('wait', waiting=True), waiting_command)
    waiting_receipt = records.check_receipt(waiting_command)
    return state, files, opening, start, result, task, waiting_command, waiting_receipt


def _stub_temporal_runtime(opening, first_run, *, connect, current, read_check, runtime_status,
                           rollover_supported, send_rollover, stop_supported=None, send_stop=None,
                           read_stop=None, send_check=None):
    codes = SimpleNamespace(
        UNAVAILABLE=SimpleNamespace(name='UNAVAILABLE'),
        DEADLINE_EXCEEDED=SimpleNamespace(name='DEADLINE_EXCEEDED'),
        NOT_FOUND=SimpleNamespace(name='NOT_FOUND'),
    )
    statuses = SimpleNamespace(
        RUNNING=SimpleNamespace(name='RUNNING'),
        CONTINUED_AS_NEW=SimpleNamespace(name='CONTINUED_AS_NEW'),
    )

    class StubRPCError(Exception):
        def __init__(self, message, status):
            super().__init__(message)
            self.status = status

    async def default_stop_supported(handle, saved_opening):
        assert saved_opening == opening
        return True

    async def default_send_stop(client, command, **scope):
        raise StubRPCError('Controlled lost stop acknowledgement', codes.UNAVAILABLE)

    async def default_read_stop(client, handle, command):
        return None

    async def default_send_check(client, command, *, expires_at, **scope):
        raise AssertionError('Unexpected send_check call')

    return SimpleNamespace(
        RPC_SECONDS=2,
        RPCError=StubRPCError,
        RPCStatusCode=codes,
        WorkflowExecutionStatus=statuses,
        connect=connect,
        current=current,
        read_check=read_check,
        runtime_status=runtime_status,
        rollover_supported=rollover_supported,
        send_rollover=send_rollover,
        stop_supported=stop_supported or default_stop_supported,
        send_stop=send_stop or default_send_stop,
        read_stop=read_stop or default_read_stop,
        send_check=send_check or default_send_check,
    )


@pytest.mark.parametrize('held_reply', ['ack', 'lost', 'stale_view'])
def test_stop_history_can_commit_while_the_only_update_is_in_flight(registration, tmp_path, monkeypatch, held_reply):
    from functools import partial
    from unittest.mock import AsyncMock

    from ergora.campaigns import records
    from ergora.storage.state import file_lock

    state, files, opening, start, result, *_ = _seed_rollover_campaign(registration, tmp_path, rollover=False)
    run_id = result['run_id']
    entered, release = asyncio.Event(), asyncio.Event()
    commands = []

    async def current(*args):
        return (SimpleNamespace(run_id=run_id), SimpleNamespace(run_id=run_id, status=runtime.WorkflowExecutionStatus.RUNNING),
                None)

    async def send_stop(client, command):
        commands.append(command)
        if held_reply == 'stale_view':
            return None
        entered.set()
        await release.wait()
        if held_reply == 'lost':
            raise ConnectionError('Lost STOP acknowledgment')
        return await read_stop(client, None, command)

    async def read_stop(client, handle, command):
        assert commands == [command]
        if held_reply == 'stale_view' and not entered.is_set():
            return None
        return records.update_receipt(command['intent'], command['attempt'], 'accepted')

    async def status(*args, **kwargs):
        if held_reply == 'stale_view' and not entered.is_set():
            entered.set()
            await release.wait()
        return {'tasks': {'wait': {'eligible': True}}}

    runtime = _stub_temporal_runtime(opening, run_id, connect=AsyncMock(return_value=object()), current=current, read_check=None,
        runtime_status=status, rollover_supported=None, send_rollover=None, send_stop=send_stop, read_stop=read_stop)
    monkeypatch.setattr(application, '_temporal', lambda: runtime)

    async def exercise():
        stop = partial(application.stop, state, 'demo', files.campaign, confirm=True)

        sender = asyncio.create_task(stop())
        try:
            async with asyncio.timeout(3):
                await entered.wait()
                with file_lock(files.lock, blocking=False):
                    assert files.load_stop(opening, start, result)[2] is None
                peer = await stop()
                receipt = peer['stop']['receipt']
                assert receipt['decision'] == 'accepted' and peer['stop']['result_saved']
                original = (files.directory / 'stop-result.json').read_bytes()
                assert not sender.done()
        finally:
            release.set()
            sent = await sender
        assert sent['stop']['receipt'] == receipt and len(commands) == 1
        assert not sent['tasks']['wait']['eligible']
        assert (files.directory / 'stop-result.json').read_bytes() == original

    asyncio.run(exercise())


@pytest.mark.parametrize('race', ['managed_shutdown', 'failed_lookup_after_peer_receipt'])
def test_stop_reservation_checks_concurrent_worker_control_and_receipts(registration, tmp_path, monkeypatch, race):
    from unittest.mock import AsyncMock

    from ergora.campaigns import records, worker_service

    state, files, opening, start, result, *_ = _seed_rollover_campaign(registration, tmp_path)
    run_id = result['run_id']
    running = SimpleNamespace(name='RUNNING')
    entered, release = asyncio.Event(), asyncio.Event()
    sent = []

    async def connect(_opening):
        if race == 'failed_lookup_after_peer_receipt' and asyncio.current_task() is first:
            entered.set()
            await release.wait()
            raise ConnectionError('First lookup failed after the peer saved its receipt')
        return object()

    async def supported(*args):
        if race == 'managed_shutdown' and asyncio.current_task() is first:
            entered.set()
            await release.wait()
        return True

    async def send(client, command):
        sent.append(command)
        return records.update_receipt(command['intent'], command['attempt'], 'accepted')

    runtime = SimpleNamespace(RPC_SECONDS=5, connect=connect, RPCError=RuntimeError,
        WorkflowExecutionStatus=SimpleNamespace(RUNNING=running), stop_supported=supported,
        current=AsyncMock(return_value=(SimpleNamespace(run_id=run_id), SimpleNamespace(run_id=run_id, status=running), None)),
        send_stop=send, read_stop=AsyncMock(return_value=None), runtime_status=AsyncMock(return_value={}))
    monkeypatch.setattr(application, '_temporal', lambda: runtime)
    first = None

    async def exercise():
        nonlocal first
        def stop():
            return application.stop(state, 'demo', files.campaign, confirm=True)

        first = asyncio.create_task(stop())
        try:
            async with asyncio.timeout(3):
                await entered.wait()
                if race == 'managed_shutdown':
                    folder = files.directory / 'svc'
                    folder.mkdir()
                    monkeypatch.setattr(worker_service.services, 'control_campaign_worker',
                                        lambda *args, **kwargs: {'outcome': 'confirmed'})
                    drained = await asyncio.to_thread(worker_service._control, files, folder, {}, opening, start,
                                                      result, 'stop', 2, lambda: runtime)
                    assert drained['outcome'] == 'confirmed'
                else:
                    peer = await stop()
                    assert peer['stop']['result_saved']
        finally:
            release.set()
            observed = await first
        if race == 'managed_shutdown':
            assert observed['stop']['retryable'] and not sent
            assert files.load_stop(opening, start, result) == (None, None, None)
            observed = await stop()
        assert len(sent) == 1 and observed['stop']['receipt']['decision'] == 'accepted'

    asyncio.run(exercise())


@pytest.mark.parametrize(
    'held_rpc',
    ('lookup', 'read_check', 'readiness', 'readiness_rejected', 'supported', 'supported_false'),
)
def test_campaign_rollover_releases_lock_during_probe_rpcs_for_concurrent_stop(
        registration, tmp_path, monkeypatch, held_rpc):
    from ergora.campaigns import records

    state, files, opening, start, result, task, waiting_command, waiting_receipt = _seed_rollover_campaign(
        registration, tmp_path, campaign=f'rollover-stop-{held_rpc.replace("_", "-")}',
    )
    first_run = result['run_id']
    expected_stop = records.stop_intent(opening, records.identity(start), first_run)

    async def exercise():
        rpc_entered = asyncio.Event()
        release_rpc = asyncio.Event()
        rollover_sends = []
        stop_sends = []
        client = SimpleNamespace(
            get_workflow_handle=lambda wf_id, *, run_id: SimpleNamespace(id=wf_id, run_id=run_id),
        )
        handle = SimpleNamespace(id=opening['workflow_id'], run_id=first_run)

        async def connect(saved_opening):
            assert saved_opening == opening
            return client

        async def current(actual_client, _, saved_opening, saved_start, run_id):
            assert (actual_client, saved_opening, saved_start, run_id) == (client, opening, start, first_run)
            if held_rpc == 'lookup' and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
            return handle, SimpleNamespace(run_id=first_run, status=runtime.WorkflowExecutionStatus.RUNNING), None

        async def read_check(actual_client, selected_handle, command):
            assert actual_client is client and selected_handle is handle and command == waiting_command
            if held_rpc == 'read_check' and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
            return waiting_receipt

        async def runtime_status(selected_handle, description, saved_opening, *args, **kwargs):
            eligible = True
            if held_rpc in ('readiness', 'readiness_rejected') and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
                if held_rpc == 'readiness_rejected':
                    eligible = False
            return {
                'workflow_state_status': 'observed',
                'tasks': {
                    'wait': {
                        **task,
                        'status': 'waiting_job',
                        'eligible': eligible,
                        'receipt': None,
                        'waiting_receipt': waiting_receipt,
                    },
                },
            }

        async def rollover_supported(selected_handle, saved_opening):
            assert selected_handle is handle and saved_opening == opening
            if held_rpc in ('supported', 'supported_false') and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
                return held_rpc != 'supported_false'
            return True

        async def send_rollover(actual_client, command, *, expires_at):
            rollover_sends.append(command)
            raise AssertionError('Fenced rollover must never submit its Update')

        async def send_stop(actual_client, command, **scope):
            stop_sends.append(command)
            raise runtime.RPCError('Controlled lost stop acknowledgement', runtime.RPCStatusCode.UNAVAILABLE)

        runtime = _stub_temporal_runtime(
            opening, first_run,
            connect=connect, current=current, read_check=read_check, runtime_status=runtime_status,
            rollover_supported=rollover_supported, send_rollover=send_rollover, send_stop=send_stop,
        )
        monkeypatch.setattr(application, '_temporal', lambda: runtime)

        roller = asyncio.create_task(application.rollover(state, 'demo', files.campaign, confirm=True))
        try:
            async with asyncio.timeout(3):
                await rpc_entered.wait()
                assert not roller.done()
                assert files.load_rollover(opening, start, first_run) is None
                stopped = await application.stop(state, 'demo', files.campaign, confirm=True)
                assert stopped['stop']['status'] == 'unknown'
                saved_stop_intent, saved_stop_attempt, saved_stop_result = files.load_stop(opening, start, result)
                assert saved_stop_intent == expected_stop
                assert saved_stop_attempt is not None and saved_stop_result is None
                assert len(stop_sends) == 1
                assert not roller.done()
        finally:
            release_rpc.set()
            async with asyncio.timeout(3):
                outcome, = await asyncio.gather(roller, return_exceptions=True)

        assert isinstance(outcome, ValueError) and 'fenced by its original STOP' in str(outcome)
        assert files.load_rollover(opening, start, first_run) is None
        assert not (files.directory / 'rollover-command.json').exists()
        assert rollover_sends == []

    asyncio.run(exercise())


@pytest.mark.parametrize('outcome', ('unresolved', 'verified_successor'))
def test_campaign_rollover_releases_lock_during_send_for_concurrent_stop(
        registration, tmp_path, monkeypatch, outcome):
    from ergora.campaigns import records

    state, files, opening, start, result, task, waiting_command, waiting_receipt = _seed_rollover_campaign(
        registration, tmp_path, campaign=f'rollover-send-{outcome.replace("_", "-")}',
    )
    first_run = result['run_id']
    successor_run = '77777777-7777-4777-8777-777777777777'

    async def exercise():
        send_entered = asyncio.Event()
        release_send = asyncio.Event()
        rollover_sends = []
        stop_sends = []
        stop_receipts = {}
        client = SimpleNamespace(
            get_workflow_handle=lambda wf_id, *, run_id: SimpleNamespace(id=wf_id, run_id=run_id),
        )
        first_handle = SimpleNamespace(id=opening['workflow_id'], run_id=first_run)
        successor_handle = SimpleNamespace(id=opening['workflow_id'], run_id=successor_run)

        async def connect(saved_opening):
            assert saved_opening == opening
            return client

        async def current(actual_client, _, saved_opening, saved_start, run_id):
            assert (actual_client, saved_opening, saved_start, run_id) == (client, opening, start, first_run)
            saved_rollover = files.load_rollover(opening, start, first_run)
            if outcome == 'verified_successor' and saved_rollover is not None:
                checkpoint = records.rollover_checkpoint(
                    opening, records.identity(start), first_run, waiting_receipt, saved_rollover,
                )
                return (
                    successor_handle,
                    SimpleNamespace(run_id=successor_run, status=runtime.WorkflowExecutionStatus.RUNNING),
                    checkpoint,
                )
            return first_handle, SimpleNamespace(run_id=first_run, status=runtime.WorkflowExecutionStatus.RUNNING), None

        async def read_check(actual_client, selected_handle, command):
            assert command == waiting_command
            return waiting_receipt

        async def runtime_status(selected_handle, description, saved_opening, *args, **kwargs):
            return {
                'workflow_state_status': 'observed',
                'tasks': {
                    'wait': {
                        **task,
                        'status': 'waiting_job',
                        'eligible': True,
                        'receipt': None,
                        'waiting_receipt': waiting_receipt,
                    },
                },
            }

        async def rollover_supported(selected_handle, saved_opening):
            return True

        async def send_rollover(actual_client, command, *, expires_at):
            rollover_sends.append(command)
            send_entered.set()
            await release_send.wait()
            raise runtime.RPCError('Controlled lost rollover acknowledgement', runtime.RPCStatusCode.UNAVAILABLE)

        async def send_stop(actual_client, command, **scope):
            stop_sends.append((command, scope))
            receipt = records.update_receipt(command['intent'], command['attempt'], 'accepted')
            stop_receipts[command['attempt']['update_id']] = receipt
            return receipt

        async def read_stop(actual_client, selected_handle, command):
            return stop_receipts.get(command['attempt']['update_id'])

        runtime = _stub_temporal_runtime(
            opening, first_run,
            connect=connect, current=current, read_check=read_check, runtime_status=runtime_status,
            rollover_supported=rollover_supported, send_rollover=send_rollover,
            send_stop=send_stop, read_stop=read_stop,
        )
        monkeypatch.setattr(application, '_temporal', lambda: runtime)

        roller = asyncio.create_task(application.rollover(state, 'demo', files.campaign, confirm=True))
        try:
            async with asyncio.timeout(3):
                await send_entered.wait()
                assert not roller.done()
                saved_rollover = files.load_rollover(opening, start, first_run)
                assert saved_rollover is not None and rollover_sends == [saved_rollover]

                duplicate = await application.rollover(state, 'demo', files.campaign, confirm=True)
                assert duplicate['rollover']['update_id'] == saved_rollover['attempt']['update_id']
                assert rollover_sends == [saved_rollover]

                if outcome == 'unresolved':
                    with pytest.raises(ValueError, match='Campaign original rollover attempt is unresolved'):
                        await application.stop(state, 'demo', files.campaign, confirm=True)
                    assert files.load_stop(opening, start, result) == (None, None, None)
                    assert stop_sends == []
                else:
                    stopped = await application.stop(state, 'demo', files.campaign, confirm=True)
                    assert stopped['current_run_id'] == successor_run
                    assert stopped['stop']['receipt']['decision'] == 'accepted'
                    assert stopped['stop']['receipt']['run_id'] == successor_run
                    assert len(stop_sends) == 1 and stop_sends[0][1] == {'first_run_id': first_run}
                assert not roller.done()
        finally:
            release_send.set()
            async with asyncio.timeout(3):
                observed = await roller

        assert rollover_sends == [saved_rollover]
        assert observed['rollover']['update_id'] == saved_rollover['attempt']['update_id']
        expected_rollover_status = 'verified' if outcome == 'verified_successor' else 'unresolved'
        assert observed['rollover']['status'] == expected_rollover_status

    asyncio.run(exercise())


@pytest.mark.parametrize('readiness_outcome', ('stale_ready', 'value_error', 'unavailable', 'successor_observed'))
def test_campaign_check_fails_closed_when_rollover_commits_during_readiness_query(
        registration, tmp_path, monkeypatch, readiness_outcome):
    from ergora.campaigns import records

    state, files, opening, start, result, task, waiting_command, waiting_receipt = _seed_rollover_campaign(
        registration, tmp_path, campaign=f'check-rollover-{readiness_outcome.replace("_", "-")}',
    )
    first_run = result['run_id']
    successor_run = '88888888-8888-4888-8888-888888888888'
    locator = task['source']

    async def exercise():
        readiness_entered = asyncio.Event()
        release_readiness = asyncio.Event()
        observer_reads = 0
        check_sends = []
        rollover_sends = []
        rollover_committed = False
        client = SimpleNamespace(
            get_workflow_handle=lambda wf_id, *, run_id: SimpleNamespace(id=wf_id, run_id=run_id),
        )
        first_handle = SimpleNamespace(id=opening['workflow_id'], run_id=first_run)
        successor_handle = SimpleNamespace(id=opening['workflow_id'], run_id=successor_run)

        async def connect(saved_opening):
            assert saved_opening == opening
            return client

        async def current(actual_client, _, saved_opening, saved_start, run_id):
            assert (actual_client, saved_opening, saved_start, run_id) == (client, opening, start, first_run)
            saved_rollover = files.load_rollover(opening, start, first_run)
            if readiness_outcome == 'successor_observed' and rollover_committed and saved_rollover is not None:
                checkpoint = records.rollover_checkpoint(
                    opening, records.identity(start), first_run, waiting_receipt, saved_rollover,
                )
                return (
                    successor_handle,
                    SimpleNamespace(run_id=successor_run, status=runtime.WorkflowExecutionStatus.RUNNING),
                    checkpoint,
                )
            return first_handle, SimpleNamespace(run_id=first_run, status=runtime.WorkflowExecutionStatus.RUNNING), None

        async def read_check(actual_client, selected_handle, command):
            if command == waiting_command:
                return waiting_receipt
            return records.check_receipt(command)

        async def runtime_status(selected_handle, description, saved_opening, *args, **kwargs):
            nonlocal observer_reads
            if asyncio.current_task() is observer:
                observer_reads += 1
                if observer_reads == 2:
                    readiness_entered.set()
                    await release_readiness.wait()
                    if readiness_outcome == 'value_error':
                        return {
                            'workflow_state_status': 'observed',
                            'tasks': {
                                'wait': {
                                    **task,
                                    'status': 'waiting_job',
                                    'eligible': False,
                                    'receipt': None,
                                    'waiting_receipt': waiting_receipt,
                                },
                            },
                        }
                    if readiness_outcome == 'unavailable':
                        return {'workflow_state_status': 'unavailable'}
            return {
                'workflow_state_status': 'observed',
                'tasks': {
                    'wait': {
                        **task,
                        'status': 'waiting_job',
                        'eligible': True,
                        'receipt': None,
                        'waiting_receipt': waiting_receipt,
                    },
                },
            }

        async def rollover_supported(selected_handle, saved_opening):
            return True

        async def send_rollover(actual_client, command, *, expires_at):
            nonlocal rollover_committed
            rollover_sends.append(command)
            rollover_committed = True
            return records.update_receipt(command['intent'], command['attempt'], 'committed')

        async def send_check(actual_client, command, *, expires_at, **scope):
            check_sends.append((command, scope))
            return records.check_receipt(command)

        async def original_check(selected, project_id, source, cutoff, stopped):
            assert (selected.root, project_id, source) == (state.root, 'demo', locator)
            return {
                **locator,
                'project': 'demo',
                'status': 'succeeded',
                'cleanup_confirmed': True,
                'stop_requested': False,
                'receipt_sha256': '4' * 64,
                'fixed_results_sha256': '5' * 64,
            }

        runtime = _stub_temporal_runtime(
            opening, first_run,
            connect=connect, current=current, read_check=read_check, runtime_status=runtime_status,
            rollover_supported=rollover_supported, send_rollover=send_rollover, send_check=send_check,
        )
        monkeypatch.setattr(application, '_temporal', lambda: runtime)
        monkeypatch.setattr(application, '_read_original_check', original_check)

        observer = asyncio.create_task(application.observe_check(state, 'demo', files.campaign, 'wait', confirm=True))
        successor_terminal = None
        try:
            async with asyncio.timeout(3):
                await readiness_entered.wait()
                assert not observer.done()
                rolled = await application.rollover(state, 'demo', files.campaign, confirm=True)
                saved_rollover = files.load_rollover(opening, start, first_run)
                assert saved_rollover is not None and len(rollover_sends) == 1
                assert rolled['rollover']['update_id'] == saved_rollover['attempt']['update_id']
                if readiness_outcome == 'successor_observed':
                    successor_result = await application.observe_check(state, 'demo', files.campaign, 'wait', confirm=True)
                    assert successor_result['status'] == 'observed' and successor_result['run_id'] == successor_run
                    successor_terminal = files.load_check(opening, start, successor_run, task)
                    assert successor_terminal is not None and len(check_sends) == 1
                else:
                    assert files.load_check(opening, start, first_run, task) is None
                    assert check_sends == []
                assert not observer.done()
        finally:
            release_readiness.set()
            async with asyncio.timeout(3):
                outcome, = await asyncio.gather(observer, return_exceptions=True)

        assert isinstance(outcome, ValueError) and 'Campaign original rollover attempt is unresolved' in str(outcome)
        assert files.load_rollover(opening, start, first_run) == saved_rollover
        if readiness_outcome == 'successor_observed':
            assert files.load_check(opening, start, successor_run, task) == successor_terminal
            assert len(check_sends) == 1
        else:
            assert files.load_check(opening, start, first_run, task) is None
            assert check_sends == []

    asyncio.run(exercise())


@pytest.mark.parametrize('held_rpc', ('lookup', 'read_check', 'readiness', 'supported'))
def test_campaign_rollover_fails_closed_when_check_resolves_during_probe_rpcs(
        registration, tmp_path, monkeypatch, held_rpc):
    from ergora.campaigns import records

    state, files, opening, start, result, task, waiting_command, waiting_receipt = _seed_rollover_campaign(
        registration, tmp_path, campaign=f'rollover-check-{held_rpc.replace("_", "-")}',
    )
    first_run = result['run_id']
    locator = task['source']

    async def exercise():
        rpc_entered = asyncio.Event()
        release_rpc = asyncio.Event()
        rollover_sends = []
        check_sends = []
        client = SimpleNamespace(
            get_workflow_handle=lambda wf_id, *, run_id: SimpleNamespace(id=wf_id, run_id=run_id),
        )
        handle = SimpleNamespace(id=opening['workflow_id'], run_id=first_run)

        async def connect(saved_opening):
            assert saved_opening == opening
            return client

        async def current(actual_client, _, saved_opening, saved_start, run_id):
            assert (actual_client, saved_opening, saved_start, run_id) == (client, opening, start, first_run)
            if held_rpc == 'lookup' and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
            return handle, SimpleNamespace(run_id=first_run, status=runtime.WorkflowExecutionStatus.RUNNING), None

        async def read_check(actual_client, selected_handle, command):
            if held_rpc == 'read_check' and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
            return waiting_receipt if command == waiting_command else records.check_receipt(command)

        async def runtime_status(selected_handle, description, saved_opening, *args, **kwargs):
            if held_rpc == 'readiness' and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
            return {
                'workflow_state_status': 'observed',
                'tasks': {
                    'wait': {
                        **task,
                        'status': 'waiting_job',
                        'eligible': True,
                        'receipt': None,
                        'waiting_receipt': waiting_receipt,
                    },
                },
            }

        async def rollover_supported(selected_handle, saved_opening):
            if held_rpc == 'supported' and asyncio.current_task() is roller:
                rpc_entered.set()
                await release_rpc.wait()
            return True

        async def send_rollover(actual_client, command, *, expires_at):
            rollover_sends.append(command)
            raise AssertionError('Rollover must not send after the original wait resolved')

        async def send_check(actual_client, command, *, expires_at, **scope):
            check_sends.append(command)
            return records.check_receipt(command)

        async def original_check(selected, project_id, source, cutoff, stopped):
            assert (selected.root, project_id, source) == (state.root, 'demo', locator)
            return {
                **locator,
                'project': 'demo',
                'status': 'succeeded',
                'cleanup_confirmed': True,
                'stop_requested': False,
                'receipt_sha256': '4' * 64,
                'fixed_results_sha256': '5' * 64,
            }

        runtime = _stub_temporal_runtime(
            opening, first_run,
            connect=connect, current=current, read_check=read_check, runtime_status=runtime_status,
            rollover_supported=rollover_supported, send_rollover=send_rollover, send_check=send_check,
        )
        monkeypatch.setattr(application, '_temporal', lambda: runtime)
        monkeypatch.setattr(application, '_read_original_check', original_check)

        roller = asyncio.create_task(application.rollover(state, 'demo', files.campaign, confirm=True))
        try:
            async with asyncio.timeout(3):
                await rpc_entered.wait()
                assert not roller.done()
                observed = await application.observe_check(state, 'demo', files.campaign, 'wait', confirm=True)
                assert observed['status'] == 'observed' and observed['run_id'] == first_run
                terminal_command = files.load_check(opening, start, first_run, task)
                assert terminal_command is not None and check_sends == [terminal_command]
                assert not roller.done()
        finally:
            release_rpc.set()
            async with asyncio.timeout(3):
                outcome, = await asyncio.gather(roller, return_exceptions=True)

        assert isinstance(outcome, ValueError) and 'one unresolved original Job wait' in str(outcome)
        assert files.load_rollover(opening, start, first_run) is None
        assert not (files.directory / 'rollover-command.json').exists()
        assert rollover_sends == []
        assert files.load_check(opening, start, first_run, task) == terminal_command

    asyncio.run(exercise())


def test_campaign_concurrent_rollover_reuses_saved_command_without_resending(
        registration, tmp_path, monkeypatch):
    state, files, opening, start, result, task, waiting_command, waiting_receipt = _seed_rollover_campaign(
        registration, tmp_path, campaign='rollover-duplicate',
    )
    first_run = result['run_id']

    async def exercise():
        supported_entered = asyncio.Event()
        release_supported = asyncio.Event()
        rollover_sends = []
        client = SimpleNamespace(
            get_workflow_handle=lambda wf_id, *, run_id: SimpleNamespace(id=wf_id, run_id=run_id),
        )
        handle = SimpleNamespace(id=opening['workflow_id'], run_id=first_run)

        async def connect(saved_opening):
            return client

        async def current(actual_client, _, saved_opening, saved_start, run_id):
            return handle, SimpleNamespace(run_id=first_run, status=runtime.WorkflowExecutionStatus.RUNNING), None

        async def read_check(actual_client, selected_handle, command):
            return waiting_receipt

        async def runtime_status(selected_handle, description, saved_opening, *args, **kwargs):
            return {
                'workflow_state_status': 'observed',
                'tasks': {
                    'wait': {
                        **task,
                        'status': 'waiting_job',
                        'eligible': True,
                        'receipt': None,
                        'waiting_receipt': waiting_receipt,
                    },
                },
            }

        async def rollover_supported(selected_handle, saved_opening):
            if asyncio.current_task() is first_roller:
                supported_entered.set()
                await release_supported.wait()
            return True

        async def send_rollover(actual_client, command, *, expires_at):
            rollover_sends.append(command)
            raise runtime.RPCError('Controlled lost rollover acknowledgement', runtime.RPCStatusCode.UNAVAILABLE)

        runtime = _stub_temporal_runtime(
            opening, first_run,
            connect=connect, current=current, read_check=read_check, runtime_status=runtime_status,
            rollover_supported=rollover_supported, send_rollover=send_rollover,
        )
        monkeypatch.setattr(application, '_temporal', lambda: runtime)

        first_roller = asyncio.create_task(application.rollover(state, 'demo', files.campaign, confirm=True))
        try:
            async with asyncio.timeout(3):
                await supported_entered.wait()
                assert not first_roller.done()
                winner = await application.rollover(state, 'demo', files.campaign, confirm=True)
                saved_rollover = files.load_rollover(opening, start, first_run)
                assert saved_rollover is not None and rollover_sends == [saved_rollover]
                assert winner['rollover']['update_id'] == saved_rollover['attempt']['update_id']
                assert not first_roller.done()
        finally:
            release_supported.set()
            async with asyncio.timeout(3):
                second = await first_roller

        assert files.load_rollover(opening, start, first_run) == saved_rollover
        assert rollover_sends == [saved_rollover]
        assert second['rollover'] == winner['rollover']

    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_stop_reconciles_one_exact_update_and_keeps_original_closure(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import CampaignFiles

    state, definition = registration
    registrations.register(state, definition, 0)
    path = tmp_path / 'plan.json'
    db = tmp_path / 'campaign-stop.sqlite'
    send = runtime.send_stop

    async def cli(args, code=0):
        result = await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'ergora', *args],
                                         capture_output=True, text=True, timeout=24)
        assert result.returncode == code, result.stderr or result.stdout
        return json.loads(result.stdout) if result.stdout else result.stderr

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(db),
        ) as session:
            binding = {'tool': 'temporal', 'address': session.client.service_client.config.target_host,
                       'namespace': session.client.namespace, 'task_queue': 'original-binding'}
            projects.bind(state, 'demo', 'scheduler', binding, 1)
            cutoff = int(time.time()) + 120
            sha = plan_file(path, cutoff)
            created = await cli(create_args(state, 'original', path, 2, sha))
            handle = session.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id'])
            before_worker = files(state.root)
            unavailable = await cli(campaign_args(state, 'stop', 'original', '--confirm'), code=1)
            assert unavailable['stop']['status'] == 'not_recorded' and unavailable['stop']['retryable']
            assert unavailable['stop']['remote_status'] == 'worker_unavailable'
            assert unavailable['stop']['update_id'] is None and files(state.root) == before_worker
            assert not any(event.HasField('workflow_execution_update_accepted_event_attributes')
                           for event in (await handle.fetch_history()).events)

            async def worker_for(campaign):
                return await asyncio.create_subprocess_exec(sys.executable, '-m', 'ergora',
                    *campaign_args(state, 'worker', campaign), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)

            async def wait_for_timer(handle, worker):
                async with asyncio.timeout(12):
                    while not any(event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
                                  for event in (await handle.fetch_history()).events):
                        assert worker.returncode is None
                        await asyncio.sleep(.1)

            async def must_not_send(*args):
                raise AssertionError('A stop attempt may only be read back')

            worker = await worker_for('original')
            try:
                await wait_for_timer(handle, worker)
                projects.bind(state, 'demo', 'scheduler', {'tool': 'manual'}, 2)
                previous = files(state.root)
                assert 'requires explicit --confirm' in await cli(campaign_args(state, 'stop', 'original'), code=2)
                copied = tmp_path / 'copied'
                shutil.copytree(state.root, copied)
                assert 'original project, control home or operator' in await cli(
                    campaign_args(State(copied, read_only=True), 'stop', 'original', '--confirm'), code=2)
                assert files(state.root) == previous
                sent = []

                async def lose_reply(client, command):
                    sent.append(await send(client, command))
                    raise RPCError('Controlled loss after exact stop Update', RPCStatusCode.UNAVAILABLE, b'')

                async def temporarily_unavailable(*args):
                    raise RPCError('Controlled loss of stop History readback', RPCStatusCode.UNAVAILABLE, b'')

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_stop', lose_reply)
                    patch.setattr(runtime, 'read_stop', temporarily_unavailable)
                    unknown = await application.stop(state, 'demo', 'original', confirm=True)
                receipt, = sent
                assert receipt['decision'] == 'accepted'
                assert unknown['stop']['status'] == 'unknown' and unknown['stop']['remote_status'] == 'unavailable'
                assert not unknown['stop']['result_saved'] and unknown.get('workflow_state') is None
                out, err = await asyncio.wait_for(worker.communicate(), 12)
                assert worker.returncode == 0, err.decode()
                completed = json.loads(out)
                assert completed['workflow_state']['phase'] == 'stopped' and completed['run_id'] == created['run_id']
                assert completed['workflow_state']['expires_at'] == cutoff
                before = files(state.root)
                offline = await cli(campaign_args(state, 'status', 'original'))
                assert offline['stop']['status'] == 'unknown' and offline.get('workflow_state') is None
                observed = await cli(campaign_args(state, 'status', 'original', '--online'))
                assert observed['stop']['receipt'] == receipt and not observed['stop']['result_saved']
                assert observed['workflow_state'] == completed['workflow_state'] and files(state.root) == before

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_stop', must_not_send)
                    stored = await application.stop(state, 'demo', 'original', confirm=True)
                    assert stored['stop']['receipt'] == receipt and stored['stop']['result_saved']
                after = files(state.root)
                repeated = await cli(campaign_args(state, 'stop', 'original', '--confirm'))
                assert repeated['stop']['receipt'] == stored['stop']['receipt'] and repeated['stop']['result_saved']
                assert repeated['remote_status'] == 'not_requested' and files(state.root) == after
                assert repeated['scheduler'] == binding

                # The start snapshot can predate the now-published stop chain.
                opening, _, _ = CampaignFiles(state.root, 'demo', 'original').load()
                with monkeypatch.context() as patch:
                    patch.setattr(CampaignFiles, 'load', lambda _: (opening, None, None))
                    prepared = await application.status(state, 'demo', 'original', online=True)
                assert prepared['status'] == 'prepared' and prepared['stop']['status'] == 'not_recorded'

                # The first local stop snapshot can predate the now-closed original Run.
                original_stop_records = CampaignFiles.load_stop
                observations = []

                def load_while_stopping(selected, *args):
                    observations.append(selected.directory)
                    return (None, None, None) if len(observations) == 1 else original_stop_records(selected, *args)

                with monkeypatch.context() as patch:
                    patch.setattr(CampaignFiles, 'load_stop', load_while_stopping)
                    closed = await application.worker(state, 'demo', 'original')
                assert len(observations) == 2 and closed['worker_status'] == 'already_closed'
                assert closed['workflow_state'] == completed['workflow_state'] and files(state.root) == after
                history = await handle.fetch_history()
                event_types = [event.event_type for event in history.events]
                for kind in (EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED, EventType.EVENT_TYPE_TIMER_STARTED,
                             EventType.EVENT_TYPE_TIMER_CANCELED, EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED,
                             EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_COMPLETED,
                             EventType.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED):
                    assert event_types.count(kind) == 1
                assert event_types.index(EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED) < event_types.index(
                    EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_COMPLETED) < event_types.index(
                    EventType.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED)
                assert EventType.EVENT_TYPE_TIMER_FIRED not in event_types
                assert EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED not in event_types
                assert EventType.EVENT_TYPE_WORKFLOW_EXECUTION_CONTINUED_AS_NEW not in event_types
                await Replayer(workflows=[runtime.Campaign], namespace=session.client.namespace).replay_workflow(history)
            finally:
                if worker.returncode is None:
                    worker.kill()
                    await worker.wait()

            projects.bind(state, 'demo', 'scheduler', binding, 3)
            pending = await cli(create_args(state, 'held', path, 4, sha))
            pending_handle = session.client.get_workflow_handle(pending['workflow_id'], run_id=pending['run_id'])

            async def lose_before_send(*args):
                raise TimeoutError

            worker = await worker_for('held')
            try:
                await wait_for_timer(pending_handle, worker)
                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_stop', lose_before_send)
                    held = await application.stop(state, 'demo', 'held', confirm=True)
                    assert held['stop']['status'] == 'unknown' and held['stop']['remote_status'] == 'not_found'
                    assert not held['stop']['retryable']
                before = files(state.root)
                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_stop', must_not_send)
                    still_held = await application.stop(state, 'demo', 'held', confirm=True)
                    assert still_held['stop'] == held['stop'] and files(state.root) == before
                history = await pending_handle.fetch_history()
                assert not any(event.HasField('workflow_execution_update_accepted_event_attributes')
                               for event in history.events)
            finally:
                if worker.returncode is None:
                    worker.kill()
                    await worker.wait()
                await pending_handle.terminate('Isolated held-update fixture cleanup')
        ps = await asyncio.to_thread(subprocess.run, ['ps', '-eo', 'args'], capture_output=True, text=True, check=True)
        assert str(db) not in ps.stdout

    asyncio.run(exercise())


@pytest.mark.parametrize(('kind', 'refused'), [('custom', False), ('ignored', True)])
def test_campaign_observation_restores_term_and_wakeup_fd(tmp_path, monkeypatch, kind, refused):
    state = State(tmp_path / 'control')

    async def observe(*args, **kwargs):
        if refused:
            raise ValueError('Controlled original observation refusal')
        return {'status': 'observed'}

    def prior_term(*_):
        raise AssertionError('This control does not deliver SIGTERM')

    monkeypatch.setattr(application, 'observe_check', observe)
    handler = prior_term if kind == 'custom' else signal.SIG_IGN
    read_fd, write_fd = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    previous_handler = signal.signal(signal.SIGTERM, handler)
    previous_fd = signal.set_wakeup_fd(write_fd)
    try:
        assert main(campaign_args(state, 'observe-check', 'plan', 'check', '--confirm')) == (2 if refused else 0)
        actual_handler = signal.getsignal(signal.SIGTERM)
        actual_fd = signal.set_wakeup_fd(-1)
        assert (actual_handler, actual_fd) == (handler, write_fd)
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        signal.set_wakeup_fd(previous_fd)
        os.close(read_fd)
        os.close(write_fd)


@pytest.mark.parametrize('interrupted', [False, True])
def test_campaign_worker_preserves_caller_signal_settings(monkeypatch, interrupted):
    pytest.importorskip('temporalio')
    from ergora.campaigns import workflow as runtime

    def prior_term(*_):
        raise AssertionError('The Worker should handle SIGTERM while running')

    class Worker:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            if interrupted:
                asyncio.get_running_loop().call_soon(os.kill, os.getpid(), signal.SIGTERM)

        async def __aexit__(self, *exc):
            pass

    async def result(*, follow_runs):
        if interrupted:
            await asyncio.Event().wait()

    monkeypatch.setattr(runtime, 'Worker', Worker)
    handler = signal.SIG_IGN if interrupted else prior_term
    read_fd, write_fd = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    previous_handler = signal.signal(signal.SIGTERM, handler)
    previous_fd = signal.set_wakeup_fd(write_fd)
    opening = {'plan': {'limits': {'expires_at': time.time() + 1}}, 'task_queue': 'original'}
    try:
        assert asyncio.run(runtime.run_worker(None, SimpleNamespace(result=result), opening, None, None)) == (
            'interrupted' if interrupted else 'closed')
        actual_handler = signal.getsignal(signal.SIGTERM)
        actual_fd = signal.set_wakeup_fd(-1)
        assert (actual_handler, actual_fd) == (handler, write_fd)
        if interrupted:
            assert os.read(read_fd, 1) == bytes([signal.SIGTERM])
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        signal.set_wakeup_fd(previous_fd)
        os.close(read_fd)
        os.close(write_fd)


@pytest.mark.parametrize('failure', ['transient', 'permanent', 'expiry', 'mismatched-successor'])
def test_campaign_worker_keeps_the_original_completion_wait(monkeypatch, failure):
    pytest.importorskip('temporalio')
    from temporalio.client import WorkflowContinuedAsNewError
    from temporalio.service import RPCError, RPCStatusCode

    from ergora.campaigns import workflow as runtime

    async def exercise():
        closed = asyncio.Event()
        reads, verified = [], []

        class Worker:
            def __init__(self, *args, **kwargs):
                assert kwargs['task_queue'] == 'original'

            async def __aenter__(self):
                pass

            async def __aexit__(self, *exc):
                closed.set()

        async def original_result(*, follow_runs):
            assert not follow_runs and not closed.is_set()
            reads.append('original')
            if failure == 'permanent':
                raise RPCError('Permission denied', RPCStatusCode.PERMISSION_DENIED, b'')
            if failure == 'expiry' or (failure == 'transient' and len(reads) == 1):
                raise RPCError('Unavailable', RPCStatusCode.UNAVAILABLE, b'')
            raise WorkflowContinuedAsNewError('successor')

        async def successor_result(*, follow_runs):
            assert not follow_runs and not closed.is_set()
            reads.append('successor')
            if reads.count('successor') == 1:
                raise TimeoutError('Temporary result deadline')

        original = SimpleNamespace(run_id='original', result=original_result)
        successor = SimpleNamespace(run_id='successor', result=successor_result)

        async def next_run(predecessor):
            assert predecessor is original and not closed.is_set()
            verified.append(predecessor.run_id)
            if failure == 'mismatched-successor':
                raise ValueError('Cannot verify original rollover successor')
            if len(verified) == 1:
                raise RPCError('Temporary verification deadline', RPCStatusCode.DEADLINE_EXCEEDED, b'')
            if len(verified) == 2:
                raise ConnectionError('Temporary verification disconnect')
            return successor

        monkeypatch.setattr(runtime, 'Worker', Worker)
        opening = {'plan': {'limits': {'expires_at': time.time() - 1}}, 'task_queue': 'original'}
        work = runtime.run_worker(None, original, opening, None, None, next_run=next_run)
        if failure == 'transient':
            assert await work == 'closed'
            assert verified == ['original'] * 3 and reads[-2:] == ['successor'] * 2
        elif failure == 'permanent':
            with pytest.raises(RPCError) as caught:
                await work
            assert caught.value.status == RPCStatusCode.PERMISSION_DENIED and reads == ['original']
        elif failure == 'mismatched-successor':
            with pytest.raises(ValueError, match='Cannot verify original rollover successor'):
                await work
            assert reads == ['original'] and verified == ['original']
        else:
            monkeypatch.setattr(runtime, 'RPC_SECONDS', .8)
            async with asyncio.timeout(2):
                with pytest.raises(TimeoutError):
                    await work
            assert len(reads) > 1 and set(reads) == {'original'} and not verified
        assert closed.is_set()

    asyncio.run(exercise())


@pytest.mark.parametrize('mode', ['deadline', 'stop', 'cancel', 'terminate'])
def test_campaign_native_observation_reaps_reader_tree(registration, tmp_path, mode):
    from ergora.runtime import processes

    state, definition = registration
    installation = tmp_path / 'controlled-installation'
    shutil.copytree(definition['execution']['installation'], installation, ignore=shutil.ignore_patterns('.venv'))
    definition['execution']['installation'] = str(installation)
    registrations.register(state, definition, 0)
    marker = tmp_path / 'native-reader.json'
    python = installation / '.venv/bin/python'
    python.parent.mkdir(parents=True)
    python.write_text(f"""#!{sys.executable}
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from ergora.runtime.processes import identity

child = subprocess.Popen([sys.executable, '-I', '-S', '-c', 'import time; time.sleep(50)'])
marker = Path({str(marker)!r})
pending = marker.with_suffix('.pending')
pending.write_text(json.dumps([identity(os.getpid()), identity(child.pid)]))
pending.replace(marker)
time.sleep(50)
""", encoding='utf-8')
    python.chmod(0o700)
    source = {'operation_id': 'private-proof', 'job_sha256': 'a' * 64, 'pending': True}
    stopped = threading.Event()

    async def exercise():
        if mode == 'terminate':
            program = """
import asyncio
import sys
import time
from pathlib import Path
from ergora.campaigns import application
from ergora.interfaces.cli import _campaign_check_observation
from ergora.storage.state import State
state = State(Path(sys.argv[1]), read_only=True)
source = {'operation_id': 'private-proof', 'job_sha256': 'a' * 64, 'pending': True}
asyncio.run(_campaign_check_observation(application._read_original_check(state, 'demo', source,
    time.time() + 20, lambda: False)))
"""
            reader = await asyncio.create_subprocess_exec(sys.executable, '-c', program, str(state.root),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        else:
            expires = time.time() + (3 if mode == 'deadline' else 20)
            read_state = State(state.root, read_only=True)
            reader = asyncio.create_task(application._read_original_check(read_state, 'demo', source, expires, stopped.is_set))
        try:
            async with asyncio.timeout(6):
                while not marker.is_file():
                    await asyncio.sleep(.02)
            original = json.loads(marker.read_bytes())
            assert len(original) == 2 and all(processes.identity(item['pid']) == item for item in original)
            if mode == 'terminate':
                reader.terminate()
                _, stderr = await asyncio.wait_for(reader.communicate(), 5)
                assert reader.returncode == 143, stderr.decode()
            elif mode == 'cancel':
                reader.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await reader
            else:
                if mode == 'stop':
                    stopped.set()
                detail = 'reached its deadline' if mode == 'deadline' else 'was cancelled'
                with pytest.raises(ValueError, match=detail):
                    await asyncio.wait_for(reader, 5)
            for item in original:
                with contextlib.suppress(OSError, ValueError):
                    assert processes.identity(item['pid']) != item
        finally:
            if mode == 'terminate' and reader.returncode is None:
                reader.terminate()
                await asyncio.wait_for(reader.communicate(), 8)
            elif mode != 'terminate' and not reader.done():
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)

    asyncio.run(exercise())


def test_campaign_check_native_send_is_bounded_by_the_original_cutoff(monkeypatch):
    pytest.importorskip('temporalio')
    from temporalio.api.workflowservice.v1 import UpdateWorkflowExecutionResponse
    from temporalio.converter import DataConverter

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import check_intent, update_attempt

    opening = {'workflow_id': 'ergora-campaign:demo:plan'}
    intent = check_intent(opening, 'c' * 64, '76b46055-eca1-42e6-9649-0f9adc562720', 'task', 'd' * 64)
    attempt = update_attempt(intent, 'ergora-campaign-check:ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8')
    command = {'intent': intent, 'attempt': attempt}
    calls = []
    now = 99
    monkeypatch.setattr(runtime, 'time', SimpleNamespace(time=lambda: now))

    async def update_workflow_execution(request, **options):
        calls.append((request, options))
        return UpdateWorkflowExecutionResponse()

    client = SimpleNamespace(namespace='private', identity='fixture', data_converter=DataConverter.default,
        workflow_service=SimpleNamespace(update_workflow_execution=update_workflow_execution))

    async def exercise():
        nonlocal now
        assert await runtime.send_check(client, command, expires_at=100) is None
        assert calls[0][1]['retry'] is False and calls[0][1]['timeout'].total_seconds() == 1
        now = 100
        assert await runtime.send_check(client, command, expires_at=100) is None
        assert len(calls) == 1

    asyncio.run(exercise())


def test_campaign_fixed_task_plan_checks_exact_dag_and_source():
    from ergora.campaigns.records import FIXED_TASK_SOURCE, validate_tasks

    source = dict.fromkeys(FIXED_TASK_SOURCE, 'a' * 64)
    source.update(project_revision=7, candidate_sha='a' * 40, operation_id='check',
                  job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    first = {'task_id': 'first', 'depends_on': [], 'source': source}
    second = {'task_id': 'second', 'depends_on': ['first'], 'source': source}
    validate_tasks([second, first])
    with pytest.raises(ValueError, match='cycle'):
        validate_tasks([{**first, 'depends_on': ['second']}, second])
    with pytest.raises(ValueError, match='absent'):
        validate_tasks([second])
    with pytest.raises(ValueError, match='unique'):
        validate_tasks([first, first])
    with pytest.raises(ValueError, match='exact original'):
        validate_tasks([{**first, 'source': {**source, 'project_revision': True}}])

    pending = {key: value for key, value in source.items() if key not in ('receipt_sha256', 'fixed_results_sha256')}
    validate_tasks([{**first, 'source': {**pending, 'pending': True}}])
    with pytest.raises(ValueError, match='exact original'):
        validate_tasks([{**first, 'source': {**source, 'pending': True}}])
    with pytest.raises(ValueError, match='exact original'):
        validate_tasks([{**first, 'source': {**pending, 'pending': 1}}])


def _goal_plan_fields(revision):
    from ergora.campaigns.records import FIXED_TASK_SOURCE

    source = dict.fromkeys(FIXED_TASK_SOURCE, 'a' * 64)
    source.update(project_revision=revision, candidate_sha='a' * 40, operation_id='check',
                  job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    return {
        'goal_policy': {'parent_task_id': 'goal'},
        'tasks': [{'task_id': 'check', 'depends_on': [], 'source': source}],
        'acceptance_contracts': [{
            'parent_task_id': 'goal', 'contract_revision': 1, 'authority_version': 1,
            'authorized_deciders': ['reviewer'], 'declared_obligations': [],
            'allow_negative_work_unit_closure': False, 'allow_legitimate_negative_closure': False,
            'task_ids': ['check'], 'required_work_units': ['check'],
        }],
    }


def test_campaign_goal_policy_requires_a_bound_fixed_check(tmp_path):
    from ergora.campaigns.records import read_plan

    path = tmp_path / 'goal.json'
    expiry = int(time.time()) + 120
    fields = _goal_plan_fields(2)
    sha = plan_file(path, expiry, **fields)
    assert read_plan(path, sha)['goal_policy'] == {'parent_task_id': 'goal'}

    for overrides, message in (
        ({'goal_policy': {'parent_task_id': 'other'}}, 'selected frozen acceptance contract'),
        ({'acceptance_contracts': [{**fields['acceptance_contracts'][0], 'required_work_units': []}]},
         'must require the original fixed-check work unit'),
        ({'tasks': [*fields['tasks'], {**fields['tasks'][0], 'task_id': 'extra'}]},
         'requires one manually observed fixed-check task'),
    ):
        changed = plan_file(path, expiry, **{**fields, **overrides})
        with pytest.raises(ValueError, match=message):
            read_plan(path, changed)


def test_fixed_check_publisher_uses_only_leaf_acceptance_authority(tmp_path):
    from ergora.campaigns.records import read_plan

    path, expiry = tmp_path / 'goal.json', int(time.time()) + 120
    fields = _goal_plan_fields(2)
    contract = fields['acceptance_contracts'][0]
    contract['fixed_check_publisher'] = {'name': 'build', 'secret_env': 'BUILD_SECRET', 'task_id': 'check'}
    assert read_plan(path, plan_file(path, expiry, **fields))['acceptance_contracts'] == [contract]
    for change, reason in (
        ({'authorized_deciders': ['publisher:build']}, 'outside authorized_deciders'),
        ({'declared_obligations': ['followup']}, 'standalone manually observed fixed-check contract'),
        ({'required_human_approval': {'approver': 'operator', 'plan_sha256': 'a' * 64, 'candidate_sha': 'a' * 40}},
         'standalone manually observed fixed-check contract'),
    ):
        sha = plan_file(path, expiry, **{**fields, 'acceptance_contracts': [{**contract, **change}]})
        with pytest.raises(ValueError, match=reason):
            read_plan(path, sha)


def test_campaign_goal_status_reports_original_expiry():
    output = {'plan': _goal_plan_fields(2), 'workflow_state': {'phase': 'expired'}}
    assert application._goal_status(output) == {
        'parent_task_id': 'goal', 'task_id': 'check', 'status': 'expired',
        'launch_block_reason': 'deadline_expired',
    }
    output['task_acceptance'] = {'goal': {'parent_outcome': 'closed_legitimately'}}
    assert application._goal_status(output)['status'] == 'closed_legitimately'


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
@pytest.mark.parametrize('publisher', [False, True], ids=['unix-operator', 'fixed-check-publisher'])
def test_campaign_goal_completion_keeps_original_proof_after_worker_loss(registration, tmp_path, monkeypatch, publisher):
    pytest.importorskip('temporalio')
    import hmac

    from temporalio.testing import WorkflowEnvironment

    from ergora.campaigns.records import identity

    state, definition = registration
    registrations.register(state, definition, 0)
    fields = _goal_plan_fields(2)
    decider = f'unix:{os.geteuid()}'
    contract = fields['acceptance_contracts'][0]
    contract['authorized_deciders'] = [decider]
    secret = os.urandom(32).hex()
    if publisher:
        contract['fixed_check_publisher'] = {
            'name': 'verify-candidate', 'secret_env': 'ERGORA_TEST_PUBLISHER_SECRET', 'task_id': 'check',
        }
        monkeypatch.setenv('ERGORA_TEST_PUBLISHER_SECRET', secret)
    source = fields['tasks'][0]['source']
    plan = tmp_path / 'goal.json'
    decision_file = tmp_path / 'decision.json'
    expiry = int(time.time()) + 120
    sha = plan_file(plan, expiry, **fields)

    async def read_check(_state, project, selected, *_args):
        assert project == 'demo' and selected == source
        return {**source, 'project': project, 'status': 'succeeded', 'cleanup_confirmed': True,
                'stop_requested': False}

    monkeypatch.setattr(application, '_read_original_check', read_check)

    async def submit_decision(decision, command_id, *, expect=0, campaign='goal'):
        decision_file.write_text(json.dumps(decision), encoding='utf-8')
        args = campaign_args(state, 'record-acceptance', campaign, decision_file, '--command-id', command_id, '--confirm')
        process = await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'ergora', *args],
                                          capture_output=True, text=True, timeout=20)
        assert process.returncode == expect, process.stderr or process.stdout
        return json.loads(process.stdout) if expect == 0 else process.stderr

    async def submit_publication(packet, *, expect=0, tamper=False, bad_key=False, campaign='goal'):
        body = json.dumps(packet).encode()
        key = 'invalid' if bad_key else secret
        digest = hmac.digest(key.encode(), b'ergora:fixed-check-acceptance:v1\n' + body, 'sha256').hex()
        request, signature = tmp_path / 'publication.json', tmp_path / 'publication.sha256'
        request.write_bytes(body + b'\n' if tamper else body)
        signature.write_text(f'sha256={digest}\n', encoding='ascii')
        args = campaign_args(state, 'publish-acceptance', campaign, request, '--signature-file', signature)
        process = await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'ergora', *args],
                                          capture_output=True, text=True, timeout=20)
        assert process.returncode == expect, process.stderr or process.stdout
        return json.loads(process.stdout) if expect == 0 else process.stderr

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(tmp_path / 'goal-temporal.sqlite'),
        ) as service:
            projects.bind(state, 'demo', 'scheduler', {
                'tool': 'temporal', 'address': service.client.service_client.config.target_host,
                'namespace': service.client.namespace, 'task_queue': 'goal-acceptance',
            }, 1)
            preview = await application.preview(state, 'demo', 'goal', plan, 2, sha)
            assert preview['plan']['goal_policy'] == fields['goal_policy']
            created = await application.create(state, 'demo', 'goal', plan, 2, sha, confirm=True)
            replay = await application.create(state, 'demo', 'goal', plan, 2, sha, confirm=True)
            assert created['run_id'] == replay['run_id']
            changed_sha = plan_file(plan, expiry, **fields, goal='Change the confirmed goal')
            with pytest.raises(ValueError, match='original'):
                await application.create(state, 'demo', 'goal', plan, 2, changed_sha, confirm=True)
            offline = await application.status(state, 'demo', 'goal')
            assert offline['goal_mode']['status'] == 'unobserved'

            worker = asyncio.create_task(application.worker(state, 'demo', 'goal'))
            try:
                async with asyncio.timeout(12):
                    while True:
                        status = await application.status(state, 'demo', 'goal', online=True)
                        if status.get('tasks', {}).get('check', {}).get('eligible'):
                            break
                        await asyncio.sleep(.1)
                assert status['goal_mode']['status'] == 'open'
                observed = await application.observe_check(state, 'demo', 'goal', 'check', confirm=True)
                proof = identity(observed['receipt'])
                decision = {
                    'parent_task_id': 'goal', 'contract_revision': 1, 'authority_version': 1,
                    'work_unit_id': 'check', 'work_unit_disposition': 'accepted_work_unit',
                    'parent_outcome': 'accepted', 'decided_by': decider,
                    'evidence_refs': [_acceptance_evidence('goal', 'check', 'fixed-original', 'f')],
                    'successor_intents': [], 'explicit_wait': None,
                }
                if publisher:
                    packet = {
                        'schema_version': 1, 'project': 'demo', 'campaign': 'goal', 'run_id': created['run_id'],
                        'attempt_sha256': created['attempt_sha256'], 'parent_task_id': 'goal',
                        'command_id': 'published', 'check_update_id': observed['update_id'], 'receipt_sha256': proof,
                    }
                    assert 'signature is invalid' in await submit_publication(packet, expect=2, tamper=True)
                    assert 'signature is invalid' in await submit_publication(packet, expect=2, bad_key=True)
                    assert 'complete signed scope' in await submit_publication({**packet, 'campaign': 'other'}, expect=2)
                    stale = await submit_publication({**packet, 'attempt_sha256': '0' * 64}, expect=2)
                    assert 'differs from the verified original start and Run' in stale
                    wrong = await submit_publication({**packet, 'receipt_sha256': '0' * 64}, expect=2)
                    assert 'receipt_sha256 differs' in wrong
                    wrong_update = await submit_publication({**packet, 'check_update_id': 'other'}, expect=2)
                    assert 'requires its verified original terminal Update' in wrong_update
                    forged = await submit_decision({**decision, 'decided_by': 'publisher:verify-candidate'}, 'forged', expect=2)
                    assert 'Authenticated caller identity does not match' in forged
                    assert not (await application.status(state, 'demo', 'goal', online=True))['task_acceptance']['goal']['decisions_by_update_id']
                    acceptance = await submit_publication(packet)
                    assert await submit_publication(packet) == acceptance
                    conflict = await submit_publication({**packet, 'receipt_sha256': '0' * 64}, expect=2)
                    assert 'conflicts with its original recorded decision' in conflict
                else:
                    with pytest.raises(ValueError, match='receipt_sha256 differs'):
                        await application.record_acceptance(
                            state, 'demo', 'goal', decision, command_id='wrong', confirm=True,
                            authenticated_actor=decider,
                        )
                    decision['evidence_refs'][0]['receipt_sha256'] = proof
                    malformed = await submit_decision({**decision, 'parent_task_id': []}, 'malformed', expect=2)
                    assert 'requires a safe parent_task_id' in malformed
                    rejected = await submit_decision({**decision, 'decided_by': 'another-actor'}, 'forged', expect=2)
                    assert 'Authenticated caller identity does not match' in rejected
                    acceptance = await submit_decision(decision, 'accepted')
                    assert await submit_decision(decision, 'accepted') == acceptance
                assert isinstance(acceptance, dict) and acceptance['status'] == 'recorded'
                live = await application.status(state, 'demo', 'goal', online=True)
                assert live['goal_mode']['status'] == 'completed'
                assert live['goal_mode']['receipt_sha256'] == proof
            finally:
                worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker

            recovered = await application.status(state, 'demo', 'goal', online=True)
            assert recovered['run_id'] == created['run_id']
            assert recovered['goal_mode']['state_source'] == 'history'
            assert recovered['goal_mode']['receipt_sha256'] == proof
            assert recovered['goal_mode']['status'] == 'completed'
            replacement = asyncio.create_task(application.worker(state, 'demo', 'goal'))
            try:
                stopped = await application.stop(state, 'demo', 'goal', confirm=True)
                assert stopped['stop']['receipt']['decision'] == 'accepted'
                if publisher:
                    assert await submit_publication(packet) == acceptance
                    refused = await submit_publication({**packet, 'command_id': 'after-stop'}, expect=2)
                else:
                    refused = await submit_decision(decision, 'after-stop', expect=2)
                assert 'no longer admits new task acceptance decisions' in refused
                final = await application.status(state, 'demo', 'goal', online=True)
                assert final['goal_mode']['status'] == 'completed'
                assert final['goal_mode']['launch_block_reason'] == 'stop_requested'
            finally:
                replacement.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await replacement

            assert plan_file(plan, expiry, **fields) == sha
            unfinished = await application.create(state, 'demo', 'unfinished', plan, 2, sha, confirm=True)
            unfinished_worker = asyncio.create_task(application.worker(state, 'demo', 'unfinished'))
            try:
                if publisher:
                    async with asyncio.timeout(12):
                        while True:
                            current = await application.status(state, 'demo', 'unfinished', online=True)
                            if current.get('tasks', {}).get('check', {}).get('eligible'):
                                break
                            await asyncio.sleep(.1)
                    check = await application.observe_check(state, 'demo', 'unfinished', 'check', confirm=True)
                    proposal = {
                        **packet, 'campaign': 'unfinished', 'run_id': unfinished['run_id'],
                        'attempt_sha256': unfinished['attempt_sha256'], 'check_update_id': check['update_id'],
                        'receipt_sha256': identity(check['receipt']),
                    }
                    decision['evidence_refs'][0]['receipt_sha256'] = proposal['receipt_sha256']
                    successors = [_acceptance_successor('demo', 'goal', 1, 'followup')]
                    queued = await submit_decision(
                        {**decision, 'parent_outcome': 'open_with_successors', 'successor_intents': successors},
                        'followup', campaign='unfinished',
                    )
                    assert isinstance(queued, dict) and queued['status'] == 'recorded'
                    refusal = await submit_publication(proposal, expect=2, campaign='unfinished')
                    assert 'requires a parent with no prior decisions' in refusal
                    open_view = (await application.status(state, 'demo', 'unfinished', online=True))['task_acceptance']['goal']
                    assert [item['claim_state'] for item in open_view['successors_by_key'].values()] == ['pending_claim']
                    approval = {'approver': 'human', 'plan_sha256': sha, 'candidate_sha': source['candidate_sha']}
                    wait = {'owner': 'human', 'reason': 'Pending approval', 'unblock_condition': 'Approval recorded',
                            'required_human_approval': approval}
                    waiting = await submit_decision(
                        {**decision, 'parent_outcome': 'open_waiting', 'explicit_wait': wait},
                        'wait', campaign='unfinished',
                    )
                    assert isinstance(waiting, dict) and waiting['status'] == 'recorded'
                    refusal = await submit_publication(proposal, expect=2, campaign='unfinished')
                    assert 'requires a parent with no prior decisions' in refusal
                    view = (await application.status(state, 'demo', 'unfinished', online=True))['task_acceptance']['goal']
                    assert view['explicit_wait']['required_human_approval'] == approval
                    assert len(view['decisions_by_update_id']) == 2
                await application.stop(state, 'demo', 'unfinished', confirm=True)
                for online in (False, True):
                    stopped_goal = await application.status(state, 'demo', 'unfinished', online=online)
                    assert stopped_goal['goal_mode']['status'] == 'stopped'
                    assert stopped_goal['goal_mode']['launch_block_reason'] == 'stop_requested'
                    assert 'receipt_sha256' not in stopped_goal['goal_mode']
            finally:
                unfinished_worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await unfinished_worker

    asyncio.run(exercise())


def test_readback_guard_dispatch_uses_the_validated_registration_snapshot(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from copy import deepcopy

    from ergora.campaigns.readback import _guard
    from ergora.campaigns.records import (
        FIXED_TASK_LOCATOR,
        CampaignFiles,
        attempt_document,
        check_intent,
        check_receipt,
        identity,
        project_selection,
        read_plan,
        readback_grant,
        readback_id,
        result_document,
        update_attempt,
    )
    from ergora.development import native
    from ergora.runtime import processes

    state, definition = registration
    registrations.register(state, definition, 0)
    bound = projects.bind(state, 'demo', 'scheduler', {'tool': 'temporal', 'address': '127.0.0.1:1',
                          'namespace': 'default', 'task_queue': 'private-test'}, 1)
    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=bound['revision'], candidate_sha='b' * 40, operation_id='check',
                  pending=True, job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    now = int(time.time())
    task = {'task_id': 'wait', 'depends_on': [], 'source': source,
            'readback': {'due_at': now - 1, 'deadline_at': now + 60}}
    path = tmp_path / 'plan.json'
    sha = plan_file(path, now + 90, tasks=[task])
    plan = read_plan(path, sha)
    files = CampaignFiles(state.root, 'demo', 'readback-snapshot')
    files.ensure_directory()
    opening = application._opening(files, bound['revision'], plan, sha,
                                   project_selection(state, bound, bound['revision']))
    run_id = 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8'
    attempt = attempt_document(opening, '4f2f29c3-5e22-446e-a6b4-21febdc545dc')
    intent = check_intent(opening, identity(attempt), run_id, 'wait', 'c' * 64, job={'status': 'queued'})
    waiting = {'intent': intent, 'attempt': update_attempt(intent,
               'ergora-campaign-check:76b46055-eca1-42e6-9649-0f9adc562720')}
    grant = readback_grant(opening, run_id, task, check_receipt(waiting))
    files.write('start-intent', opening)
    files.write('start-attempt', attempt)
    files.write('start-result', result_document(opening, attempt, run_id))
    files.write('wait-check-wait', waiting)
    files.write('readback-attempt', {'grant': grant, 'activity_id': readback_id(grant),
                                     'worker': processes.identity(os.getppid())})

    changed = deepcopy(bound)
    changed['revision'] += 1
    changed_execution = changed['registration']['definition']['execution']
    changed_execution['config_directory'] = str(tmp_path / 'changed-config')
    changed_execution['state_directory'] = str(tmp_path / 'changed-state')
    reads, dispatched = [], []

    def concurrent_registration(*args):
        reads.append(args[1])
        return bound if len(reads) == 1 else changed

    def capture(project, home, operation, payload, **kwargs):
        dispatched.append((project, home, operation, payload))
        raise ValueError('controlled boundary before native launch')

    monkeypatch.setattr(State, 'project', concurrent_registration)
    monkeypatch.setattr(native, 'task_fixed_candidate_check', capture)
    with pytest.raises(ValueError, match='controlled boundary before native launch'):
        _guard(state.root, 'demo', files.campaign)
    assert reads == ['demo']
    assert dispatched == [(bound, state.root, 'status-fixed-check', {'operation_id': 'check',
                           'job_sha256': source['job_sha256'], 'verify_pending': True})]
    assert not (files.directory / 'readback-result.json').exists()


@pytest.mark.parametrize('publication, fail_drain', [
    ('written', False), ('link', False), ('directory-sync', False), ('link', True),
], ids=['written', 'failed-link', 'failed-directory-sync', 'failed-link-and-drain'])
@pytest.mark.parametrize('acknowledged', [False, True], ids=['before-ack', 'after-ack'])
def test_campaign_readback_reaps_guard_after_repeated_cancellation(tmp_path, monkeypatch, acknowledged,
                                                                  publication, fail_drain):
    pytest.importorskip('temporalio')
    import errno
    from dataclasses import replace

    from temporalio.testing import ActivityEnvironment

    from ergora.campaigns import records
    from ergora.campaigns.readback import CampaignReadback
    from ergora.campaigns.records import (
        CampaignFiles,
        attempt_document,
        check_intent,
        check_receipt,
        identity,
        readback_grant,
        readback_id,
        update_attempt,
    )
    from ergora.runtime import processes

    owner = CampaignFiles(State(tmp_path).root, 'demo', 'readback-cancel')
    owner.ensure_directory()
    now = int(time.time())
    task = {'task_id': 'wait', 'source': {'pending': True},
            'readback': {'due_at': now - 1, 'deadline_at': now + 30}}
    opening = {'workflow_id': 'ergora-campaign:demo:readback-cancel',
               'plan': {'limits': {'expires_at': now + 30}, 'tasks': [task]}}
    start = attempt_document(opening, '4f2f29c3-5e22-446e-a6b4-21febdc545dc')
    run = 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8'
    intent = check_intent(opening, identity(start), run, task['task_id'], 'a' * 64, job={'status': 'queued'})
    waiting = {'intent': intent, 'attempt': update_attempt(intent,
               'ergora-campaign-check:76b46055-eca1-42e6-9649-0f9adc562720')}
    owner.write('wait-check-wait', waiting)
    grant = readback_grant(opening, run, task, check_receipt(waiting))
    activity_id = readback_id(grant)
    spawn = asyncio.create_subprocess_exec
    cancel_path = owner.directory / 'readback-cancel.json'
    write_error = None
    failures = []
    if publication != 'written':
        write_error = OSError(errno.EIO, f'Controlled readback cancellation {publication} failure')

        def fail_publication():
            failures.append(write_error)
            raise write_error

        if publication == 'link':
            link = os.link

            def link_record(source, destination):
                if destination == cancel_path:
                    fail_publication()
                return link(source, destination)

            monkeypatch.setattr(os, 'link', link_record)
        else:
            sync_directory = records._sync_directory

            def sync_record_directory(path):
                if path == owner.directory and cancel_path.exists():
                    fail_publication()
                return sync_directory(path)

            monkeypatch.setattr(records, '_sync_directory', sync_record_directory)
    drain_error = OSError(errno.EIO, 'Controlled guard wait failure after exit') if fail_drain else None

    async def exercise():
        spawned, acknowledge, heartbeat = asyncio.Event(), asyncio.Event(), asyncio.Event()
        child = running = wait_for_exit = None
        tearing_down = False

        async def start_guard(*args, **options):
            nonlocal child, wait_for_exit
            assert args == (sys.executable, '-P', '-m', 'ergora.campaigns.readback', str(owner.home),
                            owner.project, owner.campaign)
            assert options['start_new_session']
            child = await spawn(sys.executable, '-I', '-S', '-c',
                                'import sys\nprint("ready", flush=True)\nsys.stdin.read()',
                                **{**options, 'stdin': asyncio.subprocess.PIPE, 'stdout': asyncio.subprocess.PIPE})
            wait_for_exit = child.wait
            if drain_error is not None:
                async def wait_with_error():
                    returncode = await wait_for_exit()
                    if not tearing_down:
                        raise drain_error
                    return returncode

                monkeypatch.setattr(child, 'wait', wait_with_error)
            if tearing_down:
                child.stdin.close()
            spawned.set()
            await acknowledge.wait()
            return child

        async def read():
            nonlocal running
            running = asyncio.current_task()
            return await CampaignReadback(owner, opening, start, run).read(grant)

        monkeypatch.setattr(asyncio, 'create_subprocess_exec', start_guard)
        env = ActivityEnvironment()
        env.info = replace(env.info, activity_type=records.READBACK_ACTIVITY, workflow_id=opening['workflow_id'],
                           workflow_run_id=run, activity_id=activity_id)
        env.on_heartbeat = lambda *_: heartbeat.set()
        activity = asyncio.create_task(env.run(read))
        try:
            async with asyncio.timeout(10):
                await spawned.wait()
                assert await child.stdout.readline() == b'ready\n'
                if acknowledged:
                    acknowledge.set()
                    await heartbeat.wait()
                assert owner._read('readback-attempt') == {
                    'grant': grant, 'activity_id': activity_id, 'worker': processes.identity(os.getpid()),
                }
                assert running.cancel()
                await asyncio.sleep(0)
                expected = None if publication == 'link' else {'activity_id': activity_id}
                assert owner._read('readback-cancel') == expected
                assert child.returncode is None
                assert not running.done(), 'Activity released its running guard after cancellation publication failed'
                assert running.cancel()
                await asyncio.sleep(0)
                assert child.returncode is None
                assert not running.done(), 'Activity released its running guard before reaping it'
                assert failures == ([write_error] if write_error is not None else [])

                acknowledge.set()
                child.stdin.close()
                error_type = asyncio.CancelledError if write_error is None else OSError
                with pytest.raises(error_type) as failure:
                    await activity
                if write_error is not None:
                    assert failure.value is write_error
                    assert failure.value.__cause__ is drain_error
                assert child.returncode == 0
                assert owner._read('readback-cancel') == expected
                assert owner._read('readback-result') is None
        finally:
            tearing_down = True
            acknowledge.set()
            if child is not None and child.returncode is None:
                child.stdin.close()
                await wait_for_exit()
            await asyncio.gather(activity, return_exceptions=True)

    asyncio.run(exercise())


def test_campaign_one_pending_readback_window_is_frozen():
    from ergora.campaigns.records import FIXED_TASK_LOCATOR, validate_plan

    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=7, candidate_sha='b' * 40, operation_id='check', pending=True,
                  job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    task = {'task_id': 'wait', 'depends_on': [], 'source': source, 'readback': {'due_at': 99, 'deadline_at': 100}}
    plan = {'schema_version': 1, 'goal': 'Bound one read', 'acceptance': 'Read original evidence',
            'baseline_commit': 'c' * 40, 'evidence_format': 'fixed-check', 'limits': {'expires_at': 100}, 'tasks': [task]}
    validate_plan(plan)
    with pytest.raises(ValueError, match='one original readback window'):
        validate_plan({**plan, 'tasks': [task, {**task, 'task_id': 'other'}]})
    with pytest.raises(ValueError, match='original expiry'):
        validate_plan({**plan, 'limits': {'expires_at': 99}})
    with pytest.raises(ValueError, match='one original readback window'):
        validate_plan({**plan, 'tasks': [{**task, 'readback': {'due_at': 100, 'deadline_at': 100}}]})
    pinned = {key: value for key, value in source.items() if key != 'pending'}
    pinned.update(receipt_sha256='d' * 64, fixed_results_sha256='e' * 64)
    with pytest.raises(ValueError, match='explicitly pending'):
        validate_plan({**plan, 'tasks': [{**task, 'source': pinned}]})
    recipient = {'session_id': 'root', 'parent_run_id': 'parent', 'intent_id': 'next',
                 'prompt': 'Use the original evidence', 'timeout_seconds': 60}
    validate_plan({**plan, 'tasks': [{**task, 'recipient': recipient}]})
    with pytest.raises(ValueError, match='requires the selected common fixed-check wake'):
        validate_plan({**plan, 'tasks': [{**task, 'recipient': recipient, 'recover_fixed_check_receipt': True}]})
    with pytest.raises(ValueError, match='selected original timed readback'):
        validate_plan({**plan, 'tasks': [{key: value for key, value in task.items() if key != 'readback'} | {'recipient': recipient}]})
    for change in ({'timeout_seconds': True}, {'intent_id': '../other'}, {'prompt': ' '}):
        with pytest.raises(ValueError, match='exact session, parent, intent, prompt and bounded timeout'):
            validate_plan({**plan, 'tasks': [{**task, 'recipient': {**recipient, **change}}]})


def test_campaign_assignment_binds_one_generation_and_two_explicit_tasks():
    from copy import deepcopy

    from ergora.campaigns.records import FIXED_TASK_LOCATOR, assignment_intent, validate_plan

    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=7, candidate_sha='b' * 40, operation_id='check', pending=True,
                  job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    recipient = {'session_id': 'first', 'parent_run_id': 'first', 'intent_id': 'result',
                 'prompt': 'Read the result', 'timeout_seconds': 60}
    waiting = {'task_id': 'wait', 'depends_on': [], 'source': source, 'recipient': recipient,
               'readback': {'due_at': 99, 'deadline_at': 100}}
    independent = {'task_id': 'next', 'recipient': {**recipient, 'session_id': 'second',
                   'parent_run_id': 'second', 'intent_id': 'independent', 'timeout_seconds': 10}}
    assignee = {'role': 'performance-analyst', 'generation': 3}
    plan = {'schema_version': 1, 'goal': 'Hold the original Job', 'acceptance': 'Do independent work',
            'baseline_commit': 'c' * 40, 'evidence_format': 'fixed-check', 'limits': {'expires_at': 100},
            'tasks': [waiting], 'assignment': {'assignee': assignee, 'waiting_task_id': 'wait', 'next_task': independent}}
    validate_plan(plan)
    successor = {'parent_task_id': 'followup', 'obligation_id': 'review', 'scope': 'original review'}
    bound = deepcopy(plan)
    bound['assignment']['next_task']['successor'] = successor
    with pytest.raises(ValueError, match='declared acceptance obligation'):
        validate_plan(bound)
    bound['acceptance_contracts'] = [{
        'parent_task_id': 'followup', 'contract_revision': 1, 'authority_version': 4,
        'authorized_deciders': ['orchestrator'], 'declared_obligations': ['review'],
        'allow_negative_work_unit_closure': True, 'allow_legitimate_negative_closure': False,
    }]
    validate_plan(bound)
    original = assignment_intent({'workflow_id': 'original', 'plan': plan}, 'run', {'task_id': 'wait'})
    assert original['task_id'] == 'next' and original['source']['waiting_task_id'] == 'wait'
    assert original['expires_at'] == plan['limits']['expires_at']
    for key, values, message in (
        ('assignment', {'waiting_task_id': 'missing'}, 'original selected waiting task'),
        ('assignee', {'generation': True}, 'permission generation'),
        ('next_task', {'task_id': 'wait'}, 'distinct independent task ID'),
        ('recipient', {'session_id': 'first'}, 'separately selected native session'),
        ('recipient', {'timeout_seconds': 0}, 'bounded timeout'),
    ):
        changed = deepcopy(plan)
        node = {'assignment': changed['assignment'], 'assignee': changed['assignment']['assignee'],
                'next_task': changed['assignment']['next_task'],
                'recipient': changed['assignment']['next_task']['recipient']}[key]
        node.update(values)
        with pytest.raises(ValueError, match=message):
            validate_plan(changed)


def test_campaign_assignment_rejects_two_registrations_for_one_native_thread():
    from ergora.campaigns.records import require_assignment_bindings

    role = 'performance-analyst'
    first = {'role': role, 'native_id': '00000000-0000-4000-8000-000000000001',
             'context_digest': 'a'*64, 'payload_sha256': 'b'*64, 'source_executable': '/source',
             'payload_executable': '/payload', 'device': 1, 'inode': 2, 'size': 3}
    second = {**first, 'native_id': '00000000-0000-4000-8000-000000000002'}
    require_assignment_bindings(first, second, role)
    with pytest.raises(ValueError, match='distinct native threads'):
        require_assignment_bindings(first, {**first, 'context_digest': 'c'*64}, role)
    with pytest.raises(ValueError, match='one frozen assignee'):
        require_assignment_bindings(first, {**second, 'role': 'reviewer'}, role)


@pytest.mark.parametrize('decision', ['missing', 'changed', 'accepted'])
def test_campaign_training_assignment_dispatch_uses_one_original_pending_proof(registration, tmp_path, monkeypatch,
                                                                        decision):
    from ergora.campaigns.records import assignment_intent, identity, require_training_assignment_wait, validate_plan

    state, definition = registration
    registrations.register(state, definition, 0)
    projects.bind(state, 'demo', 'scheduler', {'tool': 'temporal', 'address': 'localhost:1',
                                             'namespace': 'default', 'task_queue': 'research'}, 1)
    project = state.project('demo')
    expiry = int(time.time()) + 60
    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha', 'run_id': 'original-run',
               'job_id': 'local-perf-alpha', 'native_request_sha256': 'a' * 64, 'attempt_sha256': 'b' * 64}
    first = {'session_id': 'first', 'parent_run_id': 'first', 'intent_id': 'result',
             'prompt': 'Read the result', 'timeout_seconds': 20}
    independent = {'task_id': 'next', 'recipient': {**first, 'session_id': 'second', 'parent_run_id': 'second',
                                                  'intent_id': 'independent'}}
    assignee = {'role': 'performance-analyst', 'generation': 2}
    task = {'task_id': 'wait', 'depends_on': [], 'recipient': first,
            'source': {'kind': 'training_full_result', 'locator': locator, 'wait_for_live': True},
            'readback': {'due_at': expiry - 20, 'deadline_at': expiry}}
    path = tmp_path / 'plan.json'
    digest = plan_file(path, expiry, tasks=[task], assignment={'assignee': assignee, 'waiting_task_id': 'wait',
                                                               'next_task': independent})
    plan = json.loads(path.read_bytes())
    with pytest.raises(ValueError, match='managed full-result live wait'):
        validate_plan({**plan, 'tasks': [{**task, 'source': {key: value for key, value in task['source'].items()
                                                           if key != 'wait_for_live'}}]})
    binding = {'role': assignee['role'], 'native_id': '00000000-0000-4000-8000-000000000001',
               'context_digest': 'a'*64, 'payload_sha256': 'b'*64, 'source_executable': '/source',
               'payload_executable': '/payload', 'device': 1, 'inode': 2, 'size': 3}
    bindings = {'recipient_binding': binding,
                'assignment_binding': {**binding, 'native_id': '00000000-0000-4000-8000-000000000002'}}
    monkeypatch.setattr(application, '_freeze_recipients', lambda *_: bindings)
    checked = []
    receipt = {'status': 'verified_pending', 'project': 'demo', 'project_revision': project['revision'],
               'registration_sha256': project['registration']['sha256'], 'locator': locator,
               'launch_sha256': 'c' * 64, 'acknowledgement_sha256': 'd' * 64}
    starts = []
    run_id = '00000000-0000-4000-8000-000000000003'

    async def verify_pending(_, __, opening, original_task):
        assert original_task == task
        checked.append(opening)
        if decision == 'missing':
            raise ValueError('Original attempt has no acknowledged executor')
        if decision == 'changed' and len(checked) == 2:
            return {**receipt, 'acknowledgement_sha256': 'e' * 64}
        return receipt

    async def connect(opening):
        assert opening['training_wait'] == receipt
        return object()

    async def start(_, opening, attempt):
        assert attempt['opening_sha256'] == identity(opening)
        assert opening['training_wait'] == receipt
        assert assignment_intent(opening, run_id)['source']['waiting_receipt_sha256'] == identity(receipt)
        starts.append(attempt)
        return run_id

    async def original(_, output, opening, attempt, acknowledged, **_options):
        assert opening['training_wait'] == receipt and acknowledged == run_id and attempt == starts[0]
        return {**output, 'run_id': run_id, 'remote_status': 'original_observed'}

    runtime = SimpleNamespace(RPC_SECONDS=2, RPCError=RuntimeError, connect=connect, start=start)
    monkeypatch.setattr(application, '_temporal', lambda: runtime)
    monkeypatch.setattr(application, '_read_training_assignment_wait', verify_pending)
    monkeypatch.setattr(application, '_read_original', original)

    async def create():
        return await application.create(state, 'demo', 'training', path, project['revision'], digest, confirm=True)

    async def preview():
        return await application.preview(State(state.root, read_only=True), 'demo', 'training', path,
                                         project['revision'], digest)

    directory = state.root / 'campaigns' / 'demo' / 'training'
    before = files(state.root)
    if decision == 'missing':
        with pytest.raises(ValueError, match='no acknowledged executor'):
            asyncio.run(preview())
    else:
        shown = asyncio.run(preview())
        assert shown['mode'] == 'codex_recipient' and shown['training_wait'] == receipt
        assert {name: shown[name] for name in bindings} == bindings
        assert shown['execution_authorized'] is False and 'recipient_execution_authorized' not in shown
    assert len(checked) == 1 and not starts and not directory.exists() and files(state.root) == before
    checked.clear()
    if decision == 'missing':
        with pytest.raises(ValueError, match='no acknowledged executor'):
            asyncio.run(create())
        assert len(checked) == 1 and not directory.exists() and not starts
    elif decision == 'changed':
        with pytest.raises(ValueError, match='pending training proof changed'):
            asyncio.run(create())
        assert len(checked) == 2 and not (directory / 'start-attempt.json').exists() and not starts
    else:
        assert asyncio.run(create())['status'] == 'created'
        assert asyncio.run(create())['status'] == 'observed'
        before = files(state.root)
        shown = asyncio.run(preview())
        assert shown['next_action'] == 'read_original_status' and shown['run_id'] == run_id
        assert shown['original_recipient_authorized'] is True and shown['execution_authorized'] is False
        assert {'recipient_execution_authorized', 'training_wait'}.isdisjoint(shown)
        assert files(state.root) == before
        assert len(checked) == 2 and len(starts) == 1
        opening = json.loads((directory / 'start-intent.json').read_bytes())
        assert opening['training_wait'] == receipt
        for changed in ({'locator': {**locator, 'attempt_sha256': '0' * 64}}, {'project_revision': True},
                        {'launch_sha256': '../foreign'}, {'status': 'succeeded'}):
            with pytest.raises(ValueError, match='exact original pending attempt'):
                require_training_assignment_wait(opening, {**receipt, **changed})


@pytest.mark.parametrize('fault', ['none', 'missing-start', 'other-memo', 'changed-wait'])
def test_training_assignment_history_requires_the_exact_original_started_event(fault):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns import records, workflow

    pending = {'status': 'verified_pending', 'project': 'original', 'project_revision': 1,
               'registration_sha256': 'a'*64, 'locator': {'experiment_id': 'alpha'},
               'launch_sha256': 'b'*64, 'acknowledgement_sha256': 'c'*64}
    task = {'task_id': 'wait', 'source': {'kind': 'training_full_result', 'wait_for_live': True,
                                        'locator': pending['locator']},
            'readback': {'due_at': 10, 'deadline_at': 20}, 'recipient': {}}
    plan = {'limits': {'expires_at': 30}, 'tasks': [task],
            'assignment': {'waiting_task_id': 'wait', 'next_task': {'task_id': 'independent'}}}
    opening = {'project': 'original', 'project_revision': 1, 'registration': {'sha256': 'a'*64},
               'workflow_id': 'campaign-original', 'task_queue': 'queue-original', 'scheduler': {'namespace': 'default'},
               'plan': plan, 'training_wait': pending}
    run_id = 'original-run'
    attempt = records.attempt_document(opening, 'original-attempt')
    converter = DataConverter.default

    async def exercise():
        started = HistoryEvent(event_id=1, event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED)
        attributes = started.workflow_execution_started_event_attributes
        attributes.workflow_type.name = records.WORKFLOW_TYPE
        attributes.task_queue.name = opening['task_queue']
        attributes.first_execution_run_id = attributes.original_execution_run_id = run_id
        attributes.attempt = 1
        snapshot = {**opening, 'training_wait': {**pending, 'launch_sha256': 'd'*64}} if fault == 'changed-wait' else opening
        attributes.input.payloads.extend(await converter.encode([snapshot]))
        for key, value in workflow.memo(opening, attempt).items():
            selected = 'e'*64 if fault == 'other-memo' and key == records.ATTEMPT_MEMO else value
            attributes.memo.fields[key].CopyFrom((await converter.encode([selected]))[0])

        intent = records.assignment_intent(opening, run_id)
        scheduled = HistoryEvent(event_id=3, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED)
        activity = scheduled.activity_task_scheduled_event_attributes
        activity.activity_type.name = records.RECIPIENT_ACTIVITY
        activity.task_queue.name = opening['task_queue']
        activity.activity_id = intent['wake_id']
        activity.retry_policy.maximum_attempts = 1
        activity.input.payloads.extend(await converter.encode([intent]))

        async def history(**_):
            if fault != 'missing-start':
                yield started
            yield scheduled

        client = SimpleNamespace(namespace='default', data_converter=converter)
        handle = SimpleNamespace(id=opening['workflow_id'], run_id=run_id, fetch_history_events=history)
        updates, _, _, _, _, assignment = await workflow.read_task_history(client, handle, opening, (),
                                                                              start_attempt=attempt)
        assert not updates
        if fault == 'none':
            assert assignment['intent'] == intent and assignment['training_wait_started_event_id'] == 1
            assert 'waiting_completed_event_id' not in assignment
        else:
            assert assignment['status'] == 'contradictory' and 'intent' not in assignment

    asyncio.run(exercise())


@pytest.mark.parametrize('history', ('absent', 'contradictory', 'different', 'exact'))
def test_assignment_recipient_requires_its_original_wait_and_schedule_before_reservation(monkeypatch, history):
    pytest.importorskip('temporalio')
    from ergora.campaigns import recipient

    first = {'task_id': 'waiting', 'source': {'pending': True}, 'readback': {}, 'recipient': {}}
    next_task = {'task_id': 'independent'}
    opening = {'plan': {'tasks': [first], 'assignment': {'next_task': next_task}}}
    intent = {'source': {}, 'task_id': 'independent', 'wake_id': 'codex-assignment:original'}
    wait = {'intent': {'task_id': 'waiting'}, 'attempt': {'update_id': 'original-wait'}}
    delivered = []
    files = object()

    def saved_wait(selected, original_opening, start, run_id):
        assert (selected, original_opening, start, run_id) == (files, opening, 'attempt', 'run')
        return wait

    async def read_history(commands, *, independent):
        assert independent and commands == (wait,)
        return {'absent': None, 'contradictory': {'status': 'contradictory'},
                'different': {'intent': {**intent, 'wake_id': 'codex-assignment:another'}},
                'exact': {'intent': intent, 'status': 'scheduled'}}[history]

    worker = recipient.CodexRecipient(files, opening, 'attempt', 'run', read_wake_history=read_history)
    monkeypatch.setattr(recipient, 'assignment_wait', saved_wait)
    monkeypatch.setattr(worker, '_deliver', delivered.append)
    if history == 'exact':
        asyncio.run(worker._deliver_verified(intent))
        assert delivered == [intent]
    else:
        with pytest.raises(ValueError, match='lacks its verified original waiting Update and schedule'):
            asyncio.run(worker._deliver_verified(intent))
        assert not delivered


@pytest.mark.parametrize('kind', ['scheduled', 'started', 'completed', 'lost', 'changed', 'duplicate', 'untimed', 'skewed',
                                 'unstarted', 'foreign-terminal', 'out-of-order', 'duplicate-terminal',
                                 'negative-reuses-start-id', 'wrong-schedule-type', 'wrong-started-type',
                                 'wrong-completion-type', 'start-reuses-schedule-id', 'completion-reuses-start-id',
                                 'foreign-start-schedule', 'foreign-completion-schedule',
                                 'negative-wrong-type', 'negative-foreign-schedule', 'negative-failed',
                                 'negative-failed-before-start', 'negative-canceled', 'negative-untimed'])
def test_recipient_history_retains_the_original_wake_and_unknown_delivery(kind):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns.records import RECIPIENT_ACTIVITY
    from ergora.campaigns.workflow import _read_recipient_history

    async def exercise():
        converter = DataConverter.default
        intent = {'wake_id': 'codex-recipient:fixed-controlled-intent'}
        ready = HistoryEvent(event_id=18)
        schedule = HistoryEvent(event_id=22, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED)
        attrs = schedule.activity_task_scheduled_event_attributes
        attrs.activity_id = intent['wake_id']
        attrs.activity_type.name = RECIPIENT_ACTIVITY
        attrs.task_queue.name = 'original-queue'
        attrs.retry_policy.maximum_attempts = 1
        values = {**intent, 'changed': True} if kind == 'changed' else intent
        attrs.input.payloads.extend(await converter.encode([values]))
        started = HistoryEvent(event_id=23, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED)
        started.activity_task_started_event_attributes.scheduled_event_id = 22
        started.activity_task_started_event_attributes.attempt = 1
        ending = HistoryEvent(event_id=24, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED)
        if kind != 'untimed':
            ready.event_time.seconds = 4
            ready.event_time.nanos = 90
            schedule.event_time.seconds = 5
            schedule.event_time.nanos = 100
            started.event_time.seconds = 4 if kind == 'skewed' else 5
            started.event_time.nanos = 120
            ending.event_time.seconds = 6
            ending.event_time.nanos = 140
        unknown_delivery = kind in ('lost', 'unstarted', 'foreign-terminal', 'out-of-order', 'duplicate-terminal',
                                    'negative-reuses-start-id', 'negative-wrong-type', 'negative-foreign-schedule',
                                    'negative-failed', 'negative-failed-before-start', 'negative-canceled',
                                    'negative-untimed')
        if unknown_delivery:
            terminal_kind = {'negative-failed': 'failed', 'negative-failed-before-start': 'failed',
                             'negative-canceled': 'canceled'}.get(kind, 'timed_out')
            ending.event_type = EventType.Value('EVENT_TYPE_ACTIVITY_TASK_' + terminal_kind.upper())
            terminal = getattr(ending, f'activity_task_{terminal_kind}_event_attributes')
            terminal.scheduled_event_id = 99 if kind == 'negative-foreign-schedule' else 22
            terminal.started_event_id = {
                'unstarted': 0, 'foreign-terminal': 19, 'duplicate-terminal': 0,
                'negative-failed-before-start': 0}.get(kind, 23)
            if kind == 'negative-wrong-type':
                ending.event_type = EventType.EVENT_TYPE_TIMER_FIRED
            elif kind == 'negative-untimed':
                ending.ClearField('event_time')
        elif kind == 'duplicate':
            ending.event_type = EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED
            ending.activity_task_scheduled_event_attributes.CopyFrom(attrs)
        else:
            completed = ending.activity_task_completed_event_attributes
            completed.scheduled_event_id = 22
            completed.started_event_id = 23
            completed.result.payloads.extend(await converter.encode([{'status': 'observed', 'native_run_id': 'original'}]))
        wrong_types = {'wrong-schedule-type': schedule, 'wrong-started-type': started, 'wrong-completion-type': ending}
        if kind in wrong_types:
            wrong_types[kind].event_type = EventType.EVENT_TYPE_TIMER_FIRED
        if kind == 'start-reuses-schedule-id':
            started.event_id = schedule.event_id
            completed.started_event_id = started.event_id
        elif kind in ('completion-reuses-start-id', 'negative-reuses-start-id'):
            ending.event_id = started.event_id
        elif kind == 'foreign-start-schedule':
            started.activity_task_started_event_attributes.scheduled_event_id = 99
        elif kind == 'foreign-completion-schedule':
            completed.scheduled_event_id = 99
        events = {
            'scheduled': [schedule], 'started': [schedule, started],
            'unstarted': [schedule, ending], 'negative-failed-before-start': [schedule, ending],
            'out-of-order': [schedule, ending, started],
            'duplicate-terminal': [schedule, ending, ending],
        }.get(kind, [schedule, started, ending])
        args = (converter, events, {'task_queue': 'original-queue'}, intent, ready)
        refusals = {'changed': 'original wake intent', 'duplicate': 'second delivery',
                    'wrong-schedule-type': 'original wake intent', 'wrong-started-type': 'original attempt',
                    'wrong-completion-type': 'original start', 'start-reuses-schedule-id': 'original attempt',
                    'completion-reuses-start-id': 'original start', 'foreign-start-schedule': 'original attempt',
                    'foreign-completion-schedule': 'original start'}
        if kind in refusals:
            with pytest.raises(ValueError, match=refusals[kind]):
                await _read_recipient_history(*args)
        else:
            result = await _read_recipient_history(*args, check_pending=True)
            assert result['intent'] == intent and result['scheduled_event_id'] == 22
            pending = kind in ('scheduled', 'started')
            assert ('_verified_pending_activity' in result) is pending
            assert '_verified_pending_activity' not in await _read_recipient_history(*args)
            if pending:
                assert result['status'] == ('scheduled' if kind == 'scheduled' else 'unknown')
                assert 'completed_event_id' not in result and 'terminal_status' not in result and 'outcome' not in result
                return
            uncorroborated = ('foreign-terminal', 'out-of-order', 'duplicate-terminal', 'negative-reuses-start-id',
                              'negative-wrong-type', 'negative-foreign-schedule', 'negative-failed-before-start')
            if kind in uncorroborated:
                assert 'completed_event_id' not in result
            else:
                assert result['completed_event_id'] == ending.event_id
            if unknown_delivery and kind not in uncorroborated:
                assert result['terminal_status'] == ('cancelled' if terminal_kind == 'canceled' else terminal_kind)
            else:
                assert 'terminal_status' not in result
            assert result['status'] == ('unknown' if unknown_delivery else 'observed')
            timing = result['timing']
            assert timing['clock'] == 'temporal_history'
            assert timing['intervals_ns']['scheduled_to_worker_started'] == (
                None if kind in ('untimed', 'skewed', 'unstarted', 'duplicate-terminal',
                                 'negative-failed-before-start') else 20)
            assert timing['intervals_ns']['ready_to_scheduled'] == (None if kind == 'untimed' else 1_000_000_010)
            if kind in (*uncorroborated, 'unstarted', 'negative-untimed'):
                assert timing['intervals_ns']['worker_started_to_delivery_terminal'] is None
                assert ('delivery_terminal' in timing['events']) is (kind == 'unstarted')
            elif unknown_delivery:
                assert timing['events']['delivery_terminal']['event_id'] == ending.event_id
            if kind != 'untimed':
                assert timing['events']['scheduled'] == {'event_id': 22, 'seconds': 5, 'nanos': 100}
            else:
                assert not timing['events']

    asyncio.run(exercise())


def test_pending_wake_observation_refuses_stop_close_cancel_and_conflicting_terminal():
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent

    from ergora.campaigns.workflow import STOP_UPDATE, _wake_is_closing

    schedule = HistoryEvent(event_id=12, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED)
    started = HistoryEvent(event_id=13, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED)
    started.activity_task_started_event_attributes.scheduled_event_id = 12
    wake = [schedule, started]
    accepted = HistoryEvent(event_id=14, event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED)
    accepted.workflow_execution_update_accepted_event_attributes.accepted_request.input.name = STOP_UPDATE
    assert _wake_is_closing(accepted, wake)
    cancel = HistoryEvent(event_id=14, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_CANCEL_REQUESTED)
    cancel.activity_task_cancel_requested_event_attributes.scheduled_event_id = 12
    assert _wake_is_closing(cancel, wake)
    assert _wake_is_closing(HistoryEvent(event_id=14, event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED), wake)
    inconsistent = HistoryEvent(event_id=14, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT)
    inconsistent.activity_task_timed_out_event_attributes.scheduled_event_id = 999
    inconsistent.activity_task_timed_out_event_attributes.started_event_id = 13
    assert _wake_is_closing(inconsistent, wake)
    inconsistent.activity_task_timed_out_event_attributes.started_event_id = 999
    assert not _wake_is_closing(inconsistent, wake)


def test_recipient_gate_obeys_the_same_native_cutoff_during_campaign_lock_contention(tmp_path, monkeypatch):
    from ergora.campaigns.recipient_gate import RecipientBlocked, RecipientGate
    from ergora.runtime import budget_clock
    from ergora.storage.state import file_lock

    lock = tmp_path / 'campaign.lock'
    gate = RecipientGate.__new__(RecipientGate)
    gate.files = SimpleNamespace(lock=lock)
    monkeypatch.setattr(gate, 'blocker', lambda: None)
    monkeypatch.setattr(gate, 'remaining', lambda: 120)
    saved_clock = {'original': True}
    for partial in ({'native_clock': saved_clock}, {'native_timeout': 1}):
        with pytest.raises(ValueError, match='clock and timeout must be supplied together'):
            gate.require_open(**partial)
    allowances = iter((0.5, 0))

    def original_remaining(clock, timeout):
        assert clock is saved_clock and timeout == 1
        return next(allowances)

    monkeypatch.setattr(budget_clock, 'remaining', original_remaining)
    with (
        file_lock(lock, blocking=False),
        pytest.raises(RecipientBlocked, match='native_turn_expired'),
        gate.admission(native_clock=saved_clock, native_timeout=1),
    ):
        pytest.fail('A contended launch cannot enter after its native turn cutoff')


def test_assignment_launch_refuses_authority_changed_during_executable_preparation(tmp_path, monkeypatch):
    import fcntl
    from contextlib import contextmanager

    from ergora.campaigns import recipient_gate
    from ergora.runtime import budget_clock
    from ergora.storage.state import file_lock

    home = tmp_path
    storage = home / 'runs'
    storage.mkdir()
    folder = storage / 'original.session-turn'
    owner = {'pid': os.getpid(), 'boot_id': 'test-boot', 'start_ticks': '1'}
    executable = home / 'inert-file'
    executable.write_bytes(b'ordinary data for the inert launch hook')
    details = executable.stat()
    state = SimpleNamespace(root=home)
    gate = recipient_gate.RecipientGate.__new__(recipient_gate.RecipientGate)
    gate.binding = {'role': 'performance-analyst', 'native_id': 'original-thread', 'context_digest': 'original-context',
                    'source_executable': str(executable), 'payload_executable': str(executable),
                    'device': details.st_dev, 'inode': details.st_ino}
    role = gate.binding['role']
    gate.opening = {'project_revision': 10, 'plan': {'assignment': {'assignee': {'role': role, 'generation': 7},
                                                                  'next_task': {'task_id': 'assigned'}}}}
    gate.declaration = {'session_id': 'old-session', 'parent_run_id': 'parent', 'intent_id': 'old-intent',
                        'prompt': 'use original result', 'timeout_seconds': 30}
    gate.reference = {'campaign': 'original-campaign'}
    gate.attempt = {'native_run_id': 'original'}
    gate.files = SimpleNamespace(lock=home / 'campaign.lock')
    request = {'session': {'id': gate.declaration['session_id']}, 'native_id': gate.binding['native_id'],
               'context_digest': gate.binding['context_digest'], 'submitted': gate.submission(),
               'clock': budget_clock.authorize(30), 'timeout': 30}
    saved = {'request_sha256': recipient_gate.native_sources.sha(request), 'role': role}
    recorded = {'request_sha256': saved['request_sha256'], 'identity': owner}
    generations = []
    current = 7
    effects = []

    def project(actual_state, opening):
        assert actual_state is state and opening is gate.opening
        generations.append(current)
        return {'revision': 10, 'native_authority_revisions': {role: current}}

    @contextmanager
    def prepare_payload(clock, timeout):
        nonlocal current
        assert clock is request['clock'] and timeout == request['timeout']
        current = 8
        with executable.open('rb') as data:
            yield data.fileno()

    def inert_exec(*args):
        effects.append(args)
        pytest.fail('A stale assignment reached the inert launch hook')

    monkeypatch.setattr(recipient_gate, 'State', lambda root, *, read_only: state)
    monkeypatch.setattr(recipient_gate.native_sources, 'record', lambda *args: saved)
    monkeypatch.setattr(recipient_gate.native_sources, 'turn_folder', lambda *args: folder)
    monkeypatch.setattr(recipient_gate.native_sources, 'packet', lambda path, *args: request if path == folder else recorded)
    monkeypatch.setattr(recipient_gate.processes, 'identity', lambda pid: owner)
    monkeypatch.setattr(recipient_gate.RecipientGate, 'load', lambda *args: gate)
    monkeypatch.setattr(recipient_gate, 'require_check_project', project)
    monkeypatch.setattr(gate, 'leased_payload', prepare_payload)
    monkeypatch.setattr(gate, 'blocker', lambda: None)
    monkeypatch.setattr(fcntl, 'fcntl', lambda fd, command: fcntl.F_RDLCK)
    monkeypatch.setattr(os, 'execve', inert_exec)
    monkeypatch.setattr(os, 'supports_fd', os.supports_fd | {inert_exec})
    with (
        file_lock(storage / 'old-session.session.lock', blocking=False) as lock,
        pytest.raises(ValueError, match='permission generation changed'),
    ):
        recipient_gate._exec(str(home), 'demo', 'original', lock.fileno(),
                             [str(executable), 'resume', request['native_id'], '-'])
    assert generations == [7, 8] and effects == []


def test_recipient_write_open_breaks_the_lease_and_kills_its_original_gate(tmp_path):
    import select

    installed = tmp_path / 'codex'
    approved = b'approved original executable bytes'
    installed.write_bytes(approved)
    metadata = installed.stat()
    binding = {'payload_sha256': hashlib.sha256(approved).hexdigest(), 'payload_executable': str(installed),
               'device': metadata.st_dev, 'inode': metadata.st_ino, 'size': len(approved)}
    helper = '''
import json, sys
from ergora.campaigns.recipient_gate import RecipientGate
gate = RecipientGate.__new__(RecipientGate)
gate.binding = json.loads(sys.argv[1])
gate.require_open = lambda **kwargs: None
with gate.leased_payload({}, 1):
    print('leased exact bytes', flush=True)
    sys.stdin.read()
'''
    child = subprocess.Popen([sys.executable, '-P', '-c', helper, json.dumps(binding)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert select.select([child.stdout], [], [], 10)[0] and child.stdout.readline() == b'leased exact bytes\n'
        try:
            changed = os.open(installed, os.O_WRONLY | os.O_NONBLOCK)
        except BlockingIOError:
            pass
        else:
            os.close(changed)
        assert child.wait(timeout=10) == -signal.SIGKILL
        with installed.open('ab') as changed:
            changed.write(b'different same-inode bytes')
        assert installed.stat().st_ino == metadata.st_ino and installed.read_bytes() != approved
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)


@pytest.mark.parametrize('dispatch', ['unrecorded', 'incomplete'])
def test_recipient_status_retains_a_proven_blocker_and_separates_partial_publication(monkeypatch, dispatch):
    from ergora.agents import runs
    from ergora.campaigns import recipient_gate

    recipient = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'original'}
    native = runs.continuation_run_id(recipient['session_id'], recipient['intent_id'])
    intent = {'wake_id': 'original-wake'}
    saved = {'native_run_id': native, 'intent': intent}
    opening = {'plan': {'tasks': [{'recipient': recipient, 'readback': {}}]}}
    files = SimpleNamespace(project='demo', _read=lambda _: saved)
    monkeypatch.setattr(recipient_gate, 'RecipientGate', lambda *args: SimpleNamespace(intent=intent))
    monkeypatch.setattr(runs, 'continuation_receipt', lambda *args: {'run_id': native, 'dispatch': dispatch, 'run': None})
    prior = {'intent': intent, 'status': 'blocked', 'outcome': {'native_run_id': native, 'reason': 'session_slot_timeout'}}
    output = application._recipient_status(None, files, opening, {'started': True}, None,
                                           {'readback_completion': {'recipient': prior}})['recipient']
    assert output['native_receipt']['dispatch'] == dispatch
    if dispatch == 'unrecorded':
        assert output['status'] == 'blocked' and output['reason'] == 'session_slot_timeout'
    else:
        assert output['status'] == 'unknown' and 'reason' not in output


@pytest.mark.parametrize('case', (
    'scheduled', 'started', 'offline', 'terminal', 'workflow-closed', 'expired', 'local-stop', 'late-stop',
    'readback-mismatch', 'release-error', 'released', 'refused', 'a2-wrong-role', 'a2-history-conflict',
    'a2-unknown', 'a1-reserved', 'a1-incomplete', 'late-a1-claim', 'a1-unavailable', 'late-release', 'late-release-error',
    'frozen-generation', 'parent-thread', 'parent-not-stopped', 'payload-missing',
))
def test_campaign_release_advisory_requires_live_original_evidence(tmp_path, monkeypatch, case):
    from ergora.agents import native_sources, runs

    role = 'performance-analyst'
    wake = {'session_id': 'a1', 'parent_run_id': 'parent', 'intent_id': 'resume'}
    first = {'task_id': 'result', 'source': {'kind': 'training_full_result', 'wait_for_live': True},
             'readback': {}, 'recipient': wake}
    expiry = int(time.time()) + (-1 if case == 'expired' else 60)
    opening = {'plan': {'tasks': [first], 'limits': {'expires_at': expiry},
                        'assignment': {'next_task': {'task_id': 'a2'}}}}
    executable = tmp_path / 'approved-payload'
    executable.touch()
    payload = executable.stat()
    if case == 'payload-missing':
        executable.unlink()
    opening['recipient_binding'] = {'role': role, 'context_digest': 'original-context', 'native_id': 'original-thread',
                                    'payload_executable': str(executable), 'device': payload.st_dev,
                                    'inode': payload.st_ino, 'size': payload.st_size}
    claim = {'intent': {'wake_id': 'original-independent'}}
    assignment = {'waiting_task_id': 'result', 'claim': claim, 'slot_status': 'claimed', 'release': None,
                  'assignee': {'role': role, 'generation': 4}, 'history': {'intent': claim['intent'], 'status': 'unknown'},
                  'native_receipt': {'dispatch': 'accepted', 'run': {'status': 'running', 'role': role}}}
    if case == 'release-error':
        assignment['release_error'] = 'Scoped error'
    elif case == 'released':
        assignment.update(slot_status='released', release={'run_id': 'original-a2'})
    elif case == 'refused':
        assignment['refusal'] = {'reason': 'stopped'}
    elif case == 'a2-wrong-role':
        assignment['native_receipt']['run']['role'] = 'reviewer'
    elif case == 'a2-history-conflict':
        assignment['history'] = {'status': 'contradictory'}
    elif case == 'a2-unknown':
        assignment['native_receipt']['run']['status'] = 'unknown'
    late = ({**assignment, 'slot_status': 'released', 'release': {'run_id': 'original-a2'}}
            if case == 'late-release' else
            {**assignment, 'release_error': 'Refreshed read failed'} if case == 'late-release-error' else assignment)
    assignments = iter((assignment, late))
    monkeypatch.setattr(application, '_assignment_status', lambda *args, **kwargs: next(assignments))
    monkeypatch.setattr(application, 'require_check_project',
                        lambda *_: {'revision': 5, 'native_authority_revisions': {role: 5 if case == 'frozen-generation' else 4}})
    monkeypatch.setattr(native_sources, 'record', lambda *_: {'session': {'id': 'a1', 'ordinal': 2}})

    def parent(_, project, session, *, after, limit, verify_executable):
        assert (project, session, after, limit, verify_executable) == ('demo', 'a1', 2, 1, False)
        return {'role': role, 'latest_run': 'parent', 'can_continue': True, 'turns': [{
            'id': 'parent', 'role': role, 'execution_stopped': case != 'parent-not-stopped',
            'context_digest': 'original-context',
            'native_session': {'id': 'another-thread' if case == 'parent-thread' else 'original-thread'}}]}

    monkeypatch.setattr(runs, 'inspect_session', parent)

    source = {'status': 'available', 'observation_sha256': 'a' * 64}
    history = {'intent': {'run_id': 'original', 'source': source}, 'status': 'scheduled',
               'scheduled_event_id': 21, '_verified_pending_activity': True}
    if case == 'started':
        history.update(status='unknown', started_event_id=22)
    elif case == 'terminal':
        history.update(status='unknown', started_event_id=22, _verified_pending_activity=False)
    if case == 'readback-mismatch':
        source = {**source, 'observation_sha256': 'b' * 64}
    observed = {'_original_admission_open': case not in ('offline', 'workflow-closed'),
                'readback_completion': {'recipient': history},
                'stop': {'status': 'prepared' if case == 'local-stop' else 'not_recorded'},
                'tasks': {'result': {'readback_observation': source}}}
    reads = iter((None, {'pending': True} if case == 'late-a1-claim' else None))
    files = SimpleNamespace(project='demo', _read=lambda _: next(reads),
                            load_stop=lambda *_: ({'pending': True} if case == 'late-stop' else None, None, None))

    def original_receipt(_, project, session, parent, intent):
        assert (project, session, parent, intent) == ('demo', 'a1', 'parent', 'resume')
        if case == 'a1-unavailable':
            raise OSError('Scoped native receipt read failed')
        return {'dispatch': {'a1-reserved': 'reserved', 'a1-incomplete': 'incomplete'}.get(case, 'unrecorded')}

    monkeypatch.setattr(runs, 'continuation_receipt', original_receipt)
    response = application._recipient_status(None, files, opening, {'saved': True}, {'run_id': 'original'}, observed)
    assert response['assignment'].get('release_unobserved') is (True if case in ('scheduled', 'started') else None)
    assert '_original_admission_open' not in response
    assert '_verified_pending_activity' not in response['recipient']['history']


@pytest.mark.parametrize('parent_state', ['current', 'revoked', 'missing', 'consumed'])
def test_release_advisory_rechecks_current_chain_using_native_session_owner(native_session_case, monkeypatch, parent_state):
    state, _, config, runs = native_session_case
    role = 'implementer'
    project = state.project('demo')
    revision = project['revision']
    assignee = {'role': role, 'generation': projects.native_authority_revision(project, role)}
    parent = runs.run_agent(state, 'demo', role, 'Seed original advisory recipient', timeout=10,
                            expected_revision=revision, session_intent='advisory-parent', codex_config=config)
    assert parent['status'] == 'succeeded' and parent['execution_stopped'] is True
    selected = {'session_id': parent['id'], 'parent_run_id': parent['id'], 'intent_id': 'original-campaign-wake'}
    executable = Path(runs._read_session_context(state, parent)['inference']['executable'])
    payload = executable.stat()
    binding = {'role': role, 'native_id': parent['native_session']['id'], 'context_digest': parent['context_digest'],
               'payload_executable': str(executable), 'device': payload.st_dev, 'inode': payload.st_ino, 'size': payload.st_size}
    if parent_state == 'revoked':
        projects.bind(state, 'demo', role, {**project['bindings'][role], 'reasoning_effort': 'high'}, revision)
    elif parent_state == 'missing':
        with state.connect() as db:
            db.execute('DELETE FROM agent_runs WHERE project=? AND id=?', ('demo', parent['id']))
    elif parent_state == 'consumed':
        later = runs.continue_session(state, 'demo', parent['id'], parent['id'], 'Another original continuation',
                                      expected_revision=revision, intent_id='already-consumed', timeout=10)
        assert later['status'] == 'succeeded'
    assert runs.continuation_receipt(state, 'demo', **selected)['dispatch'] == 'unrecorded'

    original_digest = hashlib.file_digest
    payload_digests = []

    def observe_digest(stream, *args, **kwargs):
        if stream.name == str(executable):
            payload_digests.append(stream.name)
        return original_digest(stream, *args, **kwargs)

    monkeypatch.setattr(hashlib, 'file_digest', observe_digest)
    if parent_state == 'current':
        assert runs.inspect_session(state, 'demo', parent['id'], limit=1)['can_continue']
        assert payload_digests == [str(executable)]
        payload_digests.clear()

    claim = {'intent': {'wake_id': 'original-a2'}}
    assignment = {'waiting_task_id': 'result', 'claim': claim, 'slot_status': 'claimed', 'release': None,
                  'assignee': assignee, 'history': {'intent': claim['intent'], 'status': 'unknown'},
                  'native_receipt': {'dispatch': 'accepted', 'run': {'status': 'running', 'role': role}}}
    monkeypatch.setattr(application, '_assignment_status', lambda *_args, **_kwargs: assignment)
    monkeypatch.setattr(application, 'require_check_project', lambda *_: state.project('demo'))
    files = SimpleNamespace(project='demo', _read=lambda _: None, load_stop=lambda *_: (None, None, None))
    opening = {'plan': {'limits': {'expires_at': int(time.time()) + 60}}, 'recipient_binding': binding}
    source = {'status': 'available', 'observation_sha256': 'a' * 64}
    output = {'assignment': assignment, 'tasks': {'result': {'readback_observation': source}},
              'stop': {'status': 'not_recorded'}}
    original = {'intent': {'run_id': 'original', 'source': source}}
    observed = application._assignment_release_unobserved(state, files, opening, {'saved': True},
                                                           {'run_id': 'original'}, output, original, selected)
    assert observed is (parent_state == 'current')
    assert payload_digests == []


@pytest.mark.parametrize('independent', [False, True])
@pytest.mark.parametrize(('failure', 'dispatch', 'veto', 'status', 'reason'), [
    ('revoked', 'unrecorded', None, 'blocked', 'recipient_authority_revoked'),
    ('revoked', 'incomplete', None, 'unknown', None),
    ('revoked', 'accepted', None, 'unknown', None),
    ('revoked', 'unavailable', None, None, None),
    ('revoked', 'unrecorded', 'stopped', 'blocked', 'stopped'),
    ('revoked', 'unrecorded', 'expired', 'blocked', 'expired'),
    ('identity', 'unrecorded', None, None, None),
    ('io', 'unrecorded', None, None, None),
])
def test_campaign_recipient_reports_revocation_only_before_native_reservation(monkeypatch, failure, dispatch, veto,
                                                                           status, reason, independent):
    from contextlib import nullcontext

    pytest.importorskip('temporalio')
    from ergora.agents import runs
    from ergora.campaigns import recipient as delivery
    from ergora.campaigns.recipient_gate import assignment_refusal
    from ergora.campaigns.records import ASSIGNMENT_ATTEMPT, ASSIGNMENT_REFUSAL, identity

    selected = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'original',
                'prompt': 'Read the original result.', 'timeout_seconds': 20}
    intent = {'wake_id': 'original-wake'}
    opening = {'project_revision': 1, 'plan': {'tasks': [{'recipient': selected, 'readback': {},
                                                         'source': {'pending': True}}]}}
    if independent:
        intent['task_id'] = 'independent'
        opening['plan']['assignment'] = {'next_task': {'task_id': 'independent', 'recipient': selected}}
    attempt = {'intent': intent, 'native_run_id': 'original-run'}
    saved = {}

    def write(name, value, *, before_publish=None):
        if before_publish is not None:
            before_publish()
        saved[name] = value

    files = SimpleNamespace(home=None, project='demo', load=lambda: (opening, 'start', 'run'),
                            _read=saved.get, write=write)
    gate = SimpleNamespace(admission=nullcontext, require_open=lambda: None, require_authority=lambda _: None,
                           reference={}, blocker=lambda: veto)
    monkeypatch.setattr(delivery, 'verify_wake_intent', lambda *args: None)
    monkeypatch.setattr(delivery, 'State', lambda *args: None)
    monkeypatch.setattr(delivery, 'attempt_record', lambda *args: attempt)
    monkeypatch.setattr(delivery, 'RecipientGate', lambda *args, **kwargs: gate)
    monkeypatch.setattr(delivery.CodexRecipient, '_first_slot', lambda *args: {'status': 'controlled'})
    reads = iter(('unrecorded', dispatch))

    def read_receipt(*args):
        observed = next(reads)
        if observed == 'unavailable':
            raise OSError('Continuation read unavailable')
        return {'run_id': 'original-run', 'dispatch': observed}

    def refuse(*args, **kwargs):
        if failure == 'revoked':
            raise runs._SessionAuthorityRevoked('Original role generation changed')
        if failure == 'identity':
            raise ValueError('Original repository identity differs')
        raise OSError('Native continuation read unavailable')

    monkeypatch.setattr(runs, 'continuation_receipt', read_receipt)
    monkeypatch.setattr(runs, 'continue_session', refuse)
    activity = delivery.CodexRecipient(files, opening, 'start', 'run', read_wake_history=None)
    if status is None:
        error_type = ValueError if failure == 'identity' else OSError
        with pytest.raises(error_type) as error:
            activity._deliver(intent)
        assert type(error.value) is error_type
    else:
        observed = activity._deliver(intent)
        expected = {'status': status, 'native_run_id': 'original-run'}
        if reason is not None:
            expected['reason'] = reason
        assert observed == expected
    name = ASSIGNMENT_ATTEMPT if independent else 'recipient-attempt'
    expected = {name: attempt}
    if independent and status == 'blocked':
        expected[ASSIGNMENT_REFUSAL] = {'attempt_sha256': identity(attempt), 'reason': reason}
        assert assignment_refusal(files, attempt) == expected[ASSIGNMENT_REFUSAL]
    assert saved == expected


@pytest.mark.parametrize(('case', 'result_task'), [
    ('revoked', 'next'), ('revoked', 'wait'), ('stale-parent', 'next'), ('unrelated', 'next'),
    ('moved-repository', 'next'), ('missing-lock', 'next'), ('busy-lock', 'next'), ('partial-native', 'next'),
    ('different-native-id', 'next'), ('stop-during-proof', 'next'), ('expiry-during-proof', 'next'),
    ('stop-during-final-read', 'next'), ('expiry-during-final-read', 'next'),
])
def test_assignment_proves_preclaim_revocation_without_native_effects(registration, monkeypatch, case, result_task):
    from contextlib import nullcontext
    from uuid import uuid4

    pytest.importorskip('temporalio')
    from ergora.agents import runs
    from ergora.campaigns import recipient
    from ergora.campaigns.records import (
        ASSIGNMENT_ATTEMPT,
        ASSIGNMENT_REFUSAL,
        FIXED_TASK_LOCATOR,
        CampaignFiles,
        assignment_intent,
        attempt_document,
        check_intent,
        check_receipt,
        check_wake_source,
        identity,
        project_selection,
        result_document,
        stop_intent,
        update_attempt,
        wake_intent,
    )
    from ergora.storage.assets import inventory_tree
    from ergora.storage.state import file_lock

    state, definition = registration
    registered = registrations.register(state, definition, 0)
    scheduler = {'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'default', 'task_queue': 'test'}
    project = projects.bind(state, 'demo', 'scheduler', scheduler, registered['revision'])
    role = 'implementer'
    revision = project['revision']
    generation = projects.native_authority_revision(project, role)
    now = int(time.time())
    turns = {}
    bindings = {}
    declarations = {}
    context_path = Path(project['repo'])
    repo = context_path.stat()
    (state.root / 'runs').mkdir()
    for stage in ('wait', 'next'):
        session = f'{stage}-session'
        declared = {'session_id': session, 'parent_run_id': session, 'intent_id': f'{stage}-intent',
                    'prompt': f'Use original {stage} evidence', 'timeout_seconds': 20}
        declarations[stage] = declared
        context = {'project': 'demo', 'project_revision': revision, 'role': role, 'authority_revision': generation,
                   'repo': str(context_path), 'repo_identity': [repo.st_dev, repo.st_ino],
                   'requested_binding': projects.effective_configuration(project)['layers'][role]['binding']}
        folder = runs.native_sources.session_folder(state, session) / 'context'
        folder.mkdir(parents=True)
        (folder / 'context.json').write_bytes(runs.native_sources.encode(context))
        digest = inventory_tree(folder)[0]
        native = str(uuid4())
        turns[session] = {'id': session, 'kind': 'native-agent-run', 'session': {'id': session, 'ordinal': 0,
                          'parent_run': None}, 'context_digest': digest, 'execution_stopped': True,
                          'native_session': {'id': native}, 'role': role, 'request_sha256': 'd' * 64, 'status': 'succeeded'}
        bindings[stage] = {'role': role, 'native_id': native, 'context_digest': digest, 'source_executable': '/inert',
                           'payload_executable': '/inert', 'payload_sha256': 'e' * 64, 'device': 1, 'inode': 2, 'size': 3}
        (state.root / 'runs' / f'{session}.session.lock').touch()

    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=revision, candidate_sha='b' * 40, operation_id='check', pending=True,
                  job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    waiting_task = {'task_id': 'wait', 'depends_on': [], 'source': source, 'recipient': declarations['wait'],
                    'readback': {'due_at': now + 10, 'deadline_at': now + 30}, 'wake_on_observe': True}
    plan = {'schema_version': 1, 'goal': 'Original assignment', 'acceptance': 'Separate authorized work',
            'baseline_commit': 'a' * 40, 'evidence_format': 'receipts', 'limits': {'expires_at': now + 60},
            'tasks': [waiting_task], 'assignment': {'assignee': {'role': role, 'generation': generation},
                'waiting_task_id': 'wait', 'next_task': {'task_id': 'next', 'recipient': declarations['next']}}}
    owner = CampaignFiles(state.root, 'demo', 'preclaim-revocation')
    owner.ensure_directory()
    opening = application._opening(owner, revision, plan, 'f' * 64, project_selection(state, project, revision),
                                   {'recipient_binding': bindings['wait'], 'assignment_binding': bindings['next']})
    start = attempt_document(opening, str(uuid4()))
    run_id = str(uuid4())
    owner.write('start-intent', opening)
    owner.write('start-attempt', start)
    owner.write('start-result', result_document(opening, start, run_id))
    waiting = check_intent(opening, identity(start), run_id, 'wait', 'a' * 64, job={'status': 'attempted'})
    waiting = {'intent': waiting, 'attempt': update_attempt(waiting, 'ergora-campaign-check:' + str(uuid4()))}
    owner.write('wait-check-wait', waiting)
    if result_task == 'wait':
        result = {'status': 'succeeded', 'receipt_sha256': 'd' * 64, 'fixed_results_sha256': 'e' * 64,
                  'waiting_receipt_sha256': identity(check_receipt(waiting))}
        terminal = check_intent(opening, identity(start), run_id, 'wait', 'c' * 64, job=result)
        terminal = {'intent': terminal, 'attempt': update_attempt(terminal, 'ergora-campaign-check:' + str(uuid4()))}
        owner.write('check-wait', terminal)
        intent = wake_intent(opening, run_id, waiting_task,
                             check_wake_source(waiting_task, check_receipt(waiting), check_receipt(terminal)))
    else:
        intent = assignment_intent(opening, run_id, check_receipt(waiting))

    if case == 'unrelated':
        changed = projects.bind(state, 'demo', 'scheduler', {**scheduler, 'task_queue': 'changed'}, revision)
    else:
        changed = projects.bind(state, 'demo', role, {'tool': 'codex', 'model': 'gpt-6.1-sol',
                                                      'reasoning_effort': 'high'}, revision)
    assert changed['revision'] > revision
    assert (projects.native_authority_revision(changed, role) > generation) is (case != 'unrelated')
    if case == 'moved-repository':
        context_path.rename(context_path.with_name('original-repo'))
        context_path.mkdir()

    selected = declarations[result_task]
    native_id = runs.continuation_run_id(selected['session_id'], selected['intent_id'])
    session_lock = state.root / 'runs' / f"{selected['session_id']}.session.lock"
    if case == 'missing-lock':
        session_lock.unlink()

    def advance_fence():
        if case.startswith('stop-'):
            owner.write('stop-intent', stop_intent(opening, identity(start), run_id))
        else:
            delay = 61 * 10**9
            wall = time.time_ns()
            boot, ticks = runs.budget_clock._clock()
            monkeypatch.setattr(time, 'time_ns', lambda: wall + delay)
            monkeypatch.setattr(runs.budget_clock, '_clock', lambda: (boot, ticks + delay))

    dispatch_reads = []
    original_receipt = runs.continuation_receipt

    def read_dispatch(*selection):
        observed = original_receipt(*selection)
        dispatch_reads.append(observed['dispatch'])
        if len(dispatch_reads) == 3 and case.endswith('-final-read'):
            assert observed['run_id'] == native_id and observed['dispatch'] == 'unrecorded'
            advance_fence()
        return observed

    def stopped_turns(_state, project_id, session):
        assert _state.root == state.root and project_id == 'demo'
        parent = turns[session]
        if session != selected['session_id']:
            return [parent]
        if case == 'stale-parent':
            return [parent, {**parent, 'id': 'later-turn'}]
        if case == 'partial-native':
            runs.native_sources.turn_folder(state, native_id).mkdir()
        if case == 'different-native-id':
            return [{**parent, 'native_session': {'id': str(uuid4())}}]
        if case.endswith('-proof'):
            advance_fence()
        return [parent]

    monkeypatch.setattr(runs, '_session_turns', stopped_turns)
    monkeypatch.setattr(runs.native_sources, 'find_run', lambda _state, _project, ident: turns.get(ident))
    monkeypatch.setattr(runs, 'continue_session', lambda *args, **kwargs: pytest.fail('Native continuation attempted'))
    monkeypatch.setattr(runs, 'continuation_receipt', read_dispatch)
    delivery = recipient.CodexRecipient(owner, opening, start, run_id, read_wake_history=None)
    with (file_lock(session_lock, blocking=False) if case == 'busy-lock' else nullcontext()):
        reasons = {'revoked': 'recipient_authority_revoked', 'stop-during-proof': 'stopped',
                   'expiry-during-proof': 'expired', 'stop-during-final-read': 'stopped',
                   'expiry-during-final-read': 'expired'}
        if case in reasons:
            reason = reasons[case]
            assert delivery._deliver(intent) == {'status': 'blocked', 'native_run_id': native_id, 'reason': reason}
        else:
            with pytest.raises(ValueError, match='Project revision changed'):
                delivery._deliver(intent)
    if case.endswith('-final-read'):
        assert dispatch_reads == ['unrecorded'] * 3
    for record in (ASSIGNMENT_ATTEMPT, ASSIGNMENT_REFUSAL, 'recipient-attempt'):
        assert owner._read(record) is None
    assert runs.native_sources.turn_folder(state, native_id).is_dir() is (case == 'partial-native')
    if case == 'missing-lock':
        assert not session_lock.exists()


@pytest.mark.parametrize('contradiction', [False, True])
def test_assignment_status_reads_dependent_release_before_native_snapshot(monkeypatch, contradiction):
    from ergora.agents import runs
    from ergora.campaigns import recipient_gate
    from ergora.campaigns.records import ASSIGNMENT_ATTEMPT

    selected = {'session_id': 'next-session', 'intent_id': 'next-intent'}
    native_id = runs.continuation_run_id(selected['session_id'], selected['intent_id'])
    opening = {'plan': {'assignment': {'assignee': {'role': 'implementer', 'generation': 1},
                'waiting_task_id': 'wait', 'next_task': {'task_id': 'next', 'recipient': selected}}}}
    claim = {'native_run_id': native_id}
    release = {'run_id': native_id, 'request_sha256': 'd' * 64}
    resumed = {'slot_release': release}
    published = False

    def read_record(name):
        nonlocal published
        if name == ASSIGNMENT_ATTEMPT:
            return claim
        if name == 'recipient-attempt':
            published = True
            return resumed

    def read_native(_state, _gate):
        return {'dispatch': 'accepted', 'run': {'status': 'succeeded' if published else 'running',
                'execution_stopped': published, 'request_sha256': 'e' * 64 if contradiction else 'd' * 64}}

    monkeypatch.setattr(recipient_gate, 'RecipientGate', lambda *args: object())
    monkeypatch.setattr(runs, 'campaign_recipient_receipt', read_native)
    files = SimpleNamespace(_read=read_record)
    if contradiction:
        with pytest.raises(ValueError, match='release differs'):
            application._assignment_status(None, files, opening, {}, None)
    else:
        output = application._assignment_status(None, files, opening, {}, None)
        assert output['native_receipt']['run']['execution_stopped'] is True
        assert output['release'] == release and output['slot_status'] == 'released'


@pytest.mark.parametrize(('fence', 'wake_conflict', 'local', 'expected'), (
    ('stopped', True, False, 'unknown'),
    ('expired', True, False, 'unknown'),
    ('active', True, False, 'unknown'),
    ('stopped', False, False, 'blocked'),
    ('expired', False, False, 'blocked'),
    ('stopped', True, True, 'observed'),
))
def test_campaign_status_keeps_wake_conflict_separate_from_stop_and_native_receipt(
        tmp_path, monkeypatch, fence, wake_conflict, local, expected):
    pytest.importorskip('temporalio')
    from ergora.agents import runs
    from ergora.campaigns import recipient_gate, workflow

    run_id = 'original-run'
    state = SimpleNamespace(root=tmp_path)
    recipient = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'next'}
    task = {'task_id': 'result', 'source': {'kind': 'training_full_result'},
            'readback': {'due_at': 10, 'deadline_at': 80}, 'recipient': recipient}
    opening = {'plan': {'tasks': [task], 'limits': {'expires_at': 100}}}
    start, result = {'start': 'original-attempt'}, {'run_id': run_id}
    stop_receipt = {'decision': 'accepted', 'run_id': run_id}
    stops = ({'run_id': run_id}, {'update_id': 'original-stop'}, {'receipt': stop_receipt})
    stop_records = stops if fence == 'stopped' else (None, None, None)
    original_completion = {'task_id': 'result', 'scheduled_event_id': 11,
                           'recovery_history': {'completed_event_id': 21}}
    original_terminal = {'status': 'timed_out', 'terminal_event_id': 13}
    native_id = runs.continuation_run_id(recipient['session_id'], recipient['intent_id'])
    native_intent = {'wake_id': 'original-wake'}
    local_attempt = {'native_run_id': native_id, 'intent': native_intent} if local else None
    submitted = {'intent_id': recipient['intent_id']}
    native = {'run_id': native_id, 'dispatch': 'accepted', 'native_start': {'status': 'started'},
              'run': {'status': 'succeeded', 'execution_stopped': True,
                      'context_digest': 'original-context', 'submitted': submitted}}
    files = SimpleNamespace(project='demo', load=lambda: (opening, start, result),
                            load_stop=lambda *_: stop_records, load_checks=lambda *_: (run_id, []),
                            _read=lambda key: local_attempt if key == 'recipient-attempt' else None)
    handle = SimpleNamespace(run_id=run_id)

    async def connect(*_):
        return object()

    async def current(*_):
        return handle, SimpleNamespace(run_id=run_id, status=SimpleNamespace(name='COMPLETED')), None

    async def read_stop(*_):
        assert fence == 'stopped'
        return stop_receipt

    async def runtime_status(*_, **__):
        return {'workflow_state_status': 'unavailable'}

    async def read_task_history(*_):
        if wake_conflict:
            raise workflow.WakeHistoryConflict(ValueError('Wake History contradicts its original start'),
                                               ({}, original_completion, original_terminal, None))
        return {}, None, None, None, None, None

    runtime = SimpleNamespace(connect=connect, current=current, read_stop=read_stop, runtime_status=runtime_status,
                              read_task_history=read_task_history, RPC_SECONDS=1, RPCError=RuntimeError)
    monkeypatch.setattr(application, 'CampaignFiles', lambda *_: files)
    monkeypatch.setattr(application, 'verify_registration', lambda *_: None)
    monkeypatch.setattr(application, '_snapshot', lambda *_: {'run_id': run_id, 'attempt_sha256': 'original'})
    monkeypatch.setattr(application, '_temporal', lambda: runtime)
    monkeypatch.setattr(application, 'time', SimpleNamespace(time=lambda: 20 if fence == 'active' else 101))

    def verified_gate(*args):
        assert local and args == (files, opening, start, result, local_attempt)
        return SimpleNamespace(intent=native_intent, submission=lambda: submitted,
                               binding={'context_digest': 'original-context'})

    def native_receipt(*args):
        assert local and args == (state, 'demo', 'session', 'parent', 'next')
        return native

    monkeypatch.setattr(recipient_gate, 'RecipientGate', verified_gate)
    monkeypatch.setattr(runs, 'continuation_receipt', native_receipt)

    output = asyncio.run(application.status(state, 'demo', 'original', online=True, task_id='result'))
    assert '_wake_history_conflict' not in output
    assert output['stop']['receipt'] == (stop_receipt if fence == 'stopped' else None)
    projected = output['recipient']
    assert projected == {'status': expected, 'intent': native_intent if local else None,
                         'native_receipt': native if local else None, 'history': None,
                         **({'reason': fence} if expected == 'blocked' else {})}
    if wake_conflict:
        assert output['task_observation_history_status'] == 'contradictory'
        assert output['readback_completion'] == original_completion and output['readback_terminal'] == original_terminal
        assert output['tasks']['result']['state_source'] == 'history' and output['tasks']['result']['eligible'] is False
    else:
        assert 'task_observation_history_status' not in output


@pytest.mark.parametrize('outcome', ['passing', 'unrelated', 'pending', 'unaccepted', 'changed-grant',
                                     'history-unavailable', 'service-unavailable', 'no-timer',
                                     'changed-command', 'wrong-acceptance', 'changed-receipt', 'accepted-only',
                                     'offline', 'completed-failure', 'duplicate-id',
                                     'wrong-accepted-type', 'wrong-completed-type', 'zero-accepted-id',
                                     'reused-accepted-id', 'completion-before-acceptance', 'unrelated-malformed-update',
                                     'timed', 'timed-missing', 'timed-bad', 'timed-bad-seconds', 'timed-reversed'])
def test_status_recovers_original_task_history_without_worker(registration, tmp_path, monkeypatch, outcome):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter
    from temporalio.service import RPCError, RPCStatusCode

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import (
        FIXED_TASK_LOCATOR,
        READBACK_ACTIVITY,
        CampaignFiles,
        attempt_document,
        check_intent,
        check_receipt,
        identity,
        project_selection,
        read_plan,
        readback_grant,
        readback_id,
        result_document,
        update_attempt,
    )

    timing_case = {
        'timed': ((100, 20), (100, 30), (100, 60), True, 10, 30),
        'timed-missing': ((100, 20), None, (100, 60), False, None, None),
        'timed-bad': ((100, 20), (100, 1_000_000_000), (100, 60), False, None, None),
        'timed-bad-seconds': ((100, 20), (253_402_300_800, 30), (100, 60), False, None, None),
        'timed-reversed': ((100, 20), (100, 10), (100, 60), True, None, 50),
    }.get(outcome)
    if timing_case is not None:
        outcome = 'passing'

    state, definition = registration
    registrations.register(state, definition, 0)
    project = projects.bind(state, 'demo', 'scheduler', {'tool': 'temporal', 'address': '127.0.0.1:1',
                            'namespace': 'default', 'task_queue': 'readback-proof'}, 1)
    revision = project['revision']
    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=revision, candidate_sha='b' * 40, operation_id='check',
                  pending=True, job_id='check-' + 'a' * 40 + '-' + 'b' * 24)
    now = int(time.time())
    task = {'task_id': 'wait', 'depends_on': [], 'source': source,
            'readback': {'due_at': now - 1, 'deadline_at': now + 60}}
    if outcome == 'no-timer':
        del task['readback']
    pinned = {key: value for key, value in source.items() if key != 'pending'}
    pinned.update(receipt_sha256='d' * 64, fixed_results_sha256='e' * 64)
    no_attempt = {'task_id': 'no-attempt', 'depends_on': ['wait'], 'source': pinned}
    unresolved = {'task_id': 'unresolved', 'depends_on': [], 'source': pinned}
    path = tmp_path / 'readback-plan.json'
    sha = plan_file(path, now + 90, tasks=[task, no_attempt, unresolved])
    owner = CampaignFiles(state.root, 'demo', 'readback-history')
    owner.ensure_directory()
    run_id = 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8'
    opening = application._opening(owner, revision, read_plan(path, sha), sha,
                                   project_selection(state, project, revision))
    attempt = attempt_document(opening, '4f2f29c3-5e22-446e-a6b4-21febdc545dc')
    intent = check_intent(opening, identity(attempt), run_id, 'wait', 'c' * 64, job={'status': 'queued'})
    update_id = 'ergora-campaign-check:76b46055-eca1-42e6-9649-0f9adc562720'
    command = {'intent': intent, 'attempt': update_attempt(intent, update_id)}
    waiting = check_receipt(command)
    terminal_job = {'status': 'succeeded', 'waiting_receipt_sha256': identity(waiting),
                    'receipt_sha256': 'd' * 64, 'fixed_results_sha256': 'e' * 64}
    terminal_intent = check_intent(opening, identity(attempt), run_id, 'wait', 'e' * 64, job=terminal_job)
    terminal_id = 'ergora-campaign-check:1d36d638-cadb-42ec-8be8-7d8aa3a1ea4b'
    terminal_command = {'intent': terminal_intent, 'attempt': update_attempt(terminal_intent, terminal_id)}
    terminal_receipt = check_receipt(terminal_command)
    unresolved_intent = check_intent(opening, identity(attempt), run_id, 'unresolved', 'f' * 64)
    unresolved_id = 'ergora-campaign-check:53038d63-20d9-4580-80f2-2632e6258c99'
    if outcome == 'duplicate-id':
        unresolved_id = terminal_id
    unresolved_command = {'intent': unresolved_intent, 'attempt': update_attempt(unresolved_intent, unresolved_id)}
    owner.write('start-intent', opening)
    owner.write('start-attempt', attempt)
    if outcome not in ('service-unavailable', 'offline'):
        owner.write('start-result', result_document(opening, attempt, run_id))
    owner.write('wait-check-wait', command)
    if outcome != 'unaccepted':
        owner.write('check-wait', terminal_command)
    owner.write('check-unresolved', unresolved_command)
    before = files(state.root)

    async def exercise():
        if outcome in ('offline', 'duplicate-id'):
            def unavailable_sdk():
                pytest.fail('Offline status must not load the Temporal runtime')

            monkeypatch.setattr(application, '_temporal', unavailable_sdk)
            if outcome == 'duplicate-id':
                with pytest.raises(ValueError, match='share an original Update ID'):
                    await application.status(state, 'demo', owner.campaign)
                return
            observed = await application.status(state, 'demo', owner.campaign)
            assert observed['remote_status'] == 'not_requested'
            assert observed['run_id'] is None
            assert set(observed['tasks']) == {'wait', 'no-attempt', 'unresolved'}
            assert all(task['status'] == 'unknown' and task['state_source'] == 'frozen_plan'
                       and not task['eligible'] and task['receipt'] is None for task in observed['tasks'].values())
            assert observed['tasks']['no-attempt']['depends_on'] == ['wait']
            assert observed['task_observation_history'] == {
                'wait': {
                    'waiting': {'run_id': run_id, 'update_id': update_id, 'status': 'not_requested', 'receipt': None},
                    'terminal': {'run_id': run_id, 'update_id': terminal_id, 'status': 'not_requested', 'receipt': None},
                },
                'unresolved': {
                    'terminal': {'run_id': run_id, 'update_id': unresolved_id, 'status': 'not_requested', 'receipt': None},
                },
            }
            return
        converter = DataConverter.default
        observation = {key: value for key, value in source.items() if key != 'pending'}
        observation.update(project='demo', status='succeeded', stop_requested=False, cleanup_confirmed=True,
                           receipt_sha256='d' * 64, fixed_results_sha256='e' * 64)
        if outcome == 'pending':
            observation.update(status='queued', cleanup_confirmed=None, receipt_sha256=None, fixed_results_sha256=None)
        async def update_events(command, receipt, event_id):
            update_id = command['attempt']['update_id']
            return [
                HistoryEvent(event_id=event_id, event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED,
                             workflow_execution_update_accepted_event_attributes={
                    'protocol_instance_id': update_id, 'accepted_request': {'meta': {'update_id': update_id},
                        'input': {'name': runtime.CHECK_UPDATE, 'args': {'payloads': await converter.encode([command])}}}}),
                HistoryEvent(event_id=event_id + 1, event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_COMPLETED,
                             workflow_execution_update_completed_event_attributes={
                    'meta': {'update_id': update_id}, 'accepted_event_id': event_id,
                    'outcome': {'success': {'payloads': await converter.encode([receipt])}}}),
            ]

        events = [] if outcome == 'unaccepted' else await update_events(command, waiting, 2)
        if 'readback' in task:
            grant = readback_grant(opening, run_id, task, waiting)
            activity_id = readback_id(grant)
            activity_result = {'activity_id': activity_id, 'observation': observation, 'reader_cleanup_sha256': 'f' * 64}
            scheduled_grant = {**grant, 'deadline_at': now + 61} if outcome == 'changed-grant' else grant
            events.extend([
                HistoryEvent(event_id=4, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED,
                             activity_task_scheduled_event_attributes={
                    'activity_id': activity_id, 'activity_type': {'name': READBACK_ACTIVITY},
                    'task_queue': {'name': opening['task_queue']}, 'retry_policy': {'maximum_attempts': 1},
                    'input': {'payloads': await converter.encode([scheduled_grant])}}),
                HistoryEvent(event_id=5, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED,
                             activity_task_started_event_attributes={'scheduled_event_id': 4, 'attempt': 1}),
                HistoryEvent(event_id=6, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED,
                             activity_task_completed_event_attributes={
                    'scheduled_event_id': 99 if outcome == 'unrelated' else 4, 'started_event_id': 5,
                    'result': {'payloads': await converter.encode([activity_result])}}),
            ])
            if timing_case is not None:
                for event, timestamp in zip(events[-3:], timing_case[:3], strict=True):
                    if timestamp is not None:
                        event.event_time.seconds, event.event_time.nanos = timestamp
        if outcome != 'unaccepted':
            accepted, completed = await update_events(terminal_command, terminal_receipt, 7)
            if outcome == 'wrong-accepted-type':
                accepted.event_type = EventType.EVENT_TYPE_TIMER_FIRED
            elif outcome == 'wrong-completed-type':
                completed.event_type = EventType.EVENT_TYPE_TIMER_FIRED
            elif outcome == 'zero-accepted-id':
                accepted.event_id = 0
                completed.workflow_execution_update_completed_event_attributes.accepted_event_id = 0
            elif outcome == 'reused-accepted-id':
                completed.event_id = accepted.event_id
            elif outcome == 'completion-before-acceptance':
                completed.event_id = accepted.event_id - 1
            elif outcome == 'unrelated-malformed-update':
                foreign_accepted, foreign_completed = HistoryEvent(), HistoryEvent()
                foreign_accepted.CopyFrom(accepted)
                foreign_completed.CopyFrom(completed)
                foreign_accepted.workflow_execution_update_accepted_event_attributes.protocol_instance_id = 'unrelated'
                foreign_completed.workflow_execution_update_completed_event_attributes.meta.update_id = 'unrelated'
                for foreign in (foreign_accepted, foreign_completed):
                    foreign.event_type = EventType.EVENT_TYPE_TIMER_FIRED
                    foreign.event_id = 0
                events.extend((foreign_accepted, foreign_completed))
            if outcome == 'changed-command':
                request = accepted.workflow_execution_update_accepted_event_attributes.accepted_request
                request.input.args.payloads[0].data = (await converter.encode([command]))[0].data
            if outcome == 'wrong-acceptance':
                completed.workflow_execution_update_completed_event_attributes.accepted_event_id = 2
            if outcome == 'changed-receipt':
                result = completed.workflow_execution_update_completed_event_attributes.outcome.success
                result.payloads[0].data = (await converter.encode([waiting]))[0].data
            if outcome == 'completed-failure':
                result = completed.workflow_execution_update_completed_event_attributes.outcome
                result.failure.application_failure_info.non_retryable = True
            events.append(accepted)
            if outcome != 'accepted-only':
                events.append(completed)
        history_reads = 0

        async def history(**_):
            nonlocal history_reads
            history_reads += 1
            for event in events:
                yield event
            if outcome == 'history-unavailable':
                raise RPCError('Controlled incomplete History', RPCStatusCode.UNAVAILABLE, b'')

        async def query(*args, **kwargs):
            raise RPCError('Controlled unavailable Worker', RPCStatusCode.UNAVAILABLE, b'')

        async def connect(original_opening):
            assert original_opening == opening
            if outcome == 'service-unavailable':
                raise ConnectionError('Controlled unavailable service')
            return SimpleNamespace(data_converter=converter, namespace='default')

        async def original(client, original_opening, original_attempt, pinned_run):
            assert (original_opening, original_attempt, pinned_run) == (opening, attempt, run_id)
            handle = SimpleNamespace(id=opening['workflow_id'], run_id=run_id, query=query, fetch_history_events=history)
            return handle, SimpleNamespace(status=runtime.WorkflowExecutionStatus.RUNNING, run_id=run_id)

        monkeypatch.setattr(runtime, 'connect', connect)
        monkeypatch.setattr(runtime, 'original', original)
        refusals = {'changed-grant': 'Activity differs from its original grant',
                    'changed-command': 'changed or duplicate Update',
                    'wrong-accepted-type': 'changed or duplicate Update',
                    'zero-accepted-id': 'changed or duplicate Update',
                    'wrong-completed-type': 'completion does not bind its original accepted Update',
                    'reused-accepted-id': 'completion does not bind its original accepted Update',
                    'completion-before-acceptance': 'completion does not bind its original accepted Update',
                    'wrong-acceptance': 'completion does not bind its original accepted Update',
                    'changed-receipt': 'receipt differs from its exact original Update'}
        observed = await application.status(state, 'demo', owner.campaign, online=True)
        assert observed['workflow_state_status'] == ('not_observed' if outcome == 'service-unavailable' else 'unavailable')
        views = observed['tasks']
        assert set(views) == {'wait', 'no-attempt', 'unresolved'}
        assert all(view['eligible'] is False for view in views.values())
        assert views['no-attempt'] == {**no_attempt, 'status': 'unknown', 'state_source': 'frozen_plan',
                                       'eligible': False, 'receipt': None}
        assert views['unresolved']['status'] == 'unknown' and views['unresolved']['receipt'] is None
        assert history_reads == (0 if outcome == 'service-unavailable' else 1)
        if outcome in refusals:
            assert observed['task_observation_history_status'] == 'contradictory'
            assert refusals[outcome] in observed['task_observation_history_error']
            assert observed['task_observation_history']['wait']['terminal'] == {
                'run_id': run_id, 'update_id': terminal_id, 'status': 'unavailable', 'receipt': None}
            assert views['wait']['status'] == 'unknown' and views['wait']['state_source'] == 'frozen_plan'
            assert views['wait']['receipt'] is views['wait']['waiting_receipt'] is None
            return
        readable = outcome not in ('history-unavailable', 'service-unavailable')
        unresolved_status = 'unresolved' if readable else 'unavailable'
        observations = observed['task_observation_history']
        assert set(observations) == {'wait', 'unresolved'}
        assert observations['unresolved'] == {
            'terminal': {'run_id': run_id, 'update_id': unresolved_id, 'status': unresolved_status, 'receipt': None},
        }
        if readable and outcome != 'unaccepted':
            assert observations['wait']['waiting'] == {
                'run_id': run_id, 'update_id': update_id, 'status': 'verified',
                'receipt': waiting, 'accepted_event_id': 2, 'completed_event_id': 3,
            }
            terminal = {'run_id': run_id, 'update_id': terminal_id, 'status': unresolved_status, 'receipt': None}
            if outcome == 'completed-failure':
                terminal.update(status='failed', accepted_event_id=7, completed_event_id=8)
            elif outcome != 'accepted-only':
                terminal.update(status='verified', receipt=terminal_receipt, accepted_event_id=7, completed_event_id=8)
            assert observations['wait']['terminal'] == terminal
        else:
            assert observations['wait']['waiting'] == {
                'run_id': run_id, 'update_id': update_id, 'status': unresolved_status, 'receipt': None,
            }
        verified_wait = observations['wait']['waiting']['receipt']
        verified_terminal = observations['wait'].get('terminal', {}).get('receipt')
        assert views['wait']['waiting_receipt'] == verified_wait and views['wait']['receipt'] == verified_terminal
        assert views['wait']['state_source'] == ('history' if verified_wait or verified_terminal else 'frozen_plan')
        assert views['wait']['status'] == ('observed' if verified_terminal else 'waiting_job' if verified_wait else 'unknown')
        if outcome in ('passing', 'accepted-only', 'completed-failure', 'unrelated-malformed-update'):
            expected_completion = {
                'task_id': 'wait', 'activity_id': activity_id, 'waiting_receipt_sha256': identity(waiting),
                'scheduled_event_id': 4, 'completed_event_id': 6, 'receipt_sha256': 'd' * 64,
                'fixed_results_sha256': 'e' * 64, 'observation_sha256': identity(observation),
                'reader_cleanup_sha256': 'f' * 64,
            }
            if timing_case is not None:
                scheduled, worker, completed, worker_timed, queue_span, read_span = timing_case
                stamps = {'scheduled': (4, scheduled), 'completed': (6, completed)}
                if worker_timed:
                    stamps['worker_started'] = (5, worker)
                expected_completion['timing'] = {
                    'clock': 'temporal_history',
                    'events': {name: {'event_id': event_id, 'seconds': seconds, 'nanos': nanos}
                               for name, (event_id, (seconds, nanos)) in stamps.items()},
                    'intervals_ns': {'scheduled_to_worker_started': queue_span,
                                     'worker_started_to_completed': read_span},
                }
            assert observed['readback_completion'] == expected_completion
        else:
            assert 'readback_completion' not in observed

    asyncio.run(exercise())
    assert files(state.root) == before


@pytest.mark.parametrize(('wake_enabled', 'proof', 'expected'), [
    (True, 'wake', 'observed'),
    (True, 'late-update', 'observed'),
    (True, None, 'waiting_job'),
    (True, 'other-task', 'waiting_job'),
    (True, 'failed-update', 'waiting_job'),
    (False, 'wake', 'waiting_job'),
])
def test_cold_fixed_check_view_requires_proof_workflow_admitted_its_readback(wake_enabled, proof, expected):
    from ergora.campaigns.records import READBACK_ALREADY_ADMITTED

    waiting = {'decision': 'waiting_job', 'update_id': 'original-wait'}
    task = {'task_id': 'fixed', 'depends_on': [], 'source': {'pending': True}, 'wake_on_observe': wake_enabled}
    dependent = {'task_id': 'next', 'depends_on': ['fixed'], 'source': {'pending': True}}
    opening = {'plan': {'tasks': [task, dependent]}}
    completion = {'task_id': 'next' if proof == 'other-task' else 'fixed', 'completed_event_id': 12}
    if proof in ('wake', 'other-task'):
        completion['recipient'] = {'status': 'scheduled', 'scheduled_event_id': 14}
    terminal = {'status': 'failed', 'receipt': None, 'update_id': 'original-terminal'}
    if proof == 'late-update':
        terminal['reason'] = READBACK_ALREADY_ADMITTED
    history = {'fixed': {'waiting': {'status': 'verified', 'receipt': waiting}, 'terminal': terminal}}
    output = {'readback_completion': completion, 'task_observation_history': history}

    application._include_unobserved_tasks(opening, output)

    assert output['tasks']['fixed'] == {**task, 'status': expected, 'state_source': 'history', 'eligible': False,
                                      'receipt': None, 'waiting_receipt': waiting}
    assert output['tasks']['next']['status'] == 'unknown' and not output['tasks']['next']['eligible']
    assert output['task_observation_history'] == history and output['readback_completion'] == completion


def test_pending_task_retains_exact_stage_receipts():
    from ergora.campaigns.records import (
        FIXED_OWNER_UPDATE_PREFIX,
        check_intent,
        check_receipt,
        fixed_owner_update_id,
        fixed_task_state,
        identity,
        update_attempt,
        validate_check_command,
    )

    task = {'task_id': 'wait', 'depends_on': [], 'source': {'pending': True}}
    dependent = {'task_id': 'next', 'depends_on': ['wait'], 'source': {'pending': True}}
    opening = {'workflow_id': 'ergora-campaign:demo:original', 'plan': {'tasks': [task, dependent]}}
    run = '76b46055-eca1-42e6-9649-0f9adc562720'
    start = 'a' * 64

    def receipt(job, update):
        intent = check_intent(opening, start, run, 'wait', 'b' * 64, job=job)
        return check_receipt({'intent': intent, 'attempt': update_attempt(intent, 'ergora-campaign-check:' + update)})

    pending = receipt({'status': 'queued'}, 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8')
    waits = {'wait': pending}
    waiting = fixed_task_state(opening, start, run, {}, waits)
    assert waiting['wait']['status'] == 'waiting_job' and waiting['wait']['waiting_receipt'] == pending
    assert waiting['next']['status'] == 'waiting_dependencies'
    terminal = {'status': 'succeeded', 'receipt_sha256': 'c' * 64, 'fixed_results_sha256': 'd' * 64}
    completed_id = '4f2f29c3-5e22-446e-a6b4-21febdc545dc'
    result = receipt({**terminal, 'waiting_receipt_sha256': identity(pending)}, completed_id)
    complete = fixed_task_state(opening, start, run, {'wait': result}, waits)
    assert complete['wait']['status'] == 'observed' and complete['wait']['waiting_receipt'] == pending
    assert complete['next']['status'] == 'ready'
    direct = receipt(terminal, completed_id)
    assert fixed_task_state(opening, start, run, {'wait': direct})['wait']['waiting_receipt'] is None
    with pytest.raises(ValueError, match='original waiting receipt'):
        fixed_task_state(opening, start, run, {'wait': direct}, waits)

    owner_task = {**task, 'wake_on_owner_notice': True}
    owner_opening = {**opening, 'plan': {'tasks': [owner_task, dependent]}}
    job = {**terminal, 'waiting_receipt_sha256': identity(pending)}
    owner_intent = check_intent(owner_opening, start, run, 'wait', 'b' * 64, job=job)
    owner_id = fixed_owner_update_id(owner_intent)
    assert owner_id.startswith(FIXED_OWNER_UPDATE_PREFIX)
    validate_check_command(owner_opening, start, run, {'intent': owner_intent, 'attempt': update_attempt(owner_intent, owner_id)})
    for selected_opening, selected_job, forced_id in (
        (opening, job, None), (owner_opening, terminal, None), (owner_opening, job, FIXED_OWNER_UPDATE_PREFIX + completed_id),
    ):
        invalid = check_intent(selected_opening, start, run, 'wait', 'b' * 64, job=selected_job)
        with pytest.raises(ValueError, match='owner notice differs'):
            validate_check_command(selected_opening, start, run, {'intent': invalid,
                'attempt': update_attempt(invalid, forced_id or fixed_owner_update_id(invalid))})

    for selected, allowed in ((owner_task, False), ({**owner_task, 'arm_wait_on_worker': True}, True),
                              ({**owner_task, 'arm_wait_on_worker': True, 'depends_on': ['next']}, False)):
        frozen = {**opening, 'plan': {'tasks': [selected, dependent]}}
        intent = check_intent(frozen, start, run, 'wait', 'b' * 64, job={'status': 'queued'})
        command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}
        if allowed:
            validate_check_command(frozen, start, run, command)
            assert check_receipt(command)['decision'] == 'waiting_job'
        else:
            with pytest.raises(ValueError, match='no authority to arm'):
                validate_check_command(frozen, start, run, command)


def test_completed_first_update_needs_the_frozen_owner_choice_and_no_wait():
    from ergora.campaigns.records import (
        FIXED_TASK_UPDATE_PREFIX,
        check_intent,
        check_receipt,
        check_wake_source,
        fixed_owner_update_id,
        update_attempt,
        validate_check_command,
    )

    root = {'task_id': 'root', 'depends_on': [], 'source': {'pending': True}, 'wake_on_owner_notice': True,
            'wake_on_observe': True, 'arm_wait_on_worker': True}
    terminal = {'status': 'succeeded', 'receipt_sha256': 'c' * 64, 'fixed_results_sha256': 'd' * 64}
    run = '76b46055-eca1-42e6-9649-0f9adc562720'
    start = 'a' * 64

    def command_for(task):
        opening = {'workflow_id': 'ergora-campaign:demo:original', 'plan': {'tasks': [task]}}
        intent = check_intent(opening, start, run, 'root', 'b' * 64, job=terminal)
        return opening, {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}

    original, command = command_for(root)
    with pytest.raises(ValueError, match='owner notice differs'):
        validate_check_command(original, start, run, command)
    selected = {**root, 'admit_completed_before_first_wait': True}
    original, command = command_for(selected)
    validate_check_command(original, start, run, command)
    receipt = check_receipt(command)
    source = check_wake_source(selected, None, receipt)
    assert source == {'kind': 'owner_update', 'update_id': receipt['update_id'],
                      'observation_sha256': receipt['observation_sha256'],
                      'receipt_sha256': terminal['receipt_sha256'], 'fixed_results_sha256': terminal['fixed_results_sha256']}
    manual_id = FIXED_TASK_UPDATE_PREFIX + 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8'
    with pytest.raises(ValueError, match='original accepted wait'):
        check_wake_source(selected, None, {**receipt, 'update_id': manual_id})
    with pytest.raises(ValueError, match='original accepted wait'):
        check_wake_source(selected, {'decision': 'waiting_job', 'task_id': 'root', 'run_id': run}, receipt)


@pytest.mark.parametrize('case', ('contention', 'stop-before-publication', 'stop-during-send', 'lost-reply',
                                  'database-contention', 'stop-during-database-contention', 'cutoff',
                                  'missing-local-wait'))
@pytest.mark.parametrize('phase', ('terminal', 'initial-wait', 'completed-first'))
def test_fixed_owner_reserves_locally_and_sends_without_campaign_lock(tmp_path, monkeypatch, case, phase):
    import sqlite3

    from ergora.campaigns.records import check_intent, check_receipt, fixed_owner_update_id, identity, update_attempt
    from ergora.storage.state import file_lock

    state = State(tmp_path)
    worker_state = State(state.root, read_only=True)
    task = {'task_id': 'fixed', 'readback': {'due_at': time.time() + 10}, 'source': {'project_revision': 1}}
    opening = {'workflow_id': 'original', 'project': 'demo', 'campaign': 'record', 'project_revision': 1}
    start, run = {'attempt_id': 'original-start'}, 'original-run'
    arming = phase == 'initial-wait'
    original_wait = {'attempt': 'original-wait'} if phase == 'terminal' else None
    job = {'status': 'queued'} if arming else {'status': 'succeeded'}
    if original_wait is not None:
        job['waiting_receipt_sha256'] = 'b' * 64
    if phase == 'completed-first':
        task['admit_completed_before_first_wait'] = True
    intent = check_intent(opening, identity(start), run, task['task_id'], 'a' * 64, job=job)
    command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}
    expected_status = 'waiting_job' if arming else 'observed'
    writes, sends, history = [], [], []
    stop, entered, sending, release = asyncio.Event(), asyncio.Event(), asyncio.Event(), asyncio.Event()
    lock = tmp_path / '.start.lock'
    if case == 'cutoff':
        task['readback']['due_at'] = time.time() - 1

    def write(name, document, *, before_publish):
        assert name == ('wait-check-fixed' if arming else 'check-fixed') and not stop.is_set()
        with pytest.raises(BlockingIOError), file_lock(lock, blocking=False):
            pytest.fail('Reservation must hold the original lock')
        with state.connect(timeout=0) as reader:
            with pytest.raises(sqlite3.OperationalError) as error:
                reader.execute('BEGIN IMMEDIATE')
            assert error.value.sqlite_errorcode == sqlite3.SQLITE_BUSY
        before_publish()
        writes.append(document)

    def load_check(*args, waiting=False):
        return next(iter(writes), None) if waiting is arming else original_wait if waiting else None

    files = SimpleNamespace(lock=lock, load=lambda: (opening, start, {'run_id': run}),
        load_stop=lambda *args: ({'run_id': run} if stop.is_set() else None, None, None),
        load_check=load_check, write=write)

    async def check_run(*args):
        if case == 'stop-before-publication':
            entered.set()
            await release.wait()
        else:
            entered.set()
        assert args[4] == run
        return None, SimpleNamespace(run_id=run), SimpleNamespace(status='running'), None

    async def send(_, document, *, expires_at):
        with file_lock(lock, blocking=False):
            assert expires_at == task['readback']['due_at'] and writes == [document]
        sends.append(document)
        sending.set()
        if case == 'stop-during-send':
            await release.wait()
            assert stop.is_set()
        if case == 'lost-reply':
            raise TimeoutError
        return check_receipt(document)

    async def read_history(*args):
        with file_lock(lock, blocking=False):
            history.append(args[-1])
        return application._check_response(opening, task, args[-1], None)

    monkeypatch.setattr(application, '_check_run', check_run)
    missing_local_wait = case == 'missing-local-wait' and original_wait is None

    async def ready(*_):
        return {'waiting_receipt': {'already': 'accepted'}} if missing_local_wait else {'status': 'ready'}

    monkeypatch.setattr(application, '_require_ready_check', ready)
    monkeypatch.setattr(application, '_check_attempt_response', read_history)
    monkeypatch.setattr(application, 'require_check_project', lambda *args: None)
    runtime = SimpleNamespace(WorkflowExecutionStatus=SimpleNamespace(RUNNING='running'), RPCError=ValueError,
                              RPC_SECONDS=2, send_check=send)

    async def observe():
        return await application._submit_fixed_owner_check(runtime, worker_state, files, opening, start, task, original_wait,
                                                            command, None)

    async def exercise():
        if case == 'cutoff':
            with pytest.raises(ValueError, match='no longer admits'):
                await observe()
            assert not entered.is_set()
        elif case == 'missing-local-wait':
            if missing_local_wait:
                with pytest.raises(ValueError, match='waiting task attempt is missing'):
                    await observe()
            else:
                assert (await observe())['status'] == expected_status
        elif case == 'contention':
            with file_lock(lock):
                attempt = asyncio.create_task(observe())
                await asyncio.wait_for(entered.wait(), 2)
                assert not attempt.done() and not writes and not sends
            assert (await asyncio.wait_for(attempt, 3))['status'] == expected_status
        elif case in ('database-contention', 'stop-during-database-contention'):
            with state.connect() as competitor:
                competitor.execute('BEGIN IMMEDIATE')
                attempt = asyncio.create_task(observe())
                await asyncio.wait_for(entered.wait(), 2)
                with file_lock(lock, blocking=False):
                    assert not attempt.done() and not writes and not sends
                    if case == 'stop-during-database-contention':
                        stop.set()
                if stop.is_set():
                    with pytest.raises(ValueError, match='no longer admits'):
                        await asyncio.wait_for(attempt, 3)
            if not stop.is_set():
                assert (await asyncio.wait_for(attempt, 3))['status'] == expected_status
        elif case == 'lost-reply':
            assert (await observe())['status'] == 'unknown'
            assert (await observe())['status'] == 'unknown'
            assert history == [command, command]
        else:
            attempt = asyncio.create_task(observe())
            if case == 'stop-during-send':
                await asyncio.wait_for(sending.wait(), 2)
            else:
                await asyncio.wait_for(entered.wait(), 2)
            with file_lock(lock, blocking=False):
                stop.set()
            release.set()
            if case == 'stop-before-publication':
                with pytest.raises(ValueError, match='no longer admits'):
                    await asyncio.wait_for(attempt, 3)
            else:
                assert (await asyncio.wait_for(attempt, 3))['status'] == expected_status

    asyncio.run(exercise())
    fenced_before_publication = missing_local_wait or case in (
        'stop-before-publication', 'stop-during-database-contention', 'cutoff')
    assert writes == sends == ([] if fenced_before_publication else [command])


@pytest.mark.parametrize('query', (
    'available', 'recovers', 'stops', 'contradicts', 'connect-recovers', 'rpc-recovers', 'run-missing',
))
def test_terminal_first_reconciles_the_original_wait_when_it_appears_during_the_ready_query(
        tmp_path, monkeypatch, query):
    from ergora.campaigns.records import check_intent, check_receipt, fixed_owner_update_id, identity, update_attempt
    from ergora.development.envelopes import FIXED_CANDIDATE_CHECK
    from ergora.development.verification import fixed_check_receipt_name
    from ergora.storage.state import file_lock

    state = State(tmp_path / 'state')
    opening = {'project': 'demo', 'project_revision': 1, 'campaign': 'original', 'workflow_id': 'original',
               'plan': {'limits': {'expires_at': time.time() + 12}}}
    start, run_id = {'attempt_id': 'start'}, 'original-run'
    job_id = 'check-' + '1' * 40 + '-' + '2' * 24
    task = {'task_id': 'root', 'source': {'job_id': job_id, 'project_revision': 1},
            'readback': {'due_at': time.time() + 8}, 'arm_wait_on_worker': True,
            'admit_completed_before_first_wait': True}
    for stage in ('requests', 'receipts'):
        path = tmp_path / stage / FIXED_CANDIDATE_CHECK / fixed_check_receipt_name(job_id)
        path.parent.mkdir(parents=True)
        path.touch()
    wait_intent = check_intent(opening, identity(start), run_id, 'root', 'a' * 64, job={'status': 'queued'})
    wait = {'intent': wait_intent, 'attempt': update_attempt(wait_intent, fixed_owner_update_id(wait_intent))}
    terminal = {'status': 'succeeded', 'receipt_sha256': 'c' * 64, 'fixed_results_sha256': 'd' * 64}
    lock = tmp_path / '.campaign.lock'
    records = {}
    history = []
    original_notice = []
    readiness_reads = []
    connections = []
    run_reads = []
    codes = SimpleNamespace(UNAVAILABLE=SimpleNamespace(name='UNAVAILABLE'),
                            DEADLINE_EXCEEDED=SimpleNamespace(name='DEADLINE_EXCEEDED'),
                            NOT_FOUND=SimpleNamespace(name='NOT_FOUND'))

    class RPCError(Exception):
        def __init__(self, status):
            self.status = status

    async def runtime_status(*_, **__):
        readiness_reads.append(None)
        if query == 'contradicts':
            raise ValueError('Original task state contradicts its saved opening')
        if query in ('recovers', 'stops') and len(readiness_reads) == 1:
            if query == 'stops':
                records['stop'] = {'run_id': run_id}
            return {'workflow_state_status': 'unavailable'}
        # Concurrent authorized observer releases the original lock after publishing its wait.
        with file_lock(lock):
            records['wait'] = wait
        return {'tasks': {'root': {'status': 'waiting_job', 'waiting_receipt': check_receipt(wait), 'eligible': True}}}

    async def connect(selected):
        assert selected == opening
        connections.append(selected)
        if query == 'connect-recovers' and len(connections) == 1:
            raise ConnectionError('Original Temporal transport is temporarily unavailable')
        return 'original-client'

    async def current(client, _files, selected, saved, requested_run):
        assert (client, selected, saved, requested_run) == ('original-client', opening, start, run_id)
        run_reads.append(requested_run)
        if query == 'rpc-recovers' and len(run_reads) == 1:
            raise RPCError(codes.UNAVAILABLE)
        if query == 'run-missing':
            raise RPCError(codes.NOT_FOUND)
        return SimpleNamespace(run_id=run_id), SimpleNamespace(status='running'), None

    async def original(*_):
        return {'status': 'succeeded'}

    async def verify_wait(*args):
        assert args[-1] == wait
        with file_lock(lock, blocking=False):
            history.append(args[-1])
        return check_receipt(wait)

    async def after_wait(*args, owner_scope):
        assert records['wait'] == wait and owner_scope == (opening, start, run_id)
        original_notice.append(wait)
        return {'status': 'observed'}

    def refuse_terminal_first_reservation(*_args, **_kw):
        raise AssertionError('A newly reserved original wait must not be bypassed')

    files = SimpleNamespace(project='demo', campaign='original', lock=lock,
        load=lambda: (opening, start, {'run_id':run_id}), load_stop=lambda *_: (records.get('stop'), None, None),
        load_check=lambda *_, waiting=False: records.get('wait' if waiting else 'terminal'),
        write=refuse_terminal_first_reservation)
    runtime = SimpleNamespace(WorkflowExecutionStatus=SimpleNamespace(RUNNING='running'), RPCError=RPCError,
        RPCStatusCode=codes, connect=connect, current=current,
        RPC_SECONDS=2, read_check=verify_wait, send_check=refuse_terminal_first_reservation,
        runtime_status=runtime_status)
    monkeypatch.setattr(application, '_temporal', lambda: runtime)
    registration = {'registration': {'definition': {'execution': {'state_directory': str(tmp_path)}}}}
    monkeypatch.setattr(application, 'verify_registration', lambda *_: registration)
    monkeypatch.setattr(application, 'require_check_project', lambda *_: None)
    monkeypatch.setattr(application, '_read_original_check', original)
    monkeypatch.setattr(application, 'original_check_evidence', lambda *_: ('b' * 64, terminal))
    monkeypatch.setattr(application, '_observe_check', after_wait)
    asyncio.run(application.observe_fixed_owner_notice(state, files, opening, start, run_id, task))
    assert len(connections) == (2 if query in ('recovers', 'connect-recovers', 'rpc-recovers') else 1)
    assert len(readiness_reads) == (0 if query == 'run-missing' else 2 if query == 'recovers' else 1)
    assert history == original_notice == ([wait] if query in (
        'available', 'recovers', 'connect-recovers', 'rpc-recovers') else [])


@pytest.mark.parametrize('disposition', ('not-observed', 'terminal', 'terminal-held', 'stopped'))
def test_owner_first_wait_requires_current_pending_evidence(monkeypatch, disposition):
    from ergora.campaigns.records import FIXED_TASK_LOCATOR

    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=1, pending=True)
    task = {'task_id': 'fixed', 'source': source, 'readback': {'due_at': time.time() + 5}}
    if disposition == 'terminal-held':
        task['admit_completed_before_first_wait'] = True
    observation = {key: value for key, value in source.items() if key != 'pending'}
    observation.update(project='demo', status='succeeded', cleanup_confirmed=True, stop_requested=False,
                       receipt_sha256='b' * 64, fixed_results_sha256='c' * 64)
    if disposition == 'not-observed':
        observation['status'] = 'request_not_observed'
    stop = {'run_id': 'original'} if disposition == 'stopped' else None
    files = SimpleNamespace(project='demo', load_stop=lambda *_: (stop, None, None))

    async def original(*args):
        assert disposition != 'stopped' and args[2] == source and not args[-1]()
        return observation

    async def unexpected(*_):
        pytest.fail('An unverified pending observation must not write an attempt or send')

    monkeypatch.setattr(application, 'require_check_project', lambda *_: None)
    monkeypatch.setattr(application, '_read_original_check', original)
    monkeypatch.setattr(application, '_submit_fixed_owner_check', unexpected)
    work = application._observe_first_fixed_owner_check(None, files, {'project': 'demo'}, {}, 'original', task,
                                                        allow_terminal=disposition != 'terminal-held')
    if disposition == 'terminal':
        with pytest.raises(ValueError, match='already terminal'):
            asyncio.run(work)
    else:
        assert asyncio.run(work) is None


def test_campaign_receives_one_authenticated_original_github_notice(registration, tmp_path, monkeypatch, capsys):
    import hmac
    from uuid import uuid4

    from ergora.campaigns.records import (
        EXTERNAL_NOTICE_RECORD,
        CampaignFiles,
        attempt_document,
        identity,
        project_selection,
        read_plan,
        result_document,
        stop_intent,
    )

    state, definition = registration
    registrations.register(state, definition, 0)
    project = projects.bind(state, 'demo', 'scheduler',
        {'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'default', 'task_queue': 'original'}, 1)
    due = int(time.time()) + 30
    source = {'operation_id': 'original', 'request_file_sha256': 'b' * 64, 'job_sha256': 'c' * 64,
              'candidate_sha': 'd' * 40, 'project_revision': 1, 'job_id': 'check-' + 'd' * 40 + '-' + 'e' * 24,
              'authorization_sha256': 'f' * 64, 'verification_sha256': '1' * 64, 'pending': True}
    selector = {'repository': 'example/demo', 'workflow_path': '.github/workflows/portability.yml',
                'run_id': 42, 'run_attempt': 2, 'head_sha': 'a' * 40, 'secret_env': 'TEST_ORIGINAL_CI_HINT_SECRET'}
    task = {'task_id': 'fixed', 'depends_on': [], 'source': source, 'github_actions_notice': selector,
            'wake_on_observe': True, 'wake_on_owner_notice': True, 'arm_wait_on_worker': True,
            'owner_notice_through_deadline': True, 'admit_completed_before_first_wait': True,
            'readback': {'due_at': due, 'deadline_at': due+10},
            'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'intent',
                          'prompt': 'Read the independently verified fixed check.', 'timeout_seconds': 5}}
    binding = {'context_digest': '2' * 64, 'role': 'performance-analyst', 'native_id': str(uuid4()),
               'payload_sha256': '3' * 64, 'source_executable': '/original',
               'payload_executable': '/payload', 'device': 1, 'inode': 2, 'size': 3}
    path = tmp_path / 'campaign-plan.json'
    pending_only = {key: value for key, value in task.items() if key != 'admit_completed_before_first_wait'}
    with pytest.raises(ValueError, match='requires.*admission of a completed first observation'):
        read_plan(path, plan_file(path, due+20, tasks=[pending_only]))
    other = {'task_id': 'dependent', 'depends_on': ['fixed'], 'source': source}
    plan_sha = plan_file(path, due+20, tasks=[task, other])
    plan = read_plan(path, plan_sha)
    selection = project_selection(state, project, project['revision'], plan=plan)

    def seed(campaign):
        owner = CampaignFiles(state.root, 'demo', campaign)
        owner.ensure_directory()
        opening = application._opening(owner, project['revision'], plan, plan_sha, selection,
                                       {'recipient_binding': binding})
        start = attempt_document(opening, str(uuid4()))
        result = result_document(opening, start, str(uuid4()))
        for label, value in (('intent', opening), ('attempt', start), ('result', result)):
            owner.write('start-' + label, value)
        return owner, opening, start, result

    owner, opening, _, result = seed('original-notice')
    stopped, stopped_opening, stopped_start, stopped_result = seed('stopped-notice')
    stopped.write('stop-intent', stop_intent(stopped_opening, identity(stopped_start), stopped_result['run_id']))
    secret = 'local-fixture-secret'  # noqa: S105
    monkeypatch.setenv(selector['secret_env'], secret)
    monkeypatch.setattr(application, '_temporal', lambda: pytest.fail('Receiving an external notice is local'))

    async def pending_job(_):
        return {**{key: value for key, value in source.items() if key != 'pending'},
                'project': 'demo', 'status': 'queued', 'cleanup_confirmed': None, 'stop_requested': False}

    monkeypatch.setattr(application, '_run_original_reader', pending_job)
    body = {'action': 'completed', 'repository': {'full_name': selector['repository']},
            'workflow': {'path': selector['workflow_path']},
            'workflow_run': {'id': selector['run_id'], 'run_attempt': selector['run_attempt'],
                             'head_sha': selector['head_sha'], 'status': 'completed', 'conclusion': 'success'}}
    payload = tmp_path / 'delivery.json'
    delivery = str(uuid4())

    def receive(event, *, campaign=owner.campaign, delivery_id=delivery, signed=True, code=0):
        raw = json.dumps(event).encode()
        payload.write_bytes(raw)
        signed_body = raw if signed else b'wrong body'
        signature = 'sha256=' + hmac.new(secret.encode(), signed_body, hashlib.sha256).hexdigest()
        assert main(campaign_args(state, 'receive-notice', campaign, '--payload', payload, '--delivery-id',
                                  delivery_id, '--signature', signature)) == code
        output = capsys.readouterr()
        assert secret not in (output.out + output.err)
        return json.loads(output.out) if code == 0 else output.err

    def status(*arguments):
        assert main(campaign_args(state, 'status', owner.campaign, *arguments)) == 0
        return json.loads(capsys.readouterr().out)

    assert 'signature is invalid' in receive(body, signed=False, code=2)
    wrong_attempt = {**body, 'workflow_run': {**body['workflow_run'], 'run_attempt': 3}}
    assert 'selected successful original workflow run' in receive(wrong_attempt, code=2)
    assert 'no longer admits' in receive(body, campaign=stopped.campaign, code=2)
    assert owner._read(EXTERNAL_NOTICE_RECORD) is None and stopped._read(EXTERNAL_NOTICE_RECORD) is None
    scope = {'task_id': 'fixed', 'run_id': result['run_id'], 'due_at': due}
    assert status('--task-id', 'fixed')['external_notice'] == {**scope, 'status': 'not_received'}
    accepted = receive(body)
    notice = accepted['external_notice']
    assert accepted['status']=='accepted' and notice['run_id']==result['run_id']
    assert notice['opening_sha256']==identity(opening) and notice['source_sha256']==identity(source)
    assert notice['body_sha256']==hashlib.sha256(payload.read_bytes()).hexdigest()
    assert 'conflicts with its original signed body' in receive({**body, 'sender': {'id': 4}}, code=2)
    different_delivery = receive(body, delivery_id=str(uuid4()))
    assert different_delivery == receive(body) == {'status':'duplicate','external_notice':notice}
    assert owner.load_external_notice(opening, result['run_id'], task) == notice
    assert owner._read('recipient-attempt') is None and owner._read('check-fixed') is None
    view = {**scope, 'status': 'received', 'receipt': notice}
    assert status()['external_notice'] == status('--task-id', 'fixed')['external_notice'] == view
    assert 'external_notice' not in status('--task-id', other['task_id'])
    saved_notice = owner.directory / f'{EXTERNAL_NOTICE_RECORD}.json'
    for damaged in (b'{"task_id":"different"}', b'{"nest":' + b'[' * 10000 + b'0' + b']' * 10000 + b'}'):
        saved_notice.write_bytes(damaged)
        projected = status('--task-id', 'fixed')
        assert projected['external_notice'] == {**scope, 'status': 'unavailable'}
        assert projected['task_evidence']['native_job']['status'] == 'queued'
        assert 'external_notice' not in status('--task-id', other['task_id'])
        assert saved_notice.read_bytes() == damaged


@pytest.mark.parametrize('invalid_notice', (False, True))
def test_late_worker_reads_completed_check_at_due_without_a_verified_notice(
        tmp_path, monkeypatch, caplog, invalid_notice):
    from ergora.development.envelopes import FIXED_CANDIDATE_CHECK
    from ergora.development.verification import fixed_check_receipt_name

    due = 1_800_000_000
    now = due - .01
    job_id = 'check-' + 'a' * 40 + '-' + 'b' * 24
    task = {'task_id': 'fixed', 'source': {'job_id': job_id}, 'github_actions_notice': {},
            'arm_wait_on_worker': True, 'owner_notice_through_deadline': True,
            'admit_completed_before_first_wait': True, 'readback': {'due_at': due, 'deadline_at': due + 1}}
    relative = Path(FIXED_CANDIDATE_CHECK) / fixed_check_receipt_name(job_id)
    for kind in ('requests', 'receipts'):
        hint = tmp_path / kind / relative
        hint.parent.mkdir(parents=True)
        hint.touch()

    def notice(*_):
        assert now < due
        if invalid_notice:
            raise ValueError('Invalid saved record')

    observed_at = []

    async def observe(*_, allow_terminal):
        assert allow_terminal
        observed_at.append(now)
        return {'status': 'succeeded'}

    async def advance(seconds):
        assert seconds > 0
        nonlocal now
        now += seconds

    saved = SimpleNamespace(load_stop=lambda *_: (None, None, None),
                            load_check=lambda *_, **options: observed_at or None,
                            load_external_notice=notice)
    registration = {'registration': {'definition': {'execution': {'state_directory': str(tmp_path)}}}}
    monkeypatch.setattr(application, 'verify_registration', lambda *_: registration)
    monkeypatch.setattr(application.time, 'time', lambda: now)
    monkeypatch.setattr(application.asyncio, 'sleep', advance)
    monkeypatch.setattr(application, '_observe_first_fixed_owner_check', observe)
    asyncio.run(application.observe_fixed_owner_notice(None, saved, {}, {}, 'run', task))
    assert observed_at == [due]
    assert ('Cannot verify the saved external notice' in caplog.text) is invalid_notice


@pytest.mark.parametrize('extended', (False, True))
def test_worker_wait_uses_only_the_frozen_owner_window(monkeypatch, extended):
    from ergora.campaigns.records import FIXED_TASK_LOCATOR, READBACK_CLEANUP_SECONDS

    now = time.time()
    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=1, pending=True)
    task = {'task_id': 'fixed', 'source': source, 'readback': {'due_at': now - 2, 'deadline_at': now + 8},
            **({'owner_notice_through_deadline': True} if extended else {})}
    expected = task['readback']['deadline_at'] - READBACK_CLEANUP_SECONDS if extended else task['readback']['due_at']
    observation = {key: value for key, value in source.items() if key != 'pending'}
    observation.update(project='demo', status='queued', cleanup_confirmed=None, stop_requested=False,
                       receipt_sha256=None, fixed_results_sha256=None)
    opening = {'workflow_id': 'original-workflow', 'project': 'demo', 'campaign': 'original'}
    files = SimpleNamespace(project='demo', load_stop=lambda *_: (None, None, None))
    reads = []

    async def observe(state, project, locator, cutoff, stopped):
        assert project == 'demo' and locator == source and not stopped()
        assert cutoff == expected
        reads.append(cutoff)
        if not extended:
            raise ValueError('Original owner window elapsed')
        return observation

    async def reserve(runtime, state, file_owner, original, start, selected, waiting, command, client):
        assert extended and file_owner is files and original == opening and selected == task
        assert waiting is None and command['intent']['run_id'] == 'original' and command['intent']['operation'] == 'wait_check'
        return {'status': 'waiting_job'}

    monkeypatch.setattr(application, 'require_check_project', lambda *_: None)
    monkeypatch.setattr(application, '_read_original_check', observe)
    monkeypatch.setattr(application, '_submit_fixed_owner_check', reserve)
    monkeypatch.setattr(application, '_temporal', lambda: None)
    work = application._observe_first_fixed_owner_check(None, files, opening, {}, 'original', task)
    if extended:
        assert asyncio.run(work) == {'status': 'waiting_job'}
    else:
        with pytest.raises(ValueError, match='owner window elapsed'):
            asyncio.run(work)
    assert reads == [expected]


@pytest.mark.parametrize('fault', (None, 'existing-wait', 'pending', 'wrong-source', 'unconfirmed-cleanup', 'fenced'))
def test_first_wait_blocker_reports_only_the_verified_terminal_job(tmp_path, monkeypatch, fault):
    from ergora.campaigns.records import FIXED_TASK_LOCATOR, identity

    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=1, pending=True)
    task = {'task_id': 'fixed', 'source': source, 'depends_on': [],
            'readback': {'due_at': int(time.time()) + 20}}
    observation = {key: value for key, value in source.items() if key != 'pending'}
    observation.update(project='demo', status='succeeded', cleanup_confirmed=True, stop_requested=False,
                       receipt_sha256='b' * 64, fixed_results_sha256='c' * 64)
    observation.update({
        'pending': {'status': 'queued', 'cleanup_confirmed': None, 'receipt_sha256': None, 'fixed_results_sha256': None},
        'wrong-source': {'job_sha256': 'd' * 64}, 'unconfirmed-cleanup': {'cleanup_confirmed': None},
        'fenced': {'stop_requested': True},
    }.get(fault, {}))

    async def read(_):
        return observation

    monkeypatch.setattr(application, '_run_original_reader', read)
    evidence = asyncio.run(application._task_evidence({'id': 'demo'}, tmp_path, task, None, None,
                                                     first_wait=fault != 'existing-wait'))
    assert evidence['native_observation_sha256'] == identity(observation)
    assert evidence.get('first_wait_blocker') == (
        {'reason': 'original_job_terminal', 'observation_sha256': identity(observation)} if fault is None else None)


@pytest.mark.parametrize('scenario', ('terminal-concurrent', 'late-pending', 'late-concurrent', 'late-stopped',
                                      'late-closed', 'late-not-found', 'late-expired', 'extended-open', 'extended-cutoff',
                                      'stop-during-query', 'stop-during-native-read'))
def test_first_wait_blocker_reads_original_due_time_and_concurrent_wait(
        registration, tmp_path, monkeypatch, scenario):
    from ergora.campaigns.records import (
        FIXED_TASK_LOCATOR,
        READBACK_CLEANUP_SECONDS,
        CampaignFiles,
        attempt_document,
        check_intent,
        fixed_owner_update_id,
        identity,
        project_selection,
        read_plan,
        result_document,
        stop_intent,
        update_attempt,
        validate_tasks,
    )

    state, definition = registration
    registrations.register(state, definition, 0)
    project = projects.bind(state, 'demo', 'scheduler', {'tool': 'temporal', 'address': '127.0.0.1:1',
                            'namespace': 'default', 'task_queue': 'first-wait-view'}, 1)
    revision = project['revision']
    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=revision, candidate_sha='b' * 40, operation_id='check', pending=True,
                  job_id='check-' + 'b' * 40 + '-' + 'a' * 24)
    now = int(time.time())
    task = {'task_id': 'fixed', 'depends_on': [], 'source': source, 'wake_on_observe': True,
            'wake_on_owner_notice': True, 'arm_wait_on_worker': True,
            'readback': {'due_at': now + 20, 'deadline_at': now + 50},
            'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'intent',
                          'prompt': 'Observe the original check.', 'timeout_seconds': 10}}
    if scenario.startswith('extended-'):
        task['owner_notice_through_deadline'] = True
        with pytest.raises(ValueError, match='explicitly selected automatic first wait'):
            validate_tasks([{key: value for key, value in task.items() if key != 'arm_wait_on_worker'}])
    path = tmp_path / 'plan.json'
    digest = plan_file(path, now + 60, tasks=[task])
    files = CampaignFiles(state.root, 'demo', 'first-wait-race')
    files.ensure_directory()
    bindings = {'recipient_binding': {'role': 'performance-analyst',
                 'native_id': '00000000-0000-4000-8000-000000000001', 'context_digest': 'd' * 64,
                 'payload_sha256': 'e' * 64, 'source_executable': '/source', 'payload_executable': '/payload',
                 'device': 1, 'inode': 2, 'size': 3}}
    opening = application._opening(files, revision, read_plan(path, digest), digest,
                                   project_selection(state, project, revision), bindings)
    attempt = attempt_document(opening, '4f2f29c3-5e22-446e-a6b4-21febdc545dc')
    run_id = 'ef6f5ea1-b9c1-4918-ac9f-178802fd6aa8'
    files.write('start-intent', opening)
    files.write('start-attempt', attempt)
    files.write('start-result', result_document(opening, attempt, run_id))
    intent = check_intent(opening, identity(attempt), run_id, 'fixed', '8' * 64, job={'status': 'queued'})
    command = {'intent': intent, 'attempt': update_attempt(intent, fixed_owner_update_id(intent))}

    pending = scenario != 'terminal-concurrent'
    if pending:
        observed_at = now + {'extended-cutoff': 50, 'late-expired': 61}.get(scenario, 22)
        monkeypatch.setattr(application.time, 'time', lambda: observed_at)

    async def read(_):
        if scenario.endswith('-concurrent'):
            files.write('wait-check-fixed', command)
        if scenario in ('late-stopped', 'stop-during-native-read'):
            files.write('stop-intent', stop_intent(opening, identity(attempt), run_id))
        if pending:
            return {**{key: value for key, value in source.items() if key != 'pending'},
                    'project': 'demo', 'status': 'queued', 'cleanup_confirmed': None,
                    'stop_requested': False, 'receipt_sha256': None, 'fixed_results_sha256': None}
        return {**{key: value for key, value in source.items() if key != 'pending'},
                'project': 'demo', 'status': 'succeeded', 'cleanup_confirmed': True, 'stop_requested': False,
                'receipt_sha256': 'b' * 64, 'fixed_results_sha256': 'c' * 64}

    async def remote_read(_, snapshot, *args, **kwargs):
        if scenario.startswith('stop-during-'):
            if scenario == 'stop-during-query':
                files.write('stop-intent', stop_intent(opening, identity(attempt), run_id))
            return {**snapshot, 'temporal_status': 'RUNNING', 'workflow_state_status': 'observed',
                    'tasks': {'fixed': {**task, 'receipt': None, 'waiting_receipt': None,
                                        'status': 'ready', 'eligible': True}}}
        if scenario == 'late-not-found':
            return {**snapshot, 'remote_status': 'original_not_found', 'workflow_state_status': 'unavailable'}
        return {**snapshot, 'temporal_status': 'COMPLETED', 'workflow_state_status': 'unavailable'}

    monkeypatch.setattr(application, '_run_original_reader', read)
    online = scenario in ('late-closed', 'late-not-found') or scenario.startswith('stop-during-')
    if online:
        monkeypatch.setattr(application, '_read_original', remote_read)
    view = asyncio.run(application.status(State(state.root, read_only=True), 'demo', files.campaign,
                                          online=online, task_id='fixed'))
    evidence = view['task_evidence']
    assert evidence['native_job']['status'] == ('queued' if pending else 'succeeded')
    if scenario.startswith('stop-during-'):
        assert view['stop']['status'] == 'prepared' and view['stop']['local_fence_saved'] is True
        assert view['tasks']['fixed']['status'] == 'ready' and view['tasks']['fixed']['eligible'] is False
        assert view['recipient']['reason'] == 'stopped'
        assert 'first_wait_blocker' not in evidence
    elif scenario == 'late-pending':
        assert evidence['first_wait_blocker'] == {
            'reason': 'original_wait_due_elapsed', 'due_at': task['readback']['due_at'],
            'observation_sha256': identity(evidence['native_job']),
        }
    elif scenario == 'extended-cutoff':
        assert evidence['first_wait_blocker'] == {
            'reason': 'original_wait_window_elapsed',
            'cutoff_at': task['readback']['deadline_at'] - READBACK_CLEANUP_SECONDS,
            'observation_sha256': identity(evidence['native_job']),
        }
    else:
        assert 'first_wait_blocker' not in evidence
    saved = files.load_check(opening, attempt, run_id, task, waiting=True)
    assert saved == (command if scenario.endswith('-concurrent') else None)


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_worker_arms_original_fixed_wait_and_reconciles_after_replacement(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from temporalio import activity
    from temporalio.client import WorkflowHandle
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer

    from ergora.agents.runs import continuation_run_id
    from ergora.campaigns import readback, recipient
    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import (
        FIXED_TASK_LOCATOR,
        READBACK_ACTIVITY,
        RECIPIENT_ACTIVITY,
        CampaignFiles,
        check_receipt,
        fixed_owner_update_id,
        identity,
    )
    from ergora.development.envelopes import FIXED_CANDIDATE_CHECK
    from ergora.development.verification import fixed_check_receipt_name

    state, definition = registration
    registrations.register(state, definition, 0)
    state = State(state.root, read_only=True)
    source = dict.fromkeys(FIXED_TASK_LOCATOR, 'a' * 64)
    source.update(project_revision=1, candidate_sha='b' * 40, operation_id='check', pending=True,
                  job_id='check-' + 'b' * 40 + '-' + 'a' * 24)
    finished = {key: value for key, value in source.items() if key != 'pending'}
    finished.update(project='demo', status='succeeded', cleanup_confirmed=True, stop_requested=False,
                    receipt_sha256='b' * 64, fixed_results_sha256='c' * 64)
    pending = {**finished, 'status': 'queued', 'cleanup_confirmed': None,
               'receipt_sha256': None, 'fixed_results_sha256': None}
    recipient_plan = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'continuation',
                      'prompt': 'Observe the original result.', 'timeout_seconds': 10}
    binding = {'role': 'performance-analyst', 'native_id': '00000000-0000-4000-8000-000000000001',
               'context_digest': 'd' * 64, 'payload_sha256': 'e' * 64, 'source_executable': '/original/source',
               'payload_executable': '/original/payload', 'device': 1, 'inode': 2, 'size': 3}
    monkeypatch.setattr(application, '_freeze_recipients', lambda *_: {'recipient_binding': binding})
    execution = Path(definition['execution']['state_directory'])
    relative = Path(FIXED_CANDIDATE_CHECK) / fixed_check_receipt_name(source['job_id'])
    request, receipt = (execution / kind / relative for kind in ('requests', 'receipts'))
    for hint in (request, receipt):
        hint.parent.mkdir(parents=True, exist_ok=True)
    sent, seen, wakes = [], [], []
    lost = asyncio.Event()
    replacement_started = asyncio.Event()
    recovered = asyncio.Event()
    startup_read_failed = asyncio.Event()
    completion_read_failed = asyncio.Event()
    send_check = runtime.send_check
    read_check = runtime.read_check
    read_result = WorkflowHandle.result
    verify_current = runtime.current

    @activity.defn(name=READBACK_ACTIVITY)
    async def unexpected_timer(grant: dict) -> dict:
        pytest.fail('The original owner notice must arrive before the fallback Timer')

    @activity.defn(name=RECIPIENT_ACTIVITY)
    async def controlled_recipient(intent: dict) -> dict:
        wakes.append(intent)
        return {'status': 'observed', 'native_run_id': continuation_run_id('session', 'continuation')}

    monkeypatch.setattr(readback, 'CampaignReadback', lambda *_: SimpleNamespace(
        activity_for=lambda _: unexpected_timer, recovery_activity_for=lambda _: None))
    monkeypatch.setattr(recipient, 'CodexRecipient', lambda *_, **__: SimpleNamespace(deliver=controlled_recipient))

    async def original_selection(_state, project, selected, cutoff, stopped):
        assert _state is state and project == 'demo' and selected == source and not stopped() and time.time() < cutoff
        value = finished if receipt.exists() else pending
        seen.append(value['status'])
        return value

    async def lose_first_wait_reply(client, command, **options):
        sent.append(command)
        answer = await send_check(client, command, **options)
        if command['intent']['operation'] == 'wait_check':
            assert answer == check_receipt(command)
            lost.set()
            raise TimeoutError('Lose the first approved waiting Update reply')
        return answer

    async def observe_wait_recovery(client, handle, command):
        answer = await read_check(client, handle, command)
        if replacement_started.is_set() and not receipt.exists() and command['intent']['operation'] == 'wait_check':
            assert command == sent[0] and answer == check_receipt(command)
            recovered.set()
        return answer

    async def interrupt_replacement_start(client, files, opening, attempt, run_id):
        if replacement_started.is_set() and not startup_read_failed.is_set():
            assert run_id == files.load()[2]['run_id']
            startup_read_failed.set()
            raise RPCError('Lose the replacement Worker startup read', RPCStatusCode.UNAVAILABLE, b'')
        return await verify_current(client, files, opening, attempt, run_id)

    async def interrupt_replacement_completion(handle, **options):
        if replacement_started.is_set() and not completion_read_failed.is_set() and options.get('follow_runs') is False:
            completion_read_failed.set()
            raise RPCError('Lose the replacement Worker completion read', RPCStatusCode.UNAVAILABLE, b'')
        return await read_result(handle, **options)

    monkeypatch.setattr(application, '_read_original_check', original_selection)
    monkeypatch.setattr(runtime, 'send_check', lose_first_wait_reply)
    monkeypatch.setattr(runtime, 'read_check', observe_wait_recovery)
    monkeypatch.setattr(runtime, 'current', interrupt_replacement_start)
    monkeypatch.setattr(WorkflowHandle, 'result', interrupt_replacement_completion)

    async def exercise():
        async with await WorkflowEnvironment.start_local(ip='127.0.0.1', ui=False,
                dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
                dev_server_database_filename=str(tmp_path / 'initial-wait.sqlite')) as environment:
            client = environment.client
            revision = projects.bind(State(state.root), 'demo', 'scheduler', {
                'tool': 'temporal', 'address': client.service_client.config.target_host,
                'namespace': client.namespace, 'task_queue': 'fixed-worker-first-wait'}, 1)['revision']
            now = int(time.time())
            task = {'task_id': 'fixed', 'depends_on': [], 'source': source, 'recipient': recipient_plan,
                    'wake_on_observe': True, 'wake_on_owner_notice': True, 'arm_wait_on_worker': True,
                    'readback': {'due_at': now + 30, 'deadline_at': now + 40}}
            path = tmp_path / 'plan.json'
            digest = plan_file(path, now + 50, tasks=[task])
            created = await application.create(state, 'demo', 'original', path, revision, digest, confirm=True)
            owner = CampaignFiles(state.root, 'demo', 'original')
            original_records = owner.load()
            opening, attempt, result = original_records
            run_id = result['run_id']
            handle = client.get_workflow_handle(created['workflow_id'], run_id=run_id)

            first = asyncio.create_task(application._run_worker(state, owner, *original_records, None))
            try:
                await asyncio.sleep(.3)
                assert not seen and not sent
                request.touch()
                await asyncio.wait_for(lost.wait(), 8)
                waiting = owner.load_check(opening, attempt, run_id, task, waiting=True)
                assert sent == [waiting] and waiting['attempt']['update_id'] == fixed_owner_update_id(waiting['intent'])
                wait = await runtime.read_check(client, handle, waiting)
                assert wait['decision'] == 'waiting_job'
                prefix = (await handle.fetch_history()).events
            finally:
                first.cancel()
                await asyncio.gather(first, return_exceptions=True)

            replacement_started.set()
            replacement = asyncio.create_task(application._run_worker(state, owner, *original_records, None))
            try:
                await asyncio.wait_for(startup_read_failed.wait(), 8)
                if replacement.done():
                    await replacement
                await asyncio.wait_for(completion_read_failed.wait(), 8)
                await asyncio.wait_for(recovered.wait(), 8)
                assert sent == [waiting] and seen == ['queued'] and not wakes
                receipt.touch()
                async with asyncio.timeout(8):
                    while not wakes:
                        await asyncio.sleep(.03)
                terminal = owner.load_check(opening, attempt, run_id, task)
                assert sent == [waiting, terminal] and seen == ['queued', 'succeeded']
                assert terminal['intent']['job']['waiting_receipt_sha256'] == identity(wait)
                observed = await application.status(state, 'demo', 'original', online=True)
                assert observed['run_id'] == run_id and observed['recipient']['intent'] == wakes[0]
                assert observed['tasks']['fixed']['receipt'] == check_receipt(terminal)
                stopped = await application.stop(state, 'demo', 'original', confirm=True)
                assert stopped['stop']['receipt']['decision'] == 'accepted'
                assert (await asyncio.wait_for(replacement, 8))['worker_status'] == 'closed'
            finally:
                replacement.cancel()
                await asyncio.gather(replacement, return_exceptions=True)
            history = await handle.fetch_history()
            assert history.events[:len(prefix)] == prefix
            updates, completion, wake, _, _, _ = await runtime.read_task_history(
                client, handle, opening, [waiting, terminal])
            assert updates[wait['update_id']]['receipt'] == wait and completion is None
            assert wake['intent'] == wakes[0] and len(wakes) == 1
            await Replayer(workflows=[runtime.Campaign], namespace=client.namespace).replay_workflow(history)

    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_frozen_tasks_observe_only_the_original_passing_fixed_check(tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    pytest.importorskip('mcp')
    from temporalio.api.enums.v1 import EventType
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import FIXED_TASK_SOURCE, CampaignFiles, identity
    from ergora.development import application as underlying

    private = tmp_path / 'reference'
    private.mkdir()
    fixture = Path(__file__).parent / 'fixtures/reference_acceptance.py'
    launch = subprocess.run([sys.executable, str(fixture), str(private), 'large-change', 'command',
                             'composition-work-materials-fixed-candidate-check'],
                            capture_output=True, text=True, timeout=210)
    assert launch.returncode == 0, launch.stderr
    reference = json.loads(launch.stdout)
    if reference.get('skip'):
        pytest.skip(reference['skip'])
    independent = reference['independent_check']
    evidence = independent['passing_receipt']
    stopped = independent['stop']
    state = State(private / 'control', read_only=True)
    project = state.project('demo')
    request_root = private / 'runtime/requests/fixed-candidate-check'
    assert len(list(request_root.rglob('*.json'))) == 2 and independent['outer_cleanup_confirmed']
    assert all(Path(value).is_relative_to(private) for value in project['registration']['definition']['execution'].values())
    original = files(private / 'runtime')
    selected = {key: evidence[key] for key in FIXED_TASK_SOURCE}
    cancelled = {**selected, **{key: stopped[key] for key in FIXED_TASK_SOURCE if stopped.get(key) is not None}}
    tasks = [
        {'task_id': 'original', 'depends_on': [], 'source': selected},
        {'task_id': 'dependent', 'depends_on': ['original'], 'source': selected},
        {'task_id': 'other-job', 'depends_on': [], 'source': {**selected, 'job_sha256': stopped['job_sha256']}},
        {'task_id': 'missing', 'depends_on': [], 'source': {**selected, 'operation_id': 'missing-check'}},
        {'task_id': 'cancelled', 'depends_on': [], 'source': cancelled},
        {'task_id': 'changed-receipt', 'depends_on': [], 'source': {**selected, 'receipt_sha256': 'f' * 64}},
        {'task_id': 'held', 'depends_on': [], 'source': selected},
        {'task_id': 'sealed', 'depends_on': [], 'source': selected},
    ]
    path = tmp_path / 'plan.json'
    database = tmp_path / 'campaign-check.sqlite'
    send_check = runtime.send_check
    read_state = runtime.runtime_status
    original_lookup = runtime.original

    async def cli(args, code=0, *, driver=None):
        entry = ['-m', 'ergora'] if driver is None else ['-c', *driver]
        result = await asyncio.to_thread(subprocess.run, [sys.executable, *entry, *args],
                                         capture_output=True, text=True, timeout=30)
        assert result.returncode == code, result.stderr or result.stdout
        return json.loads(result.stdout) if result.stdout else result.stderr

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(database),
        ) as service:
            binding = {'tool': 'temporal', 'address': service.client.service_client.config.target_host,
                       'namespace': service.client.namespace, 'task_queue': 'fixed-campaign-scheduler'}
            revision = projects.bind(State(state.root), 'demo', 'scheduler', binding, project['revision'])['revision']
            assert revision == evidence['project_revision'] + 1
            sha = plan_file(path, int(time.time()) + 120, tasks=tasks)
            campaign = 'check-plan'
            created = await cli(create_args(state, campaign, path, revision, sha))
            handle = service.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id'])
            worker = await asyncio.create_subprocess_exec(sys.executable, '-m', 'ergora',
                *campaign_args(state, 'worker', campaign), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                async with asyncio.timeout(12):
                    while not any(event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
                                  for event in (await handle.fetch_history()).events):
                        assert worker.returncode is None
                        await asyncio.sleep(.1)
                observed = await cli(campaign_args(state, 'status', campaign, '--online'))
                assert observed['tasks']['original']['eligible']
                assert observed['tasks']['dependent']['status'] == 'waiting_dependencies'
                before = files(state.root)
                for task_id, refusal in (
                    ('dependent', 'all dependencies'), ('other-job', 'exact original candidate check job'),
                    ('missing', 'No such file'), ('cancelled', 'exact successful original'),
                    ('changed-receipt', 'exact successful original'),
                ):
                    output = await cli(campaign_args(state, 'observe-check', campaign, task_id, '--confirm'), code=2)
                    assert refusal in output, output
                copied = tmp_path / 'foreign-control'
                shutil.copytree(state.root, copied)
                wrong_home = await cli(campaign_args(State(copied, read_only=True), 'observe-check', campaign,
                                                      'original', '--confirm'), code=2)
                assert 'original project, control home or operator' in wrong_home
                assert files(state.root) == before and files(private / 'runtime') == original
                applied = []

                async def drop_result(client, command, *, expires_at):
                    applied.append(await send_check(client, command, expires_at=expires_at))
                    raise RPCError('Controlled loss after accepted fixed-check Update', RPCStatusCode.UNAVAILABLE, b'')

                async def temporarily_unavailable(*args):
                    raise RPCError('Controlled readback loss', RPCStatusCode.UNAVAILABLE, b'')

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_check', drop_result)
                    patch.setattr(runtime, 'read_check', temporarily_unavailable)
                    unknown = await application.observe_check(state, 'demo', campaign, 'original', confirm=True)
                receipt, = applied
                assert unknown['status'] == 'unknown' and unknown['receipt'] is None
                assert unknown['run_id'] == created['run_id'] and unknown['update_id'] == receipt['update_id']
                assert receipt['observation_sha256'] == identity(evidence)

                after = files(state.root)
                timeline_args = campaign_args(state, 'status', campaign, '--online', '--task-id', 'original')
                timeline = await cli(timeline_args)
                terminal = timeline['task_observation_history']['original']['terminal']
                assert terminal['status'] == 'verified' and terminal['receipt'] == receipt
                assert (terminal['run_id'], terminal['update_id']) == (unknown['run_id'], unknown['update_id'])
                assert terminal['accepted_event_id'] < terminal['completed_event_id']
                assert timeline['task_evidence']['correlation'] == 'matched'
                assert timeline['task_evidence']['native_job'] == evidence
                assert timeline['task_evidence']['native_job']['cleanup_confirmed'] is True
                assert timeline['task_evidence']['native_observation_sha256'] == receipt['observation_sha256']

                drift_driver = '''
import sys
from ergora.interfaces.cli import main

source, update_id = sys.argv[1:3]
del sys.argv[1:3]
if source == 'native':
    from ergora.runtime import action_observations

    original = action_observations.observe

    def read(*args, **kwargs):
        observed = original(*args, **kwargs)
        return {**observed, 'detail': 'Controlled variance in a later native read'}

    action_observations.observe = read
else:
    from temporalio.client import WorkflowHandle

    original = WorkflowHandle.fetch_history_events

    async def history(handle, *args, **kwargs):
        async for event in original(handle, *args, **kwargs):
            if event.HasField('workflow_execution_update_completed_event_attributes'):
                completed = event.workflow_execution_update_completed_event_attributes
                if completed.meta.update_id == update_id:
                    completed.accepted_event_id += 1
            yield event

    WorkflowHandle.fetch_history_events = history
raise SystemExit(main())
'''
                drifted = await cli(timeline_args, code=1, driver=[drift_driver, 'native', receipt['update_id']])
                assert drifted['task_observation_history']['original']['terminal'] == terminal
                native = drifted['task_evidence']
                assert native['native_job'] == {**evidence, 'detail': 'Controlled variance in a later native read'}
                assert native['native_observation_sha256'] == identity(native['native_job'])
                assert native['native_observation_sha256'] != receipt['observation_sha256']
                assert native['correlation'] == 'different_observation'

                drifted = await cli(timeline_args, code=1, driver=[drift_driver, 'history', receipt['update_id']])
                assert drifted['task_observation_history_status'] == 'contradictory'
                assert 'completion does not bind its original accepted Update' in drifted['task_observation_history_error']
                unverified = drifted['task_observation_history']['original']['terminal']
                assert unverified == {'status': 'unavailable', 'receipt': None,
                                      'run_id': unknown['run_id'], 'update_id': unknown['update_id']}
                assert drifted['task_evidence']['native_job'] == evidence
                assert drifted['task_evidence']['correlation'] == 'pending'

                def no_reissue(*args, **kwargs):
                    raise AssertionError('Original observation may only reconcile its saved attempt')

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_check', no_reissue)
                    patch.setattr(underlying, 'candidate_check_status', no_reissue)
                    replay = await application.observe_check(state, 'demo', campaign, 'original', confirm=True)
                assert replay['receipt'] == receipt and files(state.root) == after
                assert replay['job_project_revision'] == evidence['project_revision']
                assert replay['campaign_project_revision'] == revision
                observed = await cli(campaign_args(state, 'status', campaign, '--online'))
                assert observed['tasks']['original']['receipt'] == receipt
                assert observed['tasks']['dependent']['eligible']

                async def lose_before_send(*args, **kwargs):
                    raise TimeoutError

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_check', lose_before_send)
                    held = await application.observe_check(state, 'demo', campaign, 'held', confirm=True)
                assert held['status'] == 'unknown' and held['receipt'] is None
                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_check', no_reissue)
                    patch.setattr(underlying, 'candidate_check_status', no_reissue)
                    assert await application.observe_check(state, 'demo', campaign, 'held', confirm=True) == held
                view = await cli(campaign_args(state, 'status', campaign, '--online'))
                assert view['tasks']['held']['attempt_status'] == 'unknown'
                assert view['tasks']['held']['update_id'] == held['update_id'] and not view['tasks']['held']['eligible']
                current = files(state.root)
                pending = await cli(campaign_args(state, 'status', campaign, '--online', '--task-id', 'held'))
                held_terminal = pending['task_observation_history']['held']['terminal']
                assert held_terminal['status'] == 'unresolved' and held_terminal['update_id'] == held['update_id']
                assert pending['task_evidence']['correlation'] == 'pending'
                assert pending['task_evidence']['native_job'] == evidence
                conflict = await cli(campaign_args(state, 'status', campaign, '--task-id', 'changed-receipt'), code=1)
                assert conflict['task_evidence']['correlation'] == 'contradictory'
                assert conflict['task_evidence']['different_fields'] == ['receipt_sha256']
                assert conflict['task_evidence']['native_job'] == evidence
                wrong_job = await cli(campaign_args(state, 'status', campaign, '--task-id', 'other-job'), code=1)
                wrong = wrong_job['task_evidence']
                assert wrong['correlation'] == 'contradictory' and wrong['different_fields'] == ['job_sha256']
                assert wrong['source'] == tasks[2]['source'] and wrong['native_job'] is None
                assert 'Select the exact original candidate check job' in wrong['native_read_error']
                missing = await cli(campaign_args(state, 'status', campaign, '--task-id', 'missing'), code=1)
                assert missing['task_evidence']['correlation'] == 'unavailable'
                assert missing['task_evidence']['native_job'] is None
                assert files(state.root) == current and files(private / 'runtime') == original

                worker.terminate()
                interrupted, error = await asyncio.wait_for(worker.communicate(), 12)
                assert worker.returncode == 0, error.decode()
                assert json.loads(interrupted)['worker_status'] == 'interrupted'
                without_worker = await cli(timeline_args)
                assert without_worker['run_id'] == created['run_id']
                assert without_worker['workflow_state_status'] == 'unavailable'
                assert without_worker['tasks']['original']['receipt'] == receipt
                assert without_worker['tasks']['original']['state_source'] == 'history'
                dependency = without_worker['tasks']['dependent']
                assert dependency['depends_on'] == ['original']
                assert dependency['status'] == 'unknown' and dependency['state_source'] == 'frozen_plan'
                assert all(not task['eligible'] for task in without_worker['tasks'].values())
                assert without_worker['task_observation_history']['held']['terminal'] == held_terminal
                assert files(state.root) == current and files(private / 'runtime') == original
                worker = await asyncio.create_subprocess_exec(sys.executable, '-m', 'ergora',
                    *campaign_args(state, 'worker', campaign), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                returned = await cli(campaign_args(state, 'status', campaign, '--online'))
                assert returned['run_id'] == created['run_id'] and returned['tasks']['dependent']['eligible']

                original_write = CampaignFiles.write
                after_seal = False

                def exhaust_window_after_seal(owner, name, value, **kwargs):
                    nonlocal after_seal
                    original_write(owner, name, value, **kwargs)
                    if name == 'check-sealed':
                        after_seal = True

                clock = SimpleNamespace(time=lambda: created['plan']['limits']['expires_at'] if after_seal else time.time(),
                                        monotonic=time.monotonic)
                with monkeypatch.context() as patch:
                    patch.setattr(CampaignFiles, 'write', exhaust_window_after_seal)
                    patch.setattr(application, 'time', clock)
                    patch.setattr(runtime, 'send_check', no_reissue)
                    sealed = await application.observe_check(state, 'demo', campaign, 'sealed', confirm=True)
                assert after_seal and sealed['status'] == 'unknown' and sealed['receipt'] is None
                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_check', no_reissue)
                    patch.setattr(underlying, 'candidate_check_status', no_reissue)
                    assert await application.observe_check(state, 'demo', campaign, 'sealed', confirm=True) == sealed
                before_stop_description = await handle.describe()
                before_stop_query = await handle.query(runtime.Campaign.state)
                stop = await cli(campaign_args(state, 'stop', campaign, '--confirm'))
                assert stop['stop']['receipt']['decision'] == 'accepted'
                output, error = await asyncio.wait_for(worker.communicate(), 12)
                assert worker.returncode == 0, error.decode()
                closed = json.loads(output)
                assert closed['workflow_state']['phase'] == 'stopped'
                assert closed['tasks']['original']['receipt'] == receipt and not closed['tasks']['dependent']['eligible']
                before_cold_read = files(state.root)
                cold = await cli(timeline_args)
                assert cold['task_observation_history']['original']['terminal'] == terminal
                assert cold['task_evidence'] == timeline['task_evidence']
                assert cold['workflow_state']['phase'] == 'stopped' and files(state.root) == before_cold_read

                async def stale_query(*args, **kwargs):
                    return before_stop_query

                async def observe_stale_stop(*args, **kwargs):
                    original_handle, _ = await original_lookup(*args, **kwargs)
                    stale_handle = SimpleNamespace(id=original_handle.id, run_id=original_handle.run_id,
                        fetch_history_events=original_handle.fetch_history_events, query=stale_query)
                    return stale_handle, before_stop_description

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'original', observe_stale_stop)
                    stale = await application.status(state, 'demo', campaign, online=True)
                assert stale['temporal_status'] == 'RUNNING' and stale['stop']['receipt'] == stop['stop']['receipt']
                assert stale['tasks']['dependent']['status'] == 'ready' and not stale['tasks']['dependent']['eligible']
                replay_closed = await cli(campaign_args(state, 'observe-check', campaign, 'original', '--confirm'))
                assert replay_closed['receipt'] == receipt
                assert 'no longer admits' in await cli(campaign_args(state, 'observe-check', campaign,
                                                                     'dependent', '--confirm'), code=2)
                history = await handle.fetch_history()
                assert sum(event.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED
                           for event in history.events) == 2
                assert not any(event.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED
                               for event in history.events)
                await Replayer(workflows=[runtime.Campaign], namespace=service.client.namespace).replay_workflow(history)
            finally:
                if worker.returncode is None:
                    worker.kill()
                    await worker.wait()

            cutoff = int(time.time()) + 5
            expired_sha = plan_file(path, cutoff, tasks=tasks[:2])
            await cli(create_args(state, 'expiry', path, revision, expired_sha))
            await asyncio.sleep(max(0, cutoff - time.time() + .05))
            expired = await cli(campaign_args(state, 'worker', 'expiry'))
            assert expired['workflow_state']['phase'] == 'expired' and not expired['tasks']['original']['eligible']
            assert 'no longer admits' in await cli(campaign_args(state, 'observe-check', 'expiry',
                                                                 'original', '--confirm'), code=2)

            async def cutoff_control(late_boundary):
                campaign = 'deadline-' + late_boundary
                cutoff = int(time.time()) + 10
                sha = plan_file(path, cutoff, tasks=tasks[:1])
                created = await cli(create_args(state, campaign, path, revision, sha))
                handle = service.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id'])
                worker = await asyncio.create_subprocess_exec(sys.executable, '-m', 'ergora',
                    *campaign_args(state, 'worker', campaign), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE)
                gate = threading.Event()
                writer = None
                samples = 0
                writes = []

                def hold_project_write():
                    with State(state.root).connect() as db:
                        db.execute('BEGIN IMMEDIATE')
                        gate.set()
                        time.sleep(max(0, cutoff - time.time()) + .05)

                async def delayed_state(*args, **kwargs):
                    nonlocal samples, writer
                    view = await read_state(*args, **kwargs)
                    samples += 1
                    if samples == 2:
                        assert view['tasks']['original']['eligible']
                        if late_boundary == 'query':
                            await asyncio.sleep(max(0, cutoff - time.time()) + .05)
                        else:
                            writer = threading.Thread(target=hold_project_write)
                            writer.start()
                            assert gate.wait(3)
                    return view

                async def expect_no_native_update(*args, **kwargs):
                    writes.append(args)
                    raise AssertionError('No native Update may be sent after the original cutoff')

                try:
                    async with asyncio.timeout(8):
                        while not any(event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
                                      for event in (await handle.fetch_history()).events):
                            assert worker.returncode is None
                            await asyncio.sleep(.05)
                    description = await handle.describe()
                    query = await handle.query(runtime.Campaign.state)
                    opening, attempt, _ = CampaignFiles(state.root, 'demo', campaign).load()
                    native_files = files(state.root)
                    with monkeypatch.context() as patch:
                        patch.setattr(runtime, 'runtime_status', delayed_state)
                        patch.setattr(runtime, 'send_check', expect_no_native_update)
                        with pytest.raises(ValueError, match='no longer admits'):
                            await application.observe_check(state, 'demo', campaign, 'original', confirm=True)
                    assert samples == 2 and not writes and files(state.root) == native_files

                    async def pre_expiry_sample(*args, **kwargs):
                        return query

                    stale_handle = SimpleNamespace(query=pre_expiry_sample)
                    stale = await read_state(stale_handle, description, opening, start_attempt_sha256=identity(attempt))
                    assert stale['temporal_status'] == 'RUNNING'
                    assert stale['tasks']['original']['status'] == 'ready' and not stale['tasks']['original']['eligible']
                    stdout, stderr = await asyncio.wait_for(worker.communicate(), 12)
                    assert worker.returncode == 0, stderr.decode()
                    assert json.loads(stdout)['workflow_state']['phase'] == 'expired'
                    history = await handle.fetch_history()
                    assert not any(event.HasField('workflow_execution_update_accepted_event_attributes')
                                   for event in history.events)
                finally:
                    if worker.returncode is None:
                        worker.kill()
                        await worker.wait()
                    if writer is not None:
                        writer.join(3)
                        assert not writer.is_alive()

            await cutoff_control('query')
            await cutoff_control('sqlite')
            assert files(private / 'runtime') == original
        ps = await asyncio.to_thread(subprocess.run, ['ps', '-eo', 'args'], capture_output=True, text=True, check=True)
        assert str(database) not in ps.stdout

    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_rollover_keeps_the_original_wait_and_fences_unverified_successor(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.client import WorkflowHandle
    from temporalio.service import RPCError, RPCStatusCode
    from temporalio.testing import WorkflowEnvironment

    from ergora.campaigns import records
    from ergora.campaigns import workflow as runtime

    state, definition = registration
    registrations.register(state, definition, 0)
    campaign = 'rollover'
    plan = tmp_path / 'rollover.json'
    original_fetch = WorkflowHandle.fetch_history_events
    send_rollover = runtime.send_rollover
    sent = []
    observations = []
    outcome = {'status': 'queued', 'stop_requested': False, 'cleanup_confirmed': None,
               'receipt_sha256': None, 'fixed_results_sha256': None}

    async def observe_native(selected, project, source, expires_at, stopped):
        assert selected.root == state.root and project == 'demo' and not stopped()
        observations.append(source)
        return {**source, **outcome, 'project': 'demo'}

    async def lose_committed_reply(client, command, *, expires_at):
        sent.append(command)
        assert (await send_rollover(client, command, expires_at=expires_at))['decision'] == 'committed'
        raise RPCError('Lost original rollover acknowledgement', RPCStatusCode.UNAVAILABLE, b'')

    async def worker_until_ready(client, opening, run_id):
        child = await asyncio.create_subprocess_exec(sys.executable, '-m', 'ergora',
            *campaign_args(state, 'worker', campaign), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        handle = client.get_workflow_handle(opening['workflow_id'], run_id=run_id)
        try:
            async with asyncio.timeout(14):
                while True:
                    assert child.returncode is None
                    if await runtime.stop_supported(handle, opening):
                        return child
                    await asyncio.sleep(.05)
        except BaseException:
            await reap(child)
            raise

    async def reap(child, *, interrupted=True):
        if interrupted and child.returncode is None:
            child.terminate()
        try:
            async with asyncio.timeout(12):
                output, error = await child.communicate()
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()
        assert child.returncode == 0, error.decode()
        return json.loads(output)

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(tmp_path / 'rollover.sqlite'),
        ) as service:
            client = service.client
            scheduler = {'tool': 'temporal', 'address': client.service_client.config.target_host,
                         'namespace': client.namespace, 'task_queue': 'rollover-proof'}
            revised = projects.bind(state, 'demo', 'scheduler', scheduler, state.project('demo')['revision'])
            source = {'operation_id': 'native', 'request_file_sha256': 'a' * 64,
                      'job_sha256': 'b' * 64, 'candidate_sha': 'c' * 40, 'project_revision': revised['revision'],
                      'job_id': 'check-' + 'd' * 40 + '-' + 'e' * 24, 'authorization_sha256': 'f' * 64,
                      'verification_sha256': '1' * 64, 'pending': True}
            task = {'task_id': 'wait', 'depends_on': [], 'source': source}
            cutoff = int(time.time()) + 100
            digest = plan_file(plan, cutoff, tasks=[task], rollover=True)
            created = await application.create(state, 'demo', campaign, plan, revised['revision'], digest, confirm=True)
            first = created['run_id']
            saved = records.CampaignFiles(state.root, 'demo', campaign)
            opening, attempt, original = saved.load()
            first_worker = await worker_until_ready(client, opening, first)
            try:
                waiting = await application.observe_check(state, 'demo', campaign, 'wait', confirm=True)
                assert waiting['status'] == 'waiting_job' and waiting['run_id'] == first

                async def unsupported(*args):
                    return False

                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'rollover_supported', unsupported)
                    with pytest.raises(ValueError, match='Worker does not support rollover'):
                        await application.rollover(state, 'demo', campaign, confirm=True)
                assert not (saved.directory / 'rollover-command.json').exists()
                with monkeypatch.context() as patch:
                    patch.setattr(runtime, 'send_rollover', lose_committed_reply)
                    result = await application.rollover(state, 'demo', campaign, confirm=True)
                async with asyncio.timeout(8):
                    while (result['rollover']['status'] != 'verified'
                           or result['workflow_state_status'] != 'observed'):
                        result = await application.rollover(state, 'demo', campaign, confirm=True)
                        await asyncio.sleep(.05)
                current = result['current_run_id']
                assert current != first and result['run_id'] == first and saved.load()[2] == original
                assert result['workflow_state']['expires_at'] == cutoff
                assert result['tasks']['wait']['waiting_receipt'] == waiting['receipt']
                assert len(sent) == 1
                yes = result['rollover']

                first_handle = client.get_workflow_handle(opening['workflow_id'], run_id=first)
                current_handle = client.get_workflow_handle(opening['workflow_id'], run_id=current)
                before = (await current_handle.fetch_history()).events

                for run_id, field, reason in (
                        (first, 'workflow_execution_started_event_attributes', 'missing its first event'),
                        (first, 'workflow_execution_continued_as_new_event_attributes', 'lacks its native rollover close'),
                        (current, 'workflow_execution_started_event_attributes', 'lacks its native start')):
                    async def wrong_event_type(handle, *args, run_id=run_id, field=field, **kwargs):
                        async for event in original_fetch(handle, *args, **kwargs):
                            if handle.run_id == run_id and event.HasField(field):
                                copied = type(event).FromString(event.SerializeToString())
                                copied.event_type = EventType.EVENT_TYPE_TIMER_FIRED
                                event = copied
                            yield event

                    with monkeypatch.context() as patch:
                        patch.setattr(WorkflowHandle, 'fetch_history_events', wrong_event_type)
                        with pytest.raises(ValueError, match=reason):
                            await runtime.current(client, saved, opening, attempt, first)

                async def altered(handle, *args, **kwargs):
                    async for event in original_fetch(handle, *args, **kwargs):
                        if (handle.run_id == first and event.HasField('workflow_execution_update_completed_event_attributes')
                                and event.workflow_execution_update_completed_event_attributes.meta.update_id == waiting['update_id']):
                            event.workflow_execution_update_completed_event_attributes.accepted_event_id += 1
                        yield event

                command = saved.directory / 'rollover-command.json'
                missing = command.with_suffix('.held')
                command.rename(missing)
                try:
                    with pytest.raises(ValueError, match='lacks its saved'):
                        await application.stop(state, 'demo', campaign, confirm=True)
                finally:
                    missing.rename(command)
                with monkeypatch.context() as patch:
                    patch.setattr(WorkflowHandle, 'fetch_history_events', altered)
                    with pytest.raises(ValueError, match='original accepted Update'):
                        await application.observe_check(state, 'demo', campaign, 'wait', confirm=True)
                assert (await current_handle.fetch_history()).events == before
                assert len(observations) == 1
                assert not (saved.directory / 'stop-attempt.json').exists()
                assert not (saved.directory / 'check-wait.json').exists()
            finally:
                await reap(first_worker)
            replacement = await worker_until_ready(client, opening, current)
            try:
                outcome.update(status='succeeded', cleanup_confirmed=True, receipt_sha256='2' * 64,
                               fixed_results_sha256='3' * 64)
                terminal = await application.observe_check(state, 'demo', campaign, 'wait', confirm=True)
                assert terminal['status'] == 'observed' and terminal['run_id'] == current
                assert terminal['receipt']['job']['waiting_receipt_sha256'] == records.identity(waiting['receipt'])
                # The fixture's typed evidence reader runs only on the write path. The saved decision can be read alone.
                monkeypatch.setattr(application, '_task_evidence', _no_native_timeline)
                stop = await application.stop(state, 'demo', campaign, confirm=True)
                assert stop['stop']['receipt']['decision'] == 'accepted' and stop['stop']['receipt']['run_id'] == current
                view = await application.status(state, 'demo', campaign, online=True, task_id='wait')
                assert view['rollover'] == yes and view['workflow_state']['phase'] == 'stopped'
                assert view['task_evidence']['correlation'] == 'unavailable'
                stages = view['task_observation_history']['wait']
                assert stages['waiting']['receipt'] == waiting['receipt']
                assert stages['terminal']['receipt'] == terminal['receipt']
                assert len((await first_handle.fetch_history()).events) > 10

                evidence_files = files(saved.directory)
                read_task_history = runtime.read_task_history
                partial_stages = {}
                for lost_run in (first, current):
                    async def interrupted_history(client, handle, *args, lost_run=lost_run, **kwargs):
                        if handle.run_id == lost_run:
                            raise RPCError('Controlled task History read interruption', RPCStatusCode.UNAVAILABLE, b'')
                        return await read_task_history(client, handle, *args, **kwargs)

                    with monkeypatch.context() as patch:
                        patch.setattr(runtime, 'read_task_history', interrupted_history)
                        partial = await application.status(state, 'demo', campaign, online=True, task_id='wait')
                    assert partial['run_id'] == first and partial['current_run_id'] == current
                    assert partial['rollover'] == yes and partial['stop']['receipt'] == stop['stop']['receipt']
                    partial_stages[lost_run] = partial['task_observation_history']['wait']

                def unavailable(stage):
                    entry = stages[stage]
                    return {key: entry[key] for key in ('run_id', 'update_id')} | {
                        'status': 'unavailable', 'receipt': None}

                assert partial_stages == {
                    first: {'waiting': unavailable('waiting'), 'terminal': stages['terminal']},
                    current: {'waiting': stages['waiting'], 'terminal': unavailable('terminal')},
                }
                assert files(saved.directory) == evidence_files
            finally:
                await reap(replacement, interrupted=False)

            from temporalio.worker import Worker

            outcome.update(status='queued', cleanup_confirmed=None, receipt_sha256=None, fixed_results_sha256=None)
            for selected, action in (('held-stop', 'stop'), ('held-rollover', 'rollover')):
                new = await application.create(state, 'demo', selected, plan, revised['revision'], digest, confirm=True)
                handle = client.get_workflow_handle(new['workflow_id'], run_id=new['run_id'])
                child_records = records.CampaignFiles(state.root, 'demo', selected)
                async with Worker(client, task_queue=new['task_queue'], workflows=[runtime.Campaign]):
                    await runtime.stop_supported(handle, child_records.load()[0])
                    assert (await application.observe_check(state, 'demo', selected, 'wait',
                                                           confirm=True))['status'] == 'waiting_job'
                    calls = []

                    async def before_send(*args, calls=calls, **options):
                        calls.append((args, options))
                        raise RPCError('Controlled loss before first native send', RPCStatusCode.UNAVAILABLE, b'')

                    operation = getattr(application, action)
                    with monkeypatch.context() as patch:
                        patch.setattr(runtime, 'send_' + action, before_send)
                        await operation(state, 'demo', selected, confirm=True)
                        await operation(state, 'demo', selected, confirm=True)
                    assert len(calls) == 1
                    if action == 'stop':
                        with pytest.raises(ValueError, match='original STOP'):
                            await application.rollover(state, 'demo', selected, confirm=True)
                        assert not (child_records.directory / 'rollover-command.json').exists()
                    else:
                        with pytest.raises(ValueError, match='rollover attempt is unresolved'):
                            await application.stop(state, 'demo', selected, confirm=True)
                        assert not (child_records.directory / 'stop-attempt.json').exists()
                        observed = await application.status(state, 'demo', selected, online=True)
                        offline = await application.status(state, 'demo', selected)
                        assert observed['rollover']['status'] == 'unresolved'
                        assert not observed['tasks']['wait']['eligible']
                        assert offline['rollover'] == {**observed['rollover'], 'status': 'not_requested'}
                    assert (await handle.describe()).status.name == 'RUNNING'
                    await handle.terminate('Owned isolated unresolved-attempt fixture cleanup')

    async def _no_native_timeline(registration, home, task, terminal, readback, *, first_wait=False):
        assert not first_wait
        return {'task_id': task['task_id'], 'depends_on': task['depends_on'], 'source': task['source'],
                'native_job': None, 'correlation': 'unavailable'}

    monkeypatch.setattr(application, '_read_original_check', observe_native)
    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_opted_fixed_check_shares_manual_and_guarded_readiness(tmp_path):
    pytest.importorskip('temporalio')
    from copy import deepcopy
    from uuid import uuid4

    from temporalio import activity
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer, Worker

    from ergora.campaigns import workflow as runtime
    from ergora.campaigns.records import (
        FIXED_CHECK_RECOVERY_ACTIVITY,
        FIXED_TASK_UPDATE_PREFIX,
        READBACK_ACTIVITY,
        RECIPIENT_ACTIVITY,
        attempt_document,
        check_intent,
        fixed_owner_update_id,
        identity,
        original_check_evidence,
        readback_id,
        receipt_recovery_id,
        stop_intent,
        update_attempt,
        validate_plan,
    )

    source = {'pending': True, 'project_revision': 1, 'operation_id': 'original',
              'job_id': 'check-' + 'a' * 40 + '-' + 'b' * 24, 'authorization_sha256': 'a' * 64,
              'verification_sha256': 'b' * 64, 'request_file_sha256': 'c' * 64, 'job_sha256': 'd' * 64,
              'candidate_sha': 'a' * 40}
    succeeded = {key: value for key, value in source.items() if key != 'pending'}
    succeeded.update(project='demo', stop_requested=False, status='succeeded', cleanup_confirmed=True,
                     receipt_sha256='e' * 64, fixed_results_sha256='f' * 64)
    pending = {**succeeded, 'cleanup_confirmed': None, 'status': 'attempted',
               'receipt_sha256': None, 'fixed_results_sha256': None}
    deliveries = {}
    held_reads = {name: (asyncio.Event(), asyncio.Event()) for name in ('manual-held', 'conflict')}

    def passing_result(grant):
        return {'activity_id': readback_id(grant), 'reader_cleanup_sha256': 'b' * 64, 'observation': succeeded}

    @activity.defn(name=READBACK_ACTIVITY)
    async def original_result(grant: dict) -> dict:
        name = activity.info().workflow_id.rsplit(':', 1)[1]
        if name == 'recovery-first':
            # The runtime test substitutes the saved result but lets Temporal time out the original reply.
            await asyncio.sleep(4)
        if name in held_reads:
            started, release = held_reads[name]
            started.set()
            while not release.is_set():
                activity.heartbeat('original status read is held')
                await asyncio.sleep(.04)
        return passing_result(grant)

    @activity.defn(name=FIXED_CHECK_RECOVERY_ACTIVITY)
    async def recover_result(grant: dict) -> dict:
        assert activity.info().activity_id == receipt_recovery_id(grant)
        return {'recovery_activity_id': activity.info().activity_id, 'recovery_receipt_sha256': 'd' * 64,
                'original_result': passing_result(grant)}

    @activity.defn(name=RECIPIENT_ACTIVITY)
    async def recipient(intent: dict) -> dict:
        deliveries.setdefault(intent['workflow_id'], []).append(intent)
        return {'status': 'observed'}

    async def check(client, queue, campaign):
        now = int(time.time())
        owner_first = campaign == 'owner-first'
        manual_first = campaign == 'manual-first'
        due, expiry = now + (12 if owner_first or manual_first else 4), now + 28
        selected = {'task_id': 'fixed', 'depends_on': [], 'source': source,
                    'wake_on_observe': True, 'readback': {'due_at': due, 'deadline_at': due + 12},
                    'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'original',
                                  'prompt': 'Use the original check result.', 'timeout_seconds': 8}}
        recovery_first = campaign == 'recovery-first'
        if recovery_first:
            selected['recover_fixed_check_receipt'] = True
        if owner_first or campaign == 'owner-timer-fallback':
            selected['wake_on_owner_notice'] = True
        child = {'task_id': 'dependent', 'depends_on': ['fixed'], 'source': source}
        plan = {'schema_version': 1, 'goal': 'Verify one fixed check', 'acceptance': 'One original result',
                'evidence_format': 'Native History', 'baseline_commit': source['candidate_sha'],
                'limits': {'expires_at': expiry}, 'tasks': [selected, child]}
        validate_plan(plan)
        workflow_id = f'ergora-campaign:demo:{campaign}'
        opening = {'project': 'demo', 'plan': plan, 'workflow_id': workflow_id, 'task_queue': queue,
                   'scheduler': {'namespace': client.namespace}}
        attempt = attempt_document(opening, str(uuid4()))
        run_id = await runtime.start(client, opening, attempt)
        handle = client.get_workflow_handle(workflow_id, run_id=run_id)
        if recovery_first:
            assert await runtime.read_task_history(client, handle, opening, []) == ({}, None, None, None, None, None)

        def command(task, observation, wait=None, *, owner=False):
            evidence, job = original_check_evidence(opening, task, observation)
            if wait is not None:
                job = {**job, 'waiting_receipt_sha256': identity(wait)}
            intent = check_intent(opening, identity(attempt), run_id, task['task_id'], evidence, job=job)
            update_id = fixed_owner_update_id(intent) if owner else FIXED_TASK_UPDATE_PREFIX + str(uuid4())
            return {'intent': intent, 'attempt': update_attempt(intent, update_id)}

        async def send(update):
            return await runtime.send_check(client, update, expires_at=expiry)

        waiting = command(selected, pending)
        wait = await send(waiting)
        assert wait['decision'] == 'waiting_job'
        assert await send(waiting) == wait
        assert await send(command(child, succeeded)) is None
        assert await send(command(selected, succeeded)) is None
        commands = [waiting]
        conflict = campaign == 'conflict'
        holds_read = campaign in held_reads
        if holds_read:
            async with asyncio.timeout(10):
                await held_reads[campaign][0].wait()
        if owner_first or manual_first or holds_read:
            observation = {**succeeded, 'detail': 'different observation'} if conflict else succeeded
            manual = command(selected, observation, wait, owner=owner_first)
            result = await send(manual)
            assert result['decision'] == 'observed' and await send(manual) == result
            commands.append(manual)
        async with asyncio.timeout(12):
            while workflow_id not in deliveries:
                await asyncio.sleep(.03)
        if holds_read:
            still_held = await handle.query(runtime.Campaign.state)
            assert still_held['timer_readback']['status'] == 'scheduled'
            assert still_held['check_receipts']['fixed'] == result
            assert time.time() < due + 12
            held_reads[campaign][1].set()
            async with asyncio.timeout(10):
                while True:
                    description = await handle.describe()
                    state = await runtime.runtime_status(handle, description, opening, start_attempt_sha256=identity(attempt))
                    read = state['tasks']['fixed']['readback_observation']
                    if read['status'] == ('unknown' if conflict else 'available'):
                        if conflict:
                            assert read['reason'] == 'contradictory_evidence'
                        break
                    await asyncio.sleep(.03)
        later = command(child, succeeded)
        accepted = await send(later)
        assert accepted['decision'] == 'observed'
        commands.append(later)
        updates, readback, wake, terminal, followup_terminal, _ = await runtime.read_task_history(client, handle, opening, commands)
        assert followup_terminal is None
        if recovery_first:
            assert terminal['cause'] == {'kind': 'timeout', 'type': 'HEARTBEAT'}
            assert readback['recovery_history']['original_timeout_event_id'] == terminal['terminal_event_id']
            waiting_history = updates[waiting['attempt']['update_id']]
            assert wake['waiting_accepted_event_id'] == waiting_history['accepted_event_id']
            assert wake['waiting_completed_event_id'] == waiting_history['completed_event_id']
        else:
            assert terminal is None
        selected_wake, = deliveries[workflow_id]
        assert wake['intent'] == selected_wake
        if owner_first or manual_first or holds_read:
            assert selected_wake['source']['update_id'] == result['update_id']
            assert readback is None if owner_first or manual_first else readback['observation_sha256'] == identity(succeeded)
            if owner_first:
                assert selected_wake['source']['kind'] == 'owner_update'
                assert wake['timing']['events']['scheduled']['seconds'] < due
        else:
            assert selected_wake['source']['activity_id'] == readback['activity_id']
            late = command(selected, succeeded, wait)
            assert await send(late) is None and await send(late) is None
            updates, completion, original_wake, terminal, followup_terminal, _ = await runtime.read_task_history(client, handle, opening, [*commands, late])
            assert followup_terminal is None
            assert (terminal is not None) is recovery_first
            failed = updates[late['attempt']['update_id']]
            assert failed['status'] == 'failed' and failed['receipt'] is None
            assert failed['reason'] == runtime.READBACK_ALREADY_ADMITTED
            evidence_event = completion['recovery_history'] if recovery_first else completion
            assert evidence_event['completed_event_id'] < failed['completed_event_id']
            assert original_wake['intent'] == selected_wake
            cold = {'task_observation_history': application._task_observation_history([*commands, late], updates),
                    'readback_completion': completion}
            application._include_unobserved_tasks(opening, cold)
            assert cold['tasks']['fixed']['status'] == 'observed' and not cold['tasks']['fixed']['eligible']
            assert cold['tasks']['fixed']['receipt'] is None and cold['tasks']['fixed']['waiting_receipt'] == wait
            conflicting = command(selected, {**succeeded, 'detail': 'different observation'}, wait)
            assert await send(conflicting) is None
            assert (await handle.query(runtime.Campaign.state))['check_receipts'].keys() == {'dependent'}
        intent = stop_intent(opening, identity(attempt), run_id)
        stop = {'intent': intent, 'attempt': update_attempt(intent, f'ergora-campaign-stop:{uuid4()}')}
        assert (await runtime.send_stop(client, stop))['decision'] == 'accepted'
        assert (await handle.result(follow_runs=False))['phase'] == 'stopped'
        history = await handle.fetch_history()
        scheduled = [event.activity_task_scheduled_event_attributes.activity_type.name for event in history.events
                     if event.HasField('activity_task_scheduled_event_attributes')]
        expected = [] if owner_first or manual_first else [READBACK_ACTIVITY]
        if recovery_first:
            expected.append(FIXED_CHECK_RECOVERY_ACTIVITY)
        expected.append(RECIPIENT_ACTIVITY)
        assert scheduled == expected
        await Replayer(workflows=[runtime.Campaign], namespace=client.namespace).replay_workflow(history)
        if recovery_first:
            accepted_id, completed_id = (waiting_history[key] for key in ('accepted_event_id', 'completed_event_id'))
            original_schedule = readback['scheduled_event_id']

            async def read_changed(events):
                async def fetch_history_events(**options):
                    for event in events:
                        yield event

                changed = SimpleNamespace(id=workflow_id, run_id=run_id, fetch_history_events=fetch_history_events)
                return await runtime.read_task_history(client, changed, opening, [waiting])

            for missing in ({accepted_id, completed_id}, {completed_id}):
                with pytest.raises(ValueError, match='verified original waiting Update'):
                    await read_changed([event for event in history.events if event.event_id not in missing])
            changed = deepcopy(list(history.events))
            changed[original_schedule - 1].activity_task_scheduled_event_attributes.activity_type.name = 'unrelated'
            with pytest.raises(ValueError, match='differs from its original grant'):
                await read_changed(changed)
            changed = deepcopy(list(history.events))
            postponed = changed.pop(completed_id - 1)
            postponed.event_id = history.events[-1].event_id + 1
            with pytest.raises(ValueError, match='original wait to precede its read schedule'):
                await read_changed([*changed, postponed])

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(tmp_path / 'intake.sqlite'),
        ) as service:
            queue = 'fixed-check-intake'
            async with Worker(service.client, task_queue=queue, workflows=[runtime.Campaign],
                              activities=[original_result, recover_result, recipient]):
                for name in ('manual-first', 'timer-first', 'manual-held', 'conflict',
                             'recovery-first', 'owner-first', 'owner-timer-fallback'):
                    await check(service.client, queue, name)

    asyncio.run(exercise())


def test_training_result_source_only_accepts_its_guarded_full_result():
    from ergora.campaigns.records import (
        FIXED_TASK_UPDATE_PREFIX,
        TRAINING_RESULT_DIGESTS,
        check_intent,
        checked_readback,
        fixed_task_state,
        readback_grant,
        readback_id,
        readback_proof,
        readback_reference,
        readback_result,
        update_attempt,
        validate_check_command,
        validate_tasks,
    )

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'original-native-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a'*64, 'attempt_sha256': 'b'*64}
    task = {'task_id': 'full', 'depends_on': [], 'source': {'kind': 'training_full_result', 'locator': locator},
            'readback': {'due_at': 20, 'deadline_at': 30}}
    validate_tasks([task])
    recipient = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'training-notice',
                 'prompt': 'Acknowledge the readiness notice.', 'timeout_seconds': 30}
    validate_tasks([{**task, 'recipient': recipient}])
    with pytest.raises(ValueError, match='requires an exact session'):
        validate_tasks([{**task, 'recipient': {}}])
    for extra in ({'depends_on': ['full']}, {'wake_on_observe': True}):
        with pytest.raises(ValueError, match='requires one root task'):
            validate_tasks([{**task, **extra}])
    with pytest.raises(ValueError, match='complete original locator'):
        validate_tasks([{**task, 'source': {**task['source'], 'locator': {'experiment_id': 'alpha'}}}])
    live = {**task, 'source': {**task['source'], 'wait_for_live': True}}
    validate_tasks([{**live, 'recipient': recipient, 'recover_full_result_receipt': True}])
    reobserve = {'recipient': recipient, 'reobserve_full_result_after_reader_loss': True}
    validate_tasks([{**live, **reobserve}])
    for unsupported in ({**task, **reobserve}, {**live, **reobserve, 'recover_full_result_receipt': True}):
        with pytest.raises(ValueError, match='selected live full-result wait'):
            validate_tasks([unsupported])
    for invalid in ({'recover_full_result_receipt': False, 'recipient': recipient}, {'recover_full_result_receipt': True}):
        with pytest.raises(ValueError, match='selected original full training result and recipient'):
            validate_tasks([{**live, **invalid}])
    for kind in ('training_screen_result', 'training_gpu_release'):
        recovery_source = {'kind': kind, 'locator': locator}
        if kind == 'training_gpu_release':
            recovery_source['locator'] = {**locator, 'session_id': 'c'*32, 'lease_id': 'd'*64}
        with pytest.raises(ValueError, match='selected original full training result and recipient'):
            validate_tasks([{**task, 'source': recovery_source, 'recipient': recipient, 'recover_full_result_receipt': True}])
    for invalid in (False, 1, None):
        with pytest.raises(ValueError, match='explicitly selected managed full training result'):
            validate_tasks([{**task, 'source': {**task['source'], 'wait_for_live': invalid}}])
    for kind in ('training_screen_result', 'training_gpu_release'):
        with pytest.raises(ValueError, match='explicitly selected managed full training result'):
            validate_tasks([{**live, 'source': {**live['source'], 'kind': kind}}])
    with pytest.raises(ValueError, match='complete original locator'):
        validate_tasks([{**task, 'source': {**task['source'], 'locator': {**locator, 'wait_for_live': True}}}])
    with pytest.raises(ValueError, match='one original readback window'):
        validate_tasks([task, {**task, 'task_id': 'second'}])

    dependent = {'task_id': 'fixed', 'depends_on': ['full'], 'source': {}}
    opening = {'project': 'demo', 'project_revision': 3, 'workflow_id': 'campaign',
               'registration': {'sha256': 'c'*64}, 'plan': {'tasks': [task, dependent]}}
    run, start = 'original-campaign-run', 'd'*64
    grant = readback_grant(opening, run, task, None)
    activity_id = readback_id(grant)
    live_opening = {**opening, 'plan': {'tasks': [live, dependent]}}
    live_grant = readback_grant(live_opening, run, live, None)
    assert live_grant['source_sha256'] != grant['source_sha256']
    assert readback_id(live_grant) != activity_id
    assert activity_id.startswith('training-full-result-readback:')
    assert 'waiting_receipt_sha256' not in grant
    assert fixed_task_state(opening, start, run, {})['fixed']['status'] == 'waiting_dependencies'
    intent = check_intent(opening, start, run, 'full', 'e'*64)
    command = {'intent': intent, 'attempt': update_attempt(intent, FIXED_TASK_UPDATE_PREFIX +
                                                          'ffadc8b3-dd3a-4527-badb-b800466a27bd')}
    with pytest.raises(ValueError, match='admits only its guarded readback'):
        validate_check_command(opening, start, run, command)

    evidence = {'status': 'verified', 'project': 'demo', 'project_revision': 3, 'registration_sha256': 'c'*64,
                'locator': locator, 'native_result_state': 'SUCCEEDED',
                'local_gpu_lease': {'status': 'unknown', 'read_only': True, 'attempt_sha256': 'b'*64},
                **{key: 'e'*64 for key in TRAINING_RESULT_DIGESTS}}
    raw = {'activity_id': activity_id, 'observation': evidence, 'reader_cleanup_sha256': 'f'*64}
    for invalid in ({'native_result_state': 'RUNNING'}, {'project_revision': 2},
                    {'locator': {**locator, 'attempt_sha256': 'f'*64}}, {'native_result_sha256': None},
                    {'local_gpu_lease': {**evidence['local_gpu_lease'], 'attempt_sha256': 'c'*64}}):
        with pytest.raises(ValueError, match='original full training result'):
            readback_result(opening, task, activity_id, {**raw, 'observation': {**evidence, **invalid}})

    digest, accepted = readback_result(opening, task, activity_id, raw)
    selected = {'status': 'available', 'activity_id': activity_id,
                **readback_reference(grant), **readback_proof(digest, accepted, raw)}
    assert checked_readback(opening, run, None, selected) == selected
    assert selected['local_gpu_lease']['status'] == 'unknown'
    tasks = fixed_task_state(opening, start, run, {}, readback=selected)
    assert tasks['full']['status'] == 'observed' and tasks['full']['receipt'] is None
    assert tasks['fixed']['status'] == 'ready'


@pytest.mark.parametrize(('state', 'performance', 'decision'), (
    ('SCREEN_REJECTED', 'unavailable', 'rejected'),
    ('SCREEN_COMPLETED', 'promising', 'promising'),
    ('SCREEN_COMPLETED', 'no_gain', 'stop_direction'),
    ('SCREEN_COMPLETED', 'unavailable', 'inconclusive'),
))
@pytest.mark.parametrize('recover', (False, True), ids=('original-reply', 'receipt-recovery'))
def test_training_screen_readback_preserves_its_exact_decision(state, performance, decision, recover):
    from ergora.campaigns.records import (
        SCREEN_RESULT_RECOVERY_ACTIVITY,
        TRAINING_SCREEN_ACTIVITY,
        TRAINING_SCREEN_DIGESTS,
        checked_readback,
        readback_activity,
        readback_followup_result,
        readback_grant,
        readback_id,
        readback_proof,
        readback_reference,
        readback_result,
        receipt_recovery_activity,
        receipt_recovery_id,
        validate_tasks,
        wake_intent,
    )

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'original-native-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a' * 64, 'attempt_sha256': 'b' * 64}
    task = {'task_id': 'screen', 'depends_on': [], 'source': {'kind': 'training_screen_result', 'locator': locator},
            'readback': {'due_at': 20, 'deadline_at': 30},
            'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'screen-notice',
                          'prompt': 'Read the selected original screen decision.', 'timeout_seconds': 30}}
    if recover:
        task['recover_screen_receipt'] = True
    validate_tasks([task])
    opening = {'project': 'demo', 'project_revision': 3, 'workflow_id': 'campaign',
               'registration': {'sha256': 'c' * 64}, 'plan': {'tasks': [task], 'limits': {'expires_at': 60}}}
    run_id = 'original-campaign-run'
    grant = readback_grant(opening, run_id, task, None)
    activity_id = readback_id(grant)
    assert readback_activity(task) == TRAINING_SCREEN_ACTIVITY
    assert activity_id.startswith('training-screen-result-readback:')
    rejected = state == 'SCREEN_REJECTED'
    check = {'id': 'finite', 'kind': 'finite', 'status': 'FAIL' if rejected else 'PASS', 'contract_sha256': 'd' * 64}
    failure = {'path': 'screen-first-failure.json', 'sha256': 'e' * 64, 'bytes': 48} if rejected else None
    diagnostics = {'checks': [check], 'checks_not_run': ['behavior'] if rejected else [],
                   'first_failure_ref': failure, 'profile_receipt_ref': None}
    lease = {'status': 'unknown', 'read_only': True, 'attempt_sha256': locator['attempt_sha256']}
    observation = {'status': 'verified', 'project': 'demo', 'project_revision': 3, 'registration_sha256': 'c' * 64,
                   'locator': locator, 'native_result_state': state, 'performance_state': performance, 'decision': decision,
                   'verification_experiment_id': 'alpha-full', 'full_execution_authorized': False,
                   'diagnostics': diagnostics, 'local_gpu_lease': lease,
                   **dict.fromkeys(TRAINING_SCREEN_DIGESTS, 'e' * 64)}
    raw = {'activity_id': activity_id, 'observation': observation, 'reader_cleanup_sha256': 'f' * 64}
    recovered = {}
    if recover:
        recovery_id = receipt_recovery_id(grant)
        assert recovery_id.startswith('training-screen-result-recovery:')
        assert receipt_recovery_activity(task) == SCREEN_RESULT_RECOVERY_ACTIVITY
        reply = {'recovery_activity_id': recovery_id, 'recovery_receipt_sha256': 'a' * 64, 'original_result': raw}
        recovered, original, original_id = readback_followup_result(task, grant, reply)
        assert original_id == activity_id and original == raw
    evidence, job = readback_result(opening, task, activity_id, raw)
    readback = {'status': 'available', 'activity_id': activity_id, **readback_reference(grant),
                **readback_proof(evidence, job, raw), **recovered}
    assert checked_readback(opening, run_id, None, readback) == readback
    wake = wake_intent(opening, run_id, task, readback)
    assert wake['source']['decision'] == decision and wake['source']['native_result_state'] == state
    assert wake['source']['diagnostics'] == diagnostics and wake['source']['local_gpu_lease'] == lease
    assert wake['source']['full_execution_authorized'] is False
    assert ('recovery_activity_id' in wake['source']) is recover
    for changes in ({'native_result_state': 'SUCCEEDED'}, {'native_result_state': 'FAILED'},
                    {'native_result_state': 'CANCELLED'}, {'decision': 'approved'},
                    {'verification_experiment_id': locator['experiment_id']}, {'full_execution_authorized': True},
                    {'diagnostics': None}, {'screen_result_sha256': None},
                    {'locator': {**locator, 'run_id': 'different-run'}},
                    {'locator': {**locator, 'attempt_sha256': '1' * 64}},
                    {'local_gpu_lease': {**lease, 'attempt_sha256': '1' * 64}}):
        with pytest.raises(ValueError, match='exact verified original screen decision'):
            readback_result(opening, task, activity_id, {**raw, 'observation': {**observation, **changes}})
    with pytest.raises(ValueError, match='exact successful original full training result'):
        readback_result(opening, {**task, 'source': {**task['source'], 'kind': 'training_full_result'}}, activity_id, raw)
    with pytest.raises(ValueError, match='original evidence'):
        checked_readback(opening, run_id, None, {**readback, 'full_execution_authorized': True})


@pytest.mark.parametrize('option', ('recover_screen_receipt', 'wake_on_screen_owner_notice'))
def test_screen_followup_requires_an_explicit_screen_recipient(option):
    from ergora.campaigns.records import validate_tasks

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'original-native-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a' * 64, 'attempt_sha256': 'b' * 64}
    source = {'kind': 'training_screen_result', 'locator': locator}
    task = {'task_id': 'screen', 'depends_on': [], 'source': source,
            'readback': {'due_at': 20, 'deadline_at': 30}, option: True}
    recipient = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'screen-notice',
                 'prompt': 'Read the selected original screen decision.', 'timeout_seconds': 30}
    for invalid in (task, {**task, 'recipient': recipient, option: False},
                    {**task, 'recipient': recipient, 'source': {**source, 'kind': 'training_full_result'}}):
        with pytest.raises(ValueError, match='original .*screen and recipient'):
            validate_tasks([invalid])
    validate_tasks([{**task, 'recipient': recipient}])


@pytest.mark.parametrize('fault', (None, 'changed-attempt', 'unrelated-reap', 'invalid-reap'))
def test_screen_owner_reap_hint_requires_the_selected_native_attempt(tmp_path, fault):
    from ergora.campaigns.records import identity, screen_owner_reap_digest
    from ergora.training.execution_protocol import PROTOCOL

    folder = tmp_path / 'training/jobs/alpha/managed-execution'
    folder.mkdir(parents=True)
    attempt = {'kind': 'training-execution-attempt', 'protocol': PROTOCOL, 'generation': 'selected'}
    attempt_raw = json.dumps(attempt).encode()
    locator = {'experiment_id': 'alpha', 'attempt_sha256': hashlib.sha256(attempt_raw).hexdigest()}
    task = {'source': {'locator': locator}}
    registration = {'registration': {'definition': {'execution': {'state_directory': str(tmp_path)}}}}
    (folder / 'attempt.json').write_bytes(attempt_raw)
    with pytest.raises(FileNotFoundError):
        screen_owner_reap_digest(registration, task)
    reap = {'kind': 'training-execution-stopped', 'protocol': PROTOCOL, 'attempt_sha256': identity(attempt)}
    if fault == 'changed-attempt':
        (folder / 'attempt.json').write_bytes(attempt_raw + b'\n')
    elif fault == 'unrelated-reap':
        reap['attempt_sha256'] = 'a' * 64
    elif fault == 'invalid-reap':
        reap['kind'] = 'unchecked'
    raw = json.dumps(reap).encode()
    (folder / 'stopped.json').write_bytes(raw)
    if fault is None:
        assert screen_owner_reap_digest(registration, task) == hashlib.sha256(raw).hexdigest()
    else:
        with pytest.raises(ValueError, match='reap from its original native attempt'):
            screen_owner_reap_digest(registration, task)


@pytest.mark.parametrize('outcome', ('read-retry', 'read-contradictory', 'lost-signal-reply', 'stop-before-publication',
                                     'stop-during-state-writer'))
def test_screen_owner_notice_reconciles_the_same_run_before_one_advisory_send(tmp_path, monkeypatch, outcome):
    from ergora.campaigns.records import SCREEN_OWNER_NOTICE_RECORD, screen_owner_notice
    from ergora.storage.state import file_lock

    task = {'source': {'kind': 'training_screen_result'}, 'task_id': 'screen',
            'readback': {'due_at': time.time() + 5}, 'wake_on_screen_owner_notice': True}
    opening, start, run_id = {'workflow_id': 'original'}, {'attempt_id': 'original-start'}, 'original-run'
    notice = screen_owner_notice(opening, run_id, task, 'd' * 64)
    owner, client = object(), object()
    state = State(tmp_path / 'state')
    lock_path = tmp_path / '.start.lock'
    writes, lookups, sends = [], [], []
    stopped = False
    lookup_completed = asyncio.Event()

    def write(name, payload, *, before_publish):
        assert name == SCREEN_OWNER_NOTICE_RECORD
        with pytest.raises(BlockingIOError), file_lock(lock_path, blocking=False):
            pytest.fail('The original Campaign lock must cover hint reservation')
        before_publish()
        writes.append(payload)

    files = SimpleNamespace(lock=lock_path, load=lambda: (opening, start, {'run_id': run_id}),
        _read=lambda name: next(iter(writes), None) if name == SCREEN_OWNER_NOTICE_RECORD else None,
        load_stop=lambda *_: ({'run_id': run_id} if stopped else None, None, None), write=write)

    async def lookup(_, saved_files, saved_opening, saved_start, saved_run, selected_client):
        nonlocal stopped
        assert (saved_files, saved_opening, saved_start, saved_run, selected_client) == (files, opening, start, run_id, client)
        lookups.append(saved_run)
        if outcome == 'read-retry' and len(lookups) == 1:
            raise application._CheckReadUnavailable('Original Run lookup temporarily unavailable')
        if outcome == 'stop-before-publication':
            stopped = True
        lookup_completed.set()
        seen_run = 'different-run' if outcome == 'read-contradictory' else run_id
        return client, SimpleNamespace(run_id=seen_run), SimpleNamespace(status='running'), None

    async def send(selected_client, saved_opening, payload, cutoff):
        with file_lock(lock_path, blocking=False):
            assert (selected_client, saved_opening, payload, cutoff) == (client, opening, notice, task['readback']['due_at'])
            assert writes == [payload]
        sends.append(payload)
        if outcome == 'lost-signal-reply':
            raise TimeoutError('Original signal reply unavailable')

    monkeypatch.setattr(application, '_check_run', lookup)
    monkeypatch.setattr(application, 'verify_registration', lambda *_: owner)
    monkeypatch.setattr(application, 'require_check_project', lambda *_: owner)
    monkeypatch.setattr(application, 'screen_owner_reap_digest', lambda *_: notice['reap_record_sha256'])
    runtime = SimpleNamespace(WorkflowExecutionStatus=SimpleNamespace(RUNNING='running'), RPCError=ValueError,
                              send_screen_owner_notice=send)

    async def exercise():
        nonlocal stopped

        async def observe():
            await application.observe_screen_owner_notice(state, files, opening, start, run_id, task, client, runtime)

        if outcome == 'stop-during-state-writer':
            with state.connect() as writer:
                assert writer.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
                writer.execute('BEGIN EXCLUSIVE')
                observer = asyncio.create_task(observe())
                await asyncio.wait_for(lookup_completed.wait(), 2)
                assert not observer.done() and not writes and not sends
                with file_lock(lock_path, blocking=False):
                    stopped = True
                await asyncio.wait_for(observer, 2)
            assert not writes and not sends
        else:
            await observe()
            if outcome in ('read-retry', 'lost-signal-reply'):
                await observe()
                assert writes == sends == [notice]
            else:
                assert not writes and not sends

    asyncio.run(exercise())
    assert lookups == [run_id] * (2 if outcome == 'read-retry' else 1)


@pytest.mark.parametrize('fault', (None, 'missing-check', 'rejected-check', 'wrong-scope', 'late-check',
                                  'untimed-check', 'untimed-reader', 'late-timestamp', 'reader-at-due',
                                  'reader-after-due', 'reader-before-check'))
def test_early_screen_history_requires_prior_exact_local_check(fault):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns.records import SCREEN_OWNER_NOTICE_ACTIVITY, screen_owner_notice_activity_id
    from ergora.campaigns.workflow import _require_screen_notice_check

    async def exercise():
        converter = DataConverter.default
        notice = {'reap_record_sha256': 'd' * 64}
        opening = {'task_queue': 'selected'}
        checked = {**notice, 'reap_record_sha256': 'e' * 64} if fault == 'wrong-scope' else notice
        signal = HistoryEvent(event_id=10, event_time={'seconds': 20})
        schedule = HistoryEvent(event_id=11, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED,
            event_time={'seconds': 21},
            activity_task_scheduled_event_attributes={
                'activity_id': screen_owner_notice_activity_id(notice),
                'activity_type': {'name': SCREEN_OWNER_NOTICE_ACTIVITY}, 'task_queue': {'name': opening['task_queue']},
                'retry_policy': {'maximum_attempts': 1}, 'input': {'payloads': await converter.encode([checked])}})
        started = HistoryEvent(event_id=12, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED,
            event_time={'seconds': 22},
            activity_task_started_event_attributes={'scheduled_event_id': 11, 'attempt': 1})
        completed = HistoryEvent(event_id=19 if fault == 'late-check' else 13,
            event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED,
            event_time={'seconds': 41 if fault == 'late-timestamp' else 23},
            activity_task_completed_event_attributes={'scheduled_event_id': 11, 'started_event_id': 12,
                'result': {'payloads': await converter.encode([fault != 'rejected-check'])}})
        reader_stamp = {'reader-at-due': 40, 'reader-after-due': 41, 'reader-before-check': 22}.get(fault, 24)
        reader = HistoryEvent(event_id=17, event_time={'seconds': reader_stamp})
        if fault == 'untimed-check':
            completed.ClearField('event_time')
        if fault == 'untimed-reader':
            reader.ClearField('event_time')
        checks = [schedule, started, completed] if fault != 'missing-check' else []
        if fault in (None, 'reader-at-due', 'reader-after-due'):
            await _require_screen_notice_check(converter, opening, (signal, notice), checks, reader, 40)
        else:
            with pytest.raises(ValueError, match='verified original local owner notice'):
                await _require_screen_notice_check(converter, opening, (signal, notice), checks, reader, 40)

    asyncio.run(exercise())


def test_screen_owner_check_returning_at_due_uses_an_ordinary_read(monkeypatch):
    pytest.importorskip('temporalio')
    from ergora.campaigns import workflow as runtime

    notice = {'reap_record_sha256': 'd' * 64}
    task = {'source': {'kind': 'training_screen_result'}, 'wake_on_screen_owner_notice': True}
    campaign = object.__new__(runtime.Campaign)
    campaign.screen_notice = notice
    campaign.ready_source = None
    campaign.stop_decision = None
    campaign.check_receipts = {}
    grant = {'due_at': 30, 'deadline_at': 60}
    clock = [20]
    reads = []

    async def check(due):
        assert due == 30
        clock[0] = due
        return True

    async def guard(task, grant, activity, remaining):
        reads.append((campaign.screen_notice, grant, activity, remaining))

    async def already_notified(predicate, **options):
        assert predicate() and options['timeout'] == 10

    monkeypatch.setattr(runtime.workflow, 'time', lambda: clock[0])
    monkeypatch.setattr(runtime.workflow, 'wait_condition', already_notified)
    campaign._check_screen_notice = check
    campaign._observe_readback = guard
    asyncio.run(campaign._time_readback({**task, 'task_id': 'screen'}, grant, 'actual-reader', False, None))
    assert reads == [(None, grant, 'actual-reader', 30)]


def test_training_gpu_release_requires_an_exact_accepted_original_lease():
    from ergora.campaigns.records import (
        TRAINING_GPU_RELEASE_ACTIVITY,
        checked_readback,
        readback_activity,
        readback_grant,
        readback_id,
        readback_proof,
        readback_reference,
        readback_result,
        validate_tasks,
        wake_intent,
    )

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'original-native-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a' * 64, 'attempt_sha256': 'b' * 64,
               'session_id': 'c' * 32, 'lease_id': 'd' * 64}
    recipient = {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'release-notice',
                 'prompt': 'Read the selected original resource release.', 'timeout_seconds': 30}
    task = {'task_id': 'release', 'depends_on': [], 'source': {'kind': 'training_gpu_release', 'locator': locator},
            'readback': {'due_at': 20, 'deadline_at': 30}, 'recipient': recipient}
    validate_tasks([task])
    with pytest.raises(ValueError, match='complete original locator'):
        validate_tasks([{**task, 'source': {**task['source'], 'locator': {
            key: value for key, value in locator.items() if key != 'lease_id'}}}])
    opening = {'project': 'demo', 'project_revision': 3, 'workflow_id': 'campaign',
               'registration': {'sha256': 'e' * 64}, 'plan': {'tasks': [task], 'limits': {'expires_at': 45}}}
    run_id = 'original-campaign-run'
    grant = readback_grant(opening, run_id, task, None)
    activity_id = readback_id(grant)
    assert readback_activity(task) == TRAINING_GPU_RELEASE_ACTIVITY
    assert activity_id.startswith('training-gpu-release-readback:')
    release = {'sequence': 5, 'proof_ref': {'relative_path': f'proofs/{locator["lease_id"]}/stopped.json',
                                           'raw_sha256': 'f' * 64}}
    lease = {'status': 'released', 'read_only': True, 'release_ref': release, 'request_id': '1' * 64,
             'request_sha256': '2' * 64, **{key: locator[key] for key in ('session_id', 'lease_id', 'attempt_sha256')}}
    observation = {'status': 'verified', 'project': 'demo', 'project_revision': 3, 'registration_sha256': 'e' * 64,
                   'locator': locator, 'local_gpu_lease': lease}
    raw = {'activity_id': activity_id, 'observation': observation, 'reader_cleanup_sha256': '3' * 64}
    digest, accepted = readback_result(opening, task, activity_id, raw)
    readback = {'status': 'available', 'activity_id': activity_id, **readback_reference(grant),
                **readback_proof(digest, accepted, raw)}
    assert checked_readback(opening, run_id, None, readback) == readback
    wake = wake_intent(opening, run_id, task, readback)
    assert wake['source']['source_kind'] == 'training_gpu_release'
    assert wake['source']['local_gpu_lease'] == lease
    assert 'native_result_state' not in wake['source'] and 'native_result_sha256' not in wake['source']

    for bad in (None, {**lease, 'status': 'consumed', 'release_ref': None}, {**lease, 'status': 'unknown'},
                {**lease, 'attempt_sha256': '4' * 64}, {**lease, 'lease_id': '5' * 64},
                {**lease, 'session_id': '1' * 32}, {**lease, 'release_ref': {**release, 'proof_ref': None}}):
        with pytest.raises(ValueError, match='exact accepted original GPU release'):
            readback_result(opening, task, activity_id, {**raw, 'observation': {**observation, 'local_gpu_lease': bad}})
        with pytest.raises(ValueError, match='original evidence'):
            checked_readback(opening, run_id, None, {**readback, 'local_gpu_lease': bad})


@pytest.mark.parametrize('kind', ('fixed_check', 'training_full_result', 'training_screen_result', 'training_gpu_release'))
@pytest.mark.parametrize(('case', 'stamp', 'error'), (
    ('before-cutoff', (39, 999_999_999), None),
    ('at-cutoff', (40, 0), 'original cutoff'),
    ('after-cutoff', (40, 1), 'original cutoff'),
    ('missing-clock', None, None),
    ('invalid-clock', (40, -1), None),
    ('wrong-schedule-type', (39, 0), 'original grant'),
    ('wrong-start-type', (39, 0), 'original Activity attempt'),
    ('wrong-completed-type', (39, 0), 'original Activity attempt'),
    ('nonpositive-schedule', (39, 0), 'original grant'),
    ('start-before-schedule', (39, 0), 'original Activity attempt'),
    ('completion-shares-start', (39, 0), 'original Activity attempt'),
))
def test_original_completion_history_checks_ancestry_and_known_cutoff(monkeypatch, kind, case, stamp, error):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns import history as campaign_history
    from ergora.campaigns import records

    task = {'task_id': 'read', 'source': {'kind': kind}, 'readback': {'due_at': 20, 'deadline_at': 40}}
    opening = {'task_queue': 'original-queue', 'plan': {'tasks': [task]}}
    grant = records.readback_grant(opening, 'original-run', task, None)
    activity = records.readback_id(grant)
    result = {'reader_cleanup_sha256': 'a'*64}
    validated = []

    def accept(opened, selected, activity_id, payload):
        assert (opened, selected, activity_id, payload) == (opening, task, activity, result)
        validated.append(payload)
        return 'b'*64, {'status': 'succeeded'}

    monkeypatch.setattr(campaign_history, 'readback_result', accept)

    async def exercise():
        converter = DataConverter.default
        schedule_id = 0 if case == 'nonpositive-schedule' else 11
        start_id = 10 if case == 'start-before-schedule' else 12
        finish_id = start_id if case == 'completion-shares-start' else 13
        events = [
            HistoryEvent(event_id=schedule_id, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED,
                         event_time={'seconds': 20}, activity_task_scheduled_event_attributes={
                             'activity_id': activity, 'activity_type': {'name': records.readback_activity(task)},
                             'task_queue': {'name': opening['task_queue']}, 'retry_policy': {'maximum_attempts': 1},
                             'input': {'payloads': await converter.encode([grant])}}),
            HistoryEvent(event_id=start_id, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED,
                         event_time={'seconds': 21}, activity_task_started_event_attributes={
                             'scheduled_event_id': schedule_id, 'attempt': 1}),
            HistoryEvent(event_id=finish_id, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED,
                         activity_task_completed_event_attributes={
                             'scheduled_event_id': schedule_id, 'started_event_id': start_id,
                             'result': {'payloads': await converter.encode([result])}}),
        ]
        wrong_types = {'wrong-schedule-type': 0, 'wrong-start-type': 1, 'wrong-completed-type': 2}
        if case in wrong_types:
            events[wrong_types[case]].event_type = EventType.EVENT_TYPE_TIMER_FIRED
        if stamp is not None:
            events[-1].event_time.seconds, events[-1].event_time.nanos = stamp
        return await campaign_history._readback_history(converter, events, opening, task, grant, activity, [])

    if error is not None:
        with pytest.raises(ValueError, match=error):
            asyncio.run(exercise())
        assert validated == []
    else:
        completion, terminal = asyncio.run(exercise())
        assert terminal is None and validated == [result]
        assert completion['scheduled_event_id'] == 11 and completion['completed_event_id'] == 13
        assert completion['observation_sha256'] == 'b'*64
        assert ('completed' in completion['timing']['events']) is (case == 'before-cutoff')


@pytest.mark.parametrize(('timestamp', 'fault'), (
    (None, 'cutoff'),
    ((39, 1_000_000_000), 'cutoff'),
    ((-62_135_596_801, 0), 'cutoff'),
    ((40, 0), 'cutoff'),
    ((39, 999_999_999), None),
    ((39, 0), 'wrong-schedule-type'),
    ((39, 0), 'wrong-start-type'),
    ((39, 0), 'wrong-completion-type'),
    ((39, 0), 'original-start-before-schedule'),
    ((39, 0), 'recovery-start-before-schedule'),
    ((39, 0), 'completion-before-start'),
    ((39, 0), 'malformed-result'),
), ids=['absent', 'invalid-nanos', 'invalid-seconds', 'at-cutoff', 'before-cutoff',
        'schedule-type', 'start-type', 'completion-type', 'original-order', 'recovery-order', 'completion-order',
        'malformed-result'])
@pytest.mark.parametrize('full_result', (False, True), ids=('release', 'full-result'))
def test_receipt_recovery_history_requires_original_activity_lineage(monkeypatch, timestamp, fault, full_result):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType, TimeoutType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns import history as campaign_history
    from ergora.campaigns import records

    opening = {'task_queue': 'original-queue'}
    grant = {'deadline_at': 40, 'source_sha256': 'a'*64}
    if full_result:
        task = {'task_id': 'full', 'recover_full_result_receipt': True}
        recovery_type = records.FULL_RESULT_RECOVERY_ACTIVITY
    else:
        task = {'task_id': 'release', 'recover_release_receipt': True}
        grant['source_kind'] = 'training_gpu_release'
        recovery_type = records.RELEASE_RECOVERY_ACTIVITY
    recovery = records.receipt_recovery_id(grant)
    original_id = records.readback_id(grant)
    original_result = {'reader_cleanup_sha256': 'b'*64}
    reply = {'original_result': original_result, 'recovery_activity_id': recovery, 'recovery_receipt_sha256': 'c'*64}
    old = [
        HistoryEvent(event_id=11, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED,
                     activity_task_scheduled_event_attributes={'activity_id': original_id}),
        HistoryEvent(event_id=12, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED,
                     activity_task_started_event_attributes={'scheduled_event_id': 11, 'attempt': 1}),
        HistoryEvent(event_id=13, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT,
                     activity_task_timed_out_event_attributes={
            'scheduled_event_id': 11, 'started_event_id': 12, 'failure': {
                'timeout_failure_info': {'timeout_type': TimeoutType.TIMEOUT_TYPE_HEARTBEAT}}}),
    ]
    validated = []

    def readback_result(opened, selected, activity_id, result):
        assert (opened, selected, activity_id, result) == (opening, task, original_id, original_result)
        if fault == 'malformed-result':
            raise KeyError('local_gpu_lease')
        validated.append(result)
        return 'd'*64, {'status': 'succeeded'}

    monkeypatch.setattr(campaign_history, 'readback_result', readback_result)

    async def exercise():
        converter = DataConverter.default
        events = [
            HistoryEvent(event_id=19, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED,
                         activity_task_scheduled_event_attributes={
                'activity_id': recovery, 'activity_type': {'name': recovery_type},
                'task_queue': {'name': opening['task_queue']}, 'retry_policy': {'maximum_attempts': 1},
                'input': {'payloads': await converter.encode([grant])}}),
            HistoryEvent(event_id=20, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED,
                         activity_task_started_event_attributes={'scheduled_event_id': 19, 'attempt': 1}),
            HistoryEvent(event_id=21, event_type=EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED,
                         activity_task_completed_event_attributes={
                'scheduled_event_id': 19, 'started_event_id': 20,
                'result': {'payloads': await converter.encode([reply])}}),
        ]
        if timestamp is not None:
            events[-1].event_time.seconds, events[-1].event_time.nanos = timestamp
        wrong_types = {'wrong-schedule-type': 0, 'wrong-start-type': 1, 'wrong-completion-type': 2}
        if fault in wrong_types:
            events[wrong_types[fault]].event_type = EventType.EVENT_TYPE_MARKER_RECORDED
        if fault == 'original-start-before-schedule':
            old[1].event_id = 10
            old[2].activity_task_timed_out_event_attributes.started_event_id = 10
        if fault == 'recovery-start-before-schedule':
            events[1].event_id = 18
            events[2].activity_task_completed_event_attributes.started_event_id = 18
        if fault == 'completion-before-start':
            events[2].event_id = 20
        return await campaign_history._readback_followup_history(
            converter, old, events, opening, task, grant, original_id, include_terminal=full_result)

    if fault is None:
        completion, terminal = asyncio.run(exercise())
        assert terminal is None
        assert completion['recovery_history']['completed_event_id'] == 21
        assert validated == [original_result]
    else:
        message = {
            'wrong-schedule-type': 'authorized original read',
            'original-start-before-schedule': 'exact original heartbeat timeout',
            'malformed-result': 'invalid original result',
        }.get(fault, 'original attempt or cutoff')
        with pytest.raises(ValueError, match=message):
            asyncio.run(exercise())
        assert validated == []


@pytest.mark.parametrize(('case', 'source_kind'), (
    *((case, 'release') for case in ('exact', 'stop', 'expired', 'missing', 'foreign_guard', 'foreign_attempt',
                                     'unknown_lease', 'unreaped_child', 'original_worker_live')),
    *((case, 'full-result') for case in ('exact', 'original_worker_live', 'original_worker_extra',
                                          'original_worker_exited', 'original_worker_unknown',
                                          'original_reader_exited_unreaped', 'original_worker_padded_ticks',
                                          'original_worker_unicode_ticks', 'original_worker_zero_ticks')),
    *((case, 'fixed-check') for case in ('exact', 'stop', 'expired', 'foreign_guard', 'original_worker_live',
                                          'missing_wait', 'pending')),
    *((case, 'screen') for case in ('exact', 'exact_completed', 'stop', 'expired', 'stale_screen_attempt',
                                      'screen_cannot_authorize_full')),
))
def test_receipt_recovery_only_accepts_original_receipt_and_reaped_processes(tmp_path, monkeypatch, case, source_kind):
    from dataclasses import replace
    pytest.importorskip('temporalio')

    from temporalio.testing import ActivityEnvironment

    from ergora.campaigns import readback, records

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'training-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a'*64, 'attempt_sha256': 'b'*64}
    task = {'task_id': 'result', 'depends_on': [], 'readback': {'due_at': 20, 'deadline_at': 40},
            'recipient': {'session_id': 'session', 'parent_run_id': 'parent', 'intent_id': 'notice',
                          'prompt': 'Read the original training observation.', 'timeout_seconds': 20}}
    fixed = source_kind == 'fixed-check'
    full_result = source_kind == 'full-result'
    screen = source_kind == 'screen'
    if fixed:
        task.update(source={'pending': True, 'project_revision': 1, 'operation_id': 'original',
            'job_id': 'check-' + 'a' * 40 + '-' + 'b' * 24, 'authorization_sha256': 'a' * 64,
            'verification_sha256': 'b' * 64, 'request_file_sha256': 'c' * 64, 'job_sha256': 'd' * 64,
            'candidate_sha': 'a' * 40}, wake_on_observe=True, recover_fixed_check_receipt=True)
    elif full_result:
        task.update(source={'kind': 'training_full_result', 'locator': locator}, recover_full_result_receipt=True)
    elif screen:
        task.update(source={'kind': 'training_screen_result', 'locator': locator}, recover_screen_receipt=True)
    else:
        locator.update(session_id='c'*32, lease_id='d'*64)
        task.update(source={'kind': 'training_gpu_release', 'locator': locator}, recover_release_receipt=True)
    records.validate_tasks([task])
    opening = {'project': 'demo', 'project_revision': 1, 'workflow_id': 'original-campaign',
               'registration': {'sha256': 'e'*64}, 'plan': {'tasks': [task]}}
    run = 'original-run'
    start = {'attempt': 'original'}
    waiting = None
    if fixed:
        intent = records.check_intent(opening, records.identity(start), run, task['task_id'], 'f' * 64,
                                      job={'status': 'queued'})
        waiting = {'intent': intent, 'attempt': records.update_attempt(intent,
                    'ergora-campaign-check:00112233-4455-4677-8899-001122334455')}
    grant = records.readback_grant(opening, run, task, records.check_receipt(waiting) if waiting else None)
    activity_id = records.readback_id(grant)
    worker, guard, model = [{'pid': process, 'boot_id': 'current-boot', 'start_ticks': '42'}
                            for process in (10001, 10002, 10003)]
    cleanup = {'activity_id': activity_id, 'reaped_at_monotonic': 22,
               'receipt': {'kind': 'supervised-process-cleanup', 'schema_version': 1, 'owner': guard,
                           'model': model, 'model_waited': True, 'remaining_children': [], 'returncode': 0}}
    observation = {'status': 'verified', 'project': 'demo', 'project_revision': 1,
                   'registration_sha256': 'e'*64, 'locator': locator, 'local_gpu_lease': None}
    if fixed:
        observation = {key: value for key, value in task['source'].items() if key != 'pending'}
        observation.update(project='demo', status='succeeded', stop_requested=False, cleanup_confirmed=True,
                           receipt_sha256='e' * 64, fixed_results_sha256='f' * 64)
        if case == 'pending':
            observation.update(status='attempted', cleanup_confirmed=None, receipt_sha256=None, fixed_results_sha256=None)
    elif full_result:
        observation.update(native_result_state='SUCCEEDED', **{field: 'f'*64 for field in records.TRAINING_RESULT_DIGESTS})
    elif screen:
        completed = case == 'exact_completed'
        observation.update(native_result_state='SCREEN_COMPLETED' if completed else 'SCREEN_REJECTED',
            decision='promising' if completed else 'rejected', performance_state='promising' if completed else 'unavailable',
            verification_experiment_id='alpha-full', full_execution_authorized=case == 'screen_cannot_authorize_full',
            diagnostics={'checks': [], 'checks_not_run': [], 'first_failure_ref': None, 'profile_receipt_ref': None},
            **dict.fromkeys(records.TRAINING_SCREEN_DIGESTS, 'f' * 64))
        if case == 'stale_screen_attempt':
            observation['locator'] = {**locator, 'attempt_sha256': 'f' * 64}
    else:
        observation['local_gpu_lease'] = {
            'status': 'released', 'read_only': True, 'request_id': '1'*64, 'request_sha256': '2'*64,
            **{key: locator[key] for key in ('session_id', 'lease_id', 'attempt_sha256')},
            'release_ref': {'sequence': 5, 'proof_ref': {'relative_path': f'proofs/{locator["lease_id"]}/stopped.json',
                                                        'raw_sha256': 'f'*64}}}
    result = {'activity_id': activity_id, 'reader_cleanup_sha256': records.identity(cleanup),
              'observation': observation}
    documents = {'readback-attempt': {'activity_id': activity_id, 'worker': worker, 'grant': grant},
                 'readback-guard': {'activity_id': activity_id, 'worker': worker, 'guard': guard,
                                    'deadline_monotonic': 40, 'work_cutoff_monotonic': 39},
                 'readback-result': result, 'readback-cleanup': cleanup}
    worker_observed = dict(worker)
    if case == 'original_worker_extra':
        worker['extra'] = True
    elif case == 'original_worker_padded_ticks':
        worker['start_ticks'] = '0' + worker_observed['start_ticks']
    elif case == 'original_worker_unicode_ticks':
        worker['start_ticks'] = '\u0664\u0662'
    elif case == 'original_worker_zero_ticks':
        worker['start_ticks'] = '0'
    if case == 'missing':
        del documents['readback-result']
    elif case == 'foreign_guard':
        documents['readback-guard']['guard'] = worker
    elif case == 'foreign_attempt':
        documents['readback-attempt']['activity_id'] = 'foreign-activity'
    elif case == 'unknown_lease':
        observation['local_gpu_lease'].update(status='unknown', release_ref=None)
    elif case == 'unreaped_child':
        cleanup['receipt']['model_waited'] = False
        result['reader_cleanup_sha256'] = records.identity(cleanup)
    files = SimpleNamespace(home=tmp_path, _read=documents.get, load=lambda: (opening, start, {'run_id': run}),
                            load_check=lambda *_, **__: waiting if case != 'missing_wait' else None,
                            load_stop=lambda *_: ({} if case == 'stop' else None, None, None))
    State(tmp_path)
    monkeypatch.setattr(readback, 'require_check_project', lambda *_: None)
    monkeypatch.setattr(readback.time, 'time', lambda: 41 if case == 'expired' else 30)

    monkeypatch.setattr(readback.time, 'monotonic', lambda: 30)

    def observe(pid):
        if pid == worker['pid'] and case == 'original_worker_live':
            return worker
        if pid == model['pid'] and case == 'original_reader_exited_unreaped':
            raise ValueError('Original process has exited')
        if pid in (worker['pid'], guard['pid'], model['pid']):
            raise FileNotFoundError
        return {'pid': pid, 'boot_id': 'current-boot', 'start_ticks': '100'}

    def observe_worker(pid):
        assert pid == worker['pid']
        if case in ('original_worker_live', 'original_worker_extra', 'original_worker_padded_ticks',
                    'original_worker_unicode_ticks'):
            return 'S', worker_observed
        if case == 'original_worker_exited':
            return 'Z', worker_observed
        if case == 'original_worker_unknown':
            raise PermissionError('Original process status could not be read')
        raise FileNotFoundError

    monkeypatch.setattr(readback.processes, 'identity', observe)
    monkeypatch.setattr(readback.processes, 'observe_process', observe_worker)
    recovery = records.receipt_recovery_id(grant)
    env = ActivityEnvironment()
    env.info = replace(env.info, workflow_id=opening['workflow_id'], workflow_run_id=run,
                       activity_id=recovery, activity_type=records.receipt_recovery_activity(task))
    handler = readback.CampaignReadback(files, opening, start, run)

    async def call():
        return await env.run(handler.recovery_activity_for(task), grant)

    if case in ('exact', 'exact_completed', 'original_worker_exited', 'original_worker_zero_ticks'):
        assert asyncio.run(call()) == {'recovery_activity_id': recovery, 'original_result': result,
                                       'recovery_receipt_sha256': records.identity(documents)}
    elif case == 'original_worker_unknown':
        with pytest.raises(PermissionError, match='could not be read'):
            asyncio.run(call())
    else:
        with pytest.raises(ValueError):
            asyncio.run(call())


@pytest.mark.parametrize('case', ('exact', 'success-without-result', 'published', 'live', 'foreign',
                                 'unknown', 'boot', 'unreaped', 'stop', 'cancel', 'cutoff', 'duplicate',
                                 'lock-release', 'lock-stop', 'lock-wall-cutoff', 'lock-monotonic-cutoff',
                                 'lock-cancel', 'lock-changed-proof'))
def test_full_result_reobservation_requires_a_closed_unpublished_reader(tmp_path, monkeypatch, case):
    pytest.importorskip('temporalio')
    from ergora.campaigns import readback, records
    from ergora.storage.state import file_lock

    original = {'run_id': 'original-run', 'due_at': 20, 'deadline_at': 40}
    opening, start = {'identity': 'original-opening'}, {'identity': 'original-start'}
    activity = records.readback_id(original)
    worker, guard, model = [{'pid': pid, 'boot_id': 'current-boot', 'start_ticks': '42'}
                            for pid in (10001, 10002, 10003)]
    documents = {
        'readback-attempt': {'grant': original, 'activity_id': activity, 'worker': worker},
        'readback-guard': {'activity_id': activity, 'worker': worker, 'guard': guard,
                           'deadline_monotonic': 40, 'work_cutoff_monotonic': 39},
        'readback-cleanup': {'activity_id': activity, 'reaped_at_monotonic': 22, 'receipt': {
            'kind': 'supervised-process-cleanup', 'schema_version': 1, 'owner': guard,
            'model': model, 'model_waited': True, 'remaining_children': [], 'returncode': -signal.SIGKILL}},
    }
    if case == 'success-without-result':
        documents['readback-cleanup']['receipt']['returncode'] = 0
    elif case == 'published':
        documents['readback-result'] = {'already': 'published'}
    elif case == 'boot':
        worker['boot_id'] = 'original-other-boot'
    elif case == 'unreaped':
        documents['readback-cleanup']['receipt']['model_waited'] = False
    elif case == 'cancel':
        documents['readback-cancel'] = {'activity_id': activity}
    elif case == 'duplicate':
        documents['reobservation-attempt'] = {'original': 'admission'}

    def write(name, packet, *, before_publish):
        before_publish()
        if name in documents:
            raise FileExistsError
        documents[name] = packet

    files = SimpleNamespace(lock=tmp_path / '.start.lock', _read=documents.get, write=write,
                            load=lambda: (opening, start, {'run_id': original['run_id']}),
                            load_stop=lambda *_: ({} if case == 'stop' else None, None, None))
    clock = {'wall': 30, 'monotonic': 39 if case == 'cutoff' else 30}
    monkeypatch.setattr(readback, 'time', SimpleNamespace(time=lambda: clock['wall'], monotonic=lambda: clock['monotonic']))

    def observe_worker(pid):
        assert pid == worker['pid']
        if case == 'live':
            return 'S', worker
        if case == 'foreign':
            return 'S', {**worker, 'start_ticks': '43'}
        if case == 'unknown':
            raise PermissionError('Original Worker state is unknown')
        raise FileNotFoundError

    def observe_other(pid):
        if pid == os.getpid():
            return {'pid': pid, 'boot_id': 'current-boot', 'start_ticks': '100'}
        raise FileNotFoundError

    monkeypatch.setattr(readback.processes, 'observe_process', observe_worker)
    monkeypatch.setattr(readback.processes, 'identity', observe_other)
    activity_runner = readback.CampaignReadback(files, opening, start, original['run_id'])
    packet = {'grant': original, 'activity_id': records.reobservation_id(original)}
    async def exercise():
        if not case.startswith('lock-'):
            return await activity_runner._admit_reobservation(original, packet)
        heartbeat = asyncio.Event()

        def observe_heartbeat(activity_id):
            assert activity_id == packet['activity_id']
            heartbeat.set()

        monkeypatch.setattr(readback.activity, 'heartbeat', observe_heartbeat)
        with file_lock(files.lock):
            admission = asyncio.create_task(activity_runner._admit_reobservation(original, packet))
            try:
                await asyncio.wait_for(heartbeat.wait(), 2)
                assert 'reobservation-attempt' not in documents and not admission.done()
                if case == 'lock-stop':
                    documents['stop-intent'] = {'original': 'stop'}
                elif case == 'lock-wall-cutoff':
                    clock['wall'] = 40
                elif case == 'lock-monotonic-cutoff':
                    clock['monotonic'] = 39
                elif case == 'lock-cancel':
                    admission.cancel()
                elif case == 'lock-changed-proof':
                    documents['readback-guard']['work_cutoff_monotonic'] = 38
                if case in ('lock-stop', 'lock-wall-cutoff', 'lock-monotonic-cutoff', 'lock-cancel'):
                    return await asyncio.wait_for(admission, 2)
            except BaseException:
                if not admission.done():
                    admission.cancel()
                    await asyncio.gather(admission, return_exceptions=True)
                raise
        return await asyncio.wait_for(admission, 2)

    if case in ('exact', 'lock-release'):
        before = records.identity(documents)
        assert asyncio.run(exercise()) == before
        assert documents['reobservation-attempt'] == {**packet, 'interruption_sha256': before}
    else:
        expected = asyncio.CancelledError if case == 'lock-cancel' else (ValueError, OSError)
        message = {'lock-stop': 'no longer admits',
                   'lock-wall-cutoff': 'original work cutoff',
                   'lock-monotonic-cutoff': 'original work cutoff',
                   'lock-changed-proof': 'proof changed while waiting'}.get(case)
        with pytest.raises(expected, match=message):
            asyncio.run(exercise())
        assert documents.get('reobservation-attempt') == ({'original': 'admission'} if case == 'duplicate' else None)


@pytest.mark.parametrize('phase', ('release', 'cutoff', 'stop_waiting', 'stop_acquired', 'stop_before_link', 'write_error'))
def test_guarded_result_publication_waits_only_for_its_original_lock_and_window(monkeypatch, phase):
    from contextlib import contextmanager

    pytest.importorskip('temporalio')
    from ergora.campaigns import readback

    clock = [0.]
    accesses, published = [], []
    acquired = prepared = False

    def sleep(seconds):
        assert 0 < seconds <= .025
        clock[0] += seconds

    @contextmanager
    def lock(path, *, blocking):
        nonlocal acquired
        assert path == 'original-lock' and blocking is False
        accesses.append(clock[0])
        if len(accesses) == 1 or phase == 'cutoff':
            raise BlockingIOError()
        acquired = True
        yield

    def stopped():
        return ((phase == 'stop_waiting' and bool(accesses))
                or (phase == 'stop_acquired' and acquired)
                or (phase == 'stop_before_link' and prepared))

    def write(name, record, *, before_publish):
        nonlocal prepared
        prepared = True
        if phase == 'write_error':
            raise BlockingIOError('original write failure')
        before_publish()
        published.append((name, record))

    monkeypatch.setattr(readback, 'time', SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    monkeypatch.setattr(readback, 'file_lock', lock)
    files = SimpleNamespace(lock='original-lock', write=write)
    result = {'activity_id': 'original'}
    if phase == 'release':
        readback._publish_guarded_result(files, result, .05, stopped)
        assert published == [('readback-result', result)]
    elif phase == 'cutoff':
        with pytest.raises(TimeoutError, match='publication cutoff'):
            readback._publish_guarded_result(files, result, .05, stopped)
        assert clock[0] == .05 and not prepared
    elif phase == 'write_error':
        with pytest.raises(BlockingIOError, match='original write failure'):
            readback._publish_guarded_result(files, result, .05, stopped)
    else:
        with pytest.raises(ValueError, match='no longer admits'):
            readback._publish_guarded_result(files, result, .05, stopped)
        assert prepared is (phase == 'stop_before_link')
    assert len(accesses) == (1 if phase == 'stop_waiting' else 2)
    if phase != 'release':
        assert not published


@pytest.mark.parametrize(('scope', 'fenced'), (
    ('record_only', set()),
    ('timed_recipient', set()),
    ('fixed_wake', {'root'}),
    ('training', {'root', 'fixed'}),
))
def test_pending_local_stop_closes_only_the_selected_observation_scope(scope, fenced):
    async def stop_receipt(*args):
        return None

    root = {'task_id': 'root', 'source': {'kind': 'training_full_result'} if scope == 'training' else {},
            'readback': {'due_at': 15, 'deadline_at': 20}}
    if scope in ('timed_recipient', 'fixed_wake'):
        root['recipient'] = {'intent_id': 'original-recipient'}
    if scope == 'fixed_wake':
        root['wake_on_observe'] = True
    opening = {'plan': {'tasks': [root, {'task_id': 'fixed'}]}}
    tasks = {task_id: {'status': 'ready', 'eligible': True} for task_id in ('root', 'fixed')}

    async def status(*args, **kwargs):
        return {'tasks': tasks, 'workflow_state_status': 'observed'}

    runtime = SimpleNamespace(RPC_SECONDS=1, read_stop=stop_receipt, runtime_status=status, RPCError=RuntimeError)
    handle = SimpleNamespace(run_id='original')
    description = SimpleNamespace(run_id='original', status=SimpleNamespace(name='RUNNING'))
    stop = ({'run_id': 'original'}, {'update_id': 'original-stop'}, None)
    output = {'attempt_sha256': 'digest', 'stop': application._stop_snapshot(
        stop, local_fence=scope != 'record_only')}
    result = asyncio.run(application._observe(runtime, output, None, handle, description, opening, stop, True))
    assert result['stop'].get('local_fence_saved', False) is (scope != 'record_only')
    assert result['stop']['remote_status'] == 'not_found'
    assert result['tasks'] == {
        task_id: {'status': 'ready', 'eligible': task_id not in fenced} for task_id in ('root', 'fixed')
    }


@pytest.mark.parametrize('view', ('live', 'history', 'missing', 'wake-contradictory'))
def test_training_task_view_retains_verified_history_without_live_admission(view):
    kind = 'training_full_result' if view == 'wake-contradictory' else 'training_gpu_release'
    root = {'task_id': 'training', 'depends_on': [], 'source': {'kind': kind},
            'readback': {'due_at': 15, 'deadline_at': 20}}
    dependent = {'task_id': 'fixed', 'depends_on': ['training'], 'source': {}}
    opening = {'plan': {'tasks': [root, dependent]}}
    handle = SimpleNamespace(run_id='original')
    description = SimpleNamespace(run_id='original', status=SimpleNamespace(name='RUNNING'))
    live = {'training': {'status': 'observed', 'eligible': False}, 'fixed': {'status': 'ready', 'eligible': True}}
    completion = {'task_id': 'training', 'activity_id': 'original-read', 'completed_event_id': 13}
    terminal = {'status': 'timed_out', 'terminal_event_id': 10}

    async def original(client, plan, attempt, run):
        assert (plan, run) == (opening, 'original')
        return handle, description

    async def state(*args, **kwargs):
        if view == 'live':
            return {'workflow_state_status': 'observed', 'tasks': live}
        return {'workflow_state_status': 'unavailable'}

    async def history(client, selected, plan, commands):
        assert (selected, plan, commands) == (handle, opening, ())
        if view == 'wake-contradictory':
            pytest.importorskip('temporalio')
            from ergora.campaigns.workflow import WakeHistoryConflict

            raise WakeHistoryConflict(ValueError('Wake start is contradictory'), ({}, completion, terminal, None))
        return {}, None if view == 'missing' else completion, None, None, None, None

    runtime = SimpleNamespace(RPC_SECONDS=1, original=original, runtime_status=state,
                              read_task_history=history, RPCError=RuntimeError)
    initial = {'attempt_sha256': 'digest', 'workflow_state_status': 'not_observed'}
    result = asyncio.run(application._read_original(runtime, initial, opening, {}, 'original',
                                                    client=object(), read_state=True))
    if view == 'live':
        assert result['tasks'] == live
    elif view in ('history', 'wake-contradictory'):
        assert result['workflow_state_status'] == 'unavailable'
        assert result['readback_completion'] == completion
        assert result['tasks'] == {'training': {**root, 'status': 'observed', 'receipt': None,
                                               'eligible': False, 'state_source': 'history'}}
        if view == 'wake-contradictory':
            assert result['task_observation_history_status'] == 'contradictory'
            assert result['readback_terminal'] == terminal
            assert 'recipient_history' not in result and 'recipient' not in result['readback_completion']
            assert '_wake_history_conflict' not in result
    else:
        assert 'tasks' not in result
        assert 'readback_completion' not in result


@pytest.mark.parametrize('case', ('failed', 'unbounded_cause', 'timed_out', 'before_start_timeout',
                                 'schedule_to_start_after_start', 'heartbeat_without_start', 'canceled',
                                 'cancel_without_start', 'request_before_start', 'missing_cancel_request',
                                 'foreign_cancel_request', 'wrong_cancel_link', 'wrong_cancel_event_type',
                                 'wrong_schedule_event_type', 'wrong_start_event_type', 'wrong_terminal_event_type',
                                 'missing', 'unavailable', 'foreign_schedule', 'foreign_start',
                                 'foreign_start_standard', 'wrong_attempt', 'duplicate', 'live'))
def test_full_result_history_exposes_only_exact_terminal_blocker(case):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType, TimeoutType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns import records, workflow

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'training-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a'*64, 'attempt_sha256': 'b'*64}
    root = {'task_id': 'full', 'depends_on': [], 'source': {'kind': 'training_full_result', 'locator': locator},
            'readback': {'due_at': 100, 'deadline_at': 120}}
    child = {'task_id': 'fixed', 'depends_on': ['full'], 'source': {}}
    opening = {'workflow_id': 'campaign', 'task_queue': 'original-queue', 'plan': {'tasks': [root, child]}}
    run = 'original-run'
    grant = records.readback_grant(opening, run, root, None)
    activity_id = records.readback_id(grant)
    live_tasks = {'full': {'status': 'waiting_job', 'eligible': False},
                  'fixed': {'status': 'waiting_dependencies', 'eligible': False}}
    typed = {'kind': 'application', 'type': 'ReaderUnavailable', 'non_retryable': True}

    def event(event_id, kind, attributes, *, declared=None):
        return HistoryEvent(event_id=event_id,
                            event_type=EventType.Value('EVENT_TYPE_ACTIVITY_TASK_' + (declared or kind)),
                            **{f'activity_task_{kind.lower()}_event_attributes': attributes})

    async def exercise():
        converter = DataConverter.default
        events = [event(11, 'SCHEDULED', {
            'activity_id': activity_id, 'activity_type': {'name': records.TRAINING_READBACK_ACTIVITY},
            'task_queue': {'name': opening['task_queue']}, 'retry_policy': {'maximum_attempts': 1},
            'input': {'payloads': await converter.encode([grant])}},
            declared='FAILED' if case == 'wrong_schedule_event_type' else None)]
        start = None if case in ('before_start_timeout', 'heartbeat_without_start', 'cancel_without_start') else 12
        if case == 'request_before_start':
            start = 14
        if start is not None:
            events.append(event(start, 'STARTED', {'scheduled_event_id': 11, 'attempt': 2 if case == 'wrong_attempt' else 1},
                                declared='FAILED' if case == 'wrong_start_event_type' else None))
        terminal_fields = {'scheduled_event_id': 11, 'started_event_id': start or 0}
        terminal_id = 13
        if case in ('foreign_start', 'foreign_start_standard'):
            terminal_fields['started_event_id'] = 99
        if case == 'foreign_schedule':
            terminal_fields['scheduled_event_id'] = 99
        if case in ('timed_out', 'before_start_timeout', 'schedule_to_start_after_start', 'heartbeat_without_start'):
            cause = {'before_start_timeout': 'SCHEDULE_TO_CLOSE',
                     'schedule_to_start_after_start': 'SCHEDULE_TO_START'}.get(case, 'HEARTBEAT')
            events.append(event(13, 'TIMED_OUT', {
                **terminal_fields, 'failure': {'timeout_failure_info': {
                    'timeout_type': TimeoutType.Value('TIMEOUT_TYPE_' + cause)}}}))
            disposition, detail = 'timed_out', {'kind': 'timeout', 'type': cause}
        elif case in ('canceled', 'cancel_without_start', 'request_before_start', 'missing_cancel_request',
                      'foreign_cancel_request', 'wrong_cancel_link', 'wrong_cancel_event_type'):
            terminal_id = 15 if case == 'request_before_start' else 14
            if case != 'missing_cancel_request':
                events.append(event(13, 'CANCEL_REQUESTED', {
                    'scheduled_event_id': 99 if case == 'foreign_cancel_request' else 11,
                    'workflow_task_completed_event_id': 10},
                    declared='FAILED' if case == 'wrong_cancel_event_type' else None))
            events.append(event(terminal_id, 'CANCELED', {
                **terminal_fields, 'latest_cancel_requested_event_id': 99 if case == 'wrong_cancel_link' else 13}))
            disposition, detail = 'cancelled', None
        else:
            error_type = '/private/' + 'unbounded'*20 if case == 'unbounded_cause' else typed['type']
            if case not in ('missing', 'unavailable'):
                events.append(event(13, 'FAILED', {
                    **terminal_fields, 'failure': {'message': 'private reader output',
                        'stack_trace': '/private/stack.py', 'application_failure_info': {
                            'type': error_type, 'non_retryable': True}}},
                    declared='COMPLETED' if case == 'wrong_terminal_event_type' else None))
            if case == 'duplicate':
                events.append(event(14, 'FAILED', terminal_fields))
            disposition = 'failed'
            detail = {key: value for key, value in typed.items() if key != 'type'} if case == 'unbounded_cause' else typed

        class Handle:
            id = opening['workflow_id']
            run_id = run

            async def fetch_history_events(self, *, rpc_timeout):
                if case == 'unavailable':
                    raise TimeoutError('original History reader unavailable')
                for entry in sorted(events, key=lambda item: item.event_id):
                    yield entry

        async def original(*_):
            return Handle(), SimpleNamespace(run_id=run, status=SimpleNamespace(name='RUNNING'))

        async def live_state(*_, **__):
            if case == 'live':
                return {'workflow_state_status': 'observed', 'tasks': live_tasks}
            return {'workflow_state_status': 'unavailable'}

        runtime = SimpleNamespace(RPC_SECONDS=1, original=original, runtime_status=live_state,
                                  read_task_history=workflow.read_task_history, RPCError=RuntimeError)
        client = SimpleNamespace(data_converter=converter, namespace='default')
        observed = await application._read_original(runtime, {'attempt_sha256': 'original'}, opening, {}, run,
            client=client, read_state=True, include_task_history=case != 'foreign_start_standard')
        assert 'readback_completion' not in observed
        if case == 'live':
            assert observed['tasks'] == live_tasks
        else:
            assert 'tasks' not in observed
        if case in ('foreign_start', 'foreign_start_standard', 'wrong_attempt', 'duplicate', 'heartbeat_without_start',
                    'schedule_to_start_after_start', 'missing_cancel_request', 'foreign_cancel_request', 'wrong_cancel_link',
                    'wrong_cancel_event_type', 'wrong_schedule_event_type', 'wrong_start_event_type', 'wrong_terminal_event_type'):
            assert observed['task_observation_history_status'] == 'contradictory'
            assert 'readback_terminal' not in observed
        elif case in ('missing', 'unavailable', 'foreign_schedule'):
            assert observed['readback_history_status'] == ('unavailable' if case == 'unavailable' else 'unresolved')
            assert 'readback_terminal' not in observed
        else:
            expected = {'status': disposition, 'run_id': run, 'task_id': 'full', 'activity_id': activity_id,
                        'source_sha256': grant['source_sha256'], 'scheduled_event_id': 11, 'started_event_id': start,
                        'terminal_event_id': terminal_id}
            if disposition == 'cancelled':
                expected['cancel_requested_event_id'] = 13
            if detail is not None:
                expected['cause'] = detail
            assert observed['readback_terminal'] == expected

    asyncio.run(exercise())


@pytest.mark.parametrize('case', ('heartbeat', 'scheduled-only', 'started-only', 'before-start', 'foreign-schedule',
                                 'receipt-failure', 'cancelled', 'missing-cancel', 'wrong-grant', 'wrong-start',
                                 'wrong-attempt', 'wrong-type', 'duplicate-terminal', 'wrong-original-timeout',
                                 'wrong-original-start'))
def test_full_result_followup_terminal_is_separate_read_only_history(case):
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType, TimeoutType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns import records, workflow

    locator = {'experiment_id': 'alpha', 'workflow_id': 'perf-experiment/alpha',
               'run_id': 'training-run', 'job_id': 'local-perf-alpha',
               'native_request_sha256': 'a'*64, 'attempt_sha256': 'b'*64}
    root = {'task_id': 'full', 'depends_on': [], 'source': {'kind': 'training_full_result', 'locator': locator},
            'readback': {'due_at': 100, 'deadline_at': 120}}
    option = 'recover_full_result_receipt' if case == 'receipt-failure' else 'reobserve_full_result_after_reader_loss'
    root[option] = True
    opening = {'workflow_id': 'campaign', 'task_queue': 'original-queue', 'plan': {'tasks': [root]}}
    run = 'original-run'
    grant = records.readback_grant(opening, run, root, None)
    activity_id = records.readback_id(grant)
    followup_id = records.readback_followup_id(root, grant)
    followup_type = records.readback_followup_activity(root)
    live_tasks = {'full': {'status': 'waiting_job', 'eligible': False}}

    def event(event_id, kind, attributes, *, declared=None):
        return HistoryEvent(event_id=event_id,
                            event_type=EventType.Value('EVENT_TYPE_ACTIVITY_TASK_' + (declared or kind)),
                            **{f'activity_task_{kind.lower()}_event_attributes': attributes})

    async def exercise():
        converter = DataConverter.default

        async def scheduled(ident, action, payload):
            return {'activity_id': ident, 'activity_type': {'name': action},
                    'task_queue': {'name': opening['task_queue']}, 'retry_policy': {'maximum_attempts': 1},
                    'input': {'payloads': await converter.encode([payload])}}

        def timeout(scheduled_id, started_id, cause):
            return {'scheduled_event_id': scheduled_id, 'started_event_id': started_id,
                    'failure': {'timeout_failure_info': {'timeout_type': TimeoutType.Value('TIMEOUT_TYPE_' + cause)}}}

        initial_cause = 'START_TO_CLOSE' if case == 'wrong-original-timeout' else 'HEARTBEAT'
        initial_start = 98 if case == 'wrong-original-start' else 12
        following_grant = {**grant, 'run_id': 'foreign'} if case == 'wrong-grant' else grant
        events = [event(11, 'SCHEDULED', await scheduled(activity_id, records.TRAINING_READBACK_ACTIVITY, grant)),
                  event(12, 'STARTED', {'scheduled_event_id': 11, 'attempt': 1}),
                  event(13, 'TIMED_OUT', timeout(11, initial_start, initial_cause)),
                  event(19, 'SCHEDULED', await scheduled(followup_id, followup_type, following_grant))]
        start = None if case in ('scheduled-only', 'before-start') else 20
        if start is not None:
            events.append(event(start, 'STARTED', {'scheduled_event_id': 19, 'attempt': 2 if case == 'wrong-attempt' else 1}))
        terminal_id, expected_status = 21, 'timed_out'
        cause = {'kind': 'timeout', 'type': 'HEARTBEAT'}
        if case == 'receipt-failure':
            events.append(event(21, 'FAILED', {'scheduled_event_id': 19, 'started_event_id': start, 'failure': {
                'message': 'private reader output', 'application_failure_info': {
                    'type': '/private/unsanitized-type', 'non_retryable': True}}}))
            expected_status, cause = 'failed', {'kind': 'application', 'non_retryable': True}
        elif case in ('cancelled', 'missing-cancel'):
            if case == 'cancelled':
                events.append(event(21, 'CANCEL_REQUESTED', {'scheduled_event_id': 19,
                                                              'workflow_task_completed_event_id': 18}))
            terminal_id, expected_status, cause = 22, 'cancelled', None
            events.append(event(22, 'CANCELED', {'scheduled_event_id': 19, 'started_event_id': start,
                                                  'latest_cancel_requested_event_id': 21}))
        elif case not in ('scheduled-only', 'started-only'):
            if case == 'before-start':
                cause = {'kind': 'timeout', 'type': 'SCHEDULE_TO_CLOSE'}
            event_attributes = timeout(99 if case == 'foreign-schedule' else 19,
                                       98 if case == 'wrong-start' else start or 0, cause['type'])
            finished = event(21, 'TIMED_OUT', event_attributes, declared='FAILED' if case == 'wrong-type' else None)
            # Terminal timeouts can be recorded after the configured success cutoff.
            finished.event_time.seconds = 123
            events.append(finished)
            if case == 'duplicate-terminal':
                events.append(event(22, 'TIMED_OUT', event_attributes))

        class Handle:
            id = opening['workflow_id']
            run_id = run

            async def fetch_history_events(self, *, rpc_timeout):
                for entry in events:
                    yield entry

        async def original(*_):
            return Handle(), SimpleNamespace(run_id=run, status=SimpleNamespace(name='RUNNING'))

        async def state(*_, **__):
            return {'workflow_state_status': 'observed', 'tasks': live_tasks}

        runtime = SimpleNamespace(RPC_SECONDS=1, original=original, runtime_status=state,
                                  read_task_history=workflow.read_task_history, RPCError=RuntimeError)
        client = SimpleNamespace(data_converter=converter, namespace='default')
        stop = {'status': 'observed', 'receipt': {'decision': 'accepted'}}
        view = await application._read_original(runtime, {'attempt_sha256': 'original', 'stop': stop}, opening, {}, run,
                                               client=client, read_state=True)
        assert view['tasks'] == live_tasks and view['stop'] == stop
        assert 'readback_completion' not in view and 'recipient_history' not in view
        if case == 'wrong-original-start':
            assert view['task_observation_history_status'] == 'contradictory'
            assert 'readback_terminal' not in view and 'readback_followup_terminal' not in view
            return
        assert view['readback_terminal'] == {
            'status': 'timed_out', 'run_id': run, 'task_id': 'full', 'activity_id': activity_id,
            'source_sha256': grant['source_sha256'], 'scheduled_event_id': 11, 'started_event_id': 12,
            'terminal_event_id': 13, 'cause': {'kind': 'timeout', 'type': initial_cause},
        }
        rejected = {'missing-cancel', 'wrong-grant', 'wrong-start', 'wrong-attempt', 'wrong-type',
                    'duplicate-terminal', 'wrong-original-timeout'}
        if case in rejected:
            assert view['task_observation_history_status'] == 'contradictory'
            assert 'readback_followup_terminal' not in view
            return
        if case in ('scheduled-only', 'started-only', 'foreign-schedule'):
            assert 'readback_followup_terminal' not in view
            return
        expected = {'status': expected_status, 'run_id': run, 'task_id': 'full', 'activity_id': followup_id,
                    'activity_type': followup_type, 'source_sha256': grant['source_sha256'],
                    'original_timeout_event_id': 13, 'scheduled_event_id': 19, 'started_event_id': start,
                    'terminal_event_id': terminal_id}
        if cause is not None:
            expected['cause'] = cause
        if case == 'cancelled':
            expected['cancel_requested_event_id'] = 21
        assert view['readback_followup_terminal'] == expected

    asyncio.run(exercise())


@pytest.mark.parametrize('history', ('absent', 'different', 'exact'))
@pytest.mark.parametrize('kind', ('training_full_result', 'training_screen_result', 'training_gpu_release'))
def test_training_recipient_binds_original_wake_history_before_reservation(monkeypatch, history, kind):
    pytest.importorskip('temporalio')
    from ergora.campaigns.recipient import CodexRecipient

    task = {'source': {'kind': kind}, 'readback': {}, 'recipient': {}}
    opening = {'plan': {'tasks': [task]}}
    intent = {'source': {'native_result_sha256': 'a'*64}, 'wake_id': 'original-wake'}
    delivered = []

    async def history_read(commands):
        assert commands == ()
        if history == 'absent':
            return None
        return {'intent': intent if history == 'exact' else {**intent, 'wake_id': 'different-wake'}}

    worker = CodexRecipient(None, opening, 'attempt', 'run', read_wake_history=history_read)
    monkeypatch.setattr(worker, '_deliver', delivered.append)
    if history == 'exact':
        asyncio.run(worker._deliver_verified(intent))
        assert delivered == [intent]
    else:
        with pytest.raises(ValueError, match='lacks its verified original result and schedule'):
            asyncio.run(worker._deliver_verified(intent))
        assert not delivered


@pytest.mark.parametrize('waiting_events', ({}, {'waiting_accepted_event_id': 9, 'waiting_completed_event_id': 35},
                                               {'waiting_accepted_event_id': 9, 'waiting_completed_event_id': 10}))
def test_fixed_receipt_recovery_recipient_requires_the_verified_wait(monkeypatch, waiting_events):
    pytest.importorskip('temporalio')
    from ergora.campaigns.recipient import CodexRecipient

    task = {'source': {'pending': True}, 'readback': {}, 'recipient': {}, 'recover_fixed_check_receipt': True}
    opening = {'plan': {'tasks': [task]}}
    waiting = {'attempt': 'original-wait'}
    intent = {'source': {'recovery_activity_id': 'original-recovery'}, 'wake_id': 'original-wake'}
    delivered = []

    def load_check(selected_opening, start, run, selected_task, **options):
        assert (selected_opening, start, run, selected_task, options) == (opening, 'start', 'run', task, {'waiting': True})
        return waiting

    async def history_read(commands):
        assert commands == (waiting,)
        return {'intent': intent, 'scheduled_event_id': 32, **waiting_events}

    worker = CodexRecipient(SimpleNamespace(load_check=load_check), opening, 'start', 'run', read_wake_history=history_read)
    monkeypatch.setattr(worker, '_deliver', delivered.append)
    if waiting_events.get('waiting_completed_event_id') == 10:
        asyncio.run(worker._deliver_verified(intent))
        assert delivered == [intent]
    else:
        with pytest.raises(ValueError, match='lacks its verified original waiting Update'):
            asyncio.run(worker._deliver_verified(intent))
        assert not delivered


def _acceptance_evidence(
    parent_task_id: str,
    work_unit_id: str,
    attempt_id: str,
    receipt_char: str,
    *,
    producer: str = 'agent-owner',
    producer_role: str = 'work_unit_owner',
    scope: str = 'work_unit_verification',
    **extra,
):
    return {
        'producer': producer,
        'producer_role': producer_role,
        'task_id': parent_task_id,
        'work_unit_id': work_unit_id,
        'attempt_id': attempt_id,
        'receipt_sha256': receipt_char * 64,
        'scope': scope,
        **extra,
    }


def _acceptance_successor(project: str, parent_task_id: str, revision: int, obligation_id: str, **overrides):
    base = {
        'successor_key': {
            'project': project,
            'parent_task_id': parent_task_id,
            'contract_revision': revision,
            'obligation_id': obligation_id,
        },
        'owner': 'agent-b',
        'scope': 'single-gpu-minimal-repro',
        'verifiable_endpoint': 'receipt://single-gpu-repro-v1',
    }
    return {**base, **overrides}


def _acceptance_plan(expiry: int, *, project: str = 'demo', paused: bool = False):
    contracts = [
        {
            'parent_task_id': 'task-moe',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator', 'reviewer-a'],
            'declared_obligations': ['ob-single-gpu', 'ob-followup'],
            'allow_negative_work_unit_closure': True,
            'allow_legitimate_negative_closure': False,
            'owner': 'orchestrator',
            'paused': paused,
            'required_work_units': ['wu-pass'],
        },
        {
            'parent_task_id': 'task-variant',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator'],
            'declared_obligations': [],
            'allow_negative_work_unit_closure': True,
            'allow_legitimate_negative_closure': True,
        },
        {
            'parent_task_id': 'task-ci-human',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator'],
            'declared_obligations': ['ob-ci-retry'],
            'allow_negative_work_unit_closure': False,
            'allow_legitimate_negative_closure': False,
            'target_head_sha': 'a' * 40,
            'required_human_approval': {
                'approver': 'human-lead',
                'plan_sha256': 'b' * 64,
                'candidate_sha': 'c' * 40,
            },
        },
    ]
    return {
        'schema_version': 1,
        'goal': 'Durable task acceptance and continuation',
        'acceptance': 'Record auditable parent and work-unit acceptance decisions',
        'evidence_format': 'original Temporal History',
        'baseline_commit': 'f' * 40,
        'limits': {'expires_at': expiry},
        'acceptance_contracts': contracts,
    }


def _acceptance_opening(plan: dict, *, project: str = 'demo', campaign: str = 'acc-demo'):
    return {
        'schema_version': 1,
        'mode': 'record_only',
        'control_home': '/tmp/ergora-test',
        'project': project,
        'project_revision': 2,
        'campaign': campaign,
        'actor': {'assurance': 'local-process-only', 'euid': os.geteuid()},
        'plan': plan,
        'plan_sha256': '1' * 64,
        'plan_document_sha256': '2' * 64,
        'creation_id': '11111111-1111-4111-8111-111111111111',
        'workflow_id': f'ergora-campaign:{project}:{campaign}',
        'task_queue': 'research',
        'scheduler': {'tool': 'temporal', 'address': '127.0.0.1:7233', 'namespace': 'default', 'task_queue': 'research'},
        'registration': {'sha256': '3' * 64, 'path': '/tmp/project.json'},
    }


def _acceptance_cmd(opening: dict, start_sha: str, run_id: str, command_id: str, decision: dict):
    from ergora.campaigns import records

    intent = records.acceptance_intent(opening, start_sha, run_id, decision)
    return {'intent': intent, 'attempt': records.update_attempt(intent, records.ACCEPTANCE_UPDATE_PREFIX + command_id)}


def test_task_acceptance_contracts_dedup_transitions_and_invariants():
    from ergora.campaigns import records

    expiry = int(time.time()) + 3600
    plan = _acceptance_plan(expiry)
    records.validate_plan(plan)
    opening = _acceptance_opening(plan)
    start_sha = '4' * 64
    run_id = '22222222-2222-4222-8222-222222222222'

    # Cross-project successor_key isolation
    k_demo = records.successor_dedup_key({
        'project': 'demo', 'parent_task_id': 'task-moe', 'contract_revision': 1, 'obligation_id': 'ob-single-gpu',
    })
    k_other = records.successor_dedup_key({
        'project': 'other', 'parent_task_id': 'task-moe', 'contract_revision': 1, 'obligation_id': 'ob-single-gpu',
    })
    assert k_demo != k_other

    # 1) open_waiting -> open_with_successors + dual independent negative proof deduplication
    dec_wait = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-screen', 'work_unit_disposition': 'inconclusive_retained',
        'parent_outcome': 'open_waiting', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-moe', 'wu-screen', 'att-0', '1')],
        'successor_intents': [],
        'explicit_wait': {'owner': 'orchestrator', 'unblock_condition': 'dual-chunk-complete', 'reason': 'await_proof'},
    }
    dec_neg_1 = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-dual-chunk', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-moe', 'wu-dual-chunk', 'att-1', '2')],
        'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
        'explicit_wait': None,
        'resource_releases': [{'resource_kind': 'gpu_lease', 'resource_id': 'lease-1', 'receipt_sha256': 'a' * 64}],
    }
    dec_neg_2 = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-delayed-wgrad', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'reviewer-a',
        'evidence_refs': [_acceptance_evidence('task-moe', 'wu-delayed-wgrad', 'att-2', '3')],
        'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
        'explicit_wait': None,
        'resource_releases': [{'resource_kind': 'gpu_lease', 'resource_id': 'lease-2', 'receipt_sha256': 'b' * 64}],
    }
    cmd_wait = _acceptance_cmd(opening, start_sha, run_id, 'cmd-wait', dec_wait)
    cmd_neg_1 = _acceptance_cmd(opening, start_sha, run_id, 'cmd-neg-1', dec_neg_1)
    cmd_neg_2 = _acceptance_cmd(opening, start_sha, run_id, 'cmd-neg-2', dec_neg_2)

    proj = records.acceptance_projection(opening, start_sha, run_id, [cmd_wait, cmd_neg_1, cmd_neg_1, cmd_neg_2])
    moe = proj['task-moe']
    assert moe['parent_outcome'] == 'open_with_successors'
    assert moe['explicit_wait'] is None
    assert len(moe['evidence_by_id']) == 3
    assert len(moe['decisions_by_update_id']) == 3
    assert len(moe['successors_by_key']) == 1
    succ = moe['successors_by_key'][k_demo]
    assert len(succ['depends_on_evidence_ref_ids']) == 2
    assert succ['launch_permitted'] is True and succ['claim_state'] == 'pending_claim'
    assert len(moe['resource_releases']) == 2

    # 2) Same command_id with conflicting payload refused
    cmd_conflict = _acceptance_cmd(opening, start_sha, run_id, 'cmd-neg-1', {**dec_neg_1, 'decided_by': 'reviewer-a'})
    with pytest.raises(ValueError, match='conflicts with its original recorded decision'):
        records.acceptance_projection(opening, start_sha, run_id, [cmd_neg_1, cmd_conflict])

    # 3) Conflicting successor owner/scope for existing successor_key refused
    dec_bad_succ = {
        **dec_neg_2,
        'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu', owner='other-agent')],
    }
    cmd_bad_succ = _acceptance_cmd(opening, start_sha, run_id, 'cmd-bad-succ', dec_bad_succ)
    with pytest.raises(ValueError, match='Conflicting successor owner'):
        records.acceptance_projection(opening, start_sha, run_id, [cmd_neg_1, cmd_bad_succ])

    same_key_changed_budget = {**dec_neg_2, 'successor_intents': [
        _acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu', budget={'timeout_seconds': 200}),
    ]}
    with pytest.raises(ValueError, match='Conflicting successor'):
        records.acceptance_projection(opening, start_sha, run_id, [
            cmd_neg_1, _acceptance_cmd(opening, start_sha, run_id, 'cmd-budget', same_key_changed_budget),
        ])
    waiting_again = records.acceptance_projection(opening, start_sha, run_id, [cmd_neg_1, cmd_wait])['task-moe']
    assert waiting_again['successors_by_key'][k_demo]['launch_block_reason'] == 'acceptance_waiting'
    passed_unit = {**dec_wait, 'work_unit_id': 'wu-pass',
                   'evidence_refs': [_acceptance_evidence('task-moe', 'wu-pass', 'att-pass', '8')]}
    outcome = {**dec_wait, 'work_unit_disposition': 'accepted_work_unit', 'parent_outcome': 'accepted',
               'successor_intents': [], 'explicit_wait': None}
    finish = _acceptance_cmd(opening, start_sha, run_id, 'cmd-finish', outcome)
    with pytest.raises(ValueError, match='missing required work unit evidence'):
        records.acceptance_projection(opening, start_sha, run_id, [
            _acceptance_cmd(opening, start_sha, run_id, 'cmd-inconclusive', passed_unit), finish,
        ])
    unrelated = {**passed_unit, 'work_unit_disposition': 'accepted_work_unit', 'evidence_refs': dec_wait['evidence_refs']}
    with pytest.raises(ValueError, match='missing required work unit evidence'):
        records.acceptance_projection(opening, start_sha, run_id, [
            _acceptance_cmd(opening, start_sha, run_id, 'cmd-inconclusive', passed_unit),
            _acceptance_cmd(opening, start_sha, run_id, 'cmd-unrelated', unrelated), finish,
        ])
    proved = _acceptance_cmd(opening, start_sha, run_id, 'cmd-passed',
                             {**passed_unit, 'work_unit_disposition': 'accepted_work_unit'})
    terminal = records.acceptance_projection(opening, start_sha, run_id, [cmd_neg_1, proved, finish])['task-moe']
    assert terminal['successors_by_key'][k_demo]['launch_block_reason'] == 'acceptance_terminal'

    # 4) Negative Work Unit disposition cannot mark parent_outcome='accepted'
    dec_bad_accept = {
        **dec_neg_1, 'parent_outcome': 'accepted', 'successor_intents': [], 'explicit_wait': None,
    }
    with pytest.raises(ValueError, match='cannot mark the parent task accepted'):
        records.validate_acceptance_command(
            opening, start_sha, run_id, _acceptance_cmd(opening, start_sha, run_id, 'cmd-bad-acc', dec_bad_accept)
        )

    # 5) Terminal immutability: once closed_legitimately, another command_id cannot overwrite
    dec_variant_close = {
        'parent_task_id': 'task-variant', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-variant-1', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'closed_legitimately', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-variant', 'wu-variant-1', 'att-v1', '4')],
        'successor_intents': [], 'explicit_wait': None,
    }
    cmd_variant_1 = _acceptance_cmd(opening, start_sha, run_id, 'cmd-variant-1', dec_variant_close)
    cmd_variant_2 = _acceptance_cmd(opening, start_sha, run_id, 'cmd-variant-2', {
        **dec_variant_close, 'work_unit_id': 'wu-variant-reopen', 'work_unit_disposition': 'accepted_work_unit',
        'parent_outcome': 'accepted',
    })
    with pytest.raises(ValueError, match='Terminal parent task acceptance decision cannot be overwritten'):
        records.acceptance_projection(opening, start_sha, run_id, [cmd_variant_1, cmd_variant_2])

    # 6) Trusted authenticated_actor binding
    records.validate_acceptance_command(opening, start_sha, run_id, cmd_neg_1, authenticated_actor='orchestrator')
    with pytest.raises(ValueError, match='Authenticated caller identity'):
        records.validate_acceptance_command(opening, start_sha, run_id, cmd_neg_1, authenticated_actor='reviewer-a')
    with pytest.raises(ValueError, match='Authenticated caller identity'):
        records.validate_acceptance_command(opening, start_sha, run_id, cmd_neg_1, authenticated_actor='intruder')

    # 7) CI target_head_sha & human_plan_approval anti-forgery
    bad_ci = {
        'parent_task_id': 'task-ci-human', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-ci', 'work_unit_disposition': 'accepted_work_unit',
        'parent_outcome': 'accepted', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence(
            'task-ci-human', 'wu-ci', 'att-ci', '5', producer='github-actions', producer_role='ci_provider',
            head_sha='9' * 40,
        )],
        'successor_intents': [], 'explicit_wait': None,
    }
    with pytest.raises(ValueError, match='target_head_sha'):
        records.validate_acceptance_command(
            opening, start_sha, run_id, _acceptance_cmd(opening, start_sha, run_id, 'cmd-bad-ci', bad_ci)
        )
    forged_human = {
        **bad_ci,
        'evidence_refs': [
            _acceptance_evidence(
                'task-ci-human', 'wu-ci', 'att-ci', '5', producer='github-actions', producer_role='ci_provider',
                head_sha='a' * 40,
            ),
            _acceptance_evidence(
                'task-ci-human', 'wu-human', 'att-h', '6', producer='reviewer-bot', producer_role='reviewer',
                scope='human_plan_approval', plan_sha256='b' * 64, candidate_sha='c' * 40, decision_id='dec-1',
            ),
        ],
    }
    with pytest.raises(ValueError, match='Non-human producer cannot supply human_plan_approval'):
        records.validate_acceptance_command(
            opening, start_sha, run_id, _acceptance_cmd(opening, start_sha, run_id, 'cmd-forged-h', forged_human)
        )
    valid_ci_human = {
        **bad_ci,
        'evidence_refs': [
            _acceptance_evidence(
                'task-ci-human', 'wu-ci', 'att-ci', '5', producer='github-actions', producer_role='ci_provider',
                head_sha='a' * 40,
            ),
            _acceptance_evidence(
                'task-ci-human', 'wu-human', 'att-h', '6', producer='human-lead', producer_role='human_approver',
                scope='human_plan_approval', plan_sha256='b' * 64, candidate_sha='c' * 40, decision_id='dec-1',
            ),
        ],
    }
    records.validate_acceptance_command(
        opening, start_sha, run_id, _acceptance_cmd(opening, start_sha, run_id, 'cmd-valid-ci', valid_ci_human)
    )

    # 8) Derived live STOP / expiry / authority_revoked / paused never rewrite historical decisions
    for flag, expected_reason in (
        ({'stop_requested': True}, 'stop_requested'),
        ({'authority_revoked': True}, 'authority_revoked'),
        ({'expired': True}, 'deadline_expired'),
    ):
        fenced = records.acceptance_projection(opening, start_sha, run_id, [cmd_neg_1, cmd_variant_1], **flag)
        assert fenced['task-moe']['parent_outcome'] == 'open_with_successors'
        assert fenced['task-variant']['parent_outcome'] == 'closed_legitimately'
        assert fenced['task-moe']['launch_permitted'] is False
        assert fenced['task-moe']['launch_block_reason'] == expected_reason
        assert fenced['task-moe']['successors_by_key'][k_demo]['claim_state'] == 'fenced_no_launch'

    # 9) Declared plan task observed_receipts SHA pinning refuses missing or forged receipts
    source = dict.fromkeys(records.FIXED_TASK_SOURCE, 'a' * 64)
    source.update(project_revision=2, candidate_sha='a' * 40, operation_id='check',
                  job_id='check-' + 'a' * 40 + '-' + 'a' * 24)
    plan_with_task = {
        **plan,
        'tasks': [{'task_id': 'fixed-ready', 'depends_on': [], 'source': source}],
        'acceptance_contracts': [{
            **plan['acceptance_contracts'][0],
            'task_ids': ['fixed-ready'],
            'required_work_units': ['fixed-ready'],
        }],
    }
    records.validate_plan(plan_with_task)
    opening_task = _acceptance_opening(plan_with_task)
    obs_receipt = {'decision': 'observed', 'task_id': 'fixed-ready', 'observation_sha256': 'd' * 64}
    exact_sha = records.identity(obs_receipt)
    dec_pinned = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'fixed-ready', 'work_unit_disposition': 'accepted_work_unit',
        'parent_outcome': 'accepted', 'decided_by': 'orchestrator',
        'evidence_refs': [{**_acceptance_evidence('task-moe', 'fixed-ready', 'att-f1', '1'), 'receipt_sha256': exact_sha}],
        'successor_intents': [], 'explicit_wait': None,
    }
    cmd_pinned = _acceptance_cmd(opening_task, start_sha, run_id, 'cmd-pin-ok', dec_pinned)
    records.validate_acceptance_command(
        opening_task, start_sha, run_id, cmd_pinned, observed_receipts={'fixed-ready': obs_receipt}
    )
    with pytest.raises(ValueError, match='without an original observed receipt'):
        records.validate_acceptance_command(opening_task, start_sha, run_id, cmd_pinned, observed_receipts={})
    dec_forged = {
        **dec_pinned,
        'evidence_refs': [_acceptance_evidence('task-moe', 'fixed-ready', 'att-f1', '9')],
    }
    with pytest.raises(ValueError, match='differs from the original observed task receipt'):
        records.validate_acceptance_command(
            opening_task, start_sha, run_id,
            _acceptance_cmd(opening_task, start_sha, run_id, 'cmd-pin-bad', dec_forged),
            observed_receipts={'fixed-ready': obs_receipt},
        )


def test_task_acceptance_application_idempotency_conflict_and_authority_revocation(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from ergora.campaigns import records

    state, definition = registration
    registrations.register(state, definition, 0)
    projects.bind(state, 'demo', 'scheduler', {
        'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'default', 'task_queue': 'research',
    }, 1)
    expiry = int(time.time()) + 3600
    plan = _acceptance_plan(expiry)
    plan_path = tmp_path / 'acc-plan.json'
    raw = json.dumps(plan).encode()
    plan_path.write_bytes(raw)
    plan_sha = hashlib.sha256(raw).hexdigest()
    files_store = records.CampaignFiles(state.root, 'demo', 'acc-app')
    files_store.ensure_directory()
    opening = application._opening(
        files_store, 2, plan, plan_sha, records.project_selection(state, state.project('demo'), 2)
    )
    attempt = records.attempt_document(opening, 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
    run_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
    result = records.result_document(opening, attempt, run_id)
    files_store.write('start-intent', opening)
    files_store.write('start-attempt', attempt)
    files_store.write('start-result', result)

    recorded_commands: list[dict] = []
    recorded_receipts: dict[str, dict] = {}
    running_status = SimpleNamespace(name='RUNNING')
    status_enum = SimpleNamespace(RUNNING=running_status)
    handle = SimpleNamespace(id=opening['workflow_id'], run_id=run_id)
    description = SimpleNamespace(run_id=run_id, status=running_status)

    async def fake_connect(_opening):
        return SimpleNamespace(namespace='default')

    async def fake_original(_client, _opening, _attempt, _run_id):
        return handle, description

    async def fake_current(_client, _files, _opening, _attempt, _run_id):
        return handle, description, None

    async def fake_runtime_status(
        _handle, _desc, _opening, _stop=None, *, start_attempt_sha256=None, authority_revoked=False, **_kw
    ):
        proj = records.acceptance_projection(
            _opening,
            start_attempt_sha256 or records.identity(attempt),
            run_id,
            recorded_commands,
            authority_revoked=authority_revoked,
        )
        return {'workflow_state_status': 'observed', 'phase': 'waiting_for_expiry', 'task_acceptance': proj}

    async def fake_send_acceptance(_client, command, **_kw):
        uid = command['attempt']['update_id']
        if uid not in recorded_receipts:
            recorded_commands.append(command)
            recorded_receipts[uid] = records.acceptance_receipt(command)
        return recorded_receipts[uid]

    async def fake_read_acceptance(_client, _handle, command):
        return recorded_receipts.get(command['attempt']['update_id'])

    fake_runtime = SimpleNamespace(
        RPC_SECONDS=5,
        RPCError=RuntimeError,
        WorkflowExecutionStatus=status_enum,
        connect=fake_connect,
        original=fake_original,
        current=fake_current,
        runtime_status=fake_runtime_status,
        send_acceptance=fake_send_acceptance,
        read_acceptance=fake_read_acceptance,
    )
    monkeypatch.setattr(application, '_temporal', lambda: fake_runtime)

    dec_1 = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-1', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-moe', 'wu-1', 'att-1', '1')],
        'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
        'explicit_wait': None,
    }

    async def exercise():
        # Missing --confirm refused
        with pytest.raises(ValueError, match='--confirm'):
            await application.record_acceptance(state, 'demo', 'acc-app', dec_1, command_id='cmd-1', confirm=False)
        # Mismatched authenticated_actor refused with no local file written
        with pytest.raises(ValueError, match='Authenticated caller identity'):
            await application.record_acceptance(
                state, 'demo', 'acc-app', dec_1, command_id='cmd-1', confirm=True, authenticated_actor='reviewer-a'
            )
        assert not (files_store.directory / 'acceptance-cmd-1.json').exists()

        # First valid submission persists and returns immutable receipt
        first = await application.record_acceptance(
            state, 'demo', 'acc-app', dec_1, command_id='cmd-1', confirm=True, authenticated_actor='orchestrator'
        )
        assert first['status'] == 'recorded' and first['receipt'] is not None
        assert (files_store.directory / 'acceptance-cmd-1.json').exists()

        # Idempotent replay returns identical receipt
        replay = await application.record_acceptance(
            state, 'demo', 'acc-app', dec_1, command_id='cmd-1', confirm=True, authenticated_actor='orchestrator'
        )
        assert replay['receipt'] == first['receipt'] and len(recorded_commands) == 1

        # Same command_id with conflicting payload refused at local saved-command boundary
        with pytest.raises(ValueError, match='conflicts with its original recorded decision'):
            await application.record_acceptance(
                state, 'demo', 'acc-app', {**dec_1, 'decided_by': 'reviewer-a'},
                command_id='cmd-1', confirm=True, authenticated_actor='reviewer-a',
            )

        # Even if local cache file is deleted, live reconciliation catches command_id conflict before local write
        (files_store.directory / 'acceptance-cmd-1.json').unlink()
        with pytest.raises(ValueError, match='conflicts with its original recorded decision'):
            await application.record_acceptance(
                state, 'demo', 'acc-app', {**dec_1, 'decided_by': 'reviewer-a'},
                command_id='cmd-1', confirm=True, authenticated_actor='reviewer-a',
            )
        assert not (files_store.directory / 'acceptance-cmd-1.json').exists()

        # Authority revocation (project revision bumped): writes refused, online status preserves read-only decisions
        projects.bind(state, 'demo', 'scheduler', {
            'tool': 'temporal', 'address': '127.0.0.1:1', 'namespace': 'default', 'task_queue': 'research-v2',
        }, 2)
        with pytest.raises(ValueError, match='Project revision changed'):
            await application.record_acceptance(
                state, 'demo', 'acc-app', dec_1, command_id='cmd-2', confirm=True, authenticated_actor='orchestrator'
            )
        view = await application.status(state, 'demo', 'acc-app', online=True)
        moe_view = view['task_acceptance']['task-moe']
        assert moe_view['parent_outcome'] == 'open_with_successors'
        assert moe_view['launch_permitted'] is False
        assert moe_view['launch_block_reason'] == 'authority_revoked'
        assert len(moe_view['decisions_by_update_id']) == 1

    asyncio.run(exercise())


def test_task_acceptance_cold_history_recovery_and_stop_fence():
    pytest.importorskip('temporalio')
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.converter import DataConverter

    from ergora.campaigns import records, workflow

    expiry = int(time.time()) + 3600
    opening = _acceptance_opening(_acceptance_plan(expiry))
    start_sha = '5' * 64
    run_id = '33333333-3333-4333-8333-333333333333'
    dec_1 = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-1', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-moe', 'wu-1', 'att-1', '1')],
        'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
        'explicit_wait': None,
    }
    dec_2 = {
        'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-2', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'reviewer-a',
        'evidence_refs': [_acceptance_evidence('task-moe', 'wu-2', 'att-2', '2')],
        'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
        'explicit_wait': None,
    }
    cmd_1 = _acceptance_cmd(opening, start_sha, run_id, 'cmd-h1', dec_1)
    cmd_2 = _acceptance_cmd(opening, start_sha, run_id, 'cmd-h2', dec_2)
    rec_1 = records.acceptance_receipt(cmd_1)
    rec_2 = records.acceptance_receipt(cmd_2)

    async def exercise():
        converter = DataConverter.default
        events = []
        eid = 10
        for cmd, rec in ((cmd_1, rec_1), (cmd_2, rec_2)):
            uid = cmd['attempt']['update_id']
            accepted_id = eid
            eid += 1
            completed_id = eid
            eid += 1
            events.append(HistoryEvent(
                event_id=accepted_id,
                event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED,
                workflow_execution_update_accepted_event_attributes={
                    'protocol_instance_id': uid,
                    'accepted_request': {
                        'meta': {'update_id': uid, 'identity': 'test-client'},
                        'input': {'name': workflow.ACCEPTANCE_UPDATE, 'args': {'payloads': await converter.encode([cmd])}},
                    },
                },
            ))
            events.append(HistoryEvent(
                event_id=completed_id,
                event_type=EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_COMPLETED,
                workflow_execution_update_completed_event_attributes={
                    'meta': {'update_id': uid, 'identity': 'test-client'},
                    'accepted_event_id': accepted_id,
                    'outcome': {'success': {'payloads': await converter.encode([rec])}},
                },
            ))

        class Handle:
            id = opening['workflow_id']
            run_id = '33333333-3333-4333-8333-333333333333'

            async def fetch_history_events(self, *, rpc_timeout):
                for entry in events:
                    yield entry

        async def original(*_):
            return Handle(), SimpleNamespace(run_id=run_id, status=SimpleNamespace(name='COMPLETED'))

        async def unavailable_state(*_, **__):
            return {'workflow_state_status': 'unavailable'}

        runtime = SimpleNamespace(
            RPC_SECONDS=5,
            RPCError=RuntimeError,
            original=original,
            runtime_status=unavailable_state,
            read_acceptance_history=workflow.read_acceptance_history,
        )
        client = SimpleNamespace(data_converter=converter, namespace='default')
        # Cold recovery without a live Worker, with STOP requested: historical decisions preserved & fenced
        stop_view = {'status': 'observed', 'receipt': {'decision': 'accepted'}}
        view = await application._read_original(
            runtime,
            {'attempt_sha256': start_sha, 'stop': stop_view},
            opening,
            {'attempt_id': 'x'},
            run_id,
            client=client,
            read_state=True,
        )
        assert view['acceptance_history_status'] == 'verified'
        moe = view['task_acceptance']['task-moe']
        assert moe['state_source'] == 'history'
        assert moe['parent_outcome'] == 'open_with_successors'
        assert len(moe['evidence_by_id']) == 2
        assert len(moe['decisions_by_update_id']) == 2
        assert len(moe['successors_by_key']) == 1
        succ, = moe['successors_by_key'].values()
        assert len(succ['depends_on_evidence_ref_ids']) == 2
        assert moe['launch_permitted'] is False and moe['launch_block_reason'] == 'stop_requested'
        assert succ['launch_permitted'] is False and succ['claim_state'] == 'fenced_no_launch'

    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_task_acceptance_live_temporal_worker_restart_stop_and_replay(registration, tmp_path):
    pytest.importorskip('temporalio')
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer

    from ergora.campaigns import records
    from ergora.campaigns import workflow as runtime

    state, definition = registration
    registrations.register(state, definition, 0)
    db = tmp_path / 'temporal-acceptance.db'
    plan_path = tmp_path / 'acceptance-plan.json'
    expiry = int(time.time()) + 300
    plan = _acceptance_plan(expiry)
    raw = json.dumps(plan).encode()
    plan_path.write_bytes(raw)
    plan_sha = hashlib.sha256(raw).hexdigest()

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(db),
        ) as env:
            address = env.client.service_client.config.target_host
            projects.bind(state, 'demo', 'scheduler', {
                'tool': 'temporal', 'address': address, 'namespace': env.client.namespace, 'task_queue': 'acc-queue',
            }, 1)
            created = await application.create(state, 'demo', 'acc-live', plan_path, 2, plan_sha, confirm=True)
            assert created['status'] == 'created' and created['run_id'] is not None

            dec_wait = {
                'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-screen', 'work_unit_disposition': 'inconclusive_retained',
                'parent_outcome': 'open_waiting', 'decided_by': 'orchestrator',
                'evidence_refs': [_acceptance_evidence('task-moe', 'wu-screen', 'att-0', '1')],
                'successor_intents': [],
                'explicit_wait': {'owner': 'orchestrator', 'unblock_condition': 'dual-chunk-done', 'reason': 'waiting'},
            }
            dec_neg_1 = {
                'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-dual-chunk', 'work_unit_disposition': 'rejected_variant_closed',
                'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
                'evidence_refs': [_acceptance_evidence('task-moe', 'wu-dual-chunk', 'att-1', '2')],
                'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
                'explicit_wait': None,
            }
            dec_neg_2 = {
                'parent_task_id': 'task-moe', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-delayed-wgrad', 'work_unit_disposition': 'rejected_variant_closed',
                'parent_outcome': 'open_with_successors', 'decided_by': 'reviewer-a',
                'evidence_refs': [_acceptance_evidence('task-moe', 'wu-delayed-wgrad', 'att-2', '3')],
                'successor_intents': [_acceptance_successor('demo', 'task-moe', 1, 'ob-single-gpu')],
                'explicit_wait': None,
            }
            dec_variant = {
                'parent_task_id': 'task-variant', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-variant-1', 'work_unit_disposition': 'rejected_variant_closed',
                'parent_outcome': 'closed_legitimately', 'decided_by': 'orchestrator',
                'evidence_refs': [_acceptance_evidence('task-variant', 'wu-variant-1', 'att-v1', '4')],
                'successor_intents': [], 'explicit_wait': None,
            }

            # Worker #1: live Updates, idempotency, conflict refusal, transition, dedup, terminal immutability
            worker1 = asyncio.create_task(application.worker(state, 'demo', 'acc-live'))
            try:
                r_wait = await application.record_acceptance(
                    state, 'demo', 'acc-live', dec_wait, command_id='cmd-w1', confirm=True,
                    authenticated_actor='orchestrator',
                )
                assert r_wait['status'] == 'recorded'
                r_wait_dup = await application.record_acceptance(
                    state, 'demo', 'acc-live', dec_wait, command_id='cmd-w1', confirm=True,
                    authenticated_actor='orchestrator',
                )
                assert r_wait_dup['receipt'] == r_wait['receipt']
                with pytest.raises(ValueError, match='conflicts with its original recorded decision'):
                    await application.record_acceptance(
                        state, 'demo', 'acc-live', {**dec_wait, 'decided_by': 'reviewer-a'},
                        command_id='cmd-w1', confirm=True, authenticated_actor='reviewer-a',
                    )
                r1 = await application.record_acceptance(
                    state, 'demo', 'acc-live', dec_neg_1, command_id='cmd-n1', confirm=True,
                    authenticated_actor='orchestrator',
                )
                r2 = await application.record_acceptance(
                    state, 'demo', 'acc-live', dec_neg_2, command_id='cmd-n2', confirm=True,
                    authenticated_actor='reviewer-a',
                )
                r_variant = await application.record_acceptance(
                    state, 'demo', 'acc-live', dec_variant, command_id='cmd-v1', confirm=True,
                    authenticated_actor='orchestrator',
                )
                assert all(item['status'] == 'recorded' for item in (r1, r2, r_variant))
                ci_wait = {
                    **dec_wait, 'parent_task_id': 'task-ci-human', 'work_unit_id': 'wu-ci',
                    'work_unit_disposition': 'accepted_work_unit',
                    'evidence_refs': [_acceptance_evidence(
                        'task-ci-human', 'wu-ci', 'ci-original', '5', producer='github-actions',
                        producer_role='ci_provider', head_sha='a' * 40,
                    )],
                }
                human = {
                    **ci_wait, 'work_unit_id': 'wu-approval', 'parent_outcome': 'accepted', 'explicit_wait': None,
                    'evidence_refs': [_acceptance_evidence(
                        'task-ci-human', 'wu-approval', 'human-original', '6', producer='human-lead',
                        producer_role='human_approver', scope='human_plan_approval',
                        plan_sha256='b' * 64, candidate_sha='c' * 40, decision_id='approved',
                    )],
                }
                with pytest.raises(ValueError, match='verified ci_provider receipt'):
                    await application.record_acceptance(
                        state, 'demo', 'acc-live', human, command_id='cmd-early-approval', confirm=True,
                        authenticated_actor='orchestrator',
                    )
                assert (await application.record_acceptance(
                    state, 'demo', 'acc-live', ci_wait, command_id='cmd-ci', confirm=True,
                    authenticated_actor='orchestrator',
                ))['status'] == 'recorded'
                recorded_approval = await application.record_acceptance(
                    state, 'demo', 'acc-live', human, command_id='cmd-approval', confirm=True,
                    authenticated_actor='orchestrator',
                )
                assert recorded_approval['status'] == 'recorded'
                assert (await application.record_acceptance(
                    state, 'demo', 'acc-live', human, command_id='cmd-approval', confirm=True,
                    authenticated_actor='orchestrator',
                ))['receipt'] == recorded_approval['receipt']
                with pytest.raises(ValueError, match='Terminal parent task acceptance decision cannot be overwritten'):
                    await application.record_acceptance(
                        state, 'demo', 'acc-live', {
                            **dec_variant, 'work_unit_disposition': 'accepted_work_unit', 'parent_outcome': 'accepted',
                        },
                        command_id='cmd-v2', confirm=True, authenticated_actor='orchestrator',
                    )
                live = await application.status(state, 'demo', 'acc-live', online=True)
                assert live['task_acceptance']['task-moe']['state_source'] == 'workflow'
                assert len(live['task_acceptance']['task-moe']['evidence_by_id']) == 3
                assert len(live['task_acceptance']['task-moe']['successors_by_key']) == 1
                assert live['task_acceptance']['task-variant']['parent_outcome'] == 'closed_legitimately'
            finally:
                worker1.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker1

            # Cold History recovery with NO Worker running (simulated Worker loss)
            cold = await application.status(state, 'demo', 'acc-live', online=True)
            assert cold['acceptance_history_status'] == 'verified'
            assert cold['task_acceptance']['task-moe']['state_source'] == 'history'
            assert len(cold['task_acceptance']['task-moe']['evidence_by_id']) == 3
            assert len(cold['task_acceptance']['task-moe']['successors_by_key']) == 1
            assert cold['task_acceptance']['task-variant']['parent_outcome'] == 'closed_legitimately'
            assert cold['task_acceptance']['task-ci-human']['parent_outcome'] == 'accepted'

            # Worker #2 replacement: STOP closes run cleanly, refuses new writes, preserves fenced decisions
            worker2 = asyncio.create_task(application.worker(state, 'demo', 'acc-live'))
            try:
                stopped = await application.stop(state, 'demo', 'acc-live', confirm=True)
                assert stopped['stop']['receipt']['decision'] == 'accepted'
                with pytest.raises(ValueError, match='no longer admits new task acceptance decisions'):
                    await application.record_acceptance(
                        state, 'demo', 'acc-live', dec_neg_2, command_id='cmd-after-stop', confirm=True,
                        authenticated_actor='reviewer-a',
                    )
                after_stop = await application.status(state, 'demo', 'acc-live', online=True)
                moe_after = after_stop['task_acceptance']['task-moe']
                assert moe_after['parent_outcome'] == 'open_with_successors'
                assert moe_after['launch_permitted'] is False
                assert moe_after['launch_block_reason'] == 'stop_requested'
                succ, = moe_after['successors_by_key'].values()
                assert succ['claim_state'] == 'fenced_no_launch' and succ['launch_permitted'] is False
            finally:
                worker2.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker2

            # Deterministic Temporal Workflow Replayer check on real recorded History
            handle = env.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id'])
            history = await handle.fetch_history()
            await Replayer(workflows=[runtime.Campaign], namespace=env.client.namespace).replay_workflow(history)
            assert records.CampaignFiles(state.root, 'demo', 'acc-live').load()[0] is not None

    asyncio.run(exercise())


def _claim_cmd(opening: dict, start_sha: str, run_id: str, command_id: str, claim: dict):
    from ergora.campaigns import records

    intent = records.claim_intent(opening, start_sha, run_id, claim)
    return {'intent': intent, 'attempt': records.update_attempt(intent, records.CLAIM_UPDATE_PREFIX + command_id)}


def _concurrency_plan(expiry: int, *, include_barrier_task: bool = False):
    contracts = [
        {
            'parent_task_id': 'task-a',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator', 'resource-owner-a'],
            'declared_obligations': ['ob-a-followup'],
            'allow_negative_work_unit_closure': True,
            'allow_legitimate_negative_closure': True,
        },
        {
            'parent_task_id': 'task-b',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator', 'exec-b-1', 'exec-b-2'],
            'declared_obligations': ['ob-b-independent'],
            'allow_negative_work_unit_closure': True,
            'allow_legitimate_negative_closure': False,
        },
        {
            'parent_task_id': 'task-c',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator', 'exec-c-1'],
            'declared_obligations': ['ob-c-conflict'],
            'allow_negative_work_unit_closure': True,
            'allow_legitimate_negative_closure': False,
        },
        {
            'parent_task_id': 'task-batch',
            'contract_revision': 1,
            'authority_version': 1,
            'authorized_deciders': ['orchestrator', *(f'batch-exec-{i}' for i in range(8))],
            'declared_obligations': [f'ob-batch-{i}' for i in range(8)],
            'allow_negative_work_unit_closure': True,
            'allow_legitimate_negative_closure': False,
        },
    ]
    plan: dict = {
        'schema_version': 1,
        'goal': 'Same-campaign concurrency, resource fence and non-head-of-line-blocking acceptance',
        'acceptance': 'Independent tasks claim and start while another task waits on an external barrier',
        'evidence_format': 'original Temporal History',
        'baseline_commit': 'f' * 40,
        'limits': {'expires_at': expiry},
        'acceptance_contracts': contracts,
    }
    if include_barrier_task:
        plan['tasks'] = [
            {
                'task_id': 'task-a-barrier',
                'depends_on': [],
                'source': {
                    'kind': 'training_gpu_release',
                    'locator': {
                        'experiment_id': 'exp-barrier',
                        'workflow_id': 'perf-experiment/exp-barrier',
                        'run_id': 'run-barrier',
                        'job_id': 'local-perf-exp-barrier',
                        'native_request_sha256': 'a' * 64,
                        'attempt_sha256': 'b' * 64,
                        'session_id': 'c' * 32,
                        'lease_id': 'd' * 64,
                    },
                },
                'readback': {'due_at': expiry - 299, 'deadline_at': expiry},
            }
        ]
    return plan


def test_task_acceptance_claim_resource_fence_and_idempotency():
    from ergora.campaigns import records

    expiry = int(time.time()) + 3600
    plan = _concurrency_plan(expiry)
    records.validate_plan(plan)
    opening = _acceptance_opening(plan)
    start_sha = '6' * 64
    run_id = '44444444-4444-4444-8444-444444444444'

    dec_b = {
        'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-b', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-b', 'wu-b', 'att-b', '1')],
        'successor_intents': [_acceptance_successor('demo', 'task-b', 1, 'ob-b-independent', owner='exec-b-1')],
        'explicit_wait': None,
    }
    dec_c = {
        'parent_task_id': 'task-c', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-c', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
        'evidence_refs': [_acceptance_evidence('task-c', 'wu-c', 'att-c', '2')],
        'successor_intents': [{
            **_acceptance_successor('demo', 'task-c', 1, 'ob-c-conflict', owner='exec-c-1'),
            'required_resource_releases': [{'resource_kind': 'cpu_slot', 'resource_id': 'slot-alpha'}],
        }],
        'explicit_wait': None,
    }
    cmd_b = _acceptance_cmd(opening, start_sha, run_id, 'acc-b', dec_b)
    cmd_c = _acceptance_cmd(opening, start_sha, run_id, 'acc-c', dec_c)

    # Before A releases slot-alpha: B is claimable, C is fenced by awaiting_resource_release
    k_b = records.successor_dedup_key(dec_b['successor_intents'][0]['successor_key'])
    k_c = records.successor_dedup_key(dec_c['successor_intents'][0]['successor_key'])
    proj_before = records.acceptance_projection(opening, start_sha, run_id, [cmd_b, cmd_c])
    assert proj_before['task-b']['successors_by_key'][k_b]['launch_permitted'] is True
    assert proj_before['task-b']['successors_by_key'][k_b]['claim_state'] == 'pending_claim'
    succ_c_before = proj_before['task-c']['successors_by_key'][k_c]
    assert succ_c_before['launch_permitted'] is False
    assert succ_c_before['launch_block_reason'] == 'awaiting_resource_release'
    assert succ_c_before['claim_state'] == 'waiting_resource_release'
    assert succ_c_before['missing_resource_releases'] == [{'resource_kind': 'cpu_slot', 'resource_id': 'slot-alpha'}]

    # Competing claims on B: first wins, second gets already_claimed pointing to winner, replay is idempotent
    claim_b_1 = _claim_cmd(opening, start_sha, run_id, 'clm-b-1', {
        'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
        'successor_key': dec_b['successor_intents'][0]['successor_key'],
        'executor_id': 'exec-b-1', 'attempt_id': 'run-b-1',
    })
    claim_b_2 = _claim_cmd(opening, start_sha, run_id, 'clm-b-2', {
        'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
        'successor_key': dec_b['successor_intents'][0]['successor_key'],
        'executor_id': 'exec-b-2', 'attempt_id': 'run-b-2',
    })
    records.validate_claim_command(opening, start_sha, run_id, claim_b_1, authenticated_actor='exec-b-1')
    with pytest.raises(ValueError, match='Authenticated caller identity'):
        records.validate_claim_command(opening, start_sha, run_id, claim_b_1, authenticated_actor='exec-b-2')

    # Self-reported resource_releases in acceptance payload MUST NOT unlock C; only owner-verified release unlocks C!
    dec_a_self_report = {
        'parent_task_id': 'task-a', 'contract_revision': 1, 'authority_version': 1,
        'work_unit_id': 'wu-a', 'work_unit_disposition': 'rejected_variant_closed',
        'parent_outcome': 'closed_legitimately', 'decided_by': 'resource-owner-a',
        'evidence_refs': [_acceptance_evidence('task-a', 'wu-a', 'att-a', '3', producer_role='specialist')],
        'successor_intents': [], 'explicit_wait': None,
        'resource_releases': [{
            'resource_kind': 'cpu_slot', 'resource_id': 'slot-alpha', 'receipt_sha256': 'd' * 64,
            'owner': 'resource-owner-a', 'status': 'released',
        }],
    }
    cmd_a_rel = _acceptance_cmd(opening, start_sha, run_id, 'acc-a-rel', dec_a_self_report)
    proj_self_only = records.acceptance_projection(
        opening, start_sha, run_id, [cmd_b, cmd_c, cmd_a_rel], claim_commands=[claim_b_1, claim_b_1, claim_b_2]
    )
    assert proj_self_only['task-c']['successors_by_key'][k_c]['launch_permitted'] is False
    assert proj_self_only['task-c']['successors_by_key'][k_c]['launch_block_reason'] == 'awaiting_resource_release'

    # Original-owner verified resource release unlocks C while B retains winning claim
    verified_rel = {('cpu_slot', 'slot-alpha'): 'd' * 64}
    proj_after = records.acceptance_projection(
        opening, start_sha, run_id, [cmd_b, cmd_c, cmd_a_rel],
        claim_commands=[claim_b_1, claim_b_1, claim_b_2],
        verified_resource_releases=verified_rel,
    )
    assert proj_after['task-c']['successors_by_key'][k_c]['launch_permitted'] is True
    assert proj_after['task-c']['successors_by_key'][k_c]['claim_state'] == 'pending_claim'
    succ_b = proj_after['task-b']['successors_by_key'][k_b]
    assert succ_b['claim_state'] == 'claimed' and succ_b['claim']['executor_id'] == 'exec-b-1'
    loser_attempt = proj_after['task-b']['claim_attempts_by_update_id'][records.CLAIM_UPDATE_PREFIX + 'clm-b-2']
    assert loser_attempt['decision'] == 'already_claimed'
    assert loser_attempt['winner_claim_receipt_sha256'] == succ_b['claim']['claim_receipt_sha256']

    # Conflicting claim payload on same command_id refused
    claim_b_conflict = _claim_cmd(opening, start_sha, run_id, 'clm-b-1', {
        'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
        'successor_key': dec_b['successor_intents'][0]['successor_key'],
        'executor_id': 'exec-b-1', 'attempt_id': 'run-b-conflict',
    })
    with pytest.raises(ValueError, match='conflicts with its original recorded claim'):
        records.acceptance_projection(
            opening, start_sha, run_id, [cmd_b], claim_commands=[claim_b_1, claim_b_conflict]
        )

    # Under STOP: already-claimed B preserves claim_state='claimed' + claim receipt, unclaimed C becomes fenced_no_launch
    proj_stop = records.acceptance_projection(
        opening, start_sha, run_id, [cmd_b, cmd_c, cmd_a_rel], claim_commands=[claim_b_1],
        verified_resource_releases=verified_rel, stop_requested=True,
    )
    assert proj_stop['task-b']['successors_by_key'][k_b]['claim_state'] == 'claimed'
    assert proj_stop['task-b']['successors_by_key'][k_b]['launch_permitted'] is False
    assert proj_stop['task-b']['successors_by_key'][k_b]['launch_block_reason'] == 'stop_requested'
    assert proj_stop['task-c']['successors_by_key'][k_c]['claim_state'] == 'fenced_no_launch'


@pytest.mark.skipif(not os.environ.get('ERGORA_TEST_TEMPORAL_BIN'), reason='Requires the optional local Temporal CLI')
def test_task_acceptance_live_temporal_concurrency_barrier_claim_release_and_batch(registration, tmp_path, monkeypatch):
    pytest.importorskip('temporalio')
    from temporalio import activity
    from temporalio.api.enums.v1 import EventType
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Replayer

    from ergora.campaigns import readback, records
    from ergora.campaigns import workflow as runtime

    state, definition = registration
    registrations.register(state, definition, 0)
    db = tmp_path / 'temporal-concurrency.db'
    plan_path = tmp_path / 'concurrency-plan.json'
    expiry = int(time.time()) + 300
    plan = _concurrency_plan(expiry, include_barrier_task=True)
    raw = json.dumps(plan).encode()
    plan_path.write_bytes(raw)
    plan_sha = hashlib.sha256(raw).hexdigest()

    barrier_started = asyncio.Event()
    barrier_release = asyncio.Event()
    external_wait_elapsed: list[float] = []

    def controlled_barrier_activity(self, task):
        assert task['task_id'] == 'task-a-barrier'

        @activity.defn(name=records.TRAINING_GPU_RELEASE_ACTIVITY)
        async def wait_on_external_barrier(grant: dict) -> dict:
            t0 = time.perf_counter()
            barrier_started.set()
            while not barrier_release.is_set():
                activity.heartbeat('waiting_for_external_release')
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(barrier_release.wait(), timeout=0.05)
            external_wait_elapsed.append((time.perf_counter() - t0) * 1000.0)
            locator = task['source']['locator']
            obs = {
                'status': 'verified',
                'project': self.opening['project'],
                'project_revision': self.opening['project_revision'],
                'registration_sha256': self.opening['registration']['sha256'],
                'locator': locator,
                'local_gpu_lease': {
                    'read_only': True,
                    'status': 'released',
                    'attempt_sha256': locator['attempt_sha256'],
                    'session_id': locator['session_id'],
                    'lease_id': locator['lease_id'],
                    'request_id': 'e' * 64,
                    'request_sha256': 'f' * 64,
                    'release_ref': {
                        'sequence': 1,
                        'proof_ref': {
                            'relative_path': f"proofs/{locator['lease_id']}/stopped.json",
                            'raw_sha256': 'd' * 64,
                        },
                    },
                },
            }
            return {'activity_id': records.readback_id(grant), 'reader_cleanup_sha256': 'c' * 64, 'observation': obs}

        return wait_on_external_barrier

    monkeypatch.setattr(readback.CampaignReadback, 'activity_for', controlled_barrier_activity)

    def run_controlled_cpu_executor(label: str, claim_res: dict) -> dict:
        """Spawn an independent OS CPU subprocess (0 GPU) that records a real start receipt bound to the claim."""
        out_path = tmp_path / f'start-receipt-{label}.json'
        payload = json.dumps({
            'kind': 'controlled_cpu_subprocess_start_receipt',
            'label': label,
            'workflow_id': claim_res['workflow_id'],
            'run_id': claim_res['run_id'],
            'claim_update_id': claim_res['update_id'],
            'claim_receipt_sha256': claim_res['claim_receipt_sha256'],
            'executor_id': claim_res['receipt']['executor_id'],
            'attempt_id': claim_res['receipt']['attempt_id'],
            'started_while_barrier_blocked': not barrier_release.is_set(),
            'gpu_submissions': 0,
        })
        script = (
            'import json, os, pathlib, sys; '
            'rec = json.loads(sys.argv[1]); '
            'rec["executor_pid"] = os.getpid(); '
            'pathlib.Path(sys.argv[2]).write_text(json.dumps(rec, sort_keys=True), encoding="utf-8")'
        )
        proc = subprocess.run([sys.executable, '-c', script, payload, str(out_path)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, proc.stderr
        receipt = json.loads(out_path.read_text(encoding='utf-8'))
        assert isinstance(receipt['executor_pid'], int) and receipt['executor_pid'] != os.getpid()
        return receipt

    async def exercise():
        async with await WorkflowEnvironment.start_local(
            ip='127.0.0.1', ui=False, dev_server_existing_path=os.environ['ERGORA_TEST_TEMPORAL_BIN'],
            dev_server_database_filename=str(db),
        ) as env:
            address = env.client.service_client.config.target_host
            projects.bind(state, 'demo', 'scheduler', {
                'tool': 'temporal', 'address': address, 'namespace': env.client.namespace, 'task_queue': 'conc-queue',
            }, 1)
            created = await application.create(state, 'demo', 'acc-conc', plan_path, 2, plan_sha, confirm=True)
            assert created['status'] == 'created' and created['run_id'] is not None

            key_b = {
                'project': 'demo', 'parent_task_id': 'task-b', 'contract_revision': 1, 'obligation_id': 'ob-b-independent',
            }
            key_c = {
                'project': 'demo', 'parent_task_id': 'task-c', 'contract_revision': 1, 'obligation_id': 'ob-c-conflict',
            }
            dec_b = {
                'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-b', 'work_unit_disposition': 'rejected_variant_closed',
                'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
                'evidence_refs': [_acceptance_evidence('task-b', 'wu-b', 'att-b', '1')],
                'successor_intents': [_acceptance_successor('demo', 'task-b', 1, 'ob-b-independent', owner='exec-b-1')],
                'explicit_wait': None,
            }
            lease_id = 'd' * 64
            dec_c = {
                'parent_task_id': 'task-c', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-c', 'work_unit_disposition': 'rejected_variant_closed',
                'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
                'evidence_refs': [_acceptance_evidence('task-c', 'wu-c', 'att-c', '2')],
                'successor_intents': [{
                    **_acceptance_successor('demo', 'task-c', 1, 'ob-c-conflict', owner='exec-c-1'),
                    'required_resource_releases': [{'resource_kind': 'local_gpu_lease', 'resource_id': lease_id}],
                }],
                'explicit_wait': None,
            }
            dec_a_self_reported_release = {
                'parent_task_id': 'task-a', 'contract_revision': 1, 'authority_version': 1,
                'work_unit_id': 'wu-a', 'work_unit_disposition': 'rejected_variant_closed',
                'parent_outcome': 'open_waiting', 'decided_by': 'resource-owner-a',
                'evidence_refs': [_acceptance_evidence('task-a', 'wu-a', 'att-a', '3', producer_role='specialist')],
                'successor_intents': [],
                'explicit_wait': {'owner': 'resource-owner-a', 'unblock_condition': 'owner-lease-release', 'reason': 'waiting'},
                'resource_releases': [{
                    'resource_kind': 'local_gpu_lease', 'resource_id': lease_id, 'receipt_sha256': 'd' * 64,
                    'owner': 'resource-owner-a', 'status': 'released',
                }],
            }

            started_b: list[dict] = []
            started_c: list[dict] = []
            worker1 = asyncio.create_task(application.worker(state, 'demo', 'acc-conc'))
            try:
                # 1) Task A enters real external Temporal Activity barrier and stays blocked
                await asyncio.wait_for(barrier_started.wait(), timeout=15)
                assert not barrier_release.is_set()

                # 2) While A is blocked, emit B (independent) and C (requires slot-alpha release)
                await asyncio.gather(
                    application.record_acceptance(
                        state, 'demo', 'acc-conc', dec_b, command_id='acc-b', confirm=True,
                        authenticated_actor='orchestrator',
                    ),
                    application.record_acceptance(
                        state, 'demo', 'acc-conc', dec_c, command_id='acc-c', confirm=True,
                        authenticated_actor='orchestrator',
                    ),
                )

                # C must be refused before original resource owner verifies release (even if self-reported in payload!)
                await application.record_acceptance(
                    state, 'demo', 'acc-conc', dec_a_self_reported_release, command_id='acc-a-self-rel',
                    confirm=True, authenticated_actor='resource-owner-a',
                )
                claim_c_payload = {
                    'parent_task_id': 'task-c', 'contract_revision': 1, 'authority_version': 1,
                    'successor_key': key_c, 'executor_id': 'exec-c-1', 'attempt_id': 'run-c-1',
                }
                with pytest.raises(ValueError, match='awaiting_resource_release'):
                    await application.claim_successor(
                        state, 'demo', 'acc-conc', claim_c_payload, command_id='clm-c-early',
                        confirm=True, authenticated_actor='exec-c-1',
                    )
                assert not started_c

                # 3) Two executors concurrently race to claim independent Task B while A is still blocked!
                claim_b_1 = {
                    'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
                    'successor_key': key_b, 'executor_id': 'exec-b-1', 'attempt_id': 'run-b-1',
                }
                claim_b_2 = {
                    'parent_task_id': 'task-b', 'contract_revision': 1, 'authority_version': 1,
                    'successor_key': key_b, 'executor_id': 'exec-b-2', 'attempt_id': 'run-b-2',
                }
                res_1, res_2 = await asyncio.gather(
                    application.claim_successor(
                        state, 'demo', 'acc-conc', claim_b_1, command_id='clm-b-1',
                        confirm=True, authenticated_actor='exec-b-1',
                    ),
                    application.claim_successor(
                        state, 'demo', 'acc-conc', claim_b_2, command_id='clm-b-2',
                        confirm=True, authenticated_actor='exec-b-2',
                    ),
                )
                winners = [item for item in (res_1, res_2) if item['status'] == 'claimed']
                losers = [item for item in (res_1, res_2) if item['status'] == 'already_claimed']
                assert len(winners) == 1 and len(losers) == 1
                winner, loser = winners[0], losers[0]
                assert winner['launch_permitted'] is True and loser['launch_permitted'] is False
                assert loser['receipt']['winner_claim_receipt_sha256'] == winner['claim_receipt_sha256']
                assert loser['receipt']['winner_executor_id'] == winner['receipt']['executor_id']

                # Replay winning command_id (idempotent) + duplicate handoff with fresh command_id (already_claimed)
                winner_payload = claim_b_1 if winner['command_id'] == 'clm-b-1' else claim_b_2
                with pytest.raises(ValueError, match='requires an authenticated executor'):
                    await application.claim_successor(
                        state, 'demo', 'acc-conc', winner_payload, command_id=winner['command_id'], confirm=True,
                    )
                replay_win = await application.claim_successor(
                    state, 'demo', 'acc-conc', winner_payload, command_id=winner['command_id'],
                    confirm=True, authenticated_actor=winner_payload['executor_id'],
                )
                assert replay_win['receipt'] == winner['receipt']
                assert replay_win['launch_permitted'] is False
                dup_handoff = await application.claim_successor(
                    state, 'demo', 'acc-conc', {**winner_payload, 'attempt_id': 'run-b-dup'},
                    command_id='clm-b-handoff-dup', confirm=True, authenticated_actor=winner_payload['executor_id'],
                )
                assert dup_handoff['status'] == 'already_claimed'
                assert dup_handoff['receipt']['winner_claim_receipt_sha256'] == winner['claim_receipt_sha256']

                # Execute independent OS CPU subprocess for the ONE winner BEFORE barrier A is released
                started_b.append(await asyncio.to_thread(run_controlled_cpu_executor, 'task-b', winner))
                assert len(started_b) == 1 and started_b[0]['started_while_barrier_blocked'] is True
                assert not started_c

                # 4) Controlled 8-way concurrent batch submissions while barrier A is STILL blocked!
                t_batch_acc = time.perf_counter()
                batch_accepts = await asyncio.gather(*(
                    application.record_acceptance(
                        state, 'demo', 'acc-conc', {
                            'parent_task_id': 'task-batch', 'contract_revision': 1, 'authority_version': 1,
                            'work_unit_id': f'wu-batch-{i}', 'work_unit_disposition': 'rejected_variant_closed',
                            'parent_outcome': 'open_with_successors', 'decided_by': 'orchestrator',
                            'evidence_refs': [_acceptance_evidence('task-batch', f'wu-batch-{i}', f'att-{i}', f'{i}')],
                            'successor_intents': [_acceptance_successor(
                                'demo', 'task-batch', 1, f'ob-batch-{i}', owner=f'batch-exec-{i}',
                            )],
                            'explicit_wait': None,
                        },
                        command_id=f'acc-batch-{i}', confirm=True, authenticated_actor='orchestrator',
                    )
                    for i in range(8)
                ))
                batch_accept_ms = (time.perf_counter() - t_batch_acc) * 1000.0
                assert all(item['status'] == 'recorded' for item in batch_accepts)

                t_batch_clm = time.perf_counter()
                batch_claims = await asyncio.gather(*(
                    application.claim_successor(
                        state, 'demo', 'acc-conc', {
                            'parent_task_id': 'task-batch', 'contract_revision': 1, 'authority_version': 1,
                            'successor_key': {
                                'project': 'demo', 'parent_task_id': 'task-batch', 'contract_revision': 1,
                                'obligation_id': f'ob-batch-{i}',
                            },
                            'executor_id': f'batch-exec-{i}', 'attempt_id': f'batch-run-{i}',
                        },
                        command_id=f'clm-batch-{i}', confirm=True, authenticated_actor=f'batch-exec-{i}',
                    )
                    for i in range(8)
                ))
                batch_claim_ms = (time.perf_counter() - t_batch_clm) * 1000.0
                assert all(item['status'] == 'claimed' for item in batch_claims)
                assert batch_accept_ms > 0 and batch_claim_ms > 0

                # 5) Release Task A's barrier -> original resource owner Activity completes -> C unlocks & starts!
                barrier_release.set()
                for _ in range(100):
                    live_after_rel = await application.status(state, 'demo', 'acc-conc', online=True)
                    if live_after_rel['tasks']['task-a-barrier']['readback_observation']['status'] == 'available':
                        break
                    await asyncio.sleep(0.02)
                assert live_after_rel['tasks']['task-a-barrier']['readback_observation']['status'] == 'available'
                claim_c_res = await application.claim_successor(
                    state, 'demo', 'acc-conc', claim_c_payload, command_id='clm-c-1',
                    confirm=True, authenticated_actor='exec-c-1',
                )
                assert claim_c_res['status'] == 'claimed' and claim_c_res['launch_permitted'] is True
                started_c.append(await asyncio.to_thread(run_controlled_cpu_executor, 'task-c', claim_c_res))
                assert len(started_c) == 1 and started_c[0]['started_while_barrier_blocked'] is False
            finally:
                worker1.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker1

            # 6) Cold History recovery with NO Worker running preserves all decisions AND claims
            cold = await application.status(state, 'demo', 'acc-conc', online=True)
            assert cold['acceptance_history_status'] == 'verified'
            k_b_id = records.successor_dedup_key(key_b)
            k_c_id = records.successor_dedup_key(key_c)
            assert cold['task_acceptance']['task-b']['state_source'] == 'history'
            assert cold['task_acceptance']['task-b']['claims_by_successor_key'][k_b_id]['claim_receipt_sha256'] == (
                winner['claim_receipt_sha256']
            )
            assert cold['task_acceptance']['task-c']['claims_by_successor_key'][k_c_id]['claim_receipt_sha256'] == (
                claim_c_res['claim_receipt_sha256']
            )
            assert len(cold['task_acceptance']['task-batch']['claims_by_successor_key']) == 8

            # 7) Worker #2 replacement + STOP: blocks new claims while preserving already-claimed start receipts
            worker2 = asyncio.create_task(application.worker(state, 'demo', 'acc-conc'))
            try:
                stopped = await application.stop(state, 'demo', 'acc-conc', confirm=True)
                assert stopped['stop']['receipt']['decision'] == 'accepted'
                with pytest.raises(ValueError, match='no longer admits new successor claims'):
                    await application.claim_successor(
                        state, 'demo', 'acc-conc', claim_c_payload, command_id='clm-after-stop',
                        confirm=True, authenticated_actor='exec-c-1',
                    )
                after_stop = await application.status(state, 'demo', 'acc-conc', online=True)
                b_after = after_stop['task_acceptance']['task-b']['successors_by_key'][k_b_id]
                assert b_after['claim_state'] == 'claimed'
                assert b_after['claim']['claim_receipt_sha256'] == started_b[0]['claim_receipt_sha256']
                assert b_after['launch_permitted'] is False and b_after['launch_block_reason'] == 'stop_requested'
                replay_stopped = await application.claim_successor(
                    state, 'demo', 'acc-conc', winner_payload, command_id=winner['command_id'],
                    confirm=True, authenticated_actor=winner_payload['executor_id'],
                )
                assert replay_stopped['receipt'] == winner['receipt'] and replay_stopped['launch_permitted'] is False
            finally:
                worker2.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker2

            # 8) Exact Temporal History event_id ordering proof + deterministic Replayer check
            handle = env.client.get_workflow_handle(created['workflow_id'], run_id=created['run_id'])
            history = await handle.fetch_history()
            event_ids: dict[str, int] = {}
            for ev in history.events:
                if (ev.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED
                        and ev.activity_task_scheduled_event_attributes.activity_type.name
                        == records.TRAINING_GPU_RELEASE_ACTIVITY):
                    event_ids['barrier_scheduled'] = ev.event_id
                elif (ev.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED
                        and ev.activity_task_completed_event_attributes.scheduled_event_id
                        == event_ids.get('barrier_scheduled')):
                    event_ids['barrier_completed'] = ev.event_id
                elif ev.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED:
                    uid = ev.workflow_execution_update_accepted_event_attributes.protocol_instance_id
                    event_ids[f'acc:{uid}'] = ev.event_id
                elif ev.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_COMPLETED:
                    uid = ev.workflow_execution_update_completed_event_attributes.meta.update_id
                    event_ids[f'cmp:{uid}'] = ev.event_id

            win_uid = winner['update_id']
            clm_c_uid = records.CLAIM_UPDATE_PREFIX + 'clm-c-1'
            assert (
                event_ids['barrier_scheduled']
                < event_ids[f'acc:{win_uid}']
                < event_ids[f'cmp:{win_uid}']
                < event_ids['barrier_completed']
                < event_ids[f'acc:{clm_c_uid}']
                < event_ids[f'cmp:{clm_c_uid}']
            )
            assert external_wait_elapsed and external_wait_elapsed[0] > 0
            print(
                f'CONCURRENCY_METRICS barrier_wait_ms={external_wait_elapsed[0]:.1f} '
                f'batch8_accept_ms={batch_accept_ms:.1f} batch8_claim_ms={batch_claim_ms:.1f} '
                f'events=barrier:{event_ids["barrier_scheduled"]}->{event_ids["barrier_completed"]},'
                f'claimB:{event_ids[f"acc:{win_uid}"]}->{event_ids[f"cmp:{win_uid}"]},'
                f'claimC:{event_ids[f"acc:{clm_c_uid}"]}->{event_ids[f"cmp:{clm_c_uid}"]}'
            )
            await Replayer(workflows=[runtime.Campaign], namespace=env.client.namespace).replay_workflow(history)

    asyncio.run(exercise())
