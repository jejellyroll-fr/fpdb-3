"""Exercise the coordinator against real imported rows and a clean-import oracle.

The oracle is captured before deliberate corruption. It is test-only and does
not certify a production family rederiver.
"""
import json
import os
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.statistical_repair import SQLiteMaintenanceLock, preview, repair
from tests.helpers.analytics_golden import build_config


class _DisposableServerLock:
    """Test-only lock for the verified, isolated disposable server database."""

    def __init__(self, db, backend):
        self.db = db
        self.backend = backend
        self.held = False

    def __enter__(self):
        cursor = self.db.get_cursor()
        statement = "SELECT pg_try_advisory_lock(91345701)" if self.backend == "postgresql" else (
            "SELECT GET_LOCK('fpdb_disposable_repair_test', 0)"
        )
        cursor.execute(statement)
        if not cursor.fetchone()[0]:
            raise RuntimeError("Disposable test database is already locked")
        self.db.commit()
        self.held = True
        return self

    def assert_held(self, db):
        if db is not self.db or not self.held:
            raise RuntimeError("Disposable test lock is not held")

    def __exit__(self, *_):
        cursor = self.db.get_cursor()
        statement = "SELECT pg_advisory_unlock(91345701)" if self.backend == "postgresql" else (
            "SELECT RELEASE_LOCK('fpdb_disposable_repair_test')"
        )
        cursor.execute(statement)
        self.db.commit()
        self.held = False


def _database(tmp_path, backend, root):
    config = build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    if backend == "sqlite":
        return config, Database(config)
    filename = os.environ.get("FPDB_W2_SQL_CONFIG")
    if not filename:
        pytest.skip("dedicated disposable SQL configuration not supplied")
    servers = json.loads(Path(filename).read_text(encoding="utf-8"))
    if backend not in servers:
        pytest.skip("dedicated disposable SQL server not supplied")
    server = servers[backend]
    if server["host"] != "127.0.0.1" or not server["database"].startswith("fpdb_w2_repair_"):
        pytest.fail("refusing a non-disposable repair database")
    pg = backend == "postgresql"
    params = config.get_db_parameters()
    params.update({
        "db-server": "postgresql" if pg else "mysql",
        "db-backend": Database.PGSQL if pg else Database.MYSQL_INNODB,
        "db-host": server["host"], "db-port": server["port"], "db-user": server["user"],
        "db-password": server["password"], "db-databaseName": server["database"], "db-path": "",
    })
    db = Database(config, autoconnect=False)
    db.connect(backend=Database.PGSQL if pg else Database.MYSQL_INNODB, host=server["host"],
               port=server["port"], database=server["database"], user=server["user"],
               password=server["password"], create=False)
    db.rollback()
    cursor = db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = current_schema()"
                   if pg else "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()")
    if cursor.fetchone()[0]:
        db.disconnect()
        pytest.fail("refusing a nonempty repair database")
    db.rollback()
    db.disconnect()
    return config, Database(config)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql84"])
def test_squeeze_repair_matches_clean_import_rows_and_caches(tmp_path, backend):
    root = Path(__file__).resolve().parents[1]
    config, db = _database(tmp_path, backend, root)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    try:
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] == 78
        def execute(view, statement, params=()):
            target = view.get_cursor()
            target.execute(statement.replace("?", db.sql.query["placeholder"]), params)
            return target

        def players(view):
            return tuple(execute(view,
                "SELECT handId, playerId, street0_SqueezeChance, street0_SqueezeDone, street0VPIChance "
                "FROM HandsPlayers ORDER BY handId, playerId"
            ).fetchall())

        def caches(view):
            return tuple(execute(view, query).fetchall() for query in (
                "SELECT playerId, SUM(street0_SqueezeChance), SUM(street0_SqueezeDone) "
                "FROM HudCache GROUP BY playerId ORDER BY playerId",
                "SELECT playerId, SUM(street0_SqueezeChance), SUM(street0_SqueezeDone) "
                "FROM CardsCache GROUP BY playerId ORDER BY playerId",
                "SELECT playerId, SUM(street0_SqueezeChance), SUM(street0_SqueezeDone) "
                "FROM PositionsCache GROUP BY playerId ORDER BY playerId",
            ))

        clean_players = players(db)
        clean_caches = caches(db)
        hand, player, _, _, _ = next(row for row in clean_players if row[2:] == (1, 0, 1))
        execute(db,
            "UPDATE HandsPlayers SET street0_SqueezeChance = ? WHERE handId = ? AND playerId = ?", (False, hand, player)
        )
        db.commit()
        assert players(db) != clean_players

        def assess(view, hand_id, _rule):
            rows = execute(view,
                "SELECT handId, playerId, street0_SqueezeChance, street0_SqueezeDone, street0VPIChance "
                "FROM HandsPlayers WHERE handId = ? ORDER BY playerId", (hand_id,)
            ).fetchall()
            return "unchanged" if tuple(rows) == tuple(r for r in clean_players if r[0] == hand_id) else "repairable"

        def apply(view, hand_id, _rule):
            for h, p, c, d, _ in clean_players:
                if h == hand_id:
                    execute(view,
                        "UPDATE HandsPlayers SET street0_SqueezeChance = ?, street0_SqueezeDone = ? "
                        "WHERE handId = ? AND playerId = ?", (bool(c), bool(d), h, p)
                    )

        def rebuild(view):
            view.rebuild_hand_caches(commit=False)

        options = dict(
            assess=assess, apply=apply, rebuild_caches=rebuild,
            verify=lambda view, h, rule: assess(view, h, rule) == "unchanged",
            verify_caches=lambda view: caches(view) == clean_caches,
            maintenance_lock=SQLiteMaintenanceLock(db) if backend == "sqlite" else _DisposableServerLock(db, backend),
            backup_reference="in-memory-test-oracle",
            verify_backup=lambda ref: ref == "in-memory-test-oracle", confirmed=True,
        )
        plan = preview(db, ["squeeze"], assess=assess)
        assert repair(db, plan, **options) == (("squeeze", hand),)
        assert players(db) == clean_players
        assert caches(db) == clean_caches
        assert not repair(db, preview(db, ["squeeze"], assess=assess), **options)
    finally:
        try:
            if backend != "sqlite":
                db.rollback()
                db.drop_tables()
                db.commit()
        finally:
            importer.close()
            db.disconnect()
