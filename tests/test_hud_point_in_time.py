"""Point-in-time HUD statistics of a replayed hand (#985).

The contract these tests check is the one a dynamic HUD needs: given a frame of
the Replayer, every number it shows is what the player had done **before** that
hand was dealt -- never what they did afterwards, never the hand itself, and
never a zero standing in for "we do not know".

The fixture is one small hand-built database rather than an imported corpus,
because the cases that matter are exactly the ones an import makes hard to aim
at: a hand played earlier but imported later, two hands sharing a timestamp, a
target hand and its neighbours on the same day, the same alias on two rooms, two
currencies on one room, a cash game and a tournament, two stakes. Each row is
written with a fixed statement from :data:`STATEMENTS` and its values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from fpdb_3_legacy.analytics_definitions import DefinitionRegistry, parse_definition
from fpdb_3_legacy.analytics_query import Cutoff, Query, run_query
from fpdb_3_legacy.hud_point_in_time import (
    AVAILABLE,
    FACTS_CONTEXT,
    MANUAL_STATS,
    MISSING,
    RECONSTRUCTED_LABEL,
    SESSION_LENGTH,
    STALE,
    UNSUPPORTED,
    WINDOW_ALL,
    WINDOW_SESSION,
    WINDOW_TODAY,
    GameProfile,
    PointInTimeCache,
    ReplayHand,
    ReplayPopulationSpec,
    ReplayStatsProvider,
    SeatProfile,
    comparable_blind_band,
    drilldown_query,
    inventory,
    manual_population_query,
    poker_day_start,
    seat_bounds,
    spec_for_hand,
    window_interval,
)

# -- the fixture -------------------------------------------------------------

WINAMAX = "Winamax"
POKERSTARS = "PokerStars"

HERO = 1
VILLAIN = 2
HERO_ELSEWHERE = 3

#: NL100 EUR on Winamax: the game the replayed hand was dealt at.
NL100_EUR = 10
#: NL200 EUR on Winamax: the same game at another stake, which the default
#: profile's comparable-blind band includes and a strict one does not.
NL200_EUR = 11
#: NL100 in dollars on the same room: a total over two currencies is not a total.
NL100_USD = 12
#: A tournament, so cash and tour populations cannot mix.
TOURNAMENT = 13
#: NL100 on another room, for the alias that exists on both.
NL100_ELSEWHERE = 14

#: The replayed hand: its start time is the cutoff of every population below.
TARGET_HAND = 2
CUTOFF = datetime(2026, 5, 1, 12, 0, 0)

#: ``(hand id, gametype, startTime, seats, tourneyId, importTime)``, in *import*
#: order: hand 4 was played first and imported last, hand 5 ties with the target.
HANDS: tuple[tuple[int, int, str, int, int | None, str], ...] = (
    (1, NL100_EUR, "2026-05-01 10:00:00", 6, None, "2026-05-01 10:05:00"),
    (TARGET_HAND, NL100_EUR, "2026-05-01 12:00:00", 6, None, "2026-05-01 12:05:00"),
    (3, NL100_EUR, "2026-05-01 14:00:00", 6, None, "2026-05-01 14:05:00"),
    (4, NL100_EUR, "2026-05-01 09:00:00", 6, None, "2026-05-01 18:00:00"),
    (5, NL100_EUR, "2026-05-01 12:00:00", 6, None, "2026-05-01 12:10:00"),
    (6, NL200_EUR, "2026-05-01 11:00:00", 6, None, "2026-05-01 11:05:00"),
    (7, NL100_USD, "2026-05-01 11:30:00", 6, None, "2026-05-01 11:35:00"),
    (8, TOURNAMENT, "2026-05-01 11:45:00", 9, 1, "2026-05-01 11:50:00"),
    # 25 hours before the cutoff: outside a session window, inside all history.
    (9, NL100_EUR, "2026-04-30 11:00:00", 6, None, "2026-04-30 11:05:00"),
    # A three-handed table, for the profile's table-size band.
    (10, NL100_EUR, "2026-05-01 10:30:00", 3, None, "2026-05-01 10:35:00"),
    # Another room, played by the same alias as the hero.
    (11, NL100_ELSEWHERE, "2026-05-01 10:15:00", 6, None, "2026-05-01 10:20:00"),
    # Late the previous evening: in the poker day of a 06:00 day start only.
    (12, NL100_EUR, "2026-04-30 20:00:00", 6, None, "2026-04-30 20:05:00"),
)

#: ``(hand id, player id, seat, startCash, committed, winnings, totalProfit)``.
#: The hero plays everything that is his; the villain only hand 1 and hand 3.
HAND_PLAYERS: tuple[tuple[int, int, int, int, int, int, int], ...] = (
    (1, HERO, 1, 10000, 500, 1500, 1000),
    (1, VILLAIN, 2, 10000, 500, 0, -500),
    (TARGET_HAND, HERO, 1, 10000, 300, 0, -300),
    (TARGET_HAND, VILLAIN, 2, 10000, 300, 900, 600),
    (3, HERO, 1, 12000, 700, 0, -700),
    (3, VILLAIN, 2, 12000, 700, 2100, 1400),
    (4, HERO, 1, 9000, 200, 600, 400),
    (5, HERO, 1, 9500, 250, 0, -250),
    (6, HERO, 1, 20000, 800, 2400, 1600),
    (7, HERO, 1, 10000, 100, 0, -100),
    (8, HERO, 1, 3000, 0, 0, 0),
    (9, HERO, 1, 10000, 400, 1200, 800),
    (10, HERO, 1, 10000, 100, 300, 200),
    (11, HERO_ELSEWHERE, 1, 10000, 600, 1800, 1200),
    (12, HERO, 1, 10000, 350, 0, -350),
)

#: ``(hand id, player id, street0VPI, vpi chance, aggr, aggr chance)``: the
#: preflop flags the manual family aggregates, the same columns HudCache rolls up.
PREFLOP_FLAGS: tuple[tuple[int, int, int, int, int, int], ...] = (
    (1, HERO, 1, 1, 1, 1),
    (1, VILLAIN, 1, 1, 0, 1),
    (TARGET_HAND, HERO, 1, 1, 0, 1),
    (TARGET_HAND, VILLAIN, 0, 0, 0, 0),
    (3, HERO, 1, 1, 1, 1),
    (4, HERO, 0, 1, 0, 1),
    (5, HERO, 1, 1, 1, 1),
    (6, HERO, 1, 1, 0, 1),
    (7, HERO, 1, 1, 1, 1),
    (9, HERO, 1, 1, 1, 1),
    (10, HERO, 1, 1, 0, 1),
    (11, HERO_ELSEWHERE, 1, 1, 1, 1),
    (12, HERO, 1, 1, 1, 1),
)

#: One preflop decision facing a 3-bet per hand, for the hero's pre-cutoff hands.
#: ``(hand id, player id, response)``: two folds and a call, so the definition's
#: own rate is 2/3 and the manual family's ``fold_to_cbet_flop`` is a 0/1 sample.
DECISIONS: tuple[tuple[int, int, str], ...] = (
    (1, HERO, "fold"),
    (4, HERO, "fold"),
    (9, HERO, "call"),
)

# Codacy refuses SQL string building in tests: one row per statement, values bound.
STATEMENTS: Mapping[str, str] = {
    "site": "INSERT INTO Sites (name, code) VALUES (?, ?)",
    "site_lookup": "SELECT id FROM Sites WHERE name = ?",
    "player": "INSERT INTO Players (id, name, siteId, hero) VALUES (?, ?, ?, 0)",
    "gametype": (
        "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo,"
        " mix, smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType, fast,"
        " newToGame, homeGame, split)"
        " VALUES (?, ?, ?, ?, 'hold', 'holdem', 'nl', 'h', 'none', 50, ?, 50, 100, ?, 0,"
        " 'regular', 0, 0, 0, 0)"
    ),
    "hand": (
        "INSERT INTO Hands (id, tableName, siteHandNo, gametypeId, tourneyId, fileId, startTime,"
        " importTime, seats, heroSeat, maxPosition, playersVpi, playersAtStreet1,"
        " playersAtStreet2, playersAtStreet3, playersAtStreet4, playersAtShowdown,"
        " street0Raises, street1Raises, street2Raises, street3Raises, street4Raises)"
        " VALUES (:hand, 'Table', :hand, :gametype, :tourney, 1, :start_time, :import_time,"
        " :seats, 1, :seats, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)"
    ),
    "hand_player": (
        "INSERT INTO HandsPlayers (handId, playerId, seatNo, sitout, startCash, effStack,"
        " committed, winnings, rake, rakeDealt, rakeContributed, rakeWeighted, totalProfit,"
        " allInEV, card1, card2, common, street0VPI, street0VPIChance, street0Aggr,"
        " street0AggrChance, street1Seen, sawShowdown, wonAtSD, street1CBDone,"
        " street1CBChance, foldToStreet1CBDone, foldToStreet1CBChance)"
        " VALUES (:hand, :player, :seat, 0, :start_cash, :start_cash, :committed, :winnings,"
        " 0, 0, 0, 0, :profit, :profit, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 1)"
    ),
    "faced_cbet_fold": (
        "UPDATE HandsPlayers SET foldToStreet1CBDone = 1 WHERE handId = ? AND playerId = ?"
    ),
    "facing_cbet": (
        "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, labels,"
        " response, isHero) VALUES (?, ?, ?, 1, 'flop', '[\"facing_cbet\"]', ?, 1)"
    ),
    "preflop_flags": (
        "UPDATE HandsPlayers SET street0VPI = ?, street0VPIChance = ?, street0Aggr = ?,"
        " street0AggrChance = ? WHERE handId = ? AND playerId = ?"
    ),
    "action": (
        "INSERT INTO HandsActions (handId, playerId, street, actionNo, streetActionNo, actionId,"
        " actionType, allIn)"
        " VALUES (?, ?, 0, ?, ?, 3, 'folds', 0)"
    ),
    "situation": (
        "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, labels,"
        " response, isHero)"
        " VALUES (?, ?, ?, 0, 'preflop', '[\"facing_3bet\"]', ?, 1)"
    ),
    "reference_hands": (
        "SELECT COUNT(*) FROM HandsPlayers hp"
        " JOIN Hands h ON h.id = hp.handId"
        " JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE hp.playerId = ? AND h.startTime < ? AND h.id <> ? AND g.type = 'ring'"
        " AND g.category = 'holdem' AND g.limitType = 'nl' AND g.currency = 'EUR'"
    ),
    "reference_profit": (
        "SELECT COALESCE(SUM(hp.totalProfit), 0) FROM HandsPlayers hp"
        " JOIN Hands h ON h.id = hp.handId"
        " JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE hp.playerId = ? AND h.startTime < ? AND h.id <> ? AND g.type = 'ring'"
        " AND g.category = 'holdem' AND g.limitType = 'nl' AND g.currency = 'EUR'"
    ),
    "reference_vpip_chance": (
        "SELECT COALESCE(SUM(hp.street0VPIChance), 0) FROM HandsPlayers hp"
        " JOIN Hands h ON h.id = hp.handId"
        " JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE hp.playerId = ? AND h.startTime < ? AND h.id <> ? AND g.type = 'ring'"
        " AND g.category = 'holdem' AND g.limitType = 'nl' AND g.currency = 'EUR'"
    ),
    "mark_stale": "UPDATE AnalyticsMeta SET value = '0' WHERE name = ?",
}


def _insert_hand(
    cursor: Any,
    hand_id: int,
    gametype_id: int,
    start_time: str,
    seats: int,
    tourney_id: int | None,
    import_time: str,
) -> None:
    """Write one hand row, with only the values a test cares about."""
    cursor.execute(
        STATEMENTS["hand"],
        {
            "hand": hand_id,
            "gametype": gametype_id,
            "tourney": tourney_id,
            "start_time": start_time,
            "import_time": import_time,
            "seats": seats,
        },
    )


def _insert_hand_player(
    cursor: Any,
    hand_id: int,
    player_id: int,
    seat: int,
    start_cash: int,
    committed: int,
    winnings: int,
    profit: int,
) -> None:
    """Write one hand-player row: the seat, its money and its result."""
    cursor.execute(
        STATEMENTS["hand_player"],
        {
            "hand": hand_id,
            "player": player_id,
            "seat": seat,
            "start_cash": start_cash,
            "committed": committed,
            "winnings": winnings,
            "profit": profit,
        },
    )


def _site_id(cursor: Any, name: str) -> int:
    """The id of a shipped room, added when the configuration does not list it."""
    cursor.execute(STATEMENTS["site_lookup"], (name,))
    found = cursor.fetchone()
    if found is not None:
        return int(found[0])
    cursor.execute(STATEMENTS["site"], (name, name[:1]))
    return int(cursor.lastrowid)


def _seed(db: Any) -> None:
    """Write the whole fixture database."""
    cursor = db.get_cursor()
    # ``recreate_tables`` has already seeded the shipped rooms, so the fixture
    # binds to their ids rather than inventing its own.
    winamax = _site_id(cursor, WINAMAX)
    pokerstars = _site_id(cursor, POKERSTARS)
    cursor.execute(STATEMENTS["player"], (HERO, "Hero", winamax))
    cursor.execute(STATEMENTS["player"], (VILLAIN, "Villain", winamax))
    cursor.execute(STATEMENTS["player"], (HERO_ELSEWHERE, "Hero", pokerstars))
    for gametype_id, site_id, currency, kind, big_blind, max_seats in (
        (NL100_EUR, winamax, "EUR", "ring", 100, 6),
        (NL200_EUR, winamax, "EUR", "ring", 200, 6),
        (NL100_USD, winamax, "USD", "ring", 100, 6),
        (TOURNAMENT, winamax, "EUR", "tour", 20, 9),
        (NL100_ELSEWHERE, pokerstars, "USD", "ring", 100, 6),
    ):
        cursor.execute(
            STATEMENTS["gametype"],
            (gametype_id, site_id, currency, kind, big_blind, max_seats),
        )
    for hand_id, gametype_id, start_time, seats, tourney_id, import_time in HANDS:
        _insert_hand(cursor, hand_id, gametype_id, start_time, seats, tourney_id, import_time)
    for hand_id, player_id, seat, start_cash, committed, winnings, profit in HAND_PLAYERS:
        _insert_hand_player(cursor, hand_id, player_id, seat, start_cash, committed, winnings, profit)
    for hand_id, player_id, vpip, chance, aggr, aggr_chance in PREFLOP_FLAGS:
        cursor.execute(
            STATEMENTS["preflop_flags"],
            (vpip, chance, aggr, aggr_chance, hand_id, player_id),
        )
    for action_no, (hand_id, player_id, response) in enumerate(DECISIONS, start=1):
        cursor.execute(STATEMENTS["action"], (hand_id, player_id, action_no, action_no))
        cursor.execute(STATEMENTS["situation"], (hand_id, player_id, action_no, response))
    db.commit()


@pytest.fixture
def replayed_db(fresh_db: Any) -> Any:
    """The fixture database, with the analytics lifecycle stamped current."""
    _seed(fresh_db)
    return fresh_db


#: Which part of a spec a flat test keyword belongs to, so that one keyword still
#: changes one thing.
_OWNER: dict[str, str] = {
    "hand": "hand",
    "game": "game",
    "seat": "seat",
    "site": "hand",
    "hand_no": "hand",
    "db_hand_id": "hand",
    "cutoff": "hand",
    "imported_at": "hand",
    "category": "game",
    "limit_type": "game",
    "currency": "game",
    "big_blind": "game",
    "bb_mult": "game",
    "scope": "game",
    "blind_level": "game",
    "window": "seat",
    "day_start": "seat",
    "seats_low": "seat",
    "seats_high": "seat",
    "table_size": "seat",
}


def _spec(**overrides: Any) -> ReplayPopulationSpec:
    """The hero's population at the replayed hand, with some fields changed."""
    parts: dict[str, Any] = {
        "hand": ReplayHand(
            site=WINAMAX,
            hand_no="2",
            db_hand_id=TARGET_HAND,
            cutoff=CUTOFF,
        ),
        "game": GameProfile(
            category="holdem",
            limit_type="nl",
            currency="EUR",
            big_blind=100,
            bb_mult=1000,
        ),
        "seat": SeatProfile(table_size=6),
        "player": "Hero",
        "player_id": HERO,
    }
    for name, value in overrides.items():
        owner = _OWNER.get(name)
        if owner is None:
            parts[name] = value
        elif owner == name:
            parts[owner] = value
        else:
            parts[owner] = replace(parts[owner], **{name: value})
    return ReplayPopulationSpec(**parts)


def _provider() -> ReplayStatsProvider:
    """A provider over the shipped definition library, with a fresh cache."""
    return ReplayStatsProvider()


def _ids(db: Any, spec: ReplayPopulationSpec, provider: ReplayStatsProvider | None = None) -> set[int]:
    """The drill-down ids of a population."""
    reader = provider or _provider()
    return set(reader.drilldown_hand_ids(db, spec))


# ---------------------------------------------------------------------------
# Which hands the population holds.
# ---------------------------------------------------------------------------


class TestThePopulation:
    """Chronology is ``startTime``, and nothing else."""

    def test_only_the_hands_strictly_before_the_cutoff_are_counted(self, replayed_db: Any) -> None:
        # The comparable stakes are in (the live profile's own band), the target,
        # its neighbours after it and the tie with it are not.
        assert _ids(replayed_db, _spec()) == {1, 4, 6, 9, 10, 12}

    def test_the_target_hand_never_counts_in_itself(self, replayed_db: Any) -> None:
        counted = _ids(replayed_db, _spec())

        assert TARGET_HAND not in counted
        stats = _provider().stats_for(replayed_db, _spec(), names=("hands",))
        assert stats.values["hands"].value == len(counted)

    def test_a_hand_sharing_the_cutoff_timestamp_is_excluded(self, replayed_db: Any) -> None:
        """A tie cannot be ordered, so the conservative side is the only one."""
        assert 5 not in _ids(replayed_db, _spec())

    def test_import_order_is_not_chronology(self, replayed_db: Any) -> None:
        """Hand 4 was played first and imported last; it is in the population."""
        counted = _ids(replayed_db, _spec())

        assert 4 in counted
        assert 3 not in counted

    def test_every_drill_down_id_is_inside_the_cutoff(self, replayed_db: Any) -> None:
        statement, params = drilldown_query(_spec(), "?", 100)
        cursor = replayed_db.get_cursor()
        cursor.execute(statement, params)
        times = [row[1] for row in cursor.fetchall()]

        assert times
        assert all(str(moment) < "2026-05-01 12:00:00" for moment in times)

    def test_the_drill_down_page_is_bounded(self, replayed_db: Any) -> None:
        statement, params = drilldown_query(_spec(), "?", 2)
        cursor = replayed_db.get_cursor()
        cursor.execute(statement, params)

        assert len(cursor.fetchall()) == 2
        assert params[-1] == 2

    def test_a_late_import_of_an_earlier_hand_changes_the_reconstruction(self, replayed_db: Any) -> None:
        """The future cannot leak, but the past may arrive late -- and does."""
        before = _provider().stats_for(replayed_db, _spec(), names=("profit",))
        _insert_hand(
            replayed_db.get_cursor(), 99, NL100_EUR, "2026-05-01 08:00:00", 6, None, "2026-05-02 09:00:00"
        )
        _insert_hand_player(replayed_db.get_cursor(), 99, HERO, 1, 10000, 100, 400, 300)
        replayed_db.commit()
        after = _provider().stats_for(replayed_db, _spec(), names=("profit",))

        assert after.values["profit"].value == before.values["profit"].value + 300
        assert after.population.label == RECONSTRUCTED_LABEL

    def test_a_later_import_does_not_change_an_earlier_result(self, replayed_db: Any) -> None:
        provider = _provider()
        before = provider.stats_for(replayed_db, _spec(), names=("hands", "profit"))
        _insert_hand(
            replayed_db.get_cursor(), 98, NL100_EUR, "2026-05-01 16:00:00", 6, None, "2026-05-01 16:05:00"
        )
        _insert_hand_player(replayed_db.get_cursor(), 98, HERO, 1, 10000, 900, 0, -900)
        replayed_db.commit()
        after = provider.stats_for(replayed_db, _spec(), names=("hands", "profit"))

        assert after.values["hands"].value == before.values["hands"].value
        assert after.values["profit"].value == before.values["profit"].value

    def test_the_target_hands_outcome_is_not_part_of_the_population(self, replayed_db: Any) -> None:
        before = _provider().stats_for(replayed_db, _spec(), names=("profit",))
        replayed_db.get_cursor().execute(
            "UPDATE HandsPlayers SET totalProfit = 99999, winnings = 99999"
            " WHERE handId = ? AND playerId = ?",
            (TARGET_HAND, HERO),
        )
        replayed_db.commit()
        after = _provider().stats_for(replayed_db, _spec(), names=("profit",))

        assert after.values["profit"].value == before.values["profit"].value


class TestTheProfile:
    """The population is the one the HUD profile promises."""

    def test_another_room_with_the_same_alias_is_another_player(self, replayed_db: Any) -> None:
        """``Hero`` on PokerStars is not ``Hero`` on Winamax."""
        assert _ids(replayed_db, _spec()) == {1, 4, 6, 9, 10, 12}
        elsewhere = _spec(site=POKERSTARS, player="Hero", player_id=HERO_ELSEWHERE, currency="USD")

        assert _ids(replayed_db, elsewhere) == {11}

    def test_another_currency_is_not_summed_into_the_same_total(self, replayed_db: Any) -> None:
        assert 7 not in _ids(replayed_db, _spec())

    def test_the_comparable_band_is_the_profiles(self, replayed_db: Any) -> None:
        """The default multiplier compares stakes; a strict one does not."""
        assert 6 in _ids(replayed_db, _spec())

        strict = _spec(bb_mult=1)

        assert 6 not in _ids(replayed_db, strict)
        assert comparable_blind_band(strict) == (100.0, 100.0)

    def test_a_blind_level_window_narrows_the_band(self, replayed_db: Any) -> None:
        level = _spec(blind_level=(200, 200))

        assert _ids(replayed_db, level) == {6}

    def test_cash_and_tournament_populations_do_not_mix(self, replayed_db: Any) -> None:
        cash = _ids(replayed_db, _spec())
        tournament = _ids(replayed_db, _spec(scope="tour"))

        assert 8 not in cash
        assert tournament == {8}

    def test_the_table_size_band_follows_the_profile(self, replayed_db: Any) -> None:
        six_handed = _spec(seats_low=5, seats_high=6)

        assert 10 not in _ids(replayed_db, six_handed)

    def test_the_seat_bounds_are_the_huds_own_rule(self) -> None:
        assert seat_bounds("A", 1, 10, 6) == (0, 10)
        assert seat_bounds("E", 1, 10, 6) == (6, 6)
        assert seat_bounds("C", 3, 5, 6) == (3, 5)


class TestTheWindows:
    """Relative ranges are anchored on the cutoff, never on the newest hand."""

    def test_all_history_stops_at_the_cutoff(self) -> None:
        window = window_interval(WINDOW_ALL, CUTOFF)

        assert window.start is None
        assert window.end == CUTOFF

    def test_the_session_window_is_the_24_hours_before_the_cutoff(self, replayed_db: Any) -> None:
        session = _spec(window=WINDOW_SESSION)
        window = window_interval(WINDOW_SESSION, CUTOFF)

        assert window.start == CUTOFF - SESSION_LENGTH
        assert 9 not in _ids(replayed_db, session)
        assert 1 in _ids(replayed_db, session)

    def test_the_session_window_holds_none_of_the_sessions_later_hands(self, replayed_db: Any) -> None:
        """The live range is a running 24 hours; here it stops at the frame."""
        assert 3 not in _ids(replayed_db, _spec(window=WINDOW_SESSION))

    def test_the_poker_day_window_follows_the_day_start_convention(self, replayed_db: Any) -> None:
        """A 06:00 day start keeps a late-night session in one day."""
        midnight_start = poker_day_start(CUTOFF, 0.0)
        late_start = poker_day_start(CUTOFF, 6.0)
        assert late_start - midnight_start == timedelta(hours=6)
        # A hand played at 01:00, an hour after the plain midnight: still in the
        # day that opened at 06:00 the previous morning, so a session that runs
        # past midnight counts once -- which is what the convention is for.
        small_hours = (midnight_start + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        _insert_hand(replayed_db.get_cursor(), 96, NL100_EUR, small_hours, 6, None, small_hours)
        _insert_hand_player(replayed_db.get_cursor(), 96, HERO, 1, 10000, 0, 0, 0)
        replayed_db.commit()

        assert 96 not in _ids(replayed_db, _spec(window=WINDOW_TODAY, day_start=6.0))
        assert 96 in _ids(replayed_db, _spec(window=WINDOW_TODAY, day_start=0.0))

    def test_the_session_window_bounds_the_contextual_stats_too(self, replayed_db: Any) -> None:
        """A range only the manual aggregate honoured would be two populations.

        Hand 9 is 25 hours before the cutoff, so it is outside the session: its
        call facing a 3-bet is not an opportunity of this population, and the rate
        is 2/2 rather than 2/3.
        """
        stats = _provider().stats_for(
            replayed_db, _spec(window=WINDOW_SESSION), names=("fold_to_3bet_preflop",)
        )
        reading = stats.values["fold_to_3bet_preflop"]

        assert reading.sample == 2
        assert reading.value == 10000

    def test_the_interval_is_spelled_out_in_the_metadata(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(window=WINDOW_SESSION), names=("hands",))
        profile = stats.population.as_dict()["profile"]

        assert profile["start"] == "2026-04-30 12:00:00"
        assert profile["end"] == "2026-05-01 12:00:00"
        assert profile["window"] == WINDOW_SESSION


# ---------------------------------------------------------------------------
# The values themselves.
# ---------------------------------------------------------------------------


class TestValues:
    """Every number is checked against a bounded query that says the same thing."""

    def test_the_hand_count_matches_a_direct_bounded_query(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("hands",))
        cursor = replayed_db.get_cursor()
        cursor.execute(STATEMENTS["reference_hands"], (HERO, "2026-05-01 12:00:00", TARGET_HAND))

        assert stats.values["hands"].value == cursor.fetchone()[0]
        assert stats.population.coverage.hands == stats.values["hands"].value

    def test_a_rate_matches_its_own_numerator_and_denominator(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("vpip",))
        cursor = replayed_db.get_cursor()
        cursor.execute(STATEMENTS["reference_vpip_chance"], (HERO, "2026-05-01 12:00:00", TARGET_HAND))
        chances = cursor.fetchone()[0]

        assert stats.values["vpip"].sample == chances
        # Six hands, one of which did not put money in voluntarily.
        assert stats.values["vpip"].value == round((chances - 1) * 10000 / chances)

    def test_the_money_matches_a_direct_bounded_query(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("profit",))
        cursor = replayed_db.get_cursor()
        cursor.execute(STATEMENTS["reference_profit"], (HERO, "2026-05-01 12:00:00", TARGET_HAND))

        assert stats.values["profit"].value == cursor.fetchone()[0]
        assert stats.values["profit"].unit == "cents"

    def test_an_empty_population_is_missing_not_zero(self, replayed_db: Any) -> None:
        early = _spec(cutoff=datetime(2026, 4, 30, 0, 0, 0))

        stats = _provider().stats_for(replayed_db, early, names=("vpip", "profit"))

        assert stats.values["vpip"].availability == MISSING
        assert stats.values["vpip"].value is None
        assert stats.values["profit"].availability == MISSING

    def test_a_rate_without_an_opportunity_is_missing_not_zero(self, replayed_db: Any) -> None:
        """No chance recorded is not "never did it"."""
        stats = _provider().stats_for(replayed_db, _spec(), names=("cbet_flop",))

        assert stats.values["cbet_flop"].availability == MISSING
        assert stats.values["cbet_flop"].value is None

    def test_an_unknown_stat_is_unsupported_never_zero(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("hands",))

        missing = stats.value("a_stat_nobody_defined")

        assert missing.availability == UNSUPPORTED
        assert missing.value is None


class TestTheContextualFamily:
    """Definitions read the decision rows, and say so when they cannot."""

    def test_a_definition_answers_from_the_decision_rows(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("fold_to_3bet_preflop",))
        reading = stats.values["fold_to_3bet_preflop"]

        assert reading.availability == AVAILABLE
        assert reading.family == FACTS_CONTEXT
        # Two folds out of three opportunities facing a 3-bet, before the cutoff.
        assert reading.sample == 3
        # The engine's own convention: basis points are floored, not rounded.
        assert reading.value == 2 * 10000 // 3

    def test_a_contextual_stat_without_decision_rows_is_missing(self, fresh_db: Any) -> None:
        """The population exists, the derived rows do not: that is missing."""
        _seed(fresh_db)
        fresh_db.get_cursor().execute("DELETE FROM HandsSituations")
        fresh_db.commit()

        stats = _provider().stats_for(fresh_db, _spec(), names=("fold_to_3bet_preflop",))

        assert stats.values["fold_to_3bet_preflop"].availability == MISSING
        assert stats.values["fold_to_3bet_preflop"].value is None

    def test_a_stale_subsystem_makes_a_contextual_stat_stale(self, replayed_db: Any) -> None:
        replayed_db.get_cursor().execute(STATEMENTS["mark_stale"], ("situations_version",))
        replayed_db.commit()

        stats = _provider().stats_for(replayed_db, _spec(), names=("fold_to_3bet_preflop", "hands"))

        assert stats.values["fold_to_3bet_preflop"].availability == STALE
        assert stats.values["fold_to_3bet_preflop"].value is None
        assert "situations" in stats.values["fold_to_3bet_preflop"].reason
        # The manual family reads the hand rows, which the rebuild does not touch.
        assert stats.values["hands"].availability == AVAILABLE

    def test_a_manual_stat_answers_without_any_decision_rows(self, fresh_db: Any) -> None:
        _seed(fresh_db)
        fresh_db.get_cursor().execute("DELETE FROM HandsActions")
        fresh_db.get_cursor().execute("DELETE FROM HandsSituations")
        fresh_db.commit()

        stats = _provider().stats_for(fresh_db, _spec(), names=("hands", "vpip", "fold_to_3bet_preflop"))

        assert stats.values["hands"].availability == AVAILABLE
        assert stats.values["vpip"].availability == AVAILABLE
        assert stats.values["fold_to_3bet_preflop"].availability == MISSING

    def test_a_manual_stat_under_a_contextual_filter_is_unsupported(self, replayed_db: Any) -> None:
        """The aggregate cannot express a position, so it must not answer anyway.

        ``HandsPlayers`` holds one row per hand and player: no position, no
        street of a decision, no facing bet. Returning the unfiltered aggregate
        here would print a whole population under a restricted label.
        """
        narrowed = _spec().with_context(position="BTN")

        stats = _provider().stats_for(replayed_db, narrowed, names=("hands",))
        reading = stats.values["hands"]

        assert reading.availability == UNSUPPORTED
        assert reading.value is None
        assert "contextual filters" in reading.reason

    def test_a_grouped_definition_is_unsupported(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("preflop_raise_frequency_by_position",))
        reading = stats.values["preflop_raise_frequency_by_position"]

        assert reading.availability == UNSUPPORTED
        assert "groups by" in reading.reason

    def test_the_manual_and_declared_forms_of_one_stat_agree(self, replayed_db: Any) -> None:
        """``fold_to_cbet_flop`` exists in both families; the two must match.

        The manual family aggregates the ``HandsPlayers`` flags HudCache rolls
        up; the declared one runs the query engine over the situation rows. Two
        formulas that disagreed would mean the HUD shows one number for a player
        whose actions were saved and another for a player whose were not, so the
        test seeds both and compares.
        """
        cursor = replayed_db.get_cursor()
        for action_no, (hand_id, response) in enumerate(
            ((1, "fold"), (4, "call"), (6, "call"), (9, "call"), (10, "call"), (12, "call")),
            start=10,
        ):
            cursor.execute(STATEMENTS["action"], (hand_id, HERO, action_no, action_no))
            cursor.execute(STATEMENTS["facing_cbet"], (hand_id, HERO, action_no, response))
        cursor.execute(STATEMENTS["faced_cbet_fold"], (1, HERO))
        replayed_db.commit()
        registry = DefinitionRegistry()
        registry.add(
            parse_definition(
                {"name": "fold_to_cbet_flop", "metric": "fold_frequency", "fragments": ["flop", "facing_cbet"]},
            ),
        )
        stats = ReplayStatsProvider(registry=registry).stats_for(
            replayed_db, _spec(), names=("fold_to_cbet_flop",),
        )
        reference = run_query(
            replayed_db,
            Query(
                metric="fold_frequency",
                filters={"identity": [(WINAMAX, "Hero")], "street": "flop", "situation": "facing_cbet"},
                cutoff=Cutoff(CUTOFF),
            ),
        )

        reading = stats.values["fold_to_cbet_flop"]
        assert reading.family == "HandsPlayers"
        assert reading.sample == 6
        assert reference.rows[0].opportunities == 6
        assert reading.value == reference.rows[0].frequency_bp == 1 * 10000 // 6

    def test_the_inventory_lists_both_families_once(self) -> None:
        names = [entry.name for entry in inventory()]

        assert names.count("fold_to_cbet_flop") == 1
        assert set(MANUAL_STATS) <= set(names)
        assert "fold_to_3bet_preflop" in names


# ---------------------------------------------------------------------------
# Provenance, metadata and the drill-down statement.
# ---------------------------------------------------------------------------


class TestProvenance:
    """What a reader is told about the numbers, in the terms they were asked."""

    def test_a_result_says_it_is_a_reconstruction(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("hands",))
        payload = stats.as_dict()

        assert payload["population"]["label"] == RECONSTRUCTED_LABEL
        assert payload["population"]["provenance"] == "reconstructed"
        assert "not what a HUD showed at that instant" in RECONSTRUCTED_LABEL

    def test_the_metadata_records_the_profile_and_the_coverage(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("hands",))
        profile = stats.population.as_dict()["profile"]
        coverage = stats.population.as_dict()["coverage"]

        assert profile["currency"] == "EUR"
        assert profile["limit_type"] == "nl"
        assert profile["seats"] == [1, 10]
        assert coverage["hands"] == 6
        assert coverage["decisions"] == 3
        assert coverage["earliest"] == "2026-04-30 11:00:00"
        assert coverage["latest"] == "2026-05-01 11:00:00"

    def test_the_spec_is_read_from_the_replayed_hand(self) -> None:
        """The Replayer's hand carries the cutoff and the comparable game."""
        from types import SimpleNamespace

        hand = SimpleNamespace(
            sitename=WINAMAX,
            handid="2",
            handid_selected=TARGET_HAND,
            startTime=CUTOFF,
            importTime=datetime(2026, 5, 1, 12, 5, 0),
            maxseats=6,
            gametype={
                "sitename": WINAMAX,
                "category": "holdem",
                "limitType": "nl",
                "currency": "EUR",
                "bb": "1.00",
                "type": "ring",
                "maxSeats": 6,
            },
        )

        spec = spec_for_hand(hand, player="Hero", player_id=HERO)

        assert spec.hand.cutoff == CUTOFF
        assert spec.identity() == (WINAMAX, "Hero")
        assert (spec.game.category, spec.game.limit_type, spec.game.currency) == ("holdem", "nl", "EUR")
        assert spec.game.scope == "ring"

    def test_the_replayed_hands_big_blind_is_read_in_cents(self, replayed_db: Any) -> None:
        """``gametype['bb']`` is money; the column the band filters on is cents.

        A hand reports "1.00" for a dollar, exactly as ``get_gameinfo_from_hid``
        writes it back and as ``Hand.gametypeRow`` multiplies it; the band is
        compared against ``Gametypes.bigBlind``, which is that value in cents. Read
        as cents straight from the money amount, one dollar would filter on one
        cent -- and a fractional blind like "0.50" would not even parse.
        """
        from types import SimpleNamespace

        def hand_with(big_blind: str) -> Any:
            return SimpleNamespace(
                sitename=WINAMAX,
                handid="2",
                handid_selected=TARGET_HAND,
                startTime=CUTOFF,
                importTime=None,
                maxseats=6,
                gametype={
                    "category": "holdem",
                    "limitType": "nl",
                    "currency": "EUR",
                    "bb": big_blind,
                    "type": "ring",
                    "maxSeats": 6,
                },
            )

        dollar = spec_for_hand(hand_with("1.00"), player="Hero", player_id=HERO, hud_params={"agg_bb_mult": 1})
        fractional = spec_for_hand(hand_with("0.50"), player="Hero", player_id=HERO)

        assert dollar.game.big_blind == 100
        assert fractional.game.big_blind == 50
        # One dollar is the stake of the NL100 hands, so a strict band still
        # reaches them; before the conversion it looked for one cent and matched
        # nothing at all.
        assert 1 in _ids(replayed_db, dollar)
        assert 6 not in _ids(replayed_db, dollar)

    def test_a_hand_without_a_start_time_is_refused(self) -> None:
        """Never anchored on "now": a hand with no time has no population."""
        from types import SimpleNamespace

        hand = SimpleNamespace(sitename=WINAMAX, handid="2", gametype={}, startTime=0)

        with pytest.raises(ValueError, match="start time"):
            spec_for_hand(hand, player="Hero")

    def test_the_late_imports_of_the_population_are_counted(self, replayed_db: Any) -> None:
        """Hand 4 was played first and imported after the replayed hand."""
        spec = _spec(imported_at=datetime(2026, 5, 1, 12, 5, 0))

        stats = _provider().stats_for(replayed_db, spec, names=("hands",))

        assert stats.population.coverage.late_hand_players == 1

    def test_a_context_narrows_the_spec_without_moving_the_cutoff(self) -> None:
        """Contextual filters are part of the population, not of the profile."""
        spec = _spec()

        narrowed = spec.with_context(street="flop")

        assert narrowed.context == (("street", "flop"),)
        assert narrowed.context_filters() == {"street": "flop"}
        assert narrowed.hand.cutoff == spec.hand.cutoff
        assert narrowed.profile_key() != spec.profile_key()
        assert not spec.context

    def test_the_cache_key_separates_the_cutoff_and_the_player(self) -> None:
        """Two instants, and two people, are two results."""
        cache = PointInTimeCache()
        base = cache.key(_spec(), "db", "1:2")

        assert cache.key(_spec(), "db", "1:2") == base
        assert cache.key(_spec(cutoff=datetime(2026, 5, 1, 13, 0, 0)), "db", "1:2") != base
        assert cache.key(_spec(player="Villain", player_id=VILLAIN), "db", "1:2") != base
        assert cache.key(_spec(), "db", "3:4") != base
        assert cache.key(_spec(), "db", "1:2", ("hands",)) != cache.key(_spec(), "db", "1:2", ("vpip",))

    def test_the_drill_down_statement_is_bounded_and_ordered_by_time(self, replayed_db: Any) -> None:
        stats = _provider().stats_for(replayed_db, _spec(), names=("hands",))

        assert "h.startTime < ?" in stats.drilldown
        assert stats.drilldown.index("ORDER BY h.startTime") < len(stats.drilldown)


# ---------------------------------------------------------------------------
# Caching and round trips.
# ---------------------------------------------------------------------------


class _CountingCursor:
    """A cursor proxy that counts the statements it executes."""

    def __init__(self, inner: Any, counter: list[str]) -> None:
        self._inner = inner
        self._counter = counter

    def execute(self, sql: str, params: Any = ()) -> Any:
        self._counter.append(sql)
        return self._inner.execute(sql, params)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _CountingDatabase:
    """A database proxy that counts the statements a read issues."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.statements: list[str] = []

    def get_cursor(self) -> _CountingCursor:
        return _CountingCursor(self._inner.get_cursor(), self.statements)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class TestRoundTrips:
    """A table is read in a bounded number of statements, and read once."""

    def test_a_table_costs_two_statements_plus_one_per_definition(self, replayed_db: Any) -> None:
        provider = _provider()
        specs = [_spec(), _spec(player="Villain", player_id=VILLAIN)]
        definitions = provider._requested_entries(None)  # noqa: SLF001 - the count is the point
        askable = sum(
            1
            for entry in definitions
            if entry.family == FACTS_CONTEXT and entry.definition is not None and not entry.definition.group_by
        )
        counted = _CountingDatabase(replayed_db)

        provider.stats_for_seats(counted, specs)

        # The revision, the manual aggregate, the span, the decisions and the
        # lifecycle, then one statement per definition a single cell can answer --
        # and nothing per seat.
        assert len(counted.statements) == 5 + askable

    def test_seats_of_one_table_are_read_once(self, replayed_db: Any) -> None:
        provider = _provider()
        counted = _CountingDatabase(replayed_db)

        results = provider.stats_for_seats(counted, [_spec(), _spec(player="Villain", player_id=VILLAIN)])

        assert results["Hero"].values["hands"].value == 6
        assert results["Villain"].values["hands"].value == 1
        assert len([sql for sql in counted.statements if "numerator_hands" in sql]) == 1

    def test_two_stat_sets_do_not_share_a_cache_entry(self, replayed_db: Any) -> None:
        """The names asked for are part of what a result is.

        A read of ``hands`` holds no ``vpip``; serving it for a read that asked
        for ``vpip`` would report "unsupported" for a stat that was never read.
        """
        provider = _provider()

        hands_only = provider.stats_for(replayed_db, _spec(), names=("hands",))
        vpip = provider.stats_for(replayed_db, _spec(), names=("vpip",))

        assert hands_only.values["hands"].availability == AVAILABLE
        assert "vpip" not in hands_only.values
        assert vpip.values["vpip"].availability == AVAILABLE
        assert vpip.values["vpip"].value is not None

    def test_a_second_read_is_served_from_the_cache(self, replayed_db: Any) -> None:
        provider = _provider()
        provider.stats_for(replayed_db, _spec(), names=("hands",))
        counted = _CountingDatabase(replayed_db)

        provider.stats_for(counted, _spec(), names=("hands",))

        # The revision check, and nothing else: the value itself is in memory.
        assert len(counted.statements) == 1
        assert provider.cache.generation == 0
        assert len(provider.cache) == 1

    def test_an_import_moves_the_revision_and_misses_the_cache(self, replayed_db: Any) -> None:
        provider = _provider()
        before = provider.stats_for(replayed_db, _spec(), names=("hands",))
        _insert_hand(
            replayed_db.get_cursor(), 97, NL100_EUR, "2026-05-01 07:00:00", 6, None, "2026-05-01 07:05:00"
        )
        _insert_hand_player(replayed_db.get_cursor(), 97, HERO, 1, 10000, 0, 0, 0)
        replayed_db.commit()
        after = provider.stats_for(replayed_db, _spec(), names=("hands",))

        assert after.values["hands"].value == before.values["hands"].value + 1

    def test_invalidation_clears_the_cache_and_bumps_the_generation(self, replayed_db: Any) -> None:
        provider = _provider()
        provider.stats_for(replayed_db, _spec(), names=("hands",))
        generation = provider.cache.generation

        dropped = provider.invalidate("profile changed")

        assert dropped == 1
        assert len(provider.cache) == 0
        assert provider.cache.generation == generation + 1



class TestQueryShape:
    """The statement the manual family runs, as a statement."""

    def test_the_manual_statement_binds_its_bounds(self) -> None:
        statement, params = manual_population_query([_spec()], ["hands"], "?")

        assert statement.count("?") == len(params)
        assert "H.startTime < ?" not in statement
        assert "h.startTime < ?" in statement
        assert "2026-05-01 12:00:00" not in statement
        assert "2026-05-01 12:00:00" in params

    def test_an_unknown_manual_stat_is_refused(self) -> None:
        with pytest.raises(ValueError, match="Unknown manual stat"):
            manual_population_query([_spec()], ["a_stat_nobody_defined"], "?")

    def test_an_unknown_window_is_refused(self) -> None:
        with pytest.raises(ValueError, match="Unknown population window"):
            window_interval("Q", CUTOFF)

    def test_an_unknown_scope_is_refused(self) -> None:
        with pytest.raises(ValueError, match="Unknown population scope"):
            _spec(scope="sitandgo")


def test_the_session_window_is_a_day_long() -> None:
    """A guard on the constant the session range reads."""
    assert SESSION_LENGTH == timedelta(hours=24)
    assert window_interval(WINDOW_SESSION, CUTOFF).label
