"""WPN exports may contain blank lines inside one hand."""

import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]

HAND = """Hand #900000000041 - Holdem (No Limit) - $0.02/$0.04 - 2026/01/01 12:00:00 UTC
Sample 6-max Seat #1 is the button
Seat 1: Alpha ($10.00)
Seat 2: Gamma ($10.00)
Seat 3: Beta ($10.00)
Gamma posts the small blind $0.02
Beta posts the big blind $0.04

*** HOLE CARDS ***
Alpha raises $0.08 to $0.12
Gamma folds
Beta folds
Uncalled bet ($0.08) returned to Alpha
Alpha collected $0.10 from main pot
*** SUMMARY ***
Total pot $0.10 | Rake $0.00
Seat 1: Alpha did not show and won $0.10
Seat 2: Gamma (small blind) folded on the Pre-Flop
Seat 3: Beta (big blind) folded on the Pre-Flop
"""


@pytest.mark.parametrize("separator", ["\n", "\n\n", "\n \n"])
@pytest.mark.parametrize("preamble", ["", "WPN export\n\n"])
def test_internal_blank_lines_do_not_create_partial_hands(tmp_path, separator, preamble):
    source = tmp_path / "synthetic.txt"
    source.write_text(
        preamble + HAND.rstrip("\n") + separator + HAND.replace("900000000041", "900000000042"),
        encoding="utf-8",
    )
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    parser = Winning(config, in_path=str(source), autostart=False)
    chunks = parser.allHandsAsList()
    assert len(chunks) == 2
    assert all("*** SUMMARY ***" in chunk for chunk in chunks)
    parser = Winning(config, in_path=str(source), autostart=False)
    parser.start()
    assert parser.numPartial == 0
    assert parser.numErrors == 0
    assert len(parser.processedHands) == 2


def test_bulk_import_stores_both_hands_with_internal_blank_lines(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    source = tmp_path / "synthetic.txt"
    source.write_text(HAND + "\n" + HAND.replace("900000000041", "900000000042"), encoding="utf-8")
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
