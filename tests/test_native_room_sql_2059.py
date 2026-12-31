"""Compare native report totals with a synthetic ledger on disposable SQL engines."""

import os
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.historical_fx import RateBook, project_totals
from fpdb_3_legacy.native_room_totals import DatedNativeLedger, NativeUnit, native_cash_totals, native_tourney_totals
from tests.helpers import stake_hands
from tests.helpers.native_wave2_sql import _config, _import, _server_settings


@pytest.mark.parametrize("totals", [native_cash_totals, native_tourney_totals])
def test_native_query_binds_untrusted_values(totals):
    db = MagicMock()
    db.sql.query = {"placeholder": "?"}
    cursor = db.get_cursor.return_value
    cursor.fetchall.return_value = []
    value = "1); DROP TABLE Hands; --"
    dates = (value, "2100-01-01")
    if totals is native_cash_totals:
        totals(db, [value], dates, [], [], [])
    else:
        totals(db, [value], dates)
    query, parameters = cursor.execute.call_args.args
    assert value not in query
    assert parameters == (value, *dates)
    assert query.count("?") == 3


@pytest.mark.parametrize(
    ("details", "cards"),
    [
        ([("hp.totalProfit OR 1=1", 0, 1)], []),
        ([("hp.totalProfit", "0 OR 1=1", 1)], []),
        ([], ["1=1 OR 1=1"]),
    ],
)
def test_native_query_rejects_untrusted_filter_expressions(details, cards):
    db = MagicMock()
    db.sql.query = {"placeholder": "?"}
    with pytest.raises(ValueError):
        native_cash_totals(db, [1], ("2000-01-01", "2100-01-01"), [], [], [], detail_filters=details, cards_filters=cards)
    db.get_cursor.assert_not_called()


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql"])
def test_native_sql_report_parity(tmp_path, backend):
    if backend != "sqlite":
        if os.environ.get("FPDB_2059_SQL_CERT") != "1":
            pytest.skip("requires a fresh disposable SQL certification database")
        host, name, user, password, port = _server_settings(backend)
        if backend == "postgresql":
            import psycopg

            connection = psycopg.connect(host=host, dbname=name, user=user, password=password, port=port)
            catalogue = "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public'"
        else:
            import pymysql

            connection = pymysql.connect(host=host, database=name, user=user, password=password, port=port)
            catalogue = "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
        try:
            with connection.cursor() as cursor:
                cursor.execute(catalogue)
                assert cursor.fetchone()[0] == 0, "refusing to replace an existing database"
        finally:
            connection.close()

    config = _config(tmp_path, backend, False)
    db = Database(config)
    try:
        db.recreate_tables()
        cash = tmp_path / "cash.txt"
        cash.write_text(
            "\n\n\n".join(
                [
                    stake_hands.cash_hand(9100000001, "nl", "0.01", "0.02").strip(),
                    stake_hands.cash_hand(9100000002, "nl", "0.05", "0.10").strip(),
                ]
            ) + "\n",
            encoding="utf-8",
        )
        summary = tmp_path / "summary.txt"
        summary.write_text(
            "Tournament #900000034, Daily, Hold'em No Limit\n"
            "Buy-in: $10+$1\n10 Players\nTournament started 2026/01/15 21:00:00\n"
            "2nd : Hero, $30.00\nYou finished in 2nd place.\n"
            "You made 2 re-entries and received a total of $30.00.\n",
            encoding="utf-8",
        )
        for path in (cash, summary, cash, summary):
            _import(config, path)
        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Players WHERE name = 'Player1'")
        cash_player = cursor.fetchone()[0]
        cursor.execute("SELECT id FROM Players WHERE name = 'Hero'")
        tour_player = cursor.fetchone()[0]
        dates = ("2000-01-01", "2100-01-01")
        cash_total = native_cash_totals(db, [cash_player], dates, ["2nl", "10nl"], ["holdem"], ["USD"])
        cash_usd = cash_total[NativeUnit("cash", "USD")]
        # Player1 paid 3 + 4 + 20 + 20 dollars in each hand and lost.
        assert (cash_usd.count, cash_usd.amount, cash_usd.bb_per_100) == (2, -9400, Decimal(-141000))
        tour_total = native_tourney_totals(db, [tour_player], dates)[NativeUnit("tournament", "USD")]
        assert (tour_total.count, tour_total.amount, tour_total.unknown) == (1, -300, 0)
        assert_dated_parity(db, cash_player, tour_player, dates, cash_usd, tour_total)
    finally:
        db.disconnect()


def assert_dated_parity(db, cash_player, tour_player, dates, cash_usd, tour_total):
    cash_ledger, tour_ledger = DatedNativeLedger(), DatedNativeLedger()
    assert native_cash_totals(
        db, [cash_player], dates, ["2nl", "10nl"], ["holdem"], ["USD"], ledger=cash_ledger
    )[NativeUnit("cash", "USD")] == cash_usd
    assert native_tourney_totals(db, [tour_player], dates, ledger=tour_ledger)[NativeUnit("tournament", "USD")] == tour_total
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT hp.totalProfit, h.startTime FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
        f"WHERE hp.playerId = {db.sql.query['placeholder']}",
        (cash_player,),
    )
    expected_cash = cursor.fetchall()
    assert len(cash_ledger.amounts) == len(expected_cash) == 2
    assert sorted(a.amount for a in cash_ledger.amounts) == sorted(Decimal(row[0]) / 100 for row in expected_cash)
    assert project_totals(RateBook(), cash_ledger.amounts, "USD").rounded() == Decimal(cash_usd.amount) / 100
    assert project_totals(RateBook(), tour_ledger.amounts, "USD").rounded() == Decimal("-3.00")
    assert len(tour_ledger.amounts) == 1
