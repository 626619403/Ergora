"""Original stage owners exercised with real processes and deterministic CLI protocols."""

import asyncio
import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime

import ergora.agents.runs as agent_runs
import ergora.definitions.agents as agent_definitions
import ergora.definitions.workflows as workflows


def prepare(root, state, task_input, kind, examples, mode):
    if mode == 'composition-work-materials-development-specialists':
        import runpy
        import subprocess

        example = examples / 'composition/development-specialists'
        published = runpy.run_path(str(example / 'publish.py'))['publish'](state, example, version='1.0.0')
        definition = json.loads((example / 'task.example.json').read_bytes())
        definition.update(task_id='task-1', issue_id='1', starting_sha=subprocess.check_output(
            ['git', '-C', str(root / 'repo'), 'rev-parse', 'HEAD'], text=True).strip())
        definition['input'].update(allowed_paths=['src'])
        for unit in definition['input']['work_units']:
            unit['paths'] = ['src/' + unit['id'] + '.py']
            unit['instructions'] += ' fixture-shared-contract'
        definition['composition']['preparation']['repository_paths'] = ['src']
        definition['composition'].update(manifest=published['manifest']['path'], manifest_digest=published['manifest']['digest'])
        definition['budget'].update(wall_seconds=300, cleanup_seconds=15)
        return definition
    for path in (examples / 'agents/kernel-implementer', examples / 'agents/validation-implementer',
                 examples / 'agents/architecture-reviewer', *sorted((examples / 'composition/agents').iterdir())):
        agent_definitions.import_bundle(state, path)
    for name in ('structure-review', 'correctness-review', 'test-value-review', 'parallel-review', 'specialist-work', 'specialist-delivery'):
        workflows.import_bundle(state, examples / 'composition' / name)
    grant = json.loads((examples / 'composition/preview-grant.json').read_bytes())
    from full_stage_acceptance import prepare_graph

    identity, version = prepare_graph(root, state, examples, concurrency=1 if mode.endswith('-serial') else 2,
                                      serial_review='-review-source-' in mode)
    manifest = workflows.prepare_manifest(state.root, identity, version, grant, root / 'manifest')
    task_input['work_units'] = [
        {'id': 'implementation', 'depends_on': [], 'paths': ['src/new.py'], 'instructions': 'Implement the fixture'},
        {'id': 'validation', 'depends_on': ['implementation'], 'paths': ['src/validation.py'], 'instructions': 'Validate the fixture'}]
    if mode.endswith('-scope') or mode.endswith('-commit'):
        task_input['work_units'][0]['instructions'] += ' fixture-work-' + mode.rsplit('-', 1)[1]
    definition = {'schema_version': 8, 'task_id': 'task-1', 'task_type': kind, 'issue_id': '1', 'input': task_input,
        'budget': {'wall_seconds': 300, 'cleanup_seconds': 15, 'model_invocations': 11},
        'composition': {'manifest': manifest['path'], 'manifest_digest': manifest['digest'], 'review_protocol': 'dag-v1',
            'review_instance': 'root/review', 'mode': 'text-only', 'diversity': {'policy': 'allow-same'},
            'execution': {'protocol': 'work-units-v2',
                'instance': 'root/work', 'mode': 'workspace-task-mcp',
                'assignments': {unit['id']: 'root/work/' + unit['id'] for unit in task_input['work_units']}},
            'backend_overrides': {path: {'binding': {'tool': 'codex', 'sandbox': 'current-container'},
                                        'reason': 'Explicit trusted-container protocol acceptance'}
                                  for path in (*('root/work/' + unit['id'] for unit in task_input['work_units']),
                                               'root/review/structure/review', 'root/review/correctness/review',
                                               'root/review/test-value/review')}}}
    if mode == 'composition-work-materials-issue-source':
        from unittest.mock import patch

        import ergora.configuration.projects as projects
        import ergora.issues.application as issues
        import ergora.issues.backends as issue_backends

        revision = state.project('demo')['revision']
        projects.bind(state, 'demo', 'tracker', {'tool': 'github', 'project': 'fixtures/demo'}, revision)
        # Synthetic observation: this protocol fixture never contacts a tracker
        # or model. The independent issue tests exercise real loopback capture.
        observation = {'schema_version': 1, 'source': {'provider': 'github', 'api_url': 'https://api.github.com',
            'project': 'fixtures/demo', 'issue_id': '1'}, 'issue': {'native_id': 9001, 'title': 'Source protocol fixture',
            'body': '完整来源必须进入每个执行与审查实例。\nNo additional permissions.\n', 'state': 'open',
            'labels': ['fixture'], 'web_url': 'https://github.com/fixtures/demo/issues/1', 'updated_at': '2026-01-01T00:00:00Z'},
            'response': {'sha256': hashlib.sha256(b'synthetic-fixture-response').hexdigest(), 'etag': None}, 'context_only': True}
        with patch.object(issue_backends.GitHubBackend, 'read', return_value=observation):
            saved = issues.capture(state, 'demo', '1', revision + 1)['snapshot']
        definition['source'] = {'snapshot_sha256': saved['sha256']}
    option = definition['composition']
    def nested(path):
        return 'root/development/' + path.removeprefix('root/')
    option['review_instance'] = nested(option['review_instance'])
    option['execution']['instance'] = nested(option['execution']['instance'])
    option['execution']['assignments'] = {key: nested(path) for key, path in option['execution']['assignments'].items()}
    option['backend_overrides'] = {nested(path): value for path, value in option['backend_overrides'].items()}
    option.update(native={'protocol': 'six-stage-v1', 'instance': 'root/development'},
        preparation={'protocol': 'preparation-dag-v1', 'mode': 'task-mcp', 'repository_paths': ['src'],
            **{stage: {'instance': 'root/development/preparation/' + stage,
                       'coordinator': 'root/development/preparation/' + stage + '/coordinator'}
               for stage in ('inventory', 'plan')}})
    model = ('fixture-unread-inventory' if mode.endswith('-unread') else
             'fixture-capacity-inventory' if mode.endswith('-capacity') else 'fixture-complete-inventory')
    for name in ('expert-a', 'coordinator'):
        option['backend_overrides']['root/development/preparation/inventory/' + name] = {
            'binding': {'tool': 'codex', 'model': model}, 'reason': 'Deterministic complete-material protocol fixture'}
    option['backend_overrides']['root/development/preparation/plan/expert-a'] = {
        'binding': {'tool': 'codex', 'model': 'fixture-complete-plan'},
        'reason': 'Complete planner original reaches the trusted plan and final measurement materials'}
    if '-review-source-' in mode:
        option['backend_overrides'] = {path: binding for path, binding in option['backend_overrides'].items()
                                       if not path.startswith(option['review_instance'] + '/')}
        option['backend_overrides'][option['review_instance'] + '/structure'] = {
            'binding': {'tool': 'codex', 'model': 'fixture-reject'},
            'reason': 'Preserve the original advisory request for changes'}
    if mode.endswith('-context'):
        option['mode'] = 'task-mcp'
        import ergora.definitions.skills as skill_assets
        import ergora.improvement.memory as memory

        record = memory.save(state, 'demo', 'Frozen explicit context survives canonical deletion.',
                             {'uri': 'repo://selected-memory', 'revision': 'fixture-v1'})
        source = root / 'selected-context-evidence'
        (source / 'references').mkdir(parents=True)
        (source / 'SKILL.md').write_text('---\nname: selected-context-evidence\ndescription: Selected full material fixture\n---\nRead references/complete.md completely.\n')
        (source / 'references/complete.md').write_bytes(b'Explicit selected Skill attachment.\n' * 2100)
        skill = skill_assets.import_bundle(state, 'demo', source)
        definition['context'] = {'root_version': '1.1.1',
            'memories': [{'id': record['id'], 'revision': record['revision']}],
            'skills': [{'name': skill['name'], 'digest': skill['digest'], 'revision': 1}]}
    return definition


async def exercise(root, case, app, activities, installation, state, runtime, requests, records):
    from agent_platform import executor as native
    from agent_platform.core import read
    from dev_platform.workflow import StopWork
    from temporalio import workflow

    from ergora.development.runtime.executor import process

    workflow.now = lambda: datetime.now(UTC)
    selected = case == 'materials-specialists'
    jobs = {}

    async def call(name, value, result_type=dict):
        if name == 'dev_submit':
            stage = value['stage']
            if stage == 'work:validation' and case in ('source-artifact', 'source-claim'):
                first = records['work:implementation']
                if case.endswith('source-artifact'):
                    artifact = next(item for item in first['artifacts'] if item['name'] == 'change-summary')
                    (runtime / 'artifacts' / artifact['path']).write_bytes(b'Changed original work material')
                else:
                    with native.ledger() as db, db:
                        db.execute('UPDATE jobs SET session=? WHERE id=?', ('different-original-session', first['job_id']))
            job = await activities.submit(value)
            jobs[stage] = job
            path = requests / 'task-1' / (job['job_id'] + '.json')
            if selected and stage == 'work:server':
                # Drop the completed original reply, then reconcile the same job;
                # a second process observation must not claim another model slot.
                first = await asyncio.to_thread(process, path, state.root)
                invocation = read(runtime / 'workspaces/task-1/jobs' / job['job_id'] / 'output/selected-agent/invocation.json')
                receipt = await asyncio.to_thread(process, path, state.root)
                assert receipt == first
                assert len([run for run in agent_runs.runs(state, 'demo')
                            if run.get('input_digest') == invocation['input_digest']]) == 1
            else:
                receipt = await asyncio.to_thread(process, path, state.root)
            records[stage] = receipt
            return job
        assert name == 'dev_poll'
        return await activities.poll(value)

    app.call = call
    try:
        await app.units()
    except StopWork:
        assert case in ('source-artifact', 'source-claim', 'scope', 'commit'), (case, records)
        stage = 'work:validation' if 'source-' in case else 'work:implementation'
        receipt = records[stage]
        assert receipt['state'] == 'FAILED' and not app.active_stages
        if 'source-' in case:
            assert not (runtime / 'workspaces/task-1/jobs' / receipt['job_id'] / 'selected-agent/request.json').exists()
        elif case == 'scope':
            assert 'outside approved unit' in receipt['detail']
        else:
            assert 'only the trusted Executor may commit' in receipt['detail']
        return {'case': case, 'original_owners': True, 'failed_before_successor': True, 'detail': receipt['detail']}
    compound_review_cases = {'fixed-review-ordinary-missing', 'fixed-review-baseline-false', 'fixed-review-scope-fail'}
    assert case.startswith('review-source-') or case in {
        'materials', 'materials-issue-source', 'materials-specialists',
        'fixed-good', 'fixed-bad', 'fixed-review-reject', 'fixed-review-corrupt'} | compound_review_cases
    work_stages = ['work:' + unit['id'] for unit in app.spec['request']['input']['work_units']]
    for stage in work_stages:
        receipt = records[stage]
        assert receipt['state'] == 'SUCCEEDED'
        folder = runtime / 'workspaces/task-1/jobs' / receipt['job_id'] / 'selected-agent'
        prepared = workflows.inspect_input(folder / 'input', material=True)
        materials = read(folder / 'materials.json')
        assert json.loads((folder / 'input/task.txt').read_text().splitlines()[-1]) == materials
        assert materials['root_task'] == app.spec['request']
        if 'issue-source' in case:
            assert materials['issue_source'] == app.admission['issue_source']
            assert json.loads((folder / 'input/task.txt').read_text().splitlines()[-1])['issue_source'] == app.admission['issue_source']
            assert materials['artifact_protocol'] == 'stage-artifacts-v1'
        assert materials['effective_write_paths'] == materials['context']['unit']['paths']
        leaf = next(item for item in prepared['composition']['instances'] if item['path'] == read(folder / 'formal-call.json')['member'])
        assert all(resource['text'] in prepared['prompt'] for resource in leaf['resources'])
        assert any(item['name'] == 'composition-native-command' for item in receipt['artifacts'])
        if selected and stage == 'work:integration-tests':
            inputs = materials['work_inputs']
            prefix = app.admission['composition']['execution']['instance'] + '/'
            assert set(inputs['results']) == {prefix + 'server', prefix + 'client'}
            assert inputs['dependencies'] == {'server': prefix + 'server', 'client': prefix + 'client'}
            for identity, source in inputs['results'].items():
                assert source['receipt'] == records['work:' + identity.rsplit('/', 1)[1]]
                assert source['artifacts'] == {item['name']: (runtime / 'artifacts' / item['path']).read_text()
                    for item in source['receipt']['artifacts'] if item['name'] in ('change-summary', 'test-results')}
        if stage.endswith('validation'):
            source = materials['work_inputs']['results'][app.admission['composition']['execution']['assignments']['implementation']]
            assert source['receipt'] == records['work:implementation']
            assert set(source['artifacts']) == {'change-summary', 'test-results'}
            assert 'composition-materials' not in source['artifacts']
    integration = await app.stage('integrate', dependencies={key: value for key, value in records.items() if key.startswith('work:')})
    candidate = integration['candidate_sha']
    try:
        verify = await app.stage('verify', candidate, dependencies={'integration': integration})
    except StopWork:
        assert case == 'fixed-bad', records.get('verify')
        failed = records['verify']
        assert failed['state'] == 'FAILED' and 'Required fixed verification did not pass' in failed['detail']
        item = next(item for item in failed['artifacts'] if item['name'] == 'check-results')
        checked = read(runtime / 'artifacts' / item['path'])
        assert checked['baseline_regression'] is True and all(item['exit_code'] == 0 for item in checked['commands'].values())
        assert checked['verification']['passed'] is False
        assert checked['verification']['checks']['configuration-integrity']['observations']['comparisons'][0]['observed'] is False
        assert not any(stage.startswith('review') for stage in records)
        return {'case': case, 'original_owners': True, 'fixed_rejected': True, 'ordinary_passed': True}
    if case.startswith('review-source-'):
        from review_dag_acceptance import exercise as review_producers

        return await review_producers(root, case.removeprefix('review-source-'), app, activities,
            installation, state, runtime, requests, {'verification': verify, 'plan': records['plan']}, candidate)
    if case.startswith('fixed-'):
        assert case in {'fixed-good', 'fixed-review-reject', 'fixed-review-corrupt'} | compound_review_cases
        item = next(item for item in verify['artifacts'] if item['name'] == 'check-results')
        checked = read(runtime / 'artifacts' / item['path'])
        oracle = checked['verification']['checks']['configuration-integrity']
        assert checked['baseline_regression'] is True and checked['verification']['passed'] is True
        assert 'expected' not in oracle['input']['cases'][0]
        assert oracle['input']['repository']['blobs'][next(iter(oracle['input']['repository']['blobs']))]['text'].endswith('\r\n')
        assert oracle['process']['request']['command'][1:3] == ['-I', '-S']
        assert oracle['observations']['comparisons'][1]['matches'] is True
        artifact_path = runtime / 'artifacts' / item['path']
        assert artifact_path.read_bytes() == json.dumps(checked, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        assert len(artifact_path.read_bytes()) < len(json.dumps(checked, ensure_ascii=False, indent=2).encode('utf-8'))
        # Corruption is injected into the actual original artifact and receipt,
        # so FileAdapter hash agreement alone cannot satisfy the new consumer.
        receipt_path = runtime / 'receipts/task-1' / (verify['job_id'] + '.json')
        artifact_raw, receipt_raw = artifact_path.read_bytes(), receipt_path.read_bytes()
        corruptions = [lambda value: value['verification']['checks'].clear(),
                       lambda value: value['verification']['subject'].update(candidate_sha='0' * 40),
                       lambda value: value['verification']['subject'].update(job_id='other-original-job'),
                       lambda value: value['verification']['subject'].update(admission_sha256='0' * 64),
                       lambda value: value['verification']['checks']['configuration-integrity']['input']['cases'][0].update(input={'substitute': True}),
                       lambda value: value['commands'].update(overflow={'log': 'x' * 1_000_001}),
                       lambda value: [value.pop(key) for key in ('scope', 'commands', 'baseline_commands', 'baseline_regression')],
                       lambda value: value.update(baseline_regression=False),
                       lambda value: value['scope'].update(status='FAIL'),
                       lambda value: value['commands'].clear()]
        for corrupt in corruptions:
            changed = deepcopy(checked)
            corrupt(changed)
            raw = json.dumps(changed, ensure_ascii=False, indent=2).encode('utf-8')
            altered = deepcopy(verify)
            next(row for row in altered['artifacts'] if row['name'] == 'check-results')['sha256'] = hashlib.sha256(raw).hexdigest()
            artifact_path.write_bytes(raw)
            receipt_path.write_text(json.dumps(altered))
            try:
                await activities.poll(jobs['verify'])
            except Exception as error:
                from temporalio.exceptions import ApplicationError

                assert isinstance(error, ApplicationError) and error.type == 'ContractViolation', error
            else:
                raise AssertionError('Actual verify poll accepted substituted fixed evidence')
            finally:
                artifact_path.write_bytes(artifact_raw)
                receipt_path.write_bytes(receipt_raw)
        assert await activities.poll(jobs['verify']) == verify
        # Controlled saved-baseline data, not a new inventory policy: the
        # compound reader must allow a failing baseline and passing candidate,
        # and each argv retains its own original checkout path.
        baseline_path = runtime / 'tasks/task-1/baseline-checks.json'
        baseline_raw = baseline_path.read_bytes()
        altered = deepcopy(verify)
        repaired = deepcopy(checked)
        next(iter(repaired['baseline_commands'].values()))['exit_code'] = 19
        baseline_path.write_text(json.dumps(repaired['baseline_commands']))
        raw = json.dumps(repaired, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        next(row for row in altered['artifacts'] if row['name'] == 'check-results')['sha256'] = hashlib.sha256(raw).hexdigest()
        artifact_path.write_bytes(raw)
        receipt_path.write_text(json.dumps(altered))
        try:
            assert (await activities.poll(jobs['verify']))['state'] == 'SUCCEEDED'
        finally:
            baseline_path.write_bytes(baseline_raw)
            artifact_path.write_bytes(artifact_raw)
            receipt_path.write_bytes(receipt_raw)
        if case == 'fixed-review-corrupt' or case in compound_review_cases:
            changed = deepcopy(checked)
            if case == 'fixed-review-corrupt':
                changed['verification']['checks'].clear()
            elif case == 'fixed-review-ordinary-missing':
                for key in ('scope', 'commands', 'baseline_commands', 'baseline_regression'):
                    changed.pop(key)
            elif case == 'fixed-review-baseline-false':
                changed['baseline_regression'] = False
            else:
                changed['scope']['status'] = 'FAIL'
            raw = json.dumps(changed, ensure_ascii=False, indent=2).encode('utf-8')
            verify = deepcopy(verify)
            next(row for row in verify['artifacts'] if row['name'] == 'check-results')['sha256'] = hashlib.sha256(raw).hexdigest()
            artifact_path.write_bytes(raw)
            receipt_path.write_text(json.dumps(verify))
    try:
        review = await app.stage('review', candidate, dependencies={'verification': verify, 'plan': records['plan']})
    except StopWork:
        assert case in {'fixed-review-reject', 'fixed-review-corrupt'} | compound_review_cases and checked['verification']['passed'] is True
        failed = (next(receipt for stage, receipt in records.items() if stage.startswith('review:') and receipt['state'] == 'FAILED')
                  if case != 'fixed-review-reject' else records['review:root/development/review/correctness/review'])
        assert failed['state'] == 'FAILED' and failed['actor']['role'] == 'reviewer'
        if case == 'fixed-review-corrupt' or case in compound_review_cases:
            expected = {'fixed-review-corrupt': 'Fixed results differ',
                        'fixed-review-ordinary-missing': 'Complete check-results',
                        'fixed-review-baseline-false': 'Baseline regression flag',
                        'fixed-review-scope-fail': 'Scope result differs'}[case]
            assert expected in failed['detail']
            assert not (runtime / 'workspaces/task-1/jobs' / failed['job_id'] / 'selected-agent/request.json').exists()
            artifact_path.write_bytes(artifact_raw)
            receipt_path.write_bytes(receipt_raw)
        return {'case': case, 'original_owners': True, 'review_rejected': True, 'fixed_accepted': True}
    assert review['decision'] == 'approve' and len(review['members']) == 3
    for path in review['members']:
        receipt = records['review:' + path]
        folder = runtime / 'workspaces/task-1/jobs' / receipt['job_id'] / 'selected-agent'
        materials = read(folder / 'materials.json')
        assert materials['root_task'] == app.spec['request']
        if 'issue-source' in case:
            assert materials['issue_source'] == app.admission['issue_source']
            prepared = workflows.inspect_input(folder / 'input', material=True)
            assert json.loads((folder / 'input/task.txt').read_text().splitlines()[-1])['issue_source'] == app.admission['issue_source']
            assert materials['artifact_protocol'] == 'stage-artifacts-v1'
        producer = 'integration-tests' if selected else 'validation'
        original = app.admission['composition']['execution']['assignments'][producer]
        assert materials['review_inputs']['results'][original]['receipt'] == records['work:' + producer]
        assert set(materials['dependency_artifacts']) == {'verification', 'plan'}
        assert materials['candidate_sha'] == candidate
        if case == 'fixed-good':
            assert json.loads(materials['dependency_artifacts']['verification']['check-results']) == checked
            assert materials['verification'] == app.admission['verification']
    before = len(agent_runs.runs(state, 'demo'))
    for stage in work_stages:
        receipt = records[stage]
        path = requests / 'task-1' / (receipt['job_id'] + '.json')
        assert await asyncio.to_thread(process, path, state.root) == receipt
    assert len(agent_runs.runs(state, 'demo')) == before == len(work_stages) + 3 + len(app.admission['composition'].get('preparation', {}).get('members', {}))
    assert len({receipt['actor']['session_id'] for receipt in records.values()}) == len(records)
    if selected:
        intervals = {}
        for unit in app.spec['request']['input']['work_units']:
            receipt = records['work:' + unit['id']]
            output = read(runtime / 'workspaces/task-1/jobs' / receipt['job_id'] / 'output/selected-agent/result.json')
            intervals[unit['id']] = json.loads(output['summary'])
        assert max(intervals[name]['model_started_ns'] for name in ('server', 'client')) < min(
            intervals[name]['model_finished_ns'] for name in ('server', 'client'))
        assert intervals['contract']['model_finished_ns'] <= min(intervals[name]['model_started_ns'] for name in ('server', 'client'))
        assert max(intervals[name]['model_finished_ns'] for name in ('server', 'client')) <= intervals['integration-tests']['model_started_ns']
    return {'case': case, 'original_owners': True, 'candidate': candidate, 'work_calls': len(work_stages), 'review_calls': 3,
            'complete_sources': True, 'original_call_recovery': True}
