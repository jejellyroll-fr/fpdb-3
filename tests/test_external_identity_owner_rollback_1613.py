"""Concurrent external-ID claims must roll back losing owner rows too."""

import os
import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from threading import Barrier

import pytest

from fpdb_3_legacy.external_identity_store import (
    ExternalIdentity,
    ExternalIdentityConflict,
    ExternalIdentityStore,
    schema_statements,
)

ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_EXTERNAL_ID_ENGINES", "").split(","))]


INSERT_OWNER = {
    ("Hands", "?"): "INSERT INTO Hands (id) VALUES (?)",
    ("Hands", "%s"): "INSERT INTO Hands (id) VALUES (%s)",
    ("Tourneys", "?"): "INSERT INTO Tourneys (id) VALUES (?)",
    ("Tourneys", "%s"): "INSERT INTO Tourneys (id) VALUES (%s)",
}
SELECT_OWNER = {"Hands": "SELECT id FROM Hands", "Tourneys": "SELECT id FROM Tourneys"}


@contextmanager
def connections(backend, folder):
    if backend == "sqlite":
        def connect():
            connection = sqlite3.connect(folder / "owners.sqlite3", timeout=5)
            connection.execute("PRAGMA foreign_keys=ON")
            return connection

        yield connect, sqlite3.Error
        return

    from tools.wave9_database_parity import _server

    with _server(backend, folder, os.environ.get("FPDB_EXTERNAL_ID_MYSQL_BINARY")) as config:
        kwargs = dict(host=config["db-host"], port=config["db-port"], user=config["db-user"],
                      password=config["db-password"])
        if backend == "postgresql":
            import psycopg as driver

            kwargs["dbname"] = config["db-name"]
        else:
            import pymysql as driver

            kwargs["database"] = config["db-name"]
        yield lambda: driver.connect(**kwargs), driver.Error


def retryable(error, backend):
    if backend == "sqlite":
        return isinstance(error, sqlite3.OperationalError) and getattr(error, "sqlite_errorcode", 0) in (5, 6)
    if backend == "postgresql":
        return getattr(error, "sqlstate", None) in ("23505", "40001", "40P01")
    return bool(error.args) and error.args[0] in (1062, 1020, 1205, 1213)


def claim(connect, db_error, backend, identity, table, barrier, proposed_owner):
    worker = connect()
    placeholder = "?" if backend == "sqlite" else "%s"
    try:
        for attempt in range(5):
            cursor = worker.cursor()
            try:
                cursor.execute("BEGIN" if backend == "sqlite" else "START TRANSACTION")
                store = ExternalIdentityStore(worker, backend)
                owner = store.lookup(identity)
                if attempt == 0:
                    assert owner is None
                    barrier.wait()
                if owner is None:
                    cursor.execute(INSERT_OWNER[table, placeholder], (proposed_owner,))
                    store.bind(identity, proposed_owner)
                    owner = proposed_owner
                worker.commit()
                return owner, attempt
            except (db_error, ExternalIdentityConflict) as error:
                worker.rollback()
                if not isinstance(error, ExternalIdentityConflict) and not retryable(error, backend):
                    raise
            finally:
                cursor.close()
            # Release the losing transaction's read lock before retrying.
            time.sleep(min(0.02 * 2**attempt, 0.3))
        raise AssertionError("Concurrent claim exhausted its retries")
    finally:
        worker.close()


@pytest.mark.parametrize("backend", ENGINES)
def test_concurrent_claim_rolls_back_losing_owner_and_retries(backend):
    # Short paths also work for local PostgreSQL socket directories.
    with tempfile.TemporaryDirectory(prefix="fpdb-owner-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connections(backend, Path(temporary)) as (connect, db_error):
        connection = connect()
        cursor = connection.cursor()
        try:
            if backend in ("mysql", "mariadb"):
                cursor.execute("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY)")
                cursor.execute("CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY)")
            else:
                cursor.execute("CREATE TABLE Hands (id BIGINT PRIMARY KEY)")
                cursor.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
            for statement in schema_statements(backend):
                cursor.execute(statement)
            connection.commit()
        finally:
            cursor.close()
            connection.close()

        for kind, table in (("hand", "Hands"), ("tournament", "Tourneys")):
            identity = ExternalIdentity(kind, 154, "synthetic", "00000000-0000-0000-0000-000000000001")
            barrier = Barrier(2, timeout=15)

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(
                    partial(claim, connect, db_error, backend, identity, table, barrier), (1, 2)
                ))
            assert results[0][0] == results[1][0]
            assert sum(attempt for _owner, attempt in results) >= 1

            connection = connect()
            cursor = connection.cursor()
            try:
                owner = results[0][0]
                assert ExternalIdentityStore(connection, backend).lookup(identity) == owner
                cursor.execute(SELECT_OWNER[table])
                assert list(cursor.fetchall()) == [(owner,)]
                # A failure after binding must leave neither the owner nor its key.
                second = ExternalIdentity(kind, 154, "synthetic", "00000000-0000-0000-0000-000000000002")
                placeholder = "?" if backend == "sqlite" else "%s"
                cursor.execute(INSERT_OWNER[table, placeholder], (3,))
                ExternalIdentityStore(connection, backend).bind(second, 3)
                connection.rollback()
                assert ExternalIdentityStore(connection, backend).lookup(second) is None
                cursor.execute(SELECT_OWNER[table])
                assert list(cursor.fetchall()) == [(owner,)]
            finally:
                cursor.close()
                connection.close()
