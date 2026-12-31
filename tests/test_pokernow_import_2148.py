"""Offline CSV import, duplicate handling and SQLite reload."""

import csv
from pathlib import Path
from shutil import copyfile

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer, is_valid_import_file
from fpdb_3_legacy.parser_registry import get_parser_class
from fpdb_3_legacy.PokerNowToFpdb import PokerNow

TEMPLATE = Path(__file__).resolve().parents[1] / "fpdb_3_legacy" / "HUD_config.xml.example"
ENTRIES = [
    '-- starting hand #1 (id: hand1) (No Limit Texas Hold\'em) (dealer: "Alpha") --',
    'Player stacks: #1 "Alpha @ a" (10) | #2 "Beta @ b" (20)',
    '"Alpha @ a" posts a small blind of 1', '"Beta @ b" posts a big blind of 2',
    '"Alpha @ a" folds', 'Uncalled bet of 1 returned to "Beta @ b"',
    '"Beta @ b" collected 2 from pot', "-- ending hand #1 --",
]


def config_for(tmp_path):
    path = tmp_path / "config.xml"
    copyfile(TEMPLATE, path)
    config = Config(file=str(path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": Database.SQLITE,
                   "db-databaseName": str(tmp_path / "test.sqlite3"), "db-path": ""})
    config.get_db_parameters = lambda: params
    return config


def write_csv(path, reverse=False):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["entry", "at", "order"])
        rows = [(entry, "2026-01-15T21:00:00Z", index) for index, entry in enumerate(ENTRIES)]
        writer.writerows(reversed(rows) if reverse else rows)


def test_registered_import_round_trip_and_reordered_duplicate(tmp_path):
    config = config_for(tmp_path)
    assert config.get_site_id("PokerNow") == 168
    assert get_parser_class("PokerNow") is PokerNow
    db = Database(config)
    try:
        db.recreate_tables()
        path = tmp_path / "poker_now_log_pgl-session1.csv"
        assert is_valid_import_file(str(path))
        write_csv(path)
        imp = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        imp.database = db
        imp.setCallHud(False)
        assert imp.addImportFile(str(path), "auto")
        result = imp.runImport()
        assert result[0] == 1 and result[2:5] == (0, 0, 0), (result, imp.import_issues)
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(*), SUM(totalProfit) FROM HandsPlayers")
        assert tuple(cursor.fetchone()) == (2, 0)
        cursor.execute("SELECT currency FROM Gametypes")
        assert cursor.fetchone()[0] == "play"
        write_csv(path, reverse=True)
        second = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        second.database = db
        second.setCallHud(False)
        assert second.addImportFile(str(path), "auto")
        result = second.runImport()
        assert result[0] == 0 and result[1] == 1, (result, second.import_issues)
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT id FROM Hands")
        restored = hand_factory(cursor.fetchone()[0], config, db)
        assert restored is not None
        assert restored.gametype["currency"] == "play"
        restored.calculate_net_collected()
        assert sorted(restored.net_collected.values()) == [-1, 1]
    finally:
        db.disconnect()


def test_renamed_file_requires_explicit_session_and_csv_is_not_misidentified(tmp_path):
    config = config_for(tmp_path)
    path = tmp_path / "renamed.csv"
    write_csv(path)
    converter = PokerNow(config, in_path=str(path), autostart=False)
    assert converter.allHandsAsList() == ["file-error"]
    import pytest

    from fpdb_3_legacy.Exceptions import FpdbParseError
    with pytest.raises(FpdbParseError, match="source session ID"):
        converter.processHand("file-error")
    explicit = PokerNow(config, in_path=str(path), session_key="session", autostart=False)
    assert len(explicit.allHandsAsList()) == 1
    assert not PokerNow.re_identify.search("entry,at,order\nordinary,2026-01-15,1\n")


def test_incomplete_block_does_not_reduce_stored_count(tmp_path):
    config = config_for(tmp_path)
    db = Database(config)
    try:
        db.recreate_tables()
        path = tmp_path / "poker_now_log_pgl-session1.csv"
        write_csv(path)
        with path.open("a", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerow(['-- starting hand #2 (id: hand2) (No Limit Texas Hold\'em) (dead button) --',
                                         "2026-01-15T21:01:00Z", len(ENTRIES)])
        imp = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        imp.database = db
        imp.setCallHud(False)
        assert imp.addImportFile(str(path), "auto")
        result = imp.runImport()
        assert result[0] == 1 and result[2] == 1, (result, imp.import_issues)
    finally:
        db.disconnect()


def import_file(config, db, path):
    imp = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    imp.database = db
    imp.setCallHud(False)
    assert imp.addImportFile(str(path), "auto")
    return imp.runImport()


def test_incremental_and_separate_sessions_keep_scoped_hands(tmp_path):
    config = config_for(tmp_path)
    db = Database(config)
    try:
        db.recreate_tables()
        first = tmp_path / "poker_now_log_pgl-session1.csv"
        write_csv(first)
        assert import_file(config, db, first)[0] == 1
        second_hand = [entry.replace("hand1", "hand2").replace("hand #1", "hand #2") for entry in ENTRIES]
        with first.open("a", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows(
                (entry, "2026-01-15T21:01:00Z", index + len(ENTRIES))
                for index, entry in enumerate(second_hand)
            )
        result = import_file(config, db, first)
        assert result[:2] == (1, 1)
        other = tmp_path / "poker_now_log_pgl-session2.csv"
        write_csv(other, reverse=True)
        assert import_file(config, db, other)[0] == 1
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 3
        cursor.execute("SELECT COUNT(*) FROM Players")
        assert cursor.fetchone()[0] == 4
    finally:
        db.disconnect()


def test_existing_database_registers_site_and_rejects_id_collision(tmp_path):
    import pytest

    config = config_for(tmp_path)
    db = Database(config)
    try:
        db.recreate_tables()
        cursor = db.get_cursor()
        cursor.execute("SELECT name FROM Sites WHERE id = 166")
        assert cursor.fetchone()[0] == "MPLPoker"
        cursor.execute("DELETE FROM Sites WHERE id = 168")
        db.commit()
        db.ensure_sites_rows()
        cursor.execute("SELECT name FROM Sites WHERE id = 168")
        assert cursor.fetchone()[0] == "PokerNow"
        cursor.execute("UPDATE Sites SET name = 'Other' WHERE id = 168")
        db.commit()
        with pytest.raises(ValueError, match="already assigned"):
            db.ensure_sites_rows()
    finally:
        db.disconnect()


def test_quoted_header_and_file_error_accounting(tmp_path):
    config = config_for(tmp_path)
    db = Database(config)
    try:
        db.recreate_tables()
        valid = tmp_path / "poker_now_log_pgl-session1.csv"
        write_csv(valid)
        with valid.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        with valid.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream, quoting=csv.QUOTE_ALL).writerows(rows)
        assert PokerNow.re_identify.search(valid.read_text())
        renamed = tmp_path / "renamed.csv"
        renamed.write_bytes(valid.read_bytes())
        assert import_file(config, db, renamed)[:5] == (0, 0, 0, 0, 1)
        assert import_file(config, db, valid)[:3] == (1, 0, 0)
    finally:
        db.disconnect()
