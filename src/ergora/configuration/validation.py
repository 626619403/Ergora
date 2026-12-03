"""Shared JSON structures; domain checks and content identities stay with their owners."""

import json
import math
import re
from collections.abc import Iterator
from functools import lru_cache
from typing import Any, NamedTuple, Protocol, cast

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import ValidationError
from jsonschema.protocols import Validator
from referencing.jsonschema import DRAFT202012

from ergora._paths import DATA_ROOT

_Schema = dict[str, Any] | bool


class _KeywordValidator(Validator, Protocol):
    _resolver: Any
    _ref_resolver: Any
    _registry: Any
    format_checker: Any

    def descend(
        self, instance: Any, schema: _Schema, path: str | None = None, schema_path: str | None = None,
    ) -> Iterator[ValidationError]: ...

    def evolve(self, **changes: Any) -> "_KeywordValidator": ...


class _RegexFlags(NamedTuple):
    multiline: bool = False
    verbose: bool = False


def _after_unescaped(pattern: str, index: int, delimiter: str) -> int:
    while index < len(pattern):
        char = pattern[index]
        if char == delimiter:
            return index + 1
        index += 2 if char == "\\" else 1
    return len(pattern)


def _after_character_class(pattern: str, index: int) -> int:
    index += 1
    if pattern.startswith("^", index):
        index += 1
    if pattern.startswith("]", index):
        index += 1
    return _after_unescaped(pattern, index, "]")


def _group_flags(pattern: str, index: int, flags: _RegexFlags) -> tuple[int, _RegexFlags]:
    if not pattern.startswith("(?", index):
        return index + 1, flags
    start = end = index + 2
    while end < len(pattern) and pattern[end] in "aiLmsux-":
        end += 1
    if end == start or pattern[end:end + 1] not in (":", ")"):
        return end, flags
    enabled, _, disabled = pattern[start:end].partition("-")
    return end + 1, _RegexFlags(
        multiline=(flags.multiline or "m" in enabled) and "m" not in disabled,
        verbose=(flags.verbose or "x" in enabled) and "x" not in disabled,
    )


@lru_cache(maxsize=512)
def _ecma_pattern(pattern: str) -> str:
    flags = _RegexFlags()
    scopes: list[_RegexFlags] = []
    parts: list[str] = []
    start = index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            index += 2
        elif char == "[":
            index = _after_character_class(pattern, index)
        elif char == "#" and flags.verbose:
            index = _after_unescaped(pattern, index + 1, "\n")
        elif pattern.startswith("(?#", index):
            index = _after_unescaped(pattern, index + 3, ")")
        elif char == "(":
            index, group_flags = _group_flags(pattern, index, flags)
            if pattern[index - 1] != ")":  # Global flag groups close in their prefix.
                scopes.append(flags)
            flags = group_flags
        else:
            if char == ")" and scopes:
                flags = scopes.pop()
            if char == "$" and not flags.multiline:
                parts.extend((pattern[start:index], r"\Z"))
                start = index + 1
            index += 1
    parts.append(pattern[start:])
    return "".join(parts)


def _matches(pattern: str | re.Pattern[str], value: str) -> bool:
    return re.search(_ecma_pattern(pattern) if isinstance(pattern, str) else pattern, value) is not None


def _pattern(
    validator: Validator, pattern: str, instance: Any, schema: _Schema,
) -> Iterator[ValidationError]:
    if validator.is_type(instance, "string") and not _matches(pattern, instance):
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


def _pattern_properties(
    validator: _KeywordValidator, patterns: dict[str, _Schema], instance: Any, schema: _Schema,
) -> Iterator[ValidationError]:
    if validator.is_type(instance, "object"):
        for pattern, subschema in patterns.items():
            for key, value in instance.items():
                if _matches(pattern, key):
                    yield from validator.descend(value, subschema, path=key, schema_path=pattern)


def _matched_property_keys(instance: dict[str, Any], schema: dict[str, Any]) -> set[str]:
    patterns = schema.get("patternProperties", {})
    matched = instance.keys() & schema.get("properties", {}).keys()
    matched.update(key for key in instance if any(_matches(pattern, key) for pattern in patterns))
    return matched


def _additional_properties(
    validator: _KeywordValidator, additional: _Schema, instance: Any, schema: dict[str, Any],
) -> Iterator[ValidationError]:
    if "patternProperties" not in schema:
        yield from Draft202012Validator.VALIDATORS["additionalProperties"](validator, additional, instance, schema)
        return
    if not validator.is_type(instance, "object"):
        return

    extras = instance.keys() - _matched_property_keys(instance, schema)
    if validator.is_type(additional, "object"):
        for key in extras:
            yield from validator.descend(instance[key], additional, path=key)
    elif additional is False and extras:
        verb = "does" if len(extras) == 1 else "do"
        keys = ", ".join(repr(key) for key in sorted(extras))
        regexes = ", ".join(repr(pattern) for pattern in sorted(schema["patternProperties"]))
        yield ValidationError(f"{keys} {verb} not match any of the regexes: {regexes}")


def _applicable_property_schemas(
    validator: _KeywordValidator, instance: dict[str, Any], schema: dict[str, Any],
) -> Iterator[_Schema]:
    for key, subschema in schema.get("dependentSchemas", {}).items():
        if key in instance:
            yield subschema
    for keyword in ("allOf", "anyOf"):
        for subschema in schema.get(keyword, ()):
            if next(validator.descend(instance, subschema), None) is None:
                yield subschema
    valid = [subschema for subschema in schema.get("oneOf", ()) if next(validator.descend(instance, subschema), None) is None]
    if len(valid) == 1:
        yield valid[0]
    if "if" in schema:
        condition = schema["if"]
        if validator.evolve(schema=condition).is_valid(instance):
            yield condition
            yield schema.get("then", False)
        else:
            yield schema.get("else", False)


def _valid_property_keys(
    validator: _KeywordValidator, instance: dict[str, Any], keys: set[str], schema: _Schema,
) -> set[str]:
    return {key for key in keys if next(validator.descend(instance[key], schema), None) is None}


def _subresource_resolver(validator: _KeywordValidator, schema: _Schema) -> Any:
    return validator._resolver.in_subresource(DRAFT202012.create_resource(schema))


def _evaluated_properties(
    validator: _KeywordValidator, instance: dict[str, Any], schema: _Schema, *,
    include_unevaluated: bool, seen_refs: frozenset[str] = frozenset(),
) -> set[str]:
    # Follow Draft 2020-12's property bookkeeping with the same matcher as patternProperties.
    if isinstance(schema, bool):
        return set()

    evaluated = _matched_property_keys(instance, schema)
    if "additionalProperties" in schema:
        extras = instance.keys() - evaluated
        evaluated.update(_valid_property_keys(validator, instance, extras, schema["additionalProperties"]))

    # Relative and dynamic references can share a spelling while resolving to different schemas.
    seen_refs = seen_refs | {str(id(schema))}
    for keyword in ("$ref", "$dynamicRef"):
        if (ref := schema.get(keyword)) is None:
            continue
        resolved = validator._resolver.lookup(ref)
        if str(id(resolved.contents)) in seen_refs:
            continue
        evolved = validator.evolve(schema=resolved.contents, _resolver=resolved.resolver)
        evaluated.update(_evaluated_properties(
            evolved, instance, resolved.contents, include_unevaluated=True, seen_refs=seen_refs,
        ))
    for subschema in _applicable_property_schemas(validator, instance, schema):
        evolved = validator.evolve(schema=subschema, _resolver=_subresource_resolver(validator, subschema))
        evaluated.update(_evaluated_properties(
            evolved, instance, subschema, include_unevaluated=True, seen_refs=seen_refs,
        ))
    if include_unevaluated and "unevaluatedProperties" in schema:
        extras = instance.keys() - evaluated
        evaluated.update(_valid_property_keys(validator, instance, extras, schema["unevaluatedProperties"]))
    return evaluated


def _format_extra_keys(keys: list[str]) -> tuple[str, str]:
    return ", ".join(repr(key) for key in keys), "was" if len(keys) == 1 else "were"


def _unevaluated_properties(
    validator: _KeywordValidator, unevaluated: _Schema, instance: Any, schema: _Schema,
) -> Iterator[ValidationError]:
    if not validator.is_type(instance, "object"):
        return
    evaluated = _evaluated_properties(validator, instance, schema, include_unevaluated=False)
    invalid = [
        key for key, value in instance.items()
        if key not in evaluated and any(validator.descend(value, unevaluated, path=key, schema_path=key))
    ]
    if invalid:
        if unevaluated is False:
            keys, verb = _format_extra_keys(sorted(invalid))
            yield ValidationError(f"Unevaluated properties are not allowed ({keys} {verb} unexpected)")
        else:
            keys, verb = _format_extra_keys(invalid)
            yield ValidationError(
                f"Unevaluated properties are not valid under the given schema ({keys} {verb} unevaluated and invalid)",
            )


def _is_finite_number(checker, value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _evolve_strict(validator: _KeywordValidator, **changes: Any) -> _KeywordValidator:
    schema = changes.setdefault("schema", validator.schema)
    validator_class = validators.validator_for(schema, default=type(validator))
    if validator_class is Draft202012Validator:
        validator_class = type(validator)

    changes.setdefault("resolver", validator._ref_resolver)
    changes.setdefault("format_checker", validator.format_checker)
    changes.setdefault("registry", validator._registry)
    if "_resolver" not in changes:
        # Keywords such as "if" evolve directly, without descend's subresource step.
        changes["_resolver"] = (
            validator._resolver if schema is validator.schema else _subresource_resolver(validator, schema)
        )
    return cast(_KeywordValidator, validator_class(**changes))


StrictValidator = validators.extend(
    Draft202012Validator,
    validators={
        "pattern": _pattern,
        "patternProperties": _pattern_properties,
        "additionalProperties": _additional_properties,
        "unevaluatedProperties": _unevaluated_properties,
    },
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine_many({
        # Numeric bounds ask the number checker first. Both types must agree on
        # finite integers so an overflowing int cannot bypass minimum / maximum.
        "integer": lambda checker, value: type(value) is int and _is_finite_number(checker, value),
        "number": _is_finite_number,
    }),
)
# Keep same-dialect evolution local to this extension of Draft 2020-12.
StrictValidator.evolve = _evolve_strict

_SCHEMAS = DATA_ROOT / "schemas"
EVALUATION_MANIFEST = json.loads((_SCHEMAS / "evaluation-manifest.json").read_text(encoding="utf-8"))
EVALUATION_RESULT = json.loads((_SCHEMAS / "evaluation-result.json").read_text(encoding="utf-8"))
STATE_BACKUP = json.loads((_SCHEMAS / "state-backup.json").read_text(encoding="utf-8"))
AGENT_DEFINITION = json.loads((_SCHEMAS / "agent-definition.json").read_text(encoding="utf-8"))

WORKFLOW_DEFINITION = json.loads((_SCHEMAS / "workflow-definition.json").read_text(encoding="utf-8"))
WORKFLOW_DEFINITIONS = {1: WORKFLOW_DEFINITION}
COMPOSITION_GRANT = {"$defs": WORKFLOW_DEFINITION["$defs"], "$ref": "#/$defs/grant"}
COMPOSITION_INPUT = json.loads((_SCHEMAS / "composition-input.json").read_text(encoding="utf-8"))
COMPOSITION_MANIFEST = json.loads((_SCHEMAS / "composition-manifest.json").read_text(encoding="utf-8"))
ISSUE_OBSERVATION = json.loads((_SCHEMAS / "issue-observation.json").read_text(encoding="utf-8"))
CANDIDATE_REVIEW_CONTEXT = json.loads((_SCHEMAS / "candidate-review-context.json").read_text(encoding="utf-8"))
REVIEW_REQUEST = {"$defs": CANDIDATE_REVIEW_CONTEXT["$defs"], "$ref": "#/$defs/review_request"}


def validate(value, schema: dict, context: str) -> None:
    error = next(StrictValidator(schema).iter_errors(value), None)
    if error is not None:
        pointer = "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in error.absolute_path)
        raise ValueError(f"{context} at {pointer}: {error.message}") from error
