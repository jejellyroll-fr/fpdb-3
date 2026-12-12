"""Tournament payout structures (#446): the prize for each finishing place.

A table added after the original schema, created by ``ensure_feature_tables``
on databases that predate it, so no ``DB_VERSION`` bump: it holds the payouts
a summary cannot give -- entered by hand or applied from a preset. Payouts a
summary does give are read from ``TourneysPlayers`` instead of copied here.
Amounts are stored x100, like ``TourneysPlayers.winnings``.
"""

from __future__ import annotations

_DDL = {
    "mysql": """CREATE TABLE TourneyPayouts (
                        id BIGINT UNSIGNED AUTO_INCREMENT NOT NULL, PRIMARY KEY (id),
                        tourneyId INT UNSIGNED NOT NULL, FOREIGN KEY (tourneyId) REFERENCES Tourneys(id),
                        place INT NOT NULL,
                        amount BIGINT NOT NULL,
                        source VARCHAR(32) NOT NULL,
                        UNIQUE KEY tourney_payout_place (tourneyId, place))
                        ENGINE=INNODB""",
    "postgresql": """CREATE TABLE TourneyPayouts (
                        id BIGSERIAL, PRIMARY KEY (id),
                        tourneyId INT NOT NULL, FOREIGN KEY (tourneyId) REFERENCES Tourneys(id),
                        place INT NOT NULL,
                        amount BIGINT NOT NULL,
                        source VARCHAR(32) NOT NULL,
                        UNIQUE (tourneyId, place))""",
    "sqlite": """CREATE TABLE TourneyPayouts (
                        id INTEGER PRIMARY KEY,
                        tourneyId INT NOT NULL,
                        place INT NOT NULL,
                        amount INT NOT NULL,
                        source TEXT NOT NULL,
                        FOREIGN KEY (tourneyId) REFERENCES Tourneys(id),
                        UNIQUE (tourneyId, place))""",
}

# %s placeholders; finalize_query_placeholders turns them into ? for SQLite.
_QUERIES = {
    "selectTourneyPayouts": "SELECT place, amount, source FROM TourneyPayouts WHERE tourneyId = %s ORDER BY place",
    "deleteTourneyPayouts": "DELETE FROM TourneyPayouts WHERE tourneyId = %s",
    "insertTourneyPayout": "INSERT INTO TourneyPayouts (tourneyId, place, amount, source) VALUES (%s, %s, %s, %s)",
    "selectTourneyResults": """SELECT tp.rank, tp.winnings FROM TourneysPlayers tp
                        WHERE tp.tourneyId = %s AND tp.rank IS NOT NULL ORDER BY tp.rank""",
    "selectTourneyFacts": """SELECT t.entries, t.prizepool, tt.buyIn, tt.currency, tt.knockout, tt.koBounty,
                        t.siteTourneyNo, tt.lottery
                        FROM Tourneys t JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId
                        WHERE t.id = %s""",
    "selectHandTourneyId": "SELECT tourneyId FROM Hands WHERE id = %s",
    # The replayer header's tournament clock (#1013): when the first and the last stored hand were dealt.
    "selectTourneyGames": """SELECT DISTINCT g.category, g.limitType FROM Hands h
                        JOIN Gametypes g ON g.id = h.gametypeId WHERE h.tourneyId = %s""",
    "selectTourneyHandSpan": "SELECT MIN(startTime), MAX(startTime) FROM Hands WHERE tourneyId = %s",
    # A knockout hand's bounty rules (#447): bounty, progressive or not, buy-in, starting stack, currency.
    "selectHandKnockoutRules": """SELECT tt.knockout, tt.koBounty, tt.progressive, tt.buyIn, tt.buyInChips,
                        tt.currency
                        FROM Hands h JOIN Tourneys t ON t.id = h.tourneyId
                        JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId
                        WHERE h.id = %s""",
    # The tournament graph's ICM line: the player's hands that went to showdown after someone was all-in.
    "selectTourneyAllInHands": """SELECT h.tourneyId, h.id, pl.name FROM HandsPlayers hp
                        JOIN Hands h ON h.id = hp.handId
                        JOIN Players pl ON pl.id = hp.playerId
                        WHERE hp.playerId = %s AND h.tourneyId IS NOT NULL AND hp.sawShowdown
                        AND EXISTS (SELECT 1 FROM HandsPlayers ai WHERE ai.handId = h.id AND ai.wentAllIn)
                        ORDER BY h.startTime, h.id""",
}


def tourney_payout_queries(db_server: str) -> dict[str, str]:
    """The TourneyPayouts DDL for ``db_server``, and the queries that read and write it."""
    queries = dict(_QUERIES)
    ddl = _DDL.get(db_server)
    if ddl is not None:
        queries["createTourneyPayoutsTable"] = ddl
    return queries
