"""An independent validator for research exports (#1061).

The production module checks its own documents before writing them; that is
necessary but not sufficient -- a writer and its self-check can drift together.
This module is the second pair of eyes: it validates an exported document
against the shipped JSON Schema with its own implementation, and recomputes
the content hash with its own canonicalization, sharing no code with
``fpdb_3_legacy.research_export`` beyond the schema document itself (which is
the contract being tested, not the implementation).

The validator deliberately implements only the JSON Schema subset the export
schema uses: ``type`` (with a list of allowed types), ``required``,
``properties``, ``items``, ``enum`` and ``minimum``. Anything else in a schema
is reported as an error rather than ignored, so a schema that grows a keyword
this validator does not understand fails loudly instead of passing silently.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

#: The keywords this validator understands. A schema using another keyword is
#: refused, not skimmed.
SUPPORTED_KEYWORDS = frozenset(
    {"type", "required", "properties", "items", "enum", "minimum", "additionalProperties"},
)

_TYPE_CHECKS = {
    "object": lambda value: isinstance(value, Mapping),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "null": lambda value: value is None,
}


def _check_type(value: Any, expected: Any, path: str, errors: list[str]) -> None:
    allowed = expected if isinstance(expected, list) else [expected]
    for name in allowed:
        check = _TYPE_CHECKS.get(name)
        if check is None:
            errors.append(f"{path}: unknown type {name!r} in schema")
            return
        if check(value):
            return
    errors.append(f"{path}: expected type {allowed}, got {type(value).__name__}")


def validate_against_schema(  # noqa: C901, PLR0912 - a recursive schema walker is branchy by nature
    value: Any,
    schema: Mapping[str, Any],
    path: str = "$",
) -> list[str]:
    """Every way ``value`` violates ``schema``, as a list of messages.

    An empty list means the document conforms. Unknown keywords are errors, so
    the validator cannot silently pass a schema it only half read.
    """
    errors: list[str] = []
    unknown = sorted(set(schema) - SUPPORTED_KEYWORDS)
    if unknown:
        errors.append(f"{path}: unsupported schema keywords {unknown}")
        return errors
    if "type" in schema:
        _check_type(value, schema["type"], path, errors)
        if errors:
            return errors
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']}")
    if "minimum" in schema and isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema["minimum"]:
            errors.append(f"{path}: {value!r} is below minimum {schema['minimum']}")
    if isinstance(value, Mapping):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required key {key!r}")
        properties = schema.get("properties", {})
        for key, subschema in properties.items():
            if key in value:
                errors.extend(validate_against_schema(value[key], subschema, f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(properties))
            if extra:
                errors.append(f"{path}: unexpected keys {extra}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            errors.extend(validate_against_schema(item, schema["items"], f"{path}[{index}]"))
    return errors


def independent_content_hash(document: Mapping[str, Any]) -> str:
    """The content hash recomputed from scratch, as ``sha256:<hex>``.

    Written from the documented canonicalization (sorted keys, compact
    separators, ASCII escapes) rather than imported from the production module,
    so a bug in one cannot hide in the other.
    """
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_json_text(text: str) -> Any:
    """Parse a JSON document, for the round-trip tests."""
    return json.loads(text)


__all__ = [
    "SUPPORTED_KEYWORDS",
    "independent_content_hash",
    "load_json_text",
    "validate_against_schema",
]
