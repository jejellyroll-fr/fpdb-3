"""PokerTracker exports can place consecutive hands without triple newlines."""

import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]

HAND = """GAME #9149549605 Version:26.7.1.25 Uncalled:Y Omaha PL €0.01/€0.02 2026-11-01 21:55:45/GMT
Table Info: Size: 6, Blinds: 0.01/0.02
Table Oslo, 560234179
Seat 1: alice (€2.00 in chips)
Seat 5: bob (€6.07 in chips)  DEALER
bob: Post SB €0.01
alice: Post BB €0.02
*** HOLE CARDS ***
Dealt to alice [C9 H5 H9 S9]
bob: Fold
*** SUMMARY ***
Total pot €0.03 Rake €0.00
alice: wins €0.03
"""


@pytest.mark.parametrize("separator", ["\n", "\n\n", "\n\n\n"])
def test_consecutive_exported_hands_are_all_parsed(tmp_path, separator):
    source = tmp_path / "export.txt"
    source.write_text(
        HAND.rstrip("\n") + separator + HAND.replace("9149549605", "9149549606"),
        encoding="utf-8",
    )
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    parser = PokerTracker(config, in_path=str(source), autostart=False)
    parser.start()
    assert parser.numPartial == 0
    assert parser.numErrors == 0
    assert len(parser.processedHands) == 2
    assert {str(hand.handid) for hand in parser.processedHands} == {"9149549605", "9149549606"}


def test_bulk_import_stores_each_exported_hand(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    source = tmp_path / "export.txt"
    source.write_text(HAND + "\n" + HAND.replace("9149549605", "9149549606"), encoding="utf-8")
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
