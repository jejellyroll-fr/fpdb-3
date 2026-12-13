"""The recently applied hands of each HUD table (#973, #978).

Qt-free. Each table keeps its own short, bounded list of the hands the HUD
applied, newest first. Nothing is shared between tables: an entry is a
``(table key, hand id)`` pair and a menu built from it can only ever bookmark
that pair, so a hand of another table, or one that arrives later, cannot
replace it. A Fast-Fold table is not recorded, because its table key does not
identify one table reliably.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from fpdb_3_legacy.hud_hand_bookmark import HudBookmarkTarget, parse_hand_id

#: How many hands a table remembers; older ones fall off.
MAX_RECENT = 20


@dataclass(frozen=True)
class RecentHand:
    """One applied hand of one table."""

    table_key: str
    hand_id: int
    applied_at: float  # time.time() when the HUD applied it

    def target(self, site_name: str) -> HudBookmarkTarget:
        """The immutable bookmark target of this very hand."""
        return HudBookmarkTarget(self.table_key, self.hand_id, site_name)


class RecentHands:
    """Per-table bounded history of applied hands."""

    def __init__(self, limit: int = MAX_RECENT) -> None:
        self._limit = limit
        self._by_table: dict[str, deque[RecentHand]] = {}

    def record(self, table_key: str, hand_id: object, *, when: float | None = None, fast_fold: bool = False) -> bool:
        """Remember an applied hand; True when it was recorded.

        A hand already in the table's list is not added again (a duplicate
        delivery), and an id that is not a stored hand id is ignored.
        """
        number = parse_hand_id(hand_id)
        if fast_fold or number is None or not table_key:
            return False
        entries = self._by_table.setdefault(table_key, deque(maxlen=self._limit))
        if any(entry.hand_id == number for entry in entries):
            return False
        entries.appendleft(RecentHand(table_key, number, time.time() if when is None else when))
        return True

    def entries(self, table_key: str) -> tuple[RecentHand, ...]:
        """A snapshot of ``table_key``'s hands, newest first."""
        return tuple(self._by_table.get(table_key, ()))

    def forget(self, table_key: str) -> None:
        """Drop a table's history (the table is gone for good)."""
        self._by_table.pop(table_key, None)
