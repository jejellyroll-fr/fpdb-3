"""Phenom cash Hold'em uses two private cards and the shared board parser."""

import sqlite3
from decimal import Decimal

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PhenomToFpdb import Phenom
from tests.test_phenom_converter import make_legacy_config


def history(limit):
    return f"""Phenom Poker Hand #0000000000ab: Hold'em {limit} ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 2-max Seat #2 is the button
Seat 2: Aster ($20.00 in chips)
Seat 5: Beryl ($20.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** HOLE CARDS ***
Dealt to Aster [As Kd]
Aster: raises $1.00 to $2.00
Beryl: calls $1.00
*** FLOP *** [2c 4d 7h]
Beryl: checks
Aster: bets $1.00
Beryl: calls $1.00
*** TURN *** [2c 4d 7h] [8s]
Beryl: checks
Aster: bets $2.00
Beryl: calls $2.00
*** RIVER *** [2c 4d 7h 8s] [9c]
Beryl: checks
Aster: checks
*** SHOW DOWN ***
Aster: shows [As Kd]
Beryl: shows [Ah Ks]
Aster collected $9.50 from pot
*** SUMMARY ***
Total pot $10.00 | Rake $0.50
Board [2c 4d 7h 8s 9c]
"""


@pytest.mark.parametrize(("label", "limit"), [("No Limit", "nl"), ("Limit", "fl")])
def test_holdem_cash_import(tmp_path, label, limit):
    config = make_legacy_config(tmp_path)
    source = tmp_path / "history.txt"
    source.write_text(history(label), encoding="utf-8")
    (hand,) = Phenom(config, in_path=str(source), autostart=True).getProcessedHands()
    assert hand.gametype["category"] == "holdem"
    assert hand.gametype["limitType"] == limit
    assert hand.board["RIVER"] == ["9c"]
    assert hand.shown == {"Aster", "Beryl"}
    assert hand.totalpot == Decimal("10")
    assert hand.totalcollected == Decimal("9.50")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        importer.addImportFile(str(source), "auto")
        assert importer.runImport()[:5] == (1, 0, 0, 0, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "test.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (1,)


@pytest.mark.parametrize(("before", "after"), [
    ("[As Kd]", "[As Kd Qh]"),
    ("shows [Ah Ks]", "shows [As Ks]"),
    ("posts big blind $1.00", "posts big blind $0.25"),
    ("Total pot $10.00", "Total pot $12.00"),
])
def test_rejects_inconsistent_holdem(tmp_path, before, after):
    parser = Phenom(make_legacy_config(tmp_path), in_path="unused", autostart=False)
    with pytest.raises(FpdbHandPartial):
        parser.processHand(history("No Limit").replace(before, after))


def test_does_not_accept_unverified_holdem_tournament(tmp_path):
    parser = Phenom(make_legacy_config(tmp_path), in_path="unused", autostart=False)
    with pytest.raises(FpdbParseError):
        parser.determineGameType(history("No Limit").replace("Hold'em No Limit", "Tournament Hold'em No Limit"))
