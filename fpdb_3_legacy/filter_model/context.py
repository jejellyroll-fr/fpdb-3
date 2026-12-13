"""Report context and capabilities for the filter sidebar (#951).

Qt-free: nothing here imports a widget or touches the database.

Scope (cash or tournament), start mechanism (scheduled or sit & go) and table
structure (single or multi-table) are independent: a multi-table sit & go
exists, so "MTT" and "SNG" are never one enum. Metadata fpdb does not hold is
``UNKNOWN`` and is never inferred from a name; a missing flag is not a
freezeout. ``getTourneyFormat()`` keeps its own contract (all, knockout,
freezeout) in :mod:`fpdb_3_legacy.tourney_format`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

__all__ = [
    "CRITERION_BY_DISPLAY_FLAG",
    "ReportCapabilities",
    "Scope",
    "StartMechanism",
    "TableStructure",
    "capabilities_from_display",
]


class Scope(StrEnum):
    """Whether a report reads cash-game or tournament hands."""

    CASH = "cash"
    TOURNAMENT = "tournament"


class StartMechanism(StrEnum):
    """How a tournament starts."""

    SCHEDULED = "scheduled"
    SIT_AND_GO = "sng"
    UNKNOWN = "unknown"


class TableStructure(StrEnum):
    """Number of tables a tournament is played on."""

    SINGLE = "single"
    MULTI = "multi"
    UNKNOWN = "unknown"


# The legacy ``display`` flags of ``Filters`` -> the criterion each one shows.
CRITERION_BY_DISPLAY_FLAG: dict[str, str] = {
    "Heroes": "hero",
    "Sites": "sites",
    "Games": "games",
    "Tourney": "tourney_type",
    "TourneyCat": "tourney_category",
    "TourneyLim": "tourney_limit",
    "TourneyBuyin": "buyin",
    "TourneyFormat": "tourney_format",
    "Currencies": "currencies",
    "Limits": "stakes",
    "Positions": "positions",
    "Seats": "seats",
    "Dates": "period",
    "Cards": "cards",
    # Display options, not population predicates.
    "GraphOps": "graph_ops",
    "Groups": "group_by",
}

_USE_TYPE_SCOPE: dict[str, Scope] = {"ring": Scope.CASH, "tour": Scope.TOURNAMENT}


@dataclass(frozen=True)
class ReportCapabilities:
    """What one report can filter on."""

    report_id: str
    scopes: frozenset[Scope]
    criteria: frozenset[str]
    # True only when the underlying view can switch scope; never added to a
    # single-scope report.
    scope_switchable: bool = False

    def supports(self, criterion: str) -> bool:
        """Whether the report offers ``criterion``."""
        return criterion in self.criteria

    @property
    def default_scope(self) -> Scope:
        """Cash when supported, else tournament."""
        return Scope.CASH if Scope.CASH in self.scopes else Scope.TOURNAMENT


def capabilities_from_display(report_id: str, display: Mapping[str, Any]) -> ReportCapabilities:
    """Adapt the legacy ``display`` flags of a report to capabilities."""
    criteria = frozenset(criterion for flag, criterion in CRITERION_BY_DISPLAY_FLAG.items() if display.get(flag))
    scope = _USE_TYPE_SCOPE.get(str(display.get("UseType", "")))
    if scope is not None:
        return ReportCapabilities(report_id, frozenset({scope}), criteria, scope_switchable=False)
    # No UseType: the report reads both. It exposes a switch only if it shows the
    # ring/tourney type boxes itself.
    return ReportCapabilities(
        report_id,
        frozenset(Scope),
        criteria,
        scope_switchable="tourney_type" in criteria,
    )
