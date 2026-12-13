"""Draft/applied filter state with stale-request protection (#951). Qt-free."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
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

__all__ = ["ActiveFilter", "ApplyRequest", "FilterController"]


@dataclass(frozen=True)
class ApplyRequest:
    """One apply: the frozen state and scope, tagged with its generation."""

    generation: int
    state: FilterState
    scope: Scope


@dataclass(frozen=True)
class ActiveFilter:
    """A removable chip for a criterion of the *applied* population."""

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
    """Draft and applied filter state of one report."""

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
        self._applied = self._draft
        self._applied_scope = self._scope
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
    def applied(self) -> FilterState:
        """State last applied, i.e. the queried population."""
        return self._applied

    @property
    def is_dirty(self) -> bool:
        """True when the draft or its scope differs from what was applied."""
        if self._scope is not self._applied_scope:
            return True
        return self._normal(self._draft, self._scope) != self._normal(self._applied, self._applied_scope)

    @property
    def applied_scope(self) -> Scope:
        """Scope of the last apply."""
        return self._applied_scope

    def definitions(self, *, applied: bool = False) -> tuple[FilterDefinition, ...]:
        """Criteria shown in the draft scope, or the applied one."""
        return definitions_for(self.capabilities, self._applied_scope if applied else self._scope)

    def value(self, criterion: str, *, applied: bool = False) -> Any:
        """Current value of a criterion, defaulted."""
        state = self._applied if applied else self._draft
        definition = self._definition(criterion, applied=applied)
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

        The applied state is left alone: it describes the population last queried.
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
    def apply(self) -> ApplyRequest:
        """Freeze the draft as the population to query; one request per apply."""
        self._generation += 1
        self._applied = self._draft
        self._applied_scope = self._scope
        return ApplyRequest(self._generation, self._applied, self._applied_scope)

    def is_current(self, request: ApplyRequest) -> bool:
        """False for a response of an older apply: it must not overwrite newer results."""
        return request.generation == self._generation

    def active_filters(self) -> tuple[ActiveFilter, ...]:
        """Chips for what was applied: non-default population criteria only."""
        chips: list[ActiveFilter] = []
        for definition in self.definitions(applied=True):
            if definition.display_option:
                continue
            value = self._applied.get(definition.id, default_value(definition))
            if value != default_value(definition):
                chips.append(ActiveFilter(definition.id, _count(value), value))
        return tuple(chips)

    # -- internals ------------------------------------------------------
    def _definition(self, criterion: str, *, applied: bool = False) -> FilterDefinition:
        for definition in self.definitions(applied=applied):
            if definition.id == criterion:
                return definition
        scope = self._applied_scope if applied else self._scope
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
