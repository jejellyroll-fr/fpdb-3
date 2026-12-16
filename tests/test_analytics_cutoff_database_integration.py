"""The point-in-time cutoff, executed on live PostgreSQL and MySQL (#985).

#985 asks for the before-time cutoff to compile *and execute* on SQLite,
PostgreSQL and MySQL. The compiled form is covered without a server by
``tests/test_analytics_query_cutoff.py``; what compiling cannot show is whether
the same predicate still means the same thing once a server plans it -- a bound
compared against the wrong type, or a ``<`` that a column's storage turns into
something else, compiles identically on every backend and answers differently
on one of them.

So this module writes a small corpus over a real schema and asks the engine for
the population and the money. The corpus is chosen so that each promise of the
contract fails on its own if it stops holding:

* the hand whose start time the instant comes from is out -- a point-in-time
  statistic is about what was known *before* it, so it excludes itself;
* a second hand sharing that instant is out too, because a tie cannot be
  ordered and the bound is strict;
* a hand with no start time is out, because ``NULL < instant`` is not true;
* the hand played first but imported last is in, because a population bounded
  by time is not a range of ids.

Skipped unless ``FPDB_TEST_DATABASES`` names ``postgresql`` or ``mysql``, as the
other live tests are. The skip is on the *request*, never on the connection: a
backend that was asked for and cannot be reached fails here rather than quietly
passing.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import Cutoff, Query, run_hand_ids, run_query
from fpdb_3_legacy.SQL import Sql
from tests.test_database_backend_integration import (
    _connection,
    _create_schema,
    _enabled_backends,
    _LiveDatabase,
)

pytestmark = pytest.mark.integration

#: The two servers this module executes on. SQLite is exercised by the whole
#: suite already, and by the compile-time tests of the same contract.
LIVE_BACKENDS = ("postgresql", "mysql")

#: The instant every population below stops at: the target hand's own start.
CUTOFF = Cutoff(datetime(2026, 5, 1, 12, 0, 0))

TARGET_HAND = 2
TIE_HAND = 3
LATE_HAND = 4
UNDATED_HAND = 5
EARLY_HAND = 1
EARLIEST_HAND = 6

#: ``(hand id, startTime, importTime, committed, winnings, totalProfit)``, in
#: *import* order: hand 6 was played first and imported last, hand 5 has no
#: start time at all, and hands 2 and 3 share the instant of the cutoff.
HAND_ROWS: tuple[tuple[int, str | None, str, int, int, int], ...] = (
    (EARLY_HAND, "2026-05-01 09:00:00", "2026-05-01 09:05:00", 250, 0, -250),
    (TARGET_HAND, "2026-05-01 12:00:00", "2026-05-01 12:05:00", 100, 1000, 900),
    (TIE_HAND, "2026-05-01 12:00:00", "2026-05-01 12:10:00", 400, 800, 400),
    (LATE_HAND, "2026-05-01 14:00:00", "2026-05-01 14:05:00", 50, 100, 50),
    (UNDATED_HAND, None, "2026-05-01 15:00:00", 700, 1400, 700),
    (EARLIEST_HAND, "2026-05-01 08:00:00", "2026-05-01 20:05:00", 100, 200, 100),
)

#: What the corpus holds strictly before the cutoff: the hand imported first
#: and the one played before it, imported last.
POPULATION_HANDS = (EARLY_HAND, EARLIEST_HAND)

#: The money of those two hands, added: -250 and +100, read off ``HAND_ROWS``.
POPULATION_PROFIT = -150.0

#: The money of the whole corpus, added: what an unbounded report returns.
CORPUS_PROFIT = 1900.0

SITE_ID = 1
GAMETYPE_ID = 1
FILE_ID = 1
PLAYER_ID = 1
#: ``HandsActions.actionId`` is a foreign key; ``Actions`` is a lookup table.
ACTION_ID = 3
ACTION_NAME = "folds"
#: Every seat of the corpus starts the hand with the same stack, in cents.
START_CASH = 10000
#: A room's hand number, kept apart from the id so an id says nothing about it.
SITE_HAND_NO_BASE = 500000

#: One NL100 EUR ring game, the game the corpus was dealt at: ``(id, siteId,
#: currency, type, base, category, limitType, hiLo, mix, smallBlind, bigBlind,
#: smallBet, bigBet, maxSeats, ante, buyinType)``, in the column order of
#: :data:`STATEMENTS`.
GAMETYPE_ROW = (
    GAMETYPE_ID,
    SITE_ID,
    "EUR",
    "ring",
    "hold",
    "holdem",
    "nl",
    "h",
    "none",
    50,
    100,
    50,
    100,
    6,
    0,
    "regular",
)

#: One statement per row the corpus writes, values bound. The analysers read a
#: statement assembled from parts as an injection site, literal parts or not.
STATEMENTS: Mapping[str, str] = {
    "site": "INSERT INTO Sites (id, name, code) VALUES (%s, %s, %s)",
    "gametype": (
        "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo, mix,"
        " smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    ),
    "file": "INSERT INTO Files (id, file, startTime, lastUpdate) VALUES (%s, %s, %s, %s)",
    "player": "INSERT INTO Players (id, name, siteId) VALUES (%s, %s, %s)",
    "action": "INSERT INTO Actions (id, name, code) VALUES (%s, %s, %s)",
    "hand": (
        "INSERT INTO Hands (id, tableName, siteHandNo, gametypeId, fileId, startTime, importTime,"
        " seats, heroSeat, maxPosition, playersVpi, playersAtStreet1, playersAtStreet2,"
        " playersAtStreet3, playersAtStreet4, playersAtShowdown, street0Raises, street1Raises,"
        " street2Raises, street3Raises, street4Raises)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, 2, 1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)"
    ),
    "hand_player": (
        "INSERT INTO HandsPlayers (handId, playerId, seatNo, sitout, startCash, effStack, card1,"
        " card2, common, committed, winnings, rake, rakeDealt, rakeContributed, rakeWeighted,"
        " totalProfit)"
        " VALUES (%s, %s, 1, false, %s, %s, 0, 0, 0, %s, %s, 0, 0, 0, 0, %s)"
    ),
    # MySQL's DDL gives ``amount``, ``raiseTo``, ``amountCalled`` and
    # ``numDiscarded`` no DEFAULT, and a strict server refuses the row that
    # leaves them out; PostgreSQL's DDL supplies the default. Naming them with
    # their zero keeps the one statement valid on both.
    "hand_action": (
        "INSERT INTO HandsActions (handId, playerId, street, actionNo, streetActionNo, actionId,"
        " amount, raiseTo, amountCalled, numDiscarded, actionType, allIn)"
        " VALUES (%s, %s, 0, %s, %s, %s, 0, 0, 0, 0, %s, false)"
    ),
}

#: Every schema declares ``Hands.startTime`` NOT NULL, so no database can hold
#: the hand whose chronology is unknown. The corpus relaxes that in the
#: throwaway schema it just created, to prove the compiled bound cannot count
#: such a hand even when one is there.
RELAX_START_TIME: Mapping[str, str] = {
    "postgresql": "ALTER TABLE Hands ALTER COLUMN startTime DROP NOT NULL",
    "mysql": "ALTER TABLE Hands MODIFY startTime DATETIME NULL",
}


class _LiveAnalyticsDatabase(_LiveDatabase):
    """A live connection as the engine's ``db``: a cursor, a backend, its catalogue."""

    def __init__(self, connection: Any, backend: str) -> None:
        super().__init__(connection, backend)
        self.sql = Sql(db_server=backend)


def _skip_unrequested(backend: str) -> None:
    """Skip only when the run did not ask for this backend."""
    if backend not in _enabled_backends():
        pytest.skip(f"live {backend} service not requested (FPDB_TEST_DATABASES)")


def _seed_corpus(connection: Any, backend: str) -> None:
    """Write the corpus in import order, so a hand's id says when it was stored."""
    with connection.cursor() as cursor:
        cursor.execute(RELAX_START_TIME[backend])
        cursor.execute(STATEMENTS["site"], (SITE_ID, "PokerStars", "PS"))
        cursor.execute(STATEMENTS["gametype"], GAMETYPE_ROW)
        cursor.execute(STATEMENTS["file"], (FILE_ID, "cutoff-corpus.txt", "2026-05-01 20:00:00", "2026-05-01 20:00:00"))
        cursor.execute(STATEMENTS["player"], (PLAYER_ID, "Hero", SITE_ID))
        cursor.execute(STATEMENTS["action"], (ACTION_ID, ACTION_NAME, "F"))
        for hand_id, start_time, import_time, committed, winnings, total_profit in HAND_ROWS:
            cursor.execute(
                STATEMENTS["hand"],
                (hand_id, "Table 1", SITE_HAND_NO_BASE + hand_id, GAMETYPE_ID, FILE_ID, start_time, import_time),
            )
            cursor.execute(
                STATEMENTS["hand_player"],
                (hand_id, PLAYER_ID, START_CASH, START_CASH, committed, winnings, total_profit),
            )
            cursor.execute(STATEMENTS["hand_action"], (hand_id, PLAYER_ID, hand_id, hand_id, ACTION_ID, ACTION_NAME))
    connection.commit()


@contextmanager
def _seeded_database(backend: str) -> Iterator[_LiveAnalyticsDatabase]:
    """An empty schema on the live server, holding the corpus of the cutoff."""
    with _connection(backend) as connection:
        _create_schema(connection, backend)
        _seed_corpus(connection, backend)
        yield _LiveAnalyticsDatabase(connection, backend)
        connection.rollback()


def _profit_query(cutoff: Cutoff | None = None, **filters: Any) -> Query:
    """The money report of a population: its decisions and the player's profit."""
    return Query(metric="total_profit", filters=filters, cutoff=cutoff)


@pytest.mark.parametrize("backend", LIVE_BACKENDS)
def test_the_population_is_the_hands_that_started_before_the_instant(backend: str) -> None:
    """The drill-down opens exactly the hands the metric counted, and no others."""
    _skip_unrequested(backend)
    with _seeded_database(backend) as live:
        population_hand_ids = run_hand_ids(live, _profit_query(CUTOFF))

    assert TARGET_HAND not in population_hand_ids, "the hand the instant comes from is not in its own past"
    assert TIE_HAND not in population_hand_ids, "a hand sharing the instant is out: the bound is strict"
    assert UNDATED_HAND not in population_hand_ids, "a hand with no start time is out: NULL < instant is not true"
    assert LATE_HAND not in population_hand_ids, "a hand played after the instant is out"
    assert population_hand_ids == list(POPULATION_HANDS), "the hand imported last started first, and counts"


@pytest.mark.parametrize("backend", LIVE_BACKENDS)
def test_the_bounded_totals_are_the_reference_population_s_totals(backend: str) -> None:
    """The bound narrows the money report to the same hands its ids name."""
    _skip_unrequested(backend)
    with _seeded_database(backend) as live:
        bounded_result = run_query(live, _profit_query(CUTOFF))
        reference_result = run_query(live, _profit_query(hand_id=list(POPULATION_HANDS)))
        unbounded_result = run_query(live, _profit_query())

    assert len(bounded_result.rows) == 1
    bounded_row = bounded_result.rows[0]
    assert bounded_row.opportunities == len(POPULATION_HANDS)
    assert bounded_row.value == pytest.approx(POPULATION_PROFIT), "the two hands' profits, added"

    reference_row = reference_result.rows[0]
    assert (bounded_row.opportunities, bounded_row.value) == (reference_row.opportunities, reference_row.value)

    # The bound is what leaves the other hands out: the same statement without
    # it counts every one of them, the undated hand included.
    everything_row = unbounded_result.rows[0]
    assert everything_row.opportunities == len(HAND_ROWS), "one decision per hand"
    assert everything_row.value == pytest.approx(CORPUS_PROFIT), "every hand's profit, added"
