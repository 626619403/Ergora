"""Run ready graph nodes within the original owner's concurrency and admission limits."""

from collections.abc import Callable, Collection, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, wait
from dataclasses import dataclass
from typing import Any, TypeVar

Node = TypeVar("Node")


def dependencies_ready(node: dict, completed: Callable[[str], bool]) -> bool:
    return all(completed(path) for path in node.get("depends_on", ()))


def run_window(
    capacity: int,
    poll: Callable[[], tuple[Collection[Future[Any]], Collection[Future[Any]]]],
    reserve: Callable[[int], Iterable[Node]],
    dispatch: Callable[[Node], None],
    *,
    poll_seconds: float | None = None,
) -> None:
    """Settle completions and reserve ready nodes before each backfill.

    The owner publishes reservations before returning them. An empty selection
    drains active work. Once both sets are empty the owner may checkpoint,
    finish, or enter the next bounded round.
    """
    if capacity < 1:
        raise ValueError("Graph concurrency must be positive")
    while True:
        active, readers = poll()
        reserved = reserve(max(0, capacity - len(active)))
        progressed = False
        for node in reserved:
            dispatch(node)
            progressed = True
        if progressed:
            continue
        running = (*active, *readers)
        if not running:
            return
        wait(running, timeout=poll_seconds, return_when=FIRST_COMPLETED)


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
    reconcile: Callable[..., dict] | None = None
    requires_shell: bool = False

    def invoke(self, state, identity, window, stopped):
        """Send one reserved operation using the original coordinator deadline."""
        deadline, remaining = window
        if remaining < 1:
            raise TimeoutError("Workflow budget exhausted before tool dispatch")
        if stopped():
            raise InterruptedError("Workflow stopped before tool dispatch")
        return self.run(state, identity, remaining, stopped, deadline=deadline)

    def finish(self, state, terminal, record_terminal):
        record_terminal(terminal)
        return self.result(state, terminal)


def scopes_available(node, occupied):
    return all(occupied[scope["path"]] < scope["limit"] for scope in node.get("concurrency_scopes", ()))


def resource_meter(elapsed, size, limit, round_index):
    return {"elapsed_wall_ms": round(elapsed * 1000) if elapsed is not None else None,
            "prompt_bytes": size, "prompt_headroom_bytes": limit - size if size is not None else None,
            "round_index": round_index}
