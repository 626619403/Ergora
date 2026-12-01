"""Exercise the real executor inside the original workflow, after its five prior stages."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime

import ergora.agents.runs as agent_runs
import ergora.definitions.workflows as workflow_definitions
from ergora.development import envelopes as task_envelopes


async def exercise(root, mode, app, activities, installation, state, runtime, requests, dependencies, candidate):
    from agent_platform import executor as original
    from agent_platform.core import read, write
    from dev_platform.workflow import StopWork
    from temporalio import workflow

    from ergora.development.runtime.executor import process

    workflow.now = lambda: datetime.now(UTC)
    jobs, receipts = {}, {}
    changed = False
    prefix = app.admission['composition']['review_instance'] + '/'
    predecessor = prefix + 'structure'

    async def call(name, value, result_type=dict):
        nonlocal changed
        if name == 'dev_submit':
            path = value['stage'].removeprefix('review:')
            if path != predecessor and not changed:
                changed = True
                first = receipts[predecessor]
                if mode == 'artifact':
                    artifact = next(item for item in first['artifacts'] if item['name'] == 'review-report')
                    (runtime / 'artifacts' / artifact['path']).write_bytes(b'Changed source body')
                elif mode == 'receipt':
                    replaced = {**first, 'candidate_sha': 'f' * 40}
                    write(runtime / 'receipts/task-1' / (first['job_id'] + '.json'), replaced, replace=True)
                elif mode == 'request':
                    source = requests / 'task-1' / (first['job_id'] + '.json')
                    replaced = read(source)
                    replaced['context']['expected_candidate_sha'] = 'f' * 40
                    write(source, replaced, replace=True)
                elif mode == 'claim':
                    with original.ledger() as db, db:
                        db.execute('UPDATE jobs SET session=? WHERE id=?', ('different-session', first['job_id']))
                elif mode == 'binding':
                    value['review_ports']['ports']['bindings']['task'] = 'task'
            job = await activities.submit(value)
            jobs[path] = job
            # The scanner owns a single process-wide lock, then dispatches this
            # original handler to its thread pool. Do not start two scanners.
            receipt = await asyncio.to_thread(process, requests / 'task-1' / (job['job_id'] + '.json'), state.root)
            receipts[path] = receipt
            return job
        assert name == 'dev_poll'
        return await activities.poll(value)

    app.call = call
    try:
        aggregate = await app.stage('review', candidate, dependencies=dependencies)
    except StopWork:
        assert mode != 'full'
        rejected = [receipt for path, receipt in receipts.items() if path != predecessor and receipt['state'] == 'FAILED']
        assert rejected and 'review' not in app.results and not app.active_stages
        for receipt in rejected:
            protocol = runtime / 'workspaces/task-1/jobs' / receipt['job_id'] / 'selected-agent'
            assert not (protocol / 'request.json').exists()
            assert 'composition-review-decision' not in {item['name'] for item in receipt['artifacts']}
        return {'mode': mode, 'before_model': True, 'state': 'FAILED'}
    assert mode == 'full' and set(aggregate['members']) == set(receipts)
    assert aggregate['members'][predecessor]['decision'] == 'request-changes'
    assert receipts[predecessor]['state'] == 'FAILED' and app.cancel_reason is None
    first = receipts[predecessor]
    for path in (prefix + 'audit', prefix + 'test-value'):
        protocol = runtime / 'workspaces/task-1/jobs' / receipts[path]['job_id'] / 'selected-agent'
        materials = read(protocol / 'materials.json')
        source = materials['review_inputs']['results'][predecessor]
        assert source['receipt'] == first and source['receipt_sha256'] == task_envelopes.identity(first)
        assert set(source['artifacts']) == {'review-report', 'handoff', 'composition-review-decision'}
        assert source['artifacts'] == {item['name']: (runtime / 'artifacts' / item['path']).read_text()
                                       for item in first['artifacts'] if item['name'] in source['artifacts']}
        prepared = workflow_definitions.inspect_input(protocol / 'input', material=True)
        task = (protocol / 'input/task.txt').read_text()
        assert json.loads(task.splitlines()[-1]) == materials and prepared['prompt'].endswith(task)
        assert all(item['text'] in prepared['prompt'] for item in next(
            leaf for leaf in prepared['composition']['instances'] if leaf['path'] == path)['resources'])
    path = prefix + 'audit'
    job = jobs[path]
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for parent in (requests, runtime / 'receipts')
              for p in (parent / 'task-1').glob('*.json')}
    count = len(agent_runs.runs(state, 'demo'))
    receipt = await asyncio.to_thread(process, requests / 'task-1' / (job['job_id'] + '.json'), state.root)
    assert receipt == receipts[path] and len(agent_runs.runs(state, 'demo')) == count
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == digest for p, digest in before.items())
    assert (runtime / 'tasks/task-1/task.spec.json').read_bytes()
    return {'mode': mode, 'complete_artifacts': True, 'ancestor_materials': True, 'recovery_preserved': True}
