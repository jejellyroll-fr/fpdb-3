"""Synthetic WPN tournament headers with descriptions and padded limits."""

import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]

HAND = """Game Hand #9000000501 - Tournament #9000000500 - Holdem ( No Limit ) - Level 1 (10.00/20.00) - 2026/01/01 12:00:00 UTC
Table '1' 3-max Seat #3 is the button
Seat 1: Alpha (300.00)
Seat 2: Beta (300.00)
Seat 3: Gamma (300.00)
Alpha posts the small blind 10.00
Beta posts the big blind 20.00
*** HOLE CARDS ***
Dealt to Gamma [7d Jd]
Gamma raises 40.00 to 40.00
Alpha folds
Beta folds
Uncalled bet (20.00) returned to Gamma
Gamma does not show
*** SUMMARY ***
Total pot 50.00
Seat 3: Gamma did not show and won 50.00
"""


@pytest.mark.parametrize("prefix", ["", "$12.50 GTD ", "$12.50 Festival - 100 GTD "])
@pytest.mark.parametrize("limit", ["No Limit", " No Limit ", "\tNo Limit\t"])
def test_tournament_header_variants(prefix, limit):
    parser = Winning(Config(file=str(ROOT / "HUD_config.xml.example")),
                     in_path="synthetic", sitename="Americas Cardroom", autostart=False)
    text = HAND.replace("Tournament #", prefix + "Tournament #").replace(" No Limit ", limit)
    hand = parser.processHand(text)
    assert hand.tourNo == "9000000500"
    assert hand.gametype["limitType"] == "nl"
    assert hand.gametype["sb"] == "10.00"
    assert hand.gametype["bb"] == "20.00"
    assert hand.tablename == "9000000500 1"
    # Source posts 10 + 20, raise to 40, and return 20.
    assert hand.totalpot == hand.totalcollected == 10 + 20 + 40 - 20
    if prefix:
        assert hand.buyinCurrency == "NA"
        assert hand.buyin is None
        assert hand.fee is None


def test_new_header_takes_precedence_over_legacy_marker():
    parser = Winning(Config(file=str(ROOT / "HUD_config.xml.example")),
                     in_path="synthetic", autostart=False)
    gametype = parser.determineGameType(HAND + "Game ID: 12345\n")
    assert parser.version == 2
    assert gametype["limitType"] == "nl"


def test_unknown_betting_limit_is_rejected():
    parser = Winning(Config(file=str(ROOT / "HUD_config.xml.example")),
                     in_path="synthetic", autostart=False)
    with pytest.raises(FpdbParseError):
        parser.processHand(HAND.replace("No Limit", "Unknown"))


@pytest.mark.parametrize(
    "source",
    [
        HAND.replace("50.00", "30.00"),
        HAND.replace("Total pot 50.00", "Total pot 30.00"),
        HAND.replace("won 50.00", "won 30.00"),
    ],
)
def test_tournament_total_cannot_be_auto_balanced_to_a_conflicting_award(source):
    parser = Winning(Config(file=str(ROOT / "HUD_config.xml.example")),
                     in_path="synthetic", autostart=False)
    with pytest.raises(FpdbHandPartial, match="source total conflicts"):
        parser.processHand(source)


def test_bulk_import_persists_described_tournaments(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    source = tmp_path / "synthetic.txt"
    first = HAND.replace("Tournament #", "$12.50 Festival - 100 GTD Tournament #")
    second = first.replace("9000000501", "9000000502")
    source.write_text(first + "\n" + second, encoding="utf-8")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        importer.addImportFile(str(source), "Winning")
        assert importer.runImport()[:5] == (2, 0, 0, 0, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "golden.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (2,)
