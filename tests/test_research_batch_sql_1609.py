"""Verify explicit Research reads against the application's single-hand SQL."""

import os
import sqlite3

import pytest

from fpdb_3_legacy.research_batch_sql import batch_read_sql
from fpdb_3_legacy.research_draw_batch import BatchHandLoader, _BatchDatabase
from fpdb_3_legacy.research_hand_batch import _BatchDatabase as ProvenanceBatchDatabase
from tests.test_wave9_draw_batch import _import_hands, _run

OPERATIONS = (
    "hero_seat", "get_gameinfo_from_hid", "playerHand", "singleHand",
    "handActions", "get_hands_showdown", "get_hands_cashout", "get_hands_splash",
)


def test_provenance_reads_use_one_batch_and_preserve_flags(importer, fresh_db, tmp_path):
    ids = _import_hands(importer, fresh_db, tmp_path)
    batch = ProvenanceBatchDatabase(fresh_db, ids)
    statements = []
    fresh_db.connection.set_trace_callback(statements.append)
    try:
        cursor = batch.get_cursor()
        rows = []
        for hand_id in ids:
            cursor.execute("SELECT sourceProvenance, sourceResolved FROM Hands WHERE id=?", (hand_id,))
            rows.append(cursor.fetchone())
        cursor.close()
    finally:
        fresh_db.connection.set_trace_callback(None)
    assert len([sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]) == 1
    assert "handProvenance" in batch._buffers
    cursor = fresh_db.get_cursor()
    try:
        for hand_id, row in zip(ids, rows, strict=True):
            cursor.execute("SELECT sourceProvenance, sourceResolved FROM Hands WHERE id=?", (hand_id,))
            assert tuple(row) == tuple(cursor.fetchone())
    finally:
        cursor.close()


def assert_read_matches(operation, actual, expected):
    if operation == "get_gameinfo_from_hid":
        actual = actual[:1]
    if operation in ("get_hands_showdown", "get_hands_cashout", "get_hands_splash"):
        # These queries have no ORDER BY and their consumers build dictionaries.
        actual, expected = sorted(actual, key=repr), sorted(expected, key=repr)
    assert actual == expected


@pytest.mark.parametrize("operation", OPERATIONS)
def test_explicit_read_matches_single_hand(importer, fresh_db, tmp_path, operation):
    ids = _import_hands(importer, fresh_db, tmp_path)
    batch = _BatchDatabase(fresh_db, (ids[2], ids[0], ids[2], -1, ids[1]))
    _, grouped = batch._read(operation)
    cursor = fresh_db.get_cursor()
    placeholder = fresh_db.sql.query["placeholder"]
    sql = (
        f"SELECT heroseat FROM Hands WHERE id = {placeholder}"  # nosec B608 - DB placeholder only
        if operation == "hero_seat" else fresh_db.sql.query[operation]
    )
    for hand_id in (*ids[:3], -1):
        cursor.execute(sql, (hand_id,))  # nosec B608  # nosemgrep - repository SQL, bound ID
        expected = [tuple(row) for row in cursor.fetchall()]
        actual = grouped.get(hand_id, [])
        assert_read_matches(operation, actual, expected)


def test_parameter_limit_splits_and_preserves_order(importer, fresh_db, tmp_path):
    ids = _import_hands(importer, fresh_db, tmp_path)
    connection = fresh_db.connection
    old_limit = connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 2)
    statements = []
    connection.set_trace_callback(statements.append)
    try:
        batch = _BatchDatabase(fresh_db, (*reversed(ids), ids[0]))
        _, rows = batch._read("handActions")
    finally:
        connection.set_trace_callback(None)
        connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, old_limit)
    assert set(rows) == set(ids)
    assert len([sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]) == 3
    for actions in rows.values():
        assert [row[0] for row in actions] == sorted(row[0] for row in actions)


def test_named_dispatch_does_not_depend_on_single_query_format(importer, fresh_db, tmp_path, monkeypatch):
    ids = _import_hands(importer, fresh_db, tmp_path)
    operation = "get_hands_showdown"
    original = fresh_db.sql.query[operation]
    monkeypatch.setitem(fresh_db.sql.query, operation, "\n " + original.replace("select", "SELECT"))
    batch = _BatchDatabase(fresh_db, ids)
    assert batch.get_hands_showdown(ids[0]) == fresh_db.get_hands_showdown(ids[0])
    assert operation in batch._buffers and not batch.disabled


def test_batch_sql_rejects_untrusted_markers_and_empty_lists():
    with pytest.raises(ValueError):
        batch_read_sql("handActions", "?); DROP TABLE Hands", 1)
    with pytest.raises(ValueError):
        batch_read_sql("handActions", "?", 0)


def test_fallback_counts_survive_lot_changes(importer, fresh_db, tmp_path, monkeypatch):
    ids = _import_hands(importer, fresh_db, tmp_path)
    original = _BatchDatabase._query

    def fail_actions(batch, key):
        if key == "handActions":
            raise ValueError("synthetic failure")
        return original(batch, key)

    monkeypatch.setattr(_BatchDatabase, "_query", fail_actions)
    loader = BatchHandLoader(fresh_db, ids, batch_size=2)
    for hand_id in ids:
        assert loader(hand_id) is not None
    assert loader.fallback_counts == {("handActions", "ValueError"): len(ids)}
    report = _run(fresh_db, fresh_db.config, BatchHandLoader(fresh_db, ids, batch_size=2))
    assert report.coverage["batch_read_fallbacks"] == [
        {"operation": "handActions", "reason": "ValueError", "count": len(ids)}
    ]


def test_empty_batch_does_not_issue_queries(fresh_db):
    statements = []
    fresh_db.connection.set_trace_callback(statements.append)
    try:
        description, rows = _BatchDatabase(fresh_db, ())._read("handActions")
    finally:
        fresh_db.connection.set_trace_callback(None)
    assert description is None and not rows and not statements


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_explicit_reads_on_disposable_server(tmp_path, monkeypatch, backend):
    """Opt in with a dedicated empty local database for each server."""
    from fpdb_3_legacy.Importer import Importer
    from tests.test_wave10_backend_parity import _config, _open_scratch_database

    if backend not in os.environ.get("FPDB_BATCH_TEST_DATABASES", "").split(","):
        pytest.skip(f"local {backend} scratch database not requested")
    prefix = "POSTGRES" if backend == "postgresql" else "MYSQL"
    name = os.environ.get(f"FPDB_BATCH_{prefix}_DB", "")
    if not name.startswith("fpdb_wave10_1609_"):
        pytest.fail("A dedicated fpdb_wave10_1609_ database is required")
    for field in ("DB", "PORT", "USER", "PASSWORD"):
        value = os.environ.get(f"FPDB_BATCH_{prefix}_{field}")
        if value is None:
            pytest.fail(f"Missing FPDB_BATCH_{prefix}_{field}")
        monkeypatch.setenv(f"FPDB_{prefix}_{field}", value)
    monkeypatch.setenv("FPDB_TEST_DATABASES", backend)
    monkeypatch.setenv(f"FPDB_{prefix}_HOST", "127.0.0.1")
    config = _config(tmp_path, backend)
    database = _open_scratch_database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = database
    try:
        ids = _import_hands(importer, database, tmp_path)
        batch = _BatchDatabase(database, (*reversed(ids), ids[0], -1))
        cursor = database.get_cursor()
        placeholder = database.sql.query["placeholder"]
        for operation in OPERATIONS:
            _, grouped = batch._read(operation)
            sql = (
                f"SELECT heroseat FROM Hands WHERE id = {placeholder}"
                if operation == "hero_seat" else database.sql.query[operation]
            )
            for hand_id in (*ids, -1):
                cursor.execute(sql, (hand_id,))  # nosec B608  # nosemgrep - bound ID
                expected = [tuple(row) for row in cursor.fetchall()]
                actual = grouped.get(hand_id, [])
                assert_read_matches(operation, actual, expected)
        # A missing optional column must not abort the caller's transaction.
        original_query = _BatchDatabase._query
        operation = "get_hands_splash"
        with monkeypatch.context() as patch:
            patch.setattr(
                _BatchDatabase, "_query",
                lambda self, key: original_query(self, key).replace("hp.splashWinnings", "hp.missing_splash")
                if key == operation else original_query(self, key),
            )
            patch.setitem(database.sql.query, operation, database.sql.query[operation].replace(
                "hp.splashWinnings", "hp.missing_splash"
            ))
            assert not batch.get_hands_splash(ids[0])
            assert batch.fallback_counts
            cursor.execute("SELECT 1")
            assert cursor.fetchone()[0] == 1
        from tests.test_nlhe_bounded_research_1610 import check_nlhe_server
        from tests.test_plo4_bounded_research_1610 import check_plo4_server
        from tests.test_stud_bounded_research_1610 import check_stud_server

        check_stud_server(database, importer, tmp_path)
        check_plo4_server(database, importer, tmp_path)
        check_nlhe_server(database, importer, tmp_path)
    finally:
        importer.close()
        database.disconnect()
