"""Detailed tournament-player report queries."""

from __future__ import annotations

from fpdb_3_legacy.hand_provenance import statistics_eligibility_predicate

TOURNEY_PLAYER_ELIGIBLE = f"""(
    tp.rank > 0 OR tp.winnings IS NOT NULL OR tp.koWinnings IS NOT NULL OR tp.koCount > 0
    OR NOT EXISTS (SELECT 1 FROM Hands h WHERE h.tourneyId = t.id)
    OR EXISTS (
        SELECT 1 FROM Hands h
        JOIN HandsPlayers hp ON hp.handId = h.id
        WHERE h.tourneyId = t.id AND hp.playerId = tp.playerId
          AND {statistics_eligibility_predicate("h")}
    )
)"""


def tournament_player_detailed_queries(db_server: str) -> dict[str, str]:
    """Return the backend-specific detailed tournament-player query."""
    query: dict[str, str] = {}
    if db_server == "mysql":
        query["tourneyPlayerDetailedStats"] = """
                  select s.name                                                                 AS siteName
                        ,tt.currency                                                            AS currency
                        ,(CASE
                            WHEN tt.currency = 'play' THEN tt.buyIn
                            ELSE tt.buyIn/100.0
                          END)                                                                  AS buyIn
                        ,tt.fee/100.0                                                           AS fee
                        ,tt.category                                                            AS category
                        ,tt.limitType                                                           AS limitType
                        ,tt.speed                                                                AS speed
                        ,tt.maxSeats                                                            AS maxSeats
							,tt.knockout                                                            AS knockout
							,tt.reEntry                                                             AS reEntry
                        ,p.name                                                                 AS playerName
                        ,t.tourneyTypeId                                                        AS tourneyTypeId
                        ,MAX(tp.playerId)                                                       AS playerId
                        ,COUNT(1)                                                               AS tourneyCount
                        ,SUM(CASE WHEN tp.`rank` > 0 THEN 0 ELSE 1 END)                         AS unknownRank
                        ,100.0 * SUM(CASE WHEN winnings > 0 THEN 1 ELSE 0 END)
                         / NULLIF(COUNT(1), 0)                                               AS itm
                        ,SUM(CASE WHEN tp.`rank` = 1 THEN 1 ELSE 0 END)                         AS _1st
                        ,SUM(CASE WHEN tp.`rank` = 2 THEN 1 ELSE 0 END)                         AS _2nd
                        ,SUM(CASE WHEN tp.`rank` = 3 THEN 1 ELSE 0 END)                         AS _3rd
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0))/100.0              AS won
                        ,SUM(COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0))/100.0              AS bounties
                        ,SUM(CASE
                               WHEN tt.currency = 'play' THEN tt.buyIn
                               ELSE (tt.buyIn+tt.fee)/100.0
                             END)                                                               AS spent
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0)-tt.buyIn-tt.fee)/100.0	 								AS net
                        ,100.0 * SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0) - tt.buyin - tt.fee)
                         / NULLIF(SUM(tt.buyin+tt.fee), 0)                                  AS roi
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0)-(tt.buyin+tt.fee))/100.0
                         / NULLIF(COUNT(1)-SUM(CASE WHEN tp.`rank` > 0 THEN 0 ELSE 1 END), 0) AS profitPerTourney
                  from TourneysPlayers tp
                       inner join Tourneys t        on  (t.id = tp.tourneyId)
                       inner join TourneyTypes tt   on  (tt.Id = t.tourneyTypeId)
                       inner join Sites s           on  (s.Id = tt.siteId)
                       inner join Players p         on  (p.Id = tp.playerId)
                  where tp.playerId in <nametest> <sitetest>
                  -- The Number of Players filter, on the table size the Seats column shows (#651);
                  -- a size the room did not give (0 or NULL) cannot be ruled out.
                  AND   (tt.maxSeats <seats_test> OR COALESCE(tt.maxSeats, 0) = 0)
                  AND   ((t.startTime > '<startdate_test>' AND t.startTime < '<enddate_test>')
                                    OR t.startTime is NULL)
                  group by tourneyTypeId, playerName
                  order by tourneyTypeId
                          ,playerName
                          ,siteName"""
    elif db_server == "postgresql":
        query["tourneyPlayerDetailedStats"] = """
                  select s.name                                                                 AS "siteName"
                        ,tt.currency                                                            AS "currency"
                        ,(CASE
                            WHEN tt.currency = 'play' THEN tt.buyIn
                            ELSE tt.buyIn/100.0
                          END)                                                                  AS "buyIn"
                        ,tt.fee/100.0                                                           AS "fee"
                        ,tt.category                                                            AS "category"
                        ,tt.limitType                                                           AS "limitType"
                        ,tt.speed                                                                AS "speed"
                        ,tt.maxSeats                                                            AS "maxSeats"
							,tt.knockout                                                            AS "knockout"
							,tt.reEntry                                                             AS "reEntry"
                        ,p.name                                                                 AS "playerName"
                        ,t.tourneyTypeId                                                        AS "tourneyTypeId"
                        ,MAX(tp.playerId)                                                       AS "playerId"
                        ,COUNT(1)                                                               AS "tourneyCount"
                        ,SUM(CASE WHEN tp.rank > 0 THEN 0 ELSE 1 END)                           AS "unknownRank"
                        ,100.0 * SUM(CASE WHEN winnings > 0 THEN 1 ELSE 0 END)
                         / NULLIF(COUNT(1), 0)                                               AS itm
                        ,SUM(CASE WHEN rank = 1 THEN 1 ELSE 0 END)                              AS "_1st"
                        ,SUM(CASE WHEN rank = 2 THEN 1 ELSE 0 END)                              AS "_2nd"
                        ,SUM(CASE WHEN rank = 3 THEN 1 ELSE 0 END)                              AS "_3rd"
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0))/100.0              AS "won"
                        ,SUM(COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0))/100.0              AS "bounties"
                        ,SUM(CASE
                               WHEN tt.currency = 'play' THEN tt.buyIn
                               ELSE (tt.buyIn+tt.fee)/100.0
                             END)                                                               AS "spent"
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0)-tt.buyIn-tt.fee)/100.0	 								AS "net"
                        ,100.0 * SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0) - tt.buyin - tt.fee)
                         / NULLIF(SUM(tt.buyin+tt.fee), 0)                                  AS "roi"
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0)-(tt.buyin+tt.fee))/100.0
                         / NULLIF(COUNT(1)-SUM(CASE WHEN tp.rank > 0 THEN 0 ELSE 1 END), 0)  AS "profitPerTourney"
                  from TourneysPlayers tp
                       inner join Tourneys t        on  (t.id = tp.tourneyId)
                       inner join TourneyTypes tt   on  (tt.Id = t.tourneyTypeId)
                       inner join Sites s           on  (s.Id = tt.siteId)
                       inner join Players p         on  (p.Id = tp.playerId)
                  where tp.playerId in <nametest> <sitetest>
                  -- The Number of Players filter, on the table size the Seats column shows (#651);
                  -- a size the room did not give (0 or NULL) cannot be ruled out.
                  AND   (tt.maxSeats <seats_test> OR COALESCE(tt.maxSeats, 0) = 0)
                  AND   ((t.startTime > '<startdate_test>' AND t.startTime < '<enddate_test>')
                                    OR t.startTime is NULL)
                  group by t.tourneyTypeId, s.name, p.name, tt.currency, tt.buyin, tt.fee
                         , tt.category, tt.limitType, tt.speed, tt.maxSeats, tt.knockout, tt.reEntry
                  order by t.tourneyTypeId
                          ,p.name
                          ,s.name"""
    elif db_server == "sqlite":
        query["tourneyPlayerDetailedStats"] = """
                  select s.name                                                                 AS siteName
                        ,tt.currency                                                            AS currency
                        ,(CASE
                            WHEN tt.currency = 'play' THEN tt.buyIn
                            ELSE tt.buyIn/100.0
                          END)                                                                  AS buyIn
                        ,tt.fee/100.0                                                           AS fee
                        ,tt.category                                                            AS category
                        ,tt.limitType                                                           AS limitType
                        ,tt.speed                                                                AS speed
                        ,tt.maxSeats                                                            AS maxSeats
							,tt.knockout                                                            AS knockout
							,tt.reEntry                                                             AS reEntry
                        ,p.name                                                                 AS playerName
                        ,t.tourneyTypeId                                                        AS tourneyTypeId
                        ,MAX(tp.playerId)                                                       AS playerId
                        ,COUNT(1)                                                               AS tourneyCount
                        ,SUM(CASE WHEN tp.rank > 0 THEN 0 ELSE 1 END)                           AS unknownRank
                        ,100.0 * SUM(CASE WHEN winnings > 0 THEN 1 ELSE 0 END)
                         / NULLIF(COUNT(1), 0)                                               AS itm
                        ,SUM(CASE WHEN rank = 1 THEN 1 ELSE 0 END)                              AS _1st
                        ,SUM(CASE WHEN rank = 2 THEN 1 ELSE 0 END)                              AS _2nd
                        ,SUM(CASE WHEN rank = 3 THEN 1 ELSE 0 END)                              AS _3rd
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0))/100.0              AS won
                        ,SUM(COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0))/100.0              AS bounties
                        ,SUM(CASE
                               WHEN tt.currency = 'play' THEN tt.buyIn
                               ELSE (tt.buyIn+tt.fee)/100.0
                             END)                                                               AS spent
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0)-tt.buyIn-tt.fee)/100.0	 								AS net
                        ,100.0 * SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0) - tt.buyin - tt.fee)
                         / NULLIF(SUM(tt.buyin+tt.fee), 0)                                  AS roi
                        ,SUM(tp.winnings+COALESCE(tp.koWinnings,tp.koCount*tt.koBounty,0)-(tt.buyin+tt.fee))/100.0
                         / NULLIF(COUNT(1)-SUM(CASE WHEN tp.rank > 0 THEN 0 ELSE 1 END), 0)  AS profitPerTourney
                  from TourneysPlayers tp
                       inner join Tourneys t        on  (t.id = tp.tourneyId)
                       inner join TourneyTypes tt   on  (tt.Id = t.tourneyTypeId)
                       inner join Sites s           on  (s.Id = tt.siteId)
                       inner join Players p         on  (p.Id = tp.playerId)
                  where tp.playerId in <nametest> <sitetest>
                  -- The Number of Players filter, on the table size the Seats column shows (#651);
                  -- a size the room did not give (0 or NULL) cannot be ruled out.
                  AND   (tt.maxSeats <seats_test> OR COALESCE(tt.maxSeats, 0) = 0)
                  AND   ((t.startTime > '<startdate_test>' AND t.startTime < '<enddate_test>')
                                    OR t.startTime is NULL)
                  group by tourneyTypeId, playerName
                  order by tourneyTypeId
                          ,playerName
                          ,siteName"""

    if "tourneyPlayerDetailedStats" in query:
        key = "tourneyPlayerDetailedStats"
        eligibility = TOURNEY_PLAYER_ELIGIBLE.replace("tp.rank", "tp.`rank`") if db_server == "mysql" else TOURNEY_PLAYER_ELIGIBLE
        query[key] = query[key].replace(
            "where tp.playerId in <nametest>", f"where {eligibility} AND tp.playerId in <nametest>",
        )
    return query
