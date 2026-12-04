"""Validate and round-trip experiment cards as inert JSON or fenced Markdown.

Budget keys name units (for example, gpu_hours). Metric keys name measured
quantities (for example, step_ms). Both maps contain finite numbers. The
window, hardware bound, and experiment descriptions use bounded text.
Statuses are labels so the document can describe an operator's workflow.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

_CARD_FIELDS = ("id", "baseline_ref", "candidate_delta", "resource_budget", "falsification_condition", "status")
_CONSTRAINT_FIELDS = ("card_id", "observed_metric", "window", "stop_reason", "hardware_bound")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_MAX_ROWS = 32
_MAX_TEXT_CHARS = 512
_MAX_MEASUREMENTS = 8
_MAX_NUMBER = 2**53 - 1
_MAX_DOCUMENT_BYTES = 128 * 1024
_MARKDOWN_START = "```json\n"
_MARKDOWN_END = "\n```"


def _validate_measurements(raw: Any, field: str) -> dict[str, int | float]:
    if not isinstance(raw, dict) or not 1 <= len(raw) <= _MAX_MEASUREMENTS:
        raise ValueError(f"{field} must contain 1 to {_MAX_MEASUREMENTS} named measurements")
    lower = 0 if field == "resource_budget" else -_MAX_NUMBER
    for key, value in raw.items():
        if not isinstance(key, str) or _IDENTIFIER.fullmatch(key) is None:
            raise ValueError(f"{field} has an invalid measurement name")
        if type(value) not in (int, float) or not lower <= value <= _MAX_NUMBER:
            raise ValueError(f"{field}.{key} must be a finite number between {lower} and {_MAX_NUMBER}")
    return dict(raw)


def _validate_field(raw: Any, field: str) -> Any:
    if field in ("resource_budget", "observed_metric"):
        return _validate_measurements(raw, field)
    if not isinstance(raw, str) or len(raw) > _MAX_TEXT_CHARS or not raw.strip() or "\x00" in raw:
        raise ValueError(f"{field} must be nonempty text of at most {_MAX_TEXT_CHARS} characters")
    if field in ("id", "card_id", "status") and _IDENTIFIER.fullmatch(raw) is None:
        raise ValueError(f"{field} must be a short identifier")
    raw.encode("utf-8")
    return raw


def _validate_rows(raw: Any, name: str, fields: tuple[str, ...]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > _MAX_ROWS:
        raise ValueError(f"{name} must be a list of up to {_MAX_ROWS} entries")
    rows: list[dict[str, Any]] = []
    expected = set(fields)
    for index, row in enumerate(raw):
        if not isinstance(row, dict) or row.keys() != expected:
            raise ValueError(f"{name}[{index}] requires exactly these fields: {', '.join(fields)}")
        rows.append({field: _validate_field(row[field], field) for field in fields})
    return rows


def _checked_size(text: str) -> str:
    if len(text) > _MAX_DOCUMENT_BYTES or len(text.encode("utf-8")) > _MAX_DOCUMENT_BYTES:
        raise ValueError(f"Experiment card document exceeds {_MAX_DOCUMENT_BYTES} bytes")
    return text


def _validate_document(raw: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(raw, dict) or raw.keys() != {"experiment_cards", "falsified_constraints"}:
        raise ValueError("Expected exactly experiment_cards and falsified_constraints")
    cards = _validate_rows(raw["experiment_cards"], "experiment_cards", _CARD_FIELDS)
    constraints = _validate_rows(raw["falsified_constraints"], "falsified_constraints", _CONSTRAINT_FIELDS)
    ids = {card["id"] for card in cards}
    if len(ids) != len(cards):
        raise ValueError("Experiment card IDs must be unique")
    if any(constraint["card_id"] not in ids for constraint in constraints):
        raise ValueError("Every falsified constraint card_id must reference an experiment card")
    return {"experiment_cards": cards, "falsified_constraints": constraints}


def format_experiment_cards(raw: Any, *, output_format: Literal["json", "markdown"] = "json") -> str:
    """Validate a document and emit deterministic UTF-8 text with a trailing newline."""
    document = _validate_document(raw)
    if output_format not in ("json", "markdown"):
        raise ValueError(f"Unsupported experiment card format {output_format!r}")
    text = json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
    # Apply one document bound to both representations so either can be replayed.
    markdown = _checked_size(f"{_MARKDOWN_START}{text}{_MARKDOWN_END}\n")
    return markdown if output_format == "markdown" else text + "\n"


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field in experiment card JSON")
    return fields


def parse_experiment_cards(text: str) -> dict[str, list[dict[str, Any]]]:
    """Read a plain JSON document or its Markdown representation."""
    _checked_size(text)
    body = text.strip()
    if body.startswith(_MARKDOWN_START) and body.endswith(_MARKDOWN_END):
        body = body.removeprefix(_MARKDOWN_START).removesuffix(_MARKDOWN_END)
    try:
        raw = json.loads(body, object_pairs_hook=_unique_fields)
    except RecursionError as error:
        raise ValueError("Experiment card JSON nesting exceeds the schema") from error
    return _validate_document(raw)
