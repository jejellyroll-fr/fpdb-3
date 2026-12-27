"""Exercise the coordinator against real imported rows and a clean-import oracle.

The oracle is captured before deliberate corruption. Replay uses the existing
statistics calculator on actions loaded from the database. This test exercises
the coordinator for squeeze only and does not certify a production rederiver.
Set FPDB_REQUIRE_REPAIR_SQL=1 to require the PostgreSQL and MySQL test servers.
"""
import json
import os
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Hand import hand_factory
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
        if os.environ.get("FPDB_REQUIRE_REPAIR_SQL") == "1":
            pytest.fail("required disposable SQL configuration not supplied")
        pytest.skip("dedicated disposable SQL configuration not supplied")
    servers = json.loads(Path(filename).read_text(encoding="utf-8"))
    if backend not in servers:
        if os.environ.get("FPDB_REQUIRE_REPAIR_SQL") == "1":
            pytest.fail(f"required disposable {backend} server not supplied")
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


def _execute(view, statement, params=()):
    cursor = view.get_cursor()
    # Statements are fixed test queries. Only the driver placeholder changes.
    cursor.execute(statement.replace("?", view.sql.query["placeholder"]), params)  # nosemgrep
    return cursor


def _squeeze_rows(view, hand_id):
    return tuple(_execute(view,
        "SELECT playerId, street0_SqueezeChance, street0_SqueezeDone FROM HandsPlayers "
        "WHERE handId = ? ORDER BY playerId", (hand_id,)
    ).fetchall())


def _derived_squeeze(db, config, hand_id):
    hand = hand_factory(hand_id, config, db)
    if hand is None:
        raise ValueError("Missing hand source")
    stats = DerivedStats()
    stats.getStats(hand)
    players = _execute(db,
        "SELECT hp.playerId, p.name FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId "
        "WHERE hp.handId = ? ORDER BY hp.playerId", (hand_id,)
    ).fetchall()
    return tuple(
        (player_id, bool(stats.handsplayers[name]["street0_SqueezeChance"]),
         bool(stats.handsplayers[name]["street0_SqueezeDone"]))
        for player_id, name in players
    )


def _cache_rows(view):
    queries = (
        "SELECT gametypeId, playerId, seats, position, tourneyTypeId, styleKey, n, "
        "street0_SqueezeChance, street0_SqueezeDone FROM HudCache "
        "ORDER BY gametypeId, playerId, seats, position, tourneyTypeId, styleKey, n, "
        "street0_SqueezeChance, street0_SqueezeDone",
        "SELECT weekId, monthId, gametypeId, tourneyTypeId, playerId, startCards, n, "
        "street0_SqueezeChance, street0_SqueezeDone FROM CardsCache "
        "ORDER BY weekId, monthId, gametypeId, tourneyTypeId, playerId, startCards, n, "
        "street0_SqueezeChance, street0_SqueezeDone",
        "SELECT weekId, monthId, gametypeId, tourneyTypeId, playerId, seats, maxPosition, position, n, "
        "street0_SqueezeChance, street0_SqueezeDone FROM PositionsCache "
        "ORDER BY weekId, monthId, gametypeId, tourneyTypeId, playerId, seats, maxPosition, position, n, "
        "street0_SqueezeChance, street0_SqueezeDone",
    )
    return tuple(tuple(_execute(view, query).fetchall()) for query in queries)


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
        def players(view):
            return tuple(_execute(view,
                "SELECT handId, playerId, street0_SqueezeChance, street0_SqueezeDone, street0VPIChance "
                "FROM HandsPlayers ORDER BY handId, playerId"
            ).fetchall())

        clean_players = players(db)
        clean_caches = _cache_rows(db)
        hand, player, _, _, _ = next(row for row in clean_players if row[2:] == (1, 0, 1))
        _execute(db,
            "UPDATE HandsPlayers SET street0_SqueezeChance = ? WHERE handId = ? AND playerId = ?", (False, hand, player)
        )
        db.commit()
        assert players(db) != clean_players

        def assess(view, hand_id, _rule):
            return "unchanged" if _squeeze_rows(view, hand_id) == _derived_squeeze(db, config, hand_id) else "repairable"

        def apply(view, hand_id, _rule):
            for player_id, chance, done in _derived_squeeze(view, config, hand_id):
                _execute(view,
                    "UPDATE HandsPlayers SET street0_SqueezeChance = ?, street0_SqueezeDone = ? "
                    "WHERE handId = ? AND playerId = ?", (chance, done, hand_id, player_id)
                )

        def rebuild(view):
            view.rebuild_hand_caches(commit=False)

        options = dict(
            assess=assess, apply=apply, rebuild_caches=rebuild,
            verify=lambda view, h, rule: assess(view, h, rule) == "unchanged",
            verify_caches=lambda view: _cache_rows(view) == clean_caches,
            maintenance_lock=SQLiteMaintenanceLock(db) if backend == "sqlite" else _DisposableServerLock(db, backend),
            backup_reference="in-memory-test-oracle",
            verify_backup=lambda ref: ref == "in-memory-test-oracle", confirmed=True,
        )
        plan = preview(db, ["squeeze"], assess=assess)
        assert repair(db, plan, **options) == (("squeeze", hand),)
        assert players(db) == clean_players
        assert _cache_rows(db) == clean_caches
        before_second_run = players(db), _cache_rows(db)
        assert not repair(db, preview(db, ["squeeze"], assess=assess), **options)
        assert (players(db), _cache_rows(db)) == before_second_run
    finally:
        try:
            if backend != "sqlite":
                db.rollback()
                db.drop_tables()
                db.commit()
        finally:
            importer.close()
            db.disconnect()
