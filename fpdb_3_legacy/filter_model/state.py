"""Immutable, Qt-free filter state (#951).

State holds canonical ids only, never translated labels. A multi-value
criterion is explicitly ALL (unrestricted, including options discovered
later), NONE (matches nothing) or a SUBSET.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from fpdb_3_legacy.filter_model.definitions import FilterDefinition, Kind

__all__ = [
    "PERIOD_PRESETS",
    "FilterState",
    "Mode",
    "PeriodValue",
    "RangeValue",
    "Selection",
    "default_value",
    "freeze",
    "reconcile",
    "validate",
]


class Mode(StrEnum):
    """How a multi-value criterion selects."""

    ALL = "all"
    NONE = "none"
    SUBSET = "subset"


@dataclass(frozen=True)
class Selection:
    """All, none, or an explicit subset of canonical ids."""

    mode: Mode = Mode.ALL
    values: tuple[str, ...] = ()

    @classmethod
    def all(cls) -> Selection:
        """Unrestricted, including options discovered later."""
        return cls(Mode.ALL)

    @classmethod
    def none(cls) -> Selection:
        """Matches nothing."""
        return cls(Mode.NONE)

    @classmethod
    def subset(cls, values: Iterable[str]) -> Selection:
        """An explicit subset; no values at all is NONE, never ALL."""
        unique = tuple(dict.fromkeys(values))
        return cls(Mode.SUBSET, unique) if unique else cls.none()

    def contains(self, value: str) -> bool:
        """Whether ``value`` is selected."""
        return self.mode is Mode.ALL or (self.mode is Mode.SUBSET and value in self.values)

    def resolve(self, options: Sequence[str]) -> tuple[str, ...]:
        """The concrete values this selects among ``options`` (what a query binds)."""
        if self.mode is Mode.ALL:
            return tuple(options)
        if self.mode is Mode.NONE:
            return ()
        return tuple(v for v in options if v in self.values)


PERIOD_PRESETS: tuple[str, ...] = (
    "all",
    "today",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "this_month",
    "this_year",
    "custom",
)


@dataclass(frozen=True)
class PeriodValue:
    """A relative preset, or custom ISO dates; presets stay relative when saved."""

    preset: str = "all"
    start: str | None = None  # ISO yyyy-mm-dd, custom only
    end: str | None = None


@dataclass(frozen=True)
class RangeValue:
    """Inclusive bounds; ``None`` is open."""

    low: int | None = None
    high: int | None = None


def default_value(definition: FilterDefinition) -> Any:
    """The value a criterion has when nothing was set."""
    return {
        Kind.MULTI: Selection.all(),
        Kind.RANGE: RangeValue(),
        Kind.PERIOD: PeriodValue(),
    }.get(definition.kind)


def validate(definition: FilterDefinition, value: Any) -> None:
    """Raise ``ValueError`` if ``value`` cannot be this criterion's value."""
    kind = definition.kind
    if kind is Kind.MULTI:
        ok = isinstance(value, Selection)
    elif kind is Kind.RANGE:
        ok = isinstance(value, RangeValue)
        if ok and value.low is not None and value.high is not None and value.low > value.high:
            raise ValueError(f"{definition.id}: low > high")
    elif kind is Kind.PERIOD:
        ok = isinstance(value, PeriodValue) and value.preset in PERIOD_PRESETS
        if ok and value.preset == "custom":
            if not (value.start and value.end):
                raise ValueError(f"{definition.id}: custom period needs both dates")
            if value.start > value.end:
                raise ValueError(f"{definition.id}: from is after to")
    elif kind is Kind.SINGLE:
        ok = value is None or isinstance(value, str)
    else:
        ok = True
    if not ok:
        raise ValueError(f"{definition.id}: unsupported value {value!r}")


def freeze(value: Any) -> Any:
    """An immutable, hashable copy of ``value``, so an applied state cannot be edited through it.

    Mappings become sorted ``(key, value)`` tuples, lists tuples and sets frozensets.
    """
    if isinstance(value, Mapping):
        return tuple(sorted(((k, freeze(v)) for k, v in value.items()), key=lambda kv: str(kv[0])))
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(freeze(v) for v in value)
    return value


@dataclass(frozen=True)
class FilterState:
    """criterion id -> value; absent means the criterion's default."""

    _items: tuple[tuple[str, Any], ...] = field(default=())

    @classmethod
    def of(cls, values: Mapping[str, Any]) -> FilterState:
        """Build a state, freezing mutable values."""
        return cls(tuple(sorted((k, freeze(v)) for k, v in values.items())))

    def as_dict(self) -> dict[str, Any]:
        """A mutable copy of the items."""
        return dict(self._items)

    def criteria(self) -> tuple[str, ...]:
        """Ids of the criteria that hold a value."""
        return tuple(k for k, _ in self._items)

    def get(self, criterion: str, default: Any = None) -> Any:
        """The value of ``criterion``, or ``default``."""
        return self.as_dict().get(criterion, default)

    def with_value(self, criterion: str, value: Any) -> FilterState:
        """A copy with ``criterion`` set."""
        data = self.as_dict()
        data[criterion] = value
        return FilterState.of(data)

    def without(self, criteria: Iterable[str]) -> FilterState:
        """A copy without ``criteria``."""
        drop = set(criteria)
        return FilterState.of({k: v for k, v in self._items if k not in drop})


def reconcile(selection: Selection, options: Sequence[str]) -> tuple[Selection, tuple[str, ...]]:
    """Fit a selection to refreshed options without broadening it.

    ALL and NONE are kept as they are. A subset keeps the values that still
    exist; those that vanished are returned as unavailable. A subset that loses
    everything becomes NONE, never ALL.
    """
    if selection.mode is not Mode.SUBSET:
        return selection, ()
    present = set(options)
    kept = tuple(v for v in selection.values if v in present)
    lost = tuple(v for v in selection.values if v not in present)
    return Selection.subset(kept), lost
