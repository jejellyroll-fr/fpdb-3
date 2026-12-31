"""Comparable stake identities and observed volumes for longitudinal windows."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Any

from fpdb_3_legacy.research_longitudinal import HandRow


@dataclass(frozen=True, order=True)
class StakeIdentity:
    site_id: int
    game: str
    limit_type: str
    currency: str
    tournament: bool
    max_seats: int
    big_blind: float

    def filters(self) -> dict[str, Any]:
        """The exact identity expressed through the research query filters."""
        return {"site_id": [self.site_id], "game": [self.game], "limit": [self.limit_type],
                "currency": [self.currency], "tournament": self.tournament,
                "max_seats": (self.max_seats, self.max_seats), "big_blind": (self.big_blind, self.big_blind)}


def stake_identity(row: HandRow) -> StakeIdentity | None:
    """Require enough evidence to compare a stake across periods."""
    if not row.site_id or row.site_id < 1:
        return None
    if not row.game or row.game.lower() == "unknown":
        return None
    if not row.limit_type or row.limit_type.lower() == "unknown":
        return None
    if not row.max_seats or row.max_seats < 1:
        return None
    if not row.currency or row.currency == "UNKNOWN":
        return None
    if not isfinite(row.big_blind_minor) or row.big_blind_minor <= 0:
        return None
    return StakeIdentity(row.site_id, row.game, row.limit_type, row.stored_currency or row.currency, row.tournament,
                         row.max_seats, row.big_blind_minor)


@dataclass(frozen=True)
class StakeVolume:
    hands: int
    share: float
    profit_bb: float | None
    bb_per_100: float | None


@dataclass(frozen=True)
class StakeMix:
    key: StakeIdentity | None
    before: StakeVolume | None
    after: StakeVolume | None

    @property
    def comparable(self) -> bool:
        return self.key is not None and self.before is not None and self.after is not None


def _volumes(rows: Sequence[HandRow]) -> dict[StakeIdentity | None, StakeVolume]:
    groups: dict[StakeIdentity | None, list[HandRow]] = {}
    for row in rows:
        groups.setdefault(stake_identity(row), []).append(row)
    volumes = {}
    for key, group in groups.items():
        profit = sum(row.profit_minor / row.big_blind_minor for row in group) if key else None
        volumes[key] = StakeVolume(len(group), len(group) / len(rows), profit,
                                   profit / len(group) * 100 if profit is not None else None)
    return volumes


def stake_mix(before: Sequence[HandRow], after: Sequence[HandRow]) -> tuple[StakeMix, ...]:
    a, b = _volumes(before), _volumes(after)
    keys = sorted(key for key in a.keys() | b.keys() if key is not None)
    if None in a or None in b:
        return tuple(StakeMix(key, a.get(key), b.get(key)) for key in (*keys, None))
    return tuple(StakeMix(key, a.get(key), b.get(key)) for key in keys)
