"""The live HUD's statistics, as they stood before a replayed hand.

The HUD at a table reads one aggregate (``get_stats_from_hand_aggregated``) over
HudCache. A replay asks the same question about an earlier moment, and HudCache
cannot answer it: its rows are per day, and they already hold the replayed hand
and every hand played after it.

So the same aggregate is run over a stand-in for HudCache: a derived table built
from HandsPlayers with the cache's own columns, holding only the hands that
started strictly before the replayed one (#985). Its statistic columns come from
:func:`~fpdb_3_legacy.cache_rebuild.stat_expressions`, the rules the cache itself
is rebuilt with. Everything after that -- the comparable stakes, the table-size
band, the hero's own parameters, the column names each statistic reads -- is the
live query, unchanged, so a profile shows in the replayer what it would have
shown at the table.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

from fpdb_3_legacy.analytics_query import bound_value
from fpdb_3_legacy.cache_rebuild import HUDCACHE_POSITION_SQL, stat_expressions
from fpdb_3_legacy.database_caches import CACHE_KEYS, HUDCACHE_EXTRA_KEYS
from fpdb_3_legacy.database_hud_stats import _DEFAULT_HUD_PARAMS, DatabaseHudStatsMixin
from fpdb_3_legacy.hand_provenance import statistics_eligibility_sql
from fpdb_3_legacy.hud_room_policy import hero_hands_only_sql
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_population import SESSION_LENGTH, poker_day_start

log = get_logger("replay_hud")

#: Earlier than any stored hand: the start of a window that reads all of history.
_BEGINNING: Final = datetime(1970, 1, 1)

#: The line of the live aggregate that names its source, and what replaces it.
_CACHE_JOIN: Final = "INNER JOIN HudCache hc     ON (hc.playerId = hp.playerId)"
_HISTORY_JOIN: Final = "INNER JOIN (<history>) hc ON (hc.playerId = hp.playerId)"

# The stand-in for HudCache. 'A000000' is the key the import gives a row that is
# not bucketed by day: it passes the query's "all of history" floor, and the
# window is applied here, on the hands' own start times. The game filter only
# spares the database the player's other games: the live query narrows the rest.
_HISTORY: Final = """SELECT hp.playerId AS playerId
                  ,h.gametypeId AS gametypeId
                  ,h.seats AS seats
                  ,<position> AS position
                  ,'A000000' AS styleKey<columns>
            FROM Hands h
            INNER JOIN HandsPlayers hp ON (hp.handId = h.id)
            INNER JOIN Gametypes g ON (g.id = h.gametypeId)
            WHERE hp.playerId IN (SELECT seated.playerId FROM HandsPlayers seated WHERE seated.handId = %s)
            AND   h.startTime < %s
            AND   h.id <> %s
            AND   (   (hp.playerId <> %s AND h.startTime >= %s)
                   OR (hp.playerId = %s AND h.startTime >= %s))
            AND   h.gametypeId IN (SELECT same.id FROM Gametypes same, Gametypes replayed
                                   WHERE same.siteId = replayed.siteId
                                   AND   same.type = replayed.type
                                   AND   same.category = replayed.category
                                   AND   same.limitType = replayed.limitType
                                   AND   replayed.id = %s)<hero_hands_only><eligibility>
            GROUP BY hp.playerId, h.gametypeId, h.seats, <position>"""

#: Every seat of the hand as it was dealt: nothing here depends on how it ended.
_SEATS: Final = """SELECT hp.playerId, p.name, hp.seatNo, hp.position, hp.startCash, hp.sitout
            FROM HandsPlayers hp INNER JOIN Players p ON (p.id = hp.playerId)
            WHERE hp.handId = %s"""

_BIG_BLIND: Final = "SELECT bigBlind FROM Gametypes WHERE id = %s"


@dataclass(frozen=True)
class ReplayHudQuestion:
    """One table's statistics as of one hand, under one set of HUD parameters."""

    hand_id: int
    cutoff: datetime
    hero_id: int = -1
    num_seats: int = 6
    hud_params: Mapping[str, Any] = field(default_factory=dict)

    def parameter(self, name: str) -> Any:
        """One HUD parameter, or what the live HUD assumes when it is not set."""
        return self.hud_params.get(name, _DEFAULT_HUD_PARAMS.get(name))

    def window_start(self, *, hero: bool, day_start: float = 0.0) -> datetime:
        """The first instant the hero's, or the others', statistics count from.

        The live ranges, with the replayed hand in the place of "now": all of
        history, the last N days -- ``day_start`` is the hour the player's day
        begins -- or the 24 hours of a session.
        """
        kind = self.parameter("h_stat_range" if hero else "stat_range")
        if kind == "S":
            return self.cutoff - SESSION_LENGTH
        if kind == "T":
            days = int(self.hud_params.get("h_hud_days" if hero else "hud_days", 30 if hero else 90))
            # The live floor is the day N days ago, excluded (``styleKey > day``).
            return poker_day_start(self.cutoff - timedelta(days=days), day_start) + timedelta(days=1)
        return _BEGINNING

    def seat_bounds(self, *, hero: bool) -> tuple[int, int]:
        """The table sizes that count, by the live HUD's own rule."""
        prefix = "h_" if hero else ""
        return DatabaseHudStatsMixin._seat_bounds(
            self.parameter(f"{prefix}seats_style"),
            self.parameter(f"{prefix}seats_cust_nums_low"),
            self.parameter(f"{prefix}seats_cust_nums_high"),
            self.num_seats,
        )


def aggregate_before_sql(
    live_sql: str, db_server: str, placeholder: str, hero_hands_only: str = "", eligibility: str = ""
) -> str:
    """The live aggregate with HudCache replaced by the hands before the cutoff.

    ``live_sql`` is refused when the line to replace is not in it: running it as
    it is would read HudCache, and so the hands played after the replayed one.
    """
    if live_sql.count(_CACHE_JOIN) != 1:
        raise ValueError("the live HUD aggregate no longer joins HudCache the way the replay HUD replaces it")
    keys = [*CACHE_KEYS, *HUDCACHE_EXTRA_KEYS]
    columns = "".join(
        f"\n                  ,{expression} AS {key}"
        for key, expression in zip(keys, stat_expressions(db_server, keys), strict=True)
    )
    history = (
        _HISTORY.replace("<position>", HUDCACHE_POSITION_SQL)
        .replace("<columns>", columns)
        .replace("<hero_hands_only>", hero_hands_only)
        .replace("<eligibility>", " AND " + eligibility if eligibility else "")
        .replace("%s", placeholder)
    )
    return live_sql.replace(_CACHE_JOIN, _HISTORY_JOIN.replace("<history>", history))


def _aggregate(db: Any, question: ReplayHudQuestion, gametype_id: int) -> tuple[list[str], list[Any]]:
    """Run the aggregate: its column names, lower-cased, and its rows."""
    placeholder = db.sql.query["placeholder"]
    sql_text = aggregate_before_sql(
        db._inject_hud_chipev_columns(db.sql.query["get_stats_from_hand_aggregated"]),
        db.db_server,
        placeholder,
        hero_hands_only_sql(db.hero_hands_only_user_ids()),
        statistics_eligibility_sql(db),
    )
    hand_id, hero_id = question.hand_id, question.hero_id
    villain_mult, hero_mult = question.parameter("agg_bb_mult"), question.parameter("h_agg_bb_mult")
    values = (
        # The stand-in for HudCache comes first in the statement.
        hand_id,
        bound_value(question.cutoff),
        hand_id,
        hero_id,
        bound_value(question.window_start(hero=False, day_start=db.day_start)),
        hero_id,
        bound_value(question.window_start(hero=True, day_start=db.day_start)),
        gametype_id,
        # Then the live aggregate's own, in the order get_stats_from_hand binds them.
        hand_id,
        hero_id,
        "0000000",
        villain_mult,
        villain_mult,
        gametype_id,
        *question.seat_bounds(hero=False),
        hero_id,
        "0000000",
        hero_mult,
        hero_mult,
        gametype_id,
        *question.seat_bounds(hero=True),
    )
    cursor = db.get_cursor()
    cursor.execute(sql_text, values)  # nosemgrep
    return [column[0].lower() for column in cursor.description], list(cursor.fetchall())


def stats_before_hand(db: Any, question: ReplayHudQuestion) -> dict[int, dict[str, Any]]:
    """``{player id: statistics}`` for the seats of a hand, before that hand.

    The shape is the one :meth:`Database.get_stats_from_hand` returns. Every
    seat is in it: at a table the hand just played is already counted, so a
    player always has a row, while here one met for the first time has none. They
    get a row of zeros, which each statistic shows as "no sample" in its own way.
    """
    info = db.get_gameinfo_from_hid(question.hand_id)
    if info is None:
        return {}
    names, rows = _aggregate(db, question, int(info["gametypeId"]))
    found = {int(row[0]): dict(zip(names, row, strict=True)) for row in rows}

    cursor = db.get_cursor()
    cursor.execute(_SEATS.replace("%s", db.sql.query["placeholder"]), (question.hand_id,))  # nosemgrep
    stats: dict[int, dict[str, Any]] = {}
    for player_id, screen_name, seat, position, _start_cash, _sitout in cursor.fetchall():
        row = found.get(int(player_id)) or dict.fromkeys(names, 0)
        # The aggregate only finds the seat of a player who has hands at this
        # very stake; the hand itself says where everyone sits.
        row.update(player_id=int(player_id), screen_name=screen_name, seat=int(seat), position=position)
        stats[int(player_id)] = row
    return stats


def table_stats_before_hand(db: Any, hand_id: int) -> dict[str, Any]:
    """The table-wide values a profile can show, from the stacks the hand was dealt with.

    The live HUD takes the smallest stack *after* its last hand, the table about
    to be played. Here that table is the replayed hand's own, at the deal.
    """
    info = db.get_gameinfo_from_hid(hand_id)
    if info is None:
        return {}
    placeholder = db.sql.query["placeholder"]
    cursor = db.get_cursor()
    cursor.execute(_BIG_BLIND.replace("%s", placeholder), (int(info["gametypeId"]),))  # nosemgrep
    row = cursor.fetchone()
    big_blind = float(row[0] or 0) if row else 0.0
    cursor.execute(_SEATS.replace("%s", placeholder), (hand_id,))  # nosemgrep
    stacks = [float(cash) for *_seat, cash, sitout in cursor.fetchall() if cash and not sitout]
    if not stacks or big_blind <= 0:
        return {}
    return {"live_min_stack_bb": min(stacks) / big_blind}


__all__ = ["ReplayHudQuestion", "aggregate_before_sql", "stats_before_hand", "table_stats_before_hand"]
