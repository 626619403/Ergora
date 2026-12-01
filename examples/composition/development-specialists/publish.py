"""Publish one cross-end development task revision through the existing libraries."""

import argparse
import base64
import json
from copy import deepcopy
from pathlib import Path

import ergora.definitions.workflows as workflows
from ergora.storage.state import State


def _single_owner_work(state: State, base: dict, agent: dict, version: str) -> dict:
    definition = deepcopy(workflows.get(state, base['id'], base['version'])['definition'])
    definition.update(id='ergora-cross-end-single-owner-work', version=version,
                      description='One implementation owner and an independent integration-test writer.')
    nodes = {node['id']: node for node in definition['nodes']}
    owner = nodes['contract']
    owner.update(id='owner', ref=agent)
    integration = nodes['integration-tests']
    integration.update(depends_on=['owner'], inputs={'task': {'node': 'owner', 'output': 'result'}})
    definition['nodes'] = [owner, integration, nodes['done']]
    instructions = (
        'One Work Unit owns the approved shared interface, shared fixture, both implementations and '
        'their component tests. The integration-test writer waits for that unit and validates '
        'interoperability and affected recovery obligations. Use the original candidate and checks.\n'
    )
    changes = {'schema_version': 1, 'operations': [{
        'op': 'write', 'path': 'instructions.md', 'executable_bits': 0,
        'content_base64': base64.b64encode(instructions.encode()).decode(),
    }]}
    preview = workflows.revise(state, base['id'], base['version'], base['digest'], definition,
                               resource_changes=changes, preview_resources=True)
    return workflows.revise(state, base['id'], base['version'], base['digest'], preview['definition'],
                            resource_changes=changes, accepted_candidate=preview['candidate'], publish=True)


def _single_owner_task(example: Path, manifest: dict) -> dict:
    task = json.loads((example / 'task.example.json').read_bytes())
    task['task_id'] += '-single-owner'
    units = task['input']['work_units']
    integration = next(unit for unit in units if unit['id'] == 'integration-tests')
    owner_paths = [path for unit in units if unit is not integration for path in unit['paths']]
    integration['depends_on'] = ['owner']
    task['input']['work_units'] = [{
        'id': 'owner', 'depends_on': [], 'paths': owner_paths,
        'instructions': 'Deliver the shared interface, fixture, both components and their component tests together.',
    }, integration]
    composition = task['composition']
    composition.update(manifest=manifest['path'], manifest_digest=manifest['digest'])
    execution = composition['execution']
    assignments = execution['assignments']
    owner_path = execution['instance'] + '/owner'
    execution['assignments'] = {
        'owner': owner_path,
        'integration-tests': assignments['integration-tests'],
    }
    overrides = composition['backend_overrides']
    composition['backend_overrides'] = {
        owner_path: {
            'binding': overrides[assignments['contract']]['binding'],
            'reason': 'Explicit trusted-container selection for the sole implementation owner.',
        },
        assignments['integration-tests']: overrides[assignments['integration-tests']],
    }
    return task


def publish(state: State, example: Path, *, version: str, single_owner: bool = False) -> dict:
    installation = workflows.install_preset(state, 'large-change')
    agents = {reference['id']: reference for reference in installation['agents']}
    bases = {'root': installation['root']}
    documents = {}
    # Follow the installed current graph, retaining its actual immutable references.
    for name, child in (('root', 'development'), ('delivery', 'preparation')):
        reference = bases[name]
        documents[name] = workflows.get(state, reference['id'], reference['version'])['definition']
        bases['delivery' if name == 'root' else 'preparation'] = next(
            node['ref'] for node in documents[name]['nodes'] if node['id'] == child)
    reference = bases['preparation']
    documents['preparation'] = workflows.get(state, reference['id'], reference['version'])['definition']
    for name in ('inventory', 'plan'):
        bases[name] = next(node['ref'] for node in documents['preparation']['nodes'] if node['id'] == name)
        reference = bases[name]
        documents[name] = workflows.get(state, reference['id'], reference['version'])['definition']

    selected = (
        ('contract', 'ergora-api-contract-author'),
        ('server', 'ergora-server-implementer'),
        ('client', 'ergora-client-implementer'),
        ('validation', 'ergora-compatibility-validator'),
    )
    receipts, references = {}, {}
    for name, role in (('inventory', 'inspector'), ('plan', 'planner')):
        definition = deepcopy(documents[name])
        definition.update(id='ergora-cross-end-' + name, version=version,
                          description='Selected cross-end ' + name + ' experts and canonical coordinator.')
        experts = []
        for identity, agent in selected:
            after_contract = name == 'plan' and identity in ('server', 'client')
            experts.append({
                'id': identity, 'ref': agents[agent], 'role': role,
                'depends_on': ['contract'] if after_contract else [],
                'inputs': {'task': {'node': 'contract', 'output': 'result'} if after_contract else {'input': 'task'}},
                'permissions': deepcopy(definition['permissions']),
            })
        members = [node['id'] for node in experts]
        coordinator = deepcopy(next(node for node in definition['nodes'] if node['id'] == 'coordinator'))
        coordinator.update(role=role, depends_on=['expert-results'],
                           inputs={'task': {'node': 'expert-results', 'output': 'result'}})
        definition['nodes'] = [
            *experts,
            {'id': 'expert-results', 'join': 'all', 'depends_on': members},
            coordinator,
            {'id': 'done', 'join': 'all', 'depends_on': [*members, 'coordinator']},
        ]
        definition['outputs'] = {'result': {'node': 'done', 'output': 'result'}}
        base = bases[name]
        result = workflows.revise(state, base['id'], base['version'], base['digest'], definition, publish=True)
        receipts[name] = result
        references[name] = {'kind': 'workflow', 'id': result['definition']['id'],
                            'version': result['definition']['version'], 'digest': result['digest']}

    delivery_refs = {'preparation': 'preparation'}
    layout = 'single-owner-' if single_owner else ''
    if single_owner:
        base = next(node['ref'] for node in documents['delivery']['nodes'] if node['id'] == 'work')
        work = _single_owner_work(state, base, agents['ergora-refactoring-engineer'], version)
        bases['work'] = base
        receipts['work'] = work
        references['work'] = {'kind': 'workflow', 'id': work['definition']['id'],
                              'version': work['definition']['version'], 'digest': work['digest']}
        delivery_refs['work'] = 'work'

    # Publish children first; every parent uses the preceding publication receipt.
    for name, replacements in (
        ('preparation', {'inventory': 'inventory', 'plan': 'plan'}),
        ('delivery', delivery_refs),
        ('root', {'development': 'delivery'}),
    ):
        definition = deepcopy(documents[name])
        suffix = name if name == 'preparation' else layout + ('template' if name == 'root' else name)
        definition.update(id='ergora-cross-end-' + suffix, version=version)
        for node in definition['nodes']:
            if node['id'] in replacements:
                node['ref'] = references[replacements[node['id']]]
        base = bases[name]
        result = workflows.revise(state, base['id'], base['version'], base['digest'], definition, publish=True)
        receipts[name] = result
        references[name] = {'kind': 'workflow', 'id': result['definition']['id'],
                            'version': result['definition']['version'], 'digest': result['digest']}

    root = references['root']
    grant = json.loads((example / 'grant.json').read_bytes())
    preview = workflows.preview(state.root, root['id'], root['version'], grant)
    manifest = workflows.freeze_manifest(state.root, root['id'], root['version'], grant, preview['preview_sha256'])
    result = {'installation': installation, 'bases': bases, 'publications': receipts,
              'references': references, 'root': root, 'preview_sha256': preview['preview_sha256'],
              'manifest': manifest, 'execution_authorized': False}
    if single_owner:
        result['task'] = _single_owner_task(example, manifest)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, required=True, help='Explicit definition-library home')
    parser.add_argument('--version', required=True, help='Unused task-revision version, for example 1.0.0')
    parser.add_argument('--single-owner', action='store_true', help='Publish the single-implementation-owner control')
    options = parser.parse_args()
    print(json.dumps(publish(State(options.home), Path(__file__).resolve().parent, version=options.version,
                             single_owner=options.single_owner),
                     ensure_ascii=False))
