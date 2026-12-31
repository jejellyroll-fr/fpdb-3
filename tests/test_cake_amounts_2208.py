"""Synthetic Cake tournament fees and chip awards use distinct units."""

import os
import tempfile
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.CakeToFpdb import Cake
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial


def history(*, fee="0,20", award="1776", bet=758):
    total = 60 + 2 * bet + 200
    return f"""Hand#123456789 - Synthetic $2 Event T987654321 -- CASH -- $2 + ${fee} -- 3 Max -- Table 1 -- 20/0/0 NL Hold'em -- 2026/12/31 12:00:00
Seat 1: Alpha (10000 in chips)
Seat 2: Beta (10000 in chips)
Seat 3: Gamma (220 in chips)
Dealer: Seat 1
Alpha: posts ante of 20
Beta: posts ante of 20
Gamma: posts ante of 20
*** HOLE CARDS ***
Dealt to Alpha [Ah Ad]
Alpha: bets {bet}
Beta: calls {bet}
Gamma: calls 200
*** FLOP *** [2c,3d,4h]
Alpha: checks
Beta: checks
*** TURN *** [5s]
Alpha: checks
Beta: checks
*** RIVER *** [9c]
Alpha: checks
Beta: checks
***SHOW DOWN***
Alpha wins {award}
*** SUMMARY ***
Total pot {total} | Rake 0
"""


def parse(text):
    parser = Cake(config=Config(), in_path="synthetic.txt", autostart=False)
    parser.setFileType("", "utf8")
    parser.whole_file = text
    return parser.processHand(text)


@pytest.mark.parametrize("fee,award,bet,total", [
    ("0,20", "1776", 758, 1776),
    ("0,2", "1776", 758, 1776),
    ("0.20", "1 776", 758, 1776),
    ("0,20", "1 836", 788, 1836),
    ("0,20", "1,776", 758, 1776),
])
def test_tournament_cost_and_chip_awards(fee, award, bet, total):
    hand = parse(history(fee=fee, award=award, bet=bet))
    assert hand.buyin == 200 and hand.fee == 20
    assert hand.totalpot == total
    assert hand.collectees["Alpha"] == total
    assert hand.rake == 0
    hand.assembleHand()
    assert hand.handsplayers["Alpha"]["totalProfit"] == (total - bet - 20) * 100
    assert hand.handsplayers["Beta"]["totalProfit"] == -(bet + 20) * 100
    assert hand.handsplayers["Gamma"]["totalProfit"] == -22000


@pytest.mark.parametrize("amount", ["1 77", "1,77,6", "0,200", "1.2.3", "1  776", "1,20"])
def test_malformed_or_fractional_chip_awards_are_refused(amount):
    with pytest.raises(FpdbHandPartial):
        parse(history(award=amount))


@pytest.mark.parametrize("amount,expected", [
    ("$0,2", "0.2"), ("0.20", "0.20"), ("1,234.56", "1234.56"),
    ("1.234,56", "1234.56"), ("1 234,5", "1234.5"),
])
def test_currency_amounts_are_exact(amount, expected):
    assert Cake._parse_amount(amount, chips=False) == Decimal(expected)


def test_cash_award_remains_currency():
    source = """Hand#123456790 - Synthetic Table 1 -- $0.05/$0.10 NL Hold'em -- 2026/12/31 12:00:00
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
Dealer: Seat 1
Alpha: posts small blind $0.05
Beta: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Alpha [Ah Ad]
Alpha: calls $0.05
Beta: checks
*** FLOP *** [2c,3d,4h]
Beta: checks
Alpha: bets $0.20
Beta: calls $0.20
*** TURN *** [5s]
Beta: checks
Alpha: checks
*** RIVER *** [9c]
Beta: checks
Alpha: checks
***SHOW DOWN***
Alpha wins $0.59
*** SUMMARY ***
Total pot $0.60 | Rake $0.01
"""
    hand = parse(source)
    assert hand.totalpot == Decimal("0.60")
    assert hand.rake == Decimal("0.01")
    assert hand.collectees["Alpha"] == Decimal("0.59")


@pytest.mark.parametrize("mutation", ["first_token", "tenfold_fee"])
def test_amount_oracle_kills_mutations(monkeypatch, mutation):
    original = Cake._parse_amount

    def mutated(amount, *, chips):
        value = original(amount, chips=chips)
        if mutation == "first_token" and chips:
            return Decimal(str(amount).split()[0])
        if mutation == "tenfold_fee" and not chips and value == Decimal("0.2"):
            return 10 * value
        return value

    monkeypatch.setattr(Cake, "_parse_amount", staticmethod(mutated))
    hand = parse(history(fee="0,2", award="1 776"))
    with pytest.raises(AssertionError):
        assert hand.fee == 20
        assert hand.collectees["Alpha"] == 1776


@contextmanager
def disposable_database(config, backend):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    if backend == "sqlite":
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()
        return
    with tempfile.TemporaryDirectory(prefix="fpdb-cake-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            _server(backend, Path(temporary), os.environ.get("FPDB_CAKE_2208_MYSQL_BINARY")) as params:
        config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            yield db
        finally:
            db.disconnect()


def import_file(config, db, path):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), "Cake")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_CAKE_2208_ENGINES", "").split(","))])
def test_real_import_cost_award_restart_and_conflict(legacy_config, tmp_path, backend):
    from fpdb_3_legacy.analytics_query import Query, run_query
    from fpdb_3_legacy.Database import Database
    from tests.test_atomic_hand_admission_2166 import counts

    path = tmp_path / "cake-synthetic.txt"
    path.write_text(history(fee="0,2", award="1 776"), encoding="utf-8")
    conflict = tmp_path / "cake-conflict.txt"
    conflict.write_text(path.read_text().replace("Beta", "Other"), encoding="utf-8")
    invalid = tmp_path / "cake-invalid.txt"
    invalid.write_text(history(award="1 77").replace("123456789", "123456790"), encoding="utf-8")

    def values(db):
        cursor = db.get_cursor()
        cursor.execute("SELECT buyIn, fee FROM TourneyTypes")
        cost = list(cursor.fetchall())
        cursor.execute("SELECT finalPot FROM Hands")
        pot = list(cursor.fetchall())
        cursor.execute("SELECT P.name, HP.winnings, HP.totalProfit FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId")
        return cost, pot, {name: (won, profit) for name, won, profit in cursor.fetchall()}

    expected = ([(200, 20)], [(177600,)], {
        "Alpha": (177600, 99800), "Beta": (0, -77800), "Gamma": (0, -22000),
    })
    with disposable_database(legacy_config, backend) as db:
        assert import_file(legacy_config, db, path)[:2] == (1, 0)
        db.commit()
        before = counts(db)
        assert values(db) == expected
        fresh = Database(legacy_config)
        try:
            assert values(fresh) == expected
            report = run_query(fresh, Query(metric="total_profit", group_by=("player",)))
            assert {row.group["player"]: row.value for row in report.rows} == {
                "Alpha": 99800, "Beta": -77800, "Gamma": -22000,
            }
            assert import_file(legacy_config, fresh, path)[:2] == (0, 1)
            assert counts(fresh) == before
            assert import_file(legacy_config, fresh, conflict)[0] == 0
            assert counts(fresh) == before
            assert import_file(legacy_config, fresh, invalid)[0] == 0
            assert counts(fresh) == before
            assert values(fresh) == expected
        finally:
            fresh.disconnect()
