"""Preview approval and process-loss recovery preserve one native task contract."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.development_support import _files, _inject
from fixtures.registrations_support import design_policy, fixed_checks

import ergora.configuration.projects as projects
import ergora.configuration.registrations as registrations
import ergora.development.application as tasks
from ergora.storage.state import State


def test_design_policy_definition_is_rejected_before_creation_intent(registration):
    state, registered = registration
    registered.update(design_policy=design_policy())
    project = registrations.register(state, registered, 0)
    definition = {'schema_version': 1, 'task_id': 'blocked-task', 'task_type': 'repository-governance', 'issue_id': '1',
        'input': {'goal': 'Requires a supported design gate', 'allowed_paths': ['src'], 'acceptance': ['Keep gates'],
            'constraints': [], 'risk': 'standard',
            'work_units': [{'id': 'one', 'depends_on': [], 'paths': ['src'], 'instructions': 'Inspect source'}]}}
    before = _files(state.root / 'registrations')
    for operation in (lambda: tasks.preview(state, 'demo', definition, 1),
                      lambda: tasks.create(state, 'demo', definition, 1, '0' * 64)):
        with pytest.raises(ValueError, match='design_policy_execution_unsupported'):
            operation()
    assert state.project('demo') == project and _files(state.root / 'registrations') == before
    assert not _files(Path(registered['execution']['state_directory']))


@pytest.mark.skipif(sys.platform != 'linux', reason='Live fixed runtime requires Linux/WSL2')
def test_fixed_required_project_rejects_old_application_and_native_creation_without_effects(registration, monkeypatch, tmp_path):
    state, registered = registration
    registered['trusted_checks'] = fixed_checks(registered['execution']['installation'])
    project = registrations.register(state, registered, 0)
    definition = {'schema_version': 1, 'task_id': 'blocked-fixed-task', 'task_type': 'repository-governance', 'issue_id': '1',
        'input': {'goal': 'Cannot omit the registered fixed oracle', 'allowed_paths': ['src'],
            'acceptance': ['Keep the frozen checks'], 'constraints': [], 'risk': 'standard',
            'work_units': [{'id': 'one', 'depends_on': [], 'paths': ['src'], 'instructions': 'Inspect source'}]}}
    before = _files(state.root / 'registrations')
    config = Path(registered['execution']['config_directory'])
    native = _files(config)
    calls = []
    original = tasks.creation_process.task_creation

    def creation(*args, **kwargs):
        calls.append(args[2])
        return original(*args, **kwargs)

    monkeypatch.setattr(tasks.creation_process, 'task_creation', creation)
    for operation in (lambda: tasks.preview(state, 'demo', definition, 1),
                      lambda: tasks.create(state, 'demo', definition, 1, '0' * 64)):
        with pytest.raises(ValueError, match='composed formal task creation'):
            operation()
    assert calls == []
    # The dedicated compiler also refuses a direct application bypass before
    # it writes input.json or calls the original native task compiler.
    with pytest.raises(ValueError, match='composed formal task creation'):
        original(project, state.root, 'preview', {'definition': definition})
    input_path = tmp_path / 'raw-input.json'
    input_path.write_text(json.dumps(definition['input']), encoding='utf-8')
    installation = Path(registered['execution']['installation'])
    environment = dict(os.environ, AGENTFLOW_CONFIG_DIR=str(config),
        AGENTFLOW_STATE_DIR=registered['execution']['state_directory'], PYTHONDONTWRITEBYTECODE='1')
    environment['PYTHONPATH'] = os.pathsep.join((str(Path(tasks.__file__).parents[2]),
        str(installation / 'local'), str(installation / 'upstream/platform')))
    raw = subprocess.run([sys.executable, '-P', '-S', '-c',
        'from pathlib import Path; import sys; from agent_platform.projects import create_task; '
        'create_task("demo", "repository-governance", "raw-fixed-task", "1", Path(sys.argv[1]))', str(input_path)],
        capture_output=True, text=True, env=environment, timeout=30)
    assert raw.returncode != 0 and 'Fixed verification requires current unified task creation' in raw.stderr
    assert state.project('demo') == project and _files(state.root / 'registrations') == before
    assert _files(config) == native and not _files(Path(registered['execution']['state_directory']))


@pytest.mark.parametrize('template', ['repository-governance', 'large-change'])
def test_preview_is_stable_offline_and_create_freezes_the_original_contract(creation_project, template):
    state, registration, definition = creation_project
    definition['task_type'] = template
    definition['input']['risk'] = 'high' if template == 'large-change' else 'standard'
    root = Path(registration['execution']['state_directory'])
    before = state.project('demo')
    preview = tasks.preview(state, 'demo', definition, 1)
    assert preview == tasks.preview(State(state.root), 'demo', definition, 1)
    assert not root.exists() and state.project('demo') == before
    assert preview['execution_started_by_operation'] is False and preview['runtime_status'] == 'not_queried'
    files = preview['files']
    assert files['compiled.json']['spec'] == files['task.spec.json']
    assert 'trusted_checks' not in files['project.json'] and 'verification' not in files['task.spec.json']
    assert files['task.spec.json']['request']['input'] == definition['input']
    assert files['agent-bindings.json']['configuration'] == projects.effective_configuration(before)
    assert tasks.creation(state, 'demo', 'new-task')['status'] == 'not_recorded'
    assert not root.exists()
    result = tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
    assert result['status'] == 'published' and result['intent_sha256'] == preview['preview_sha256']
    assert result['execution_started_by_operation'] is False and result['created_revision'] == 1
    assert set(result['files'].values()) == {'matches'}
    assert {p.name: json.loads(p.read_bytes()) for p in (root/'tasks/new-task').iterdir()} == files
    original = _files(root)
    assert tasks.create(State(state.root), 'demo', definition, 1, preview['preview_sha256']) == result
    assert tasks.resume_create(State(state.root), 'demo', 'new-task', 1, result['intent_sha256']) == result
    assert _files(root) == original
    assert tasks.show(state, 'demo', 'new-task')['spec'] == files['task.spec.json']
    assert not (root/'requests').exists() and not (root/'receipts').exists()


@pytest.mark.parametrize('mutation,match', [
    (lambda d: d.update(schema_version=True), 'schema_version'),
    (lambda d: d.update(schema_version=8), 'schema_version'),
    (lambda d: d.update(budget={'wall_seconds': 60, 'cleanup_seconds': 5, 'model_invocations': 4}), 'composition'),
    (lambda d: d.update(source={'snapshot_sha256': '0' * 64}), 'composition'),
    (lambda d: d.update(task_id='../escape'), 'task_id'),
    (lambda d: d.update(task_type='training-optimization'), 'task_type'),
    (lambda d: d.update(extra=True), 'Additional properties'),
    (lambda d: d['input'].update(allowed_paths=['outside']), 'scope|path|policy'),
    (lambda d: d['input'].update(risk='critical'), 'risk'),
    (lambda d: d['input']['work_units'][0].update(depends_on=['missing']), 'dependency|unknown'),
])
def test_invalid_inputs_are_rejected_without_actual_task_files(creation_project, mutation, match):
    state, registration, definition = creation_project
    mutation(definition)
    with pytest.raises(ValueError, match=match):
        tasks.preview(state, 'demo', definition, 1)
    assert not Path(registration['execution']['state_directory']).exists()


def test_stale_approval_binding_and_registration_drift_are_visible(creation_project):
    state, registration, definition = creation_project
    preview = tasks.preview(state, 'demo', definition, 1)
    changed = deepcopy(definition)
    changed['input']['goal'] = 'Changed goal'
    with pytest.raises(ValueError, match='preview changed'):
        tasks.create(state, 'demo', changed, 1, preview['preview_sha256'])
    for revision in (True, '1', 0, 2):
        with pytest.raises(ValueError, match='revision'):
            tasks.create(state, 'demo', definition, revision, preview['preview_sha256'])
    projects.bind(state, 'demo', 'reviewer', {'tool': 'codex'}, 1)
    with pytest.raises(ValueError, match='revision changed'):
        tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
    with pytest.raises(ValueError, match='preview changed'):
        tasks.create(state, 'demo', definition, 2, preview['preview_sha256'])
    path = Path(registration['execution']['config_directory'])/'policies/demo/execution.json'
    path.write_text('{"allowed_task_types": []}', encoding='utf-8')
    with pytest.raises(ValueError, match='drift'):
        tasks.preview(state, 'demo', definition, 2)
    assert not Path(registration['execution']['state_directory']).exists()


@pytest.mark.parametrize('published_files', range(8))
def test_every_publication_interruption_resumes_the_original_snapshot(creation_project, monkeypatch, published_files):
    state, registration, definition = creation_project
    preview = tasks.preview(state, 'demo', definition, 1)
    _inject(monkeypatch, f'''
original_init = _Creation.__init__
def initialize(self, *args):
    original_init(self, *args)
    original_write = self.core.write
    count = 0
    def interrupted(path, value, **kwargs):
        nonlocal count
        if path.parent == self.target or path == self.result_path:
            if count == {published_files}:
                raise OSError('simulated publication loss')
            count += 1
        return original_write(path, value, **kwargs)
    self.core.write = interrupted
_Creation.__init__ = initialize
''')
    with pytest.raises(ValueError, match='publication loss'):
        tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
    monkeypatch.undo()
    status = tasks.creation(State(state.root), 'demo', definition['task_id'])
    assert status['status'] == 'pending'
    assert list(status['files'].values()).count('matches') == published_files
    assert status['intent_sha256'] == preview['preview_sha256']
    projects.bind(state, 'demo', 'reviewer', {'tool': 'codex', 'model': 'new-model'}, 1)
    _inject(monkeypatch, "def forbidden(self):\n    raise AssertionError('resume must not recompile')\n_Creation.compile = forbidden")
    result = tasks.resume_create(State(state.root), 'demo', definition['task_id'], 2, status['intent_sha256'])
    assert result['status'] == 'published' and result['project_revision'] == 2 and result['created_revision'] == 1
    assert result['agent_bindings'] == preview['files']['agent-bindings.json']
    assert result['agent_bindings']['bindings']['reviewer'] != state.project('demo')['bindings']['reviewer']


def test_intent_failure_precedes_all_native_task_files(creation_project, monkeypatch):
    state, registration, definition = creation_project
    preview = tasks.preview(state, 'demo', definition, 1)
    _inject(monkeypatch, '''
original_init = _Creation.__init__
def initialize(self, *args):
    original_init(self, *args)
    original_write = self.core.write
    def interrupted(path, value, **kwargs):
        if path == self.intent_path:
            raise OSError('intent storage failed')
        return original_write(path, value, **kwargs)
    self.core.write = interrupted
_Creation.__init__ = initialize
''')
    with pytest.raises(ValueError, match='intent storage failed'):
        tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
    root = Path(registration['execution']['state_directory'])
    assert not (root/'tasks').exists()
    assert not list(root.rglob('*.intent.json'))


@pytest.mark.parametrize('interrupted', [False, True])
def test_large_aggregate_intent_keeps_each_contract_bound_and_remains_recoverable(creation_project, monkeypatch, interrupted):
    state, registration, definition = creation_project
    definition['input']['acceptance'] = [f'{i:02d}:' + 'a' * 3990 for i in range(51)]
    preview = tasks.preview(state, 'demo', definition, 1)
    if interrupted:
        _inject(monkeypatch, '''
original_init = _Creation.__init__
def initialize(self, *args):
    original_init(self, *args)
    original_write = self.core.write
    def interrupted(path, value, **kwargs):
        if path == self.target / 'task.spec.json':
            raise OSError('large intent publication interrupted')
        return original_write(path, value, **kwargs)
    self.core.write = interrupted
_Creation.__init__ = initialize
''')
        with pytest.raises(ValueError, match='large intent publication interrupted'):
            tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
        monkeypatch.undo()
    else:
        tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
    root = Path(registration['execution']['state_directory'])
    intent = root / 'ergora/task-creations/new-task.intent.json'
    original = intent.read_bytes()
    assert len(original) > 1_048_576
    assert all(p.stat().st_size <= 1_048_576 for p in (root/'tasks/new-task').iterdir())
    status = tasks.creation(State(state.root), 'demo', 'new-task')
    assert status['status'] == ('pending' if interrupted else 'published')
    restored = tasks.resume_create(State(state.root), 'demo', 'new-task', 1, status['intent_sha256'])
    assert restored['status'] == 'published'
    assert tasks.create(state, 'demo', definition, 1, preview['preview_sha256']) == restored
    assert intent.read_bytes() == original


def test_conflicts_legacy_ids_and_foreign_controls_are_never_adopted(creation_project, tmp_path):
    state, registration, definition = creation_project
    preview = tasks.preview(state, 'demo', definition, 1)
    tasks.create(state, 'demo', definition, 1, preview['preview_sha256'])
    different = deepcopy(definition)
    different['input']['goal'] = 'Different task'
    other_preview = tasks.preview(state, 'demo', different, 1)
    with pytest.raises(ValueError, match='different creation intent'):
        tasks.create(state, 'demo', different, 1, other_preview['preview_sha256'])
    root = Path(registration['execution']['state_directory'])
    path = root/'tasks/new-task/task.json'
    value=json.loads(path.read_bytes())
    value['input']['goal']='Out of band edit'
    path.write_text(json.dumps(value), encoding='utf-8')
    assert tasks.creation(state, 'demo', 'new-task')['status'] == 'conflict'
    before=_files(root)
    with pytest.raises(ValueError, match='conflict'):
        tasks.resume_create(state, 'demo', 'new-task', 1, preview['preview_sha256'])
    assert _files(root)==before
    definition['task_id']='legacy-task'
    preview=tasks.preview(state,'demo',definition,1)
    (root/'tasks/legacy-task').mkdir()
    with pytest.raises(ValueError,match='legacy tasks cannot be adopted'):
        tasks.create(state,'demo',definition,1,preview['preview_sha256'])
    with pytest.raises(ValueError,match='No saved creation intent'):
        tasks.resume_create(state,'demo','legacy-task',1,preview['preview_sha256'])
    other=State(tmp_path/'foreign-control')
    with other.connect() as db:
        db.execute('INSERT INTO projects VALUES (?,?)',('demo',json.dumps(state.project('demo'))))
    with pytest.raises(ValueError,match='another project, registration or control'):
        tasks.creation(other,'demo','new-task')
    with pytest.raises(ValueError,match='another control'):
        tasks.preview(other,'demo',definition,1)


def test_parallel_creates_and_lost_response_keep_one_intent(creation_project, monkeypatch):
    state, registration, definition = creation_project
    preview=tasks.preview(state,'demo',definition,1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes=list(pool.map(lambda _:tasks.create(State(state.root),'demo',definition,1,preview['preview_sha256']),range(2)))
    assert outcomes[0]==outcomes[1] and outcomes[0]['status']=='published'
    root=Path(registration['execution']['state_directory'])
    before=_files(root)
    original=subprocess.run
    calls=[]
    def lost(argv,**kwargs):
        result=original(argv,**kwargs)
        calls.append(result)
        raise subprocess.TimeoutExpired(argv,30)
    monkeypatch.setattr(subprocess,'run',lost)
    with pytest.raises(ValueError,match='timed out; inspect task creation status'):
        tasks.create(state,'demo',definition,1,preview['preview_sha256'])
    assert len(calls)==1 and calls[0].returncode==0
    monkeypatch.undo()
    assert tasks.creation(State(state.root),'demo','new-task')['status']=='published'
    assert tasks.resume_create(state,'demo','new-task',1,preview['preview_sha256'])==outcomes[0]
    assert _files(root)==before


@pytest.mark.skipif(os.name=='nt',reason='POSIX symlink/FIFO fixtures')
@pytest.mark.parametrize('kind',['symlink','fifo','oversized','invalid-json'])
def test_saved_intent_has_a_bounded_regular_file_boundary(creation_project, kind):
    state, registration, definition=creation_project
    preview=tasks.preview(state,'demo',definition,1)
    tasks.create(state,'demo',definition,1,preview['preview_sha256'])
    root=Path(registration['execution']['state_directory'])
    path=root/'ergora/task-creations/new-task.intent.json'
    stored=path.with_suffix('.saved')
    path.rename(stored)
    if kind=='symlink':
        path.symlink_to(stored)
    elif kind=='fifo':
        os.mkfifo(path)
    elif kind=='oversized':
        path.write_bytes(b' '* (16*1_048_576+1))
    else:
        path.write_text('{')
    with pytest.raises(ValueError):
        tasks.creation(state,'demo','new-task')


def test_cli_and_api_share_preview_creation_and_recovery(creation_project, tmp_path):
    pytest.importorskip('fastapi')
    from fastapi.testclient import TestClient

    from ergora.interfaces.web import create_app
    state, registration, definition=creation_project
    path=tmp_path/'task.json'
    path.write_text(json.dumps(definition),encoding='utf-8')
    def cli(*args):
        result=subprocess.run([sys.executable,'-m','ergora','--home',str(state.root),'run', 'development',*args],
                              capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert result.returncode==0,result.stderr
        return json.loads(result.stdout)
    preview=cli('preview','demo','--definition',str(path),'--revision','1')
    client=TestClient(create_app(state.root),base_url='http://127.0.0.1')
    headers={'X-Ergora-Request':'1','Origin':'http://127.0.0.1'}
    uri='/api/projects/demo/tasks'
    payload={'definition':definition,'revision':1}
    assert client.post(uri+'/preview',json=payload).status_code==403
    assert client.post(uri+'/preview',json=payload,headers={**headers,'Origin':'https://other.test'}).status_code==403
    assert client.post(uri+'/preview',json={**payload,'revision':True},headers=headers).status_code==422
    response=client.post(uri+'/preview',json=payload,headers=headers)
    assert response.status_code==200,response.text
    assert response.json()==preview
    payload['preview_sha256']=preview['preview_sha256']
    created=client.post(uri,json=payload,headers=headers)
    assert created.status_code==200,created.text
    assert created.json()==cli('create','demo','--definition',str(path),'--revision','1','--preview-sha256',preview['preview_sha256'])
    assert client.get(uri+'/new-task/creation').json()==cli('creation','demo','new-task')
    resumed=client.post(uri+'/new-task/resume-create',json={'revision':1,'intent_sha256':preview['preview_sha256']},headers=headers)
    assert resumed.json()==cli('resume-create','demo','new-task','--revision','1','--intent-sha256',preview['preview_sha256'])


@pytest.mark.skipif(os.name == 'nt', reason='POSIX symlink fixtures')
def test_bounded_native_readers_covers_value_bound_aliases_writes_and_restores(creation_project, tmp_path):
    state, registration, definition = creation_project
    install = Path(registration['execution']['installation'])
    config = Path(registration['execution']['config_directory'])
    policy_dir = config / 'policies' / 'demo'
    policy_dir.mkdir(parents=True, exist_ok=True)
    real_policy = tmp_path / 'real-execution.json'
    real_policy.write_text(json.dumps({'allowed_task_types': ['repository-governance']}), encoding='utf-8')
    policy_path = policy_dir / 'execution.json'
    policy_path.unlink(missing_ok=True)
    policy_path.symlink_to(real_policy)
    real_target = tmp_path / 'real-write-target.json'
    real_target.write_text(json.dumps({'ok': True}), encoding='utf-8')
    link_target = tmp_path / 'linked-write-target.json'
    link_target.symlink_to(real_target)
    payload = {
        'project': state.project('demo'),
        'control_home': str(state.root),
        'definition': definition,
        'task_id': definition['task_id'],
    }
    script = """
import json, sys
from pathlib import Path
from types import SimpleNamespace
from agent_platform import core, projects
from ergora.development.runtime.creation import _Creation, bounded_native_readers

payload, link_target = json.loads(sys.stdin.read())
orig_core_read = core.read
orig_projects_read = projects.read
assert orig_projects_read is orig_core_read

creation = _Creation(payload)
assert core.read is orig_core_read
assert projects.read is orig_projects_read

with bounded_native_readers(SimpleNamespace()):
    assert core.read is orig_core_read

try:
    with creation.bounded_native_readers():
        assert core.read == creation.document
        assert projects.read == creation.document
        try:
            projects.check_task_type('demo', 'repository-governance')
            raise AssertionError('pre-imported projects.check_task_type followed symlink')
        except OSError:
            pass
        try:
            core.write(Path(link_target), {'ok': True})
            raise AssertionError('core.write followed symlink on FileExistsError readback')
        except OSError:
            pass
        from agent_platform import cli
        assert cli.read == creation.document
        raise RuntimeError('verify restore on exception')
except RuntimeError as exc:
    assert str(exc) == 'verify restore on exception'

assert core.read is orig_core_read
assert projects.read is orig_projects_read
assert cli.read is orig_core_read
print('OK')
"""
    env = dict(
        os.environ,
        AGENTFLOW_CONFIG_DIR=str(config),
        AGENTFLOW_STATE_DIR=str(registration['execution']['state_directory']),
        PYTHONPATH=os.pathsep.join([
            str(install / 'local'),
            str(install / 'upstream' / 'platform'),
            str(Path(__file__).resolve().parents[1] / 'src'),
        ]),
    )
    result = subprocess.run(
        [sys.executable, '-c', script],
        input=json.dumps([payload, str(link_target)]),
        capture_output=True,
        text=True,
        encoding='utf-8',
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'OK'


@pytest.mark.parametrize('bad_version', [True, 1.0])
def test_strict_integer_schema_version_rejects_bool_and_float(tmp_path, bad_version):
    import hashlib

    from ergora.configuration import verification as config_verification
    from ergora.development import design, envelopes, verification
    from ergora.storage.assets import manifest_digest

    # 1. validate_amendment
    base_ok = {'schema_version': 1, 'task_id': 'successor-task', 'composition': {}, 'budget': {}}
    valid_amendment = {
        **base_ok,
        'amendment': {
            'project': 'demo',
            'project_revision': 1,
            'change': 'Narrow allowed paths',
            'definition_sha256': envelopes.identity(base_ok),
            'predecessor': {'task_id': 'original-task'},
        },
    }
    envelopes.validate_amendment(valid_amendment, 'demo', 1, task_id='successor-task')

    base_bad = {**base_ok, 'schema_version': bad_version}
    bad_amendment = {
        **base_bad,
        'amendment': {
            **valid_amendment['amendment'],
            'definition_sha256': envelopes.identity(base_bad),
        },
    }
    with pytest.raises(ValueError, match='Amendment must bind'):
        envelopes.validate_amendment(bad_amendment, 'demo', 1, task_id='successor-task')

    # 2. require_execution_support
    design.require_execution_support({'registration': {'schema_version': 1, 'definition': {}}})
    with pytest.raises(ValueError, match='design_policy_execution_unsupported'):
        design.require_execution_support({'registration': {'schema_version': bad_version, 'definition': {}}})

    # 3. job_subject (both record.schema_version and record.definition.schema_version)
    script_text = 'print("ok")\n'
    script_sha = hashlib.sha256(script_text.encode('utf-8')).hexdigest()
    source_files = {'check.py': {'text': script_text, 'sha256': script_sha, 'executable_bits': 0}}
    trusted_checks = {
        'smoke': {
            'format': 'fixed-text-observations',
            'coverage': 'Verify strict integer schema version checks',
            'entrypoint': 'check.py',
            'source': {
                'files': source_files,
                'digest': manifest_digest({'check.py': {'sha256': script_sha, 'executable_bits': 0}}),
            },
            'runtime': {'executable': '/usr/bin/python3', 'resolved': '/usr/bin/python3', 'sha256': 'a' * 64},
            'candidate_paths': ['src/app.py'],
            'cases': [{'id': 'c1', 'input': {}, 'expected': {'ok': True}}],
            'wall_seconds': 5,
        }
    }
    project = {
        'id': 'demo',
        'revision': 1,
        'registration': {'sha256': 'b' * 64, 'definition': {'trusted_checks': trusted_checks}},
    }
    fixed = config_verification.snapshot(project)
    assert fixed is not None
    document = {
        'sha256': 'c' * 64,
        'legacy_spec': {'request': {'task_id': 'task-1'}},
        'verification': fixed,
    }
    job = {'job_id': 'job-1', 'job_sha256': 'd' * 64, 'context': {'expected_candidate_sha': 'e' * 40}}
    intent_path = tmp_path / 'ergora' / 'task-creations' / 'task-1.intent.json'
    intent_path.parent.mkdir(parents=True)
    valid_record = {
        'schema_version': 1,
        'project': 'demo',
        'project_revision': 1,
        'registration_sha256': 'b' * 64,
        'definition': {'schema_version': 1, 'composition': {}, 'budget': {}},
        'files': {'task.spec.json': document, 'project.json': {'trusted_checks': fixed['checks']}},
    }
    intent_path.write_text(json.dumps(valid_record), encoding='utf-8')
    assert verification.job_subject(document, job, tmp_path)['task_id'] == 'task-1'

    for mutated in (
        {**valid_record, 'schema_version': bad_version},
        {**valid_record, 'definition': {**valid_record['definition'], 'schema_version': bad_version}},
    ):
        intent_path.write_text(json.dumps(mutated), encoding='utf-8')
        with pytest.raises(ValueError, match='Fixed verification differs from the complete original creation'):
            verification.job_subject(document, job, tmp_path)


def test_non_budgeted_creation_rejects_partial_composed_definition_keys(tmp_path):
    from ergora.development.runtime.creation import _Creation

    creator = object.__new__(_Creation)
    creator.payload = {'operation': 'preview', 'definition': {'schema_version': 1, 'budget': {}}}
    creator.project = {'id': 'demo', 'revision': 1}
    creator.task_id = 'task-1'
    with pytest.raises(ValueError, match='Budgeted creation requires its original preparation owner'):
        creator._run(tmp_path)
