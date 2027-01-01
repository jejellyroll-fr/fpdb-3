"""Synthetic CoinPoker tournament hands."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.CoinPokerToFpdb import CoinPoker
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial


def tournament(stakes):
    return f"""CoinPoker Hand #92003001: Tournament #123456, ₮5+₮0.50 Synthetic Hold'em No Limit {stakes} - 2026/01/01 12:00:00 UTC
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Alpha (100 in chips)
Seat 2: Beta (100 in chips)
Alpha: posts the ante 1
Beta: posts the ante 1
Alpha: posts small blind 5
Beta: posts big blind 10
*** HOLE CARDS ***
Dealt to Alpha [As Kc]
Alpha: calls 5
Beta: checks
*** FLOP *** [2c 3d 4h]
Alpha: checks
Beta: checks
*** TURN *** [2c 3d 4h] [5s]
Alpha: checks
Beta: checks
*** RIVER *** [2c 3d 4h 5s] [9c]
Alpha: checks
Beta: checks
Alpha collected 22 from pot
*** SUMMARY ***
Total pot 22 | Rake 0
Board [2c 3d 4h 5s 9c]
"""


@pytest.mark.parametrize("stakes", ["(5/10 ante 1 play)", "- Level (5/10 - Ante 1)"])
def test_tournament_header_and_ante(legacy_config, stakes):
    parser = CoinPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(tournament(stakes))
    assert (hand.gametype["type"], hand.gametype["currency"]) == ("tour", "T$")
    assert hand.tourNo == "123456"
    assert (hand.buyin, hand.fee, hand.buyinCurrency) == (500, 50, "USD")
    assert hand.totalpot == Decimal(22)
    assert hand.collectees == {"Alpha": Decimal(22)}
    assert not hand.isCashOut


@pytest.mark.parametrize("summary", ["Total pot 23 | Rake 0", "Total pot 22 | CC 0"])
def test_tournament_rejects_unreconciled_summary(legacy_config, summary):
    parser = CoinPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    source = tournament("(5/10 ante 1 play)").replace("Total pot 22 | Rake 0", summary)
    with pytest.raises(FpdbHandPartial):
        parser.processHand(source)


def table_line_tournament(stakes="5/10/1"):
    return (
        tournament("(5/10 ante 1 play)")
        .replace(
            "Tournament #123456, ₮5+₮0.50 Synthetic Hold'em No Limit (5/10 ante 1 play) -",
            f"NLH ({stakes}) -",
        )
        .replace("Table 'Synthetic'", "Tournament '₮100 Synthetic' '123456'")
        .replace("Total pot 22 | Rake 0", "Total pot 22")
    )


@pytest.mark.parametrize("stakes", ["5/10", "5/10/1"])
def test_tournament_id_on_table_line(legacy_config, stakes):
    parser = CoinPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(table_line_tournament(stakes))
    assert (hand.gametype["type"], hand.gametype["currency"]) == ("tour", "T$")
    assert (hand.tourNo, hand.buttonpos, hand.maxseats) == ("123456", 1, 2)
    assert hand.tourneyName == "₮100 Synthetic"
    assert hand.buyin is None  # The title may describe a guarantee.
    assert hand.totalpot == Decimal(22)
    assert hand.collectees == {"Alpha": Decimal(22)}


@pytest.mark.parametrize("summary", ["Total pot 23", "Total pot 22 | CC 0", ""])
def test_table_line_tournament_rejects_bad_summary(legacy_config, summary):
    parser = CoinPoker(legacy_config, in_path="synthetic.txt", autostart=False)
    source = table_line_tournament().replace("Total pot 22", summary)
    with pytest.raises(FpdbHandPartial):
        parser.processHand(source)


@pytest.mark.parametrize("table_line", [False, True])
def test_tournament_bulk_import(tmp_path, table_line):
    import sqlite3
    from pathlib import Path

    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    root = Path(__file__).resolve().parents[1]
    source = tmp_path / "tournament.txt"
    first = table_line_tournament() if table_line else tournament("(5/10 ante 1 play)")
    source.write_text(first + "\n" + first.replace("92003001", "92003002"), encoding="utf-8")
    config = build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        importer.addImportFile(str(source), "CoinPoker")
        assert importer.runImport()[:2] == (2, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "golden.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM Tourneys").fetchone() == (1,)
