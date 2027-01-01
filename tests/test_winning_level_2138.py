"""Explicit tournament levels belong to individual hands, including after reload."""

import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.analytics_golden import build_config
from tests.test_winning_p0_settlement import OMAHA

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_level_per_hand_survives_reimport_and_new_connection(tmp_path, backend):
    assert backend in {"sqlite", "postgresql", "mariadb", "mysql"}
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-level-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        sources = [
            OMAHA,
            OMAHA.replace("9000002138", "9000002139").replace("Level 6 ", "Level VII "),
        ]
        for index, source in enumerate(sources):
            parsed = Winning(config=config, in_path="synthetic.txt", autostart=False).processHand(source)
            assert parsed.level == ("6", "VII")[index]
            (tmp_path / f"hand-{index}.txt").write_text(source, encoding="utf-8")
        for index, expected in ((0, (1, 0)), (1, (1, 0)), (1, (0, 1)), (0, (0, 1))):
            importer = Importer(None, {"testData": False, "threads": 1}, config)
            importer.database.disconnect()
            importer.database = db
            assert importer.addImportFile(str(tmp_path / f"hand-{index}.txt"))
            assert importer.runImport()[:2] == expected
        cursor = db.get_cursor()
        cursor.execute("SELECT id, tourneyLevel FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        assert [row[1] for row in rows] == ["6", "VII"]
        fresh = Database(config)
        stack.callback(fresh.disconnect)
        for hand_id, level in rows:
            hand = hand_factory(hand_id, config, fresh)
            assert hand is not None
            hand.assembleHand()
            assert hand.level == level
            assert hand._level_game_line_segment() == f"Level {level} "
        if backend == "sqlite":
            # A separate interpreter reads the same disposable database.
            code = """
import sys
from pathlib import Path
from tests.helpers.analytics_golden import build_config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
config = build_config(Path(sys.argv[1]), config_file=sys.argv[2])
db = Database(config)
try:
    assert [hand_factory(int(i), config, db).level for i in sys.argv[3:]] == ["6", "VII"]
finally:
    db.disconnect()
"""
            subprocess.run([sys.executable, "-c", code, str(tmp_path), str(ROOT / "HUD_config.xml.example"),
                            *(str(row[0]) for row in rows)], check=True)
        placeholder = db.sql.query["placeholder"]
        cursor.execute(f"UPDATE Hands SET tourneyLevel=NULL WHERE id={placeholder}", (rows[0][0],))
        db.commit()
        assert hand_factory(rows[0][0], config, fresh).level is None


@pytest.mark.parametrize("backend", ENGINES)
def test_legacy_level_migration_is_nullable_and_idempotent(tmp_path, backend):
    assert backend in {"sqlite", "postgresql", "mariadb", "mysql"}
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-level-migrate-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        cursor = db.get_cursor()
        assert "tourneylevel" in {name.lower() for name in db._get_table_columns("Hands")}
        cursor.execute("ALTER TABLE Hands DROP COLUMN tourneyLevel")
        db.commit()
        assert "tourneylevel" not in {name.lower() for name in db._get_table_columns("Hands")}
        source = tmp_path / "legacy.txt"
        source.write_text(OMAHA, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = db
        # The old schema cannot accept a new import with this version of FPDB.
        # Seed the old row directly from a previously created hand instead.
        db.ensure_hands_columns()
        importer.addImportFile(str(source))
        assert importer.runImport()[:2] == (1, 0)
        cursor.execute("SELECT id, siteHandNo, finalPot FROM Hands")
        before = cursor.fetchall()
        assert len(before) == 1
        cursor.execute("ALTER TABLE Hands DROP COLUMN tourneyLevel")
        db.commit()

        original_get_cursor = db.get_cursor
        attempted = []

        class FaultCursor:
            def __init__(self):
                self.cursor = original_get_cursor()

            def __getattr__(self, name):
                return getattr(self.cursor, name)

            def execute(self, query, *args):
                if query.startswith("ALTER TABLE Hands ADD COLUMN tourneyLevel"):
                    attempted.append(query)
                    # Exercise the backend's real SQL error and rollback path.
                    return self.cursor.execute("ALTER TABLE Hands ADD COLUMN")
                return self.cursor.execute(query, *args)

        db.get_cursor = FaultCursor
        try:
            db.ensure_hands_columns()
        finally:
            db.get_cursor = original_get_cursor
        assert len(attempted) == 1
        assert "tourneylevel" not in {name.lower() for name in db._get_table_columns("Hands")}
        db.ensure_hands_columns()
        db.ensure_hands_columns()
        assert "tourneylevel" in {name.lower() for name in db._get_table_columns("Hands")}
        cursor = db.get_cursor()
        cursor.execute("SELECT id, siteHandNo, finalPot, tourneyLevel FROM Hands")
        assert list(cursor.fetchall()) == [(*before[0], None)]
        assert_level_column_type(cursor, backend)



def assert_level_column_type(cursor, backend):
    if backend == "sqlite":
        cursor.execute("PRAGMA table_info(Hands)")
        columns = {row[1]: row for row in cursor.fetchall()}
        assert columns["tourneyLevel"][2].upper() == "TEXT"
        assert columns["tourneyLevel"][3] == 0
    elif backend == "postgresql":
        cursor.execute("SELECT data_type, is_nullable FROM information_schema.columns "
                       "WHERE table_schema=current_schema() AND lower(table_name)='hands' "
                       "AND lower(column_name)='tourneylevel'")
        assert cursor.fetchone() == ("text", "YES")
    else:
        cursor.execute("SELECT DATA_TYPE, IS_NULLABLE FROM information_schema.COLUMNS "
                       "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='Hands' AND COLUMN_NAME='tourneyLevel'")
        assert cursor.fetchone() == ("text", "YES")

def test_missing_level_and_cash_are_not_inferred(tmp_path):
    from tests.test_winning_p0_settlement import FEE

    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    parser = Winning(config=config, in_path="synthetic.txt", autostart=False)
    for source in (OMAHA.replace("Level 6 ", ""), FEE):
        hand = parser.processHand(source)
        assert hand.level is None
        assert hand._level_game_line_segment() == ""
