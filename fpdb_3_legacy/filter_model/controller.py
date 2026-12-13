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
    generation: int
    state: FilterState
    scope: Scope


@dataclass(frozen=True)
class ActiveFilter:
    """A removable chip for a criterion of the *applied* population."""

    criterion: str
    count: int | None  # selected values for a multi-select; None otherwise
    value: Any


class FilterController:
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
        self._generation = 0
        self._listeners: list[Callable[[], None]] = []

    # -- reading -------------------------------------------------------
    @property
    def scope(self) -> Scope:
        return self._scope

    @property
    def draft(self) -> FilterState:
        return self._draft

    @property
    def applied(self) -> FilterState:
        return self._applied

    @property
    def is_dirty(self) -> bool:
        return self._normal(self._draft) != self._normal(self._applied)

    def definitions(self) -> tuple[FilterDefinition, ...]:
        return definitions_for(self.capabilities, self._scope)

    def value(self, criterion: str, *, applied: bool = False) -> Any:
        state = self._applied if applied else self._draft
        definition = self._definition(criterion)
        return state.get(criterion, default_value(definition))

    def subscribe(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    # -- editing the draft ----------------------------------------------
    def set_value(self, criterion: str, value: Any) -> None:
        validate(self._definition(criterion), value)
        self._draft = self._draft.with_value(criterion, value)
        self._notify()

    def clear(self, criterion: str) -> None:
        """Back to the criterion's default, as a pending change."""
        definition = self._definition(criterion)
        self._draft = self._draft.with_value(criterion, default_value(definition))
        self._notify()

    def reset(self) -> None:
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
        dropped = tuple(k for k, _ in self._draft._items if k not in keep)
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
        return ApplyRequest(self._generation, self._applied, self._scope)

    def is_current(self, request: ApplyRequest) -> bool:
        """False for a response of an older apply: it must not overwrite newer results."""
        return request.generation == self._generation

    def active_filters(self) -> tuple[ActiveFilter, ...]:
        """Chips for what was applied: non-default population criteria only."""
        chips: list[ActiveFilter] = []
        for definition in self.definitions():
            if definition.display_option:
                continue
            value = self._applied.get(definition.id, default_value(definition))
            if value == default_value(definition):
                continue
            count = len(value.values) if isinstance(value, Selection) and value.mode is Mode.SUBSET else None
            if isinstance(value, Selection) and value.mode is Mode.NONE:
                count = 0
            chips.append(ActiveFilter(definition.id, count, value))
        return tuple(chips)

    # -- internals ------------------------------------------------------
    def _definition(self, criterion: str) -> FilterDefinition:
        for definition in self.definitions():
            if definition.id == criterion:
                return definition
        raise KeyError(f"{criterion!r} is not a criterion of {self.capabilities.report_id} in {self._scope.value}")

    def _normal(self, state: FilterState) -> dict[str, Any]:
        """State without values equal to their default, so a reset-to-default is not dirty."""
        out = {}
        for definition in self.definitions():
            value = state.get(definition.id, default_value(definition))
            if value != default_value(definition):
                out[definition.id] = value
        return out

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()
