"""The dated series derivatives of the longitudinal windows (#1062, second tranche).

The corpus is the shared hand-checked one from
``tests/test_research_longitudinal.py`` plus local edge-case days: a game
change at the same stake, two hands sharing one timestamp, a session with no
usable big blind and a mixed session. Every name is synthetic.
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_longitudinal import Window, read_series
from fpdb_3_legacy.research_longitudinal_series import (
    DIRECTION_DOWN,
    DIRECTION_FLAT,
    DIRECTION_INCOMPARABLE,
    DIRECTION_UP,
    SeriesWatermark,
    read_series_since,
    session_quotes,
    stake_transitions,
)
from tests.helpers import analytics_golden as golden
from tests.test_research_longitudinal import (
    BB100_GAMETYPE,
    DAY1,
    HERO,
    HERO_ID,
    seed_longitudinal_corpus,
)

OMAHAA_GAMETYPE = 4
NOBB_GAMETYPE = 5

#: (hand_id, gametype, start, profit, all_in_ev, ev_calculated, rake, player)
SERIES_EXTRA_HANDS: tuple[tuple[int, int, str, int, int, int, int, int], ...] = (
    # A game change at the same stake (holdem -> omaha), then back.
    (109, OMAHAA_GAMETYPE, "2026-03-12 10:00:00", 100, 100, 0, 5, HERO_ID),
    (110, OMAHAA_GAMETYPE, "2026-03-12 10:05:00", -50, -50, 0, 5, HERO_ID),
    # Two hands sharing one timestamp, for the watermark tie-break.
    (111, BB100_GAMETYPE, "2026-03-13 10:00:00", 100, 100, 0, 5, HERO_ID),
    (112, BB100_GAMETYPE, "2026-03-13 10:00:00", 200, 200, 0, 5, HERO_ID),
    # A session with no usable big blind, then a normal hand after a gap.
    (113, NOBB_GAMETYPE, "2026-03-14 10:00:00", 500, 500, 0, 5, HERO_ID),
    (114, NOBB_GAMETYPE, "2026-03-14 10:05:00", -200, -200, 0, 5, HERO_ID),
    (115, BB100_GAMETYPE, "2026-03-14 11:00:00", 100, 100, 0, 5, HERO_ID),
    # A mixed session: one hand without a usable big blind, one with.
    (116, NOBB_GAMETYPE, "2026-03-15 10:00:00", 300, 300, 0, 5, HERO_ID),
    (117, BB100_GAMETYPE, "2026-03-15 10:05:00", 100, 100, 0, 5, HERO_ID),
)


#: (id, category, currency, big blind) game types the extra hands reference:
#: an omaha game at the same stake, and a no-usable-big-blind sentinel.
SERIES_EXTRA_GAMETYPES: tuple[tuple[int, str, str, int], ...] = (
    (OMAHAA_GAMETYPE, "omaha", "USD", 100),
    (NOBB_GAMETYPE, "holdem", "USD", 0),
)


@pytest.fixture(scope="module")
def series_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """A throwaway SQLite holding the shared corpus plus the edge-case days."""
    tmp = tmp_path_factory.mktemp("research-longitudinal-series")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(
        database.get_cursor(),
        "?",
        extra_hands=SERIES_EXTRA_HANDS,
        extra_gametypes=SERIES_EXTRA_GAMETYPES,
    )
    database.commit()
    return database


# ---------------------------------------------------------------------------
# Dated stake-transition events.
# ---------------------------------------------------------------------------


def test_the_transitions_are_the_dated_stake_changes(series_db: Database) -> None:
    rows = read_series(series_db, HERO, Window())
    transitions = stake_transitions(rows)

    # Hand-checked against the corpus: bb 100 -> 200 -> 100, a currency
    # change, a game change at the same stake and back, and the hands with no
    # usable big blind, which cannot be ordered against a real stake.
    assert [(t.hand_id, t.direction) for t in transitions] == [
        (9, DIRECTION_UP),
        (13, DIRECTION_DOWN),
        (15, DIRECTION_INCOMPARABLE),
        (109, DIRECTION_INCOMPARABLE),
        (111, DIRECTION_FLAT),
        (113, DIRECTION_INCOMPARABLE),
        (115, DIRECTION_INCOMPARABLE),
        (116, DIRECTION_INCOMPARABLE),
        (117, DIRECTION_INCOMPARABLE),
    ]

    up = transitions[0]
    assert up.at == datetime(2026, 3, 2, 10, 0)
    assert (up.from_currency, up.to_currency) == ("USD", "USD")
    assert (up.from_big_blind_minor, up.to_big_blind_minor) == (100.0, 200.0)
    assert (up.from_game, up.to_game) == ("holdem", "holdem")

    # The currency change is incomparable, not flat: 100 USD cents and 100
    # EUR cents are not the same stake.
    currency_change = transitions[2]
    assert (currency_change.from_currency, currency_change.to_currency) == ("USD", "EUR")
    assert currency_change.direction == DIRECTION_INCOMPARABLE

    # The game change at the same stake and currency is flat, and says which
    # games it went between.
    game_change = transitions[4]
    assert game_change.hand_id == 111
    assert (game_change.from_game, game_change.to_game) == ("omaha", "holdem")
    assert (game_change.from_big_blind_minor, game_change.to_big_blind_minor) == (100.0, 100.0)

    # Two hands sharing a timestamp and a stake fire no transition between
    # them, and the whole list round-trips through JSON.
    assert all(t.hand_id != 112 for t in transitions)
    json.dumps([t.as_dict() for t in transitions])


def test_a_window_does_not_invent_a_transition_at_its_first_hand(series_db: Database) -> None:
    # Hands 9-14 only: the window opens mid-stake at bb 200, which is not a
    # transition, and the only change inside is the drop back to bb 100.
    rows = read_series(series_db, HERO, Window(start=datetime(2026, 3, 2), end=datetime(2026, 3, 4)))
    transitions = stake_transitions(rows)

    assert [(t.hand_id, t.direction) for t in transitions] == [(13, DIRECTION_DOWN)]
    assert not stake_transitions([])


# ---------------------------------------------------------------------------
# The per-session bankroll quotes.
# ---------------------------------------------------------------------------


def test_the_day_one_quotes_are_the_hand_checked_candles(series_db: Database) -> None:
    quotes = session_quotes(read_series(series_db, HERO, DAY1))

    # Day 1 is two sessions (a 40-minute gap splits 10:20 from 11:00).
    # Session 1: +2 -1 +3 -1.5 +2.5 bb, curve 2, 1, 4, 2.5, 5.
    # Session 2: -2 +1 -0.5 bb, curve -2, -1, -1.5 from the carried 5.
    assert len(quotes) == 2

    first = quotes[0]
    second = quotes[1]
    assert (first.number, first.hands) == (1, 5)
    assert (first.start, first.end) == (datetime(2026, 3, 1, 10, 0), datetime(2026, 3, 1, 10, 20))
    assert (first.open_bb, first.high_bb, first.low_bb, first.close_bb) == (0.0, 5.0, 0.0, 5.0)
    assert first.profit_bb == pytest.approx(5.0)

    assert (second.number, second.hands) == (2, 3)
    assert (second.start, second.end) == (datetime(2026, 3, 1, 11, 0), datetime(2026, 3, 1, 11, 10))
    # The candles chain: the second open is the first close.
    assert second.open_bb == first.close_bb
    assert (second.high_bb, second.low_bb, second.close_bb) == (5.0, 3.0, 3.5)
    assert second.profit_bb == pytest.approx(-1.5)
    # The window's total is the last close: 3.5 bb over 8 hands at bb 100
    # is the report's own 43.75 bb/100.
    assert second.close_bb == pytest.approx(3.5)
    json.dumps([q.as_dict() for q in quotes])


def test_the_quotes_skip_unusable_big_blinds_without_breaking_the_chain(series_db: Database) -> None:
    window = Window(start=datetime(2026, 3, 14), end=datetime(2026, 3, 16))
    quotes = session_quotes(read_series(series_db, HERO, window))

    # Three sessions: the no-big-blind pair, the lone hand after the gap,
    # and the mixed pair.
    assert len(quotes) == 3
    unusable = quotes[0]
    lone = quotes[1]
    mixed = quotes[2]

    # A session with no usable big blind carries null bb figures and does
    # not advance the curve.
    assert unusable.hands == 2
    assert (unusable.open_bb, unusable.high_bb, unusable.low_bb, unusable.close_bb, unusable.profit_bb) == (
        None,
        None,
        None,
        None,
        None,
    )

    # The lone hand opens where the curve actually stands: 0, not advanced
    # by the null session.
    assert lone.hands == 1
    assert (lone.open_bb, lone.high_bb, lone.low_bb, lone.close_bb) == (0.0, 1.0, 0.0, 1.0)
    assert lone.profit_bb == pytest.approx(1.0)

    # The mixed session keeps its open/close (over the usable hand) but its
    # extremes are null: they would be partial.
    assert mixed.hands == 2
    assert mixed.open_bb == lone.close_bb
    assert mixed.high_bb is None and mixed.low_bb is None
    assert mixed.close_bb == pytest.approx(2.0)
    assert mixed.profit_bb == pytest.approx(1.0)

    assert not session_quotes([])


# ---------------------------------------------------------------------------
# The incremental watermark.
# ---------------------------------------------------------------------------


def test_an_empty_watermark_reads_the_whole_history(series_db: Database) -> None:
    rows, watermark = read_series_since(series_db, HERO, SeriesWatermark())

    # The 15 shared hands plus the 9 edge-case hands, and the watermark
    # advances to the last row read.
    assert len(rows) == 24
    assert watermark == SeriesWatermark(last_start_time=datetime(2026, 3, 15, 10, 5), last_hand_id=117)


def test_the_watermark_reads_only_the_new_rows(series_db: Database) -> None:
    # The position of day 1's last hand: everything after it, nothing before.
    rows, watermark = read_series_since(
        series_db, HERO, SeriesWatermark(last_start_time=datetime(2026, 3, 1, 11, 10), last_hand_id=8)
    )

    assert [row.hand_id for row in rows] == [9, 10, 11, 12, 13, 14, 15, 109, 110, 111, 112, 113, 114, 115, 116, 117]
    assert watermark == SeriesWatermark(last_start_time=datetime(2026, 3, 15, 10, 5), last_hand_id=117)


def test_the_watermark_orders_hands_sharing_a_timestamp_by_hand_id(series_db: Database) -> None:
    # Hands 111 and 112 share 2026-03-13 10:00:00. A watermark sitting
    # between them must re-read 112 but not 111.
    rows, _ = read_series_since(
        series_db, HERO, SeriesWatermark(last_start_time=datetime(2026, 3, 13, 10, 0), last_hand_id=111)
    )

    assert [row.hand_id for row in rows] == [112, 113, 114, 115, 116, 117]


def test_a_watermark_past_the_last_hand_returns_nothing_and_stays(series_db: Database) -> None:
    mark = SeriesWatermark(last_start_time=datetime(2026, 3, 15, 10, 5), last_hand_id=117)
    rows, watermark = read_series_since(series_db, HERO, mark)

    assert rows == []
    assert watermark == mark


def test_the_watermark_round_trips_through_json(series_db: Database) -> None:
    _, watermark = read_series_since(series_db, HERO, SeriesWatermark())

    assert SeriesWatermark.from_dict(json.loads(json.dumps(watermark.as_dict()))) == watermark
    assert SeriesWatermark.from_dict({}) == SeriesWatermark()
