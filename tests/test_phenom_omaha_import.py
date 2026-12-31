"""Synthetic Phenom cash Omaha histories and rejection controls."""

import sqlite3
from decimal import Decimal

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PhenomToFpdb import Phenom
from tests.test_phenom_converter import make_legacy_config


def history(game="Omaha Pot Limit", size=4, split=False):
    a = "As Kd Qh Jc" + (" 2d" if size == 5 else "")
    b = "Ah Ks Qd Jd" + (" 3d" if size == 5 else "")
    payouts = "Aster collected $4.75 from pot\nBeryl collected $4.75 from pot" if split else "Aster collected $9.50 from pot"
    return f"""Phenom Poker Hand #0000000000ac: {game} ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 2-max Seat #2 is the button
Seat 2: Aster ($20.00 in chips)
Seat 5: Beryl ($20.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** HOLE CARDS ***
Dealt to Aster [{a}]
Aster: raises $2.00 to $3.00
Beryl: calls $2.00
*** FLOP *** [2c 4d 7h]
Beryl: checks
Aster: bets $2.00
Beryl: calls $2.00
*** TURN *** [2c 4d 7h] [8s]
Beryl: checks
Aster: checks
*** RIVER *** [2c 4d 7h 8s] [9c]
Beryl: checks
Aster: checks
*** SHOW DOWN ***
Aster: shows [{a}]
Beryl: shows [{b}]
{payouts}
*** SUMMARY ***
Total pot $10.00 | Rake $0.50
Board [2c 4d 7h 8s 9c]
"""


@pytest.mark.parametrize(("game", "size", "split", "category", "limit"), [
    ("Omaha Pot Limit", 4, False, "omahahi", "pl"),
    ("5 Card Omaha Pot Limit", 5, False, "5_omahahi", "pl"),
    ("Omaha Hi/Lo Limit", 4, True, "omahahilo", "fl"),
    ("5 Card Omaha Hi/Lo Pot Limit", 5, True, "5_omaha8", "pl"),
])
def test_phenom_omaha_cash_import(tmp_path, game, size, split, category, limit):
    config = make_legacy_config(tmp_path)
    source = tmp_path / "history.txt"
    source.write_text(history(game, size, split), encoding="utf-8")
    parser = Phenom(config, in_path=str(source), autostart=True)
    (hand,) = parser.getProcessedHands()
    assert hand.gametype["category"] == category
    assert hand.gametype["limitType"] == limit
    assert hand.board["RIVER"] == ["9c"]
    assert hand.totalpot == Decimal("10")
    assert hand.totalcollected == Decimal("9.50")
    assert hand.rake == Decimal("0.50")
    assert hand.shown == {"Aster", "Beryl"}

    from fpdb_3_legacy.Database import Database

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
    ("posts big blind $1.00", "posts big blind $0.25"),
    ("[2c 4d 7h] [8s]", "[2c 4d 7h] [2c]"),
    ("*** FLOP *** [2c 4d 7h]", "*** FLOP *** [As 4d 7h]"),
    ("*** FLOP *** [2c 4d 7h]", "*** FLOP *** [2c 4d 7h] [8s]"),
    ("Board [2c 4d 7h 8s 9c]", "Board [2c 4d 7h 8s Tc]"),
    ("Total pot $10.00", "Total pot $12.00"),
    ("shows [Ah Ks Qd Jd]", "shows [Ah Ks Qd]"),
    ("shows [Ah Ks Qd Jd]", "shows [As Ks Qd Jd]"),
])
def test_rejects_inconsistent_omaha_evidence(tmp_path, before, after):
    parser = Phenom(make_legacy_config(tmp_path), in_path="unused.txt", autostart=False)
    with pytest.raises(FpdbHandPartial):
        parser.processHand(history().replace(before, after))


def test_omaha_extra_live_blind_requires_check_before_raise(tmp_path):
    parser = Phenom(make_legacy_config(tmp_path), in_path="unused.txt", autostart=False)
    text = history().replace("*** HOLE CARDS ***", "Cedar: posts big blind $1.00\n*** HOLE CARDS ***")
    text = text.replace("Aster: raises", "Cedar: checks\nAster: raises")
    assert parser.determineGameType(text)["category"] == "omahahi"
    with pytest.raises(FpdbHandPartial):
        parser.determineGameType(text.replace("Cedar: checks\n", "").replace(
            "Beryl: calls $2.00", "Beryl: calls $2.00\nCedar: checks"))
