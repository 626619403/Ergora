"""Static workflow graph route errors and fixed-check review topology contracts."""

from __future__ import annotations

FIXED_CHECK_REVIEW = {
    'kind': 'workflow',
    'id': 'ergora-correctness-review',
    'version': '1.0.4',
    'digest': '79bc931c3be6088a0ae48feceb4204058b98826808f5f6b5361a99e4bb0677e4',
}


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
    message = 'Fixed-check review requires one root gate and the exact shipped correctness workflow'
    if (
        len(gates) != 1
        or gate['parent'] != 'root'
        or gate['depends_on']
        or gate['inputs'] != {'source': {'input': 'check'}}
    ):
        raise RouteBlocked(gate['path'], message)
    root = instances[0]
    coworkers = [node for node in instances if node['parent'] == 'root' and node['path'] != gate['path']]
    if len(coworkers) != 1 or root['inputs'] != {'task': {'input': 'task'}, 'check': {'input': 'check'}}:
        raise RouteBlocked(gate['path'], message)
    review = coworkers[0]
    if (
        review['kind'] != 'workflow'
        or review['ref'] != FIXED_CHECK_REVIEW
        or review['inputs'] != {'task': {'input': 'task'}}
        or review['depends_on'] != [gate['path']]
    ):
        raise RouteBlocked(review['path'], message)
    review_name, gate_name = (node['path'].split('/')[-1] for node in (review, gate))
    if root['outputs'] != {
        'proof': {'node': gate_name, 'output': 'result'},
        'result': {'node': review_name, 'output': 'result'},
    }:
        raise RouteBlocked(root['path'], 'Fixed-check review requires separate proof and review result outputs')
    leaves = [node for node in instances if node['kind'] == 'agent']
    if len(leaves) != 1:
        raise RouteBlocked(review['path'], message)
    leaf = leaves[0]
    if (
        leaf['parent'] != review['path']
        or leaf['role'] != 'reviewer'
        or leaf['depends_on']
        or leaf['inputs'] != {'task': {'input': 'task'}}
    ):
        raise RouteBlocked(leaf['path'], 'Fixed-check review requires the original leaf and unchanged root task forwarding')
    return gate, leaf
