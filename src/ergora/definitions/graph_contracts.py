"""Static workflow graph route errors and fixed-check review topology contracts."""

from __future__ import annotations


class RouteBlocked(ValueError):
    """A selected route cannot execute at the identified graph instance."""

    def __init__(self, instance: str, reason: str):
        super().__init__(f'{reason} ({instance})')
        self.instance, self.reason = instance, reason


def fixed_check_review(graph: dict) -> tuple[dict, dict] | None:
    """Recognize the standalone, source-bound review with one fixed-check control edge."""
    instances = graph['instances']
    gates = [node for node in instances if node['kind'] == 'verify-fixed-check']
    if not gates:
        return None
    gate = gates[0]
    message = 'Fixed-check review requires one root gate and one frozen review workflow'
    if (
        len(gates) != 1
        or gate['parent'] != 'root'
        or gate['depends_on']
        or gate['inputs'] != {'source': {'input': 'check'}}
    ):
        raise RouteBlocked(gate['path'], message)
    root = instances[0]
    inputs = {'task': {'input': 'task'}}
    gate_path = gate['path']
    root_children = [node for node in instances if node['parent'] == 'root' and node['path'] != gate_path]
    if len(root_children) != 1 or root['inputs'] != {**inputs, 'check': {'input': 'check'}}:
        raise RouteBlocked(root['path'], message)
    review, = root_children
    if (
        review['kind'] != 'workflow'
        or review['inputs'] != inputs
        or review['depends_on'] != [gate_path]
    ):
        raise RouteBlocked(review['path'], message)
    outputs = {'result': {'node': review['path'].rsplit('/', 1)[1], 'output': 'result'},
               'proof': {'node': gate_path.rsplit('/', 1)[1], 'output': 'result'}}
    if root['outputs'] != outputs:
        raise RouteBlocked(root['path'], 'Candidate check requires the original review result and any gate proof as separate outputs')
    return gate, _review_workflow_leaf(instances, review)


def candidate_check_reviewer(graph: dict, instance: str) -> tuple[dict, bool]:
    """Validate the nominated reviewer in its frozen workflow scope."""
    fixed = fixed_check_review(graph)
    if fixed is not None:
        if fixed[1]['path'] != instance:
            raise RouteBlocked(instance, 'Select the fixed-check graph\'s original gated review leaf')
        return fixed[1], True
    instances = graph['instances']
    nodes = {node['path']: node for node in instances}
    selected = nodes.get(instance)
    if selected is None or selected['kind'] != 'agent':
        raise RouteBlocked(instance, 'Candidate check requires a nominated Agent leaf')
    review = nodes[selected['parent']]
    return _review_workflow_leaf(instances, review), False


def _review_workflow_leaf(instances: list[dict], review: dict) -> dict:
    members = [node for node in instances if node['parent'] == review['path']]
    leaves = [node for node in members if node['kind'] == 'agent']
    joins = [node for node in members if node['kind'] == 'join']
    if len(members) != 2 or len(leaves) != 1 or len(joins) != 1:
        raise RouteBlocked(review['path'], 'Candidate check requires one review leaf and its all-join in the nominated workflow')
    leaf, = leaves
    join, = joins
    if (
        leaf['role'] != 'reviewer'
        or any(leaf['permissions'][name] for name in ('write', 'shell', 'network'))
        or leaf['depends_on']
        or leaf['inputs'] != {'task': {'input': 'task'}}
    ):
        raise RouteBlocked(leaf['path'], 'Candidate check requires a read-only review leaf consuming the unchanged root task')
    if (
        join['join'] != 'all'
        or join['depends_on'] != [leaf['path']]
        or review['outputs'] != {'result': {'node': join['path'].rsplit('/', 1)[1], 'output': 'result'}}
    ):
        raise RouteBlocked(review['path'], 'Candidate check requires the all-join result of its one review leaf')
    return leaf
