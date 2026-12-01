"""Frozen issue data is part of a new task's original input, never a grant."""

import json
import shutil
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.development_support import _files, _worker_injection
from fixtures.issues_support import bind, native, prepared_preview, publish_prepared

import ergora.configuration.projects as projects
import ergora.development.application as tasks
import ergora.development.handoff as handoff
import ergora.issues.application as issues
from ergora.development import envelopes as task_envelopes
from ergora.development.inputs import execution_input
from ergora.issues import identity as issue_sources


@pytest.mark.parametrize('issue_creation', ['github', 'gitlab'], indirect=True)
def test_offline_publication_preserves_full_origin_and_uses_a_distinct_input(issue_creation, monkeypatch):
    source, registered, definition, saved = issue_creation
    state = source.state
    monkeypatch.setenv('ERGORA_FIXTURE_ISSUE_TOKEN', 'unused-credential')
    binding = state.project('demo')['bindings']['tracker']
    projects.bind(state, 'demo', 'tracker', {**binding, 'token_env': 'ERGORA_FIXTURE_ISSUE_TOKEN'}, 2)
    monkeypatch.delenv('ERGORA_FIXTURE_ISSUE_TOKEN')
    # A credential-reference edit is not an origin edit. Capture revision2 and
    # current execution revision3 remain separate, without another tracker GET.
    preview = prepared_preview(state, definition, 3)
    assert preview == tasks.preview(state, 'demo', definition, 3)
    document = preview['files']['task.spec.json']
    assert preview['schema_version'] == 8 and document['schema_version'] == 12
    assert document['issue_source'] == saved and saved['payload']['observation']['context_only'] is True
    selected = execution_input(document)
    assert selected.spec == preview['files']['compiled.json']['spec']
    assert selected.stage_material() == {'issue_source': saved}
    assert selected.artifact_protocol == 'stage-artifacts-v1'
    assert selected.task_queue('dev') == 'dev.composition-v12'
    assert selected.request_root(Path('requests')) == Path('requests-composition-v12')
    selected.require_submission()
    assert not (Path(registered['execution']['state_directory']) / 'tasks').exists()
    created = publish_prepared(state, definition, 3, preview)
    assert created['status'] == 'published' and created['created_revision'] == 3
    assert created['composition']['issue_source']['observed_project'] == {'id': 'demo', 'revision': 2}
    assert publish_prepared(state, definition, 3, preview) == created
    assert tasks.show(state, 'demo', definition['task_id'])['admission_envelope'] == document
    runtime = Path(registered['execution']['state_directory'])
    original = _files(runtime)
    shutil.rmtree(Path(definition['composition']['manifest']))
    with state.connect() as db:
        db.execute('DELETE FROM issue_snapshots')
    projects.bind(state, 'demo', 'tracker', {'tool': 'manual'}, 3)
    assert tasks.resume_create(state, 'demo', definition['task_id'], 4, created['intent_sha256'])['status'] == 'published'
    assert tasks.show(state, 'demo', definition['task_id'])['admission_envelope']['issue_source'] == saved
    assert _files(runtime) == original and len(source.calls) == 1
    assert not any((runtime / name).exists() for name in ('requests', 'requests-composition-v12', 'receipts'))


@pytest.mark.parametrize('difference', ['host', 'api-path', 'namespace', 'local-id', 'native-id'])
def test_wrong_origins_or_changed_native_identity_cannot_publish(issue_creation, difference):
    source, registered, definition, saved = issue_creation
    state = source.state
    binding = state.project('demo')['bindings']['tracker']
    revision = 2
    if difference in ('host', 'api-path', 'namespace'):
        changed = {**binding, **({'project': 'other/repo'} if difference == 'namespace' else
            {'api_url': source.url.replace('127.0.0.1', 'localhost') if difference == 'host' else source.url + '/other-api'})}
        projects.bind(state, 'demo', 'tracker', changed, 2)
        revision = 3
    elif difference == 'local-id':
        definition['issue_id'] = '8'
    else:
        payload = deepcopy(saved['payload'])
        payload['observation']['issue']['native_id'] += 1
        with state.connect() as db:
            db.execute('UPDATE issue_snapshots SET document=? WHERE sha=?', (json.dumps(payload), saved['sha256']))
    result = tasks.prepare(state, 'demo', definition, revision)
    assert result['status'] == 'failed' and result['outcome']['cleanup_confirmed']
    runtime = Path(registered['execution']['state_directory'])
    original = runtime / 'ergora/task-creations/issue-task.prepare-work/process/stderr.txt'
    assert 'issue snapshot' in original.read_text().lower()
    assert not (runtime / 'tasks').exists()
    assert len(source.calls) == 1


def test_source_update_needs_another_creation_and_keeps_the_original_input(issue_creation):
    source, registered, definition, first = issue_creation
    state = source.state
    preview = prepared_preview(state, definition, 2)
    created = publish_prepared(state, definition, 2, preview)
    runtime = Path(registered['execution']['state_directory'])
    old_bytes = _files(runtime)
    source.raw = json.dumps(native('github', 'Updated task text')).encode()
    second = issues.capture(state, 'demo', '7', 2)['snapshot']
    definition['source']['snapshot_sha256'] = second['sha256']
    with pytest.raises(ValueError, match='definition|preparation|task'):
        publish_prepared(state, definition, 2, preview)
    assert _files(runtime) == old_bytes
    definition['task_id'] = 'issue-task-r2'
    revised = prepared_preview(state, definition, 2)
    publish_prepared(state, definition, 2, revised)
    assert tasks.creation(state, 'demo', 'issue-task')['intent_sha256'] == created['intent_sha256']
    assert tasks.show(state, 'demo', 'issue-task')['admission_envelope']['issue_source'] == first
    assert tasks.show(state, 'demo', 'issue-task-r2')['admission_envelope']['issue_source'] == second


def test_interrupted_source_publication_recovers_without_snapshot_or_current_binding(issue_creation, monkeypatch):
    source, registered, definition, saved = issue_creation
    state = source.state
    preview = prepared_preview(state, definition, 2)
    with monkeypatch.context() as patch:
        _worker_injection(patch, '', '''
from agent_platform import core
original_write = core.write
def interrupted(path, value, **kwargs):
    if path.name == 'task.spec.json' and '/tasks/' in str(path):
        raise OSError('source publication loss')
    return original_write(path, value, **kwargs)
core.write = interrupted
''')
        with pytest.raises(ValueError, match='source publication loss'):
            publish_prepared(state, definition, 2, preview)
    pending = tasks.creation(state, 'demo', definition['task_id'])
    assert pending['status'] == 'pending' and pending['intent_sha256'] == preview['preview_sha256']
    with state.connect() as db:
        db.execute('DELETE FROM issue_snapshots')
    shutil.rmtree(Path(definition['composition']['manifest']))
    projects.bind(state, 'demo', 'tracker', {'tool': 'manual'}, 2)
    completed = tasks.resume_create(state, 'demo', definition['task_id'], 3, pending['intent_sha256'])
    assert completed['status'] == 'published' and completed['created_revision'] == 2
    assert tasks.show(state, 'demo', definition['task_id'])['admission_envelope'] == preview['files']['task.spec.json']
    assert len(source.calls) == 1


def test_handoff_binds_complete_original_input_and_preserves_source_offline(issue_creation, evidence, tmp_path):
    source, _, definition, saved = issue_creation
    preview = prepared_preview(source.state, definition, 2)
    document = preview['files']['task.spec.json']
    selected = execution_input(document)
    index, binary = evidence
    index.update(task_id=definition['task_id'], workflow_id='dev-task/' + definition['task_id'],
                 request_sha256=selected.spec['request_sha256'], profile_sha256=selected.spec['profile_sha256'])
    selection = preview['files']['agent-bindings.json']
    index['contract'].update(spec=selected.spec, spec_sha256=task_envelopes.identity(selected.spec),
        agent_bindings=selection, agent_bindings_sha256=task_envelopes.identity(selection), **selected.evidence_contract())
    index['original_outcome'].update(task_id=definition['task_id'], request_sha256=selected.spec['request_sha256'],
                                     admission_sha256=document['sha256'])
    index['original_outcome_sha256'] = task_envelopes.identity(index['original_outcome'])
    path = tmp_path / 'issue-source.zip'
    exported = handoff.create(index, lambda artifact: binary, path)
    assert handoff.verify(path, sha256=exported['sha256'])['status'] == 'verified'
    with zipfile.ZipFile(path) as archive:
        assert json.loads(archive.read('manifest.json'))['index']['contract']['original_input']['issue_source'] == saved
    # A different valid source can share the same legacy spec. It must not
    # replace the complete input bound by the original outcome's admission SHA.
    changed = deepcopy(saved)
    changed['payload']['observation']['issue']['body'] += '\nChanged after execution'
    changed['sha256'] = task_envelopes.identity(changed['payload'])
    substituted = task_envelopes.wrap(selected.spec, document['composition'], changed, budget=document['budget'])
    index['contract'].update(execution_input(substituted).evidence_contract())
    with pytest.raises(ValueError, match='outcome identity'):
        handoff.create(index, lambda artifact: binary, tmp_path / 'substituted.zip')


@pytest.mark.parametrize('character', ['a', '中'])
def test_source_plus_ancestor_prompt_limit_rejects_without_publishing(issue_creation, character):
    source, registered, definition, _ = issue_creation
    state = source.state
    graph = task_envelopes.manifest_graph(prepared_preview(state, definition, 2)['files']['task.spec.json']['composition']['manifest'])
    # Raw tracker response still fits its 1 MiB read contract. The supplied
    # source plus inherited leaf prompt exceeds the actual prompt byte limit.
    leaf = next(item for item in graph['instances'] if item['path'] == 'root/development/work/implementation')
    size = (1_000_000 - len(leaf['prompt'].encode())) // len(character.encode())
    source.raw = json.dumps(native('github', character * size), ensure_ascii=False).encode()
    saved = issues.capture(state, 'demo', '7', 2)['snapshot']
    definition['source']['snapshot_sha256'] = saved['sha256']
    definition['task_id'] = 'issue-over-limit'
    result = tasks.prepare(state, 'demo', definition, 2)
    assert result['status'] == 'failed' and result['outcome']['cleanup_confirmed']
    runtime = Path(registered['execution']['state_directory'])
    original = runtime / 'ergora/task-creations/issue-over-limit.prepare-work/process/stderr.txt'
    assert 'input byte limit' in original.read_text()
    assert not (runtime / 'tasks').exists()


def test_snapshot_validation_keeps_strict_types_and_all_saved_bytes(source):
    bind(source, 'github')
    source.raw = json.dumps(native('github')).encode()
    saved = issues.capture(source.state, 'demo', '7', 2)['snapshot']
    issue_sources.validate_snapshot(saved)
    for change in ('boolean-revision', 'boolean-native', 'huge-native', 'body', 'etag', 'extra'):
        corrupted = deepcopy(saved)
        observed = corrupted['payload']['observation']
        if change == 'boolean-revision':
            observed['project']['revision'] = True
        elif change == 'boolean-native':
            observed['issue']['native_id'] = True
        elif change == 'huge-native':
            observed['issue']['native_id'] = 10 ** 1000
        elif change == 'body':
            observed['issue']['body'] += 'Changed'
        elif change == 'etag':
            observed['response']['etag'] = False
        else:
            observed['issue']['extra'] = 'unexpected'
        with pytest.raises(ValueError, match='snapshot'):
            issue_sources.validate_snapshot(corrupted)
