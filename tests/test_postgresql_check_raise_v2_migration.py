"""PostgreSQL regression tests. Set FPDB_TEST_POSTGRES_DSN to a test database."""

import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fpdb_3_legacy import Database, analytics_lifecycle
from fpdb_3_legacy import postgresql_check_raise_migration as migration
from fpdb_3_legacy.database_migrations import CHECK_RAISE_V2_COLUMNS


@pytest.fixture
def pg_db(monkeypatch):
    dsn = os.environ.get("FPDB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set FPDB_TEST_POSTGRES_DSN to run PostgreSQL migration tests")
    psycopg = pytest.importorskip("psycopg")
    with psycopg.connect(dsn) as conn:
        db = Database.Database.__new__(Database.Database)
        db.backend = Database.Database.PGSQL
        db.connection = conn
        db._in_transaction = 0
        monkeypatch.setattr(analytics_lifecycle, "ensure_analytics_meta", lambda _db: None)
        monkeypatch.setattr(
            analytics_lifecycle, "_read_meta", lambda _db: {"limp_opportunity_cache_invalidation_v1": "1"}
        )
        yield db


def column_types(db):
    with db.connection.cursor() as cursor:
        cursor.execute(
            "SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod) "
            "FROM pg_catalog.pg_attribute a WHERE a.attrelid = 'handsplayers'::regclass "
            "AND NOT a.attisdropped AND a.attname = ANY(%s)",
            ([name.lower() for name in CHECK_RAISE_V2_COLUMNS],),
        )
        return dict(cursor.fetchall())


def test_postgresql_repairs_partial_migration_and_accepts_boolean_batch(pg_db):
    db = pg_db
    with db.connection.cursor() as cursor:
        cursor.execute(
            "CREATE TEMP TABLE HandsPlayers (id integer PRIMARY KEY, "
            "street1CheckRaiseChanceV2 integer DEFAULT 0, "
            "street1CheckRaiseDoneV2 integer DEFAULT 1, street2CheckRaiseChanceV2 boolean)"
        )
        cursor.execute("INSERT INTO HandsPlayers VALUES (1, 0, 1, TRUE), (2, 1, 0, FALSE), (3, NULL, NULL, NULL)")
    for _ in range(2):
        db.ensure_handsplayers_columns()
        assert column_types(db) == {name.lower(): "boolean" for name in CHECK_RAISE_V2_COLUMNS}
    with db.connection.cursor() as cursor:
        cursor.execute("SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HandsPlayers ORDER BY id")
        assert cursor.fetchall() == [(False, True), (True, False), (None, None)]
        cursor.execute(
            "INSERT INTO HandsPlayers (id) VALUES (4) RETURNING street1CheckRaiseChanceV2, street1CheckRaiseDoneV2"
        )
        assert cursor.fetchone() == (False, True)
        columns = ", ".join(CHECK_RAISE_V2_COLUMNS)
        placeholders = ", ".join(["%s"] * len(CHECK_RAISE_V2_COLUMNS))
        cursor.executemany(
            f"INSERT INTO HandsPlayers (id, {columns}) VALUES (%s, {placeholders})",  # nosemgrep
            [(5, *([True, False, None, False] * 2)), (6, *([None] * 8))],
        )
        cursor.execute("SELECT street1CheckRaiseChanceV2 FROM HandsPlayers WHERE id IN (5, 6) ORDER BY id")
        assert cursor.fetchall() == [(True,), (None,)]


def test_postgresql_invalid_values_leave_all_columns_unchanged(pg_db):
    db = pg_db
    with db.connection.cursor() as cursor:
        cursor.execute(
            "CREATE TEMP TABLE HandsPlayers (id integer PRIMARY KEY, "
            "street1CheckRaiseChanceV2 integer DEFAULT 0, street1CheckRaiseDoneV2 integer DEFAULT 0)"
        )
        cursor.execute("INSERT INTO HandsPlayers VALUES (1, 2, 1)")
    db.ensure_handsplayers_columns()
    assert column_types(db)["street1checkraisechancev2"] == "integer"
    assert column_types(db)["street1checkraisedonev2"] == "integer"
    with db.connection.cursor() as cursor:
        cursor.execute("SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HandsPlayers")
        assert cursor.fetchone() == (2, 1)


def test_repair_skips_current_schema(monkeypatch):
    db = SimpleNamespace(get_cursor=Mock(), commit=Mock(), rollback=Mock())
    monkeypatch.setattr(migration, "_pg_check_raise_v2_column_types", lambda _cursor: {"a": ("boolean", None)})
    migration.repair_pg_check_raise_v2_types(db)
    db.commit.assert_not_called()
    db.rollback.assert_not_called()


def test_repair_converts_and_restores_defaults(monkeypatch):
    cursor = Mock()
    cursor.fetchone.return_value = None
    db = SimpleNamespace(get_cursor=lambda: cursor, commit=Mock(), rollback=Mock())
    legacy = {"a": ("integer", "0"), "b": ("bigint", "1"), "c": ("smallint", None), "d": ("boolean", None)}
    current = {name: ("boolean", None) for name in legacy}
    monkeypatch.setattr(migration, "_pg_check_raise_v2_column_types", Mock(side_effect=[legacy, legacy, current]))
    migration.repair_pg_check_raise_v2_types(db)
    statements = [call.args[0] for call in cursor.execute.call_args_list]
    rendered = [stmt if isinstance(stmt, str) else stmt.as_string() for stmt in statements]
    assert rendered[0] == "LOCK TABLE HandsPlayers IN ACCESS EXCLUSIVE MODE"
    assert 'ALTER COLUMN "a" TYPE BOOLEAN' in rendered[3]
    assert 'ALTER COLUMN "a" SET DEFAULT false' in rendered[4]
    assert 'ALTER COLUMN "b" SET DEFAULT true' in rendered[4]
    db.commit.assert_called_once()
    db.rollback.assert_not_called()


@pytest.mark.parametrize(
    ("types", "invalid"),
    [
        ({"a": ("integer", "0")}, (1,)),
        ({"a": ("integer", "42")}, None),
        ({"a": ("integer", "0"), "b": ("text", None)}, None),
    ],
)
def test_repair_rolls_back_unexpected_data_or_schema(monkeypatch, types, invalid):
    cursor = Mock()
    cursor.fetchone.return_value = invalid
    db = SimpleNamespace(get_cursor=lambda: cursor, commit=Mock(), rollback=Mock())
    monkeypatch.setattr(migration, "_pg_check_raise_v2_column_types", lambda _cursor: types)
    migration.repair_pg_check_raise_v2_types(db)
    db.rollback.assert_called_once()
    db.commit.assert_not_called()


def test_repair_rolls_back_if_type_verification_fails(monkeypatch):
    cursor = Mock()
    cursor.fetchone.return_value = None
    db = SimpleNamespace(get_cursor=lambda: cursor, commit=Mock(), rollback=Mock())
    types = {"a": ("integer", None)}
    monkeypatch.setattr(migration, "_pg_check_raise_v2_column_types", lambda _cursor: types)
    migration.repair_pg_check_raise_v2_types(db)
    db.rollback.assert_called_once()
    db.commit.assert_not_called()


def test_repair_handles_concurrent_conversion(monkeypatch):
    cursor = Mock()
    db = SimpleNamespace(get_cursor=lambda: cursor, commit=Mock(), rollback=Mock())
    monkeypatch.setattr(
        migration,
        "_pg_check_raise_v2_column_types",
        Mock(side_effect=[{"a": ("integer", None)}, {"a": ("boolean", None)}]),
    )
    migration.repair_pg_check_raise_v2_types(db)
    db.commit.assert_called_once()
    db.rollback.assert_not_called()


def test_postgresql_metadata_uses_active_relation(monkeypatch):
    cursor = Mock()
    cursor.fetchall.return_value = [("street1checkraisechancev2", "integer", "0")]
    assert migration._pg_check_raise_v2_column_types(cursor) == {"street1checkraisechancev2": ("integer", "0")}
    db = Database.Database.__new__(Database.Database)
    db.backend = Database.Database.PGSQL
    db.get_cursor = lambda: cursor
    cursor.fetchall.return_value = [("id",), ("street1checkraisechancev2",)]
    assert db._get_table_columns("HandsPlayers") == {"id", "street1checkraisechancev2"}
    repair = Mock()
    monkeypatch.setattr("fpdb_3_legacy.database_migrations.repair_pg_check_raise_v2_types", repair)
    db._repair_check_raise_v2_types()
    repair.assert_called_once_with(db)
