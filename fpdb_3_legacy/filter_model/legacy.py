"""Bridge between :class:`FilterState` and the legacy ``Filters`` getters (#951).

The legacy getters return the *checked* values, so ALL and an explicit full
subset are indistinguishable there. Reading therefore needs the offered
options: everything checked is ALL, nothing checked is NONE. Writing resolves
ALL to the whole option list, which is what the legacy getters would report.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fpdb_3_legacy.filter_model.context import ReportCapabilities
from fpdb_3_legacy.filter_model.state import FilterState, RangeValue, Selection

__all__ = ["LEGACY_GETTERS", "from_legacy", "to_legacy"]

# criterion id -> legacy getter returning a list of checked values.
LEGACY_GETTERS: dict[str, str] = {
    "sites": "getSites",
    "games": "getGames",
    "stakes": "getLimits",
    "currencies": "getCurrencies",
    "positions": "getPositions",
    "tourney_type": "getTourneyTypes",
    "tourney_category": "getTourneyCat",
    "tourney_limit": "getTourneyLim",
    "buyin": "getTourneyBuyin",
    "group_by": "getGroups",
    "graph_ops": "getGraphOps",
}

_OPTIONS_KEY: dict[str, str] = {
    "sites": "sites",
    "games": "games",
    "stakes": "stakes",
    "currencies": "currencies",
    "positions": "positions",
    "tourney_type": "tourney_types",
    "tourney_category": "tourney_categories",
    "tourney_limit": "tourney_limits",
    "buyin": "buyins",
    "group_by": "groups",
    "graph_ops": "graph_ops",
}


def _selection(checked: Sequence[str], options: Sequence[str] | None) -> Selection:
    if not checked:
        return Selection.none()
    if options is not None and set(options) <= set(checked):
        return Selection.all()
    return Selection.subset(checked)


def from_legacy(source: Any, caps: ReportCapabilities, options: Mapping[str, Sequence[str]]) -> FilterState:
    """Snapshot the criteria a report supports from its ``Filters`` getters."""
    values: dict[str, Any] = {}
    for criterion, getter in LEGACY_GETTERS.items():
        if caps.supports(criterion) and hasattr(source, getter):
            values[criterion] = _selection(getattr(source, getter)(), options.get(_OPTIONS_KEY[criterion]))
    if caps.supports("tourney_format") and hasattr(source, "getTourneyFormat"):
        fmt = source.getTourneyFormat()
        values["tourney_format"] = None if fmt == "all" else fmt
    if caps.supports("seats") and hasattr(source, "getSeats"):
        seats = source.getSeats()
        values["seats"] = RangeValue(seats.get("from"), seats.get("to"))
    return FilterState.of(values)


def to_legacy(state: FilterState, caps: ReportCapabilities, options: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    """What each legacy getter would return for ``state``."""
    out: dict[str, Any] = {}
    for criterion, getter in LEGACY_GETTERS.items():
        if not caps.supports(criterion):
            continue
        selection = state.get(criterion, Selection.all())
        out[getter] = list(selection.resolve(options.get(_OPTIONS_KEY[criterion], ())))
    if caps.supports("tourney_format"):
        out["getTourneyFormat"] = state.get("tourney_format") or "all"
    if caps.supports("seats"):
        seats = state.get("seats", RangeValue())
        out["getSeats"] = {k: v for k, v in (("from", seats.low), ("to", seats.high)) if v is not None}
    return out
