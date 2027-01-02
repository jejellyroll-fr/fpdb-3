"""Hand-range and replayer detail queries."""

from __future__ import annotations


def replayer_queries() -> dict[str, str]:
    """Return hand range, board, player, and action queries."""
    query: dict[str, str] = {}
    ####################################
    # Querry to get all hands in a date range
    ####################################
    query["handsInRange"] = """
        select h.id
            from Hands h
            join HandsPlayers hp on h.id = hp.handId
            join Gametypes gt on gt.id = h.gametypeId
        where h.startTime <datetest>
            and hp.playerId in <player_test>
            <game_test>
            <limit_test>
            <position_test>"""

    ####################################
    # Every seat of the given hands, with what the Hand Viewer sorts on (#941).
    # <hand_ids> becomes one placeholder per id; the values are bound.
    ####################################
    query["handViewerSortRows"] = """
        select h.id, h.startTime, gt.bigBlind, h.finalPot, h.siteHandNo, h.splashPot,
               s.name, p.name, hp.position, hp.startCards, hp.winnings, hp.committed, hp.rake
            from Hands h
            join Gametypes gt on gt.id = h.gametypeId
            join HandsPlayers hp on hp.handId = h.id
            join Players p on p.id = hp.playerId
            join Sites s on s.id = p.siteId
        where h.id in (<hand_ids>)"""

    query["handViewerStartingCardRows"] = """
        select h.id, gt.category, s.name, p.name, hp.card1, hp.card2
            from Hands h
            join Gametypes gt on gt.id = h.gametypeId
            join HandsPlayers hp on hp.handId = h.id
            join Players p on p.id = hp.playerId
            join Sites s on s.id = p.siteId
        where h.id in (<hand_ids>)"""

    ####################################
    # Querry to get all hands in a date range for cash games session
    ####################################
    query["handsInRangeSession"] = """
        select h.id
            from Hands h

        where h.startTime <datetest>
           """

    ####################################
    # Querry to get all hands in a date range for cash games session variation filter
    ####################################
    query["handsInRangeSessionFilter"] = """
        select distinct h.id
        from Hands h
        join Gametypes gt on h.gametypeId = gt.id
        join HandsPlayers hp on h.id = hp.handId  -- utilisation de HandsPlayers
        where h.startTime <datetest>
        <game_test>
        <limit_test>
        <player_test>
        <position_test>
    """

    ####################################
    # The same hands for the tournament viewer, each with its tournament's
    # category, limit and buy-in, which GuiTourHandViewer filters on (#650)
    ####################################
    query["tourneyHandsInRangeSessionFilter"] = """
        select distinct h.id, tt.category, tt.limitType, tt.buyin, tt.fee, tt.currency
        from Hands h
        join Gametypes gt on h.gametypeId = gt.id
        join HandsPlayers hp on h.id = hp.handId
        left join Tourneys t on h.tourneyId = t.id
        left join TourneyTypes tt on t.tourneyTypeId = tt.id
        where h.startTime <datetest>
        <game_test>
        <limit_test>
        <player_test>
        <position_test>
    """

    ####################################
    # The tournament of one hand: a hand loaded from the database does not carry it (#1013)
    ####################################
    query["handTourneyId"] = """
        SELECT tourneyId
        FROM Hands
        WHERE id = %s
    """

    ####################################
    # The hands whose room hand number or fpdb id is the number searched for
    # in the Hand Viewer
    ####################################
    query["handsMatchingNumber"] = """
        SELECT id, siteHandNo
        FROM Hands
        WHERE siteHandNo = %s OR id = %s
    """

    query["getPlayerId"] = """
        SELECT id
        FROM Players
        WHERE siteId = %s
        AND name = %s
    """

    ####################################
    # Query to get a single hand for the replayer
    ####################################
    query["singleHand"] = """
             SELECT h.*
                FROM Hands h
                WHERE id = %s"""

    ####################################
    # Query to get run it twice boards for the replayer
    ####################################
    query["singleHandBoards"] = """
             SELECT b.*
                FROM Boards b
                WHERE handId = %s"""

    ####################################
    # Query to get a single player hand for the replayer
    ####################################
    query["playerHand"] = """
        SELECT
                    hp.seatno,
                    round(hp.winnings / 100.0,2) as winnings,
                    hp.committed AS committed_cents,
                    hp.common AS common_cents,
                    p.name,
                    round(hp.startCash / 100.0,2) as chips,
                    hp.card1,hp.card2,hp.card3,hp.card4,hp.card5,
                    hp.card6,hp.card7,hp.card8,hp.card9,hp.card10,
                    hp.card11,hp.card12,hp.card13,hp.card14,hp.card15,
                    hp.card16,hp.card17,hp.card18,hp.card19,hp.card20,
                    hp.position,
                    round(hp.startBounty / 100.0,2) as bounty,
                    round(hp.endBounty / 100.0,2) as endbounty,
                    hp.sitout,
                    hp.isCashOut,
                    hp.drawShowdownStreet,
                    hp.showed
                FROM
                    HandsPlayers as hp,
                    Players as p
                WHERE
                    hp.handId = %s
                    and p.id = hp.playerId
                ORDER BY
                    hp.seatno
            """

    ####################################
    # Query for the actions of a hand
    ####################################
    query["handActions"] = """
        SELECT
                  ha.actionNo,
                  ha.streetActionNo,
                  ha.playerId,
                  p.name,
                  ha.street,
                  ha.actionId,
                  ha.allIn,
                  round(ha.amount / 100.0,2) as bet,
                  round(ha.raiseTo / 100.0,2) as raiseto,
                  ha.numDiscarded,
                  ha.cardsDiscarded,
                  ha.amount AS amount_cents,
                  ha.raiseTo AS raise_to_cents
            FROM
                  HandsActions as ha,
                  Players as p,
                  Hands as h
            WHERE
                      h.id = %s
                  AND ha.handId = h.id
                  AND ha.playerId = p.id
            ORDER BY
                  ha.id ASC
            """

    ####################################
    # The table size of a stored hand (#984): Hand.select rebuilds a hand
    # without it, and the replay context must not take the default for it.
    ####################################
    query["replayerTableSize"] = """
            SELECT g.maxSeats
            FROM Hands h
            JOIN Gametypes g ON g.id = h.gametypeId
            WHERE h.id = %s"""

    ####################################
    # Queries to rebuild/modify hudcache
    ####################################

    return query
