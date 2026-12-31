"""A scoped, post-session comparison for Study Explorer.

The caller supplies the field population independently of the Hero export.
The scope token binds both to the same public selection and spot. No strategy
is inferred for field players, and the original selection is retained for Back.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.research_advisor_reference import AdvisorRake, references_from_advisor
from fpdb_3_legacy.research_export_manifest import content_hash
from fpdb_3_legacy.research_matched_frequency import (
    DecisionContext,
    DecisionRules,
    FieldDecision,
    FieldFrequency,
    MatchedFrequency,
    compare_matched_frequency,
    field_frequency,
)
from fpdb_3_legacy.research_preflop_opportunities import SPOTS
from fpdb_3_legacy.study_navigation import LocalContext


@dataclass(frozen=True)
class ComparisonScope:
    """Public filters as echoed in the opportunity export, and one spot."""

    spot: str
    filters: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "filters", LocalContext(self.filters))

    @property
    def token(self) -> str:
        if self.spot not in SPOTS:
            raise ValueError("unsupported comparison spot")
        return content_hash({"spot": self.spot, "filters": dict(self.filters)})


@dataclass(frozen=True)
class ScopedFrequency:
    """The return context stays local and is never part of a provider response."""

    scope: ComparisonScope
    target: str
    comparison: MatchedFrequency
    field: FieldFrequency | None
    return_context: Any


def scoped_frequency(
    scope: ComparisonScope, document: Mapping[str, Any], manifest: Mapping[str, Any],
    response: Mapping[str, Any], *, target: str, generation: str, context_id: str,
    rules_for: Callable[[Mapping[str, Any]], DecisionRules],
    rake_for: Callable[[DecisionContext], AdvisorRake],
    field_rows: Iterable[FieldDecision] | None, return_context: Any,
) -> ScopedFrequency:
    """Compare only an export of the selected public scope.

    A missing field source is distinct from an observed zero denominator.
    A field source with another scope is rejected instead of pooled.
    """
    token = scope.token
    selection = document.get("selection")
    if (not isinstance(selection, Mapping) or selection.get("spots") != [scope.spot]
            or selection.get("filters") != dict(scope.filters)):
        raise ValueError("opportunity export does not match the selected scope")
    if any(d.get("spot") != scope.spot for d in document.get("decisions", ())):
        raise ValueError("opportunity export contains another spot")
    if target not in {"Fold", "Check", "Call", "Raise", "AllIn"}:
        raise ValueError("unsupported target action")
    observed, references = references_from_advisor(
        document, manifest, response, rules_for=rules_for, rake_for=rake_for,
        generation=generation, context_id=context_id,
    )
    comparison = compare_matched_frequency(
        observed, references, manifest_digest=str(manifest["content_hash"]),
        generation=generation, target=target,
    )
    field = None
    if field_rows is not None:
        rows = tuple(field_rows)
        if any(row.public_scope != token for row in rows):
            raise ValueError("field population does not match the selected scope")
        field = field_frequency(rows, public_scope=token, target=target)
    return ScopedFrequency(scope, target, comparison, field, return_context)
