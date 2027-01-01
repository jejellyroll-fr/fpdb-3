"""Exercise the real connection before and after schema initialization (#1613)."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_schema import DB_VERSION
from fpdb_3_legacy.external_identity_store import ExternalIdentity, ExternalIdentityStore
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import SERVER_ENGINES, open_disposable_server

ROOT = Path(__file__).resolve().parents[1]
ENGINE = os.environ.get("FPDB_IDENTITY_BOOTSTRAP_ENGINE", "sqlite")


def _catalog(db):
    query = {
        Database.SQLITE: "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'",
        Database.PGSQL: "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname=current_schema()",
        Database.MYSQL_INNODB: "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()",
    }[db.backend]
    cursor = db.get_cursor()
    cursor.execute(query)
    return {str(row[0]).lower() for row in cursor.fetchall()}


def _assert_unready(config):
    # Even a failed or throttled migration would consume the first-connect check.
    with patch.object(Database, "ensure_feature_tables_on_connect", autospec=True) as migrate:
        other = Database(config)
        try:
            assert other.wrongDbVersion, "incompatible version accepted"
            assert not migrate.called, "migration started on incompatible Settings"
            cursor = other.get_cursor()
            cursor.execute("SELECT version FROM Settings")
            assert cursor.fetchone()[0] == -1
        finally:
            other.disconnect()


def _assert_current(config):
    # A blanket removal of the migration hook breaks older, compatible databases.
    with patch.object(Database, "ensure_feature_tables_on_connect", autospec=True) as migrate:
        other = Database(config)
        try:
            assert not other.wrongDbVersion
            assert migrate.call_count == 1, "migration missing on current Settings"
        finally:
            other.disconnect()


def _assert_identity_schema(db):
    names = _catalog(db)
    assert {"hands", "tourneys", "handexternalids", "tourneyexternalids"} <= names, "missing identity table"
    common = {"siteid", "formatkey", "scopekey", "comparisonkey", "sourcetoken", "heroseat", "sourcederived"}
    for table, owner in (("TourneyExternalIds", "tourneyid"), ("HandExternalIds", "handid")):
        columns = {name.lower() for name in db._get_table_columns(table)}
        assert common | {owner} <= columns, "missing identity column"
    cursor = db.get_cursor()
    if db.backend == Database.PGSQL:
        cursor.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname=current_schema() "
            "AND tablename IN ('handexternalids','tourneyexternalids')"
        )
    elif db.backend == Database.SQLITE:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='index'")
    else:
        cursor.execute(
            "SELECT DISTINCT lower(table_name),lower(column_name) FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND seq_in_index=1 "
            "AND lower(table_name) IN ('handexternalids','tourneyexternalids')"
        )
        assert {("handexternalids", "handid"), ("tourneyexternalids", "tourneyid")} <= set(
            map(tuple, cursor.fetchall())
        ), "missing owner index"
        return
    assert {"handexternalidsowner", "tourneyexternalidsowner"} <= {r[0].lower() for r in cursor.fetchall()}, (
        "missing owner index"
    )


def _assert_tournament_binding(db, backend):
    db.commit()
    cursor = db.get_cursor()
    if backend == "sqlite":
        cursor.execute("PRAGMA foreign_keys=ON")
        assert cursor.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    cursor.execute("SELECT MIN(id) FROM Sites")
    site = int(cursor.fetchone()[0])
    marker = db.sql.query["placeholder"]
    insert_type = {"?": "INSERT INTO TourneyTypes(id,siteId,category,limitType) VALUES (701,?,'holdem','nl')",
                   "%s": "INSERT INTO TourneyTypes(id,siteId,category,limitType) VALUES (701,%s,'holdem','nl')"}
    cursor.execute(insert_type[marker], (site,))
    cursor.execute("INSERT INTO Tourneys(id,tourneyTypeId,siteTourneyNo) VALUES (731,701,80001)")
    db.commit()
    store = ExternalIdentityStore(db.connection, "mysql" if backend == "mysql84" else backend)
    identity = ExternalIdentity("tournament", site, "synthetic", "00073")
    store.bind(identity, 731)
    db.rollback()
    assert store.lookup(identity) is None, "rollback failed"
    store.bind(identity, 731)
    db.commit()
    db._ensure_external_identity_tables()
    assert store.lookup(identity) == 731, "binding lost on migration"
    assert store.for_owner("tournament", 731) == (identity,)
    missing = ExternalIdentity("tournament", site, "synthetic", "00074")
    if backend == "sqlite":
        from sqlite3 import IntegrityError
    elif backend == "postgresql":
        from psycopg import IntegrityError
    else:
        from pymysql import IntegrityError
    with pytest.raises(IntegrityError) as caught:
        store.bind(missing, 999999)
    if backend == "postgresql":
        assert caught.value.sqlstate == "23503"
    elif backend == "sqlite":
        assert "FOREIGN KEY" in str(caught.value)
    else:
        assert caught.value.args[0] == 1452
    db.rollback()
    assert store.lookup(missing) is None
    assert store.lookup(identity) == 731


def test_identity_bootstrap(tmp_path):
    """Server runs require a guarded, empty, explicitly disposable database."""
    if ENGINE == "sqlite":
        cfg = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        db = Database(cfg)
    else:
        assert ENGINE in SERVER_ENGINES
        cfg, db = open_disposable_server(tmp_path, ENGINE, ROOT)
    try:
        if ENGINE != "sqlite":
            assert db.wrongDbVersion
            assert not _catalog(db), "unexpected tables before initialization"
            db.rollback()
            db.create_tables()
            db.createAllIndexes()
            db.commit()
        else:
            assert not db.wrongDbVersion
        _assert_identity_schema(db)
        cursor = db.get_cursor()
        cursor.execute("UPDATE Settings SET version=-1")
        db.commit()
        _assert_unready(cfg)
        update_version = {"?": "UPDATE Settings SET version=?", "%s": "UPDATE Settings SET version=%s"}
        cursor.execute(update_version[db.sql.query["placeholder"]], (DB_VERSION,))
        db.commit()
        _assert_current(cfg)
        _assert_tournament_binding(db, ENGINE)
    finally:
        db.disconnect()


def test_memory_bootstrap(tmp_path):
    cfg = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    cfg.get_db_parameters()["db-databaseName"] = ":memory:"
    db = Database(cfg)
    try:
        assert not db.wrongDbVersion
        _assert_identity_schema(db)
    finally:
        db.disconnect()
