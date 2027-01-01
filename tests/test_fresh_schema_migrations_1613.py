"""Missing core tables during initial setup must not roll back other work."""

import logging
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_migrations import SITES_ADDED_LATER
from tests.test_external_identity_store_1613 import ENGINES, connection_for


def _database(connection, backend):
    db = Database.__new__(Database)
    db.backend = {"sqlite": Database.SQLITE, "postgresql": Database.PGSQL,
                  "mysql": Database.MYSQL_INNODB, "mariadb": Database.MYSQL_INNODB}[backend]
    db.get_cursor = connection.cursor
    db.commit = connection.commit
    db.rollback = connection.rollback
    db.sql = SimpleNamespace(query={"placeholder": "?" if backend == "sqlite" else "%s"})
    return db


@pytest.mark.parametrize("backend", ENGINES)
@pytest.mark.parametrize("migration", ["ensure_sites_rows", "_ensure_players_name_collation"])
def test_missing_core_table_leaves_transaction_untouched(tmp_path, caplog, backend, migration):
    with connection_for(backend, tmp_path) as (connection, _):
        cursor = connection.cursor()
        cursor.execute("CREATE TABLE Unrelated (id INTEGER PRIMARY KEY)")
        connection.commit()
        cursor.execute("INSERT INTO Unrelated (id) VALUES (1)")
        db = _database(connection, backend)
        with caplog.at_level(logging.WARNING):
            getattr(db, migration)()
        cursor.execute("SELECT id FROM Unrelated")
        assert tuple(cursor.fetchall()) == ((1,),)
        assert not caplog.records
        connection.commit()


@pytest.mark.parametrize("backend", ENGINES)
def test_existing_core_tables_still_migrate(tmp_path, backend):
    with connection_for(backend, tmp_path) as (connection, _):
        cursor = connection.cursor()
        cursor.execute("CREATE TABLE Sites (id INTEGER PRIMARY KEY, name VARCHAR(100), code VARCHAR(20))")
        cursor.execute("INSERT INTO Sites (id, name, code) VALUES (99999, 'Synthetic', 'SY')")
        cursor.execute("CREATE TABLE Players (name VARCHAR(32))")
        connection.commit()
        db = _database(connection, backend)
        db.ensure_sites_rows()
        db._ensure_players_name_collation()
        db._ensure_players_name_collation()
        assert db.players_name_compares_binary()
        site_id, name, code = SITES_ADDED_LATER[0]
        cursor.execute("SELECT id, name, code FROM Sites")
        assert [(row[1], row[2]) for row in cursor.fetchall() if row[0] == site_id] == [(name, code)]
