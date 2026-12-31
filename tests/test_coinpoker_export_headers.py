"""CoinPoker exports can use long game names and internal blank lines."""

import re
import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.CoinPokerToFpdb import CoinPoker
from fpdb_3_legacy.Configuration import Config
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "regression-test-files" / "cash" / "CoinPoker" / "Flop"


def _export(filename: str, short_name: str, long_name: str) -> str:
    text = (FIXTURES / filename).read_text(encoding="utf-8-sig")
    text = text.replace(f": {short_name} ", f": {long_name} ")
    text = re.sub(
        r"^(CoinPoker Hand #\d+: [^\n(]+)(\([^)\n]+\)) ",
        lambda match: f"{match[1]}{match[2][:-1]} USD) - ",
        text,
        flags=re.MULTILINE,
    )
    return text.replace("*** HOLE CARDS ***", "\n*** HOLE CARDS ***")


@pytest.mark.parametrize(
    ("filename", "short_name", "long_name", "category", "limit", "count"),
    [
        ("NLHE-6max-USD-0.01-0.02-202607.txt", "NLH", "Hold'em No Limit", "holdem", "nl", 2),
        ("PLO-6max-USD-0.01-0.02-202607.txt", "PLO 4", "Omaha Pot Limit", "omahahi", "pl", 4),
        ("PLO5-6max-USD-0.01-0.02-202607.txt", "PLO 5", "5 Card Omaha Pot Limit", "5_omahahi", "pl", 2),
    ],
)
def test_long_game_headers_and_internal_blank_lines(tmp_path, filename, short_name, long_name, category, limit, count):
    source = tmp_path / "export.txt"
    source.write_text(_export(filename, short_name, long_name), encoding="utf-8")
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    parser = CoinPoker(config, in_path=str(source), autostart=False)
    parser.start()
    assert parser.numPartial == 0
    assert parser.numErrors == 0
    assert len(parser.processedHands) == count
    assert all((h.gametype["category"], h.gametype["limitType"]) == (category, limit) for h in parser.processedHands)


def test_bulk_import_stores_long_header_hands(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    source = tmp_path / "export.txt"
    source.write_text(_export("NLHE-6max-USD-0.01-0.02-202607.txt", "NLH", "Hold'em No Limit"), encoding="utf-8")
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.setMode("bulk")
        importer.addImportFile(str(source), "CoinPoker")
        assert importer.runImport()[:5] == (2, 0, 0, 0, 0)
    finally:
        importer.close()
    with sqlite3.connect(tmp_path / "golden.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (2,)
