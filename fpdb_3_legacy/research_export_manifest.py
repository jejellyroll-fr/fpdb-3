"""The contract side of the research export (#1061): schema, hash, reading.

``fpdb_3_legacy.research_export`` writes the exports; this module is the
half a consumer needs and the writer shares: the schema identifier and
version, the observation kinds, the canonical rendering and content hash the
manifest stamps, the JSON Schema of the document, and the readers
(``load_export``, ``validate_export_document``, ``verify_manifest``) that
refuse a document this version of fpdb-3 cannot read.

Keeping the contract in its own module means the writer cannot quietly change
what a consumer validates against: the tests round-trip every export through
an independent validator built on :data:`EXPORT_JSON_SCHEMA`, and the version
gate here is the only thing that decides whether a file is readable.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, NoReturn

from .analytics_query import IMPLIED_NUMERATORS, METRICS

#: The schema identifier and version this module writes and reads. A document
#: written for a newer version is refused rather than half-read.
EXPORT_SCHEMA_ID: Final = "fpdb-3.research-export"
EXPORT_SCHEMA_VERSION: Final = 1

#: The provenance string the manifest stamps on every export.
GENERATOR_NAME: Final = "fpdb-3 research_export"

# Separate from the general Study Explorer format. This contract contains only
# public strata and aggregate observations for the two PLO river lines.
CHECKTHROUGH_EXPORT_SCHEMA: Final = "fpdb-3.plo4-checkthrough-observations/v1"


def checkthrough_manifest(document: Mapping[str, Any]) -> dict[str, Any]:
    """Make a content-addressed manifest for a check-through observation document."""
    if document.get("schema") != CHECKTHROUGH_EXPORT_SCHEMA:
        raise ValueError("unknown check-through observation schema")
    return {
        "schema": "fpdb-3.plo4-checkthrough-manifest/v1",
        "content_hash": content_hash(document),
        "kind": "aggregate_population_observations",
    }


#: The observation kinds, and what each one claims.
KIND_OBSERVED_COUNT: Final = "observed_count"
KIND_OBSERVED_FREQUENCY: Final = "observed_frequency"
KIND_OBSERVED_VALUE: Final = "observed_value"
KIND_MODEL_DERIVED: Final = "model_derived"


def canonical_json(document: Mapping[str, Any]) -> str:
    """The one canonical rendering a hash is computed over.

    Sorted keys, compact separators, ASCII escapes: the same document always
    produces the same bytes on any machine, which is what makes the manifest's
    hash checkable by a consumer who never ran the tool.
    """
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def content_hash(document: Mapping[str, Any]) -> str:
    """The SHA-256 of a document's canonical form, as ``sha256:<hex>``."""
    digest = hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


#: Metrics whose number comes from the equity model rather than from what
#: was observed: all-in EV and its per-opportunity form. They are exported
#: labeled ``model_derived`` so a consumer never reads them as frequencies.
MODEL_DERIVED_METRICS: Final[frozenset[str]] = frozenset({"all_in_ev", "ev_per_opportunity"})


#: Count metrics: the sample units themselves.
COUNT_METRICS: Final[frozenset[str]] = frozenset(
    {"opportunities", "hands", "players", "sessions", "action_count", "window_start", "window_end"},
)


def observation_kind(metric: str) -> str:
    """What an exported number claims to be, by metric name.

    The distinction the issue asks for, in one function: a frequency is
    counted from observed actions, a money average is an observed value, an
    all-in EV is model-derived, and a sample size is a count. An unknown
    metric is refused rather than guessed.
    """
    if metric in MODEL_DERIVED_METRICS:
        return KIND_MODEL_DERIVED
    if metric in COUNT_METRICS:
        return KIND_OBSERVED_COUNT
    if metric in IMPLIED_NUMERATORS:
        return KIND_OBSERVED_FREQUENCY
    spec = METRICS.get(metric)
    if spec is None:
        raise ValueError(f"Unknown metric {metric!r}; known metrics: {sorted(set(METRICS) | set(IMPLIED_NUMERATORS))}")
    if spec.frequency:
        return KIND_OBSERVED_FREQUENCY
    return KIND_OBSERVED_VALUE


EXPORT_JSON_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": [
        "schema",
        "schema_version",
        "kind",
        "generator",
        "population",
        "sample",
        "missingness",
        "observations",
        "suppression",
        "redactions",
        "notes",
        "limits",
        "disclosure_review",
    ],
    "properties": {
        "schema": {"type": "string", "enum": [EXPORT_SCHEMA_ID]},
        "schema_version": {"type": "integer", "minimum": 1},
        "kind": {"type": "string", "enum": ["aggregate_population_observations"]},
        "study_id": {"type": ["string", "null"]},
        "generator": {
            "type": "object",
            "required": ["name", "version"],
            "properties": {"name": {"type": "string"}, "version": {"type": "string"}},
        },
        "population": {
            "type": "object",
            "required": ["criteria", "numerator", "cutoff", "group_by", "semantics", "scope", "window"],
            "properties": {
                "criteria": {"type": "object"},
                "numerator": {"type": "object"},
                "cutoff": {"type": ["object", "null"]},
                "group_by": {"type": "array", "items": {"type": "string"}},
                "semantics": {"type": "object"},
                "scope": {"type": "object"},
                "window": {
                    "type": "object",
                    "required": ["start", "end"],
                    "properties": {"start": {"type": ["string", "null"]}, "end": {"type": ["string", "null"]}},
                },
            },
        },
        "sample": {
            "type": "object",
            "required": ["decisions", "hands", "players", "sessions"],
            "properties": {
                "decisions": {"type": "integer", "minimum": 0},
                "hands": {"type": "integer", "minimum": 0},
                "players": {"type": "integer", "minimum": 0},
                "sessions": {"type": "integer", "minimum": 0},
            },
        },
        "missingness": {
            "type": "object",
            "required": ["decisions", "actor_states_known", "facing_states_known"],
            "properties": {
                "decisions": {"type": "integer", "minimum": 0},
                "actor_states_known": {"type": "integer", "minimum": 0},
                "facing_states_known": {"type": "integer", "minimum": 0},
            },
        },
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["metric", "kind", "unit", "opportunities", "actions", "suppressed"],
                "properties": {
                    "metric": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": [
                            KIND_OBSERVED_COUNT,
                            KIND_OBSERVED_FREQUENCY,
                            KIND_OBSERVED_VALUE,
                            KIND_MODEL_DERIVED,
                        ],
                    },
                    "unit": {"type": "string"},
                    "response": {"type": "string"},
                    "opportunities": {"type": ["integer", "null"], "minimum": 0},
                    "actions": {"type": ["integer", "null"], "minimum": 0},
                    "value": {"type": ["number", "null"]},
                    "rate": {"type": ["number", "null"]},
                    "frequency_bp": {"type": ["integer", "null"]},
                    "interval": {"type": ["object", "null"]},
                    "suppressed": {"type": "boolean"},
                },
            },
        },
        "breakdown": {"type": ["object", "null"]},
        "suppression": {
            "type": "object",
            "required": ["small_cell_threshold", "suppressed_observations", "suppressed_cells"],
            "properties": {
                "small_cell_threshold": {"type": "integer", "minimum": 0},
                "suppressed_observations": {"type": "integer", "minimum": 0},
                "suppressed_cells": {"type": "integer", "minimum": 0},
            },
        },
        "redactions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["field", "reason"],
                "properties": {"field": {"type": "string"}, "reason": {"type": "string"}},
            },
        },
        "notes": {"type": "array", "items": {"type": "string"}},
        "limits": {"type": "array", "items": {"type": "string"}},
        "disclosure_review": {"type": "object"},
    },
}


_OBSERVATION_KINDS: Final[frozenset[str]] = frozenset(
    {KIND_OBSERVED_COUNT, KIND_OBSERVED_FREQUENCY, KIND_OBSERVED_VALUE, KIND_MODEL_DERIVED},
)

#: The sections every observations document carries.
_REQUIRED_SECTIONS: Final[tuple[str, ...]] = (
    "generator",
    "population",
    "sample",
    "missingness",
    "observations",
    "suppression",
    "redactions",
    "notes",
    "limits",
    "disclosure_review",
)


def _check_version(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The schema id and version gate, refusals included."""
    if document.get("schema") != EXPORT_SCHEMA_ID:
        fail(f"unknown export schema {document.get('schema')!r}; expected {EXPORT_SCHEMA_ID!r}")
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        fail("schema_version must be an integer")
    if version > EXPORT_SCHEMA_VERSION:
        fail(
            f"export schema {version} is newer than {EXPORT_SCHEMA_VERSION}; "
            "upgrade fpdb-3 rather than reading it half-way",
        )
    if version < 1:
        fail(f"schema_version must be positive, not {version}")
    if document.get("kind") != "aggregate_population_observations":
        fail(f"unknown export kind {document.get('kind')!r}")


def _check_observations(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """Every observation carries a known metric kind."""
    observations = document["observations"]
    if not isinstance(observations, list):
        fail("observations must be a list")
    for observation in observations:
        if not isinstance(observation, Mapping) or "metric" not in observation or "kind" not in observation:
            fail("every observation needs a metric and a kind")
        if observation["kind"] not in _OBSERVATION_KINDS:
            fail(f"unknown observation kind {observation['kind']!r}")


def _check_sample(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The sample units are non-negative integers."""
    sample = document["sample"]
    if not isinstance(sample, Mapping):
        fail("sample must be an object")
    for key in ("decisions", "hands", "players", "sessions"):
        value = sample.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            fail(f"sample.{key} must be a non-negative integer")


def validate_export_document(document: Any, *, source: str = "") -> None:
    """The structural self-check of an observations document.

    Refuses a document this module did not write or cannot read: the wrong
    schema id, a version newer than this module understands, a missing
    section. The independent validator in the tests checks the same document
    against :data:`EXPORT_JSON_SCHEMA` with separate code, so the two cannot
    drift silently.
    """

    def fail(message: str) -> NoReturn:
        raise ValueError(f"{message} [{source}]" if source else message)

    if not isinstance(document, Mapping):
        fail(f"an export must be an object, got {type(document).__name__}")
    _check_version(document, fail)
    for key in _REQUIRED_SECTIONS:
        if key not in document:
            fail(f"the export is missing {key!r}")
    _check_observations(document, fail)
    _check_sample(document, fail)


def load_export(path: str | Path) -> dict[str, Any]:
    """Read an observations document back, refusing anything newer or unknown."""
    source = Path(path)
    document: dict[str, Any] = json.loads(source.read_text(encoding="utf-8"))
    validate_export_document(document, source=str(source))
    return document


def verify_manifest(manifest: Mapping[str, Any], document: Mapping[str, Any]) -> bool:
    """Whether a manifest's content hash matches the document it was handed with.

    The check a consumer runs before trusting an export: recompute the hash
    over the canonical document and compare. No secret, no network -- just the
    two files and this function.
    """
    claimed = manifest.get("content_hash")
    if not isinstance(claimed, str):
        return False
    return claimed == content_hash(document)


__all__ = [
    "CHECKTHROUGH_EXPORT_SCHEMA",
    "checkthrough_manifest",
    "EXPORT_JSON_SCHEMA",
    "EXPORT_SCHEMA_ID",
    "EXPORT_SCHEMA_VERSION",
    "GENERATOR_NAME",
    "KIND_MODEL_DERIVED",
    "KIND_OBSERVED_COUNT",
    "KIND_OBSERVED_FREQUENCY",
    "KIND_OBSERVED_VALUE",
    "COUNT_METRICS",
    "MODEL_DERIVED_METRICS",
    "canonical_json",
    "observation_kind",
    "content_hash",
    "load_export",
    "validate_export_document",
    "verify_manifest",
]
