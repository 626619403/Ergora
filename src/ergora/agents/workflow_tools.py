"""Installed tool operations shared by standalone graph execution and its catalog."""

from collections.abc import Callable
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
    observation_field: str = "result_evidence"


_TOOLS = {
    tool.node["capability"]: tool
    for tool in (
        WorkflowTool("forgekernel", catalog.COMPONENTS["forgekernel"]["workflow_nodes"][0],
                     kernel.candidate_request, kernel.run_candidate, kernel.candidate_output,
                     kernel.observe_candidate, "candidate_evidence"),
        WorkflowTool("review-hotspots", hotspot_tool.WORKFLOW_NODE, hotspot_tool.prepare,
                     hotspot_tool.run, hotspot_tool.result, hotspot_tool.observe),
    )
}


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
