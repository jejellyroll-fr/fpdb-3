"""The tournament lines of the replayer's header (#1013)."""

import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import replay_tourney_header as header
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replay_tourney_header import TourneyHeader, mixed_game_label, tournament_clock, tournament_figures
from fpdb_3_legacy.sql_schema_tourney_payouts import tourney_payout_queries
from fpdb_3_legacy.tourney_payouts import TourneyFacts


@pytest.mark.parametrize(
    ("categories", "limits", "label"),
    [
        (["holdem"], ["nl"], ""),
        (["holdem", "holdem"], ["fl"], ""),
        (["holdem", "omahahilo", "razz", "studhi", "studhilo"], ["fl"], "HORSE"),
        (["holdem", "omahahilo", "studhi"], ["fl"], "HORSE"),
        (["holdem", "omahahilo", "razz", "studhi", "studhilo", "27_3draw", "badugi"], ["fl", "nl", "pl"], "8-Game"),
        (["holdem"], ["fl", "nl"], "8-Game"),  # limit and no limit hold'em are two games
        (["27_3draw", "razz"], ["fl"], "8-Game"),
        ([], [], ""),
    ],
)
def test_the_mix_is_named_from_the_games_and_limits_played(categories, limits, label) -> None:
    assert mixed_game_label(categories, limits) == label


def test_clock_gives_elapsed_against_total() -> None:
    first, last = datetime(2026, 1, 1, 18, 0), datetime(2026, 1, 1, 21, 12)
    assert tournament_clock(datetime(2026, 1, 1, 19, 5), first, last) == "Tournament time: 01h 05m / 03h 12m"


def test_clock_stays_within_the_span_and_is_silent_without_one() -> None:
    first, last = datetime(2026, 1, 1, 18, 0), datetime(2026, 1, 1, 19, 0)
    assert tournament_clock(datetime(2026, 1, 1, 17, 0), first, last) == "Tournament time: 00h 00m / 01h 00m"
    assert tournament_clock(datetime(2026, 1, 1, 23, 0), first, last) == "Tournament time: 01h 00m / 01h 00m"
    assert tournament_clock(None, first, last) == ""
    assert tournament_clock(first, None, last) == ""
    assert tournament_clock(first, first, first) == ""


def test_figures_leave_out_what_is_not_stored() -> None:
    assert tournament_figures(TourneyFacts()) == ""
    line = tournament_figures(TourneyFacts(entries=90, prize_pool=90000, buy_in=1000, currency="USD", number=555))
    assert line == "Tournament #555  ·  Buy-in $10.00  ·  90 entries  ·  Prize pool $900.00"
    assert tournament_figures(TourneyFacts(entries=9)) == "9 entries"


class _Db:
    """A SQLite database with the few tables the header reads, behind the Database cursor API."""

    def __init__(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.executescript(
            """
            CREATE TABLE Gametypes (id INTEGER PRIMARY KEY, category TEXT, limitType TEXT);
            CREATE TABLE Hands (id INTEGER PRIMARY KEY, tourneyId INT, gametypeId INT, startTime TEXT);
            CREATE TABLE TourneyTypes (id INTEGER PRIMARY KEY, buyIn INT, currency TEXT, knockout INT, koBounty INT, lottery INT);
            CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, tourneyTypeId INT, entries INT, prizepool INT, siteTourneyNo INT);
            INSERT INTO Gametypes VALUES (1, 'holdem', 'fl'), (2, 'razz', 'fl'), (3, 'holdem', 'nl');
            INSERT INTO TourneyTypes VALUES (1, 1000, 'USD', 0, 0, 0);
            INSERT INTO Tourneys VALUES (7, 1, 90, 90000, 555);
            INSERT INTO Hands VALUES (1, 7, 1, '2026-01-01 18:00:00'), (2, 7, 2, '2026-01-01 19:30:00'),
                                     (3, 7, 3, '2026-01-01 21:12:00'), (4, 8, 1, '2026-01-02 10:00:00');
            """
        )
        queries = {
            name: sql.replace("%s", "?")
            for name, sql in tourney_payout_queries("sqlite").items()
            if name.startswith("select")
        }
        self.sql = SimpleNamespace(query=queries)

    def get_cursor(self) -> sqlite3.Cursor:
        return self.connection.cursor()


def test_header_is_read_from_the_stored_tournament() -> None:
    result = header.load_tourney_header(_Db(), 7)
    assert result.mixed_label == "8-Game"
    assert result.figures == "Tournament #555  ·  Buy-in $10.00  ·  90 entries  ·  Prize pool $900.00"
    assert result.first_hand == datetime(2026, 1, 1, 18, 0)
    assert result.last_hand == datetime(2026, 1, 1, 21, 12)
    assert result.clock(datetime(2026, 1, 1, 19, 30)) == "Tournament time: 01h 30m / 03h 12m"


def test_a_tournament_without_stored_figures_has_a_bare_header() -> None:
    result = header.load_tourney_header(_Db(), 8)
    assert result.mixed_label == ""
    assert result.figures == ""
    assert result.clock(datetime(2026, 1, 2, 10, 0)) == ""


def _replayer(tourney_header: TourneyHeader | None, start: datetime | None) -> SimpleNamespace:
    return SimpleNamespace(
        handlist=[1, 2, 3],
        handidx=1,
        tourney_header=tourney_header,
        replay_model=SimpleNamespace(hand=SimpleNamespace(startTime=start)),
    )


def test_header_prefix_names_the_mix_and_the_tournament_clock() -> None:
    info = TourneyHeader("HORSE", "", datetime(2026, 1, 1, 18, 0), datetime(2026, 1, 1, 21, 0))
    prefix = GuiReplayer._header_prefix(_replayer(info, datetime(2026, 1, 1, 19, 0)))
    assert prefix.startswith("HORSE  ·  Hand 2/3  ·  ")
    assert "Tournament time: 01h 00m / 03h 00m" in prefix


def test_header_prefix_of_a_cash_hand_is_unchanged() -> None:
    prefix = GuiReplayer._header_prefix(_replayer(None, datetime(2026, 1, 1, 19, 0)))
    assert prefix.startswith("Hand 2/3  ·  ")
    assert "Tournament" not in prefix
