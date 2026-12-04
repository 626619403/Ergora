"""Bounded safe YAML parsing for first-party documents."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import yaml

_STRING_TAG = "tag:yaml.org,2002:str"
_JSON_TAGS = frozenset(f"tag:yaml.org,2002:{kind}" for kind in ("map", "seq", "str", "int", "float", "bool", "null"))


def _check_mapping_keys(node: yaml.MappingNode, label: str) -> None:
    keys = set()
    for key, _ in node.value:
        if key.tag != _STRING_TAG or not isinstance(key.value, str):
            raise ValueError(f"{label} YAML keys must be strings")
        if key.value in keys:
            raise ValueError(f"Duplicate YAML key in {label}")
        keys.add(key.value)


def _check_scalar(value: Any, label: str, *, json_only: bool) -> None:
    if isinstance(value, str) and "\x00" in value:
        raise ValueError(f"{label} must not contain NUL in strings")
    if json_only and isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"Out of range float in {label}")


def load_document_yaml(text: str, label: str, *, reject_anchors: bool = False, json_only: bool = False) -> Any:
    """Load bounded YAML with unique string keys. JSON mode also requires finite numbers."""
    import yaml

    class DocumentLoader(yaml.SafeLoader):
        def __init__(self) -> None:
            super().__init__(text)
            self.depth = 0
            self.count = 0

        def compose_node(self, parent: yaml.Node | None, index: Any) -> yaml.Node | None:
            if self.check_event(yaml.AliasEvent) or (reject_anchors and getattr(self.peek_event(), "anchor", None)):
                forbidden = "aliases and anchors" if reject_anchors else "aliases"
                raise ValueError(f"{label} does not accept YAML {forbidden}")
            self.depth += 1
            self.count += 1
            try:
                if self.depth > 64 or self.count > 100_000:
                    raise ValueError(f"{label} exceeds 64 levels / 100000 values")
                node = super().compose_node(parent, index)
                if json_only and node is not None and node.tag not in _JSON_TAGS:
                    raise ValueError(f"{label} requires JSON-compatible YAML tags")
                if isinstance(node, yaml.MappingNode):
                    _check_mapping_keys(node, label)
                return node
            finally:
                self.depth -= 1

        def construct_object(self, node: yaml.Node, deep: bool = False) -> Any:
            value = super().construct_object(node, deep=deep)
            _check_scalar(value, label, json_only=json_only)
            return value

    try:
        loader = DocumentLoader()
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()
    except (yaml.YAMLError, RecursionError, KeyError, TypeError):
        raise ValueError(f"Invalid {label}") from None
