"""PokerStars exports can contain blank lines inside a hand."""

import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]

HAND = """PokerStars Hand #900000000101: Hold'em No Limit ($0.05/$0.10 USD) - 2025/01/01 12:00:00 ET
Table 'Example' 2-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
Alpha: posts small blind $0.05
Beta: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Alpha [As Kd]
Alpha: folds
Uncalled bet ($0.05) returned to Beta
Beta collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0
Seat 1: Alpha (button) (small blind) folded before Flop
Seat 2: Beta (big blind) collected ($0.10)
"""


@pytest.mark.parametrize("separator", ["\n", "\n\n", "\n \n"])
def test_internal_blank_lines_preserve_each_hand(tmp_path, separator):
    source = tmp_path / "export.txt"
    first = HAND.replace("*** HOLE CARDS ***", "\n*** HOLE CARDS ***")
    source.write_text(first + separator + HAND.replace("900000000101", "900000000102"), encoding="utf-8")
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    parser = PokerStars(config, in_path=str(source), autostart=False)
    parser.start()
    assert parser.numPartial == 0
    assert parser.numErrors == 0
    assert {str(hand.handid) for hand in parser.processedHands} == {"900000000101", "900000000102"}


def test_bulk_import_preserves_hands_with_internal_blank_lines(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    source = tmp_path / "export.txt"
    first = HAND.replace("*** HOLE CARDS ***", "\n*** HOLE CARDS ***")
    source.write_text(first + "\n" + HAND.replace("900000000101", "900000000102"), encoding="utf-8")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        importer.addImportFile(str(source), "PokerStars")
        assert importer.runImport()[:5] == (2, 0, 0, 0, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "golden.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (2,)


def test_rmb_stakes_are_read_as_cny(tmp_path):
    source = tmp_path / "export.txt"
    source.write_text(HAND.replace("$", "¥").replace("USD", "RMB"), encoding="utf-8")
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    parser = PokerStars(config, in_path=str(source), autostart=False)
    parser.start()
    assert parser.numErrors == 0
    assert len(parser.processedHands) == 1
    assert parser.processedHands[0].gametype["currency"] == "CNY"


def test_declared_evenbet_generic_headers_split_before_normalization(tmp_path):
    from tests.test_evenbet_2216 import export

    source = tmp_path / "evenbet.txt"
    source.write_text(export("Poker", 9001) + "\n" + export("Poker", 9002), encoding="utf-8")
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    parser = PokerStars(
        config, in_path=str(source), autostart=False,
        source_declaration=SourceDeclaration("BetPlay", SourceKind.NATIVE),
    )
    parser.start()
    assert parser.numPartial == parser.numErrors == 0
    assert {str(hand.handid) for hand in parser.processedHands} == {"9001", "9002"}
    assert all(hand.sitename == "BetPlay" for hand in parser.processedHands)
