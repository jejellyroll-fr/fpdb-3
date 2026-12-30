"""Post-session, room-scoped player measurements for the Research scatter plot."""

from __future__ import annotations

import csv
import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .analytics_query import _placeholder
from .PlayerProfiler import preflop_rate

AXES = ("vpip", "pfr", "bb100", "hands")
GAMES = ("holdem", "omahahi", "omahahilo")


@dataclass(frozen=True)
class ScatterScope:  # pylint: disable=too-many-instance-attributes
    """One compatible cash-game population, ending before the current UTC day."""

    game: str
    limit: str
    currency: str
    through: date
    start: date | None = None
    min_hands: int = 20
    min_opportunities: int = 20
    max_seats: int = 6
    ante: int = 0

    def bounds(self) -> tuple[str | None, str]:
        today = datetime.now(UTC).date()
        if self.through >= today or (self.start and self.start > self.through):
            raise ValueError("Select a completed UTC day and a valid date range")
        if self.min_hands < 0 or self.min_opportunities < 0:
            raise ValueError("Sample thresholds cannot be negative")
        if self.game not in GAMES or self.limit not in ("nl", "pl") or not self.currency:
            raise ValueError("Choose a game, betting structure and currency")
        start = datetime.combine(self.start, time.min).isoformat(" ") if self.start else None
        end = datetime.combine(self.through + timedelta(days=1), time.min).isoformat(" ")
        return start, end


@dataclass(frozen=True)
class PlayerPoint:  # pylint: disable=too-many-instance-attributes
    site_id: int
    player_id: int
    site: str
    player: str
    hero: bool
    hands: int
    vpip_opportunities: int
    pfr_opportunities: int
    vpip: float | None
    pfr: float | None
    bb100: float | None

    @property
    def key(self) -> tuple[int, int]:
        return self.site_id, self.player_id

    def value(self, axis: str) -> float | int | None:
        if axis not in AXES:
            raise ValueError("Unsupported axis")
        return getattr(self, axis)

    def opportunities(self, axis: str) -> int:
        if axis == "vpip":
            return self.vpip_opportunities
        if axis == "pfr":
            return self.pfr_opportunities
        return self.hands

    def eligible(self, scope: ScatterScope, x: str, y: str) -> bool:
        return (self.hands >= scope.min_hands
                and all(self.value(axis) is not None and self.opportunities(axis) >= scope.min_opportunities
                        for axis in (x, y)))


def _population(scope: ScatterScope) -> list[Any]:
    start, end = scope.bounds()
    return [scope.game, scope.limit, scope.currency, scope.max_seats, scope.ante, end, start]


# These templates contain only fixed identifiers. Every scope value is bound.
_POINT_QUERY = """SELECT S.id, P.id, S.name, P.name, P.hero, COUNT(*), COUNT(DISTINCT H.id),
    SUM(CASE WHEN HP.street0VPIChance AND HP.street0VPI IS NOT NULL THEN 1 ELSE 0 END),
    SUM(CASE WHEN HP.street0VPIChance AND HP.street0VPI THEN 1 ELSE 0 END),
    SUM(CASE WHEN HP.street0AggrChance AND HP.street0Aggr IS NOT NULL THEN 1 ELSE 0 END),
    SUM(CASE WHEN HP.street0AggrChance AND HP.street0Aggr THEN 1 ELSE 0 END),
    SUM(CASE WHEN G.bigBlind > 0 AND HP.totalProfit IS NOT NULL THEN 1 ELSE 0 END),
    SUM(CASE WHEN G.bigBlind > 0 AND HP.totalProfit IS NOT NULL
             THEN HP.totalProfit * 1.0 / G.bigBlind END)
    FROM HandsPlayers HP
    JOIN Hands H ON H.id = HP.handId
    JOIN Gametypes G ON G.id = H.gametypeId
    JOIN Players P ON P.id = HP.playerId AND P.siteId = G.siteId
    JOIN Sites S ON S.id = G.siteId
    WHERE H.tourneyId IS NULL AND G.type = 'ring' AND G.mix = 'none'
    AND G.category = ? AND G.limitType = ? AND G.currency = ?
    AND G.maxSeats = ? AND G.ante = ? AND H.startTime < ?
    AND H.startTime >= COALESCE(?, H.startTime)
    GROUP BY S.id, P.id, S.name, P.name, P.hero ORDER BY S.name, P.name, P.id"""


def available_games(db: Any) -> list[tuple[str, str, str, int, int]]:
    """List compatible cash populations without reading player identities."""
    cursor = db.get_cursor()
    cursor.execute("""SELECT DISTINCT category, limitType, currency, maxSeats, ante FROM Gametypes
        WHERE type = 'ring' AND mix = 'none' AND limitType IN ('nl', 'pl')
        AND category IN ('holdem', 'omahahi', 'omahahilo')
        ORDER BY category, limitType, currency, maxSeats, ante""")
    return [tuple(row) for row in cursor.fetchall()]


def _point(row: Any) -> PlayerPoint:
    site_id, player_id, site, player, hero, hands, distinct_hands, vo, vv, po, pv, priced, bb = row
    if hands != distinct_hands:
        raise ValueError("Duplicate hand/player records. Repair the database before plotting.")
    return PlayerPoint(int(site_id), int(player_id), str(site), str(player), bool(hero), int(hands),
                       int(vo or 0), int(po or 0), preflop_rate(vv, vo), preflop_rate(pv, po),
                       100 * float(bb) / hands if hands and priced == hands and bb is not None else None)


def player_points(db: Any, scope: ScatterScope, cancelled: Callable[[], bool] | None = None) -> list[PlayerPoint]:
    """Aggregate each stored hand/player once, using the native VPIP/PFR counters."""
    placeholder = _placeholder(db)
    params = _population(scope)
    cursor = db.get_cursor()
    cursor.execute(_POINT_QUERY.replace("?", placeholder), params)  # nosec B608 - fixed template
    result: list[PlayerPoint] = []
    while rows := cursor.fetchmany(1000):
        if cancelled and cancelled():
            raise InterruptedError("Scatter query cancelled")
        result.extend(_point(row) for row in rows)
        if len(result) > 100000:
            raise ValueError("Too many players. Narrow the date range.")
    return result


def source_hands(db: Any, scope: ScatterScope, key: tuple[int, int], offset: int = 0,
                 limit: int = 100) -> list[int]:
    """Page the exact hand/player population behind a point."""
    if offset < 0 or not 1 <= limit <= 500:
        raise ValueError("Invalid hand page")
    placeholder = _placeholder(db)
    params = _population(scope)
    cursor = db.get_cursor()
    query = """SELECT DISTINCT H.id FROM HandsPlayers HP
        JOIN Hands H ON H.id = HP.handId
        JOIN Gametypes G ON G.id = H.gametypeId
        JOIN Players P ON P.id = HP.playerId AND P.siteId = G.siteId
        JOIN Sites S ON S.id = G.siteId
        WHERE H.tourneyId IS NULL AND G.type = 'ring' AND G.mix = 'none'
        AND G.category = ? AND G.limitType = ? AND G.currency = ?
        AND G.maxSeats = ? AND G.ante = ? AND H.startTime < ?
        AND H.startTime >= COALESCE(?, H.startTime) AND S.id = ? AND P.id = ?
        ORDER BY H.id LIMIT ? OFFSET ?"""
    cursor.execute(query.replace("?", placeholder), [*params, *key, limit, offset])  # nosec B608 - fixed template
    return [int(row[0]) for row in cursor.fetchall()]


def rectangle(points: list[PlayerPoint], scope: ScatterScope, x: str, y: str,
              bounds: tuple[float, float, float, float]) -> set[tuple[int, int]]:
    """Select inclusive bounds without summing overlapping or tied points."""
    left, right, bottom, top = bounds
    selected = set()
    for point in points:
        x_value, y_value = point.value(x), point.value(y)
        if (point.eligible(scope, x, y) and x_value is not None and y_value is not None
                and left <= x_value <= right and bottom <= y_value <= top):
            selected.add(point.key)
    return selected


def export_anonymous(path: Path, points: Iterable[PlayerPoint], x: str, y: str) -> None:
    """Export only numeric aggregates with fresh, shuffled labels."""
    if x not in AXES or y not in AXES:
        raise ValueError("Unsupported axis")
    rows = list(points)
    random.SystemRandom().shuffle(rows)
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(("anonymous_player", x, y, "hands", "x_opportunities", "y_opportunities"))
        for index, point in enumerate(rows, 1):
            writer.writerow((f"Player {index}", point.value(x), point.value(y), point.hands,
                             point.opportunities(x), point.opportunities(y)))
