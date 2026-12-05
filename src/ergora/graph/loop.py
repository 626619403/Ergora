"""A bounded decision at the boundary of an acyclic graph body."""

import math
from dataclasses import dataclass
from typing import Literal

from ergora.storage.assets import parse_json


@dataclass(frozen=True)
class LoopNode:
    max_rounds: int
    metric: str | None = None
    comparison: Literal["at_least", "at_most"] = "at_least"
    target: float | None = None

    def __post_init__(self):
        if type(self.max_rounds) is not int or self.max_rounds < 1:
            raise ValueError("A loop requires a positive integer max_rounds")
        if self.comparison not in {"at_least", "at_most"}:
            raise ValueError("Loop comparison must be at_least or at_most")
        if (self.metric is None) != (self.target is None):
            raise ValueError("A metric loop requires both a metric name and a target")
        if self.metric is not None and (not isinstance(self.metric, str) or not self.metric.strip()
                                        or not isinstance(self.target, int | float) or isinstance(self.target, bool) or (isinstance(self.target, float) and not math.isfinite(self.target))):
            raise ValueError("A metric loop requires a named finite target")

    def feedback(self, response, format_cards):
        """Validate the selected metric and freeze the card document supplied to the next round."""
        if not isinstance(response, str):
            raise ValueError("Loop feedback requires a structured response")
        document = parse_json(response, "Loop feedback", finite=True, bounded=True)
        if not isinstance(document, dict) or document.keys() != {"experiment_cards", "falsified_constraints", "metrics"}:
            raise ValueError("Loop feedback requires metrics, experiment_cards and falsified_constraints")
        cards = {key: document[key] for key in ("experiment_cards", "falsified_constraints")}
        return document, format_cards(cards)

    def decide(self, round_number: int, *, stopped: bool, repeat: bool, metrics=None) -> str:
        if type(round_number) is not int or not 1 <= round_number <= self.max_rounds:
            raise ValueError("Round number is outside the original loop budget")
        if stopped:
            return "stopped"
        if self.metric is not None and self.target is not None:
            value = metrics.get(self.metric) if isinstance(metrics, dict) else None
            if not isinstance(value, int | float) or isinstance(value, bool) or (isinstance(value, float) and not math.isfinite(value)):
                raise ValueError(f"Missing finite loop metric {self.metric}")
            target_reached = value >= self.target if self.comparison == "at_least" else value <= self.target
            if target_reached:
                return "target"
        if not repeat:
            return "complete"
        return "max_rounds" if round_number == self.max_rounds else "continue"

    async def run_rounds(self, body, *, stopped):
        """Run one admitted DAG body at a time. A durable body may await original activity receipts."""
        for round_number in range(1, self.max_rounds + 1):
            if stopped():
                return "stopped"
            repeat, metrics = await body(round_number)
            decision = self.decide(round_number, stopped=stopped(), repeat=repeat, metrics=metrics)
            if decision != "continue":
                return decision
        raise AssertionError("A bounded loop must stop on its final round")

    async def wait(self, checkpoint, *, stopped, hook, wake_at, continue_as_new=False):
        """Delegate a committed boundary to the selected durable workflow clock."""
        if stopped():
            return "stopped"
        return await hook(self, checkpoint, stopped=stopped, wake_at=wake_at, continue_as_new=continue_as_new)
