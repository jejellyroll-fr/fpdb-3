"""PokerTracker tournament table labels and satellite tickets."""

import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker

ROOT = Path(__file__).resolve().parents[1]

HAND = """GAME #900000000101 Version:26.7.1.25 Uncalled:Y Texas Hold'em NL Tournament 2026-01-01 12:00:00/GMT
Table Synthetic, 900000000100, {table} (Tournament: Synthetic Buy-In: {buyin})
Seat 1: Alpha (1000 in chips)  DEALER
Seat 2: Beta (1000 in chips)
Alpha: Post SB 10
Beta: Post BB 20
*** HOLE CARDS ***
Alpha: Fold
*** SUMMARY ***
Total pot 30 Rake 0
Beta: wins 30
"""


@pytest.mark.parametrize("table", ["1", "1-E9"])
def test_tournament_table_suffix_preserves_tournament_id(table):
    parser = PokerTracker(Config(file=str(ROOT / "HUD_config.xml.example")),
                          in_path="synthetic.txt", sitename="iPoker", autostart=False)
    hand = parser.processHand(HAND.format(table=table, buyin="€10 + €2 + €1"))
    assert hand.tourNo == "900000000100"
    assert hand.buyinCurrency == "EUR"
    assert (hand.buyin, hand.koBounty, hand.fee) == (1200, 200, 100)


def test_network_table_id_before_tournament_id():
    parser = PokerTracker(Config(file=str(ROOT / "HUD_config.xml.example")),
                          in_path="synthetic.txt", sitename="iPoker", autostart=False)
    text = HAND.format(table="1", buyin="€10 + €2 + €1").replace(
        "900000000100, 1", "900000000099, 900000000100"
    )
    assert parser.processHand(text).tourNo == "900000000100"


def test_satellite_ticket_does_not_become_a_cash_buyin():
    parser = PokerTracker(Config(file=str(ROOT / "HUD_config.xml.example")),
                          in_path="synthetic.txt", sitename="iPoker", autostart=False)
    hand = parser.processHand(HAND.format(table="1", buyin="Satellite+S5"))
    assert hand.tourNo == "900000000100"
    assert hand.isSatellite
    assert hand.buyinCurrency == "NA"
    assert hand.buyin is None
    assert hand.fee is None


def test_bulk_import_preserves_tournament_numbers_and_unknown_ticket_cost(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    source = tmp_path / "synthetic.txt"
    first = HAND.format(table="1-E9", buyin="€10 + €2 + €1")
    second = HAND.format(table="2", buyin="Satellite+S5").replace(
        "900000000101", "900000000103"
    ).replace("900000000100", "900000000102")
    source.write_text(first + "\n" + second, encoding="utf-8")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        importer.addImportFile(str(source), "PokerTracker")
        assert importer.runImport()[:5] == (2, 0, 0, 0, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "golden.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (2,)
        assert connection.execute(
            "SELECT siteTourneyNo FROM Tourneys ORDER BY siteTourneyNo"
        ).fetchall() == [(900000000100,), (900000000102,)]
        assert connection.execute(
            "SELECT tt.currency, tt.buyIn, tt.fee FROM Tourneys t "
            "JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId ORDER BY t.siteTourneyNo"
        ).fetchall() == [("EUR", 1200, 100), ("NA", None, None)]
