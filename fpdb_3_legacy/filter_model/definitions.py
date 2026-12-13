"""Filter definitions: stable ids, kinds, defaults and where each applies (#951)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from fpdb_3_legacy.filter_model.context import ReportCapabilities, Scope
from fpdb_3_legacy.i18n import N_

__all__ = ["REGISTRY", "FilterDefinition", "Kind", "definition", "definitions_for"]


class Kind(StrEnum):
    """The shape of a criterion's value."""

    SINGLE = "single"  # one value (hero, tournament format)
    MULTI = "multi"  # all / none / subset
    RANGE = "range"  # inclusive from-to (seats)
    PERIOD = "period"  # preset or custom dates
    CARDS = "cards"  # starting-hand grid


@dataclass(frozen=True)
class FilterDefinition:  # pylint: disable=too-many-instance-attributes
    """One criterion. ``label`` is a msgid; state never holds translated text."""

    id: str
    kind: Kind
    label: str
    scopes: frozenset[Scope]
    priority: int  # lower is shown first
    advanced: bool = False
    display_option: bool = False  # grouping / series, not a population predicate
    depends_on: tuple[str, ...] = ()
    options_key: str | None = None


_BOTH = frozenset(Scope)
_CASH = frozenset({Scope.CASH})
_TOUR = frozenset({Scope.TOURNAMENT})

REGISTRY: tuple[FilterDefinition, ...] = (
    FilterDefinition("hero", Kind.SINGLE, N_("Hero"), _BOTH, 10, options_key="heroes"),
    FilterDefinition("sites", Kind.MULTI, N_("Sites"), _BOTH, 20, depends_on=("hero",), options_key="sites"),
    FilterDefinition("games", Kind.MULTI, N_("Games"), _BOTH, 30, depends_on=("hero", "sites"), options_key="games"),
    FilterDefinition("tourney_type", Kind.MULTI, N_("Type"), _BOTH, 35, options_key="tourney_types"),
    FilterDefinition(
        "stakes", Kind.MULTI, "Stakes", _CASH, 40, depends_on=("hero", "sites", "games"), options_key="stakes"
    ),
    FilterDefinition("buyin", Kind.MULTI, N_("Buy-in"), _TOUR, 40, depends_on=("hero", "sites"), options_key="buyins"),
    FilterDefinition("tourney_format", Kind.SINGLE, N_("Format"), _TOUR, 45),
    FilterDefinition(
        "currencies", Kind.MULTI, "Currency", _BOTH, 50, depends_on=("hero", "sites"), options_key="currencies"
    ),
    FilterDefinition("period", Kind.PERIOD, N_("Period"), _BOTH, 60),
    FilterDefinition("positions", Kind.MULTI, N_("Positions"), _BOTH, 100, advanced=True, options_key="positions"),
    FilterDefinition("seats", Kind.RANGE, N_("Number of players"), _BOTH, 110, advanced=True),
    FilterDefinition(
        "tourney_category", Kind.MULTI, "Category", _TOUR, 120, advanced=True, options_key="tourney_categories"
    ),
    FilterDefinition(
        "tourney_limit", Kind.MULTI, "Limit type", _TOUR, 125, advanced=True, options_key="tourney_limits"
    ),
    FilterDefinition("cards", Kind.CARDS, N_("Hole cards"), _BOTH, 130, advanced=True),
    FilterDefinition("group_by", Kind.MULTI, N_("Grouping"), _BOTH, 200, display_option=True, options_key="groups"),
    FilterDefinition(
        "graph_ops", Kind.MULTI, N_("Graph series"), _BOTH, 210, display_option=True, options_key="graph_ops"
    ),
)

_BY_ID = {d.id: d for d in REGISTRY}


def definition(criterion_id: str) -> FilterDefinition:
    """The registered definition for an id."""
    return _BY_ID[criterion_id]


def definitions_for(caps: ReportCapabilities, scope: Scope | None = None) -> tuple[FilterDefinition, ...]:
    """The definitions a report shows in a scope, in display order.

    A cash report never gets buy-ins; a tournament report never gets stakes.
    """
    active = scope or caps.default_scope
    chosen = [d for d in REGISTRY if caps.supports(d.id) and active in d.scopes]
    return tuple(sorted(chosen, key=lambda d: d.priority))
