"""The stakes Ring Player Stats sends to the analytics engine (#971)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import Query, compile_query, run_query
from fpdb_3_legacy.ring_stats import GuiRingPlayerStats
from fpdb_3_legacy.stake_keys import parse_stake_key
from tests.helpers import stake_hands


@pytest.mark.parametrize(
    ("key", "stake"),
    [
        ("2nl", ("nl", 2)),
        ("10nl", ("nl", 10)),
        ("25pl", ("pl", 25)),
        ("100fl", ("fl", 100)),
        ("50hp", ("hp", 50)),
        ("2cn", ("cn", 2)),
        ("2cp", ("cp", 2)),
    ],
)
def test_a_stake_key_is_a_limit_type_and_a_big_blind(key, stake) -> None:
    assert parse_stake_key(key) == stake


@pytest.mark.parametrize("key", ["nl", "2", "xxnl", "nl2", "2NL", "2.5nl", ""])
def test_a_malformed_stake_key_is_refused(key) -> None:
    with pytest.raises(ValueError, match="Not a stake key"):
        parse_stake_key(key)


@pytest.mark.parametrize(("placeholder", "backend"), [("?", "sqlite"), ("%s", "postgresql")])
def test_stakes_compile_as_pairs(placeholder, backend) -> None:
    compiled = compile_query(
        Query(metric="opportunities", filters={"stakes": [("nl", 2), "pl:10"]}),
        placeholder=placeholder,
        backend=backend,
    )

    pair = f"(G.limitType = {placeholder} AND G.bigBlind = {placeholder})"
    assert f"({pair} OR {pair})" in compiled.sql
    assert list(compiled.params) == ["nl", 2, "pl", 10]


def test_no_stake_selects_nothing() -> None:
    assert "1=0" in compile_query(Query(metric="opportunities", filters={"stakes": []})).sql


@pytest.mark.parametrize("value", ["nl", ["nl2"], [("nl", 2, 3)]])
def test_a_stake_that_is_not_a_pair_is_refused(value) -> None:
    with pytest.raises(ValueError, match="A stake must be"):
        compile_query(Query(metric="opportunities", filters={"stakes": value}))


def screen_filters(limits: list[str], games: list[str] | None = None) -> dict:
    """What the screen sends for these checked boxes."""
    widget = SimpleNamespace(
        filters=SimpleNamespace(
            getSites=list,
            getGames=lambda: games or [],
            getLimits=lambda: limits,
            getCurrencies=list,
            getSeats=dict,
            getDates=lambda: None,
            get_selected_identities=list,
            getCards=dict,
        ),
    )
    return GuiRingPlayerStats._analytics_range_filters(widget)


def test_the_screen_sends_pairs_for_cash_games_only() -> None:
    filters = screen_filters(["2nl", "10pl"])

    assert filters["stakes"] == [("nl", 2), ("pl", 10)]
    assert filters["tournament"] is False
    assert "limit" not in filters


def test_the_screen_sends_an_empty_selection_as_such() -> None:
    assert screen_filters([])["stakes"] == []


@pytest.fixture
def stakes_db(importer, fresh_db, tmp_path):
    """NL and PL cash at two blinds each, and a tournament hand."""
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(2, "nl", "0.05", "0.10"),
        stake_hands.cash_hand(3, "pl", "0.01", "0.02"),
        stake_hands.cash_hand(4, "pl", "0.05", "0.10"),
        stake_hands.tournament_hand(),
    )
    return fresh_db


def stakes_selected(db, filters: dict) -> set[tuple[str, int, bool]]:
    """The (limit type, big blind, tournament) of the hands a population reads."""
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT h.id, g.limitType, g.bigBlind, h.tourneyId FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId",
    )
    found = set()
    for hand_id, limit_type, big_blind, tourney_id in cursor.fetchall():
        population = {**filters, "hand_id": [hand_id]}
        if run_query(db, Query(metric="opportunities", filters=population)).total_opportunities:
            found.add((limit_type, big_blind, tourney_id is not None))
    return found


def test_only_the_checked_pairs_are_read(stakes_db) -> None:
    assert stakes_selected(stakes_db, screen_filters(["2nl", "10pl"])) == {("nl", 2, False), ("pl", 10, False)}


def test_no_checked_stake_reads_no_hand(stakes_db) -> None:
    assert stakes_selected(stakes_db, screen_filters([])) == set()


def test_a_tournament_hand_at_the_same_stake_stays_out(importer, fresh_db, tmp_path) -> None:
    # Cash at $10/$20 and a tournament level of 10/20 are stored with the same big blind.
    stake_hands.import_hands(
        importer, tmp_path, stake_hands.cash_hand(1, "nl", "10", "20"), stake_hands.tournament_hand()
    )
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT DISTINCT g.type, g.limitType, g.bigBlind FROM Gametypes g ORDER BY g.type")
    assert [tuple(row) for row in cursor.fetchall()] == [("ring", "nl", 2000), ("tour", "nl", 2000)]

    assert stakes_selected(fresh_db, screen_filters(["2000nl"])) == {("nl", 2000, False)}
