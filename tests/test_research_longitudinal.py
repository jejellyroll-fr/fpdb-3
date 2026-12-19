"""Descriptive longitudinal windows (#1062, first tranche).

The corpus is seeded straight into a throwaway SQLite database -- synthetic
players, synthetic room, hand-checked numbers -- and shared with the live
PostgreSQL parity test, which calls :func:`seed_longitudinal_corpus` with the
same rows. Every figure asserted below was computed by hand from the corpus
table, so a wrong denominator or unit fails on its own.

The corpus, all NLHE ring hands of one synthetic player ``Hero`` unless noted:

* day 1 (2026-03-01), session A 10:00-10:20 (five hands, bb 100 cents):
  profits +200, -100, +300, -150, +250 -> +500 cents = +5 bb;
* day 1, session B 11:00-11:10 (three hands, 40-minute gap after A): -200,
  +100, -50 -> -150 cents = -1.5 bb;
* day 2 (2026-03-02), session C (four hands, **bb 200** -- a stake
  transition): +400, -300, +200, -100 -> +200 cents = +1 bb;
* day 3 (2026-03-03), session D (two hands, bb 100 again): +50, -50 -> 0;
* day 5 (2026-03-05), one **EUR** hand (bb 100): +100 -- outside every
  calendar window asserted below except the multi-currency one;
* two hands of a second player ``Villain`` on day 1, for the per-player rule.

Only hands 1 and 3 carry ``allInEVCalculated`` (EV 250 and 350 cents); every
other hand's stored allInEV equals its profit, which is exactly the trap the
EV coverage rule exists for. Rake is 5 cents per bb-100 hand, 10 per bb-200
hand. No rewards/rakeback column exists anywhere.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export import verify_manifest
from fpdb_3_legacy.research_longitudinal import (
    STATUS_BOOTSTRAP,
    STATUS_NOT_RECORDED,
    STATUS_PRICED,
    STATUS_UNSUPPORTED,
    Window,
    compare_windows,
    export_window,
    window_hand_ids,
    window_report,
)
from tests.helpers import analytics_golden as golden

SITE_ID = 1000
SITE_NAME = "SynthRoom"
HERO_ID = 1
VILLAIN_ID = 2
BB100_GAMETYPE = 1
BB200_GAMETYPE = 2
EUR_GAMETYPE = 3
FILE_ID = 1
FOLD_ACTION_ID = 104

HERO = {"player": ["Hero"]}

#: (hand_id, gametype, start, profit, all_in_ev, ev_calculated, rake, player)
HANDS: tuple[tuple[int, int, str, int, int, int, int, int], ...] = (
    (1, BB100_GAMETYPE, "2026-03-01 10:00:00", 200, 250, 1, 5, HERO_ID),
    (2, BB100_GAMETYPE, "2026-03-01 10:05:00", -100, -100, 0, 5, HERO_ID),
    (3, BB100_GAMETYPE, "2026-03-01 10:10:00", 300, 350, 1, 5, HERO_ID),
    (4, BB100_GAMETYPE, "2026-03-01 10:15:00", -150, -150, 0, 5, HERO_ID),
    (5, BB100_GAMETYPE, "2026-03-01 10:20:00", 250, 250, 0, 5, HERO_ID),
    (6, BB100_GAMETYPE, "2026-03-01 11:00:00", -200, -200, 0, 5, HERO_ID),
    (7, BB100_GAMETYPE, "2026-03-01 11:05:00", 100, 100, 0, 5, HERO_ID),
    (8, BB100_GAMETYPE, "2026-03-01 11:10:00", -50, -50, 0, 5, HERO_ID),
    (9, BB200_GAMETYPE, "2026-03-02 10:00:00", 400, 400, 0, 10, HERO_ID),
    (10, BB200_GAMETYPE, "2026-03-02 10:05:00", -300, -300, 0, 10, HERO_ID),
    (11, BB200_GAMETYPE, "2026-03-02 10:10:00", 200, 200, 0, 10, HERO_ID),
    (12, BB200_GAMETYPE, "2026-03-02 10:15:00", -100, -100, 0, 10, HERO_ID),
    (13, BB100_GAMETYPE, "2026-03-03 10:00:00", 50, 50, 0, 5, HERO_ID),
    (14, BB100_GAMETYPE, "2026-03-03 10:05:00", -50, -50, 0, 5, HERO_ID),
    (15, EUR_GAMETYPE, "2026-03-05 10:00:00", 100, 100, 0, 5, HERO_ID),
    (16, BB100_GAMETYPE, "2026-03-01 10:30:00", 100, 100, 0, 5, VILLAIN_ID),
    (17, BB100_GAMETYPE, "2026-03-01 10:35:00", -100, -100, 0, 5, VILLAIN_ID),
)


def _sql(template: str, placeholder: str) -> str:
    return template if placeholder == "%s" else template.replace("%s", placeholder)


def seed_longitudinal_corpus(
    cursor: Any,
    placeholder: str = "?",
    extra_hands: tuple[tuple[int, int, str, int, int, int, int, int], ...] = (),
    extra_gametypes: tuple[tuple[int, str, str, int], ...] = (),
) -> None:
    """Write the hand-checked corpus through a DB-API cursor.

    Shared with the live PostgreSQL parity test, which calls it with ``%s``:
    the same rows on both backends is what makes the comparison mean
    something. Every name here is synthetic. ``extra_hands`` appends rows in
    the same shape for tests that need their own days, and ``extra_gametypes``
    appends (id, category, currency, big blind) game types those hands can
    reference -- inserted after the site, so the foreign keys hold.
    """

    def q(template: str, params: tuple[Any, ...]) -> None:
        cursor.execute(_sql(template, placeholder), params)

    q("INSERT INTO Sites (id, name, code) VALUES (%s, %s, %s)", (SITE_ID, SITE_NAME, "SR"))
    for gametype_id, currency, big_blind in (
        (BB100_GAMETYPE, "USD", 100),
        (BB200_GAMETYPE, "USD", 200),
        (EUR_GAMETYPE, "EUR", 100),
    ):
        q(
            "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo, mix,"
            " smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType)"
            " VALUES (%s, %s, %s, 'ring', 'hold', 'holdem', 'nl', 'h', 'none', %s, %s, %s, %s, 6, 0, 'regular')",
            (gametype_id, SITE_ID, currency, big_blind // 2, big_blind, big_blind // 2, big_blind),
        )
    for gametype_id, category, currency, big_blind in extra_gametypes:
        q(
            "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo, mix,"
            " smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType)"
            " VALUES (%s, %s, %s, 'ring', 'hold', %s, 'nl', 'h', 'none', %s, %s, %s, %s, 6, 0, 'regular')",
            (gametype_id, SITE_ID, currency, category, big_blind // 2, big_blind, big_blind // 2, big_blind),
        )
    q(
        "INSERT INTO Files (id, file, startTime, lastUpdate) VALUES (%s, %s, %s, %s)",
        (FILE_ID, "longitudinal-synthetic.txt", "2026-03-01 00:00:00", "2026-03-06 00:00:00"),
    )
    q("INSERT INTO Players (id, name, siteId) VALUES (%s, %s, %s)", (HERO_ID, "Hero", SITE_ID))
    q("INSERT INTO Players (id, name, siteId) VALUES (%s, %s, %s)", (VILLAIN_ID, "Villain", SITE_ID))
    q("INSERT INTO Actions (id, name, code) VALUES (%s, %s, %s)", (FOLD_ACTION_ID, "folds", "F"))
    for hand_id, gametype_id, start, profit, ev, calculated, rake, player_id in HANDS + extra_hands:
        q(
            "INSERT INTO Hands (id, tableName, siteHandNo, gametypeId, fileId, startTime, importTime,"
            " seats, heroSeat, maxPosition, playersVpi, playersAtStreet1, playersAtStreet2,"
            " playersAtStreet3, playersAtStreet4, playersAtShowdown, street0Raises, street1Raises,"
            " street2Raises, street3Raises, street4Raises)"
            " VALUES (%s, 'T1', %s, %s, %s, %s, %s, 6, 1, 2, 2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0)",
            (hand_id, 9000 + hand_id, gametype_id, FILE_ID, start, start),
        )
        q(
            "INSERT INTO HandsPlayers (handId, playerId, seatNo, sitout, startCash, effStack, card1,"
            " card2, common, committed, winnings, rake, rakeDealt, rakeContributed, rakeWeighted,"
            " totalProfit, allInEV, allInEVCalculated)"
            " VALUES (%s, %s, 1, false, 10000, 10000, 0, 0, 0, 100, 0, %s, %s, 0, 0, %s, %s, %s)",
            # A real boolean: psycopg refuses an integer for a boolean column,
            # and sqlite3 adapts the same bool to 0/1.
            (hand_id, player_id, rake, rake, profit, ev, bool(calculated)),
        )
        q(
            "INSERT INTO HandsActions (handId, playerId, street, actionNo, streetActionNo, actionId,"
            " amount, raiseTo, amountCalled, numDiscarded, actionType, allIn, position)"
            " VALUES (%s, %s, 0, 1, 1, %s, 0, 0, 0, 0, 'folds', false, 1)",
            (hand_id, player_id, FOLD_ACTION_ID),
        )
        q(
            "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, position,"
            " response, isHero) VALUES (%s, %s, 1, 0, 'preflop', 1, 'fold', false)",
            (hand_id, player_id),
        )


@pytest.fixture(scope="module")
def longitudinal_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """A throwaway SQLite database holding only the synthetic corpus."""
    tmp = tmp_path_factory.mktemp("research-longitudinal")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(database.get_cursor(), "?")
    database.commit()
    return database


DAY1 = Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 2))
DAY2_PLUS = Window(start=datetime(2026, 3, 2), end=datetime(2026, 3, 4))

#: Two extra days at the same stake and volume with opposite results, for the
#: composition boundary of the pre/post comparison.
SAME_STAKE_HANDS: tuple[tuple[int, int, str, int, int, int, int, int], ...] = (
    (101, BB100_GAMETYPE, "2026-03-10 10:00:00", 100, 100, 0, 5, HERO_ID),
    (102, BB100_GAMETYPE, "2026-03-10 10:05:00", 100, 100, 0, 5, HERO_ID),
    (103, BB100_GAMETYPE, "2026-03-10 10:10:00", 100, 100, 0, 5, HERO_ID),
    (104, BB100_GAMETYPE, "2026-03-10 10:15:00", 100, 100, 0, 5, HERO_ID),
    (105, BB100_GAMETYPE, "2026-03-11 10:00:00", -100, -100, 0, 5, HERO_ID),
    (106, BB100_GAMETYPE, "2026-03-11 10:05:00", -100, -100, 0, 5, HERO_ID),
    (107, BB100_GAMETYPE, "2026-03-11 10:10:00", -100, -100, 0, 5, HERO_ID),
    (108, BB100_GAMETYPE, "2026-03-11 10:15:00", -100, -100, 0, 5, HERO_ID),
)


@pytest.fixture(scope="module")
def same_stake_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """The synthetic corpus plus the two same-stake, opposite-result days."""
    tmp = tmp_path_factory.mktemp("research-longitudinal-same-stake")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(database.get_cursor(), "?", SAME_STAKE_HANDS)
    database.commit()
    return database


# ---------------------------------------------------------------------------
# Window validation.
# ---------------------------------------------------------------------------


def test_a_window_refuses_impossible_bounds() -> None:
    with pytest.raises(ValueError, match="hand_count"):
        Window(hand_count=0)
    with pytest.raises(ValueError, match="hand_count"):
        Window(hand_count=True)
    with pytest.raises(ValueError, match="start < end"):
        Window(start=datetime(2026, 3, 2), end=datetime(2026, 3, 1))


def test_a_window_describes_its_bounds() -> None:
    assert "strictly before" in DAY1.describe()
    assert "last 5 hands" in Window(end=datetime(2026, 3, 4), hand_count=5).describe()
    assert Window().describe() == "the whole history"


# ---------------------------------------------------------------------------
# The hand-checked figures of day 1.
# ---------------------------------------------------------------------------


def test_day_one_counts_and_realized_bb(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY1)

    # Eight hands in two sessions on one day; +500 - 150 = +350 cents = +3.5 bb
    # over 8 hands -> 43.75 bb/100, hand-checked from the corpus table.
    assert report.hands == 8
    assert report.sessions == 2
    assert report.distinct_days == 1
    assert report.players == 1
    assert report.profit_minor == pytest.approx(350.0)
    assert report.currency == "USD"
    assert report.profit_bb == pytest.approx(3.5)
    assert report.bb_per_100 == pytest.approx(43.75)
    assert report.bb_hands == 8
    assert report.hand_ids == (1, 2, 3, 4, 5, 6, 7, 8)
    assert report.games == ("holdem",)
    assert report.formats == ("cash",)
    assert report.currencies == ("USD",)
    assert report.mixed_stakes is False


def test_the_ev_figure_covers_only_the_priced_hands(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY1)

    # Hands 1 and 3 are the priced ones: EV 250 + 350 = 600 cents = 6 bb over
    # 2 hands -> 300 bb/100. The other six hands' stored allInEV equals their
    # profit and must not be summed into an "adjusted" figure.
    assert report.ev.calculated_hands == 2
    assert report.ev.hands == 8
    assert report.ev.coverage == pytest.approx(0.25)
    assert report.ev.ev_bb_per_100 == pytest.approx(300.0)
    assert report.ev.status == STATUS_PRICED
    assert any("covers 2 of 8 hands" in note for note in report.notes)


def test_a_window_without_priced_hands_reports_ev_unsupported(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY2_PLUS)

    assert report.ev.calculated_hands == 0
    assert report.ev.ev_bb_per_100 is None
    assert report.ev.status == STATUS_UNSUPPORTED
    assert any("never filled from observed profit" in note for note in report.notes)


def test_rake_is_separate_and_rewards_are_not_recorded(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY1)

    # Eight bb-100 hands at 5 cents of rake each.
    assert report.rake_minor == pytest.approx(40.0)
    assert report.rake_per_100_hands == pytest.approx(500.0)
    assert report.rewards_status == STATUS_NOT_RECORDED
    assert any("not_recorded" in note for note in report.notes)


def test_the_drawdown_is_the_windows_worst_peak_to_trough(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY1)

    # Cumulative cents: 200, 100, 400, 250, 500, 300, 400, 350 -> the peak is
    # 500 (hand 5) and the worst drop after it is 200 (hand 6); in bb the same
    # series peaks at 5 and drops to 3.
    assert report.max_drawdown_minor == pytest.approx(200.0)
    assert report.max_drawdown_bb == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# Stakes, transitions and mixed-stakes treatment.
# ---------------------------------------------------------------------------


def test_the_stake_exposure_separates_the_transition(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY2_PLUS)

    # Day 2 plays four hands at bb 200 (+1 bb -> 25 bb/100), day 3 two hands at
    # bb 100 (0 bb -> 0 bb/100): the transition is a fact in the exposure, not
    # a pooled average.
    assert report.mixed_stakes is True
    exposure = {stake.big_blind_minor: stake for stake in report.stake_exposure}
    assert set(exposure) == {100.0, 200.0}
    assert exposure[100.0].hands == 2
    assert exposure[100.0].bb_per_100 == pytest.approx(0.0)
    assert exposure[200.0].hands == 4
    assert exposure[200.0].profit_bb == pytest.approx(1.0)
    assert exposure[200.0].bb_per_100 == pytest.approx(25.0)
    assert report.bb_per_100 == pytest.approx(100.0 / 6.0)
    assert any("Mixed stakes" in note for note in report.notes)
    assert any("not evidence of skill" in note for note in report.notes)


# ---------------------------------------------------------------------------
# Hand-count windows, empty and sparse windows.
# ---------------------------------------------------------------------------


def test_a_hand_count_window_keeps_the_last_n_hands(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, Window(end=datetime(2026, 3, 4), hand_count=5))

    assert report.hand_ids == (10, 11, 12, 13, 14)
    assert report.hands == 5


def test_an_incomplete_hand_count_window_says_so(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, Window(end=datetime(2026, 3, 4), hand_count=100))

    assert report.hands == 14
    assert any("Incomplete window" in note for note in report.notes)


def test_an_empty_window_reports_zero_and_unsupported(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, Window(start=datetime(2026, 4, 1), end=datetime(2026, 4, 2)))

    assert report.hands == 0
    assert report.sessions == 0
    assert report.bb_per_100 is None
    assert report.profit_minor is None
    assert report.ev.status == STATUS_UNSUPPORTED
    assert report.uncertainty.status == STATUS_UNSUPPORTED
    assert not report.hand_ids
    assert any("empty" in note for note in report.notes)


def test_a_sparse_window_cannot_establish_the_session_unit(longitudinal_db: Database) -> None:
    one_hand = Window(start=datetime(2026, 3, 1, 10, 0), end=datetime(2026, 3, 1, 10, 1))
    report = window_report(longitudinal_db, HERO, one_hand)

    assert report.hands == 1
    assert report.sessions == 1
    assert report.uncertainty.status == STATUS_UNSUPPORTED
    assert "fewer than two sessions" in report.uncertainty.reason


# ---------------------------------------------------------------------------
# Uncertainty: deterministic, clustered, documented unit.
# ---------------------------------------------------------------------------


def test_the_uncertainty_is_a_deterministic_session_bootstrap(longitudinal_db: Database) -> None:
    first = window_report(longitudinal_db, HERO, DAY1)
    second = window_report(longitudinal_db, HERO, DAY1)

    # Session A realizes +5 bb over 5 hands (100 bb/100), session B -1.5 bb
    # over 3 (-50 bb/100). Resampling two sessions with replacement can only
    # produce 100, 43.75 or -50 bb/100, so the 95% percentile interval is
    # exactly [-50, 100] -- and the fixed seed makes it reproducible.
    assert first.uncertainty.status == STATUS_BOOTSTRAP
    assert first.uncertainty.unit == "session"
    assert first.uncertainty.low == pytest.approx(-50.0)
    assert first.uncertainty.high == pytest.approx(100.0)
    assert first.uncertainty.replicates == 2000
    assert first.uncertainty.as_dict() == second.uncertainty.as_dict()


# ---------------------------------------------------------------------------
# No future leakage.
# ---------------------------------------------------------------------------


def test_the_upper_bound_is_strict_and_excludes_ties(longitudinal_db: Database) -> None:
    # Hand 6 starts exactly at 11:00:00; a window ending at 11:00:00 must not
    # see it, because a tie cannot be ordered against its own bound.
    report = window_report(longitudinal_db, HERO, Window(end=datetime(2026, 3, 1, 11, 0, 0)))

    assert report.hand_ids == (1, 2, 3, 4, 5)
    assert 6 not in report.hand_ids


def test_a_window_refuses_to_mix_its_own_dates_with_filter_dates(longitudinal_db: Database) -> None:
    with pytest.raises(ValueError, match="date_from"):
        window_report(
            longitudinal_db,
            {"player": ["Hero"], "date_from": datetime(2026, 3, 1)},
            DAY1,
        )


# ---------------------------------------------------------------------------
# Per-player rule and currency separation.
# ---------------------------------------------------------------------------


def test_a_window_spanning_several_players_is_refused(longitudinal_db: Database) -> None:
    with pytest.raises(ValueError, match="per player"):
        window_report(longitudinal_db, {}, DAY1)


def test_multiple_currencies_withhold_money_but_keep_bb(longitudinal_db: Database) -> None:
    window = Window(start=datetime(2026, 3, 3), end=datetime(2026, 3, 6))
    report = window_report(longitudinal_db, HERO, window)

    # Hands 13, 14 (USD) and 15 (EUR): +50 - 50 + 100 cents, all at bb 100 ->
    # +1 bb over 3 hands. Money is withheld across currencies; bb is not.
    assert report.currencies == ("EUR", "USD")
    assert report.currency is None
    assert report.profit_minor is None
    assert report.max_drawdown_minor is None
    assert report.bb_per_100 == pytest.approx(100.0 / 3.0)
    assert any("Multiple currencies" in note for note in report.notes)


# ---------------------------------------------------------------------------
# Fixed pre/post comparison.
# ---------------------------------------------------------------------------


def test_a_pre_post_comparison_discloses_volume_and_composition(longitudinal_db: Database) -> None:
    comparison = compare_windows(longitudinal_db, HERO, DAY1, DAY2_PLUS)

    # 43.75 -> 16.67 bb/100 over 8 -> 6 hands, with the stake mix changed.
    assert comparison.delta_bb_per_100 == pytest.approx(-27.0833)
    assert comparison.delta_hands == -2
    assert comparison.delta_sessions == 0
    assert comparison.composition_changed is True
    assert any("Unequal volume" in note for note in comparison.notes)
    assert any("composition changed" in note for note in comparison.notes)
    assert any("not evidence of" in note for note in comparison.notes)
    json.dumps(comparison.as_dict())


def test_overlapping_or_unbounded_windows_are_refused(longitudinal_db: Database) -> None:
    with pytest.raises(ValueError, match="ordered and disjoint"):
        compare_windows(
            longitudinal_db,
            HERO,
            Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 3)),
            Window(start=datetime(2026, 3, 2), end=datetime(2026, 3, 4)),
        )
    with pytest.raises(ValueError, match="bounded windows"):
        compare_windows(longitudinal_db, HERO, Window(), DAY2_PLUS)


# ---------------------------------------------------------------------------
# Drilldown and #1061 export compatibility.
# ---------------------------------------------------------------------------


def test_the_drilldown_opens_exactly_the_windows_hands(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY1)

    assert window_hand_ids(longitudinal_db, HERO, DAY1) == list(report.hand_ids)
    with pytest.raises(ValueError, match="hand-count"):
        window_hand_ids(longitudinal_db, HERO, Window(end=datetime(2026, 3, 4), hand_count=5))


def test_a_calendar_window_exports_through_1061(longitudinal_db: Database) -> None:
    export = export_window(longitudinal_db, HERO, DAY1, study_id="longitudinal-day1")

    assert verify_manifest(export.manifest, export.document)
    assert export.document["population"]["cutoff"] == {
        "start_time": "2026-03-02 00:00:00",
        "provenance": "start_time",
    }
    assert export.document["population"]["criteria"]["date_from"] == "2026-03-01 00:00:00"
    assert export.document["sample"]["decisions"] == 8


def test_a_hand_count_window_cannot_be_exported(longitudinal_db: Database) -> None:
    with pytest.raises(ValueError, match="hand-count"):
        export_window(longitudinal_db, HERO, Window(end=datetime(2026, 3, 4), hand_count=5))


# ---------------------------------------------------------------------------
# The engine addition this tranche reads: the currency dimension.
# ---------------------------------------------------------------------------


def test_the_currency_dimension_groups_the_population(longitudinal_db: Database) -> None:
    result = run_query(longitudinal_db, Query(metric="opportunities", filters=HERO, group_by=("currency",)))

    rows = {row.group["currency"]: row.opportunities for row in result.rows}
    # Hero's 14 USD hands plus the one EUR hand; Villain's hands are filtered out.
    assert rows == {"USD": 14, "EUR": 1}


def test_the_series_compiles_for_postgresql() -> None:
    from fpdb_3_legacy.research_longitudinal import _compile_series, _window_query

    sql, params = _compile_series(_window_query(HERO, DAY1), "%s", "postgresql")

    assert sql.count("%s") == len(params)
    bare = sql.replace("%%", "").replace("%s", "")
    assert "%" not in bare
    assert "HandsPlayers" in sql and "allinevcalculated" in sql


def test_the_report_as_dict_is_json_round_trippable(longitudinal_db: Database) -> None:
    report = window_report(longitudinal_db, HERO, DAY1)

    assert json.loads(json.dumps(report.as_dict()))["bb_per_100"] == pytest.approx(43.75)


# ---------------------------------------------------------------------------
# The comparison boundary: composition is not performance.
# ---------------------------------------------------------------------------


def test_a_performance_only_difference_is_not_a_composition_change(same_stake_db: Database) -> None:
    comparison = compare_windows(
        same_stake_db,
        HERO,
        Window(start=datetime(2026, 3, 10), end=datetime(2026, 3, 11)),
        Window(start=datetime(2026, 3, 11), end=datetime(2026, 3, 12)),
    )

    # Same stake, same volume, opposite results: +100 -> -100 bb/100 is a
    # performance difference, not a composition one.
    assert comparison.before.hands == comparison.after.hands == 4
    assert comparison.delta_bb_per_100 == pytest.approx(-200.0)
    assert comparison.composition_changed is False
    assert not any("composition changed" in note for note in comparison.notes)
    assert any("not evidence of" in note for note in comparison.notes)


# ---------------------------------------------------------------------------
# The hand-count trim: whole hands, linear selection.
# ---------------------------------------------------------------------------


def _row(hand_id: int, profit: float = 0.0) -> Any:
    from fpdb_3_legacy.research_longitudinal import HandRow

    return HandRow(
        hand_id=hand_id,
        player_id=HERO_ID,
        start_time=datetime(2026, 3, 1),
        profit_minor=profit,
        all_in_ev_minor=profit,
        all_in_ev_calculated=False,
        rake_minor=0.0,
        big_blind_minor=100.0,
        currency="USD",
        game="holdem",
        tournament=False,
    )


def test_the_last_hands_selection_keeps_every_row_of_the_kept_hands() -> None:
    from fpdb_3_legacy.research_longitudinal import _last_hands

    rows = [_row(1, 10.0), _row(1, -5.0), _row(2, 3.0), _row(3, 7.0), _row(3, -2.0), _row(4, 1.0)]

    kept = _last_hands(rows, 2)
    assert [row.hand_id for row in kept] == [3, 3, 4]
    assert [row.profit_minor for row in kept] == [7.0, -2.0, 1.0]
    # A count beyond the distinct hands keeps the whole series.
    assert _last_hands(rows, 10) == rows


def test_the_last_hands_selection_stays_linear_on_a_long_history() -> None:
    from fpdb_3_legacy.research_longitudinal import _last_hands

    rows = [_row(hand_id) for hand_id in range(50000)]

    started = time.perf_counter()
    kept = _last_hands(rows, 50)
    elapsed = time.perf_counter() - started

    assert [row.hand_id for row in kept] == list(range(49950, 50000))
    # A list membership test against the growing id list is quadratic here
    # (~5 s for 50k distinct hands when the trim must stay linear, ~0.02 s).
    # The generous bound catches that regression, not slow machines.
    assert elapsed < 1.0
