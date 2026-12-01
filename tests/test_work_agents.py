"""Specialist work uses original units, immutable selection and stage ownership."""

from copy import deepcopy
from pathlib import Path

import pytest

import ergora.agents.runs as agent_runs
import ergora.definitions.workflows as workflows
from ergora.development.dags import WorkDelivery


def test_one_graph_projects_work_and_review_without_reinterpreting_root_task(work_graph):
    _, _, graph, execution, units = work_graph
    delivery = WorkDelivery(graph, execution, 'root/review', units)
    assert delivery.work.predecessors['root/work/validation'] == ('root/work/implementation',)
    assert delivery.work.input_ports('root/work/implementation') == {
        'bindings': {'task': 'task'}, 'values': {'task': {'kind': 'task'}}, 'sources': []}
    assert delivery.work.input_ports('root/work/validation')['values'] == {
        'root/work/implementation#result': {'kind': 'work-result', 'instance': 'root/work/implementation'}}
    ports = delivery.review.input_ports('root/review/structure/review')
    assert ports['sources'] == ['root/work/validation']
    assert ports['values']['root/work/validation#result']['kind'] == 'work-result'
    from ergora.development.dags import ReviewDAG
    with pytest.raises(ValueError, match='external'):
        ReviewDAG(graph, 'root/review')


@pytest.mark.parametrize('failure', ['missing', 'duplicate', 'extra', 'order', 'scope', 'extra-leaf', 'reverse-stage'])
def test_work_mapping_refuses_ambiguous_or_unexecuted_graphs(work_graph, failure):
    _, _, graph, execution, units = work_graph
    if failure == 'missing':
        del execution['assignments']['validation']
    elif failure == 'duplicate':
        execution['assignments']['validation'] = execution['assignments']['implementation']
    elif failure == 'extra':
        execution['assignments']['unknown'] = 'root/work/unknown'
    elif failure == 'order':
        units[1]['depends_on'] = []
    elif failure == 'scope':
        next(item for item in graph['instances'] if item['path'] == 'root/work/validation')['permissions']['write'] = ['workspace/docs']
    elif failure == 'extra-leaf':
        graph['instances'].append({**deepcopy(next(item for item in graph['instances'] if item['kind'] == 'agent')),
                                   'path': 'root/ignored'})
    else:
        next(item for item in graph['instances'] if item['path'] == 'root/work')['depends_on'] = ['root/review']
    with pytest.raises(ValueError, match='exactly|order|ceiling|cover|external'):
        WorkDelivery(graph, execution, 'root/review', units)


def test_workspace_mode_does_not_relax_the_public_read_only_leaf_entry(work_creation, work_graph, tmp_path):
    state, _, definition = work_creation
    library, _, _, _, _ = work_graph
    source = tmp_path / 'input'
    workflows.prepare_input_from_manifest(Path(definition['composition']['manifest']), 'root/work/implementation',
                                          b'Implement the assigned unit', source, 100000)
    for mode in ('text-only', 'task-mcp', 'workspace-task-mcp'):
        with pytest.raises(ValueError, match='cannot satisfy|not one of'):
            agent_runs.run_input(state, 'demo', source, mode=mode)
    assert agent_runs.runs(state, 'demo') == []
