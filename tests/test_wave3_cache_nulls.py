"""Cache updates must agree with rebuilds when source values are unavailable."""

import json
import os
import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.database_caches import _execute_cache_update, _sum_known


@pytest.fixture(params=["sqlite", "postgresql", "mysql84", "mariadb"])
def cache_connection(request):
    backend = request.param
    if backend == "sqlite":
        connection = sqlite3.connect(":memory:")
        placeholder = "?"
    else:
        filename = os.environ.get("FPDB_W3_SQL_CONFIG")
        if not filename:
            pytest.skip("dedicated Wave 3 SQL configuration not supplied")
        server = json.loads(Path(filename).read_text(encoding="utf-8"))[backend]
        if server["host"] != "127.0.0.1" or not server["database"].startswith("fpdb_w3_"):
            pytest.fail("refusing a non-campaign database")
        if backend == "postgresql":
            import psycopg

            connection = psycopg.connect(
                host=server["host"],
                port=server["port"],
                user=server["user"],
                password=server["password"],
                dbname=server["database"],
            )
        else:
            import pymysql

            connection = pymysql.connect(
                host=server["host"],
                port=server["port"],
                user=server["user"],
                password=server["password"],
                database=server["database"],
            )
        placeholder = "%s"
    try:
        yield connection, placeholder
    finally:
        connection.close()


def test_incremental_null_semantics_match_known_and_versioned_rebuilds(cache_connection):
    connection, placeholder = cache_connection
    cursor = connection.cursor()
    cursor.execute(
        "CREATE TEMPORARY TABLE wave3_cache_null_probe "
        "(id INTEGER PRIMARY KEY, legacy_count INTEGER, street1CheckRaiseChanceV2 INTEGER)"
    )
    insert_queries = {
        "?": "INSERT INTO wave3_cache_null_probe VALUES (?, ?, ?)",
        "%s": "INSERT INTO wave3_cache_null_probe VALUES (%s, %s, %s)",
    }
    select_queries = {
        "?": "SELECT legacy_count, street1CheckRaiseChanceV2 FROM wave3_cache_null_probe WHERE id=?",
        "%s": "SELECT legacy_count, street1CheckRaiseChanceV2 FROM wave3_cache_null_probe WHERE id=%s",
    }
    values = (None, 0, 1)
    for index, (previous, incoming) in enumerate(((a, b) for a in values for b in values), 1):
        cursor.execute(insert_queries[placeholder], (index, previous, previous))
        update = (
            "UPDATE wave3_cache_null_probe SET legacy_count=legacy_count+%s, "
            "street1CheckRaiseChanceV2=street1CheckRaiseChanceV2+%s WHERE id=%s"
        )
        _execute_cache_update(cursor, update, [incoming, incoming, index], placeholder)
        cursor.execute(select_queries[placeholder], (index,))
        known = [v for v in (previous, incoming) if v is not None]
        expected_legacy = sum(known) if known else None
        expected_versioned = None if None in (previous, incoming) else previous + incoming
        assert cursor.fetchone() == (expected_legacy, expected_versioned)
    connection.commit()


def test_batch_aggregation_uses_known_values():
    assert _sum_known(None, 1) == 1
    assert _sum_known(1, None) == 1
    assert _sum_known(None, None) is None

def test_interrupted_transaction_rolls_back_without_losing_committed_rows(cache_connection):
    connection, placeholder = cache_connection
    cursor = connection.cursor()
    cursor.execute("CREATE TEMPORARY TABLE wave3_transaction_probe (id INTEGER PRIMARY KEY)")
    connection.commit()
    insert = {
        "?": "INSERT INTO wave3_transaction_probe VALUES (?)",
        "%s": "INSERT INTO wave3_transaction_probe VALUES (%s)",
    }[placeholder]
    cursor.execute(insert, (1,))
    connection.commit()
    try:
        cursor.execute(insert, (2,))
        raise KeyboardInterrupt("controlled interruption")
    except KeyboardInterrupt:
        connection.rollback()
    cursor.execute("SELECT id FROM wave3_transaction_probe ORDER BY id")
    assert list(cursor.fetchall()) == [(1,)]
