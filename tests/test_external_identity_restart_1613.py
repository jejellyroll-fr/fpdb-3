"""Verify exact external tokens and rollback across fresh connections."""

import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy.external_identity_store import (
    ExternalIdentity,
    ExternalIdentityConflict,
    ExternalIdentityStore,
    schema_statements,
)

ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_EXTERNAL_ID_ENGINES", "").split(","))]


def _connect(backend, config):
    if backend == "sqlite":
        connection = sqlite3.connect(config["db-name"])
        connection.execute("PRAGMA foreign_keys=ON")
        return connection
    args = dict(host=config["db-host"], port=config["db-port"], user=config["db-user"],
                password=config["db-password"])
    if backend == "postgresql":
        import psycopg

        return psycopg.connect(dbname=config["db-name"], **args)
    import pymysql

    return pymysql.connect(database=config["db-name"], **args)


@pytest.mark.parametrize("backend", ENGINES)
def test_exact_tokens_survive_reconnect_and_rollback(backend):
    from tools.wave9_database_parity import _server

    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with tempfile.TemporaryDirectory(prefix="fpdb-id-reload-", dir="/tmp" if os.name == "posix" else None) as folder:
        with _server(backend, Path(folder), os.environ.get("FPDB_EXTERNAL_ID_MYSQL_BINARY")) as config:
            tokens = (
                "12345678-1234-1234-1234-123456789abc",
                "12345678-1234-1234-1234-123456789abd",
                "000001", "1", "18446744073709551615", "Opaque", "opaque", "é", "e\u0301",
            )
            identities = [ExternalIdentity("tournament", 1, "synthetic", token) for token in tokens]
            connection = _connect(backend, config)
            try:
                cursor = connection.cursor()
                ddl = (
                    ("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY)",
                     "CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY)")
                    if backend in ("mysql", "mariadb") else
                    ("CREATE TABLE Hands (id BIGINT PRIMARY KEY)", "CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
                )
                for statement in ddl:
                    cursor.execute(statement)
                for sql in schema_statements(backend):
                    cursor.execute(sql)
                cursor.execute("INSERT INTO Hands VALUES (1)")
                insert = "INSERT INTO Tourneys VALUES (?)" if backend == "sqlite" else "INSERT INTO Tourneys VALUES (%s)"
                for number in range(1, len(tokens) + 2):
                    cursor.execute(insert, (number,))
                store = ExternalIdentityStore(connection, backend)
                for owner, identity in enumerate(identities, 1):
                    store.bind(identity, owner)
                store.bind(ExternalIdentity("hand", 1, "synthetic", tokens[0]), 1)
                connection.commit()
                pending = ExternalIdentity("tournament", 1, "synthetic", "uncommitted")
                store.bind(pending, len(tokens) + 1)
                connection.rollback()
                cursor.close()
            finally:
                connection.close()

            connection = _connect(backend, config)
            try:
                store = ExternalIdentityStore(connection, backend)
                for owner, identity in enumerate(identities, 1):
                    assert store.lookup(identity) == owner
                    assert store.for_owner("tournament", owner) == (identity,)
                assert store.lookup(ExternalIdentity("hand", 1, "synthetic", tokens[0])) == 1
                assert store.lookup(pending) is None
                with pytest.raises(ExternalIdentityConflict):
                    store.bind(identities[0], 2)
                store.bind(pending, len(tokens) + 1)
                connection.commit()
                assert ExternalIdentityStore(connection, backend, read_only=True).lookup(pending) == len(tokens) + 1
            finally:
                connection.close()
