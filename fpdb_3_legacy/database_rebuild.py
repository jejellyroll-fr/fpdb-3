"""Rebuilding the stats caches, the week/month periods and the sessions from the hands.

Split out of Database.py (#452); mixed into Database.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytz

from fpdb_3_legacy import hud_day, session_rebuild
from fpdb_3_legacy.cache_rebuild import HUDCACHE_POSITION_SQL, rebuild_stat_columns
from fpdb_3_legacy.database_caches import CACHE_KEYS, HUDCACHE_EXTRA_KEYS, SESSION_CACHE_KEYS
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.sql_queries_cache_rebuild import HAND_TIME_RANGE

log = get_logger("database")


# The one-time refresh of the hero-hands-only rooms' HUD cache rows (#719):
# their ids are spelled out (constants), and a test keeps them equal to
# hud_room_policy.WPN_SITE_IDS.
HERO_HANDS_ONLY_REFRESHED = "hudcache_hero_hands_only_v1"
DELETE_HERO_HANDS_ONLY_HUDCACHE = (
    "DELETE FROM HudCache WHERE gametypeId IN (SELECT id FROM Gametypes WHERE siteId IN (24, 115, 116, 117, 118, 119))"
)
REFRESH_WHERE_RING = "WHERE g.type = 'ring' AND g.siteId IN (24, 115, 116, 117, 118, 119)<hero_where>"
HERO_HANDS_ONLY_PLAYERS = "SELECT id FROM Players WHERE siteId IN (24, 115, 116, 117, 118, 119) AND name = %s"
REFRESH_WHERE_TOUR = "WHERE g.type = 'tour' AND g.siteId IN (24, 115, 116, 117, 118, 119)<hero_where>"

# The one-time removal of the auto-notes those rooms' other hands produced
# (#719, section 4.1.8): notes about hands none of the user's players took
# part in. <ids> becomes the user's player ids (integers); with none, every
# note of those rooms goes, as no hand of theirs could have produced it.
HERO_HANDS_ONLY_AUTONOTES_DROPPED = "autonotes_hero_hands_only_v1"
DELETE_OTHERS_AUTONOTES = (
    "DELETE FROM PlayerAutoNotes WHERE handId IN (SELECT h.id FROM Hands h"
    " INNER JOIN Gametypes g ON (g.id = h.gametypeId) WHERE g.siteId IN (24, 115, 116, 117, 118, 119)"
    " AND NOT EXISTS (SELECT 1 FROM HandsPlayers own WHERE own.handId = h.id AND own.playerId IN (<ids>)))"
)
DELETE_ALL_HERO_HANDS_ONLY_AUTONOTES = (
    "DELETE FROM PlayerAutoNotes WHERE handId IN (SELECT h.id FROM Hands h"
    " INNER JOIN Gametypes g ON (g.id = h.gametypeId) WHERE g.siteId IN (24, 115, 116, 117, 118, 119))"
)

# Hands.streetNRaises is the bets and raises of betting round N, so the sum of
# the players' own two counters. Imports from v3.0.0-beta2 until the fix of
# #968 stored it one column up. A hand with no player rows is left alone:
# there is nothing to recompute it from.
COUNT_WRONG_HAND_RAISES = """
SELECT COUNT(*) FROM Hands
WHERE EXISTS (SELECT 1 FROM HandsPlayers hp WHERE hp.handId = Hands.id)
  AND (street0Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street0Raises, 0) + COALESCE(hp.street0Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street1Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street1Raises, 0) + COALESCE(hp.street1Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street2Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street2Raises, 0) + COALESCE(hp.street2Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street3Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street3Raises, 0) + COALESCE(hp.street3Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street4Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street4Raises, 0) + COALESCE(hp.street4Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
  )
"""
REPAIR_HAND_RAISES = """
UPDATE Hands SET
  street0Raises = (SELECT COALESCE(SUM(COALESCE(hp.street0Raises, 0) + COALESCE(hp.street0Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id),
  street1Raises = (SELECT COALESCE(SUM(COALESCE(hp.street1Raises, 0) + COALESCE(hp.street1Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id),
  street2Raises = (SELECT COALESCE(SUM(COALESCE(hp.street2Raises, 0) + COALESCE(hp.street2Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id),
  street3Raises = (SELECT COALESCE(SUM(COALESCE(hp.street3Raises, 0) + COALESCE(hp.street3Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id),
  street4Raises = (SELECT COALESCE(SUM(COALESCE(hp.street4Raises, 0) + COALESCE(hp.street4Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
WHERE EXISTS (SELECT 1 FROM HandsPlayers hp WHERE hp.handId = Hands.id)
  AND (street0Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street0Raises, 0) + COALESCE(hp.street0Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street1Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street1Raises, 0) + COALESCE(hp.street1Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street2Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street2Raises, 0) + COALESCE(hp.street2Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street3Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street3Raises, 0) + COALESCE(hp.street3Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
    OR street4Raises <> (SELECT COALESCE(SUM(COALESCE(hp.street4Raises, 0) + COALESCE(hp.street4Bets, 0)), 0)
     FROM HandsPlayers hp WHERE hp.handId = Hands.id)
  )
"""


# A big blind nobody played against (in short deck, the button blind), and a
# player sitting out, have no VPIP and no aggression opportunity. Imports from
# v3.0.0-beta2 until the fix of #968 stored both as true. A walk is a hand with
# no voluntary money in it whose blind never acted. HandsPlayers is enough to
# recognise most of them: no board was dealt (or a blind went all-in, the
# room recording it as an all-in or the small blind's whole stack being what it
# posted, and the board ran out), and the blind lost nothing, since a big blind
# who folded to a straddle, or checked after a second blind posted out of turn,
# did act. So did a player marked as sitting out who came back and put money in, or
# checked (action 11). Hands imported with saveActions off have no actions: there, one
# who saw the next street with something at stake is taken to have checked.
# A player whose whole stack went in with a blind or an ante (street -1) and who has
# no preflop action was never asked either; only the stored actions tell that from a
# stack that went in later, so without them the row is left alone (#1440).
# The stored actions also show a walk outright: the first to post the big blind (4) or
# the button blind (16) has no preflop action. That covers a small blind all-in from the
# ante and the blind together, whose committed leaves the ante out, and a big blind
# stored in another position. What is stored in HandsPlayers decides the other hands.
# The all-in-or-fold games are left out: a fold from a blind is the one
# decision of the hand.
#
# The two statements share the same predicate and are written out in full, with
# no string building, so that no value can reach them; a test checks that they
# do not drift apart.
COUNT_WRONG_WALK_CHANCES = """SELECT COUNT(*)
FROM HandsPlayers
WHERE (street0VPIChance = TRUE OR street0AggrChance = TRUE)
  AND ((sitout = TRUE AND street0VPI = FALSE AND street0Aggr = FALSE AND street0Calls = 0
        AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                        WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                          AND ha.street = 0 AND ha.actionId = 11)
        AND (street1Seen = FALSE OR (winnings = 0 AND totalProfit = 0)
          OR EXISTS (SELECT 1 FROM HandsActions ha WHERE ha.handId = HandsPlayers.handId)))
    OR (handId IN (SELECT handId FROM HandsActions WHERE street = -1 AND allIn = TRUE)
        AND EXISTS (SELECT 1 FROM HandsActions ha
                    WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                      AND ha.street = -1 AND ha.allIn = TRUE)
        AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                        WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                          AND ha.street = 0))
    OR (handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                   WHERE h.playersVpi = 0 AND g.category NOT LIKE 'aof%')
        AND EXISTS (SELECT 1 FROM HandsActions ha
                    WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                      AND ha.street = -1 AND ha.actionId IN (4, 16)
                      AND NOT EXISTS (SELECT 1 FROM HandsActions earlier
                                      WHERE earlier.handId = ha.handId AND earlier.street = -1
                                        AND earlier.actionId IN (4, 16) AND earlier.actionNo < ha.actionNo))
        AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                        WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                          AND ha.street = 0))
    OR ((position = 'B'
         OR (position = '0'
             AND handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                            WHERE g.category LIKE '6%')))
      AND handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                     WHERE h.playersVpi = 0 AND g.category NOT LIKE 'aof%'
                       AND (COALESCE(h.boardcard1, 0) = 0
                         OR h.id IN (SELECT handId FROM HandsPlayers WHERE street0AllIn = TRUE
                                       OR (position = 'S' AND startCash > 0 AND committed >= startCash))))
      AND (winnings > 0 OR totalProfit >= 0
        OR handId IN (SELECT handId FROM HandsPlayers WHERE street0AllIn = TRUE
                        OR (position = 'S' AND startCash > 0 AND committed >= startCash)))))
"""
REPAIR_WALK_CHANCES = """UPDATE HandsPlayers SET street0VPIChance = FALSE, street0AggrChance = FALSE
WHERE id IN (SELECT id FROM (SELECT id
FROM HandsPlayers
WHERE (street0VPIChance = TRUE OR street0AggrChance = TRUE)
  AND ((sitout = TRUE AND street0VPI = FALSE AND street0Aggr = FALSE AND street0Calls = 0
        AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                        WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                          AND ha.street = 0 AND ha.actionId = 11)
        AND (street1Seen = FALSE OR (winnings = 0 AND totalProfit = 0)
          OR EXISTS (SELECT 1 FROM HandsActions ha WHERE ha.handId = HandsPlayers.handId)))
    OR (handId IN (SELECT handId FROM HandsActions WHERE street = -1 AND allIn = TRUE)
        AND EXISTS (SELECT 1 FROM HandsActions ha
                    WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                      AND ha.street = -1 AND ha.allIn = TRUE)
        AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                        WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                          AND ha.street = 0))
    OR (handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                   WHERE h.playersVpi = 0 AND g.category NOT LIKE 'aof%')
        AND EXISTS (SELECT 1 FROM HandsActions ha
                    WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                      AND ha.street = -1 AND ha.actionId IN (4, 16)
                      AND NOT EXISTS (SELECT 1 FROM HandsActions earlier
                                      WHERE earlier.handId = ha.handId AND earlier.street = -1
                                        AND earlier.actionId IN (4, 16) AND earlier.actionNo < ha.actionNo))
        AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                        WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                          AND ha.street = 0))
    OR ((position = 'B'
         OR (position = '0'
             AND handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                            WHERE g.category LIKE '6%')))
      AND handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                     WHERE h.playersVpi = 0 AND g.category NOT LIKE 'aof%'
                       AND (COALESCE(h.boardcard1, 0) = 0
                         OR h.id IN (SELECT handId FROM HandsPlayers WHERE street0AllIn = TRUE
                                       OR (position = 'S' AND startCash > 0 AND committed >= startCash))))
      AND (winnings > 0 OR totalProfit >= 0
        OR handId IN (SELECT handId FROM HandsPlayers WHERE street0AllIn = TRUE
                        OR (position = 'S' AND startCash > 0 AND committed >= startCash)))))
) AS walk)
"""  # the derived table keeps MySQL from refusing to read the table it updates


# A blind who folded had the chance to put money in and declined it, but imports
# before the fix of #1440 stored no VPIP opportunity for them, which left a small
# blind with only the hands they played: 100%. The other rows stored without one
# are a player sitting out, and the big blind of a walk or anyone in a bomb pot:
# hands with no voluntary money in them, and no aggression opportunity. A blind who
# folded when nobody was left to raise holds none either, but someone had put money
# in, or the stored actions hold the fold (action 10): without them, the rare one where
# nobody had put money in looks exactly like a walk, and is left alone. A blind all-in
# from posting never had the opportunity. The all-in-or-fold games already counted a
# folded blind.
#
# Actions are matched by actionId: actionType is empty in hands imported before 3.10.
#
# Before the fix of #691 a blind who called or raised and then folded lost the VPIP
# too: it is restored with the opportunity, and the hand's count of the players who
# put money in is recounted first, while those rows can still be recognised. As
# above, the statements are written out in full, and a test checks that the count
# and the repair do not drift apart.
COUNT_MISSING_BLIND_CHANCES = """SELECT COUNT(*)
FROM HandsPlayers
WHERE street0VPIChance = FALSE
  AND (sitout = FALSE OR street0Aggr = TRUE OR street0Calls > 0)
  AND NOT (startCash > 0 AND committed >= startCash AND street0Aggr = FALSE AND street0Calls = 0)
  AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                  WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                    AND ha.street = -1 AND ha.allIn = TRUE)
  AND handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                 WHERE g.category NOT LIKE 'aof%')
  AND (street0AggrChance = TRUE OR handId IN (SELECT id FROM Hands WHERE playersVpi > 0)
    OR EXISTS (SELECT 1 FROM HandsActions ha
               WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                 AND ha.street = 0 AND ha.actionId = 10))
"""
REPAIR_BLIND_PLAYERS_VPI = """UPDATE Hands
SET playersVpi = (SELECT COUNT(*) FROM HandsPlayers hp
                  WHERE hp.handId = Hands.id
                    AND (hp.street0VPI = TRUE
                      OR (hp.street0VPIChance = FALSE AND (hp.street0Aggr = TRUE OR hp.street0Calls > 0))))
WHERE gametypeId NOT IN (SELECT id FROM Gametypes WHERE category LIKE 'aof%')
  AND id IN (SELECT handId FROM HandsPlayers
             WHERE street0VPI = FALSE AND street0VPIChance = FALSE AND (street0Aggr = TRUE OR street0Calls > 0))
"""
REPAIR_BLIND_CHANCES = """UPDATE HandsPlayers
SET street0VPI = CASE WHEN street0Aggr = TRUE OR street0Calls > 0 THEN TRUE ELSE street0VPI END,
    street0VPIChance = TRUE
WHERE street0VPIChance = FALSE
  AND (sitout = FALSE OR street0Aggr = TRUE OR street0Calls > 0)
  AND NOT (startCash > 0 AND committed >= startCash AND street0Aggr = FALSE AND street0Calls = 0)
  AND NOT EXISTS (SELECT 1 FROM HandsActions ha
                  WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                    AND ha.street = -1 AND ha.allIn = TRUE)
  AND handId IN (SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                 WHERE g.category NOT LIKE 'aof%')
  AND (street0AggrChance = TRUE OR handId IN (SELECT id FROM Hands WHERE playersVpi > 0)
    OR EXISTS (SELECT 1 FROM HandsActions ha
               WHERE ha.handId = HandsPlayers.handId AND ha.playerId = HandsPlayers.playerId
                 AND ha.street = 0 AND ha.actionId = 10))
"""


class DatabaseRebuildMixin:
    """Rebuild the caches from the hands they summarise."""

    # Provided by Database.
    MYSQL_INNODB: Any
    PGSQL: Any
    SQLITE: Any
    backend: Any
    build_full_hudcache: Any
    cacheSessions: Any
    callHud: Any
    config: Any
    day_start: Any
    hero: Any
    hero_hudstart_def: Any
    hero_ids: Any
    sql: Any
    tbulk: Any
    ttnew: Any
    ttold: Any
    villain_hudstart_def: Any
    wmnew: Any
    wmold: Any

    if TYPE_CHECKING:
        # Declared as callables rather than stub methods: pylint reads a stub's
        # empty body as a method that returns nothing.
        commit: Callable[..., None]
        rollback: Callable[..., None]
        fetchallDict: Callable[..., Any]
        get_cursor: Callable[..., Any]
        get_hero_player_ids: Callable[..., Any]
        get_site_id: Callable[..., Any]
        insertOrUpdate: Callable[..., Any]

    @staticmethod
    def _apply_tourney_clauses(query: Any, type: Any) -> Any:
        """Fill the three tourney placeholders, or blank them for ring games."""
        if type == "tour":
            query = query.replace("<tourney_insert_clause>", ",tourneyTypeId")
            query = query.replace("<tourney_select_clause>", ",t.tourneyTypeId")
            query = query.replace("<tourney_group_clause>", ",t.tourneyTypeId")
        else:
            query = query.replace("<tourney_insert_clause>", "")
            query = query.replace("<tourney_select_clause>", "")
            query = query.replace("<tourney_group_clause>", "")
        return query

    def _statscache_hudcache(self, query: Any, type: Any) -> Any:
        """Fill the rebuild template for HudCache, whose key carries the position."""
        insert = """HudCache
            (gametypeId
            ,playerId
            ,seats
            ,position
            <tourney_insert_clause>
            ,styleKey"""

        select = """h.gametypeId
                  ,hp.playerId
                  ,h.seats as seat_num
                  <hc_position>
                  <tourney_select_clause>
                  <styleKey>"""

        group = """h.gametypeId
                    ,hp.playerId
                    ,seat_num
                    ,hc_position
                    <tourney_group_clause>
                    <styleKeyGroup>"""

        query = query.replace("<insert>", insert)
        query = query.replace("<select>", select)
        query = query.replace("<group>", group)
        query = query.replace("<sessions_join_clause>", "")

        if self.build_full_hudcache:
            query = query.replace(
                "<hc_position>",
                "," + HUDCACHE_POSITION_SQL + " as hc_position",
            )
            day = self.hud_day_sql(self._hud_day_minutes())
            query = query.replace("<styleKey>", "," + day)
            query = query.replace("<styleKeyGroup>", "," + day)
        else:
            query = query.replace(
                "<hc_position>",
                "," + HUDCACHE_POSITION_SQL + " as hc_position",
            )
            query = query.replace("<styleKey>", ",'A000000' as styleKey")
            query = query.replace("<styleKeyGroup>", ",styleKey")

        query = self._apply_tourney_clauses(query, type)

        query = query.replace("<hero_where>", "")
        query = query.replace("<hero_join>", "")
        return query

    def _statscache_cardscache(self, query: Any, type: Any) -> Any:
        """Fill the rebuild template for CardsCache, keyed by starting hand."""
        insert = """CardsCache
            (weekId
            ,monthId
            ,gametypeId
            <tourney_insert_clause>
            ,playerId
            ,startCards"""

        select = """s.weekId
                  ,s.monthId
                  ,h.gametypeId
                  <tourney_select_clause>
                  ,hp.playerId
                  ,hp.startCards"""

        group = """s.weekId
                    ,s.monthId
                    ,h.gametypeId
                    <tourney_group_clause>
                    ,hp.playerId
                    ,hp.startCards"""

        query = query.replace("<insert>", insert)
        query = query.replace("<select>", select)
        query = query.replace("<group>", group)
        query = query.replace("<hero_join>", "")
        query = query.replace(
            "<sessions_join_clause>",
            """INNER JOIN Sessions s ON (s.id = h.sessionId)
            INNER JOIN Players p ON (hp.playerId = p.id)""",
        )
        query = query.replace("<hero_where>", "")

        query = self._apply_tourney_clauses(query, type)
        return query

    def _statscache_positionscache(self, query: Any, type: Any) -> Any:
        """Fill the rebuild template for PositionsCache, keyed by seat and position."""
        insert = """PositionsCache
            (weekId
            ,monthId
            ,gametypeId
            <tourney_insert_clause>
            ,playerId
            ,seats
            ,maxPosition
            ,position"""

        select = """s.weekId
                  ,s.monthId
                  ,h.gametypeId
                  <tourney_select_clause>
                  ,hp.playerId
                  ,h.seats
                  ,h.maxPosition
                  ,hp.position"""

        group = """s.weekId
                    ,s.monthId
                    ,h.gametypeId
                    <tourney_group_clause>
                    ,hp.playerId
                    ,h.seats
                    ,h.maxPosition
                    ,hp.position"""

        query = query.replace("<insert>", insert)
        query = query.replace("<select>", select)
        query = query.replace("<group>", group)
        query = query.replace("<hero_join>", "")
        query = query.replace(
            "<sessions_join_clause>",
            """INNER JOIN Sessions s ON (s.id = h.sessionId)
            INNER JOIN Players p ON (hp.playerId = p.id)""",
        )
        query = query.replace("<hero_where>", "")

        query = self._apply_tourney_clauses(query, type)
        return query

    def hud_day_sql(self, minutes: str) -> str:
        """The styleKey of a hand as storeHudCache takes it: ``dYYMMDD`` of its UTC
        start time moved by ``minutes``, the offset in force at that time (#600)."""
        if self.backend == self.PGSQL:
            return "'d' || to_char(h.startTime + " + minutes + " * INTERVAL '1 minute', 'YYMMDD')"
        if self.backend == self.MYSQL_INNODB:
            return "date_format(h.startTime + INTERVAL " + minutes + " MINUTE, 'd%y%m%d')"
        return "'d' || substr(strftime('%Y%m%d', h.startTime, " + minutes + " || ' minutes'), 3, 7)"

    def _hud_day_minutes(self) -> str:
        """SQL for the minutes from a hand's UTC start to its HudCache day, over the stored hands."""
        first = last = None
        if getattr(self, "connection", None) is not None:
            cursor = self.get_cursor()
            cursor.execute(HAND_TIME_RANGE)
            first, last = (hud_day.parse_time(value) for value in cursor.fetchone())
        return hud_day.minutes_sql(first, last, self.day_start)

    def replace_statscache(self, type: str, table: str, query: str) -> str:
        if table == "HudCache":
            query = self._statscache_hudcache(query, type)
        elif table == "CardsCache":
            query = self._statscache_cardscache(query, type)
        elif table == "PositionsCache":
            query = self._statscache_positionscache(query, type)
        # The same keys the import writes into each table (#591): HudCache
        # carries the HUD-only counters on top of the shared statistics.
        if "<stat_insert_columns>" not in query:
            return query
        keys = [*CACHE_KEYS, *HUDCACHE_EXTRA_KEYS] if table == "HudCache" else SESSION_CACHE_KEYS
        server = {self.MYSQL_INNODB: "mysql", self.PGSQL: "postgresql", self.SQLITE: "sqlite"}[self.backend]
        insert_columns, select_columns = rebuild_stat_columns(server, keys)
        return query.replace("<stat_insert_columns>", insert_columns).replace("<stat_select_columns>", select_columns)

    def _rebuild_prepare_heroes(self, h_start: Any, v_start: Any) -> Any:
        """Resolve the owner's player ids and the two rebuild start dates."""
        # stime = time()
        # derive list of program owner's player ids
        self.hero = {}  # name of program owner indexed by site id
        self.hero_ids: Any = {
            "dummy": -53,
            "dummy2": -52,
        }  # playerid of owner indexed by site id
        # make sure at least two values in list
        # so that tuple generation creates doesn't use
        # () or (1,) style
        if not h_start and not v_start:
            self.hero_ids = None
        else:
            for site in self.config.get_supported_sites():
                result = self.get_site_id(site)
                if result:
                    site_id = result[0][0]
                    self.hero[site_id] = self.config.supported_sites[site].screen_name
                    for idx, p_id in enumerate(self.get_hero_player_ids(site)):
                        self.hero_ids[f"{site_id}_{idx}"] = int(p_id)

            if not h_start:
                h_start = self.hero_hudstart_def
            if not v_start:
                v_start = self.villain_hudstart_def
        return h_start, v_start

    def rebuild_sql(self, game_type: str, table: str, where: str) -> str:
        """The INSERT ... SELECT that refills one half ("ring" or "tour") of a statistics cache.

        The HUD cache leaves out what the import leaves out of it: a hand of a
        room allowing HUD statistics from the user's own hands only (ACR/WPN,
        #719) that none of the user's configured screen names played.
        """
        from fpdb_3_legacy.hand_provenance import statistics_eligibility_sql
        from fpdb_3_legacy.hud_room_policy import hero_hands_only_sql

        where += " AND " + statistics_eligibility_sql(self)
        if table == "HudCache":
            where += hero_hands_only_sql(self.hero_hands_only_user_ids())
        query = self.sql.query["rebuildCache"].replace("%s", self.sql.query["placeholder"])
        tourney_join = "INNER JOIN Tourneys t ON (t.id = h.tourneyId)" if game_type == "tour" else ""
        query = query.replace("<tourney_join_clause>", tourney_join).replace("<where_clause>", where)
        return self.replace_statscache(game_type, table, query)

    def hero_hands_only_user_ids(self) -> list[int]:
        """The players the user's configured names are in the hero-hands-only rooms (ACR/WPN).

        Configured names and aliases only: ``Players.hero`` marks whoever a
        history showed hole cards for, which for someone else's history is not
        the user. Every WPN skin is searched, since a name configured for one
        skin plays hands filed under another.
        """
        from fpdb_3_legacy.hud_room_policy import user_names

        # Looked up on every call, not remembered: the players appear as their
        # hands are imported, so an answer kept from earlier would go stale.
        names = sorted(user_names(getattr(self, "config", None), "WinningPoker"))
        if not names:
            return []
        query = HERO_HANDS_ONLY_PLAYERS.replace("%s", self.sql.query["placeholder"])
        cursor = self.get_cursor()
        ids: set[int] = set()
        for name in names:
            cursor.execute(query, (name,))
            ids.update(int(row[0]) for row in cursor.fetchall())
        return sorted(ids)

    def refresh_hero_hands_only_hudcache(self) -> None:
        """Rebuild, once, the HUD cache rows of the hero-hands-only rooms (#719).

        A database imported before the rule holds statistics from hands the
        user did not play. Only those rooms' rows are dropped and refilled, so
        the rest of the cache is untouched; the AnalyticsMeta flag makes it a
        one-time step.
        """
        from fpdb_3_legacy import analytics_lifecycle

        analytics_lifecycle.ensure_analytics_meta(self)
        if HERO_HANDS_ONLY_REFRESHED in analytics_lifecycle._read_meta(self):
            return
        self._rebuild_prepare_heroes(None, None)
        cursor = self.get_cursor()
        cursor.execute(DELETE_HERO_HANDS_ONLY_HUDCACHE)
        cursor.execute(self.rebuild_sql("ring", "HudCache", REFRESH_WHERE_RING))
        cursor.execute(self.rebuild_sql("tour", "HudCache", REFRESH_WHERE_TOUR))
        analytics_lifecycle._write_meta(self, {HERO_HANDS_ONLY_REFRESHED: "1"})
        self.commit()

    def drop_hero_hands_only_autonotes(self) -> None:
        """Remove, once, the auto-notes the hero-hands-only rooms' other hands produced (#719).

        ACR/WPN allow automatic notes from the user's own hands only. The
        import no longer writes the others (``hud_room_policy.kept_from_hud``),
        but a database imported before the rule holds some: the notes drawn
        from a hand none of the user's configured names played are deleted.
        The hands themselves stay; the AnalyticsMeta flag makes it a one-time
        step.
        """
        from fpdb_3_legacy import analytics_lifecycle

        analytics_lifecycle.ensure_analytics_meta(self)
        if HERO_HANDS_ONLY_AUTONOTES_DROPPED in analytics_lifecycle._read_meta(self):
            return
        ids = self.hero_hands_only_user_ids()
        if ids:
            statement = DELETE_OTHERS_AUTONOTES.replace("<ids>", ", ".join(str(int(i)) for i in ids))
        else:
            statement = DELETE_ALL_HERO_HANDS_ONLY_AUTONOTES
        cursor = self.get_cursor()
        cursor.execute(statement)  # nosemgrep - constants and integers only
        if cursor.rowcount and cursor.rowcount > 0:
            log.info("Removed %d ACR/WPN auto-notes drawn from hands the user did not play", cursor.rowcount)
        analytics_lifecycle._write_meta(self, {HERO_HANDS_ONLY_AUTONOTES_DROPPED: "1"})
        self.commit()

    def _rebuild_ring_cache(self, table: Any, h_start: Any, v_start: Any, wmid: Any, commit: bool = True) -> None:
        """Rebuild the cash half of a statistics cache."""
        if self.hero_ids is None:
            if wmid:
                where = "WHERE g.type = 'ring' AND weekId = {} and monthId = {}<hero_where>".format(*wmid)
            else:
                where = "WHERE g.type = 'ring'<hero_where>"
        else:
            where = (
                "where (((    hp.playerId not in "
                + str(tuple(self.hero_ids.values()))
                + "       and h.startTime > '"
                + v_start
                + "')"
                + "   or (    hp.playerId in "
                + str(tuple(self.hero_ids.values()))
                + "       and h.startTime > '"
                + h_start
                + "'))"
                + "   AND hp.tourneysPlayersId IS NULL)"
            )
        self.get_cursor().execute(self.rebuild_sql("ring", table, where))
        if commit:
            self.commit()
        # print ("Rebuild cache(cash) took %.1f seconds") % (time() - stime,)

    def _rebuild_tourney_cache(
        self, table: Any, h_start: Any, v_start: Any, ttid: Any, wmid: Any, commit: bool = True
    ) -> None:
        """Rebuild the tournament half of a statistics cache."""
        if ttid:
            where = f"WHERE t.tourneyTypeId = {ttid}<hero_where>"
        elif self.hero_ids is None:
            if wmid:
                where = "WHERE g.type = 'tour' AND weekId = {} and monthId = {}<hero_where>".format(*wmid)
            else:
                where = "WHERE g.type = 'tour'<hero_where>"
        else:
            where = (
                "where (((    hp.playerId not in "
                + str(tuple(self.hero_ids.values()))
                + "       and h.startTime > '"
                + v_start
                + "')"
                + "   or (    hp.playerId in "
                + str(tuple(self.hero_ids.values()))
                + "       and h.startTime > '"
                + h_start
                + "'))"
                + "   AND hp.tourneysPlayersId >= 0)"
            )
        self.get_cursor().execute(self.rebuild_sql("tour", table, where))
        if commit:
            self.commit()
        # print ("Rebuild hudcache took %.1f seconds") % (time() - stime,)

    def rebuild_cache(
        self,
        h_start: Any = None,
        v_start: Any = None,
        table: str = "HudCache",
        ttid: Any = None,
        wmid: Any = None,
        commit: bool = True,
    ) -> None:
        """Clears hudcache and rebuilds from the individual handsplayers records.

        Nothing is committed until the clear and both inserts have all run, and
        a failure rolls them back together, so the cache is never left cleared.
        With ``commit=False`` nothing is committed at all: they stay in the
        caller's transaction, which a maintenance tool commits or rolls back
        together with its own changes.
        """
        h_start, v_start = self._rebuild_prepare_heroes(h_start, v_start)

        # The clear and the inserts are one transaction. The clear used to be
        # committed on its own, so a failure or a crash before the inserts
        # finished left an empty, committed cache (#969).
        try:
            if not ttid and not wmid:
                self.get_cursor().execute(self.sql.query[f"clear{table}"])

            if not ttid:
                self._rebuild_ring_cache(table, h_start, v_start, wmid, commit=False)

            self._rebuild_tourney_cache(table, h_start, v_start, ttid, wmid, commit=False)
        except Exception:
            if commit:
                self.rollback()
            raise
        if commit:
            self.commit()

    # end def rebuild_cache

    def update_timezone(self, tz_name: Any) -> None:
        select_W = self.sql.query["select_W"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        select_M = self.sql.query["select_M"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        insert_W = self.sql.query["insert_W"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        insert_M = self.sql.query["insert_M"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        update_WM_S = self.sql.query["update_WM_S"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        c = self.get_cursor()
        c.execute("SELECT id, sessionStart, weekId wid, monthId mid FROM Sessions")
        sessions = self.fetchallDict(c, ["id", "sessionStart", "wid", "mid"])
        for s in sessions:
            utc_start = pytz.utc.localize(s["sessionStart"])
            tz = pytz.timezone(tz_name)
            loc_tz = utc_start.astimezone(tz).strftime("%z")
            offset = timedelta(
                hours=int(loc_tz[:-2]),
                minutes=int(loc_tz[0] + loc_tz[-2:]),
            )
            local = s["sessionStart"] + offset
            monthStart = datetime(local.year, local.month, 1)
            weekdate = datetime(local.year, local.month, local.day)
            weekStart = weekdate - timedelta(days=weekdate.weekday())
            wid = self.insertOrUpdate("weeks", c, (weekStart,), select_W, insert_W)
            mid = self.insertOrUpdate("months", c, (monthStart,), select_M, insert_M)
            if wid != s["wid"] or mid != s["mid"]:
                row = [wid, mid, s["id"]]
                c.execute(update_WM_S, row)
                self.wmold.add((s["wid"], s["mid"]))
                self.wmnew.add((wid, mid))
        self.commit()
        self.cleanUpWeeksMonths()

    def updateTourneysSessions(self) -> None:
        if self.tbulk:
            q_update_sessions = self.sql.query["updateTourneysSessions"].replace(
                "%s",
                self.sql.query["placeholder"],
            )
            c = self.get_cursor()
            for t, sid in list(self.tbulk.items()):
                c.execute(q_update_sessions, (sid, t))
                self.commit()

    def _clear_period_caches(self, cursor: Any, wid: Any, mid: Any) -> None:
        """Drop the CardsCache and PositionsCache rows of one week/month pair."""
        for t in ("CardsCache", "PositionsCache"):
            statement = f"clear{t}WeeksMonths"
            clear = self.sql.query[statement].replace(
                "%s",
                self.sql.query["placeholder"],
            )
            cursor.execute(clear, (wid, mid))
        self.commit()

    def _delete_orphan_periods(self, cursor: Any, ids: Any, select_query: Any, delete_query: Any) -> None:
        """Remove week or month rows no session points at any more."""
        for period_id in ids:
            cursor.execute(select_query, (period_id,))
            if not cursor.fetchone():
                cursor.execute(delete_query, (period_id,))
                self.commit()

    def _rebuild_period_caches(self, cursor: Any) -> None:
        """Rebuild the per-period caches for every pair the cleanup touched."""
        wmids = set()
        for t in ("CardsCache", "PositionsCache"):
            statement = f"fetchNew{t}WeeksMonths"
            fetch = self.sql.query[statement].replace(
                "%s",
                self.sql.query["placeholder"],
            )
            cursor.execute(fetch)
            for wid, mid in cursor.fetchall():
                wmids.add((wid, mid))
        for wmid in wmids:
            for t in ("CardsCache", "PositionsCache"):
                self.rebuild_cache(None, None, t, None, wmid)

    def cleanUpWeeksMonths(self) -> None:
        if not (self.cacheSessions and self.wmold):
            return
        selectWeekId = self.sql.query["selectSessionWithWeekId"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        selectMonthId = self.sql.query["selectSessionWithMonthId"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        deleteWeekId = self.sql.query["deleteWeekId"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        deleteMonthId = self.sql.query["deleteMonthId"].replace(
            "%s",
            self.sql.query["placeholder"],
        )
        cursor = self.get_cursor()
        weeks, months = set(), set()
        for wid, mid in self.wmold:
            self._clear_period_caches(cursor, wid, mid)
            weeks.add(wid)
            months.add(mid)

        self._delete_orphan_periods(cursor, weeks, selectWeekId, deleteWeekId)
        self._delete_orphan_periods(cursor, months, selectMonthId, deleteMonthId)

        for wid, mid in self.wmnew:
            self._clear_period_caches(cursor, wid, mid)

        self._rebuild_period_caches(cursor)
        self.commit()

    def rebuild_caches(self) -> None:
        """Rebuild the HUD cache and, when cached, the session tables in one transaction (#969)."""
        try:
            if self.callHud:
                self.rebuild_cache(None, None, "HudCache", commit=False)
            if self.cacheSessions:
                self.rebuild_session_caches(commit=False)
        except Exception:
            self.rollback()
            raise
        self.commit()

    def rebuild_hand_caches(self, commit: bool = True) -> tuple[str, ...]:
        """Rebuild every cache derived from the hands, as a repair that moved or deleted hands needs.

        The session tables when sessions are cached, or were when the database
        was imported: their rows would otherwise keep counting what the repair
        changed. Returns the tables rebuilt.
        """
        self.rebuild_cache(None, None, "HudCache", commit=False)
        tables: tuple[str, ...]
        if self.cacheSessions or session_rebuild.has_sessions(self):
            self.rebuild_session_caches(commit=False)
            tables = ("HudCache", "Sessions", "SessionsCache", "TourneysCache", "CardsCache", "PositionsCache")
        else:
            for table in ("CardsCache", "PositionsCache"):
                self.rebuild_cache(None, None, table, commit=False)
            tables = ("HudCache", "CardsCache", "PositionsCache")
        if commit:
            self.commit()
        return tables

    def rebuild_sessions(self, commit: bool = True, batch: int = session_rebuild.BATCH) -> None:
        """Regenerate Sessions, SessionsCache, TourneysCache and the session ids from the hands (#598)."""
        session_rebuild.rebuild_sessions(self, commit=commit, batch=batch)

    def rebuild_session_caches(self, commit: bool = True) -> None:
        """Rebuild the sessions, then the two caches that read their week and month through them."""
        self.rebuild_sessions(commit=False)
        for table in ("CardsCache", "PositionsCache"):
            self.rebuild_cache(None, None, table, commit=False)
        session_rebuild.delete_orphan_periods(self)
        if commit:
            self.commit()

    def count_wrong_hand_raises(self) -> int:
        """How many hands hold a raise count that their players' counters contradict (#968)."""
        cursor = self.get_cursor()
        cursor.execute(COUNT_WRONG_HAND_RAISES)
        count = int(cursor.fetchone()[0])
        self.commit()  # end the read transaction, so it holds nothing while the user decides
        return count

    def repair_hand_raises(self) -> int:
        """Recompute Hands.street0Raises..street4Raises from HandsPlayers (#968).

        Only the hands that differ are written, so a second run changes nothing.
        One statement in one transaction: a failure leaves every hand as it was.
        The statistics caches are built from HandsPlayers and need no rebuild.
        Returns the number of hands repaired.
        """
        try:
            cursor = self.get_cursor()
            cursor.execute(REPAIR_HAND_RAISES)
            repaired = int(cursor.rowcount)
            self.commit()
        except Exception:
            # A failed commit leaves the transaction open: a later commit
            # would write the repair that was reported as failed.
            self.rollback()
            raise
        return repaired

    def count_wrong_walk_chances(self) -> int:
        """How many player rows hold a VPIP or aggression opportunity they never had (#968)."""
        cursor = self.get_cursor()
        cursor.execute(COUNT_WRONG_WALK_CHANCES)
        count = int(cursor.fetchone()[0])
        self.commit()  # end the read transaction, so it holds nothing while the user decides
        return count

    def repair_walk_chances(self) -> int:
        """Clear the opportunities of the big blind of a walk and of a player sitting out (#968).

        Only the rows that hold one are written, so a second run changes nothing.
        The statistics caches sum these columns, so they are rebuilt in the same
        transaction: a failure at any point leaves rows and caches as they were.
        Returns the number of player rows repaired.
        """
        try:
            cursor = self.get_cursor()
            cursor.execute(REPAIR_WALK_CHANCES)
            repaired = int(cursor.rowcount)
            if repaired:
                self.rebuild_hand_caches(commit=False)
            self.commit()
        except Exception:
            # A failed commit leaves the transaction open: a later commit
            # would write the repair that was reported as failed.
            self.rollback()
            raise
        return repaired

    def count_missing_blind_chances(self) -> int:
        """How many folded blinds are stored without a VPIP opportunity (#1440)."""
        cursor = self.get_cursor()
        cursor.execute(COUNT_MISSING_BLIND_CHANCES)
        count = int(cursor.fetchone()[0])
        self.commit()  # end the read transaction, so it holds nothing while the user decides
        return count

    def repair_blind_chances(self) -> int:
        """Give a blind who folded the VPIP opportunity they declined (#1440).

        Only the rows that lack one are written, so a second run changes nothing.
        The statistics caches sum this column, so they are rebuilt in the same
        transaction: a failure at any point leaves rows and caches as they were.
        Returns the number of player rows repaired.
        """
        try:
            cursor = self.get_cursor()
            cursor.execute(REPAIR_BLIND_PLAYERS_VPI)
            cursor.execute(REPAIR_BLIND_CHANCES)
            repaired = int(cursor.rowcount)
            if repaired:
                self.rebuild_hand_caches(commit=False)
            self.commit()
        except Exception:
            # A failed commit leaves the transaction open: a later commit
            # would write the repair that was reported as failed.
            self.rollback()
            raise
        return repaired

    def resetClean(self) -> None:
        self.ttold = set()
        self.ttnew = set()
        self.wmold = set()
        self.wmnew = set()

    def cleanRequired(self) -> bool:
        return bool(self.ttold or self.wmold)

    # end def createOrUpdateTourney

    # end def getTourneyPlayerInfo
