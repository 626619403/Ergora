"""Installed tool operations shared by standalone graph execution and its catalog."""

from collections.abc import Iterable
from copy import deepcopy

from ergora.agents import job_tool
from ergora.configuration import catalog
from ergora.definitions.graph_contracts import RouteBlocked
from ergora.development.review import hotspot_tool
from ergora.evidence import agent_sources
from ergora.graph.kernel import WorkflowTool
from ergora.improvement import kernel


def operation_identity(project: str, revision: int, intent: dict, operation_id: str) -> dict:
    return {"project": project, "project_revision": revision, "intent": intent, "operation_id": operation_id}


def _build_tool_registry(tools: Iterable[WorkflowTool]) -> dict[str, WorkflowTool]:
    registry: dict[str, WorkflowTool] = {}
    for tool in tools:
        capability = tool.node["capability"]
        if capability in registry:
            raise ValueError(f"Duplicate workflow tool capability: {capability}")
        registry[capability] = tool
    return registry


_TOOLS = _build_tool_registry(
    (
        job_tool.registration("local"),
        job_tool.registration("k8s"),
        WorkflowTool("forgekernel", catalog.COMPONENTS["forgekernel"]["workflow_nodes"][0],
                     kernel.candidate_request, kernel.run_candidate, kernel.candidate_output,
                     kernel.observe_candidate, terminal_statuses=("native_finished", "native_failed", "outcome_unknown"),
                     result_status="native_finished", observation_field="candidate_evidence"),
        WorkflowTool("review-hotspots", hotspot_tool.WORKFLOW_NODE, hotspot_tool.prepare,
                     hotspot_tool.run, hotspot_tool.result, hotspot_tool.observe,
                     terminal_statuses=hotspot_tool.TERMINAL_STATUSES, result_status="succeeded"),
    )
)


def resolve(capability: str) -> WorkflowTool:
    try:
        return _TOOLS[capability]
    except KeyError:
        raise ValueError(f"Unknown workflow tool capability: {capability}") from None


def catalog_nodes() -> dict[str, list[dict]]:
    """Project registered capabilities into the existing workflow-node catalog shape."""
    nodes: dict[str, list[dict]] = {}
    for tool in _TOOLS.values():
        nodes.setdefault(tool.provider, []).append(deepcopy(tool.node))
    return nodes


def root_input_port(node, nodes, port):
    binding, parent = node['inputs'][port], node['parent']
    while 'input' in binding:
        if parent == 'root':
            return binding['input']
        scope = nodes[parent]
        binding = scope['inputs'][binding['input']]
        parent = scope['parent']
    return None


def admit_tools(state, project, composition, inputs, allowed_tools):
    """Bind each capability to its operator-selected source before dispatch."""
    nodes = {item['path']: item for item in composition['instances']}
    bindings, selections = {}, set()
    for path, node in nodes.items():
        if node['kind'] != 'tool':
            continue
        capability = node['capability']
        try:
            tool = resolve(capability)
        except ValueError as error:
            raise RouteBlocked(path, str(error)) from error
        if tool.requires_shell and node["permissions"].get("shell") is not True:
            raise RouteBlocked(path, "A command Job requires the frozen shell permission")
        if capability not in allowed_tools:
            raise RouteBlocked(path, f'Confirm tool execution with --allow-tool {capability}')
        port = root_input_port(node, nodes, 'request')
        if port is None:
            raise RouteBlocked(path, 'Tool request must come from a selected root input')
        if port not in inputs:
            raise RouteBlocked(path, f"Missing tool request at root input {port}")
        try:
            intent = tool.prepare(state, project['id'], project['revision'], inputs[port])
        except (OSError, ValueError) as error:
            raise RouteBlocked(path, str(error)) from error
        identity = (capability, agent_sources.sha(intent))
        if identity in selections:
            raise RouteBlocked(path, 'An original tool selection can supply only one instance per workflow')
        selections.add(identity)
        bindings[path] = {'capability': capability, 'intent': intent, 'input_sha256': agent_sources.sha(inputs[port])}
    return bindings
