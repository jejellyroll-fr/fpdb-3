"""Paired synthetic decisions through import, persistence and cache rebuild.

Server databases must be explicitly supplied as empty, disposable fpdb_w2_ databases.
"""

import json
import os
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]
FIELDS = (
    "street0AggrChance",
    "street0Aggr",
    "street0_FoldTo3BChance",
    "street0_FoldTo3BDone",
    "street0_4BChance",
    "street0_4BDone",
)


def _history(number, stack):
    all_in = " and is all-in" if stack == 1 else ""
    return f"""PokerStars Game #{number}: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic Wave 2' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: folds
Big: raises $0.70 to $1{all_in}
Btn: folds
Uncalled bet ($0.70) returned to Big
Big collected $0.65 from pot
*** SUMMARY ***
Total pot $0.65 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.65)
"""


def _config(tmp_path, backend):
    config = golden.build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    params = config.get_db_parameters()
    if backend != "sqlite":
        filename = os.environ.get("FPDB_W2_SQL_CONFIG")
        if not filename:
            pytest.skip("dedicated server configuration not supplied")
        servers = json.loads(Path(filename).read_text(encoding="utf-8"))
        if backend not in servers:
            pytest.skip(f"dedicated {backend} server not supplied")
        server = servers[backend]
        if not server["database"].startswith("fpdb_w2_") or server["host"] != "127.0.0.1":
            pytest.fail("refusing a non-campaign database")
        pg = backend == "postgresql"
        params.update(
            {
                "db-server": "postgresql" if pg else "mysql",
                "db-backend": Database.PGSQL if pg else Database.MYSQL_INNODB,
                "db-host": server["host"],
                "db-port": server["port"],
                "db-user": server["user"],
                "db-password": server["password"],
                "db-databaseName": server["database"],
                "db-path": "",
            }
        )
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings
    return config


def _open(config, backend):
    if backend == "sqlite":
        if Path(config.get_db_parameters()["db-databaseName"]).exists():
            pytest.fail("refusing an existing SQLite database")
        db = Database(config)
        db.recreate_tables()
        return db
    p = config.get_db_parameters()
    db = Database(config, autoconnect=False)
    try:
        db.connect(
            backend=p["db-backend"],
            host=p["db-host"],
            port=p["db-port"],
            database=p["db-databaseName"],
            user=p["db-user"],
            password=p["db-password"],
            create=False,
        )
        db.rollback()
        cursor = db.get_cursor()
        query = (
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = current_schema()"
            if backend == "postgresql"
            else "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
        )
        cursor.execute(query)
        count = cursor.fetchone()[0]
        if count:
            pytest.fail("refusing a nonempty server database")
        db.create_tables()
        db.createAllIndexes()
        db.commit()
        from fpdb_3_legacy import analytics_lifecycle

        analytics_lifecycle.bootstrap_meta(db)
    finally:
        db.disconnect()
    return Database(config)


def _import(db, config, path):
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), "PokerStars")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


def _verify(db):
    cursor = db.get_cursor()
    cursor.execute("SELECT h.siteHandNo, hp.street0AggrChance, hp.street0Aggr, hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone, hp.street0_4BChance, hp.street0_4BDone FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId JOIN Players p ON p.id = hp.playerId WHERE p.name = 'Btn' ORDER BY h.siteHandNo")
    rows = cursor.fetchall()
    assert [tuple(int(v) for v in row[1:]) for row in rows] == [(1, 1, 1, 1, 0, 0), (1, 1, 1, 1, 1, 0)]
    for query in ("SELECT SUM(c.street0AggrChance), SUM(c.street0Aggr), SUM(c.street0_FoldTo3BChance), SUM(c.street0_FoldTo3BDone), SUM(c.street0_4BChance), SUM(c.street0_4BDone) FROM HudCache c JOIN Players p ON p.id = c.playerId WHERE p.name = 'Btn'", "SELECT SUM(c.street0AggrChance), SUM(c.street0Aggr), SUM(c.street0_FoldTo3BChance), SUM(c.street0_FoldTo3BDone), SUM(c.street0_4BChance), SUM(c.street0_4BDone) FROM PositionsCache c JOIN Players p ON p.id = c.playerId WHERE p.name = 'Btn'"):
        cursor.execute(query)
        row = cursor.fetchone()
        assert tuple(int(v) for v in row) == (2, 2, 2, 2, 1, 0)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql84", "mariadb"])
def test_paired_decisions_survive_import_duplicate_rebuild_and_reconnect(tmp_path, backend):
    config = _config(tmp_path, backend)
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text(_history("99000000005", 1), encoding="utf-8")
    second.write_text(_history("99000000015", 10), encoding="utf-8")
    db = _open(config, backend)
    try:
        assert _import(db, config, first)[0] == 1
        assert _import(db, config, second)[0] == 1
        _verify(db)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes(first.read_bytes())
        assert _import(db, config, duplicate)[1] == 1
        _verify(db)
        for table in ("HudCache", "PositionsCache"):
            db.rebuild_cache(None, None, table)
        _verify(db)
    finally:
        db.disconnect()
    db = Database(config)
    try:
        _verify(db)
    finally:
        db.disconnect()
