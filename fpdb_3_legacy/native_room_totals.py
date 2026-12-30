"""Native, read-only totals for a selected set of hero players.

Amounts remain in the database's hundredths. SwC values are kept in a
separate bucket even when their stored currency resembles a cash currency.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from fpdb_3_legacy.stake_keys import parse_stake_keys


@dataclass(frozen=True)
class NativeUnit:
    game_type: str
    currency: str
    room_unit: str = ""


@dataclass
class NativeTotal:
    amount: int = 0
    count: int = 0
    unknown: int = 0
    bb_sum: Decimal = Decimal(0)
    bb_count: int = 0

    @property
    def bb_per_100(self) -> Decimal | None:
        return 100 * self.bb_sum / self.bb_count if self.bb_count else None


def _unit(kind: str, currency: str | None, site: str) -> NativeUnit:
    # The SwC label does not establish a conversion rate or even a historical
    # chip denomination. Keep its stored values separate for inspection.
    return NativeUnit(kind, currency or "unknown", "SwC" if site == "SealsWithClubs" else "")


def _cash_totals(rows: Iterable[tuple], stakes: set, games: set, currencies: set, seats: dict) -> dict:
    totals: dict[NativeUnit, NativeTotal] = {}
    for site, currency, game, limit, blind, seat_count, count, known, net in rows:
        if (limit, blind) not in stakes or game not in games or currency not in currencies:
            continue
        if seats and (seat_count is None or not seats["from"] <= seat_count <= seats["to"]):
            continue
        total = totals.setdefault(_unit("cash", currency, site), NativeTotal())
        total.count += count
        total.unknown += count - known
        total.amount += int(net or 0)
        if blind and blind > 0 and known:
            total.bb_sum += Decimal(int(net or 0)) / Decimal(blind)
            total.bb_count += known
    return totals


def native_cash_totals(db, player_ids, dates, stakes, games, currencies, seats=None) -> dict:
    """Aggregate only selected players and filters, using bound SQL parameters."""
    ids = sorted(set(player_ids))
    if not ids:
        return {}
    ph = db.sql.query["placeholder"]
    marks = ",".join([ph] * len(ids))
    query = f"""
        SELECT s.name, gt.currency, gt.category, gt.limitType, gt.bigBlind, h.seats,
               COUNT(*), COUNT(hp.totalProfit), SUM(hp.totalProfit)
        FROM HandsPlayers hp
        JOIN Hands h ON h.id = hp.handId
        JOIN Gametypes gt ON gt.id = h.gametypeId
        JOIN Sites s ON s.id = gt.siteId
        WHERE hp.playerId IN ({marks}) AND gt.type = 'ring'
          AND h.startTime >= {ph} AND h.startTime <= {ph}
        GROUP BY s.name, gt.currency, gt.category, gt.limitType, gt.bigBlind, h.seats
    """
    cursor = db.get_cursor()
    cursor.execute(query, (*ids, *dates))
    return _cash_totals(cursor.fetchall(), set(parse_stake_keys(stakes)), set(games), set(currencies), seats or {})
