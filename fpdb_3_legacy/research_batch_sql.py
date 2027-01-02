"""Explicit, parameterized reads for request-scoped Research hand loading."""

# Keep projections in the same order as the corresponding single-hand reads.
# The first column identifies the internal hand and is removed by the buffer.
_READS = {
    "table_size": """
        SELECT h.id, COUNT(CASE WHEN hp.sitout = FALSE THEN 1 END)
        FROM Hands h JOIN HandsPlayers hp ON hp.handId = h.id
        WHERE h.id IN ({marks})
        GROUP BY h.id
    """,
    "hero_seat": "SELECT id, heroseat FROM Hands WHERE id IN ({marks})",
    "get_gameinfo_from_hid": """
        SELECT h.id, s.name, g.category, g.base, g.type, g.limitType, g.hilo,
               round(g.smallBlind / 100.0, 2), round(g.bigBlind / 100.0, 2),
               round(g.smallBet / 100.0, 2), round(g.bigBet / 100.0, 2),
               g.currency, h.gametypeId, g.split
        FROM Hands h
        JOIN Gametypes g ON g.id = h.gametypeId
        JOIN HandsPlayers hp ON hp.handId = h.id
        JOIN Players p ON p.id = hp.playerId
        JOIN Sites s ON s.id = p.siteId
        WHERE h.id IN ({marks})
        ORDER BY h.id, hp.seatno
    """,
    "playerHand": """
        SELECT hp.handId, hp.seatno, round(hp.winnings / 100.0, 2) AS winnings,
               hp.committed AS committed_cents, hp.common AS common_cents, p.name,
               round(hp.startCash / 100.0, 2) AS chips,
               hp.card1, hp.card2, hp.card3, hp.card4, hp.card5,
               hp.card6, hp.card7, hp.card8, hp.card9, hp.card10,
               hp.card11, hp.card12, hp.card13, hp.card14, hp.card15,
               hp.card16, hp.card17, hp.card18, hp.card19, hp.card20,
               hp.position, round(hp.startBounty / 100.0, 2) AS bounty,
               round(hp.endBounty / 100.0, 2) AS endbounty,
               hp.sitout, hp.isCashOut, hp.drawShowdownStreet, hp.showed
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        WHERE hp.handId IN ({marks})
        ORDER BY hp.handId, hp.seatno
    """,
    "singleHand": "SELECT h.id, h.* FROM Hands h WHERE h.id IN ({marks})",
    "handProvenance": "SELECT id, sourceProvenance, sourceResolved FROM Hands WHERE id IN ({marks})",
    "handActions": """
        SELECT h.id, ha.actionNo, ha.streetActionNo, ha.playerId, p.name,
               ha.street, ha.actionId, ha.allIn, round(ha.amount / 100.0, 2) AS bet,
               round(ha.raiseTo / 100.0, 2) AS raiseto, ha.numDiscarded,
               ha.cardsDiscarded, ha.amount AS amount_cents, ha.raiseTo AS raise_to_cents
        FROM HandsActions ha
        JOIN Hands h ON h.id = ha.handId
        JOIN Players p ON p.id = ha.playerId
        WHERE h.id IN ({marks})
        ORDER BY h.id, ha.id
    """,
    "get_hands_showdown": """
        SELECT hs.handId, p.name, hs.combo, hs.cards
        FROM HandsShowdown hs JOIN Players p ON p.id = hs.playerId
        WHERE hs.handId IN ({marks})
    """,
    "get_hands_cashout": """
        SELECT hc.handId, p.name, hc.amount, hc.fee
        FROM HandsCashout hc JOIN Players p ON p.id = hc.playerId
        WHERE hc.handId IN ({marks})
    """,
    "get_hands_splash": """
        SELECT hp.handId, p.name, hp.splashWinnings
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        WHERE hp.handId IN ({marks}) AND hp.splashWinnings <> 0
    """,
}


def batch_read_sql(operation: str, placeholder: str, count: int) -> str:
    """Build only placeholder lists. Hand IDs are always passed separately."""
    if placeholder not in ("?", "%s") or count < 1:
        raise ValueError("Invalid batch read parameters")
    return _READS[operation].format(marks=",".join([placeholder] * count))
