"""Winamax tournament header identity, including generated whitespace variants (#1590)."""

import re
import sqlite3
import sys
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.WinamaxToFpdb import Winamax

ROOT = Path(__file__).resolve().parents[1]
TABLE_SOURCE = re.compile(r"(?m)^Table: '(?P<name>.+?)\((?P<tour>\d+)\)(?P<space>[ \t]*)#(?P<table>\d+)'[^\r\n]*")


class Config:
    def get_import_parameters(self):
        return {"saveActions": True, "callFpdbHud": False, "cacheSessions": False, "publicDB": False}

    def get_site_id(self, _site):
        return 15


def source_blocks():
    paths = sorted((ROOT / "regression-test-files").glob("*/Winamax/**/*"))
    paths += sorted((ROOT / "tests/fixtures/hands/winamax").glob("*.txt"))
    for path in paths:
        if not path.is_file() or path.suffix not in (".txt", ".Sample"):
            continue
        try:
            text = path.read_text(encoding="utf8")
        except UnicodeDecodeError:
            text = path.read_text(encoding="cp1252")
        for index, block in enumerate(re.split(r"(?m)(?=^Winamax Poker - )", text)):
            if block.startswith("Winamax Poker - Tournament ") and (table := TABLE_SOURCE.search(block)):
                yield f"{path.name}:{index}", block, table


SOURCES = list(source_blocks())


def variant(block, table, whitespace):
    start, end = table.span("space")
    return block[:start] + whitespace + block[end:]


def test_source_inventory():
    # 57 regression-file blocks and 9 Expresso fixture blocks. Variants below are synthetic.
    assert len(SOURCES) == 66


@pytest.mark.parametrize("whitespace", ["", " ", "   ", "\t"])
@pytest.mark.parametrize("_label,block,table", SOURCES, ids=[s[0] for s in SOURCES])
def test_tournament_identity(_label, block, table, whitespace):
    parser = Winamax(Config())
    text = variant(block, table, whitespace)
    match = parser.re_hand_info.search(text)
    assert match is not None
    assert match["TABLE"] == table["name"]
    assert match["TOURNO"] == table["tour"]
    assert match["TABLENO"] == table["table"]
    hand = SimpleNamespace(handText=text, gametype=parser.determineGameType(text), tourNo=None)
    parser.readHandInfo(hand)
    parser.readButton(hand)
    assert hand.tourNo == table["tour"]
    assert hand.tablename == table["table"]
    assert hand.buttonpos == int(re.search(r"Seat #?(\d+) is the button", text)[1])


@pytest.mark.parametrize("number", ["0", "001"])
def test_preserves_padded_table_number(number):
    _, text, table = next(s for s in SOURCES if s[1].startswith("Winamax Poker - Tournament"))
    text = text[:table.start("table")] + number + text[table.end("table"):]
    parser = Winamax(Config())
    hand = SimpleNamespace(handText=text, gametype=parser.determineGameType(text), tourNo=None)
    parser.readHandInfo(hand)
    assert hand.tablename == number


def test_preserves_padded_tournament_identifier_in_parser():
    _, text, table = SOURCES[0]
    text = text[:table.start("tour")] + "00123" + text[table.end("tour"):]
    parser = Winamax(Config())
    hand = SimpleNamespace(handText=text, gametype=parser.determineGameType(text), tourNo=None)
    parser.readHandInfo(hand)
    assert hand.tourNo == "00123"
    assert hand.tablename == table["table"]


@pytest.mark.parametrize("suffix", ["", "(123)", "(123)#", "(123)#bad", "(123)#4bad", "(123)\n#4", "()#4"])
def test_malformed_tournament_identifier_is_rejected(suffix):
    _, text, table = SOURCES[0]
    text = text[:table.start()] + f"Table: 'Example{suffix}' 10-max (real money) Seat #2 is the button" + text[table.end():]
    parser = Winamax(Config())
    with pytest.raises(FpdbParseError):
        hand = SimpleNamespace(handText=text, gametype=parser.determineGameType(text), tourNo=None)
        parser.readHandInfo(hand)


def test_cash_table_name_is_unchanged():
    text = (ROOT / "tests/fixtures/hands/winamax/nlhe_cash.txt").read_text(encoding="utf8")
    parser = Winamax(Config())
    hand = SimpleNamespace(handText=text, gametype=parser.determineGameType(text), tourNo=None)
    parser.readHandInfo(hand)
    assert hand.tablename == "SHORT TRACK 20 € 06"
    assert hand.tourNo is None


@pytest.mark.parametrize("_label,text,table", SOURCES, ids=[s[0] for s in SOURCES])
def test_sql_identity_hud_and_duplicate_import(importer, fresh_db, legacy_config, tmp_path, monkeypatch, _label, text, table):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text(variant(text, table, ""), encoding="utf8")
    second.write_text(variant(text, table, " "), encoding="utf8")
    assert importer.addImportFile(str(first))
    assert importer.runImport()[:5] == (1, 0, 0, 0, 0)
    with sqlite3.connect(fresh_db.database) as connection:
        rows = connection.execute(
            """SELECT h.siteHandNo, h.tableName, t.siteTourneyNo
               FROM Hands h JOIN Tourneys t ON t.id = h.tourneyId"""
        ).fetchall()
    assert len(rows) == 1
    _, table_name, tour_no = rows[0]
    assert (table_name, str(tour_no)) == (f"{table['tour']} {table['table']}", table["tour"])
    title = f"Winamax Poker - Tournament {table['name']}({table['tour']})(#{table['table']})"
    other_title = f"Winamax Poker - Tournament {table['name']}({table['tour']})(#{int(table['table']) + 1})"
    geometry = SimpleNamespace(x=0, y=0, width=800, height=600)
    windows = [
        SimpleNamespace(window_id=1, title=other_title, geometry=geometry, process_name="Winamax"),
        SimpleNamespace(window_id=2, title=title, geometry=geometry, process_name="Winamax"),
    ]

    class Detector:
        def find_tables(self, pattern):
            return [window for window in windows if re.search(pattern, window.title)]

        def is_window_visible(self, number):
            return number == 2

        def get_window_geometry(self, _number):
            return geometry

        def get_window_title(self, number):
            return windows[number - 1].title

    module_name = "OSXTables" if sys.platform == "darwin" else "WinTables" if sys.platform == "win32" else "XTables"
    module = import_module(f"fpdb_3_legacy.{module_name}")
    monkeypatch.setattr(module, "get_table_detector", Detector)
    monkeypatch.setattr("fpdb_3_legacy.TableWindow.sleep", lambda _seconds: None)
    window = module.Table(legacy_config, "Winamax", table_name=table["name"], tournament=str(tour_no), table_number=table["table"])
    assert (window.number, window.title, window.table) == (2, title, int(table["table"]))
    assert importer.addImportFile(str(second))
    assert importer.runImport()[:5] == (0, 1, 0, 0, 0)
    with sqlite3.connect(fresh_db.database) as connection:
        assert connection.execute(
            """SELECT h.siteHandNo, h.tableName, t.siteTourneyNo
               FROM Hands h JOIN Tourneys t ON t.id = h.tourneyId"""
        ).fetchall() == rows
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone() == (1,)
        assert connection.execute("SELECT COUNT(*) FROM Tourneys").fetchone() == (1,)
