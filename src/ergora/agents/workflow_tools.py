"""Installed tool operations shared by standalone graph execution and its catalog."""

from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass

from ergora.configuration import catalog
from ergora.development.review import hotspot_tool
from ergora.improvement import kernel


@dataclass(frozen=True)
class WorkflowTool:
    provider: str
    node: dict
    prepare: Callable[..., dict]
    run: Callable[..., dict]
    result: Callable[..., dict]
    observe: Callable[..., dict]
    terminal_statuses: tuple[str, ...]
    result_status: str
    observation_field: str = "result_evidence"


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
