"""Versioned original Temporal inputs retain one compatible six-stage projection."""

import asyncio
import base64
import hashlib
import json
import sys
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip('temporalio')

from ergora.development import envelopes as task_envelopes
from ergora.development.runtime.status import VerifiedSpecClient

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Budgeted native preparation requires Linux/WSL2')


@pytest.mark.parametrize('composed', [False, True])
def test_each_input_kind_starts_its_registered_entrypoint_with_the_complete_original_payload(original_input, composed):
    from temporalio.workflow import _Definition

    from ergora.development.inputs import execution_input

    document = original_input if composed else original_input['legacy_spec']
    selected = execution_input(document)
    native = SimpleNamespace(start_workflow=AsyncMock(return_value='native-handle'))
    client = VerifiedSpecClient(native, document)
    assert asyncio.run(client.start_workflow(None, original_input['legacy_spec'], id='original-id', task_queue='original-queue')) == 'native-handle'
    assert native.start_workflow.call_args.args == (selected.entrypoint, document)
    options = native.start_workflow.call_args.kwargs
    assert options['id'] == 'original-id'
    assert options['task_queue'] == 'original-queue' + ('.composition' if composed else '')
    if composed:
        assert 0 < options['rpc_timeout'].total_seconds() <= 20
    else:
        assert 'rpc_timeout' not in options
    contract = _Definition.must_from_run_fn(selected.entrypoint)
    assert contract.name == ('ErgoraCompositionWorkflow' if composed else 'DevelopmentWorkflow')
    assert set(contract.signals) == {'approve_plan', 'request_cancel'} and set(contract.queries) == {'status'}


@pytest.mark.parametrize('difference', ['legacy-only', 'other-admission', 'second-payload'])
def test_original_history_cannot_be_adopted_using_only_a_matching_legacy_projection(original_input, difference):
    from temporalio.converter import DataConverter

    other = deepcopy(original_input)
    next(iter(other['composition']['members'].values()))['backend_reason'] = 'A different admission decision'
    other['sha256'] = task_envelopes.identity({k: v for k, v in other.items() if k != 'sha256'})
    original = [original_input['legacy_spec']] if difference == 'legacy-only' else [other] if difference == 'other-admission' else [original_input] * 2
    converter = DataConverter()
    payloads = asyncio.run(converter.encode(original))
    client = VerifiedSpecClient(SimpleNamespace(data_converter=converter), original_input)
    with pytest.raises(ValueError, match='original task spec'):
        asyncio.run(client.decode_spec(payloads, [dict]))


def test_original_envelope_is_verified_before_the_native_transport_sees_its_projection(original_input):
    from temporalio.converter import DataConverter

    converter = DataConverter()
    payloads = asyncio.run(converter.encode([original_input]))
    client = VerifiedSpecClient(SimpleNamespace(data_converter=converter), original_input)
    assert asyncio.run(client.decode_spec(payloads, [dict])) == [original_input['legacy_spec']]
    changed = deepcopy(original_input['legacy_spec'])
    changed['request_sha256'] = '0' * 64
    with pytest.raises(ValueError, match='six-stage projection'):
        asyncio.run(client.start_workflow(None, changed))


def test_each_formal_stage_context_carries_the_same_complete_admission_and_candidate(original_input):
    from ergora.development.runtime.workflows import PreparationDAGWorkflow

    run = PreparationDAGWorkflow()
    assert run.status()['admission_sha256'] is None
    run.spec, run.admission = original_input['legacy_spec'], original_input
    candidate = run.spec['request']['repository']['starting_sha']
    for stage in ('integrate', 'verify', 'review'):
        context = run.context(stage, candidate)
        assert context['spec'] == run.spec and context['admission'] == original_input
        assert context['expected_candidate_sha'] == candidate
    first = task_envelopes.initial_preparation_contexts(original_input, candidate)
    assert first
    for context in first:
        assert run.context(context['stage'], candidate) == context


def test_complete_admission_counts_toward_the_existing_stage_payload_limit(original_input):
    from dev_platform.workflow import StopWork

    from ergora.development.runtime.workflows import PreparationDAGWorkflow

    composed = PreparationDAGWorkflow()
    composed.spec = original_input['legacy_spec']
    # Native material fits its own limit. The complete admission and stage frame
    # must also fit together before scheduling an Activity.
    composed.admission = {**original_input, 'test-padding': 'x' * task_envelopes.WIRE_LIMIT}
    with pytest.raises(StopWork, match='Complete composition stage context'):
        composed.context('review')


def test_composition_entrypoint_rejects_legacy_input_before_any_activity(original_input):
    from temporalio.exceptions import ApplicationError

    from ergora.development.runtime.workflows import PreparationDAGWorkflow

    run = PreparationDAGWorkflow()
    run.call = AsyncMock(side_effect=AssertionError('No activity before current admission'))
    with pytest.raises(ApplicationError, match='requires a formal composition admission'):
        asyncio.run(run.run(original_input['legacy_spec']))
    run.call.assert_not_called()
    for bad_version in (12, True, 1.0):
        tampered = {**original_input, 'schema_version': bad_version}
        assert task_envelopes.wire_limit(tampered) == 1_048_576
        with pytest.raises(ValueError, match='Unsupported formal task admission envelope'):
            task_envelopes.unwrap(tampered)


@pytest.mark.parametrize('malformation', ['numeric-path', 'duplicate-path', 'deep-graph', 'null-document'])
def test_malformed_original_envelope_is_a_permanent_contract_failure_before_activities(original_input, malformation):
    from temporalio.exceptions import ApplicationError

    from ergora.development.runtime.workflows import PreparationDAGWorkflow

    document = deepcopy(original_input)
    if malformation == 'null-document':
        document = None
    else:
        snapshot = document['composition']['manifest']
        if malformation == 'deep-graph':
            raw = b'[' * 10_000 + b'0' + b']' * 10_000
        else:
            graph = json.loads(base64.b64decode(snapshot['files']['composition.json']['content_base64']))
            agent = next(item for item in graph['instances'] if item['kind'] == 'agent')
            if malformation == 'numeric-path':
                agent['path'] = 7
            else:
                graph['instances'].append(deepcopy(agent))
            raw = json.dumps(graph).encode()
        snapshot['files']['composition.json']['content_base64'] = base64.b64encode(raw).decode()
        inventory = {name: {'sha256': hashlib.sha256(base64.b64decode(item['content_base64'])).hexdigest(),
                            'executable_bits': item['executable_bits']} for name, item in snapshot['files'].items()}
        snapshot['digest'] = hashlib.sha256(json.dumps(dict(sorted(inventory.items())), sort_keys=True).encode()).hexdigest()
        document['sha256'] = task_envelopes.identity({k: v for k, v in document.items() if k != 'sha256'})
    run = PreparationDAGWorkflow()
    run.call = AsyncMock(side_effect=AssertionError('Malformed input must not run activities'))
    with pytest.raises(ApplicationError) as rejected:
        asyncio.run(run.run(document))
    assert rejected.value.type == 'ContractViolation' and rejected.value.non_retryable is True
    run.call.assert_not_called()
