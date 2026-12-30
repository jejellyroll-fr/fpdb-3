"""Tournament and tournament-player persistence queries."""

from __future__ import annotations


def tournament_persistence_queries(db_server: str = "") -> dict[str, str]:
    """Return tournament lookup, write, result, and repair queries."""
    query: dict[str, str] = {}
    rank = "`rank`" if db_server == "mysql" else "rank"
    query["getTourneyByTourneyNo"] = """SELECT t.*
                                    FROM Tourneys t
                                    INNER JOIN TourneyTypes tt ON (t.tourneyTypeId = tt.id)
                                    WHERE tt.siteId=%s AND t.siteTourneyNo=%s
    """

    query["getTourneyInfo"] = """SELECT tt.*, t.*
                                    FROM Tourneys t
                                    INNER JOIN TourneyTypes tt ON (t.tourneyTypeId = tt.id)
                                    INNER JOIN Sites s ON (tt.siteId = s.id)
                                    WHERE s.name=%s AND t.siteTourneyNo=%s
    """

    query["getSiteTourneyNos"] = """SELECT t.siteTourneyNo
                                    FROM Tourneys t
                                    INNER JOIN TourneyTypes tt ON (t.tourneyTypeId = tt.id)
                                    INNER JOIN Sites s ON (tt.siteId = s.id)
                                    WHERE tt.siteId=%s
    """

    query["getTourneyPlayerInfo"] = """SELECT tp.*
                                    FROM Tourneys t
                                    INNER JOIN TourneyTypes tt ON (t.tourneyTypeId = tt.id)
                                    INNER JOIN Sites s ON (tt.siteId = s.id)
                                    INNER JOIN TourneysPlayers tp ON (tp.tourneyId = t.id)
                                    INNER JOIN Players p ON (p.id = tp.playerId)
                                    WHERE s.name=%s AND t.siteTourneyNo=%s AND p.name=%s
    """

    query["insertTourney"] = """insert into Tourneys (
                                         tourneyTypeId, sessionId, siteTourneyNo, entries, prizepool,
                                         startTime, endTime, tourneyName, totalRebuyCount, totalAddOnCount,
                                         comment, commentTs, added, addedCurrency)
                                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """

    query["updateTourney"] = """UPDATE Tourneys
                                         SET entries = %s,
                                             prizepool = %s,
                                             startTime = %s,
                                             endTime = %s,
                                             tourneyName = %s,
                                             totalRebuyCount = %s,
                                             totalAddOnCount = %s,
                                             comment = %s,
                                             commentTs = %s,
                                             added = %s,
                                             addedCurrency = %s
                                    WHERE id=%s
    """

    query["updateTourneyStart"] = """UPDATE Tourneys
                                         SET startTime = %s
                                    WHERE id=%s
    """

    query["updateTourneyEnd"] = """UPDATE Tourneys
                                         SET endTime = %s
                                    WHERE id=%s
    """

    query["getTourneysPlayersByIds"] = """SELECT *
                                            FROM TourneysPlayers
                                            WHERE tourneyId=%s AND playerId=%s AND entryId=%s
    """

    query["getSummaryEntryCounts"] = """SELECT p.name, tp.entryId
                                          FROM TourneysPlayers tp
                                          JOIN Players p ON p.id = tp.playerId
                                          WHERE tp.tourneyId = %s
    """

    query["getTourneysPlayersByTourney"] = """SELECT *
                                                   FROM TourneysPlayers
                                                   WHERE tourneyId=%s
    """

    # PostgreSQL only, see Database.getSqlTourneysPlayersIDs.
    query["tourneysPlayersIdsByPlayers"] = """SELECT playerId, id
                                                   FROM TourneysPlayers
                                                   WHERE tourneyId=%s AND entryId=%s AND playerId = ANY(%s)
    """

    query["updateTourneysPlayer"] = f"""UPDATE TourneysPlayers
                                             SET {rank} = %s,
                                                 winnings = %s,
                                                 winningsCurrency = %s,
                                                 rebuyCount = %s,
                                                 addOnCount = %s,
                                                 koCount = %s,
                                                 koWinnings = %s
                                             WHERE id=%s
    """

    query["updateTourneysPlayerBounties"] = """UPDATE TourneysPlayers
                                             SET koCount = case when koCount is null then %s else koCount+%s end
                                             WHERE id=%s
    """

    # Same additive shape as updateTourneysPlayerBounties, for the money side:
    # koWinnings holds bounty winnings in hundredths (the reports coalesce it
    # ahead of koCount * koBounty), and a hand that states the amount won --
    # e.g. Unibet 2026 "wins bounty, €0.23" -- is where that money is known.
    query["updateTourneysPlayerKoWinnings"] = """UPDATE TourneysPlayers
                                             SET koWinnings = case when koWinnings is null then %s else koWinnings+%s end
                                             WHERE id=%s
    """

    # A summary's bounty total covers the player's whole tournament (#447): once one entry has
    # it, their other entries hold no bounty money of their own, so koCount x koBounty is not
    # added on top. Two statements because MySQL cannot select from the table it updates.
    query["countTourneyPlayerKoWinnings"] = """SELECT COUNT(*) FROM TourneysPlayers
                                             WHERE tourneyId = %s AND playerId = %s AND koWinnings IS NOT NULL
    """

    query["settleTourneyPlayerKoWinnings"] = """UPDATE TourneysPlayers SET koWinnings = 0
                                             WHERE tourneyId = %s AND playerId = %s AND koWinnings IS NULL
    """

    query["updateTourneysPlayerResults"] = f"""UPDATE TourneysPlayers
                                             SET {rank} = COALESCE(%s, {rank}),
                                                 winnings = COALESCE(%s, winnings),
                                                 winningsCurrency = COALESCE(%s, winningsCurrency)
                                             WHERE id=%s
    """

    query["insertTourneysPlayer"] = f"""insert into TourneysPlayers (
                                                tourneyId,
                                                playerId,
                                                entryId,
                                                {rank},
                                                winnings,
                                                winningsCurrency,
                                                rebuyCount,
                                                addOnCount,
                                                koCount,
                                                koWinnings
                                            )
                                            values (%s, %s, %s, %s, %s,
                                                    %s, %s, %s, %s, %s)
    """

    query["selectHandsPlayersWithWrongTTypeId"] = """SELECT id
                                                          FROM HandsPlayers
                                                          WHERE tourneyTypeId <> %s AND (TourneysPlayersId+0=%s)
    """

    #            query['updateHandsPlayersForTTypeId2'] = """UPDATE HandsPlayers
    #                                                            SET tourneyTypeId= %s
    #                                                            WHERE (TourneysPlayersId+0=%s)
    #            """

    query["updateHandsPlayersForTTypeId"] = """UPDATE HandsPlayers
                                                     SET tourneyTypeId= %s
                                                     WHERE (id=%s)
    """

    query["handsPlayersTTypeId_joiner"] = " OR TourneysPlayersId+0="
    query["handsPlayersTTypeId_joiner_id"] = " OR id="
    return query
