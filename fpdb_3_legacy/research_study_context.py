"""Validate editable Study Explorer filters before applying them to a study.

Catalog scope and the study definition remain separate from this editor.
The query engine owns the interpretation of the resulting typed filters.
"""
from __future__ import annotations

import math
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from typing import Any


class ContextError(ValueError):
    """An invalid draft, with the field that needs attention."""

    def __init__(self, field: str, reason: str) -> None:
        super().__init__(reason)
        self.field = field
        self.reason = reason


def _stake(value: str, field: str) -> float | None:
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", value):
        raise ContextError(field, "invalid-number")
    # A separator followed by three digits can denote a thousands group.
    if re.fullmatch(r"[1-9][0-9]{0,2}[.,][0-9]{3}", value):
        raise ContextError(field, "ambiguous-number")
    number = float(value.replace(",", "."))
    if not math.isfinite(number):
        raise ContextError(field, "invalid-number")
    return number


def _date(value: str, field: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ContextError(field, "invalid-date")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ContextError(field, "invalid-date") from exc


@dataclass(frozen=True)
class AppliedContext:
    """A validated snapshot. Bounds are inclusive in the existing query engine."""

    table_size: int | None = None
    hero: bool | None = None
    player: str | None = None
    stake_min: float | None = None
    stake_max: float | None = None
    date_from: str | None = None
    date_to: str | None = None

    def filters(self) -> dict[str, Any]:
        """Return fresh values in the existing Research filter vocabulary."""
        result: dict[str, Any] = {}
        if self.table_size is not None:
            result["max_seats"] = [self.table_size, self.table_size]
        if self.hero is not None:
            result["hero"] = self.hero
        if self.player:
            result["player"] = self.player
        if self.stake_min is not None or self.stake_max is not None:
            result["stake_bb"] = [self.stake_min, self.stake_max]
        if self.date_from:
            result["date_from"] = self.date_from
        if self.date_to:
            # Hands.startTime is stored to seconds. Include the whole final day.
            result["date_to"] = f"{self.date_to} 23:59:59"
        return result


@dataclass
class ContextDraft:
    """Uncommitted UI values, including incomplete text while editing."""

    table_size: int | None = None
    hero: bool | None = None
    player: str = ""
    stake_min: str = ""
    stake_max: str = ""
    date_from: str = ""
    date_to: str = ""

    def validate(self, *, locked_table_size: int | None = None, known_hero_name: str | None = None) -> AppliedContext:
        if self.table_size is not None and (not isinstance(self.table_size, int) or isinstance(self.table_size, bool) or self.table_size < 1):
            raise ContextError("table_size", "invalid-table")
        if locked_table_size is not None and self.table_size not in (None, locked_table_size):
            raise ContextError("table_size", "locked-table")
        if self.hero is not None and not isinstance(self.hero, bool):
            raise ContextError("hero", "invalid-side")
        player = self.player.strip() or None
        if player and known_hero_name and self.hero is not None:
            is_hero = player.casefold() == known_hero_name.strip().casefold()
            if is_hero != self.hero:
                raise ContextError("player", "incompatible-side")
        low, high = _stake(self.stake_min, "stake_min"), _stake(self.stake_max, "stake_max")
        if low is not None and high is not None and low > high:
            raise ContextError("stake_max", "reversed-range")
        start, end = _date(self.date_from, "date_from"), _date(self.date_to, "date_to")
        if start is not None and end is not None and start > end:
            raise ContextError("date_to", "reversed-range")
        return AppliedContext(self.table_size or locked_table_size, self.hero, player, low, high, start, end)


class ContextEditor:
    """Keep the last valid snapshot intact until an entire draft is valid."""

    def __init__(self, *, locked_table_size: int | None = None, known_hero_name: str | None = None) -> None:
        self.locked_table_size = locked_table_size
        self.known_hero_name = known_hero_name
        self._committed = ContextDraft()
        self.draft = ContextDraft()
        self.applied = self._validate(self.draft)

    def _validate(self, draft: ContextDraft) -> AppliedContext:
        return draft.validate(locked_table_size=self.locked_table_size, known_hero_name=self.known_hero_name)

    @property
    def dirty(self) -> bool:
        return self.draft != self._committed

    def apply(self, draft: ContextDraft | None = None) -> AppliedContext:
        candidate = deepcopy(draft if draft is not None else self.draft)
        validated = self._validate(candidate)
        self._committed, self.applied = candidate, validated
        self.cancel()
        return validated

    def cancel(self) -> None:
        self.draft = deepcopy(self._committed)

    def remove(self, criterion: str) -> None:
        candidate = deepcopy(self._committed)
        fields = {"stake_bb": ("stake_min", "stake_max"), "max_seats": ("table_size",),
                  "hero": ("hero",), "player": ("player",), "date_from": ("date_from",), "date_to": ("date_to",)}
        if criterion not in fields:
            raise KeyError(criterion)
        for field in fields[criterion]:
            setattr(candidate, field, None if field in ("table_size", "hero") else "")
        self.apply(candidate)

    def reset(self) -> None:
        self.apply(ContextDraft())
