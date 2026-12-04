"""Shipped recipes use the existing immutable definitions and formal contracts."""

import base64
import json
import re
import runpy
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.presets_support import _publish_selected_moe, _selected_engineering_review

import ergora.agents.runs as agent_runs
import ergora.configuration.registrations as registrations
import ergora.definitions.agents as agent_definitions
import ergora.definitions.workflows as workflows
import ergora.development.application as tasks
import ergora.native.resources as native_resources
from ergora.development import budget as reference_budget
from ergora.development import envelopes as task_envelopes
from ergora.development.dags import ReviewDAG, WorkDelivery
from ergora.development.inputs import execution_input
from ergora.storage.assets import canonical_sha256
from ergora.storage.state import State

_PRESETS_ROOT = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
_SPECIALIST_PRESET = 'training-optimization-specialists'
_FROZEN_SPECIALIST_BUNDLES = {
    ('agent', 'ergora-experiment-designer'): (
        '2.1.3', '67df550e025fae1edd3363bd0c7d2505f8e9f89b8637b7efc6e2dd341cd9b78a',
    ),
    ('agent', 'ergora-measurement-reviewer'): (
        '2.0.4', '8f7c241fb1d2b4786f88fa40c3d3c19400d9a015d3e711b711614eb028dd5b25',
    ),
    ('workflow', 'ergora-specialist-design'): (
        '1.0.0', 'bb6b96f10bc9d80284f5b5fcb3f91200815e4ce1b26d77b76529ef113d61bfb0',
    ),
    ('workflow', 'ergora-specialist-measurement-review'): (
        '1.0.1', '8da076868af510999ccb6d0509731fd34821cc59339068e3d18c6a4e429caf71',
    ),
    ('workflow', 'ergora-training-specialist-proposal'): (
        '1.0.1', 'a8fb6cdf0ea7bd9e590eecc25ec727a3dae7a2c95f7623693e14744463494749',
    ),
}


def _shipped_manifests(kind: str) -> list[Path]:
    root = _PRESETS_ROOT / f'{kind}s'
    flat = sorted(root.glob(f'*/{kind}.json'))
    versioned = sorted(root.glob(f'*/*/{kind}.json'))
    assert {path.parent for path in flat}.isdisjoint(path.parent.parent for path in versioned)
    return flat + versioned


def test_optimization_proposal_authoring_matches_checked_in_bundles():
    project = Path(__file__).resolve().parents[1]
    generator = project / 'scripts/generate-optimization-proposals.py'
    result = subprocess.run([sys.executable, str(generator)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def optimization_proposal_authoring_copy(tmp_path):
    project = Path(__file__).resolve().parents[1]
    script = Path('scripts/generate-optimization-proposals.py')
    generator = tmp_path / script
    generator.parent.mkdir()
    shutil.copyfile(project / script, generator)
    schema = Path('src/ergora/data/schemas/workflow-definition.json')
    (tmp_path / schema.parent).mkdir(parents=True)
    shutil.copyfile(project / schema, tmp_path / schema)
    presets = 'src/ergora/data/presets'
    source = project / presets
    draft = tmp_path / presets
    (draft / 'workflows').mkdir(parents=True)
    shutil.copyfile(source / 'presets.json', draft / 'presets.json')
    for bundle in (source / 'workflows').glob('ergora-opt-*-proposal'):
        shutil.copytree(bundle, draft / 'workflows' / bundle.name)
    return generator, draft / 'workflows'


def test_optimization_proposal_authoring_refuses_changed_bytes_at_the_same_version(optimization_proposal_authoring_copy):
    generator, drafts = optimization_proposal_authoring_copy
    document = drafts / 'ergora-opt-low-precision-proposal/workflow.json'
    altered = document.read_bytes() + b'\n'
    document.write_bytes(altered)

    command = [sys.executable, str(generator)]
    check = subprocess.run(command, capture_output=True, text=True)
    assert check.returncode == 1
    assert 'Generated proposal differs: ergora-opt-low-precision-proposal' in check.stderr
    write = subprocess.run([*command, '--write'], capture_output=True, text=True)
    assert write.returncode == 1
    assert 'Use a higher version' in write.stderr
    assert document.read_bytes() == altered


@pytest.mark.parametrize('version', ['1.2.03', '1.2.' + '3' * 61], ids=['leading-zero', 'too-long'])
def test_optimization_proposal_authoring_rejects_invalid_versions(optimization_proposal_authoring_copy, version):
    generator, drafts = optimization_proposal_authoring_copy
    original = {path: path.read_bytes() for path in drafts.glob('*/workflow.json')}
    authored = generator.read_text(encoding='utf-8')
    for direction, preview_version in [('activation-recompute', '999.0.0'), ('cluster-resiliency', version)]:
        document = drafts / f'ergora-opt-{direction}-proposal/workflow.json'
        current_version = json.loads(original[document])['version']
        pattern = re.compile(rf'("{re.escape(direction)}":\s*Proposal\(\s*)"{re.escape(current_version)}"')
        authored, count = pattern.subn(rf'\1"{preview_version}"', authored)
        assert count == 1
    generator.write_text(authored, encoding='utf-8')

    command = [sys.executable, str(generator)]
    for args in (command, [*command, '--write']):
        result = subprocess.run(args, capture_output=True, text=True)
        assert result.returncode == 1
        assert f'ergora-opt-cluster-resiliency-proposal: invalid Workflow version {version!r}' in result.stderr
        assert {path: path.read_bytes() for path in original} == original




def test_engineering_specialists_use_real_roles_resources_and_review_slots(tmp_path):
    state = State(tmp_path / 'state')
    installed, published = _selected_engineering_review(state)
    assert _selected_engineering_review(state)[1] == published
    base = installed['root']
    original = workflows.get(state, base['id'], base['version'], material=True)
    root = published['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    assert len(ReviewDAG(workflows.preview(state.root, base['id'], base['version'], grant), 'root').members) == 3
    selected = workflows.preview(state.root, root['id'], root['version'], grant)
    assert set(ReviewDAG(selected, 'root').members) == {
        'root/structure/review', 'root/correctness/review', 'root/test-value/review',
        'root/performance', 'root/resource-lifecycle'}
    # Prepare the remaining optional methods through the same standard revision,
    # without installing a second copy of any root resource.
    expanded = deepcopy(root)
    expanded.update(id='all-selected-methods', version='1.0.0')
    available = {item['id']: item for item in installed['agents']}
    for name in ('dependency', 'security', 'measurement'):
        expanded['nodes'].insert(-1, {'id': name, 'ref': available['ergora-' + name + '-reviewer'],
            'role': 'reviewer', 'review_requirement': 'required', 'depends_on': [],
            'permissions': root['permissions'], 'inputs': {'task': {'input': 'task'}}})
        expanded['nodes'][-1]['depends_on'].append(name)
    workflows.revise(state, root['id'], root['version'], published['digest'], expanded, publish=True)
    manifest = workflows.prepare_manifest(state.root, expanded['id'], expanded['version'], grant, tmp_path / 'manifest')
    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    dag = ReviewDAG(graph, 'root')
    expected_specialties = {
        'root/structure/review': ('ergora-structure-reviewer', ('ergora-structure-reviewer-skill',)),
        'root/correctness/review': ('ergora-correctness-reviewer', ('ergora-correctness-reviewer-skill',)),
        'root/test-value/review': ('ergora-test-value-reviewer', ('ergora-test-value-reviewer-skill',)),
        'root/performance': ('ergora-performance-analyst', ('ergora-performance-analyst-skill',
            'ergora-performance-diagnosis-skill', 'ergora-opt-profiling-proposal-context')),
        'root/resource-lifecycle': ('ergora-resource-lifecycle-reviewer', ('ergora-resource-lifecycle-reviewer-skill',)),
        'root/dependency': ('ergora-dependency-reviewer', ('ergora-dependency-reviewer-skill',)),
        'root/security': ('ergora-security-reviewer', ('ergora-security-reviewer-skill',)),
        'root/measurement': ('ergora-measurement-reviewer', ('ergora-measurement-reviewer-skill',)),
    }
    methods = {}
    for path, (identity, required_resources) in expected_specialties.items():
        reference = available[identity]
        original_agent = agent_definitions.get(state, reference['id'], reference['version'], material=True)
        resources = {resource['id']: resource for resource in original_agent['resources']}
        methods[path] = [resources[resource_id] for resource_id in required_resources]
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    assert dag.members.keys() == expected_specialties.keys()
    for path, leaf in dag.members.items():
        expected_agent = available[expected_specialties[path][0]]
        assert leaf['ref'] == expected_agent
        assert leaf['role'] == 'reviewer' and leaf['review_requirement'] == 'required'
        assert leaf['permissions'] == root['permissions']
        if path == 'root/measurement':
            expected_gemini = {'tool': 'antigravity-cli', 'model': 'gemini-4-neon-xhigh', 'effort': 'xhigh'}
            assert leaf['backend_request'] == leaf['invocation_minimum'] == expected_gemini
        else:
            floor = 'max' if path == 'root/performance' else 'high'
            assert leaf['backend_request']['model'] == leaf['invocation_minimum']['model'] == 'gpt-6.2-sol'
            assert leaf['backend_request']['reasoning_effort'] == leaf['invocation_minimum']['reasoning_effort'] == floor
        prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), path,
            b'Complete exact original requirements, source, callers and original check artifacts.',
            tmp_path / path.replace('/', '-'), 1_000_000)
        actual = workflows.inspect_input(Path(prepared['path']), material=True)
        for method in methods[path]:
            inherited = next(resource for resource in leaf['resources'] if resource['id'] == method['id'])
            assert inherited['kind'] == method['kind']
            assert inherited.get('digest', inherited.get('sha256')) == method.get('digest', method.get('sha256'))
            assert inherited['text'] == method['text'] and method['text'] in actual['prompt']
            assert {source['instance'] for source in inherited['sources']} == {path}
            assert all(source['definition'] == expected_agent for source in inherited['sources'])
        for resource in original['resources']:
            inherited = next(item for item in leaf['resources'] if item['id'] == resource['id'])
            assert inherited['text'] == resource['text'] and resource['text'] in actual['prompt']
            assert {source['instance'] for source in inherited['sources']} == {'root'}
        assert all(resource['text'] in actual['prompt'] for resource in leaf['resources'])


def test_selected_review_members_are_fixed_slots_in_existing_development_projection(tmp_path):
    state = State(tmp_path / 'state')
    _, selected = _selected_engineering_review(state)
    installed = workflows.install_preset(state, 'repository-governance')
    base = next(item for item in installed['workflows'] if item['id'] == 'ergora-governance-delivery')
    root = workflows.get(state, base['id'], base['version'])['definition']
    root.update(id='selected-engineering-delivery', version='1.0.0')
    next(node for node in root['nodes'] if node['id'] == 'review')['ref'] = {
        'kind': 'workflow', 'id': selected['definition']['id'],
        'version': selected['definition']['version'], 'digest': selected['digest']}
    workflows.revise(state, base['id'], base['version'], base['digest'], root, publish=True)
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    graph = workflows.preview(state.root, root['id'], root['version'], grant)
    units = native_resources.template_details('repository-governance')['input']['work_units']
    execution = {'protocol': 'work-units', 'instance': 'root/work', 'mode': 'workspace-task-mcp',
                 'assignments': {unit['id']: 'root/work/' + unit['id'] for unit in units}}
    preparation = {'protocol': 'preparation-dag', 'mode': 'task-mcp', 'repository_paths': ['.'],
        **{stage: {'instance': 'root/preparation/' + stage, 'coordinator': 'root/preparation/' + stage + '/coordinator'}
           for stage in ('inventory', 'plan')}}
    delivery = WorkDelivery(graph, execution, 'root/review', units, preparation=preparation)
    preparation['members'] = {path: leaf for group in delivery.preparation.values() for path, leaf in group['dag'].members.items()}
    slots = reference_budget.call_slots({'preparation': preparation, 'execution': execution, 'members': delivery.review.members})
    review_slots = {key: value for key, value in slots.items() if key.startswith('review:')}
    assert review_slots == {'review:' + path: path for path in delivery.review.members}
    assert len(review_slots) == 5
    assert len(slots) == len(preparation['members']) + len(delivery.work.members) + len(delivery.review.members)


@pytest.mark.parametrize('direction', ['memory-tuning', 'activation-recompute', 'cpu-offloading',
    'cuda-graphs', 'sequence-packing', 'parallelism', 'megatron-fsdp', 'hierarchical-cp',
    'tp-dp-overlap', 'moe-dispatcher', 'moe-overlap', 'profiling', 'memory-snapshot', 'recipe-model', 'model-verification', 'cluster-resiliency', 'low-precision', 'kernel', 'performance-diagnosis'])
def test_direction_roots_select_scoped_experts_and_freeze_their_complete_method(tmp_path, direction):
    state = State(tmp_path / 'state')
    installed = workflows.install_preset(state, 'optimization-' + direction)
    specialists = {item['id']: item for item in installed['agents']}
    assert installed == workflows.install_preset(state, 'optimization-' + direction)
    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    expert = {'profiling': 'ergora-performance-analyst', 'performance-diagnosis': 'ergora-performance-analyst',
              'kernel': 'ergora-kernel-designer'}.get(direction, 'ergora-opt-' + direction + '-expert')
    expected = {'root/design': 'ergora-experiment-designer', 'root/specialist': expert,
                'root/measurement/review': 'ergora-measurement-reviewer'}
    if direction == 'low-precision':
        expected['root/kernel'] = 'ergora-kernel-designer'
    leaves = {item['path']: item for item in graph['instances'] if item['kind'] == 'agent'}
    assert set(leaves) == set(expected)
    reference = specialists[expert]
    method = agent_definitions.get(state, reference['id'], reference['version'], material=True)['resources']
    method = [resource for resource in method if resource['kind'] in ('context', 'skill')]
    assert method
    nodes = {item['id']: item for item in root['nodes']}
    assert nodes['analysis-results']['depends_on'] == ['specialist', 'design']
    if direction == 'low-precision':
        assert nodes['kernel']['depends_on'] == ['analysis-results']
        assert nodes['kernel']['inputs'] == {
            'task': {
                'fields': {
                    'task': {'input': 'task'},
                    'analysis': {'node': 'analysis-results', 'output': 'result'},
                }
            }
        }
        assert nodes['measurement']['depends_on'] == ['analysis-results', 'kernel']
        assert nodes['measurement']['inputs'] == {
            'task': {
                'fields': {
                    'task': {'input': 'task'},
                    'analysis': {'node': 'analysis-results', 'output': 'result'},
                    'kernel': {'node': 'kernel', 'output': 'result'},
                }
            }
        }
        assert set(nodes['gather']['depends_on']) == {'specialist', 'design', 'kernel', 'measurement'}
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    expected_gemini = {'tool': 'antigravity-cli', 'model': 'gemini-4-neon-xhigh', 'effort': 'xhigh'}
    for path, leaf in leaves.items():
        assert leaf['ref'] == specialists[expected[path]]
        if path in ('root/design', 'root/measurement/review'):
            assert leaf['backend_request'] == leaf['invocation_minimum'] == expected_gemini
        else:
            assert leaf['backend_request']['tool'] == 'codex'
            assert leaf['backend_request']['model'] == leaf['invocation_minimum']['model'] == 'gpt-6.2-sol'
        assert not leaf['permissions']['write'] and not leaf['permissions']['shell'] and not leaf['permissions']['network']
        prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), path,
            b'Use supplied original experiment evidence; retain missing measurements.',
            tmp_path / path.replace('/', '-'), 100000)
        actual = workflows.inspect_input(Path(prepared['path']), material=True)
        assert all(resource['text'] in actual['prompt'] for resource in leaf['resources'])
        if path == 'root/specialist':
            for material in method:
                assert material['text'] in actual['prompt']
                inherited = next(resource for resource in leaf['resources'] if resource['id'] == material['id'])
                assert inherited['text'] == material['text']
                assert {source['instance'] for source in inherited['sources']} == {path}


@pytest.fixture(scope='module')
def selected_moe_frozen_material(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp('selected-moe')
    state = State(tmp_path / 'state')
    example, published = _publish_selected_moe(state)
    assert _publish_selected_moe(state)[1] == published
    publication = json.loads((example / 'publication.json').read_bytes())
    source = publication['policy_source']
    original = workflows.get(state, source['id'], source['version'], material=True)
    assert original['digest'] == source['digest']
    manifest = Path(published['manifest']['path'])
    graph = workflows.inspect_manifest(manifest, material=True)['composition']
    task = json.loads((example / 'task.example.json').read_bytes())
    option = task['composition']
    delivery = WorkDelivery(graph, option['execution'], option['review_instance'],
        task['input']['work_units'], preparation=option['preparation'])
    assert len(delivery.preparation['inventory']['dag'].members) == 5
    assert len(delivery.preparation['plan']['dag'].members) == 5
    assert len(delivery.work.members) == len(delivery.review.members) == 4
    assert all(item['review_requirement'] == 'required' for item in delivery.review.members.values())
    kernel = 'root/development/preparation/plan/kernel'
    coordinator = option['preparation']['plan']['coordinator']
    assert kernel in delivery.preparation['plan']['dag'].predecessors[coordinator]
    assert set(delivery.preparation['inventory']['dag'].predecessors[option['preparation']['inventory']['coordinator']]) == {
        'root/development/preparation/inventory/' + name for name in ('flow', 'profile', 'dispatcher', 'overlap')}
    leaves = {item['path']: item for item in graph['instances'] if item['kind'] == 'agent'}
    assert len(leaves) == 18
    common = [resource for resource in original['resources'] if resource['kind'] != 'instructions']
    policy = next(resource for resource in common if resource['id'] == 'ergora-bottleneck-optimization-skill')
    source_policy = next(resource for resource in original['definition']['resources']
                         if resource['id'] == policy['id'])
    assert policy['digest'] == source_policy['digest']
    for name, details in publication['policy_files'].items():
        delivery_ref = publication['published']['delivery']
        current = workflows.get(state, delivery_ref['id'], delivery_ref['version'])
        assert current['files'][name]['sha256'] == details['sha256']
        assert current['files'][name]['executable_bits'] == details['executable_bits']
        assert (Path(current['path']) / name).read_bytes() == (Path(original['path']) / name).read_bytes()
    grant = json.loads((example / 'grant.json').read_bytes())
    for cap in (1, 2):
        narrowed = deepcopy(grant)
        narrowed['limits']['concurrency'] = cap
        preview = workflows.preview(state.root, published['root']['id'], published['root']['version'], narrowed)
        assert len([item for item in preview['instances'] if item['kind'] == 'agent']) == 18
        assert all(item['concurrency_scopes'][0]['limit'] == cap for item in preview['instances'] if item['kind'] == 'agent')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    return manifest, graph, tuple(leaves.items()), common


@pytest.mark.parametrize('leaf_index', range(18))
def test_selected_moe_revision_freezes_shared_policy_for_every_actual_leaf(
    selected_moe_frozen_material, leaf_index, tmp_path,
):
    manifest, graph, leaves, common = selected_moe_frozen_material
    path, leaf = leaves[leaf_index]
    prepared = workflows.prepare_input_from_manifest(manifest, path,
        b'Original exact source, workload and complete supplied predecessor results.',
        tmp_path / path.replace('/', '-'), 1000000)
    actual = workflows.inspect_input(Path(prepared['path']), material=True)
    assert actual['composition'] == graph
    for resource in common:
        inherited = next(item for item in leaf['resources'] if resource['id'] == item['id'])
        assert inherited['text'] == resource['text'] and resource['text'] in actual['prompt']
        assert {source['instance'] for source in inherited['sources']} == {'root/development'}
    writable = leaf['role'] == 'implementer'
    assert bool(leaf['permissions']['write']) is writable and leaf['permissions']['shell'] is writable
    assert not leaf['permissions']['network']
    expected_gemini = {'tool': 'antigravity-cli', 'model': 'gemini-4-neon-xhigh', 'effort': 'xhigh'}
    if leaf['ref']['id'] in ('ergora-experiment-designer', 'ergora-measurement-reviewer'):
        assert leaf['backend_request'] == leaf['invocation_minimum'] == expected_gemini
    elif leaf['role'] == 'planner':
        assert leaf['backend_request']['reasoning_effort'] == leaf['invocation_minimum']['reasoning_effort'] == 'max'


@pytest.mark.skipif(sys.platform != 'linux', reason='Budgeted native preparation requires Linux/WSL2')
def test_selected_moe_example_prepares_exact_eighteen_slots_on_original_native_owner(registration, tmp_path):
    state, project = registration
    example, published = _publish_selected_moe(state)
    definition = json.loads((example / 'task.example.json').read_bytes())
    definition['starting_sha'] = subprocess.check_output(['git', '-C', project['repo'], 'rev-parse', 'HEAD'], text=True).strip()
    definition['issue_id'] = '1'
    definition['composition'].update(manifest=published['manifest']['path'], manifest_digest=published['manifest']['digest'])
    project['allowed_paths'] = definition['input']['allowed_paths']
    registrations.register(state, project, 0)
    prepared = tasks.prepare(state, 'demo', definition, 1)
    assert prepared['status'] == 'prepared'
    preview = tasks.preview(state, 'demo', definition, 1)
    document = preview['files']['task.spec.json']
    execution_input(document).require_submission()
    assert document['schema_version'] == 1 and len(document['budget']['slots']) == 18
    assert document['budget']['instance'] == prepared['budget']
    assert document['composition']['native']['instance'] == 'root/development'
    assert document['composition']['preparation']['protocol'] == 'preparation-dag'
    created = tasks.create(state, 'demo', definition, 1, preview['preview_sha256'],
                           prepare_sha256=prepared['prepare_sha256'])
    assert created['status'] == 'published' and created['execution_started_by_operation'] is False
    assert tasks.show(state, 'demo', definition['task_id'])['admission_envelope'] == document
    # Removing allow_provider_switch or dropping below the mapped xhigh floor must block preparation.
    without_switch = deepcopy(definition)
    without_switch['task_id'] = 'selected-moe-no-switch'
    without_switch['composition']['backend_overrides']['root/development/preparation/plan/design'].pop('allow_provider_switch')
    assert tasks.prepare(state, 'demo', without_switch, 1)['status'] == 'failed'
    lowered_switch = deepcopy(definition)
    lowered_switch['task_id'] = 'selected-moe-low-effort'
    lowered_switch['composition']['backend_overrides']['root/development/review/measurement/review']['binding']['reasoning_effort'] = 'high'
    assert tasks.prepare(state, 'demo', lowered_switch, 1)['status'] == 'failed'
    # Formal provider switch is restricted to read-only preparation/review leaves and rejects the default sentinel reason.
    writer_switch = deepcopy(definition)
    writer_switch['task_id'] = 'selected-moe-writer-switch'
    writer_switch['composition']['backend_overrides']['root/development/work/contract']['allow_provider_switch'] = True
    assert tasks.prepare(state, 'demo', writer_switch, 1)['status'] == 'failed'
    sentinel_reason = deepcopy(definition)
    sentinel_reason['task_id'] = 'selected-moe-sentinel-reason'
    sentinel_reason['composition']['backend_overrides']['root/development/preparation/plan/design']['reason'] = 'definition-selected backend'
    assert tasks.prepare(state, 'demo', sentinel_reason, 1)['status'] == 'failed'
    # Envelope unwrap independently rejects provider_switch_authorized on writable execution members or with sentinel reason.
    bad_work_env = deepcopy(document)
    bad_work_env['composition']['execution']['members']['root/development/work/contract']['provider_switch_authorized'] = True
    bad_work_env['sha256'] = task_envelopes.identity({k: v for k, v in bad_work_env.items() if k != 'sha256'})
    with pytest.raises(ValueError, match='Invalid frozen work member'):
        task_envelopes.unwrap(bad_work_env)
    bad_reason_env = deepcopy(document)
    bad_reason_env['composition']['members']['root/development/review/measurement/review']['backend_reason'] = 'definition-selected backend'
    bad_reason_env['sha256'] = task_envelopes.identity({k: v for k, v in bad_reason_env.items() if k != 'sha256'})
    with pytest.raises(ValueError, match='Invalid formal composition member'):
        task_envelopes.unwrap(bad_reason_env)


@pytest.mark.parametrize('kind', native_resources.TEMPLATES)
def test_bundled_recipe_is_restartable_and_freezes_complete_ancestors(tmp_path, kind):
    state = State(tmp_path / 'state')
    available = next(item for item in workflows.presets() if item['id'] == kind)
    installed = workflows.install_preset(state, kind)
    assert installed['root'] == available['root']
    assert installed == workflows.install_preset(state, kind)
    assert installed['execution_authorized'] is False
    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    before = workflows.preview(state.root, root['id'], root['version'], grant)
    leaves = [item for item in before['instances'] if item['kind'] == 'agent']
    planners = {item['id'] for item in installed['agents']
                if 'planner' in agent_definitions.get(state, item['id'], item['version'])['definition']['roles']}
    expected_gemini = {'tool': 'antigravity-cli', 'model': 'gemini-4-neon-xhigh', 'effort': 'xhigh'}
    gemini_agents = {'ergora-experiment-designer', 'ergora-measurement-reviewer'}
    for item in leaves:
        if item['ref']['id'] in gemini_agents:
            assert item['backend_request'] == item['invocation_minimum'] == expected_gemini
        else:
            if item['ref']['id'] in planners:
                assert item['backend_request']['reasoning_effort'] == item['invocation_minimum']['reasoning_effort'] == 'max'
            assert item['backend_request']['tool'] == 'codex'
            assert item['backend_request']['model'] == item['invocation_minimum']['model'] == 'gpt-6.2-sol'
            assert item['backend_request']['reasoning_effort'] == item['invocation_minimum']['reasoning_effort']
            if item['role'] in ('planner', 'experiment-planner', 'kernel-tuner') or item['ref']['id'] == 'ergora-api-contract-author':
                assert item['invocation_minimum']['reasoning_effort'] == 'max'
        assert all(resource['text'] in item['prompt'] for resource in item['resources'])
        assert any(source['instance'] == 'root' for resource in item['resources'] for source in resource['sources'])
    if kind == 'training-optimization':
        assert {item['role'] for item in leaves} == {'experiment-planner', 'performance-analyst', 'kernel-tuner', 'reviewer'}
        assert all(not item['permissions']['write'] and not item['permissions']['shell'] for item in leaves)
        by_path = {item['path']: item for item in leaves}
        assert by_path['root/analysis/design']['backend_request'] == expected_gemini
        assert by_path['root/measurement/review']['backend_request'] == expected_gemini
        for codex_path in ('root/flow/map', 'root/analysis/profile', 'root/kernel/assess'):
            assert by_path[codex_path]['backend_request']['tool'] == 'codex'
            assert by_path[codex_path]['backend_request']['model'] == 'gpt-6.2-sol'
        selected = 'root/analysis/design'
    else:
        units = native_resources.template_details(kind)['input']['work_units']
        execution = {'protocol': 'work-units', 'instance': 'root/development/work', 'mode': 'workspace-task-mcp',
                     'assignments': {unit['id']: 'root/development/work/' + unit['id'] for unit in units}}
        preparation = {'protocol': 'preparation-dag',
            **{stage: {'instance': 'root/development/preparation/' + stage,
                       'coordinator': 'root/development/preparation/' + stage + '/coordinator'}
               for stage in ('inventory', 'plan')}, 'mode': 'task-mcp',
            'repository_paths': native_resources.template_details(kind)['input']['allowed_paths']}
        delivery = WorkDelivery(before, execution, 'root/development/review', units, preparation=preparation)
        assert set(delivery.work.members) == set(execution['assignments'].values())
        for stage, group in delivery.preparation.items():
            coordinator, dag = group['coordinator'], group['dag']
            prefix = 'root/development/preparation/' + stage + '/'
            assert {path: leaf['ref']['id'] for path, leaf in dag.members.items()} == {
                prefix + 'module': 'ergora-refactoring-engineer',
                prefix + 'validation': 'ergora-compatibility-validator',
                coordinator: 'ergora-development-preparer'}
            assert set(dag.predecessors[coordinator]) == set(dag.input_ports(coordinator)['sources']) == {
                prefix + 'module', prefix + 'validation'}
            assert dag.terminal_sources() == dag.members.keys()
        assert len(leaves) == len(units) + 6 + len(delivery.review.members)
        assert {item['backend_request']['tool'] for item in leaves if item['role'] == 'reviewer'} == {'codex'}
        assert {item['backend_request']['tool'] for item in leaves if item['role'] == 'implementer'} == {'codex'}
        selected = 'root/development/review/structure/review'
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    assert workflows.inspect_manifest(Path(manifest['path']), material=True)['composition'] == before
    prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), selected, b'Inspect supplied evidence',
                                                     tmp_path / 'input', 100000)
    assert workflows.inspect_input(Path(prepared['path']))['digest'] == prepared['digest']


def test_preset_listing_and_installation_are_real_offline_cli_operations(tmp_path):
    home = tmp_path / 'state'
    command = [sys.executable, '-I', '-m', 'ergora', '--home', str(home), 'workflow']
    listed = subprocess.run([*command, 'presets'], capture_output=True, text=True, check=True, timeout=30)
    assert not home.exists()
    assert json.loads(listed.stdout) == workflows.presets()
    installed = subprocess.run([*command, 'install-preset', 'training-optimization'],
                               capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(installed.stdout)['runtime'] == 'proposal-leaves'
    assert workflows.definitions(State(home))


@pytest.mark.parametrize('preset, leaf_path, role', [
    ('training-flow-map', 'root/map', 'performance-analyst'),
    ('evidence-report', 'root/author', 'implementer'),
    ('optimization-report', 'root/author', 'implementer'),
    ('optimization-report-concise', 'root/author', 'implementer'),
])
def test_readonly_analysis_presets_freeze_complete_material_without_changing_training_versions(
        tmp_path, preset, leaf_path, role):
    state = State(tmp_path / 'state')
    original = [workflows.install_preset(state, name)['root']
                for name in ('training-optimization', 'evidence-report',
                             'optimization-report')]
    installed = workflows.install_preset(state, preset)
    assert workflows.install_preset(state, preset) == installed
    assert [workflows.get(state, item['id'], item['version'])['digest'] for item in original] == [
        item['digest'] for item in original]
    definition = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
    manifest = workflows.prepare_manifest(state.root, definition['id'], definition['version'], grant, tmp_path / 'manifest')
    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    leaf, = (item for item in graph['instances'] if item['kind'] == 'agent')
    assert leaf['path'] == leaf_path and leaf['role'] == role
    assert not leaf['permissions']['write'] and not leaf['permissions']['shell'] and not leaf['permissions']['network']
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), leaf['path'],
        b'Analyze only the supplied exact evidence; retain unknown runtime facts.', tmp_path / 'input', 100000)
    actual = workflows.inspect_input(Path(prepared['path']), material=True)
    assert actual['composition'] == graph
    assert all(resource['text'] in actual['prompt'] for resource in leaf['resources'])
    assert {source['instance'] for resource in leaf['resources'] for source in resource['sources']} == {'root', leaf_path}


def test_bottleneck_path_retains_kernel_assessment_and_original_task_in_frozen_leaves(tmp_path):
    state = State(tmp_path / 'state')
    installed = workflows.install_preset(state, 'training-optimization')
    assert workflows.install_preset(state, 'training-optimization') == installed
    definition = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    nodes = {item['id']: item for item in definition['nodes']}
    assert {name: nodes[name]['depends_on'] for name in ('flow', 'analysis', 'kernel', 'measurement')} == {
        'flow': [], 'analysis': ['flow'], 'kernel': ['analysis'], 'measurement': ['flow', 'analysis', 'kernel']}
    assert set(nodes['gather']['depends_on']) == {'flow', 'analysis', 'kernel', 'measurement'}
    assert nodes['flow']['inputs'] == {'task': {'input': 'task'}}
    for name, sources in {'kernel': ('analysis',), 'measurement': ('flow', 'analysis', 'kernel')}.items():
        assert nodes[name]['inputs'] == {'task': {'fields': {
            'task': {'input': 'task'}, **{source: {'node': source, 'output': 'result'} for source in sources}}}}
    assert nodes['analysis']['inputs'] == {'task': {'input': 'task'},
                                          'flow': {'node': 'flow', 'output': 'result'}}
    grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
    manifest = workflows.prepare_manifest(state.root, definition['id'], definition['version'], grant, tmp_path / 'manifest')
    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    leaves = {item['path']: item for item in graph['instances'] if item['kind'] == 'agent'}
    assert set(leaves) == {'root/flow/map', 'root/analysis/design', 'root/analysis/profile',
                           'root/kernel/assess', 'root/measurement/review'}
    assert leaves['root/analysis/profile']['required_flow_map'] == 'flow'
    assert 'required_flow_map' not in leaves['root/analysis/design']
    parent_materials = workflows.get(state, definition['id'], definition['version'], material=True)['resources']
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    task = b'Original exact source and contract. Complete supplied predecessor result envelopes remain task data.'
    for path, leaf in leaves.items():
        assert not leaf['permissions']['write'] and not leaf['permissions']['shell'] and not leaf['permissions']['network']
        prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), path, task,
            tmp_path / path.replace('/', '-'), 100000)
        actual = workflows.inspect_input(Path(prepared['path']), material=True)
        assert actual['composition'] == graph and task.decode() in actual['prompt']
        assert all(resource['text'] in actual['prompt'] for resource in leaf['resources'])
        assert any(source['instance'] == 'root' for resource in leaf['resources'] for source in resource['sources'])
        for material in parent_materials:
            inherited = next(resource for resource in leaf['resources'] if resource['id'] == material['id'])
            assert inherited['text'] == material['text'] and material['text'] in actual['prompt']
            assert {source['instance'] for source in inherited['sources']} == {'root'}


@pytest.mark.parametrize('domain', ['pretraining', 'posttraining'])
def test_domain_reviews_keep_general_identities_and_frozen_ancestor_material(tmp_path, domain):
    state = State(tmp_path / 'state')
    original = workflows.install_preset(state, 'repository-governance')
    general_ref = next(item for item in original['workflows'] if item['id'] == 'ergora-delivery-review')
    general = workflows.get(state, general_ref['id'], general_ref['version'])
    installed = workflows.install_preset(state, domain + '-review')
    assert workflows.install_preset(state, domain + '-review') == installed
    assert workflows.install_preset(state, 'repository-governance') == original
    assert workflows.get(state, general_ref['id'], general_ref['version']) == general
    root_bundle = workflows.get(state, installed['root']['id'], installed['root']['version'], material=True)
    definition = root_bundle['definition']
    common = next(resource for resource in root_bundle['resources'] if resource['kind'] == 'instructions')
    manifest = workflows.prepare_manifest(state.root, definition['id'], definition['version'],
        {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}, tmp_path / 'manifest')
    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    dag = ReviewDAG(graph, 'root')
    assert {item['ref']['id'] for item in dag.members.values()} == {
        'ergora-structure-reviewer', 'ergora-correctness-reviewer', 'ergora-test-value-reviewer',
        'ergora-' + domain + '-reviewer'}
    assert all(leaf['review_requirement'] == 'required' for leaf in dag.members.values())
    assert all(not leaf['permissions']['write'] and not leaf['permissions']['shell']
               and not leaf['permissions']['network'] for leaf in dag.members.values())
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    assert workflows.inspect_manifest(Path(manifest['path']), material=True)['composition'] == graph
    nodes = {item['path']: item for item in graph['instances']}
    for path, leaf in dag.members.items():
        ancestors, current = set(), leaf
        while current is not None:
            ancestors.add(current['path'])
            current = nodes[current['parent']] if current['parent'] is not None else None
        assert {source['instance'] for resource in leaf['resources'] for source in resource['sources']} == ancestors
        inherited_common = next(resource for resource in leaf['resources'] if resource['id'] == common['id'])
        assert inherited_common['text'] == common['text']
        assert {source['instance'] for source in inherited_common['sources']} == {'root'}
        prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), path,
            b'Review the complete supplied packet; scope is source and CPU arithmetic only.',
            tmp_path / path.replace('/', '-'), 1_000_000)
        actual = workflows.inspect_input(Path(prepared['path']), material=True)
        assert common['text'] in actual['prompt']
        assert all(resource['text'] in actual['prompt'] for resource in leaf['resources'])


@pytest.mark.skipif(sys.platform != 'linux', reason='Formal workspace calls require Linux/WSL2')
@pytest.mark.parametrize('kind', ['repository-governance', 'large-change'])
def test_development_preset_creates_original_unit_contract_without_starting(registration, tmp_path, kind):
    from ergora.interfaces import composition_preview

    state, project = registration
    original = native_resources.template_details(kind)['input']
    project['allowed_paths'] = original['allowed_paths']
    registrations.register(state, project, 0)
    selected = workflows.install_preset(state, kind)
    root = workflows.get(state, selected['root']['id'], selected['root']['version'])['definition']
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'],
        {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}, tmp_path / 'manifest')
    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    requested = {item['path']: item['backend_request'] for item in graph['instances'] if item['kind'] == 'agent'}
    assignments = {unit['id']: 'root/development/work/' + unit['id'] for unit in original['work_units']}
    definition = {'schema_version': 1, 'task_id': 'preset-task', 'task_type': kind, 'issue_id': '1', 'input': original,
        'composition': {'manifest': manifest['path'], 'manifest_digest': manifest['digest'],
            'review_protocol': 'dag', 'review_instance': 'root/development/review', 'mode': 'task-mcp',
            'native': {'protocol': 'six-stage', 'instance': 'root/development'},
            'preparation': {'protocol': 'preparation-dag',
                            **{stage: {'instance': 'root/development/preparation/' + stage,
                                       'coordinator': 'root/development/preparation/' + stage + '/coordinator'}
                               for stage in ('inventory', 'plan')}, 'mode': 'task-mcp',
                            'repository_paths': original['allowed_paths']},
            'execution': {'protocol': 'work-units', 'instance': 'root/development/work',
                          'mode': 'workspace-task-mcp', 'assignments': assignments},
            'backend_overrides': {path: {'binding': {**requested[path], 'sandbox': 'current-container'},
                                         'reason': 'Explicit trusted-container selection for this acceptance'}
                                  for path in assignments.values()},
            'diversity': {'policy': 'prefer-distinct', 'reason': 'Use the explicitly pinned model for independent review sessions.'}},
        'budget': {'wall_seconds': 120, 'cleanup_seconds': 5, 'model_invocations': 32}}
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    inspected = composition_preview.preview(state.root, root['id'], root['version'], grant,
        {'route': 'formal-task', 'project': 'demo', 'revision': 1, 'definition': definition})
    admission = inspected['route_admission']
    assert inspected['composition'] == graph
    assert admission['capability'] == tasks.preview(state, 'demo', definition, 1)['route_admission']
    assert admission['capability']['status'] == 'admitted' and admission['manifest_digest'] == manifest['digest']
    assert admission['executor_owned_steps'][2:4] == ['approval_before_work', 'work']
    assert admission['runtime_status'] == 'not_queried'
    assert tasks.preparation(state, 'demo', definition['task_id'])['status'] == 'not_recorded'
    prepared = tasks.prepare(state, 'demo', definition, 1)
    assert prepared['status'] == 'prepared'
    preview = tasks.preview(state, 'demo', definition, 1)
    frozen = preview['files']['task.spec.json']
    assert frozen['schema_version'] == 1
    selected_composition = frozen['composition']
    bound = {path: member for group in (selected_composition, selected_composition['preparation'], selected_composition['execution'])
             for path, member in group['members'].items()}
    assert {row['instance'] for row in admission['bindings']} == bound.keys()
    assert all(row['mode'] == bound[row['instance']]['mode'] and row['tool'] == bound[row['instance']]['binding']['tool']
               for row in admission['bindings'])
    preparing = frozen['composition']['preparation']['members']
    assert preparing['root/development/preparation/plan/coordinator']['binding'] == {
        'tool': 'codex', 'model': 'gpt-6.2-sol', 'reasoning_effort': 'max'}
    task_envelopes.unwrap(frozen)
    lowered = deepcopy(definition)
    # A work invocation retains the max minimum of its Agent's planner role.
    validation = next(path for path in assignments.values()
                      if next(item for item in graph['instances'] if item['path'] == path)['ref']['id']
                      in ('ergora-compatibility-validator', 'ergora-architecture-test-author'))
    lowered['composition']['backend_overrides'][validation] = {
        'binding': {'tool': 'codex', 'model': 'gpt-6.2-sol', 'reasoning_effort': 'high'},
        'reason': 'Rejected lower request for a writer sharing the planner floor'}
    lowered['task_id'] = 'lowered-preset-task'
    rejected = tasks.prepare(state, 'demo', lowered, 1)
    assert rejected['status'] == 'failed'
    runtime = Path(project['execution']['state_directory'])
    failure = runtime / 'ergora/task-creations/lowered-preset-task.prepare-work/process/stderr.txt'
    assert 'at least max' in failure.read_text()
    assert frozen['legacy_spec']['request']['input'] == original
    assert set(frozen['composition']['diversity']['same_backend_members']) == set(frozen['composition']['members'])
    created = tasks.create(state, 'demo', definition, 1, preview['preview_sha256'],
                           prepare_sha256=prepared['prepare_sha256'])
    assert created['status'] == 'published' and created['execution_started_by_operation'] is False
    assert not (Path(project['execution']['state_directory']) / 'requests-composition').exists()


def test_refactoring_preset_freezes_complete_parent_materials(tmp_path):
    state = State(tmp_path / 'state')
    installed = workflows.install_preset(state, 'refactoring')
    assert installed == workflows.install_preset(state, 'refactoring')
    assert installed['execution_authorized'] is False
    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    graph = workflows.preview(state.root, root['id'], root['version'], grant)
    instances = {item['path']: item for item in graph['instances']}
    leaves = [item for item in graph['instances'] if item['kind'] == 'agent']
    for leaf in leaves:
        ancestors = set()
        node = leaf
        while node is not None:
            ancestors.add(node['path'])
            node = instances[node['parent']] if node['parent'] is not None else None
        assert {source['instance'] for resource in leaf['resources'] for source in resource['sources']} == ancestors
        assert all(resource['text'] in leaf['prompt'] for resource in leaf['resources'])
    example = Path(__file__).parents[1] / 'examples/composition/refactoring/task.example.json'
    definition = json.loads(example.read_bytes())
    option = definition['composition']
    delivery = WorkDelivery(graph, option['execution'], option['review_instance'],
                            definition['input']['work_units'], preparation=option['preparation'])
    assert set(delivery.work.members) == set(option['execution']['assignments'].values())
    assert set(delivery.preparation) == {'inventory', 'plan'}
    assert set(delivery.review.members) == {
        'root/development/review/' + kind + '/review' for kind in ('structure', 'correctness', 'test-value')}
    assert all(not member['permissions']['write'] and not member['permissions']['shell']
               and not member['permissions']['network'] for member in delivery.review.members.values())
    assert all(member['review_requirement'] == 'required' for member in delivery.review.members.values())
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    assert workflows.inspect_manifest(Path(manifest['path']), material=True)['composition'] == graph
    selected = 'root/development/review/structure/review'
    prepared = workflows.prepare_input_from_manifest(Path(manifest['path']), selected,
        b'Review the exact refactoring candidate and its real caller migration evidence.', tmp_path / 'input', 100000)
    assert workflows.inspect_input(Path(prepared['path']))['digest'] == prepared['digest']


@pytest.mark.skipif(sys.platform != 'linux', reason='Budgeted native preparation requires Linux/WSL2')
def test_refactoring_preset_prepares_the_original_large_change_native_contract(registration, tmp_path):
    state, project = registration
    example = Path(__file__).parents[1] / 'examples/composition/refactoring/task.example.json'
    definition = json.loads(example.read_bytes())
    repo = Path(project['repo'])
    sources = {
        'src/example/normalizer.py': 'def normalize(value):\n    return value.strip().lower()\n',
        'src/example/client.py': 'from .normalizer import normalize\n\ndef request(value):\n    return normalize(value)\n',
        'tests/example/test_normalizer.py': 'from src.example.client import request\n\ndef test_request():\n    assert request(" A ") == "a"\n',
        'docs/refactoring/contract.md': 'Preserve normalize and its request caller; rollback restores this exact baseline.\n',
    }
    for name, text in sources.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    subprocess.run(['git', '-C', str(repo), 'add', '--', 'src', 'tests', 'docs'], check=True, capture_output=True)
    subprocess.run(['git', '-C', str(repo), '-c', 'commit.gpgsign=false', '-c', 'user.name=Fixture',
        '-c', 'user.email=fixture@example.test', 'commit', '-m', 'refactoring baseline'], check=True, capture_output=True)
    definition['starting_sha'] = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    definition['issue_id'] = '1'
    project['allowed_paths'] = definition['input']['allowed_paths']
    registrations.register(state, project, 0)
    installed = workflows.install_preset(state, 'refactoring')
    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    definition['composition'].update(manifest=manifest['path'], manifest_digest=manifest['digest'])
    prepared = tasks.prepare(state, 'demo', definition, 1)
    assert prepared['status'] == 'prepared'
    preview = tasks.preview(state, 'demo', definition, 1)
    document = preview['files']['task.spec.json']
    selected = execution_input(document)
    selected.require_submission()
    assert document['schema_version'] == 1
    assert document['legacy_spec']['request']['task_type'] == 'large-change'
    assert document['legacy_spec']['request']['input'] == definition['input']
    assert selected.request_root(Path('requests')) == Path('requests-composition')
    composition = document['composition']
    assert [item['instance'] for item in composition['native']['lineage']] == ['root', 'root/development']
    assert composition['native']['task_type'] == 'large-change'
    graph = task_envelopes.manifest_graph(composition['manifest'])
    assert {item['path'] for item in graph['instances'] if item['kind'] == 'agent'} == (
        composition['execution']['members'].keys() | composition['members'].keys()
        | composition['preparation']['members'].keys())
    assert composition['execution']['assignments'] == definition['composition']['execution']['assignments']
    assert set(composition['diversity']['same_backend_members']) == set(composition['members'])
    assert {member['binding']['tool'] for member in composition['members'].values()} == {'codex'}
    assert all(member['binding']['sandbox'] == 'current-container'
               for member in composition['execution']['members'].values())
    for section, members in ((None, composition['members']), ('preparation', composition['preparation']['members']),
                             ('execution', composition['execution']['members'])):
        path = next(iter(members))
        member = members[path]
        lowered = {**member['binding'], 'reasoning_effort': 'low'}
        changed = deepcopy(document)
        target = changed['composition'][section]['members'] if section else changed['composition']['members']
        target[path]['binding'] = lowered
        changed['sha256'] = task_envelopes.identity({key: value for key, value in changed.items() if key != 'sha256'})
        with pytest.raises(ValueError, match='at least'):
            task_envelopes.unwrap(changed)
    runtime = Path(project['execution']['state_directory'])
    assert not (runtime / 'tasks' / definition['task_id']).exists()
    assert not (runtime / 'requests-composition').exists()


def test_cross_end_revision_freezes_real_experts_complete_ports_and_unchanged_default(tmp_path):
    example = Path(__file__).parents[1] / 'examples/composition/development-specialists'
    state = State(tmp_path / 'state')
    publish = runpy.run_path(str(example / 'publish.py'))['publish']
    published = publish(state, example, version='1.0.0')
    repeated = publish(state, example, version='1.0.0')
    assert published == repeated
    manifest = Path(published['manifest']['path'])
    graph = workflows.inspect_manifest(manifest, material=True)['composition']
    task = json.loads((example / 'task.example.json').read_bytes())
    option = task['composition']
    delivery = WorkDelivery(graph, option['execution'], option['review_instance'],
                            task['input']['work_units'], preparation=option['preparation'])
    installed = published['installation']
    references = {item['id']: item for item in installed['agents']}
    for stage, group in delivery.preparation.items():
        prefix = 'root/development/preparation/' + stage + '/'
        expected = {prefix + name: references[identity] for name, identity in (
            ('contract', 'ergora-api-contract-author'), ('server', 'ergora-server-implementer'),
            ('client', 'ergora-client-implementer'), ('validation', 'ergora-compatibility-validator'),
            ('coordinator', 'ergora-development-preparer'))}
        dag, coordinator = group['dag'], group['coordinator']
        assert {path: leaf['ref'] for path, leaf in dag.members.items()} == expected
        assert set(dag.predecessors[coordinator]) == set(dag.input_ports(coordinator)['sources']) == expected.keys() - {coordinator}
        assert dag.terminal_sources() == expected.keys()
        for name in ('server', 'client'):
            assert dag.input_ports(prefix + name)['sources'] == ([prefix + 'contract'] if stage == 'plan' else [])
    assert len(delivery.work.members) == 4 and len(delivery.review.members) == 3
    units = {unit['id']: unit for unit in task['input']['work_units']}
    assert units['server']['paths'] == ['src/server', 'tests/server']
    assert units['client']['paths'] == ['src/client', 'tests/client']
    assert units['integration-tests']['paths'] == ['tests/integration', 'docs/validation']
    leaves = {item['path']: item for item in graph['instances'] if item['kind'] == 'agent'}
    assert len(leaves) == task['budget']['model_invocations'] == 17
    base = installed['root']
    base_definition = workflows.get(state, base['id'], base['version'])['definition']
    default = workflows.preview(state.root, base['id'], base['version'],
        {'schema_version': 1, 'permissions': base_definition['permissions'], 'limits': base_definition['limits']})
    assert len([item for item in default['instances'] if item['kind'] == 'agent']) == 13
    for name in ('preparation', 'delivery', 'root'):
        definition = published['publications'][name]['definition']
        actual = {node['id']: node.get('ref') for node in definition['nodes']}
        children = {'preparation': ('inventory', 'plan'), 'delivery': ('preparation',), 'root': ('delivery',)}[name]
        for child in children:
            assert published['references'][child] in actual.values()
    methods = {identity: agent_definitions.get(state, item['id'], item['version'], material=True)['resources']
               for identity, item in references.items()}
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    for path, leaf in leaves.items():
        prepared = workflows.prepare_input_from_manifest(manifest, path,
            b'Exact approved candidate, original task, complete producer results and original evidence.',
            tmp_path / path.replace('/', '-'), 100000)
        actual = workflows.inspect_input(Path(prepared['path']), material=True)
        assert all(resource['text'] in actual['prompt'] for resource in methods[leaf['ref']['id']])
        if leaf['role'] in ('inspector', 'planner'):
            assert not leaf['permissions']['write'] and not leaf['permissions']['shell'] and not leaf['permissions']['network']
            assert leaf['backend_request']['reasoning_effort'] == leaf['invocation_minimum']['reasoning_effort'] == 'max'
    invalid = deepcopy(graph)
    coordinator = delivery.preparation['plan']['coordinator']
    next(item for item in invalid['instances'] if item['path'] == coordinator)['inputs'] = {'task': {'input': 'task'}}
    with pytest.raises(ValueError, match='coordinator'):
        WorkDelivery(invalid, option['execution'], option['review_instance'],
                     task['input']['work_units'], preparation=option['preparation'])


def test_revision_impact_finds_cross_end_limit_before_shared_work_publication(tmp_path):
    state = State(tmp_path / 'state')
    cross_end = Path(__file__).parents[1] / 'examples/composition/development-specialists'
    publish = runpy.run_path(str(cross_end / 'publish.py'))['publish']
    cross = publish(state, cross_end, version='1.0.0')
    moe_example, moe = _publish_selected_moe(state)
    baseline = workflows.inspect_manifest(Path(cross['manifest']['path']), material=True)
    root_def = workflows.get(state, cross['root']['id'], cross['root']['version'])['definition']
    cross_grant = {'schema_version': 1, 'permissions': root_def['permissions'], 'limits': root_def['limits']}
    work = next(item for item in cross['installation']['workflows'] if item['id'] == 'ergora-large-change-work')
    original = workflows.get(state, work['id'], work['version'], material=True)
    selection = {'schema_version': 1, 'roots': [
        {'ref': cross['root'], 'grant': cross_grant},
        {'ref': moe['root'], 'grant': json.loads((moe_example / 'grant.json').read_bytes())},
    ]}
    version = work['version'].split('.')
    document = {**original['definition'], 'version': '.'.join([*version[:-1], str(int(version[-1]) + 1)])}
    index = state.root / 'workflow-definitions/index.json'
    before = index.read_bytes()
    text = (Path(original['path']) / 'instructions.md').read_bytes()

    def inspect(raw):
        changes = {'schema_version': 1, 'operations': [
            {'op': 'write', 'path': 'instructions.md', 'content_base64': base64.b64encode(raw).decode(),
             'executable_bits': 0},
        ]}
        preview = workflows.revision_impact(state.root, work['id'], work['version'], work['digest'],
            document, selection=selection, resource_changes=changes, preview_resources=True)
        assert preview['impact']['candidate']['ref']['digest'] == preview['candidate']['digest']
        assert preview['impact']['candidate']['standalone']['status'] == 'checked'
        assert not preview['published'] and index.read_bytes() == before
        return preview, changes

    material_limit = cross_grant['limits']['material_bytes']
    available = material_limit - baseline['composition']['usage']['material_bytes']
    added_line = b'An added shared instruction.\n'
    line_charge = 4 * len(added_line)  # One copy in each affected work leaf.
    oversized, _ = inspect(text + added_line * (available // line_charge + 1))
    impact = oversized['impact']
    assert impact['status'] == 'blocked'
    cross_result, moe_result = impact['roots']
    assert (cross_result['status'], moe_result['status']) == ('blocked', 'checked')
    assert all(len(row['affected_leaves']) == 4 for row in impact['roots'])
    assert len(cross_result['baseline']['leaves']) == 17 and len(moe_result['baseline']['leaves']) == 18
    projection = cross_result['projection']
    blocker, project = projection['blocker'], projection['scopes'][0]
    assert blocker['scope'] == 'project' and blocker['path'].startswith('root/')
    assert blocker['observed_material_bytes'] == project['material_bytes'] > project['limit'] == material_limit
    assert not project['complete'] and project['remaining_bytes'] == project['limit'] - project['material_bytes']
    assert sum(item['material_bytes'] for item in projection['leaves']) + blocker['attempted_leaf']['material_bytes'] == project['material_bytes']

    valid, changes = inspect(text + added_line * ((available - 1) // line_charge))
    assert valid['impact']['status'] == 'checked'
    predicted = valid['impact']['roots'][0]['projection']['scopes'][0]
    assert predicted['complete'] and 0 < predicted['remaining_bytes'] < 4096
    published = workflows.revise(state, work['id'], work['version'], work['digest'], valid['definition'],
        resource_changes=changes, accepted_candidate=valid['candidate'], publish=True)
    replacement = {**work, 'version': published['definition']['version'], 'digest': published['digest']}
    for plan in valid['impact']['required_parent_revisions']:
        previous = plan['ref']
        if all(site['root'] != cross['root'] for site in plan['references']):
            continue
        parent = workflows.get(state, previous['id'], previous['version'])['definition']
        parent['version'] = '1.0.1'
        for node in parent['nodes']:
            if node['id'] in {site['node'] for site in plan['references'] if site['root'] == cross['root']}:
                node['ref'] = replacement
        result = workflows.revise(state, previous['id'], previous['version'], previous['digest'], parent, publish=True)
        replacement = {**previous, 'version': parent['version'], 'digest': result['digest']}
    assert replacement['id'] == cross['root']['id']
    actual = workflows.preview(state.root, replacement['id'], replacement['version'], cross_grant)
    assert actual['usage']['material_bytes'] == predicted['material_bytes']
    assert workflows.inspect_manifest(Path(cross['manifest']['path']), material=True) == baseline


@pytest.mark.skipif(sys.platform != 'linux', reason='Budgeted native preparation requires Linux/WSL2')
def test_cross_end_revision_prepares_exact_member_slots_on_the_original_native_owner(registration):
    state, project = registration
    example = Path(__file__).parents[1] / 'examples/composition/development-specialists'
    publish = runpy.run_path(str(example / 'publish.py'))['publish']
    split = publish(state, example, version='1.0.0')
    control = publish(state, example, version='1.0.0', single_owner=True)
    split_task = json.loads((example / 'task.example.json').read_bytes())
    control_task = control['task']
    assert control['references']['preparation'] == split['references']['preparation']
    split_review, control_review = (
        next(node['ref'] for node in result['publications']['delivery']['definition']['nodes'] if node['id'] == 'review')
        for result in (split, control)
    )
    assert split_review == control_review
    assert split_task['composition']['preparation'] == control_task['composition']['preparation']
    assert split_task['budget'] == control_task['budget']
    assert split_task['input']['acceptance'] == control_task['input']['acceptance']
    assert split_task['input']['allowed_paths'] == control_task['input']['allowed_paths']
    assert control_task['input']['work_units'][0]['paths'] == [
        path for unit in split_task['input']['work_units'][:-1] for path in unit['paths']
    ]
    assert control_task['input']['work_units'][1]['depends_on'] == ['owner']
    starting_sha = subprocess.check_output(['git', '-C', project['repo'], 'rev-parse', 'HEAD'], text=True).strip()
    project['allowed_paths'] = split_task['input']['allowed_paths']
    registrations.register(state, project, 0)

    for definition, published, slots in ((split_task, split, 17), (control_task, control, 15)):
        definition.update(starting_sha=starting_sha, issue_id='1')
        definition['composition'].update(manifest=published['manifest']['path'], manifest_digest=published['manifest']['digest'])
        prepared = tasks.prepare(state, 'demo', definition, 1)
        assert prepared['status'] == 'prepared'
        preview = tasks.preview(state, 'demo', definition, 1)
        document = preview['files']['task.spec.json']
        execution_input(document).require_submission()
        assert document['schema_version'] == 1 and len(document['budget']['slots']) == slots
        assert document['budget']['instance'] == prepared['budget']
        assert document['composition']['preparation']['protocol'] == 'preparation-dag'
        graph = task_envelopes.manifest_graph(document['composition']['manifest'])
        assert {item['path'] for item in graph['instances'] if item['kind'] == 'agent'} == (
            document['composition']['preparation']['members'].keys()
            | document['composition']['execution']['members'].keys() | document['composition']['members'].keys())
        created = tasks.create(state, 'demo', definition, 1, preview['preview_sha256'], prepare_sha256=prepared['prepare_sha256'])
        assert created['status'] == 'published' and created['execution_started_by_operation'] is False
        assert tasks.show(state, 'demo', definition['task_id'])['admission_envelope'] == document


def _declared_skill_digests(resources: list[dict]) -> dict[str, str]:
    return {res['id']: res['digest'] for res in resources if res['kind'] == 'skill'}


def _compiled_skill_digests_from_instance(resources: list[dict], expected_instance: str) -> dict[str, str]:
    matched: dict[str, str] = {}
    for res in resources:
        if res['kind'] != 'skill':
            continue
        source_instances = {src['instance'] for src in res['sources']}
        assert source_instances, f"Skill resource {res['id']} missing source instances"
        if source_instances == {expected_instance}:
            matched[res['id']] = res['digest']
    return matched


def test_development_and_review_presets_compile_updated_skill_bundles_and_digests(tmp_path):
    """Installed development, refactoring, and review presets compile matching Skill bundles and references within budget."""
    state = State(tmp_path / 'state')
    expected_agent_files = {
        'ergora-development-preparer': {
            'skills/ergora-development-preparer/SKILL.md',
            'skills/ergora-development-preparer/references/design-and-glossary.md',
        },
        'ergora-refactoring-engineer': {
            'skills/ergora-refactoring-engineer/SKILL.md',
        },
        'ergora-api-contract-author': {
            'skills/ergora-api-contract-author/SKILL.md',
            'skills/ergora-api-contract-author/references/contract-and-glossary.md',
        },
        'ergora-server-implementer': {
            'skills/ergora-server-implementer/SKILL.md',
            'skills/ergora-server-implementer/references/durability-and-seams.md',
        },
        'ergora-client-implementer': {
            'skills/ergora-client-implementer/SKILL.md',
        },
        'ergora-architecture-test-author': {
            'skills/ergora-architecture-test-author/SKILL.md',
        },
        'ergora-structure-reviewer': {
            'skills/ergora-structure-reviewer/SKILL.md',
            'skills/ergora-structure-reviewer/references/fowler-smells-and-gates.md',
        },
    }
    observed_agents: set[str] = set()
    for preset_id in (
        'repository-governance',
        'large-change',
        'refactoring',
        'engineering-review',
        'pretraining-review',
        'posttraining-review',
    ):
        installed = workflows.install_preset(state, preset_id)
        root_ref = installed['root']
        root_doc = workflows.get(state, root_ref['id'], root_ref['version'], material=True)
        definition = root_doc['definition']
        assert type(definition['schema_version']) is int and definition['schema_version'] == 1
        grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
        previewed = workflows.preview(state.root, root_ref['id'], root_ref['version'], grant)
        assert type(previewed['schema_version']) is int and previewed['schema_version'] == 1
        assert 0 < previewed['usage']['material_bytes'] <= definition['limits']['material_bytes']

        root_skill_digests = _declared_skill_digests(definition['resources'])
        if preset_id == 'refactoring':
            assert {
                'skills/ergora-codebase-quality/SKILL.md',
            } <= set(root_doc['files'])
            assert not any(path.startswith('skills/ergora-codebase-quality/references/') for path in root_doc['files'])
            assert 'ergora-codebase-quality-skill' in root_skill_digests

        for inst in previewed['instances']:
            if inst['kind'] != 'agent':
                continue
            if preset_id == 'refactoring':
                inherited_root_skills = _compiled_skill_digests_from_instance(inst['resources'], 'root')
                assert inherited_root_skills == root_skill_digests
            ref = inst['ref']
            agent_id = ref['id']
            if agent_id not in expected_agent_files:
                continue
            observed_agents.add(agent_id)
            agent_doc = agent_definitions.get(state, agent_id, ref['version'], material=True)
            assert agent_doc['digest'] == ref['digest']
            assert expected_agent_files[agent_id] <= set(agent_doc['files'])
            expected_skills = _declared_skill_digests(agent_doc['definition']['resources'])
            assert expected_skills
            own_compiled_skills = _compiled_skill_digests_from_instance(inst['resources'], inst['path'])
            assert own_compiled_skills == expected_skills

    assert observed_agents == set(expected_agent_files)


def test_single_authoritative_skills_declare_text_only_boundary_and_workflows_use_v1():
    """Bundled structure/experiment/measurement SKILL.md are self-contained for text-only and all bundled workflows use schema_version 1."""
    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    workflow_files = _shipped_manifests('workflow')
    assert len(workflow_files) == 60
    for wf_path in workflow_files:
        doc = json.loads(wf_path.read_text(encoding='utf-8'))
        assert type(doc['schema_version']) is int and doc['schema_version'] == 1, wf_path

    structure_skill = (
        presets_root / 'agents/ergora-structure-reviewer/skills/ergora-structure-reviewer/SKILL.md'
    ).read_text(encoding='utf-8')
    for marker in (
        'text-only',
        'references/*.md',
        'Mysterious Name',
        'Refused Bequest',
        'Authoritative write ownership',
        'Polymorphic `1 -> 2 -> N`',
    ):
        assert marker in structure_skill

    for agent_name, version in (('ergora-experiment-designer', '2.1.3'), ('ergora-measurement-reviewer', '2.0.4')):
        skill_file = presets_root / f'agents/{agent_name}/{version}/skills/{agent_name}/SKILL.md'
        skill_text = skill_file.read_text(encoding='utf-8')
        assert 'text-only' in skill_text
        assert 'references/*.md' in skill_text


def test_training_optimization_upgrade_over_previous_version_and_only_two_agents_switched(tmp_path):
    """Installing updated training-optimization succeeds over a state with the prior version, and only designer/reviewer switched."""
    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    gemini_target = {'tool': 'antigravity-cli', 'model': 'gemini-4-neon-xhigh', 'effort': 'xhigh'}
    switched_agents = {'ergora-experiment-designer', 'ergora-measurement-reviewer'}
    bundled_agents = _shipped_manifests('agent')
    assert len(bundled_agents) >= 47
    for agent_file in bundled_agents:
        doc = json.loads(agent_file.read_text(encoding='utf-8'))
        if doc['id'] in switched_agents:
            assert doc['backend'] == gemini_target
            assert doc['invocation_minimum'] == gemini_target
        else:
            assert doc['backend']['tool'] == 'codex', doc['id']
            assert doc['backend']['model'] == 'gpt-6.2-sol', doc['id']

    # Seed a state with the prior Codex-based training-optimization version chain (2.1.1 / 2.0.2 -> 4.2.17).
    state = State(tmp_path / 'upgrade-state')
    seed = tmp_path / 'seed'
    for name in ('ergora-training-flow-analyst', 'ergora-performance-analyst', 'ergora-kernel-designer'):
        agent_definitions.import_bundle(state, presets_root / 'agents' / name)
    prev_agents = {}
    for name, prev_ver, floor in (
        ('ergora-experiment-designer', '2.1.1', 'max'),
        ('ergora-measurement-reviewer', '2.0.2', 'high'),
    ):
        dst = seed / name
        shutil.copytree(presets_root / 'agents' / name / _FROZEN_SPECIALIST_BUNDLES['agent', name][0], dst)
        doc = json.loads((dst / 'agent.json').read_text(encoding='utf-8'))
        doc['version'] = prev_ver
        doc['backend'] = {'tool': 'codex', 'model': 'gpt-6.2-sol', 'reasoning_effort': floor}
        doc['invocation_minimum'] = {'model': 'gpt-6.2-sol', 'reasoning_effort': floor}
        (dst / 'agent.json').write_text(json.dumps(doc, indent=2) + '\n', encoding='utf-8')
        prev_agents[name] = agent_definitions.import_bundle(state, dst)

    for name in ('ergora-training-flow-map', 'ergora-kernel-assessment'):
        workflows.import_bundle(state, presets_root / 'workflows' / name)

    def _seed_workflow(name: str, prev_ver: str, ref_updates: dict[str, dict]) -> dict:
        dst = seed / name
        shutil.copytree(presets_root / 'workflows' / name, dst)
        doc = json.loads((dst / 'workflow.json').read_text(encoding='utf-8'))
        doc['version'] = prev_ver
        for node in doc['nodes']:
            if node['id'] in ref_updates:
                node['ref'] = ref_updates[node['id']]
        (dst / 'workflow.json').write_text(json.dumps(doc, indent=2) + '\n', encoding='utf-8')
        return workflows.import_bundle(state, dst)

    prev_analysis = _seed_workflow('ergora-training-analysis', '2.2.3', {
        'design': {'kind': 'agent', 'id': 'ergora-experiment-designer', 'version': '2.1.1',
                   'digest': prev_agents['ergora-experiment-designer']['digest']},
    })
    prev_measure = _seed_workflow('ergora-measurement-review', '2.0.2', {
        'review': {'kind': 'agent', 'id': 'ergora-measurement-reviewer', 'version': '2.0.2',
                   'digest': prev_agents['ergora-measurement-reviewer']['digest']},
    })
    prev_root = _seed_workflow('ergora-training-proposal', '4.2.17', {
        'analysis': {'kind': 'workflow', 'id': 'ergora-training-analysis', 'version': '2.2.3',
                     'digest': prev_analysis['digest']},
        'measurement': {'kind': 'workflow', 'id': 'ergora-measurement-review', 'version': '2.0.2',
                        'digest': prev_measure['digest']},
    })

    # Installing the updated training-optimization preset over the seeded state must succeed without conflict.
    upgraded = workflows.install_preset(state, 'training-optimization')
    assert upgraded['root']['version'] == '4.2.19'
    assert workflows.get(state, 'ergora-training-proposal', '4.2.17')['digest'] == prev_root['digest']
    assert workflows.get(state, 'ergora-training-proposal', '4.2.19')['digest'] == upgraded['root']['digest']
    assert agent_definitions.get(state, 'ergora-experiment-designer', '2.1.1')['definition']['backend']['tool'] == 'codex'
    assert agent_definitions.get(state, 'ergora-experiment-designer', '2.1.3')['definition']['backend'] == gemini_target
    assert agent_definitions.get(state, 'ergora-measurement-reviewer', '2.0.2')['definition']['backend']['tool'] == 'codex'
    assert agent_definitions.get(state, 'ergora-measurement-reviewer', '2.0.4')['definition']['backend'] == gemini_target


def test_training_proposal_and_measurement_reviewer_freeze_two_stage_review_contract(tmp_path):
    """Training proposal and measurement reviewer freeze explicit proposal-readiness vs measured-adoption stages."""
    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    state = State(tmp_path / 'two-stage-state')
    installed = workflows.install_preset(state, 'training-optimization')
    root_ref = installed['root']
    assert root_ref['version'] == '4.2.19'
    definition = workflows.get(state, root_ref['id'], root_ref['version'])['definition']
    grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
    manifest = workflows.prepare_manifest(state.root, root_ref['id'], root_ref['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')

    prepared = workflows.prepare_input_from_manifest(
        Path(manifest['path']),
        'root/measurement/review',
        b'Read-only proposal run without post-execution candidate artifacts.',
        tmp_path / 'review-input',
        1_000_000,
    )
    review_prompt = workflows.inspect_input(Path(prepared['path']), material=True)['prompt']

    required_files = (
        presets_root / 'workflows/ergora-training-proposal/instructions.md',
        presets_root / 'workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md',
        presets_root / 'workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/references/stage-quality-and-parity.md',
        presets_root / 'workflows/ergora-measurement-review/instructions.md',
        presets_root / 'agents/ergora-measurement-reviewer/2.0.4/instructions.md',
        presets_root / 'agents/ergora-measurement-reviewer/2.0.4/skills/ergora-measurement-reviewer/SKILL.md',
        presets_root / 'agents/ergora-measurement-reviewer/2.0.4/skills/ergora-measurement-reviewer/references/evidence-contract.md',
    )
    nonexistent_cmd = 'handoff ' + 'import'
    for path in required_files:
        text = path.read_text(encoding='utf-8')
        assert 'proposal-readiness' in text, path
        assert 'measured-adoption' in text, path
        assert 'workflow autopilot handoff export' in text, path
        assert 'workflow autopilot handoff attach-evidence' in text, path
        assert nonexistent_cmd not in text, path
        assert 'proposal ready for authorized execution handoff (not post-execution adoption)' in text, path
        assert 'request-changes' in text, path

    for marker in (
        'Declared workflow review stage: `review_stage: proposal-readiness`',
        'Default review stage: `review_stage: measured-adoption`',
        'NEVER infer or downgrade to `proposal-readiness`',
        'proposal-readiness',
        'measured-adoption',
        'workflow autopilot handoff export',
        'workflow autopilot handoff attach-evidence',
        'proposal ready for authorized execution handoff (not post-execution adoption)',
        'write: []',
        'shell: false',
        'must not by itself cause `request-changes`',
        'kernel-only claims for whole-step speedup must return `request-changes`',
    ):
        assert marker in review_prompt, f'Missing two-stage contract marker in review prompt: {marker}'
    assert nonexistent_cmd not in review_prompt

    # Non-proposal review presets must keep their existing contracts untouched without proposal-readiness semantics.
    for non_proposal_workflow in (
        'ergora-delivery-review',
        'ergora-orthogonal-review',
        'ergora-structure-review',
        'ergora-correctness-review',
        'ergora-test-value-review',
        'ergora-pretraining-review',
        'ergora-posttraining-review',
    ):
        text = (presets_root / 'workflows' / non_proposal_workflow / 'instructions.md').read_text(encoding='utf-8')
        assert 'proposal-readiness' not in text, non_proposal_workflow


def test_compiled_measurement_prompts_contrast_proposal_readiness_vs_standalone_fail_closed(tmp_path):
    """Same minimal task without candidate measurements gets explicit proposal-readiness only under ergora-training-proposal."""
    state = State(tmp_path / 'contrast-state')
    installed = workflows.install_preset(state, 'training-optimization')
    proposal_ref = installed['root']
    measure_ref = next(item for item in installed['workflows'] if item['id'] == 'ergora-measurement-review')
    assert proposal_ref['version'] == '4.2.19'
    assert measure_ref['version'] == '2.0.4'

    proposal_def = workflows.get(state, proposal_ref['id'], proposal_ref['version'])['definition']
    measure_def = workflows.get(state, measure_ref['id'], measure_ref['version'])['definition']
    proposal_grant = {'schema_version': 1, 'permissions': proposal_def['permissions'], 'limits': proposal_def['limits']}
    measure_grant = {'schema_version': 1, 'permissions': measure_def['permissions'], 'limits': measure_def['limits']}

    proposal_manifest = workflows.prepare_manifest(
        state.root, proposal_ref['id'], proposal_ref['version'], proposal_grant, tmp_path / 'proposal-manifest'
    )
    standalone_manifest = workflows.prepare_manifest(
        state.root, measure_ref['id'], measure_ref['version'], measure_grant, tmp_path / 'standalone-manifest'
    )
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')

    minimal_task = b'Review the supplied optimization candidate. No post-execution candidate measurements are attached.'
    proposal_input = workflows.prepare_input_from_manifest(
        Path(proposal_manifest['path']),
        'root/measurement/review',
        minimal_task,
        tmp_path / 'proposal-review-input',
        1_000_000,
    )
    standalone_input = workflows.prepare_input_from_manifest(
        Path(standalone_manifest['path']),
        'root/review',
        minimal_task,
        tmp_path / 'standalone-review-input',
        1_000_000,
    )

    proposal_inspected = workflows.inspect_input(Path(proposal_input['path']), material=True)
    standalone_inspected = workflows.inspect_input(Path(standalone_input['path']), material=True)
    proposal_prompt = proposal_inspected['prompt']
    standalone_prompt = standalone_inspected['prompt']

    assert minimal_task.decode() in proposal_prompt
    assert minimal_task.decode() in standalone_prompt

    # Both prompts are read-only and carry the fail-closed measurement-reviewer contract.
    nonexistent_cmd = 'handoff ' + 'import'
    for prompt in (proposal_prompt, standalone_prompt):
        assert 'Default review stage: `review_stage: measured-adoption`.' in prompt
        assert 'NEVER infer or downgrade to `proposal-readiness` merely because this review runs read-only' in prompt
        assert 'workflow autopilot handoff attach-evidence' in prompt
        assert nonexistent_cmd not in prompt

    # Only (A) ergora-training-proposal's root/measurement/review inherits the explicit proposal-readiness declaration.
    proposal_declaration = 'Declared workflow review stage: `review_stage: proposal-readiness`'
    assert proposal_declaration in proposal_prompt
    assert proposal_declaration not in standalone_prompt
    assert 'ergora-bottleneck-optimization' in proposal_prompt
    assert 'ergora-bottleneck-optimization' not in standalone_prompt

    # Verify structural ancestry matches: standalone root/review has no training-proposal ancestor.
    proposal_leaf = next(
        item for item in proposal_inspected['composition']['instances'] if item['path'] == 'root/measurement/review'
    )
    standalone_leaf = next(
        item for item in standalone_inspected['composition']['instances'] if item['path'] == 'root/review'
    )
    assert proposal_leaf['permissions'] == standalone_leaf['permissions']
    assert not proposal_leaf['permissions']['write'] and not proposal_leaf['permissions']['shell']
    proposal_sources = {
        src['definition']['id']
        for res in proposal_leaf['resources']
        for src in res['sources']
    }
    standalone_sources = {
        src['definition']['id']
        for res in standalone_leaf['resources']
        for src in res['sources']
    }
    assert 'ergora-training-proposal' in proposal_sources
    assert 'ergora-training-proposal' not in standalone_sources
    assert standalone_sources == {'ergora-measurement-review', 'ergora-measurement-reviewer'}


def test_training_analysis_leaves_enforce_non_colliding_hypothesis_namespaces(tmp_path):
    """Parallel analysis leaves mandate P1..Pn vs D1..Dn prefixes with full producer leaf paths, preserved downstream."""
    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    state = State(tmp_path / 'namespace-state')
    installed = workflows.install_preset(state, 'training-optimization')
    root_ref = installed['root']
    definition = workflows.get(state, root_ref['id'], root_ref['version'])['definition']
    grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
    manifest = workflows.prepare_manifest(state.root, root_ref['id'], root_ref['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')

    prompts = {}
    for leaf_path in (
        'root/analysis/profile',
        'root/analysis/design',
        'root/kernel/assess',
        'root/measurement/review',
    ):
        prepared = workflows.prepare_input_from_manifest(
            Path(manifest['path']),
            leaf_path,
            b'Original workload and complete predecessor outputs.',
            tmp_path / leaf_path.replace('/', '-'),
            1_000_000,
        )
        prompts[leaf_path] = workflows.inspect_input(Path(prepared['path']), material=True)['prompt']

    for marker in ('`P1`', '`P2`', 'H1..Hn', 'root/analysis/profile', 'analysis/profile'):
        assert marker in prompts['root/analysis/profile']
        assert marker in (presets_root / 'agents/ergora-performance-analyst/instructions.md').read_text(encoding='utf-8')
        assert marker in (
            presets_root / 'agents/ergora-performance-analyst/skills/ergora-performance-analyst/SKILL.md'
        ).read_text(encoding='utf-8')

    for marker in ('`D1`', '`D2`', 'H1..Hn', 'root/analysis/design', 'analysis/design'):
        assert marker in prompts['root/analysis/design']
        assert marker in (presets_root / 'agents/ergora-experiment-designer/2.1.3/instructions.md').read_text(encoding='utf-8')
        assert marker in (
            presets_root / 'agents/ergora-experiment-designer/2.1.3/skills/ergora-experiment-designer/SKILL.md'
        ).read_text(encoding='utf-8')

    analysis_instructions = (presets_root / 'workflows/ergora-training-analysis/instructions.md').read_text(encoding='utf-8')
    for marker in ('`P1`', '`P2`', '`D1`', '`D2`', 'H1..Hn', 'root/analysis/profile', 'root/analysis/design'):
        assert marker in analysis_instructions

    for downstream in ('root/kernel/assess', 'root/measurement/review'):
        for marker in ('P1..Pn', 'D1..Dn', 'root/analysis/profile', 'root/analysis/design'):
            assert marker in prompts[downstream], (downstream, marker)


def test_training_proposal_v4_2_19_coexists_with_prior_v4_2_18_published_chain(tmp_path):
    """Upgrading over a prior 4.2.18 / 2.0.3 / 2.2.4 chain keeps every previous version intact with zero digest collision."""
    import hashlib

    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    state = State(tmp_path / 'coexist-state')
    seed = tmp_path / 'seed-4-2-18'

    for name in ('ergora-training-flow-analyst', 'ergora-kernel-designer'):
        agent_definitions.import_bundle(state, presets_root / 'agents' / name)
    for name in ('ergora-training-flow-map', 'ergora-kernel-assessment'):
        workflows.import_bundle(state, presets_root / 'workflows' / name)

    def _seed_prior_agent(name: str, prev_ver: str, current_version: str = '') -> dict:
        dst = seed / 'agents' / name
        shutil.copytree(presets_root / 'agents' / name / current_version, dst)
        instr = dst / 'instructions.md'
        instr.write_text(f'Prior published {name}@{prev_ver} instructions.\n', encoding='utf-8')
        doc = json.loads((dst / 'agent.json').read_text(encoding='utf-8'))
        doc['version'] = prev_ver
        for resource in doc['resources']:
            if resource['path'] == 'instructions.md':
                resource['sha256'] = hashlib.sha256(instr.read_bytes()).hexdigest()
        (dst / 'agent.json').write_text(json.dumps(doc, indent=2) + '\n', encoding='utf-8')
        return agent_definitions.import_bundle(state, dst)

    prev_designer = _seed_prior_agent('ergora-experiment-designer', '2.1.2', '2.1.3')
    prev_analyst = _seed_prior_agent('ergora-performance-analyst', '2.3.1')
    prev_reviewer = _seed_prior_agent('ergora-measurement-reviewer', '2.0.3', '2.0.4')

    def _seed_prior_workflow(name: str, prev_ver: str, ref_updates: dict[str, dict]) -> dict:
        dst = seed / 'workflows' / name
        shutil.copytree(presets_root / 'workflows' / name, dst)
        instr = dst / 'instructions.md'
        instr.write_text(f'Prior published {name}@{prev_ver} instructions.\n', encoding='utf-8')
        doc = json.loads((dst / 'workflow.json').read_text(encoding='utf-8'))
        doc['version'] = prev_ver
        for resource in doc['resources']:
            if resource['path'] == 'instructions.md':
                resource['sha256'] = hashlib.sha256(instr.read_bytes()).hexdigest()
        for node in doc['nodes']:
            if node['id'] in ref_updates:
                node['ref'] = ref_updates[node['id']]
        (dst / 'workflow.json').write_text(json.dumps(doc, indent=2) + '\n', encoding='utf-8')
        return workflows.import_bundle(state, dst)

    prev_analysis = _seed_prior_workflow('ergora-training-analysis', '2.2.4', {
        'design': {'kind': 'agent', 'id': 'ergora-experiment-designer', 'version': '2.1.2', 'digest': prev_designer['digest']},
        'profile': {'kind': 'agent', 'id': 'ergora-performance-analyst', 'version': '2.3.1', 'digest': prev_analyst['digest']},
    })
    prev_measure = _seed_prior_workflow('ergora-measurement-review', '2.0.3', {
        'review': {'kind': 'agent', 'id': 'ergora-measurement-reviewer', 'version': '2.0.3', 'digest': prev_reviewer['digest']},
    })
    prev_root = _seed_prior_workflow('ergora-training-proposal', '4.2.18', {
        'analysis': {'kind': 'workflow', 'id': 'ergora-training-analysis', 'version': '2.2.4', 'digest': prev_analysis['digest']},
        'measurement': {'kind': 'workflow', 'id': 'ergora-measurement-review', 'version': '2.0.3', 'digest': prev_measure['digest']},
    })

    upgraded = workflows.install_preset(state, 'training-optimization')
    assert upgraded['root']['version'] == '4.2.19'

    wf_pairs = (
        ('ergora-training-proposal', '4.2.18', '4.2.19', prev_root['digest']),
        ('ergora-training-analysis', '2.2.4', '2.2.5', prev_analysis['digest']),
        ('ergora-measurement-review', '2.0.3', '2.0.4', prev_measure['digest']),
    )
    for wf_id, old_ver, new_ver, old_digest in wf_pairs:
        old_doc = workflows.get(state, wf_id, old_ver)
        new_doc = workflows.get(state, wf_id, new_ver)
        assert old_doc['digest'] == old_digest
        assert new_doc['digest'] != old_doc['digest']

    agent_pairs = (
        ('ergora-experiment-designer', '2.1.2', '2.1.3', prev_designer['digest']),
        ('ergora-performance-analyst', '2.3.1', '2.3.2', prev_analyst['digest']),
        ('ergora-measurement-reviewer', '2.0.3', '2.0.4', prev_reviewer['digest']),
    )
    for agent_id, old_ver, new_ver, old_digest in agent_pairs:
        old_doc = agent_definitions.get(state, agent_id, old_ver)
        new_doc = agent_definitions.get(state, agent_id, new_ver)
        assert old_doc['digest'] == old_digest
        assert new_doc['digest'] != old_doc['digest']

    assert agent_definitions.verify_store(state.root) >= 8
    assert workflows.verify_store(state.root) >= 8


def test_training_optimization_specialists_compiles_seven_leaf_four_stage_dag_and_low_review_base(tmp_path):
    """Specialist preset installs cleanly beside 4.2.19, compiles exact 7 leaves, and keeps review base well below 190 KB."""
    from ergora.autopilot import _scheduler

    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    state = State(tmp_path / 'specialists-state')

    # Coexistence with existing 5-leaf training-optimization@4.2.19 must keep original digests untouched.
    base_installed = workflows.install_preset(state, 'training-optimization')
    assert base_installed['root']['version'] == '4.2.19'
    installed = workflows.install_preset(state, 'training-optimization-specialists')
    assert installed == workflows.install_preset(state, 'training-optimization-specialists')
    assert installed['execution_authorized'] is False
    assert installed['root']['id'] == 'ergora-training-specialist-proposal'
    assert installed['root']['version'] == '1.0.2'
    assert workflows.install_preset(state, 'training-optimization') == base_installed

    # Compact byte-budget checks on new specialist agents and workflow instructions.
    new_agents = (
        'ergora-runtime-probe-analyst',
        'ergora-domain-kernels-compile-analyst',
        'ergora-domain-moe-comm-analyst',
        'ergora-domain-parallel-memory-analyst',
        'ergora-domain-pipeline-schedule-analyst',
    )
    for agent_id in new_agents:
        instr_size = (presets_root / 'agents' / agent_id / 'instructions.md').stat().st_size
        skill_size = (presets_root / 'agents' / agent_id / 'skills' / agent_id / 'SKILL.md').stat().st_size
        assert 2400 <= instr_size + skill_size <= 3584, (agent_id, instr_size, skill_size)
    assert (presets_root / 'workflows/ergora-specialist-design/1.0.1/instructions.md').stat().st_size <= 1228
    assert (presets_root / 'workflows/ergora-specialist-measurement-review/1.0.2/instructions.md').stat().st_size <= 1600
    assert (presets_root / 'workflows/ergora-training-specialist-proposal/1.0.2/instructions.md').stat().st_size <= 4096

    definition = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
    manifest = workflows.prepare_manifest(state.root, definition['id'], definition['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')

    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    extracted = _scheduler.extract_leaves(graph)
    expected_leaves = [
        ('root/probe/inventory', 'ergora-runtime-probe-analyst', '1.0.0', 'performance-analyst', []),
        ('root/specialists/kernels-compile', 'ergora-domain-kernels-compile-analyst', '1.0.0', 'kernel-tuner', ['root/probe/inventory']),
        ('root/specialists/moe-comm', 'ergora-domain-moe-comm-analyst', '1.0.0', 'performance-analyst', ['root/probe/inventory']),
        ('root/specialists/parallel-memory', 'ergora-domain-parallel-memory-analyst', '1.0.0', 'performance-analyst', ['root/probe/inventory']),
        ('root/specialists/pipeline-schedule', 'ergora-domain-pipeline-schedule-analyst', '1.0.0', 'performance-analyst', ['root/probe/inventory']),
        (
            'root/design/synthesize',
            'ergora-experiment-designer',
            '2.1.4',
            'experiment-planner',
            [
                'root/probe/inventory',
                'root/specialists/kernels-compile',
                'root/specialists/moe-comm',
                'root/specialists/parallel-memory',
                'root/specialists/pipeline-schedule',
            ],
        ),
        (
            'root/measurement/review',
            'ergora-measurement-reviewer',
            '2.0.5',
            'reviewer',
            [
                'root/probe/inventory',
                'root/specialists/kernels-compile',
                'root/specialists/moe-comm',
                'root/specialists/parallel-memory',
                'root/specialists/pipeline-schedule',
                'root/design/synthesize',
            ],
        ),
    ]
    assert [
        (item['path'], item['ref']['id'], item['ref']['version'], item['role'], item['depends_on'])
        for item in extracted
    ] == expected_leaves

    instances_by_path = {item['path']: item for item in graph['instances'] if item['kind'] == 'agent'}
    expected_gemini = {'tool': 'antigravity-cli', 'model': 'gemini-4-neon-xhigh', 'effort': 'xhigh'}
    for path, leaf in instances_by_path.items():
        assert not leaf['permissions']['write'] and not leaf['permissions']['shell'] and not leaf['permissions']['network']
        if path in ('root/design/synthesize', 'root/measurement/review'):
            assert leaf['backend_request'] == leaf['invocation_minimum'] == expected_gemini
        else:
            floor = 'high' if path == 'root/probe/inventory' else 'max'
            assert leaf['backend_request'] == {'tool': 'codex', 'model': 'gpt-6.2-sol', 'reasoning_effort': floor}
            assert leaf['invocation_minimum'] == {'model': 'gpt-6.2-sol', 'reasoning_effort': floor}
    assert instances_by_path['root/measurement/review']['review_requirement'] == 'required'

    # Base compiled prompt bytes at root/measurement/review must remain compact (<= 30 KB, far below 190 KB D36 gate).
    review_doc, review_bytes = workflows.compile_input(graph, 'root/measurement/review', b'Minimal proposal task.', 190_000)
    assert review_doc['prompt_bytes'] <= 30_000
    review_prompt = review_bytes.decode('utf-8')
    for marker in (
        'Declared workflow review stage: `review_stage: proposal-readiness`',
        'review_stage: measured-adoption',
        'proposal ready for authorized execution handoff (not post-execution adoption)',
        'workflow autopilot handoff export',
        'workflow autopilot handoff attach-evidence',
        'process-set PSS/shared-page + cgroup',
        'UNKNOWN',
        'operator_attestation',
        'requested vs effective',
        'earliest candidate error',
        'file::Symbol',
        'producer leaf/run/round + local ID',
        'R/F/K/C/P/S/D',
        'M1..Mn',
        'model-verification',
        'cluster-resiliency',
        'checkpoint save/resume',
        'rank-drop/recovery',
    ):
        assert marker in review_prompt, f'Missing specialist review marker: {marker}'

    _, design_bytes = workflows.compile_input(graph, 'root/design/synthesize', b'Minimal proposal task.', 190_000)
    design_prompt = design_bytes.decode('utf-8')
    for marker in (
        'advisory_blocker_handoffs',
        'authority_effect: "none"',
        'supervisor_rationale',
        'runtime_overlay_or_wheel',
        'cache_state',
        'Rung 4 checkpoint save/restore',
        'zero-legacy',
        'file::Symbol',
    ):
        assert marker in design_prompt, f'Missing specialist design marker: {marker}'


def test_preset_root_coverage_rejects_ambiguous_and_invalid_references(monkeypatch):
    name = "training-optimization-specialists"
    original = workflows.presets_by_id()[name]
    root = original["root"]
    catalog = {name: original}
    copied = workflows.preset_coverage_for_root(root, preset_id=name, catalog=catalog)
    assert copied is not None
    copied["canonical_directions"].clear()
    assert original["coverage"]["canonical_directions"]

    for changed in ({**root, "digest": None}, {**root, "kind": "agent"}, {"id": root["id"]}):
        with pytest.raises(ValueError):
            workflows.preset_coverage_for_root(changed, catalog=catalog)
    with pytest.raises(ValueError, match="Preset ID"):
        workflows.preset_coverage_for_root(root, preset_id="", catalog=catalog)
    with pytest.raises(ValueError, match="differs from"):
        workflows.preset_coverage_for_root({**root, "digest": "0" * 64}, preset_id=name, catalog=catalog)

    alias = {**original, "id": "another-preset"}
    with pytest.raises(ValueError, match="Multiple presets"):
        workflows.preset_coverage_for_root(root, catalog={**catalog, alias["id"]: alias})
    monkeypatch.setattr(workflows, "presets", lambda: [original, original])
    with pytest.raises(ValueError, match="duplicate preset IDs"):
        workflows.presets_by_id()


def test_historical_preset_coverage_resolves_each_frozen_root(monkeypatch):
    name = "training-optimization-specialists"
    shipped = workflows._preset_catalog()
    history = shipped[name]["historical_coverage"]
    catalog = workflows.presets_by_id()
    current = catalog[name]
    first, second = history
    assert [entry["root"]["version"] for entry in history] == ["1.0.0", "1.0.1"]
    # Give the two historical roots distinct valid coverage to exercise root-specific lookup.
    second["coverage"]["min_specialists"] = 2
    second["coverage_sha256"] = canonical_sha256(second["coverage"])
    monkeypatch.setattr(workflows, "_preset_catalog", lambda: shipped)
    history.append({"root": current["root"], "coverage": current["coverage"],
                    "coverage_sha256": canonical_sha256(current["coverage"])})
    with pytest.raises(ValueError, match="declares a current workflow root as historical"):
        workflows.presets()
    with pytest.raises(ValueError, match="declares a current workflow root as historical"):
        workflows.preset_coverage_for_root(current["root"], preset_id=name, catalog=catalog, include_historical=True)
    history.pop()
    for entry, minimum in ((first, 1), (second, 2)):
        root = entry["root"]
        coverage = workflows.preset_coverage_for_root(root, catalog=catalog, include_historical=True)
        assert coverage is not None and coverage["min_specialists"] == minimum
        coverage["min_specialists"] = 0
        assert entry["coverage"]["min_specialists"] == minimum
        with pytest.raises(ValueError, match="differs from the frozen workflow root"):
            workflows.preset_coverage_for_root(root, preset_id=name, catalog=catalog)

    assert workflows.preset_coverage_for_root(current["root"], preset_id=name, catalog=catalog) == current["coverage"]
    first["coverage"]["min_specialists"] = 2
    with pytest.raises(ValueError, match="coverage differs from the historical binding"):
        workflows.preset_coverage_for_root(second["root"], preset_id=name, catalog=catalog, include_historical=True)
    first["coverage"]["min_specialists"] = 1
    history.append(deepcopy(second))
    with pytest.raises(ValueError, match="multiple coverage bindings"):
        workflows.preset_coverage_for_root(second["root"], preset_id=name, catalog=catalog, include_historical=True)


def test_presets_reject_current_root_archived_under_another_preset(monkeypatch):
    current_name = "training-optimization-specialists"
    archived_name = "training-optimization"
    shipped = workflows._preset_catalog()
    catalog = workflows.presets_by_id()
    current = catalog[current_name]
    shipped[archived_name]["historical_coverage"] = [{
        "root": current["root"], "coverage": current["coverage"],
        "coverage_sha256": canonical_sha256(current["coverage"]),
    }]
    monkeypatch.setattr(workflows, "_preset_catalog", lambda: shipped)
    with pytest.raises(ValueError, match="declares a current workflow root as historical"):
        workflows.presets()
    with pytest.raises(ValueError, match="declares a current workflow root as historical"):
        workflows.preset_coverage_for_root(
            current["root"], preset_id=archived_name, catalog=catalog, include_historical=True,
        )

    shipped[archived_name]["historical_coverage"] = deepcopy(shipped[current_name]["historical_coverage"])
    with pytest.raises(ValueError, match="Multiple presets declare coverage for the same historical workflow root"):
        workflows.presets()


@pytest.mark.parametrize("history", [None, [], "invalid"], ids=["null", "empty", "wrong-type"])
def test_preset_catalog_rejects_invalid_history_declarations(monkeypatch, history):
    shipped = workflows._preset_catalog()
    shipped["training-optimization-specialists"]["historical_coverage"] = history
    monkeypatch.setattr(workflows, "_preset_catalog", lambda: shipped)
    with pytest.raises(ValueError, match="nonempty list of bindings"):
        workflows.presets()


def test_preset_catalog_verifies_historical_digest_before_listing_current_roots(monkeypatch):
    shipped = workflows._preset_catalog()
    binding = shipped["training-optimization-specialists"]["historical_coverage"][0]
    binding["coverage"]["min_specialists"] = 2
    monkeypatch.setattr(workflows, "_preset_catalog", lambda: shipped)
    with pytest.raises(ValueError, match="coverage differs from the historical binding"):
        workflows.presets()


@pytest.mark.parametrize("scenario", ["bad sibling digest", "versioned root outside selection", "invalid selector"])
def test_partial_preset_lookup_validates_the_bundled_archive(monkeypatch, scenario):
    name = "training-optimization"
    catalog = workflows.presets_by_id()
    shipped = workflows._preset_catalog()
    sibling = shipped[_SPECIALIST_PRESET]
    binding = sibling["historical_coverage"][0]
    if scenario == "bad sibling digest":
        binding["coverage_sha256"] = "0" * 64
        expected = "coverage differs from the historical binding"
    elif scenario == "versioned root outside selection":
        binding["root"] = catalog[_SPECIALIST_PRESET]["root"]
        expected = "declares a current workflow root as historical"
    else:
        sibling["root"] = "ergora-training-specialist-proposal@../1.0.2"
        expected = "Bundled preset workflow selector"
    monkeypatch.setattr(workflows, "_preset_catalog", lambda: shipped)
    with pytest.raises(ValueError, match=expected):
        workflows.preset_coverage_for_root(
            catalog[name]["root"], preset_id=name, catalog={name: catalog[name]}, include_historical=True,
        )


def test_preset_listing_resolves_an_explicit_starter_version(monkeypatch):
    shipped = workflows._preset_catalog()
    shipped[_SPECIALIST_PRESET]['starter_root'] = 'ergora-specialist-design@1.0.1'
    monkeypatch.setattr(workflows, '_preset_catalog', lambda: shipped)

    starter = workflows.presets_by_id()[_SPECIALIST_PRESET]['starter']
    source = _PRESETS_ROOT / 'workflows/ergora-specialist-design/1.0.1'
    assert starter['id'] == 'ergora-specialist-design'
    assert starter['version'] == '1.0.1'
    assert starter['digest'] == workflows.inspect_bundle(source)['digest']


@pytest.mark.parametrize(('field', 'selectors', 'message'), [
    ('agents', ['../ergora-experiment-designer'], 'canonical lowercase kebab identifier'),
    ('agents', ['ergora-experiment-designer@'], 'valid semantic version'),
    ('agents', ['ergora-experiment-designer@2.1.4@2.1.3'], 'valid semantic version'),
    ('workflows', ['ergora-specialist-design@..\\1.0.1'], 'valid semantic version'),
    ('agents', ['ergora-experiment-designer@2.1.4'] * 2, 'duplicate Bundled preset agent selector'),
    ('workflows', ['ergora-specialist-design@1.0.1'] * 2, 'duplicate Bundled preset workflow selector'),
    ('root', '../ergora-training-specialist-proposal@1.0.2', 'canonical lowercase kebab identifier'),
])
def test_preset_catalog_rejects_invalid_or_duplicate_selectors(tmp_path, monkeypatch, field, selectors, message):
    shipped = workflows._preset_catalog()
    shipped[_SPECIALIST_PRESET][field] = selectors
    monkeypatch.setattr(workflows, '_preset_catalog', lambda: shipped)
    state = State(tmp_path / 'state')

    with pytest.raises(ValueError, match=message):
        workflows.presets()
    with pytest.raises(ValueError, match=message):
        workflows.install_preset(state, _SPECIALIST_PRESET)
    assert not (state.root / 'agent-definitions').exists()
    assert not (state.root / 'workflow-definitions').exists()


@pytest.mark.parametrize(('slot', 'message'), [
    ('ergora-experiment-designer@2.1.5', 'differs from the bundle manifest'),
    ('different-agent@2.1.4', 'differs from the bundle manifest'),
    ('different-agent', 'differs from the bundle manifest'),
    ('ergora-experiment-designer@2.1.4', 'mixes flat and versioned bundles'),
    ('ergora-experiment-designer', 'mixes flat and versioned bundles'),
])
def test_preset_catalog_checks_manifest_identity_and_bundle_layout(tmp_path, monkeypatch, slot, message):
    shipped = workflows._preset_catalog()
    agent_dir = 'agents/ergora-experiment-designer'
    source = _PRESETS_ROOT / agent_dir / '2.1.4'
    shutil.copytree(source, tmp_path / 'agents' / slot.replace('@', '/'))
    if message.startswith('mixes'):
        other = agent_dir if '@' in slot else f'{agent_dir}/2.1.4'
        shutil.copytree(source, tmp_path / other, dirs_exist_ok=True)
    entry = {'description': 'Fixture', 'runtime': 'proposal-leaves', 'agents': [slot]}
    monkeypatch.setattr(workflows, '_PRESETS', tmp_path)
    monkeypatch.setattr(workflows, '_preset_catalog', lambda: {'fixture': {**shipped[_SPECIALIST_PRESET], **entry}})
    state = State(tmp_path / 'state')

    with pytest.raises(ValueError, match=message):
        workflows.presets()
    with pytest.raises(ValueError, match=message):
        workflows.install_preset(state, 'fixture')
    assert not (state.root / 'agent-definitions').exists()


def test_legacy_optimization_and_engineering_presets_keep_original_root_and_coverage_pins():
    listed = workflows.presets_by_id()
    directions = listed['training-optimization']['coverage']['canonical_directions']
    assert len(directions) == 19
    names = ['training-optimization', 'engineering-review', *(f'optimization-{direction}' for direction in directions)]
    pins = {name: {key: listed[name][key] for key in ('root', 'coverage') if key in listed[name]} for name in names}
    root_id = 'ergora-training-specialist-proposal'
    version, digest = _FROZEN_SPECIALIST_BUNDLES['workflow', root_id]
    root = {'kind': 'workflow', 'id': root_id, 'version': version, 'digest': digest}
    pins[_SPECIALIST_PRESET] = {'root': root, 'coverage': workflows.preset_coverage_for_root(
        root, preset_id=_SPECIALIST_PRESET, catalog=listed, include_historical=True,
    )}
    assert canonical_sha256(pins) == '4654df94d7c1322976f4b7fd3eddf5468c4ec723fc8a15e2121e2e7630fccaa9'


def _freeze_specialist_inputs(state: State, root: dict, destination: Path) -> list[dict]:
    definition = workflows.get(state, root['id'], root['version'])['definition']
    grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, destination / 'manifest')
    source = Path(manifest['path'])
    graph = workflows.inspect_manifest(source, material=True)['composition']
    paths = [item['path'] for item in graph['instances'] if item['kind'] == 'agent']
    assert len(paths) == 7
    return [workflows.prepare_input_from_manifest(source, path, b'Original workload and predecessor outputs.',
            destination / path.replace('/', '-'), 30_000, manifest_digest=manifest['digest']) for path in paths]


@pytest.mark.parametrize('order', [
    ('training-optimization', _SPECIALIST_PRESET),
    (_SPECIALIST_PRESET, 'training-optimization'),
])
def test_training_presets_cold_install_and_verify_side_by_side(tmp_path, registration, supported_headless_preflight, order):
    state, project = registration
    registrations.register(state, project, 0)
    installed = {name: workflows.install_preset(state, name) for name in order}
    versions = {
        'training-optimization': ('2.1.3', '2.0.4'),
        _SPECIALIST_PRESET: ('2.1.4', '2.0.5'),
    }
    for name, receipt in installed.items():
        assert receipt['execution_authorized'] is False
        agents = {ref['id']: ref for ref in receipt['agents']}
        identities = ('ergora-experiment-designer', 'ergora-measurement-reviewer')
        for identity, version in zip(identities, versions[name], strict=True):
            assert agents[identity]['version'] == version
            assert agent_definitions.get(state, identity, version)['digest'] == agents[identity]['digest']
    assert {name: workflows.install_preset(state, name) for name in order} == installed

    root = installed[_SPECIALIST_PRESET]['root']
    assert root['version'] == '1.0.2'
    packages = _freeze_specialist_inputs(state, root, tmp_path / 'inputs')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')
    for package in packages:
        admission = agent_runs.check_input(state, project['id'], Path(package['path']),
            input_digest=package['digest'], mode='text-only')
        assert admission['input_request']['root'] == root
        assert all(item['code'] != 'text_only_unreadable_skill_attachments' for item in admission.get('diagnostics', []))


def test_historical_specialist_bundle_digests():
    for (kind, identity), (version, digest) in _FROZEN_SPECIALIST_BUNDLES.items():
        directory = _PRESETS_ROOT / f'{kind}s' / identity / version
        owner = agent_definitions if kind == 'agent' else workflows
        assert owner.inspect_bundle(directory)['digest'] == digest


def test_preset_coverage_contract_matches_compiled_graphs_and_returns_defensive_copies(tmp_path):
    """workflows.presets() and preset_coverage() expose validated coverage matching compiled graphs and all 19 directions."""
    from ergora.autopilot import _scheduler

    listed = workflows.presets()
    by_id = {item['id']: item for item in listed}
    assert sorted(pid for pid, item in by_id.items() if 'coverage' in item) == [
        'training-optimization',
        _SPECIALIST_PRESET,
    ]
    assert workflows.preset_coverage('large-change') is None
    assert workflows.preset_coverage('engineering-review') is None
    assert workflows.preset_coverage('unknown-preset-id') is None

    # Defensive copy guarantee.
    cov_copy = workflows.preset_coverage('training-optimization-specialists')
    assert cov_copy is not None
    assert cov_copy == by_id['training-optimization-specialists']['coverage']
    cov_copy['canonical_directions'].append('mutated')
    assert 'mutated' not in workflows.preset_coverage('training-optimization-specialists')['canonical_directions']

    # Canonical 19 directions match the 19 optimization-* presets exactly.
    opt_directions = sorted(
        pid.removeprefix('optimization-')
        for pid in by_id
        if pid.startswith('optimization-') and not pid.startswith('optimization-report')
    )
    assert len(opt_directions) == 19
    for pid in ('training-optimization', _SPECIALIST_PRESET):
        assert by_id[pid]['coverage']['canonical_directions'] == opt_directions

    # Cross-verify declared coverage leaves & depends_on against actual compiled graphs.
    state = State(tmp_path / 'coverage-state')
    for pid in ('training-optimization', _SPECIALIST_PRESET):
        installed = workflows.install_preset(state, pid)
        definition = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
        grant = {'schema_version': 1, 'permissions': definition['permissions'], 'limits': definition['limits']}
        graph = workflows.preview(state.root, definition['id'], definition['version'], grant)
        actual_by_path = {
            leaf['path']: (leaf['ref']['id'], leaf['ref']['version'], leaf['role'], leaf['depends_on'])
            for leaf in _scheduler.extract_leaves(graph)
        }
        cov = workflows.preset_coverage(pid)
        assert cov is not None
        declared_by_path = {
            leaf['path']: (leaf['agent_id'], leaf['agent_version'], leaf['role'], leaf['depends_on'])
            for leaf in cov['required_leaves']
        }
        for group in cov['optional_domain_groups'].values():
            assert group['leaf_path'] not in declared_by_path
            declared_by_path[group['leaf_path']] = (
                group['agent_id'],
                group['agent_version'],
                group['role'],
                group['depends_on'],
            )
        assert declared_by_path == actual_by_path

    base_cov = workflows.preset_coverage('training-optimization')
    assert base_cov is not None
    assert base_cov['kind'] == 'generic-base'
    assert base_cov['active_specialist_leaves'] == 0
    assert base_cov['min_specialists'] == 0
    assert base_cov['recommended_preset'] == 'training-optimization-specialists'
    assert base_cov['probe_leaf'] is None
    assert base_cov['optional_domain_groups'] == {}

    spec_cov = workflows.preset_coverage('training-optimization-specialists')
    assert spec_cov is not None
    assert spec_cov['kind'] == 'specialist-fanout'
    assert spec_cov['active_specialist_leaves'] == 4
    assert spec_cov['min_specialists'] == 1
    assert spec_cov['recommended_preset'] is None
    assigned = [
        *spec_cov['probe_leaf']['direction_ids'],
        *(d for grp in spec_cov['optional_domain_groups'].values() for d in grp['direction_ids']),
        *spec_cov['review_leaf']['direction_ids'],
    ]
    assert len(assigned) == 19
    assert sorted(assigned) == opt_directions


def test_validate_preset_coverage_rejects_malformed_declarations():
    """Typed coverage validator rejects bool-as-int, unknown/duplicate/missing directions, bad paths, and graph errors."""
    valid = workflows.preset_coverage('training-optimization-specialists')
    assert valid is not None

    def _check_invalid(mutator, match: str) -> None:
        broken = deepcopy(valid)
        mutator(broken)
        with pytest.raises(ValueError, match=match):
            workflows._validate_preset_coverage(
                'training-optimization-specialists',
                broken,
                known_presets={'training-optimization', 'training-optimization-specialists'},
            )

    _check_invalid(lambda c: c.__setitem__('active_specialist_leaves', True), 'non-negative integer')
    _check_invalid(lambda c: c.__setitem__('min_specialists', True), 'non-negative integer')
    _check_invalid(lambda c: c.__setitem__('kind', 'custom'), 'kind')
    _check_invalid(lambda c: c.__setitem__('active_specialist_leaves', 3), 'must equal optional_domain_groups count')
    _check_invalid(lambda c: c.__setitem__('min_specialists', 0), '1 <= min_specialists')
    _check_invalid(lambda c: c.__setitem__('min_specialists', 5), '1 <= min_specialists')
    _check_invalid(lambda c: c.__setitem__('recommended_preset', 'no-such-preset'), 'unknown preset')
    _check_invalid(lambda c: c.__setitem__('extra_key', 1), 'keys mismatch')
    _check_invalid(lambda c: c.pop('review_leaf'), 'keys mismatch')
    _check_invalid(lambda c: c['canonical_directions'].reverse(), 'sorted')
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm']['direction_ids'].append('unknown-dir'),
        'unknown canonical directions',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm']['direction_ids'].append('kernel'),
        'more than once',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['pipeline-schedule']['direction_ids'].clear(),
        'must be non-empty',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm']['direction_ids'].pop(),
        'does not cover all canonical_directions',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm'].__setitem__('leaf_path', 'specialists/moe-comm'),
        'root-anchored leaf path',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm'].__setitem__('leaf_path', 'root/probe/inventory'),
        'duplicates another declared leaf',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm']['depends_on'].append('root/specialists/moe-comm'),
        'cannot depend on itself',
    )
    _check_invalid(
        lambda c: c['optional_domain_groups']['moe-comm']['depends_on'].append('root/missing/leaf'),
        'undeclared leaf',
    )
    _check_invalid(
        lambda c: c['required_leaves'][0]['depends_on'].append('root/specialists/moe-comm'),
        'cycle',
    )


_SKILL_REFERENCE_LINK = re.compile(r'\[[^\]]*\]\((references/[^)#\s]+)\)')
_SKILL_REFERENCE_READ = re.compile(r'(?i)\bread\s+(?:\[[^\]]+\]\()?references/[a-z0-9._-]+\.md')
_SKILL_LOCAL_LINK = re.compile(r'\[[^\]]*\]\(([^)#\s]+)\)')


def _check_bundle_skill_attachments(directory: Path, manifest: dict, *, legacy: bool) -> frozenset[str]:
    resources = manifest['resources']
    direct = {res['path'] for res in resources if res['kind'] != 'skill'}
    skill_roots = {directory / res['path'] for res in resources if res['kind'] == 'skill'}
    entrypoints = {root / 'SKILL.md' for root in skill_roots}
    files = {path for root in {directory / 'skills', *skill_roots} for path in root.rglob('*') if path.is_file()}
    for skill in sorted(path for path in files if path.name == 'SKILL.md'):
        text = skill.read_text(encoding='utf-8')
        if not legacy:
            assert not _SKILL_REFERENCE_LINK.search(text), skill
            assert not _SKILL_REFERENCE_READ.search(text), skill
        for target in _SKILL_LOCAL_LINK.findall(text):
            if target.startswith(('http://', 'https://')):
                continue
            resolved = (skill.parent / target).resolve()
            assert resolved.is_file(), f'Broken skill attachment link {target} in {skill}'
            if not legacy:
                assert resolved.relative_to(directory.resolve()).as_posix() in direct, (skill, target)
    return frozenset(file.relative_to(directory).as_posix() for file in files - entrypoints) - direct


def test_static_skill_attachment_boundary_governance():
    """Pin unread Skill attachments to the exact frozen bundle versions and paths."""
    allowed_legacy_non_inlined_skill_files: dict[tuple[str, str, str], frozenset[str]] = {
        ('agent', 'ergora-api-contract-author', '2.0.3'): frozenset({'skills/ergora-api-contract-author/references/contract-and-glossary.md'}),
        ('agent', 'ergora-compatibility-validator', '3.0.3'): frozenset({'skills/ergora-compatibility-validator/references/parity-and-pruning.md'}),
        ('agent', 'ergora-correctness-reviewer', '1.0.3'): frozenset({'skills/ergora-correctness-reviewer/references/spec-and-durability.md'}),
        ('agent', 'ergora-dependency-reviewer', '1.0.2'): frozenset({'skills/ergora-dependency-reviewer/references/topology-and-cycles.md'}),
        ('agent', 'ergora-development-preparer', '1.1.3'): frozenset({'skills/ergora-development-preparer/references/design-and-glossary.md'}),
        ('agent', 'ergora-experiment-designer', '2.1.3'): frozenset({'skills/ergora-experiment-designer/references/evidence-contract.md'}),
        ('agent', 'ergora-kernel-designer', '2.2.1'): frozenset({'skills/ergora-kernel-designer/references/evidence-contract.md'}),
        ('agent', 'ergora-measurement-reviewer', '2.0.4'): frozenset({'skills/ergora-measurement-reviewer/references/evidence-contract.md'}),
        ('agent', 'ergora-performance-analyst', '2.3.2'): frozenset(
            {
                'skills/ergora-performance-analyst/references/evidence-contract.md',
                'skills/ergora-performance-diagnosis/references/tool-routes.md',
            }
        ),
        ('agent', 'ergora-resource-lifecycle-reviewer', '1.0.2'): frozenset({'skills/ergora-resource-lifecycle-reviewer/references/locks-and-durability.md'}),
        ('agent', 'ergora-server-implementer', '2.0.3'): frozenset({'skills/ergora-server-implementer/references/durability-and-seams.md'}),
        ('agent', 'ergora-structure-reviewer', '1.0.4'): frozenset({'skills/ergora-structure-reviewer/references/fowler-smells-and-gates.md'}),
        ('agent', 'ergora-test-value-reviewer', '1.0.3'): frozenset({'skills/ergora-test-value-reviewer/references/test-pruning-criteria.md'}),
        ('workflow', 'ergora-training-proposal', '4.2.19'): frozenset(
            {
                'skills/ergora-bottleneck-optimization/references/direction-catalog.md',
                'skills/ergora-bottleneck-optimization/references/stage-quality-and-parity.md',
                'skills/ergora-library-environment-optimization/references/native-harness-preflight.md',
            }
        ),
    }

    observed = {}
    for kind in ('agent', 'workflow'):
        for path in _shipped_manifests(kind):
            manifest = json.loads(path.read_bytes())
            key = (kind, manifest['id'], manifest['version'])
            attachments = _check_bundle_skill_attachments(
                path.parent, manifest, legacy=key in allowed_legacy_non_inlined_skill_files,
            )
            if attachments:
                assert key not in observed, f'Duplicate bundle version: {key}'
                observed[key] = attachments
    assert observed == allowed_legacy_non_inlined_skill_files


def test_attachment_boundary_is_explicit_in_self_contained_skills():
    presets_root = _PRESETS_ROOT
    boundary_declared_skills = (
        presets_root / 'agents/ergora-runtime-probe-analyst/skills/ergora-runtime-probe-analyst',
        presets_root / 'agents/ergora-experiment-designer/2.1.4/skills/ergora-experiment-designer',
        presets_root / 'agents/ergora-measurement-reviewer/2.0.5/skills/ergora-measurement-reviewer',
        presets_root / 'agents/ergora-domain-kernels-compile-analyst/skills/ergora-domain-kernels-compile-analyst',
        presets_root / 'agents/ergora-domain-moe-comm-analyst/skills/ergora-domain-moe-comm-analyst',
        presets_root / 'agents/ergora-domain-parallel-memory-analyst/skills/ergora-domain-parallel-memory-analyst',
        presets_root / 'agents/ergora-domain-pipeline-schedule-analyst/skills/ergora-domain-pipeline-schedule-analyst',
        presets_root / 'agents/ergora-architecture-reviewer/skills/ergora-architecture-reviewer',
        presets_root / 'agents/ergora-code-quality-reviewer/skills/ergora-code-quality-reviewer',
        presets_root / 'agents/ergora-correctness-quality-reviewer/skills/ergora-correctness-quality-reviewer',
        presets_root / 'agents/ergora-test-quality-reviewer/skills/ergora-test-quality-reviewer',
        presets_root / 'agents/ergora-architecture-test-author/skills/ergora-architecture-test-author',
        presets_root / 'agents/ergora-governance-mapper/skills/ergora-governance-mapper',
        presets_root / 'agents/ergora-security-reviewer/skills/ergora-security-reviewer',
        presets_root / 'workflows/ergora-refactoring-template/skills/ergora-codebase-quality',
        presets_root / 'agents/ergora-evidence-report-author/skills/ergora-evidence-report',
        presets_root / 'agents/ergora-optimization-report-author/skills/ergora-evidence-report',
    )
    for skill_dir in boundary_declared_skills:
        text = (skill_dir / 'SKILL.md').read_text(encoding='utf-8')
        assert 'Attachment boundary:' in text and 'text-only' in text, skill_dir

    workflow_ids = {
        'ergora-specialist-probe',
        'ergora-specialist-fanout',
        'ergora-specialist-design',
        'ergora-specialist-measurement-review',
        'ergora-training-specialist-proposal',
        'ergora-orthogonal-review',
    }
    for path in _shipped_manifests('workflow'):
        if path.relative_to(presets_root / 'workflows').parts[0] in workflow_ids:
            instructions = path.with_name('instructions.md').read_text(encoding='utf-8')
            assert not _SKILL_REFERENCE_LINK.search(instructions), path
            assert not _SKILL_REFERENCE_READ.search(instructions), path


def test_compact_specialist_skills_fit_the_original_byte_caps():
    for identity, current_version in (('ergora-experiment-designer', '2.1.4'), ('ergora-measurement-reviewer', '2.0.5')):
        directory = _PRESETS_ROOT / 'agents' / identity
        skill_path = Path('skills') / identity / 'SKILL.md'
        previous_version, _ = _FROZEN_SPECIALIST_BUNDLES['agent', identity]
        assert (directory / current_version / skill_path).stat().st_size <= (
            directory / previous_version / skill_path
        ).stat().st_size


def test_evidence_report_single_source_pilot_and_tier_a_cleanups():
    """2-adopter evidence-report SKILL.md stays byte-identical without byte growth; Tier-A cleanups remove stale ML/backend text."""
    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'
    canonical = presets_root / 'agents/ergora-evidence-report-author/skills/ergora-evidence-report/SKILL.md'
    adopter = presets_root / 'agents/ergora-optimization-report-author/skills/ergora-evidence-report/SKILL.md'
    control = presets_root / 'agents/ergora-optimization-report-concise-author/skills/ergora-evidence-report/SKILL.md'

    canonical_bytes = canonical.read_bytes()
    adopter_bytes = adopter.read_bytes()
    assert canonical_bytes == adopter_bytes
    canonical_manifest = json.loads(
        (presets_root / 'agents/ergora-evidence-report-author/agent.json').read_text(encoding='utf-8')
    )
    adopter_manifest = json.loads(
        (presets_root / 'agents/ergora-optimization-report-author/agent.json').read_text(encoding='utf-8')
    )
    canonical_skill_digest = next(
        res['digest']
        for res in canonical_manifest['resources']
        if res['kind'] == 'skill' and res['path'] == 'skills/ergora-evidence-report'
    )
    adopter_skill_digest = next(
        res['digest']
        for res in adopter_manifest['resources']
        if res['kind'] == 'skill' and res['path'] == 'skills/ergora-evidence-report'
    )
    assert canonical_skill_digest == adopter_skill_digest
    assert len(canonical_bytes) <= 6962
    canonical_text = canonical_bytes.decode('utf-8')
    assert 'Attachment boundary:' in canonical_text and 'text-only' in canonical_text
    assert len(control.read_bytes()) == 6962

    concise_opt = presets_root / 'agents/ergora-optimization-report-concise-author/skills/ergora-optimization-report/SKILL.md'
    concise_bytes = concise_opt.read_bytes()
    assert len(concise_bytes) <= 9025
    concise_text = concise_bytes.decode('utf-8')
    assert 'occupied device-group time (recording exact device type and group size)' in concise_text
    assert 'eight-GPU group time' not in concise_text

    for wf_id, max_bytes in (('ergora-refactoring-delivery', 4980), ('ergora-governance-delivery', 5065)):
        raw = (presets_root / 'workflows' / wf_id / 'instructions.md').read_bytes()
        assert len(raw) <= max_bytes, (wf_id, len(raw))
        text = raw.decode('utf-8')
        assert 'Optimization protects agreed model' not in text, wf_id
        assert 'Defer style or abstraction work' not in text, wf_id

    for wf_id in ('ergora-pretraining-review', 'ergora-posttraining-review'):
        wf_dir = presets_root / 'workflows' / wf_id
        assert not (wf_dir / 'skills/ergora-review-backends').exists(), wf_id
        doc = json.loads((wf_dir / 'workflow.json').read_text(encoding='utf-8'))
        assert doc['version'] == '1.1.10'
        assert all(res['id'] != 'ergora-review-backends-skill' for res in doc['resources'])
        general = next(node for node in doc['nodes'] if node['id'] == 'general')
        assert general['ref']['id'] == 'ergora-delivery-review' and general['ref']['version'] == '1.2.9'
        instr = (wf_dir / 'instructions.md').read_text(encoding='utf-8')
        assert 'Keep the existing domain Skill.' in instr
        assert 'Defer style or abstraction polish' not in instr


def test_engineering_review_orthogonal_compiles_four_parallel_self_contained_leaves(tmp_path):
    """Side-by-side engineering-review-orthogonal preset installs beside ergora-delivery-review@1.2.9 with 4 orthogonal leaves."""
    state = State(tmp_path / 'orthogonal-state')
    legacy = workflows.install_preset(state, 'engineering-review')
    assert legacy['root']['id'] == 'ergora-delivery-review' and legacy['root']['version'] == '1.2.9'

    installed = workflows.install_preset(state, 'engineering-review-orthogonal')
    assert workflows.install_preset(state, 'engineering-review-orthogonal') == installed
    assert installed['runtime'] == 'review-leaves' and installed['execution_authorized'] is False
    assert installed['root']['id'] == 'ergora-orthogonal-review' and installed['root']['version'] == '1.0.1'
    assert workflows.install_preset(state, 'engineering-review') == legacy

    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    assert root['limits']['concurrency'] == 4
    assert root['permissions'] == {'read': ['workspace', 'definitions'], 'write': [], 'shell': False, 'network': []}
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')

    graph = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    dag = ReviewDAG(graph, 'root')
    expected_leaves = {
        'root/architecture': (
            'ergora-architecture-reviewer',
            ('1 -> 2 -> N', 'Single write-ownership', 'code-quality'),
            ('all([])', 'mutable display projections', 'redundant, unreachable, or asymmetric defensive guards'),
        ),
        'root/code-quality': (
            'ergora-code-quality-reviewer',
            (
                'Duplication & Guard Proportionality:',
                'subtraction checklist',
                'redundant, unreachable, or asymmetric defensive guards',
            ),
            ('all([])', 'mutable display projections', 'recompute verdicts from frozen artifacts'),
        ),
        'root/correctness': (
            'ergora-correctness-quality-reviewer',
            ('O_NOFOLLOW', 'all([])', 'recompute verdicts from frozen artifacts', 'collected 0', 'request-changes'),
            ('redundant, unreachable, or asymmetric defensive guards', 'negative regression tests proving empty-set'),
        ),
        'root/test-quality': (
            'ergora-test-quality-reviewer',
            (
                'git index 120000',
                'CRLF/LF',
                'collected 0',
                'all([])',
                'negative regression tests proving empty-set',
                'tampered display projections',
            ),
            ('redundant, unreachable, or asymmetric defensive guards', 'recompute verdicts from frozen artifacts'),
        ),
    }
    assert set(dag.members) == set(expected_leaves)
    for path, (agent_id, markers, forbidden) in expected_leaves.items():
        leaf = dag.members[path]
        assert leaf['ref']['id'] == agent_id and leaf['ref']['version'] == '1.0.0'
        assert leaf['role'] == 'reviewer' and leaf['review_requirement'] == 'required'
        assert leaf['backend_request'] == {'tool': 'codex', 'model': 'gpt-6.2-sol', 'reasoning_effort': 'high'}
        assert leaf['invocation_minimum'] == {'model': 'gpt-6.2-sol', 'reasoning_effort': 'high'}
        assert not leaf['permissions']['write'] and not leaf['permissions']['shell'] and not leaf['permissions']['network']
        prepared = workflows.prepare_input_from_manifest(
            Path(manifest['path']),
            path,
            b'Review the exact candidate diff, callers, and verification evidence.',
            tmp_path / path.replace('/', '-'),
            200_000,
        )
        prompt = workflows.inspect_input(Path(prepared['path']), material=True)['prompt']
        assert 'Attachment boundary:' in prompt and 'text-only' in prompt
        for marker in markers:
            assert marker in prompt, (path, marker)
        for disallowed in forbidden:
            assert disallowed not in prompt, (path, disallowed)


def test_low_precision_proposal_pilot_preserves_conditional_proposal_readiness_vs_measured_adoption(tmp_path):
    """Low-precision pilot compiles cleanly in both unmeasured proposal-readiness and explicit measured-adoption modes."""
    project = Path(__file__).resolve().parents[1]
    hypothesis_bytes = (project / 'examples/training/kernel-hypothesis.md').read_bytes()
    state = State(tmp_path / 'low-precision-state')
    installed = workflows.install_preset(state, 'optimization-low-precision')
    assert installed['root']['id'] == 'ergora-opt-low-precision-proposal'
    assert installed['root']['version'] == '1.2.5'

    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    shutil.rmtree(state.root / 'agent-definitions')
    shutil.rmtree(state.root / 'workflow-definitions')

    proposal_input = workflows.prepare_input_from_manifest(
        Path(manifest['path']),
        'root/measurement/review',
        hypothesis_bytes,
        tmp_path / 'proposal-mode',
        200_000,
    )
    measured_task = hypothesis_bytes + (
        b'\n\nExplicit review stage request: review_stage: measured-adoption\n'
        b'Attached post-execution measurement receipt: candidate_sha=abc123.\n'
    )
    measured_input = workflows.prepare_input_from_manifest(
        Path(manifest['path']),
        'root/measurement/review',
        measured_task,
        tmp_path / 'measured-mode',
        200_000,
    )

    proposal_doc = workflows.inspect_input(Path(proposal_input['path']), material=True)
    measured_doc = workflows.inspect_input(Path(measured_input['path']), material=True)
    assert proposal_doc['digest'] != measured_doc['digest']
    assert proposal_doc['prompt'] != measured_doc['prompt']

    for prompt in (proposal_doc['prompt'], measured_doc['prompt']):
        assert 'default to `review_stage: proposal-readiness`' in prompt
        assert 'NEVER downgrade to `proposal-readiness`' in prompt
        assert 'T1..Tn' in prompt and 'producer leaf/run/round + local ID' in prompt
        assert 'analysis-results' in prompt
        assert 'first supply the original task and both complete result envelopes to `kernel`' in prompt
        assert 'then supply the original task, both analyses, and the complete kernel result to `measurement`' in prompt

    assert 'Explicit review stage request: review_stage: measured-adoption' not in proposal_doc['prompt']
    assert 'Explicit review stage request: review_stage: measured-adoption' in measured_doc['prompt']


def test_low_precision_standalone_graph_preserves_original_task_and_envelopes_across_lossy_predecessors(
    tmp_path, monkeypatch
):
    """Standalone graph port resolution keeps original task and upstream envelopes even if predecessors omit them."""
    import threading

    import ergora.agents.graphs as graphs
    import ergora.configuration.projects as projects
    from ergora.autopilot import _scheduler
    from ergora.runtime import processes

    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
    state = State(tmp_path / 'low-precision-graph-state')
    projects.create(state, 'demo', repo)

    installed = workflows.install_preset(state, 'optimization-low-precision')
    assert installed['root']['id'] == 'ergora-opt-low-precision-proposal'
    assert installed['root']['version'] == '1.2.5'
    assert workflows.presets_by_id()['optimization-low-precision']['root'] == installed['root']

    root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
    grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
    preview = workflows.preview(state.root, root['id'], root['version'], grant)
    manifest = workflows.prepare_manifest(state.root, root['id'], root['version'], grant, tmp_path / 'manifest')
    composition = workflows.inspect_manifest(Path(manifest['path']), material=True)['composition']
    assert preview['preview_sha256'] == workflows.preview(state.root, root['id'], root['version'], grant)['preview_sha256']

    instances = {item['path']: item for item in composition['instances']}
    assert instances['root/kernel']['depends_on'] == ['root/analysis-results']
    assert instances['root/kernel']['inputs'] == {
        'task': {
            'fields': {
                'task': {'input': 'task'},
                'analysis': {'node': 'analysis-results', 'output': 'result'},
            }
        }
    }
    assert instances['root/measurement']['depends_on'] == ['root/analysis-results', 'root/kernel']
    assert instances['root/measurement']['inputs'] == {
        'task': {
            'fields': {
                'task': {'input': 'task'},
                'analysis': {'node': 'analysis-results', 'output': 'result'},
                'kernel': {'node': 'kernel', 'output': 'result'},
            }
        }
    }
    extracted = {item['path']: item for item in _scheduler.extract_leaves(composition)}
    assert extracted['root/measurement/review']['depends_on'] == [
        'root/design',
        'root/specialist',
        'root/kernel',
    ]

    operator_task = {
        'goal': 'Evaluate FP8 matmul adoption candidate',
        'review_stage': 'measured-adoption',
        'evidence_receipt': {
            'candidate_sha': 'abc123def456',
            'baseline_step_ms': 42.0,
            'candidate_step_ms': 39.5,
        },
    }
    # Every predecessor reply deliberately omits review_stage: measured-adoption and original evidence;
    # kernel additionally omits both specialist and design replies.
    lossy_replies = {
        'root/specialist': {'summary': 'FP8 proposal only', 'artifacts': {'response': 'T1 FP8 linear candidate'}},
        'root/design': {'summary': 'Design check only', 'artifacts': {'response': 'Bounded accuracy oracle plan'}},
        'root/kernel': {'summary': 'Kernel check only', 'artifacts': {'response': 'No custom kernel change needed'}},
        'root/measurement/review': {
            'summary': 'Measured adoption evaluated',
            'artifacts': {'response': 'Evaluated under measured-adoption with original evidence'},
            'decision': 'approve',
        },
    }
    for predecessor in ('root/specialist', 'root/design', 'root/kernel'):
        serialized = json.dumps(lossy_replies[predecessor])
        assert 'measured-adoption' not in serialized
        assert 'abc123def456' not in serialized

    lock = threading.Lock()
    received_tasks: dict[str, object] = {}
    received_prompts: dict[str, str] = {}
    dispatch_order: list[str] = []

    def fake_run(argv, cwd, output, timeout, stdin='', *_args, **_kwargs):
        leaf_path = next(
            path
            for path in ('root/specialist', 'root/design', 'root/kernel', 'root/measurement/review')
            if f'"instance": "{path}"' in stdin
        )
        task_payload = json.loads(stdin.split('Workflow task port (JSON value):\n', 1)[1])
        with lock:
            received_tasks[leaf_path] = task_payload
            received_prompts[leaf_path] = stdin
            dispatch_order.append(leaf_path)
        output.mkdir()
        (output / 'stdout.txt').write_text(
            json.dumps({'structured_output': lossy_replies[leaf_path], 'is_error': False}),
            encoding='utf-8',
        )
        return {'status': 'succeeded', 'returncode': 0, 'output': str(output)}

    monkeypatch.setattr(processes, 'run', fake_run)
    receipt = graphs.run_graph(
        state,
        'demo',
        Path(manifest['path']),
        manifest['digest'],
        {'task': operator_task},
        tmp_path / 'graph-run',
        262_144,
        120,
        backend_overrides={'*': {'tool': 'claude-code', 'model': 'claude-sonnet-4-6', 'effort': 'max'}},
        allow_provider_switch=True,
        backend_reason='standalone graph port resolution regression test',
    )
    assert receipt['status'] == 'succeeded', receipt

    expected_analysis = {
        'root/specialist': {'result': lossy_replies['root/specialist']},
        'root/design': {'result': lossy_replies['root/design']},
    }
    assert received_tasks['root/specialist'] == operator_task
    assert received_tasks['root/design'] == operator_task
    assert received_tasks['root/kernel'] == {'task': operator_task, 'analysis': expected_analysis}
    assert received_tasks['root/measurement/review'] == {
        'task': operator_task,
        'analysis': expected_analysis,
        'kernel': lossy_replies['root/kernel'],
    }
    measurement_task = received_tasks['root/measurement/review']
    assert isinstance(measurement_task, dict)
    assert measurement_task['task']['review_stage'] == 'measured-adoption'
    assert measurement_task['task']['evidence_receipt'] == operator_task['evidence_receipt']
    measurement_task_port = received_prompts['root/measurement/review'].split('Workflow task port (JSON value):\n', 1)[1]
    assert '"review_stage":"measured-adoption"' in measurement_task_port
    assert '"candidate_sha":"abc123def456"' in measurement_task_port
    assert dispatch_order.index('root/specialist') < dispatch_order.index('root/kernel')
    assert dispatch_order.index('root/design') < dispatch_order.index('root/kernel')
    assert dispatch_order.index('root/kernel') < dispatch_order.index('root/measurement/review')


def test_counterexample_rules_and_net_byte_budgets_across_pruned_workflows(tmp_path):
    """Counterexample rules stay within byte caps, stay strictly orthogonal, and compile into pruned workflows without deleted FAQ strings."""
    presets_root = Path(__file__).resolve().parents[1] / 'src/ergora/data/presets'

    rule1 = (
        'Require fresh command-and-output evidence matching the exact candidate SHA before accepting any pass or green claim. '
        'A stale SHA, omitted command output, or zero-test collection (`collected 0`) MUST return `request-changes`—'
        'never infer verification from prose summaries or prior commits.'
    )
    rule2_code_quality = (
        'Flag redundant, unreachable, or asymmetric defensive guards that duplicate an existing authoritative boundary check'
    )
    rule2_correctness = (
        'Security, admission, and export gates MUST recompute verdicts from frozen artifacts—never trust mutable display '
        'projections or let vacuous `all([])` pass on empty inputs.'
    )
    rule2_test_quality = (
        'Require negative regression tests proving empty-set `all([])` inputs, tampered display projections, and malformed '
        'inputs fail closed at security, admission, and export boundaries'
    )
    rule3 = (
        'Anti-sprawl gate: Keep one single source of truth per rule, state explicit completion criteria, reject duplicated '
        "or contradictory rules across sections or files, and stay strictly within the target document's byte budget."
    )
    assert len(rule1.encode('utf-8')) <= 400
    assert len(rule2_code_quality.encode('utf-8')) <= 400
    assert len(rule2_correctness.encode('utf-8')) <= 400
    assert len(rule2_test_quality.encode('utf-8')) <= 400
    assert len(rule3.encode('utf-8')) <= 350

    for rel in (
        'workflows/ergora-pretraining-review/instructions.md',
        'workflows/ergora-posttraining-review/instructions.md',
        'agents/ergora-correctness-quality-reviewer/skills/ergora-correctness-quality-reviewer/SKILL.md',
        'agents/ergora-test-quality-reviewer/skills/ergora-test-quality-reviewer/SKILL.md',
    ):
        assert rule1 in (presets_root / rel).read_text(encoding='utf-8'), rel

    orthogonal_skill_texts = {
        'architecture': (
            presets_root / 'agents/ergora-architecture-reviewer/skills/ergora-architecture-reviewer/SKILL.md'
        ).read_text(encoding='utf-8'),
        'code-quality': (
            presets_root / 'agents/ergora-code-quality-reviewer/skills/ergora-code-quality-reviewer/SKILL.md'
        ).read_text(encoding='utf-8'),
        'correctness': (
            presets_root / 'agents/ergora-correctness-quality-reviewer/skills/ergora-correctness-quality-reviewer/SKILL.md'
        ).read_text(encoding='utf-8'),
        'test-quality': (
            presets_root / 'agents/ergora-test-quality-reviewer/skills/ergora-test-quality-reviewer/SKILL.md'
        ).read_text(encoding='utf-8'),
    }
    assert rule2_code_quality in orthogonal_skill_texts['code-quality']
    assert rule2_correctness in orthogonal_skill_texts['correctness']
    assert rule2_test_quality in orthogonal_skill_texts['test-quality']
    for axis, clause in (
        ('code-quality', rule2_code_quality),
        ('correctness', rule2_correctness),
        ('test-quality', rule2_test_quality),
    ):
        for other_axis, text in orthogonal_skill_texts.items():
            if other_axis != axis:
                assert clause not in text, (axis, other_axis)

    retrospective_baselines = {
        'workflows/ergora-document-correction/skills/ergora-document-correction/SKILL.md': 2218,
        'workflows/ergora-skill-retrospective/skills/ergora-retrospective-evidence/SKILL.md': 1959,
        'workflows/ergora-memory-retrospective/skills/ergora-memory-retrospective/SKILL.md': 1805,
        'workflows/ergora-workflow-retrospective/skills/ergora-workflow-retrospective/SKILL.md': 2670,
    }
    for rel, old_bytes in retrospective_baselines.items():
        raw = (presets_root / rel).read_bytes()
        assert len(raw) <= old_bytes, (rel, len(raw), old_bytes)
        assert rule3 in raw.decode('utf-8'), rel

    deleted_review_backends_markers = (
        'ergora-review-backends',
        'Review backend boundaries',
        'Native alternatives are separate operations',
        'Anthropic managed Code Review',
        'Billing is separate from included plan usage',
        'Codex cloud integrations',
        'Public Claude plugins or CI',
    )
    pruned_compiled_baselines = {
        'evidence-report': 9127,
        'optimization-report': 24545,
        'optimization-report-concise': 25134,
        'pretraining-review': 77636,
        'posttraining-review': 78336,
        'document-correction': 3394,
        'retrospective': 8824,
        'memory-retrospective': 7903,
        'workflow-retrospective': 9701,
    }
    state = State(tmp_path / 'byte-budget-state')
    for preset_id, old_total_bytes in pruned_compiled_baselines.items():
        installed = workflows.install_preset(state, preset_id)
        root = workflows.get(state, installed['root']['id'], installed['root']['version'])['definition']
        grant = {'schema_version': 1, 'permissions': root['permissions'], 'limits': root['limits']}
        preview = workflows.preview(state.root, root['id'], root['version'], grant)
        new_total = preview['usage']['material_bytes']
        assert new_total <= old_total_bytes, (preset_id, new_total, old_total_bytes)
        agent_instances = [inst for inst in preview['instances'] if inst['kind'] == 'agent']
        assert agent_instances, preset_id
        if preset_id in ('pretraining-review', 'posttraining-review'):
            assert old_total_bytes - new_total > 4 * 4700, (preset_id, old_total_bytes - new_total)
            for inst in agent_instances:
                assert rule1 in inst['prompt'], (preset_id, inst['path'])
                assert all(res['id'] != 'ergora-review-backends-skill' for res in inst['resources']), (
                    preset_id,
                    inst['path'],
                )
                for deleted_marker in deleted_review_backends_markers:
                    assert deleted_marker not in inst['prompt'], (preset_id, inst['path'], deleted_marker)
        if preset_id in ('document-correction', 'retrospective', 'memory-retrospective', 'workflow-retrospective'):
            for inst in agent_instances:
                assert rule3 in inst['prompt'], (preset_id, inst['path'])

    # Compiled preview verification for ergora-orthogonal-review leaves (strict orthogonal rule ownership).
    ortho_installed = workflows.install_preset(state, 'engineering-review-orthogonal')
    ortho_root = workflows.get(state, ortho_installed['root']['id'], ortho_installed['root']['version'])['definition']
    ortho_grant = {'schema_version': 1, 'permissions': ortho_root['permissions'], 'limits': ortho_root['limits']}
    ortho_preview = workflows.preview(state.root, ortho_root['id'], ortho_root['version'], ortho_grant)
    ortho_prompts = {inst['path']: inst['prompt'] for inst in ortho_preview['instances'] if inst['kind'] == 'agent'}
    assert set(ortho_prompts) == {'root/architecture', 'root/code-quality', 'root/correctness', 'root/test-quality'}
    assert rule2_code_quality in ortho_prompts['root/code-quality']
    assert rule2_correctness not in ortho_prompts['root/code-quality']
    assert rule2_test_quality not in ortho_prompts['root/code-quality']
    assert rule1 in ortho_prompts['root/correctness']
    assert rule2_correctness in ortho_prompts['root/correctness']
    assert rule2_code_quality not in ortho_prompts['root/correctness']
    assert rule2_test_quality not in ortho_prompts['root/correctness']
    assert rule1 in ortho_prompts['root/test-quality']
    assert rule2_test_quality in ortho_prompts['root/test-quality']
    assert rule2_code_quality not in ortho_prompts['root/test-quality']
    assert rule2_correctness not in ortho_prompts['root/test-quality']
    for clause in (rule1, rule2_code_quality, rule2_correctness, rule2_test_quality):
        assert clause not in ortho_prompts['root/architecture']
