"""Native, read-only totals for a selected set of hero players.

Amounts remain in the database's hundredths. SwC values are kept in a
separate bucket even when their stored currency resembles a cash currency.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from fpdb_3_legacy.historical_fx import NativeAmount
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


@dataclass
class DatedNativeLedger:
    """Known native values for optional reporting, with undated values counted separately."""

    amounts: list[NativeAmount] = field(default_factory=list)
    undated: int = 0

    def add(self, cents: int, currency: str | None, timestamp, site: str) -> None:
        # Database startTime is stored in UTC. Some drivers return naive datetimes.
        try:
            when = datetime.fromisoformat(timestamp) if isinstance(timestamp, str) else timestamp
            if not isinstance(when, datetime):
                raise ValueError("Missing timestamp")
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
        except (ValueError, TypeError):
            self.undated += 1
            return
        self.amounts.append(NativeAmount(Decimal(cents) / 100, currency or "unknown", when, site))


def _unit(kind: str, currency: str | None, site: str) -> NativeUnit:
    # The SwC label does not establish a conversion rate or even a historical
    # chip denomination. Keep its stored values separate for inspection.
    return NativeUnit(kind, currency or "unknown", "SwC" if site == "SealsWithClubs" else "")


def _cash_totals(rows: Iterable[tuple], stakes: set, games: set, currencies: set, seats: dict, ledger=None) -> dict:
    totals: dict[NativeUnit, NativeTotal] = {}
    for row in rows:
        site, currency, game, limit, blind, seat_count, count, known, net = row[:9]
        if (limit, blind) not in stakes or game not in games or currency not in currencies:
            continue
        if seats and (seat_count is None or not seats["from"] <= seat_count <= seats["to"]):
            continue
        total = totals.setdefault(_unit("cash", currency, site), NativeTotal())
        total.count += count
        total.unknown += count - known
        total.amount += int(net or 0)
        if ledger is not None and known:
            ledger.add(int(net), currency, row[9], site)
        if blind and blind > 0 and known:
            total.bb_sum += Decimal(int(net or 0)) / Decimal(blind)
            total.bb_count += known
    return totals


def native_cash_totals(
    db, player_ids, dates, stakes, games, currencies, seats=None, detail_filters=(), cards_filters=(), ledger=None
) -> dict:
    """Aggregate only selected players and filters, using bound SQL parameters."""
    ids = sorted(set(player_ids))
    if not ids:
        return {}
    ph = db.sql.query["placeholder"]
    marks = ",".join([ph] * len(ids))
    # The existing report builder accepts only allowlisted columns and card
    # conditions, and converts numeric bounds to integers.
    from fpdb_3_legacy.ring_stats.controller import detail_filter_sql

    detail_sql = detail_filter_sql(detail_filters, cards_filters)
    # SQL contains only placeholders and allowlisted report filters.
    # Dated mode groups per hand/player so each known value has its own UTC day.
    date_select = ", h.startTime" if ledger is not None else ""
    date_group = ", h.startTime, h.id, hp.playerId" if ledger is not None else ""
    query = """
        SELECT s.name, gt.currency, gt.category, gt.limitType, gt.bigBlind, h.seats,
               COUNT(*), COUNT(hp.totalProfit), SUM(hp.totalProfit) {date_select}
        FROM HandsPlayers hp
        JOIN Hands h ON h.id = hp.handId
        JOIN Gametypes gt ON gt.id = h.gametypeId
        JOIN Sites s ON s.id = gt.siteId
        WHERE hp.playerId IN ({marks}) AND gt.type = 'ring'
          AND h.startTime >= {ph} AND h.startTime <= {ph}
          {detail_sql}
        GROUP BY s.name, gt.currency, gt.category, gt.limitType, gt.bigBlind, h.seats {date_group}
    """.format(marks=marks, ph=ph, detail_sql=detail_sql, date_select=date_select, date_group=date_group)  # noqa: UP032  # nosec B608 - allowlisted SQL
    cursor = db.get_cursor()
    cursor.execute(query, (*ids, *dates))  # nosec B608 - values are bound  # nosemgrep
    return _cash_totals(cursor.fetchall(), set(parse_stake_keys(stakes)), set(games), set(currencies), seats or {}, ledger)


def _record_tourney_ledger(ledger, net, currency, row, site):
    if ledger is not None:
        ledger.add(net, currency, row[17], site)


def native_tourney_totals(
    db,
    player_ids,
    dates,
    categories=None,
    limits=None,
    buyins=None,
    tourney_format="all",
    seats=None,
    names=None,
    currencies=None,
    ledger=None,
) -> dict:
    """Sum materialized entries once per tournament and player, keeping units separate."""
    ids = sorted(set(player_ids))
    if not ids:
        return {}
    ph = db.sql.query["placeholder"]
    marks = ",".join([ph] * len(ids))
    date_select = ", t.startTime" if ledger is not None else ""
    date_group = ", t.startTime" if ledger is not None else ""
    query = """
        SELECT t.id, tp.playerId, s.name, tt.currency, MIN(tp.winningsCurrency),
               tt.category, tt.limitType, tt.buyIn, tt.fee, tt.knockout,
               tt.maxSeats, t.tourneyName, COUNT(*), COUNT(tp.winnings), COUNT(tp.winningsCurrency),
               COUNT(DISTINCT tp.winningsCurrency),
               SUM(tp.winnings + COALESCE(tp.koWinnings, tp.koCount * tt.koBounty, 0)) {date_select}
        FROM TourneysPlayers tp
        JOIN Tourneys t ON t.id = tp.tourneyId
        JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId
        JOIN Sites s ON s.id = tt.siteId
        WHERE tp.playerId IN ({marks}) AND
              ((t.startTime >= {ph} AND t.startTime <= {ph}) OR t.startTime IS NULL)
        GROUP BY t.id, tp.playerId, s.name, tt.currency, tt.category, tt.limitType,
                 tt.buyIn, tt.fee, tt.knockout, tt.maxSeats, t.tourneyName, tt.limitType {date_group}
    """.format(marks=marks, ph=ph, date_select=date_select, date_group=date_group)  # noqa: UP032  # nosec B608 - placeholders only
    cursor = db.get_cursor()
    cursor.execute(query, (*ids, *dates))  # nosec B608 - values are bound  # nosemgrep
    totals: dict[NativeUnit, NativeTotal] = {}
    for row in cursor.fetchall():
        (
            _,
            _,
            site,
            currency,
            prize_currency,
            category,
            limit,
            buyin,
            fee,
            knockout,
            size,
            name,
            entries,
            known,
            currency_count,
            distinct_currencies,
            won,
        ) = row[:17]
        if categories is not None and category not in categories or limits is not None and limit not in limits:
            continue
        if buyins is not None and (buyin, fee, currency) not in buyins:
            if not (buyin is None and fee is None and (None, None, None) in buyins):
                continue
        if currencies is not None and currency not in currencies or names is not None and name not in names:
            continue
        if seats and size and not seats["from"] <= size <= seats["to"]:
            continue
        if tourney_format == "knockout" and not knockout or tourney_format == "freezeout" and knockout:
            continue
        free = currency == "FREE" and buyin == 0 and fee == 0
        unit = _unit("tournament", prize_currency if free else currency, site)
        total = totals.setdefault(unit, NativeTotal())
        total.count += 1
        incomplete_prizes = known != entries or currency_count != entries or distinct_currencies != 1
        unknown_cost = buyin is None or fee is None
        incompatible_unit = not prize_currency or not (free or prize_currency == currency)
        if incomplete_prizes or unknown_cost or incompatible_unit:
            total.unknown += 1
            continue
        cost = buyin * 100 if currency == "play" else buyin + fee
        net = int(won or 0) - cost * entries
        total.amount += net
        _record_tourney_ledger(ledger, net, prize_currency if free else currency, row, site)
    return totals
