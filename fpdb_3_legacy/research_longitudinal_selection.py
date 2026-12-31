"""Local player choices and observed coverage for longitudinal study selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fpdb_3_legacy.analytics_query import _placeholder
from fpdb_3_legacy.research_longitudinal import parse_time


@dataclass(frozen=True)
class PlayerChoice:
    player_id: int
    name: str
    site: str
    first: datetime | None
    last: datetime | None


def player_choices(db: Any, name: str) -> list[PlayerChoice]:
    """Resolve an exact screen name to distinct site identities and observed dates."""
    if not name.strip():
        return []
    marker = _placeholder(db)
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT p.id, p.name, s.name, MIN(h.startTime), MAX(h.startTime) "
        "FROM Players p JOIN Sites s ON s.id = p.siteId "
        "LEFT JOIN HandsPlayers hp ON hp.playerId = p.id LEFT JOIN Hands h ON h.id = hp.handId "
        f"WHERE p.name = {marker} GROUP BY p.id, p.name, s.name ORDER BY s.name, p.id",  # nosec B608
        (name.strip(),),
    )
    return [PlayerChoice(int(pid), str(player), str(site), parse_time(first), parse_time(last))
            for pid, player, site, first, last in cursor.fetchall()]
