"""The current review DAG schedules original dependencies and cancels safely."""

import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fixtures.review_support import review_run

from ergora.development import envelopes as task_envelopes
from ergora.development.inputs import execution_input


@pytest.mark.parametrize('requirements_creation,case', [
    ('serial', 'complete'),
    ('serial', 'stop'),
    ('unrelated', 'progress'),
    ('limited', 'capacity'),
], indirect=['requirements_creation'])
def test_current_review_schedules_ready_successors_under_their_original_limits(requirements_input, monkeypatch, case):
    pytest.importorskip('temporalio')

    from dev_platform.workflow import StopWork
    from temporalio import workflow

    monkeypatch.setattr(workflow, 'wait', asyncio.wait)
    monkeypatch.setattr(workflow, 'now', lambda: datetime.now(UTC))
    selected = execution_input(requirements_input)
    run = review_run(selected)
    prefix = requirements_input['composition']['review_instance'] + '/'
    candidate = selected.spec['request']['repository']['starting_sha']
    contexts, receipts = {}, {}

    async def exercise():
        entered = asyncio.Queue()
        release = {name: asyncio.Event() for name in ('structure', 'test-value', 'slow')}

        async def call(name, value, result_type=dict):
            if name == 'dev_submit':
                contexts[value['stage']] = value
                return {'context': value}
            assert name == 'dev_poll'
            context = value['context']
            stage = context['stage']
            path = stage.removeprefix('review:')
            member = path.removeprefix(prefix)
            await entered.put(member)
            await release[member].wait()
            if member == 'structure' and case == 'stop':
                run.cancel_reason = 'STOP while the predecessor returned its receipt'
            receipt = {'job_id': context['job_id'], 'job_sha256': task_envelopes.identity(context),
                       'state': 'SUCCEEDED', 'actor': {'id': 'reviewer', 'session_id': member},
                       'candidate_sha': candidate}
            receipts[stage] = receipt
            return {'receipt': receipt, 'review_decision': 'approve'}

        run.call = call
        pending = asyncio.create_task(run.stage('review', candidate, dependencies={'verification': {}, 'plan': {}}))
        try:
            first = await asyncio.wait_for(entered.get(), 2)
            if case == 'progress':
                second = await asyncio.wait_for(entered.get(), 2)
                assert {first, second} == {'structure', 'slow'}
            else:
                assert first == 'structure' and entered.empty()
                assert set(contexts) == {'review:' + prefix + 'structure'}
            release['structure'].set()
            if case == 'stop':
                with pytest.raises(StopWork, match='STOP while the predecessor returned'):
                    await asyncio.wait_for(pending, 2)
                assert 'review' not in run.results
                assert set(contexts) == {'review:' + prefix + 'structure'}
                return
            assert await asyncio.wait_for(entered.get(), 2) == 'test-value'
            if case == 'progress':
                assert 'review:' + prefix + 'slow' in run.active_stages
            successor = contexts['review:' + prefix + 'test-value']
            if case in ('complete', 'progress'):
                assert successor['review_ports']['producers'] == {
                    prefix + 'structure': receipts['review:' + prefix + 'structure']}
            assert successor['author_sessions'] == ['author-session']
            release['test-value'].set()
            release['slow'].set()
            aggregate = await asyncio.wait_for(pending, 2)
            assert set(aggregate['members']) == set(requirements_input['composition']['members'])
            for path, member in aggregate['members'].items():
                assert member['receipt_sha256'] == task_envelopes.identity(receipts['review:' + path])
            assert all(value['admission'] == requirements_input for value in contexts.values())
        finally:
            for gate in release.values():
                gate.set()
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        assert not run.active_stages

    asyncio.run(exercise())


@pytest.mark.parametrize('mode', ['full', 'artifact', 'receipt', 'request', 'claim', 'binding'])
@pytest.mark.skipif(sys.platform != 'linux', reason='Formal executor requires Linux / WSL2')
def test_executor_transports_complete_original_producers_or_rejects_before_the_model(tmp_path, mode):
    pytest.importorskip('temporalio')
    fixture = Path(__file__).parent / 'fixtures/reference_acceptance.py'
    result = subprocess.run([sys.executable, str(fixture), str(tmp_path), 'repository-governance', 'command',
        'composition-work-materials-review-source-' + mode], capture_output=True, text=True, timeout=210)
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads(result.stdout)
    if summary.get('skip'):
        pytest.skip(summary['skip'])
    assert summary['mode'] == mode
    if mode == 'full':
        assert summary['complete_artifacts'] and summary['ancestor_materials'] and summary['recovery_preserved']
    else:
        assert summary['before_model'] and summary['state'] == 'FAILED'
