"""Versioned readers bind SDK histories and file evidence to the full admission."""

import asyncio
import hashlib
import json
import sys
from copy import deepcopy

import pytest

pytest.importorskip('temporalio')
pytestmark = [
    pytest.mark.skipif(sys.platform != 'linux', reason='Formal task evidence uses Linux/WSL2'),
    pytest.mark.parametrize('original_input', ['task-one'], indirect=True),
]

from fixtures.task_runtime_support import plan_snapshot as snapshot  # noqa: E402

import ergora.development.runtime.approval as reference_task_approval  # noqa: E402
import ergora.development.runtime.evidence as reference_task_evidence  # noqa: E402
import ergora.development.runtime.reconciliation as reference_task_reconciliation  # noqa: E402
from ergora.development import envelopes as task_envelopes  # noqa: E402
from ergora.development.inputs import execution_input  # noqa: E402


def bind(data, document):
    data.input = execution_input(document)
    spec = data.input.spec
    # The SDK query and history doubles share the original job and task identity.
    data.spec.clear()
    data.spec.update(spec)
    data.submission.input = data.input
    start = spec['request']['repository']['starting_sha']
    data.context.update(admission=document, spec=spec, request_sha256=spec['request_sha256'],
                        profile_sha256=spec['profile_sha256'], expected_candidate_sha=start)
    data.status.update(request_sha256=spec['request_sha256'], admission_sha256=document['sha256'])
    data.receipt['candidate_sha'] = start
    data.envelope_path.unlink()
    adapter = data.creation.file_adapter(data.input)
    data.envelope_path = adapter.path('requests', f"task-one/{data.context['job_id']}.json")
    digest = data.creation.sha(data.context)
    data.receipt['job_sha256'] = digest

    names = spec['profile']['artifacts_by_stage']['plan']
    data.receipt['artifacts'] = [item for item in data.receipt['artifacts'] if item['name'] in names]
    ready = {item['name'] for item in data.receipt['artifacts']}
    sources = {'kind': 'formal-preparation-sources', 'stage': 'plan', 'admission_sha256': document['sha256'],
               'member': document['composition']['preparation']['plan']['coordinator'],
               'request_sha256': spec['request_sha256'], 'profile_sha256': spec['profile_sha256'],
               'members': {}, 'inventory': {'outputs': {}}}
    for name in [*names, 'preparation-sources']:
        if name in ready:
            continue
        relative = 'task-one/' + name + '.json'
        body = (json.dumps(sources) if name == 'preparation-sources' else 'Original ' + name).encode()
        path = adapter.path('artifacts', relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        data.receipt['artifacts'].append({'name': name, 'path': relative, 'sha256': hashlib.sha256(body).hexdigest()})
    data.write(data.envelope_path, {'schema_version': 1, 'job_id': data.context['job_id'],
                                  'job_sha256': digest, 'context': data.context})
    data.save_receipt()
    return data


def bind_reader(request, reader, document):
    fixture = 'closed_evidence' if reader == 'closed' else 'original_job'
    data = bind(request.getfixturevalue(fixture), document)
    if reader == 'closed':
        data.closed_submission.input = data.input
        data.outcome.update(request_sha256=data.spec['request_sha256'], admission_sha256=document['sha256'])
    return data


def inspect(data, reader):
    if reader == 'plan':
        return asyncio.run(reference_task_approval._plan(data.payload))
    if reader == 'job':
        return asyncio.run(reference_task_evidence._job(data.payload))
    return asyncio.run(reference_task_reconciliation._Inspection(data.payload).run())


@pytest.mark.parametrize('reader', ['plan', 'job', 'closed'])
def test_versioned_reader_uses_original_activity_and_its_own_request_root(request, reader, original_input):
    data = bind_reader(request, reader, original_input)
    before = snapshot(data.creation.root)
    result = inspect(data, reader)
    assert result['run_id'] == 'original-run'
    if reader == 'plan':
        assert result['history_plan_event_id'] == 5
        assert {item['name'] for item in result['materials']} == {
            *data.spec['profile']['artifacts_by_stage']['plan'], 'preparation-sources'}
    elif reader == 'job':
        assert result['receipt_status'] == 'published' and result['receipt'] == data.receipt
    else:
        assert len(result['jobs']) == 1 and result['jobs'][0]['request_state'] == 'matches'
        assert result['unexpected_jobs'] == result['unresolved_jobs'] == []
    assert snapshot(data.creation.root) == before


@pytest.mark.parametrize('reader', ['plan', 'job', 'closed'])
@pytest.mark.parametrize('difference', ['missing', 'same-legacy-other-admission'])
def test_matching_legacy_projection_cannot_replace_original_admission(request, reader, difference, original_input):
    data = bind_reader(request, reader, original_input)
    if difference == 'missing':
        del data.context['admission']
    else:
        other = deepcopy(data.context['admission']['composition'])
        member = next(iter(other['members'].values()))
        member['backend_reason'] = 'Another separately admitted review call'
        data.context['admission'] = task_envelopes.wrap(data.spec, other, budget=data.input.document['budget'])
    before = snapshot(data.creation.root)
    with pytest.raises(ValueError, match='recorded task spec'):
        inspect(data, reader)
    assert snapshot(data.creation.root) == before
