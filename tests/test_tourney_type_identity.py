"""TourneyTypes identity, exercised through the real persistence method and DDL."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.database_tournaments import DatabaseTournamentsMixin
from fpdb_3_legacy.SQL import Sql
from fpdb_3_legacy.sql_queries_game_types import game_type_queries


class TournamentStore(DatabaseTournamentsMixin):
    def __init__(self, path):
        self.connection = sqlite3.connect(path)
        self.sql = Sql(db_server="sqlite")
        self.ttold, self.ttnew = set(), set()
        self.printdata = False

    def get_cursor(self, connect=False):
        return self.connection.cursor()

    def close(self):
        self.connection.close()

    def insert_returning_id(self, cursor, query, row):
        cursor.execute(query, row)
        return cursor.lastrowid

    def link(self, number, type_id):
        self.connection.execute(
            "INSERT INTO Tourneys (siteTourneyNo, tourneyTypeId) VALUES (?, ?)",
            (number, type_id),
        )


def tournament(number, buyin=None, **changes):
    values = dict(
        tourNo=number,
        siteId=2,
        gametype={"category": "holdem", "limitType": "nl", "mix": "none"},
        buyinCurrency="EUR",
        buyin=buyin,
        fee=0,
        maxseats=6,
        isSng=True,
        isKO=False,
        koBounty=0,
        isProgressive=False,
        isRebuy=False,
        rebuyCost=0,
        isAddOn=False,
        addOnCost=0,
        speed="Normal",
        isShootout=False,
        isMatrix=False,
        isFast=False,
        stack="Regular",
        isStep=False,
        stepNo=0,
        isChance=False,
        chanceCount=0,
        isMultiEntry=False,
        isReEntry=False,
        isHomeGame=False,
        isNewToGame=False,
        isSplit=False,
        isFifty50=False,
        isTime=False,
        timeAmt=0,
        isSatellite=False,
        isDoubleOrNothing=False,
        isCashOut=False,
        isOnDemand=False,
        isFlighted=False,
        isGuarantee=False,
        guaranteeAmt=0,
        isLottery=False,
        tourneyMultiplier=1,
    )
    values.update(changes)
    return SimpleNamespace(**values)


@pytest.fixture
def store_path(tmp_path):
    path = tmp_path / "tournaments.sqlite3"
    with closing(TournamentStore(path).connection) as connection:
        sql = Sql(db_server="sqlite")
        connection.execute(sql.query["createTourneyTypesTable"])
        connection.execute(sql.query["createTourneysTable"])
    return path


@pytest.mark.parametrize("amount", [4200, 0, None])
def test_distinct_tournaments_reuse_equal_types(store_path, amount):
    with closing(TournamentStore(store_path)) as store:
        first = store.createOrUpdateTourneyType(tournament(101, amount))
        store.link(101, first)
        second = store.createOrUpdateTourneyType(tournament(102, amount))
        store.link(102, second)
        assert first == second
        assert store.connection.execute("SELECT COUNT(*) FROM TourneyTypes").fetchone() == (1,)


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_unknown_free_and_paid_remain_distinct_after_reopen(store_path, cached, reverse):
    from contextlib import nullcontext

    amounts = [None, 0, 4200]
    if reverse:
        amounts.reverse()
    with closing(TournamentStore(store_path)) as store:
        with store.tourney_lookups_for_file() if cached else nullcontext():
            for number, amount in enumerate(amounts, 100):
                type_id = store.createOrUpdateTourneyType(tournament(number, amount))
                store.link(number, type_id)
                assert store.createOrUpdateTourneyType(tournament(number, amount)) == type_id
        store.connection.commit()
    with closing(TournamentStore(store_path)) as store:
        for number, amount in enumerate(amounts, 100):
            expected = store.connection.execute(
                "SELECT tourneyTypeId FROM Tourneys WHERE siteTourneyNo = ?", (number,)
            ).fetchone()[0]
            assert store.createOrUpdateTourneyType(tournament(number + 100, amount)) == expected
        assert store.connection.execute("SELECT buyin FROM TourneyTypes ORDER BY buyin").fetchall() == [
            (None,),
            (0,),
            (4200,),
        ]


@pytest.mark.parametrize("known", [0, 4200])
def test_late_summary_relinks_unknown_buyin(store_path, known):
    with closing(TournamentStore(store_path)) as store:
        unknown_id = store.createOrUpdateTourneyType(tournament(101))
        store.link(101, unknown_id)
        store.connection.commit()
        known_id = store.createOrUpdateTourneyType(tournament(101, known))
        assert known_id != unknown_id
        assert store.connection.execute(
            "SELECT tt.buyin, tt.fee FROM Tourneys t JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId "
            "WHERE t.siteTourneyNo = 101"
        ).fetchone() == (known, 0)
        assert store.ttold == {unknown_id}
        assert store.ttnew == {known_id}


def test_late_summary_relinks_unknown_fee_to_zero(store_path):
    with closing(TournamentStore(store_path)) as store:
        unknown_id = store.createOrUpdateTourneyType(tournament(101, 4200, fee=None))
        store.link(101, unknown_id)
        known_id = store.createOrUpdateTourneyType(tournament(101, 4200, fee=0))
        assert known_id != unknown_id
        assert store.connection.execute(
            "SELECT tt.fee FROM Tourneys t JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId WHERE t.siteTourneyNo = 101"
        ).fetchone() == (0,)


@pytest.mark.parametrize(("fee", "expected"), [(None, None), ("$0.00", 0), ("$3.00", 300)])
def test_party_poker_preserves_missing_and_explicit_fees(store_path, fee, expected):
    from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker

    hand = tournament(101, 4200, handid="101")
    parser = PartyPoker.__new__(PartyPoker)
    parser._processTournamentBuyin(hand, {"BUYIN": "$42.00", "FEE": fee})
    assert (hand.buyin, hand.fee, hand.buyinCurrency) == (4200, expected, "USD")
    if fee is None:
        with closing(TournamentStore(store_path)) as store:
            unknown_id = store.createOrUpdateTourneyType(hand)
            store.link(101, unknown_id)
            parser._processTournamentBuyin(hand, {"BUYIN": "$42.00", "FEE": "$3.00"})
            known_id = store.createOrUpdateTourneyType(hand)
            assert known_id != unknown_id
            assert store.connection.execute(
                "SELECT tt.fee FROM Tourneys t JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId "
                "WHERE t.siteTourneyNo = 101"
            ).fetchone() == (300,)


def test_every_nullable_identity_dimension_matches_null(store_path):
    with closing(TournamentStore(store_path)) as store:
        type_id = store.createOrUpdateTourneyType(tournament(101, 4200))
        insert = store.sql.query["insertTourneyType"]
        columns = [column.strip() for column in re.search(r"\((.*?)\)\s*values", insert, re.S).group(1).split(",")]
        assert columns[0] == "siteId" and len(columns) == 41
        cursor = store.connection.execute("SELECT * FROM TourneyTypes WHERE id = ?", (type_id,))
        row = dict(zip((item[0] for item in cursor.description), cursor.fetchone(), strict=True))
        values = tuple(row[column] for column in columns)
        assert all(value is not None for value in values)
        for index, column in enumerate(columns[1:], 1):
            arguments = list(values)
            arguments[index] = None
            store.connection.execute("DELETE FROM TourneyTypes WHERE id = ?", (type_id,))
            type_id = store.connection.execute(insert, arguments).lastrowid
            assert store.connection.execute(store.sql.query["getTourneyTypeId"], arguments).fetchone() == (type_id,), (
                column
            )
            assert store.connection.execute(store.sql.query["getTourneyTypeId"], values).fetchone() is None, column


@pytest.mark.parametrize(
    "backend,operator", [("sqlite", "IS"), ("postgresql", "IS NOT DISTINCT FROM"), ("mysql", "<=>")]
)
def test_type_lookup_uses_backend_null_safe_comparison(backend, operator):
    queries = game_type_queries(backend)
    columns = (
        re.search(r"\((.*?)\)\s*values", queries["insertTourneyType"], re.S).group(1).replace("\n", " ").split(",")
    )
    columns = [column.strip() for column in columns]
    lookup = queries["getTourneyTypeId"]
    assert lookup.count("%s") == len(columns)
    assert "siteId=%s" in lookup
    assert [f"{column} {operator} %s" in lookup for column in columns[1:]] == [True] * (len(columns) - 1)


@pytest.mark.parametrize(
    "field,value",
    [
        ("buyinCurrency", None),
        ("fee", None),
        ("siteId", 3),
        ("maxseats", 9),
        ("isSng", False),
        ("isKO", True),
        ("koBounty", None),
        ("rebuyCost", None),
        ("addOnCost", None),
        ("stepNo", None),
        ("chanceCount", None),
        ("timeAmt", None),
        ("guaranteeAmt", None),
        ("tourneyMultiplier", 2),
        ("gametype", {"category": "holdem", "limitType": "pl", "mix": "none"}),
    ],
)
def test_different_identity_fields_are_not_merged(store_path, field, value):
    with closing(TournamentStore(store_path)) as store:
        first = store.createOrUpdateTourneyType(tournament(101, 4200))
        second = store.createOrUpdateTourneyType(tournament(102, 4200, **{field: value}))
        assert first != second
        assert store.createOrUpdateTourneyType(tournament(103, 4200, **{field: value})) == second


def test_rollback_does_not_leave_a_type_or_link(store_path):
    with closing(TournamentStore(store_path)) as store:
        with store.tourney_lookups_for_file():
            type_id = store.createOrUpdateTourneyType(tournament(101))
            store.link(101, type_id)
            assert store.createOrUpdateTourneyType(tournament(101)) == type_id
        store.connection.rollback()
    with closing(TournamentStore(store_path)) as store:
        assert store.connection.execute("SELECT COUNT(*) FROM TourneyTypes").fetchone() == (0,)
        assert store.connection.execute("SELECT COUNT(*) FROM Tourneys").fetchone() == (0,)
        type_id = store.createOrUpdateTourneyType(tournament(101))
        store.link(101, type_id)
        assert store.createOrUpdateTourneyType(tournament(102)) == type_id
