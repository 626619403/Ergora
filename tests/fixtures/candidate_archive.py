"""A closed original export journal for read-only consumers."""

from pathlib import Path

from ergora.configuration import registrations
from ergora.storage import candidate_exports
from ergora.storage.assets import canonical_sha256 as sha
from ergora.storage.assets import write_immutable_record as write


def save_creation(state, project, target):
    reg = project['registration']
    execution = reg['definition']['execution']
    root = Path(execution['state_directory'])
    candidate = reg['definition']['base_sha']
    request = {'task_id': target, 'task_type': 'repository-governance', 'input': {'goal': 'Check the candidate'},
               'tracker': {**reg['definition']['tracker'], 'issue_id': '7'}, 'repository': {'base_sha': candidate, 'starting_sha': candidate}}
    spec = {'request': request, 'profile': {}, 'request_sha256': sha(request), 'profile_sha256': sha({})}
    files = {'task.json': {}, 'policy.json': {}, 'binding.json': {}, 'agent-bindings.json': {},
             'task.spec.json': spec, 'compiled.json': {'spec': spec}, 'project.json': reg['files']['projects/demo.json']}
    created = {'schema_version': 1, 'project': 'demo', 'project_revision': project['revision'], 'repo': project['repo'], 'execution': execution,
               'control_home': str(state.root), 'registration_sha256': reg['sha256'], 'definition': {'task_id': target}, 'files': files}
    for name, body in files.items():
        write(root / 'tasks' / target / name, body)
    def record(kind, phase, value):
        write(root / 'ergora' / ('task-' + kind) / (target + '.' + phase + '.json'), value)
    record('creations', 'intent', created)
    record('creations', 'result', {'schema_version': 1, 'project': 'demo', 'task_id': target, 'intent_sha256': sha(created),
                                   'compiled_sha256': sha(files['compiled.json']), 'file_content_sha256': {k: sha(v) for k, v in files.items()}})
    return created


def save_export(state, definition):
    project = registrations.register(state, definition, 0)
    target = 'new-task'
    created = save_creation(state, project, target)
    root = Path(created['execution']['state_directory'])
    candidate = project['registration']['definition']['base_sha']
    spec = created['files']['task.spec.json']
    def record(kind, phase, value):
        write(root / 'ergora' / ('task-' + kind) / (target + '.' + phase + '.json'), value)
    submission = {k: created[k] for k in ('schema_version', 'project', 'project_revision', 'execution', 'control_home', 'registration_sha256')}
    submission.update(operation='start', task_id=target, workflow_id='dev-task/' + target, creation_sha256=sha(created), spec_sha256=sha(spec))
    attempt = {'schema_version': 1, 'intent_sha256': sha(submission), 'workflow_id': submission['workflow_id'], 'spec_sha256': sha(spec)}
    record('submissions', 'intent', submission)
    record('submissions', 'attempt', attempt)
    record('submissions', 'result', {**attempt, 'run_id': 'original-run'})
    original = {'repo': project['repo'], 'branch': 'candidate', 'candidate_sha': candidate}
    intent = {**submission, **original, 'operation': 'export', 'submission_sha256': sha(submission), 'run_id': 'original-run', 'actor_id': 'operator'}
    attempt = {'schema_version': 1, 'intent_sha256': sha(intent), 'workflow_id': intent['workflow_id'], 'run_id': intent['run_id'], 'outcome_sha256': '1' * 64}
    record('exports', 'intent', intent)
    record('exports', 'attempt', attempt)
    record('exports', 'result', {**attempt, 'lease_released': True})
    write(root / 'tasks' / target / 'export.json', original)
    return candidate_exports.export_status(state, project['id'], target)
