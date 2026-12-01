"""Formal creation seals complete compositions without silently running legacy work."""

import base64
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.development_support import _files, _worker_injection
from fixtures.task_runtime_support import make_task_runtime_client

import ergora.development.application as tasks
from ergora.development import envelopes as task_envelopes


@pytest.fixture
def runtime_client(monkeypatch):
    return make_task_runtime_client(monkeypatch)


@pytest.mark.parametrize('policy', ['prefer-distinct', 'require-distinct', 'allow-same'])
def test_route_preview_compares_all_actual_work_backends(budget_creation, policy):
    state, registered, task = budget_creation
    option = task['composition']
    option['diversity'] = {'policy': policy}
    result = tasks.preview(state, 'demo', task, 1)
    admission = result['route_admission']
    if policy != 'allow-same':
        assert admission['status'] == 'blocked'
        assert 'different from' in admission['reason'] or 'explicit diversity reason' in admission['reason']
    if policy == 'prefer-distinct':
        option['diversity']['reason'] = 'Accept the available review executables'
        result = tasks.preview(state, 'demo', task, 1)
        assert result['route_admission']['status'] == 'admitted'
    if policy == 'allow-same':
        assert admission['status'] == 'admitted'
    assert not Path(registered['execution']['state_directory']).exists()


@pytest.mark.parametrize('case', ['instance', 'member', 'backend'])
def test_bad_selected_review_inputs_block_the_current_route(budget_creation, case):
    state, registered, task = budget_creation
    option = task['composition']
    if case == 'instance':
        option['review_instance'] += '/structure/review'
    elif case == 'member':
        option['backend_overrides']['root/missing'] = {'binding': {'tool': 'codex'}, 'reason': 'Explicit fixture'}
    else:
        member = option['review_instance'] + '/structure/review'
        option['backend_overrides'][member] = {'binding': {'tool': 'command', 'argv': ['echo']}, 'reason': 'Explicit fixture'}
    result = tasks.preview(state, 'demo', task, 1)
    assert result['route_admission']['status'] == 'blocked'
    assert result['runtime_status'] == 'not_queried' and not result['execution_started_by_operation']
    assert not Path(registered['execution']['state_directory']).exists()


def test_changed_envelope_or_embedded_bytes_cannot_be_read_as_the_original_task(prepared_composition):
    state, registered, task, _ = prepared_composition
    preview = tasks.preview(state, 'demo', task, 1)
    path = Path(registered['execution']['state_directory']) / 'tasks/new-task/task.spec.json'
    envelope = json.loads(path.read_bytes())
    next(iter(envelope['composition']['members'].values()))['binding'] = {'tool': 'codex'}
    path.write_text(json.dumps(envelope), encoding='utf-8')
    with pytest.raises(ValueError, match='envelope digest mismatch'):
        tasks.show(state, 'demo', task['task_id'])
    assert tasks.creation(state, 'demo', task['task_id'])['status'] == 'conflict'
    envelope = deepcopy(preview['files']['task.spec.json'])
    envelope['composition']['manifest']['files']['composition.json']['content_base64'] = base64.b64encode(b'{}').decode()
    envelope['sha256'] = task_envelopes.identity({k: v for k, v in envelope.items() if k != 'sha256'})
    path.write_text(json.dumps(envelope), encoding='utf-8')
    with pytest.raises(ValueError, match='original digest'):
        tasks.show(state, 'demo', task['task_id'])


@pytest.mark.parametrize('scenario', ['running', 'not-found', 'admission-collision', 'legacy-only'])
def test_composition_runtime_status_binds_full_history_without_mutations(prepared_composition, runtime_client, scenario):
    state, registered, task, created = prepared_composition
    root = Path(registered['execution']['state_directory'])
    document = json.loads((root / 'tasks/new-task/task.spec.json').read_bytes())
    before = _files(root)
    runtime_client(scenario)
    if scenario in ('admission-collision', 'legacy-only'):
        with pytest.raises(ValueError, match='JSON identity'):
            tasks.status(state, 'demo', task['task_id'], run_id='pinned-run')
    else:
        result = tasks.status(state, 'demo', task['task_id'], run_id='pinned-run')
        assert result['run_id'] == 'pinned-run'
        assert result['runtime_status'] == ('not_found' if scenario == 'not-found' else 'queried')
        if scenario == 'running':
            assert result['status']['admission_sha256'] == document['sha256']
    assert _files(root) == before


@pytest.mark.skipif(sys.platform != 'linux', reason='Formal cancellation uses the Linux reference runtime')
@pytest.mark.parametrize('scenario', ['normal', 'lost-ack', 'admission-collision'])
def test_composition_cancellation_preserves_full_input_and_original_signal_recovery(
        prepared_composition, native_client, cancellation_client, monkeypatch, scenario):
    pytest.importorskip('temporalio')
    state, registered, task, created = prepared_composition
    root = Path(registered['execution']['state_directory'])
    tasks.start(state, 'demo', task['task_id'], 1, created['intent_sha256'])
    path = root / 'sdk-fixture/server.json'
    original = json.loads(path.read_bytes())
    if scenario == 'admission-collision':
        other = deepcopy(original)
        next(iter(other['spec']['composition']['members'].values()))['backend_reason'] = 'Another complete admission'
        other['spec']['sha256'] = task_envelopes.identity({k: v for k, v in other['spec'].items() if k != 'sha256'})
        task_envelopes.unwrap(other['spec'])
        assert other['spec']['legacy_spec'] == original['spec']['legacy_spec']
        path.write_text(json.dumps(other))
    else:
        monkeypatch.setenv('ERGORA_TEST_CANCELLATION_SCENARIO', scenario)
    arguments = {'run_id': 'original-run', 'reason': 'Stop this exact review', 'confirm': True}
    if scenario in ('lost-ack', 'admission-collision'):
        with pytest.raises(ValueError, match='timed out' if scenario == 'lost-ack' else 'JSON identity'):
            tasks.cancel(state, 'demo', task['task_id'], 'stop-review', 1, **arguments)
    else:
        assert tasks.cancel(state, 'demo', task['task_id'], 'stop-review', 1, **arguments)['status'] == 'requested'
    current = tasks.cancellation(state, 'demo', task['task_id'], 'stop-review')
    if scenario == 'admission-collision':
        assert current['status'] == 'prepared' and not current['attempt_saved']
    else:
        assert current['status'] == ('unknown' if scenario == 'lost-ack' else 'requested')
        monkeypatch.setenv('ERGORA_TEST_CANCELLATION_SCENARIO', 'normal')
        resumed = tasks.resume_cancel(state, 'demo', task['task_id'], 'stop-review', 1,
                                      current['intent_sha256'], confirm=True)
        assert resumed['status'] == 'requested' and resumed['run_id'] == 'original-run'
        assert resumed['signal_delivery'] == ('history' if scenario == 'lost-ack' else 'acknowledged')
        assert tasks.resume_cancel(state, 'demo', task['task_id'], 'stop-review', 1,
                                   current['intent_sha256'], confirm=True) == resumed
        assert json.loads(path.read_bytes()) == original
    events = [json.loads(line)['event'] for line in (root / 'sdk-fixture/calls.jsonl').read_text().splitlines()]
    assert events.count('cancellation-signal') == (0 if scenario == 'admission-collision' else 1)
    assert json.loads((root / 'tasks/new-task/task.spec.json').read_bytes()) == original['spec']


@pytest.mark.parametrize('case', ['null-member', 'mode', 'binding', 'binding-fields', 'policy', 'policy-grant', 'policy-bool', 'policy-fields', 'sandbox-fields',
                                'requested-binding', 'diversity-policy', 'diversity-members'])
def test_reader_rejects_malformed_saved_member_values_even_with_a_recomputed_outer_digest(prepared_composition, case):
    state, registered, task, _ = prepared_composition
    envelope = tasks.show(state, 'demo', task['task_id'])['admission_envelope']
    composition = envelope['composition']
    path, member = next(iter(composition['members'].items()))
    if case == 'null-member':
        composition['members'][path] = None
    elif case == 'mode':
        member['mode'] = 'native'
    elif case == 'binding':
        member['binding'] = {'tool': 3}
    elif case == 'binding-fields':
        member['binding'] = {'tool': 'command', 'command': ['echo']}
    elif case == 'policy':
        member['policy']['mode'] = 'task-mcp'
    elif case == 'policy-grant':
        member['policy']['capabilities']['write'] = {'status': 'enforced', 'effective': ['workspace']}
    elif case == 'policy-bool':
        member['policy']['capabilities']['shell']['effective'] = 0
    elif case == 'policy-fields':
        member['policy']['command'] = ['sh']
    elif case == 'sandbox-fields':
        member['policy']['capabilities']['backend_sandbox'] = {'status': 'enforced', 'command': ['sh']}
    elif case == 'requested-binding':
        member['requested_binding'] = {'tool': 'another-historical-tool'}
    elif case == 'diversity-policy':
        composition['diversity']['policy'] = 'unchecked'
    else:
        composition['diversity']['implementer_backends'] = ['claude-code']
    envelope['sha256'] = task_envelopes.identity({k: v for k, v in envelope.items() if k != 'sha256'})
    path = Path(registered['execution']['state_directory']) / 'tasks/new-task/task.spec.json'
    path.write_text(json.dumps(envelope), encoding='utf-8')
    with pytest.raises(ValueError, match='composition|Diversity'):
        tasks.show(state, 'demo', task['task_id'])


@pytest.mark.parametrize('choice', ['mode', 'binding', 'backend-reason', 'diversity'])
def test_recovery_rejects_a_saved_definition_that_contradicts_its_frozen_member_choices(budget_creation, monkeypatch, choice):
    state, registered, task = budget_creation
    member = task['composition']['review_instance'] + '/structure/review'
    task['composition']['backend_overrides'][member] = {
        'binding': {'tool': 'claude-code'}, 'reason': 'Select the original independent reviewer'}
    assert tasks.prepare(state, 'demo', task, 1)['status'] == 'prepared'
    preview = tasks.preview(state, 'demo', task, 1)
    with monkeypatch.context() as patch:
        _worker_injection(patch, '', '''
from agent_platform import core
original_write = core.write
def interrupted(path, value, **kwargs):
    if path.name == 'agent-bindings.json' and '/tasks/' in str(path):
        raise OSError('pending original publication')
    return original_write(path, value, **kwargs)
core.write = interrupted
''')
        with pytest.raises(ValueError, match='pending original publication'):
            tasks.create(state, 'demo', task, 1, preview['preview_sha256'],
                         prepare_sha256=preview['prepare_sha256'])
    root = Path(registered['execution']['state_directory'])
    intent = root / 'ergora/task-creations/new-task.intent.json'
    record = json.loads(intent.read_bytes())
    option = record['definition']['composition']
    if choice == 'mode':
        option['mode'] = 'task-mcp'
    elif choice == 'binding':
        option['backend_overrides'][member]['binding']['model'] = 'different-model'
    elif choice == 'backend-reason':
        option['backend_overrides'][member]['reason'] = 'Different saved explanation'
    else:
        option['diversity']['reason'] = 'Different reason for allowing the same backend'
    intent.write_text(json.dumps(record), encoding='utf-8')
    before = _files(root)
    with pytest.raises(ValueError, match='composition|budget|definition'):
        tasks.resume_create(state, 'demo', task['task_id'], 1, task_envelopes.identity(record))
    assert _files(root) == before
