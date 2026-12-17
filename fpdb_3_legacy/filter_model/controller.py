"""Draft, requested and displayed filter state with stale-request protection (#951, #1087).

Three states, never one: the *draft* the widgets describe and the user edits, the
*requested* population the last apply asked the database for, and the *displayed* one
whose results are on screen. They differ exactly when something went wrong -- a load
still running, one that failed, an answer for a request a newer apply has superseded --
and every rule here exists so that the chips and the exports describe what the reader
can see rather than what was last clicked.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from fpdb_3_legacy.filter_model.context import ReportCapabilities, Scope
from fpdb_3_legacy.filter_model.definitions import FilterDefinition, Kind, definitions_for
from fpdb_3_legacy.filter_model.state import (
    FilterState,
    Mode,
    Selection,
    default_value,
    reconcile,
    validate,
)

__all__ = ["ActiveFilter", "ApplyRequest", "FilterController", "LoadStatus"]


class LoadStatus(StrEnum):
    """Where the last logical load stands.

    ``LOADED`` covers a successful empty result: nothing matched is an answer about the
    requested population, not the absence of one. ``FAILED`` and ``CANCELLED`` are the
    opposite -- the query produced no result -- so the displayed population is still the
    previous load's, and a report must not present the failure as an empty population.
    """

    IDLE = "idle"
    LOADING = "loading"
    LOADED = "loaded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ApplyRequest:
    """One logical load: the population a report reads, tagged with its generation.

    ``hero`` is the resolved hero or hero profile the sidebar had selected -- it is
    compared by name and is not part of the criteria -- and ``window`` the date window
    this load resolved, so a query that runs after the poker day turned still reads the
    days the request froze (#1087). ``hero_data`` is the hero list's item data for the
    same selection: the reports resolve their players from it, so a query must read the
    one the request carries rather than the combo's current item.
    """

    generation: int
    state: FilterState
    scope: Scope
    hero: str = ""
    window: tuple[str, str] | None = None
    hero_data: Any = None


@dataclass(frozen=True)
class ActiveFilter:
    """A removable chip for a criterion of the *requested* population."""

    criterion: str
    count: int | None  # selected values for a multi-select; None otherwise
    value: Any


def _count(value: Any) -> int | None:
    """Selected values of a multi-select chip; ``None`` for any other criterion."""
    if not isinstance(value, Selection):
        return None
    if value.mode is Mode.SUBSET:
        return len(value.values)
    return 0 if value.mode is Mode.NONE else None


class FilterController:
    """Draft, requested and displayed filter state of one report."""

    def __init__(
        self,
        capabilities: ReportCapabilities,
        scope: Scope | None = None,
        state: FilterState | None = None,
    ) -> None:
        self.capabilities = capabilities
        self._scope = scope or capabilities.default_scope
        if self._scope not in capabilities.scopes:
            raise ValueError(f"{capabilities.report_id} does not support scope {self._scope.value}")
        self._draft = state or FilterState()
        # What an edit differs from before the first apply: the state and scope the
        # report was opened with, so opening a screen is not a pending change.
        self._start = self._draft
        self._start_scope = self._scope
        self._requested: ApplyRequest | None = None
        self._displayed: ApplyRequest | None = None
        self._status = LoadStatus.IDLE
        self._failure = ""
        self._generation = 0
        self._listeners: list[Callable[[], None]] = []

    # -- reading -------------------------------------------------------
    @property
    def scope(self) -> Scope:
        """Scope being edited."""
        return self._scope

    @property
    def draft(self) -> FilterState:
        """State being edited."""
        return self._draft

    @property
    def requested(self) -> ApplyRequest | None:
        """The last request, i.e. the population the database was asked for; ``None`` before the first apply."""
        return self._requested

    @property
    def displayed(self) -> ApplyRequest | None:
        """The request whose results are on screen; ``None`` until one succeeds."""
        return self._displayed

    @property
    def status(self) -> LoadStatus:
        """Where the last logical load stands."""
        return self._status

    @property
    def failure(self) -> str:
        """Why the last load produced no result; empty when it produced one."""
        return self._failure

    @property
    def is_dirty(self) -> bool:
        """True when the draft or its scope differs from what was requested."""
        if self._scope is not self.requested_scope:
            return True
        return self._normal(self._draft, self._scope) != self._normal(self._requested_state, self.requested_scope)

    @property
    def requested_scope(self) -> Scope:
        """Scope of the last apply, or of the state the report was opened with."""
        if self._requested is not None:
            return self._requested.scope
        return self._start_scope

    def definitions(self, *, requested: bool = False) -> tuple[FilterDefinition, ...]:
        """Criteria shown in the draft scope, or the requested one."""
        return definitions_for(self.capabilities, self.requested_scope if requested else self._scope)

    def value(self, criterion: str, *, requested: bool = False) -> Any:
        """Current value of a criterion, defaulted."""
        state = self._requested_state if requested else self._draft
        definition = self._definition(criterion, requested=requested)
        return state.get(criterion, default_value(definition))

    def subscribe(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` whenever the draft changes."""
        self._listeners.append(listener)

    # -- editing the draft ----------------------------------------------
    def set_value(self, criterion: str, value: Any) -> None:
        """Validate and set a criterion in the draft."""
        validate(self._definition(criterion), value)
        self._draft = self._draft.with_value(criterion, value)
        self._notify()

    def replace_draft(self, state: FilterState) -> tuple[str, ...]:
        """Take ``state`` as the draft, for a view that is the source of the edits.

        A value that is not valid for its criterion, or a criterion this report
        does not have in this scope, is left out and returned: the view can be
        caught mid-edit (a custom period whose end is before its start).
        """
        known = {d.id: d for d in self.definitions()}
        values: dict[str, Any] = {}
        rejected: list[str] = []
        for criterion, value in state.as_dict().items():
            definition = known.get(criterion)
            if definition is None:
                continue
            try:
                validate(definition, value)
            except ValueError:
                rejected.append(criterion)
                value = self._draft.get(criterion, default_value(definition))
            values[criterion] = value
        draft = FilterState.of(values)
        if draft != self._draft:
            self._draft = draft
            self._notify()
        return tuple(rejected)

    def clear(self, criterion: str) -> None:
        """Back to the criterion's default, as a pending change."""
        definition = self._definition(criterion)
        self._draft = self._draft.with_value(criterion, default_value(definition))
        self._notify()

    def reset(self) -> None:
        """Drop every draft value back to its default."""
        self._draft = FilterState()
        self._notify()

    def set_scope(self, scope: Scope) -> tuple[str, ...]:
        """Switch scope; returns the criteria dropped because they do not apply there."""
        if scope is self._scope:
            return ()
        if not self.capabilities.scope_switchable or scope not in self.capabilities.scopes:
            raise ValueError(f"{self.capabilities.report_id} cannot switch to {scope.value}")
        self._scope = scope
        keep = {d.id for d in self.definitions()}
        dropped = tuple(k for k in self._draft.criteria() if k not in keep)
        self._draft = self._draft.without(dropped)
        self._notify()
        return dropped

    def reconcile_options(self, options: Mapping[str, Sequence[str]]) -> dict[str, tuple[str, ...]]:
        """Fit the draft to refreshed options; returns the unavailable values per criterion.

        The requested and displayed states are left alone: they describe the population
        that was queried, which the database no longer being able to offer a value does
        not change.
        """
        unavailable: dict[str, tuple[str, ...]] = {}
        for definition in self.definitions():
            key = definition.options_key
            current = self._draft.get(definition.id)
            if definition.kind is not Kind.MULTI or key is None or key not in options or current is None:
                continue
            fitted, lost = reconcile(current, options[key])
            if lost:
                unavailable[definition.id] = lost
                self._draft = self._draft.with_value(definition.id, fitted)
        if unavailable:
            self._notify()
        return unavailable

    # -- applying -------------------------------------------------------
    def apply(
        self,
        *,
        state: FilterState | None = None,
        hero: str = "",
        window: tuple[str, str] | None = None,
        hero_data: Any = None,
    ) -> ApplyRequest:
        """Freeze the population to query; exactly one generation per apply.

        ``state`` is the draft by default. Passing one applies that population instead,
        which is how removing an applied chip re-reads what is on screen without
        committing the edits the user made elsewhere (#1087).
        """
        self._generation += 1
        self._requested = ApplyRequest(
            generation=self._generation,
            state=self._draft if state is None else state,
            scope=self._scope,
            hero=hero,
            window=window,
            hero_data=hero_data,
        )
        self._status = LoadStatus.LOADING
        self._failure = ""
        return self._requested

    def is_current(self, request: ApplyRequest) -> bool:
        """False for a response of an older apply: it must not overwrite newer results."""
        return request.generation == self._generation

    def mark_displayed(self, request: ApplyRequest) -> bool:
        """``request``'s results -- rows, a plot, or an empty result -- are what is shown.

        Returns False for a superseded request: an answer that arrives after a newer
        apply, a hero switch or the closing of its tab describes a population nobody is
        looking at any more, and must not become the displayed one.
        """
        if not self._accepts(request):
            return False
        self._displayed = request
        self._status = LoadStatus.LOADED
        self._failure = ""
        return True

    def mark_failed(self, request: ApplyRequest, reason: str = "") -> bool:
        """``request`` produced no result: the displayed population stays the previous one."""
        if not self._accepts(request):
            return False
        self._status = LoadStatus.FAILED
        self._failure = reason
        return True

    def mark_cancelled(self, request: ApplyRequest, reason: str = "") -> bool:
        """``request`` was abandoned before answering: the previous view stands, nothing was shown."""
        if not self._accepts(request):
            return False
        self._status = LoadStatus.CANCELLED
        self._failure = reason
        return True

    def is_displayed(self, request: ApplyRequest) -> bool:
        """Whether ``request``'s results are the ones on screen."""
        return self._displayed is not None and self._displayed.generation == request.generation

    def differs_from_displayed(self, state: FilterState, scope: Scope) -> bool:
        """Whether ``state`` in ``scope`` selects another population than the one on screen.

        False when nothing from this sidebar is displayed: there is then no population to
        differ from, which is what a report showing another tab's selection relies on.
        """
        displayed = self._displayed
        if displayed is None:
            return False
        if scope is not displayed.scope:
            return True
        return self._normal(state, scope) != self._normal(displayed.state, displayed.scope)

    def differing_criteria(self, state: FilterState, scope: Scope) -> tuple[str, ...]:
        """Which criteria make ``state`` ask for another population than the one on screen.

        The same comparison as :meth:`differs_from_displayed`, criterion by criterion:
        a bar that has to say *what* is not applied can name them instead of only
        reporting that something is (#1089). The order is the report's own, so the
        names read like the sidebar. Empty when another scope is on screen: every
        criterion of this one differs then, which names nothing useful.
        """
        displayed = self._displayed
        if displayed is None or scope is not displayed.scope:
            return ()
        before = self._normal(displayed.state, displayed.scope)
        after = self._normal(state, scope)
        return tuple(key for key in dict.fromkeys([*before, *after]) if before.get(key) != after.get(key))

    def clear_displayed(self) -> None:
        """Forget the displayed population: what is on screen no longer comes from these filters.

        Used by a report showing a selection another tab sent, and by one that had to tear
        its view down for a failed load: neither is the result of the sidebar. The status
        is left as it stands, so a load that failed still says so.
        """
        self._displayed = None

    def active_filters(self) -> tuple[ActiveFilter, ...]:
        """Chips for what was requested: non-default population criteria only."""
        state = self._requested_state
        chips: list[ActiveFilter] = []
        for definition in self.definitions(requested=True):
            if definition.display_option:
                continue
            value = state.get(definition.id, default_value(definition))
            if value != default_value(definition):
                chips.append(ActiveFilter(definition.id, _count(value), value))
        return tuple(chips)

    # -- internals ------------------------------------------------------
    @property
    def _requested_state(self) -> FilterState:
        """The state last requested, or the one the report was opened with."""
        return self._requested.state if self._requested is not None else self._start

    def _accepts(self, request: ApplyRequest) -> bool:
        """True when ``request`` is still the newest one and nothing has abandoned it.

        A cancelled request is finished for good -- its tab is closing, or its worker was
        superseded -- so an answer that arrives afterwards has no view left to become.
        """
        if self._requested is None or request.generation != self._requested.generation:
            return False
        return self._status is not LoadStatus.CANCELLED

    def _definition(self, criterion: str, *, requested: bool = False) -> FilterDefinition:
        for definition in self.definitions(requested=requested):
            if definition.id == criterion:
                return definition
        scope = self.requested_scope if requested else self._scope
        raise KeyError(f"{criterion!r} is not a criterion of {self.capabilities.report_id} in {scope.value}")

    def _normal(self, state: FilterState, scope: Scope) -> dict[str, Any]:
        """State without values equal to their default, so a reset-to-default is not dirty."""
        out = {}
        for definition in definitions_for(self.capabilities, scope):
            value = state.get(definition.id, default_value(definition))
            if value != default_value(definition):
                out[definition.id] = value
        return out

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()
