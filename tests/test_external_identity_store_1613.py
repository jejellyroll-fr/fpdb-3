"""Exercise additive identity mappings on isolated databases only."""

import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Thread

import pytest

from fpdb_3_legacy.external_identity_store import (
    ExternalIdentity,
    ExternalIdentityConflict,
    ExternalIdentityStore,
    LegacyPhenomHand,
    backfill_phenom_hands,
    schema_statements,
)

ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_EXTERNAL_ID_ENGINES", "").split(","))]


@contextmanager
def connection_for(backend, directory):
    # Both connections and the server are closed by finally/with blocks.
    if backend == "sqlite":
        connection = sqlite3.connect(directory / "identities.sqlite3")
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection, sqlite3.IntegrityError
        finally:
            connection.close()
        return
    from tools.wave9_database_parity import _server

    with _server(backend, directory, os.environ.get("FPDB_EXTERNAL_ID_MYSQL_BINARY")) as config:  # pylint: disable=contextmanager-generator-missing-cleanup
        kwargs = dict(
            host=config["db-host"], port=config["db-port"], user=config["db-user"], password=config["db-password"]
        )
        if backend == "postgresql":
            import psycopg as driver

            kwargs["dbname"] = config["db-name"]
        else:
            import pymysql as driver

            kwargs["database"] = config["db-name"]
        connection = driver.connect(**kwargs)
        try:
            yield connection, driver.IntegrityError
        finally:
            connection.close()


@pytest.mark.parametrize("backend", ENGINES)
def test_mapping_schema_and_transaction_contract(tmp_path, backend):
    with connection_for(backend, tmp_path) as (connection, integrity_error):
        cursor = connection.cursor()
        if backend in ("mysql", "mariadb"):
            cursor.execute("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY)")
            cursor.execute("CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY)")
        else:
            cursor.execute("CREATE TABLE Hands (id BIGINT PRIMARY KEY)")
            cursor.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
        for statement in schema_statements(backend):
            cursor.execute(statement)
        cursor.execute("INSERT INTO Hands (id) VALUES (1), (2)")
        cursor.execute("INSERT INTO Tourneys (id) VALUES (1), (2)")
        connection.commit()
        store = ExternalIdentityStore(connection, backend)
        hand = ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")
        tour = ExternalIdentity("tournament", 154, "uuid", "12345678-1234-1234-1234-123456789abc")
        store.bind(hand, 1)
        store.bind(hand, 1)
        store.bind(tour, 1)
        store.bind(replace(hand, hero_seat=2), 2)
        store.bind(replace(hand, site_id=155), 2)
        store.bind(replace(hand, scope="network-2"), 2)
        with pytest.raises(ExternalIdentityConflict):
            store.bind(replace(hand, token="0000000000AB"), 2)
        connection.commit()
        assert store.lookup(hand) == store.lookup(tour) == 1
        assert store.lookup(replace(hand, hero_seat=2)) == 2
        assert hand in store.for_owner("hand", 1)
        assert tour in store.for_owner("tournament", 1)
        check_backfill(store, connection, hand)
        assert store.lookup(replace(tour, token=tour.token[:-1] + "d")) is None
        with pytest.raises(ExternalIdentityConflict):
            store.bind(hand, 2)
        assert store.lookup(replace(hand, token="0000000000AB", comparison=hand.token)) == 1
        store.bind(replace(hand, token="0000000000AB"), 1)
        assert hand in store.for_owner("hand", 1)
        check_opaque_token(store, tour)
        other = replace(tour, token=tour.token[:-1] + "d")
        store.bind(other, 2)
        connection.rollback()
        assert store.lookup(other) is None
        with pytest.raises(integrity_error):
            store.bind(other, 999)
        connection.rollback()
        assert store.lookup(other) is None
        store.bind(other, 2)
        connection.commit()
        assert store.lookup(other) == 2
        cursor.close()


def check_opaque_token(store, tour):
    opaque = replace(tour, token="opaque-α", comparison="first")
    store.bind(opaque, 1)
    store.bind(opaque, 1)
    with pytest.raises(ExternalIdentityConflict):
        store.bind(replace(opaque, comparison="second"), 2)


@pytest.mark.parametrize("backend", ENGINES)
def test_export_refuses_corrupt_stored_identity(backend):
    with tempfile.TemporaryDirectory(prefix="fpdb-id-export-", dir="/tmp" if os.name == "posix" else None) as folder, \
            connection_for(backend, Path(folder)) as (connection, _):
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
            cursor.execute("INSERT INTO Hands VALUES (1)")
            store = ExternalIdentityStore(connection, backend)
            identity = ExternalIdentity("hand", 154, "phenom-hex12", "0000000000ab")
            store.bind(identity, 1)
            connection.commit()
            assert store.for_owner("hand", 1) == (identity,)
            for statement, value in (
                ("UPDATE HandExternalIds SET sourceDerived=?", 2),
                ("UPDATE HandExternalIds SET comparisonKey=?", b"wrong"),
                ("UPDATE HandExternalIds SET sourceToken=?", b"\xff"),
                ("UPDATE HandExternalIds SET heroSeat=?", -2),
            ):
                cursor.execute(statement.replace("?", store.placeholder), (value,))
                with pytest.raises(ExternalIdentityConflict, match="Invalid stored external identity"):
                    store.for_owner("hand", 1)
                connection.rollback()
                assert store.for_owner("hand", 1) == (identity,)
        finally:
            cursor.close()


def check_backfill(store, connection, hand):
    hand = replace(hand, site_id=156)
    assert backfill_phenom_hands(store, 156, [LegacyPhenomHand(1, 171), LegacyPhenomHand(2, 172)]) == 2
    connection.commit()
    assert store.lookup(hand) == 1
    assert replace(hand, derived=True) in store.for_owner("hand", 1)
    assert store.lookup(replace(hand, token="0000000000ac")) == 2
    assert backfill_phenom_hands(store, 156, [LegacyPhenomHand(1, "171")]) == 1
    connection.commit()
    with pytest.raises(ValueError):
        backfill_phenom_hands(store, 156, [LegacyPhenomHand(2, 173), LegacyPhenomHand(2, 2**48)])
    connection.rollback()
    assert store.lookup(replace(hand, token="0000000000ad")) is None
    assert backfill_phenom_hands(store, 156, [LegacyPhenomHand(2, 2**48 - 1)]) == 1
    assert store.lookup(replace(hand, token="ffffffffffff")) == 2


@pytest.mark.parametrize(
    "identity",
    [
        ExternalIdentity("hand", 0, "format", "id"),
        ExternalIdentity("hand", 2**31, "format", "id"),
        ExternalIdentity("hand", 1, "", "id"),
        ExternalIdentity("hand", 1, "format", ""),
        ExternalIdentity("hand", 1, "format", "é" * 257),
        ExternalIdentity("hand", 1, "format", "id", hero_seat=-1),
        ExternalIdentity("tournament", 1, "format", "id", hero_seat=1),
    ],
)
def test_invalid_keys_are_rejected_without_truncation(identity):
    with pytest.raises(ValueError):
        identity.key()


def test_sqlite_requires_foreign_keys():
    with sqlite3.connect(":memory:") as connection, pytest.raises(ValueError, match="foreign keys"):
        ExternalIdentityStore(connection, "sqlite")


@pytest.mark.parametrize("backend", ENGINES)
def test_scoped_lookup_uses_an_index_on_populated_tables(backend):
    from fpdb_3_legacy.external_identity_store import _INSERT, _LOOKUP

    with tempfile.TemporaryDirectory(prefix="fpdb-id-plan-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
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
            cursor.execute("INSERT INTO Hands VALUES (1)")
            cursor.execute("INSERT INTO Tourneys VALUES (1)")
            store = ExternalIdentityStore(connection, backend)
            for kind in ("hand", "tournament"):
                identities = [ExternalIdentity(kind, 154, "synthetic", f"token-{i:06d}") for i in range(2048)]
                insert = _INSERT[kind].replace("?", store.placeholder)
                cursor.executemany(
                    insert,
                    [(1, *identity.key(), identity.token.encode(), 0) for identity in identities],
                )
            connection.commit()
            for table in ("HandExternalIds", "TourneyExternalIds"):
                analyze = f"ANALYZE TABLE {table}" if backend in ("mysql", "mariadb") else f"ANALYZE {table}"
                cursor.execute(analyze)
                if backend in ("mysql", "mariadb"):
                    cursor.fetchall()
            for kind in ("hand", "tournament"):
                identity = ExternalIdentity(kind, 154, "synthetic", "token-001024")
                query = _LOOKUP[kind].replace("?", store.placeholder)
                explain = "EXPLAIN QUERY PLAN SELECT " if backend == "sqlite" else "EXPLAIN SELECT "
                cursor.execute(query.replace("SELECT ", explain, 1), identity.key())
                rows = cursor.fetchall()
                assert rows
                if backend in ("mysql", "mariadb"):
                    columns = [column[0] for column in cursor.description]
                    assert all(row[columns.index("key")] for row in rows)
                else:
                    plan = " ".join(str(value) for row in rows for value in row).upper()
                    assert "INDEX" in plan
                assert store.lookup(identity) == 1
        finally:
            cursor.close()


def test_fpdb_fresh_schema_and_existing_database_upgrade(fresh_db):
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('HandExternalIds', 'TourneyExternalIds')")
    assert {row[0] for row in cursor.fetchall()} == {"HandExternalIds", "TourneyExternalIds"}
    cursor.execute("DROP TABLE HandExternalIds")
    cursor.execute("DROP TABLE TourneyExternalIds")
    fresh_db.commit()
    fresh_db._ensure_external_identity_tables()
    fresh_db._ensure_external_identity_tables()
    cursor.execute("PRAGMA foreign_key_list(HandExternalIds)")
    assert cursor.fetchone()[2] == "Hands"
    cursor.execute("PRAGMA foreign_key_list(TourneyExternalIds)")
    assert cursor.fetchone()[2] == "Tourneys"


@pytest.mark.parametrize("backend", ENGINES[1:])
def test_fpdb_server_schema_and_upgrade(tmp_path, legacy_config, backend):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with _server(backend, tmp_path, os.environ.get("FPDB_EXTERNAL_ID_MYSQL_BINARY")) as params:
        legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        try:
            db.recreate_tables()
            cursor = db.get_cursor()
            cursor.execute("SELECT handId FROM HandExternalIds WHERE 1=0")
            cursor.execute("SELECT tourneyId FROM TourneyExternalIds WHERE 1=0")
            cursor.execute("DROP TABLE HandExternalIds")
            cursor.execute("DROP TABLE TourneyExternalIds")
            db.commit()
            db._ensure_external_identity_tables()
            db._ensure_external_identity_tables()
            cursor.execute("SELECT handId FROM HandExternalIds WHERE 1=0")
            cursor.execute("SELECT tourneyId FROM TourneyExternalIds WHERE 1=0")
        finally:
            db.disconnect()


def test_bind_handles_insert_between_lookups(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY)")
        connection.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
        for statement in schema_statements("sqlite"):
            connection.execute(statement)
        connection.execute("INSERT INTO Hands VALUES (1), (2)")
        identity = ExternalIdentity("hand", 1, "test", "same", comparison="first")
        ExternalIdentityStore(connection, "sqlite").bind(identity, 1)

        class StaleStore(ExternalIdentityStore):
            def lookup(self, identity):
                return None

        store = StaleStore(connection, "sqlite")
        store.bind(identity, 1)
        with pytest.raises(ExternalIdentityConflict, match="different record"):
            store.bind(identity, 2)
        with pytest.raises(ExternalIdentityConflict, match="different comparison"):
            store.bind(replace(identity, comparison="second"), 1)
        assert connection.execute("SELECT COUNT(*) FROM HandExternalIds").fetchone()[0] == 1


def _install_race_schema(connection, backend):
    with connection.cursor() as cursor:
        if backend in ("mysql", "mariadb"):
            cursor.execute("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY)")
            cursor.execute("CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY)")
        else:
            cursor.execute("CREATE TABLE Hands (id BIGINT PRIMARY KEY)")
            cursor.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
        for statement in schema_statements(backend):
            cursor.execute(statement)
        cursor.execute("INSERT INTO Hands VALUES (1), (2)")
        cursor.execute("INSERT INTO Tourneys VALUES (1), (2)")
    connection.commit()


@pytest.mark.parametrize("backend", [engine for engine in ENGINES if engine != "sqlite"])
@pytest.mark.parametrize("kind", ["hand", "tournament"])
def test_server_concurrent_bind_retries_after_unique_conflict(backend, kind):
    from tools.wave9_database_parity import _server

    # Keep socket paths short and use a separate disposable server per test.
    with tempfile.TemporaryDirectory(prefix="fpdb-id-", dir="/tmp" if os.name == "posix" else None) as temporary:
        with _server(backend, Path(temporary), os.environ.get("FPDB_EXTERNAL_ID_MYSQL_BINARY")) as config:
            kwargs = {"host": config["db-host"], "port": config["db-port"],
                      "user": config["db-user"], "password": config["db-password"]}
            if backend == "postgresql":
                import psycopg as driver

                kwargs["dbname"] = config["db-name"]
            else:
                import pymysql as driver

                kwargs["database"] = config["db-name"]

            connection = driver.connect(**kwargs)
            try:
                _install_race_schema(connection, backend)

                barrier = Barrier(2, timeout=15)
                token = "12345678-1234-1234-1234-123456789abc" if kind == "tournament" else "same"
                identity = ExternalIdentity(kind, 1, "test", token)

                class RacingStore(ExternalIdentityStore):
                    def _query(self, sql, values):
                        found = super()._query(sql, values)
                        if "AND sourceToken=?" in sql:
                            barrier.wait()
                        return found

                def bind():
                    worker = driver.connect(**kwargs)
                    try:
                        try:
                            RacingStore(worker, backend).bind(identity, 1)
                            worker.commit()
                            return "inserted"
                        except driver.Error as error:
                            # MariaDB can report a changed record rather than a
                            # duplicate key under repeatable-read isolation.
                            retryable = isinstance(error, driver.IntegrityError) and (
                                getattr(error, "sqlstate", None) == "23505" if backend == "postgresql"
                                else error.args[0] == 1062
                            )
                            retryable |= backend in ("mysql", "mariadb") and error.args[0] in (1020, 1213)
                            if not retryable:
                                raise
                            worker.rollback()
                            store = ExternalIdentityStore(worker, backend)
                            store.bind(identity, 1)
                            with pytest.raises(ExternalIdentityConflict, match="different record"):
                                store.bind(identity, 2)
                            worker.commit()
                            return "retried"
                    finally:
                        worker.close()

                with ThreadPoolExecutor(max_workers=2) as executor:
                    results = list(executor.map(lambda _: bind(), range(2)))
                assert sorted(results) == ["inserted", "retried"]
                cursor = connection.cursor()
                cursor.execute(
                    "SELECT handId FROM HandExternalIds" if kind == "hand"
                    else "SELECT tourneyId FROM TourneyExternalIds"
                )
                assert list(cursor.fetchall()) == [(1,)]
                cursor.close()
            finally:
                connection.close()


@pytest.mark.parametrize("kind", ["hand", "tournament"])
def test_concurrent_bind_is_idempotent_or_retries_after_unique_conflict(tmp_path, kind):
    path = tmp_path / "race.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY)")
        connection.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
        for statement in schema_statements("sqlite"):
            connection.execute(statement)
        connection.execute("INSERT INTO Hands VALUES (1)")
        connection.execute("INSERT INTO Tourneys VALUES (1)")
    barrier = Barrier(2, timeout=10)
    token = "12345678-1234-1234-1234-123456789abc" if kind == "tournament" else "same"
    identity = ExternalIdentity(kind, 1, "test", token)
    results = []

    class RacingStore(ExternalIdentityStore):
        def lookup(self, identity):
            found = super().lookup(identity)
            barrier.wait()
            return found

    def worker():
        connection = sqlite3.connect(path, timeout=10)
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            try:
                RacingStore(connection, "sqlite").bind(identity, 1)
                connection.commit()
                results.append("inserted")
            except sqlite3.IntegrityError:
                connection.rollback()
                results.append(ExternalIdentityStore(connection, "sqlite").lookup(identity))
        finally:
            connection.close()

    threads = [Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert len(results) == 2
    assert "inserted" in results
    assert all(result in ("inserted", 1) for result in results)
    with sqlite3.connect(path) as connection:
        query = "SELECT COUNT(*) FROM HandExternalIds" if kind == "hand" else "SELECT COUNT(*) FROM TourneyExternalIds"
        assert connection.execute(query).fetchone()[0] == 1
