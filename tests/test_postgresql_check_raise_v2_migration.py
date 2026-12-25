"""PostgreSQL regression tests. Set FPDB_TEST_POSTGRES_DSN to a test database."""

import os

import pytest

from fpdb_3_legacy import Database, analytics_lifecycle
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
