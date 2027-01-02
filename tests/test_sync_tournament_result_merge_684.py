"""Synthetic server result reconciliation for local-first sync (#684)."""

import os
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.local_first_sync import LocalFirstSync


@pytest.mark.parametrize(
    ("server_result", "local_result", "expected"),
    [
        ((None, None, None), (2, 1250, "USD"), (2, 1250, "USD")),
        ((2, None, None), (2, 0, "USD"), (2, 0, "USD")),
        ((2, 1250, "USD"), (2, 1250, "USD"), (2, 1250, "USD")),
        ((1, None, None), (2, 1250, "USD"), (1, None, None)),
        ((None, 1250, "EUR"), (2, 1250, "USD"), (None, 1250, "EUR")),
        ((None, 1500, "USD"), (2, 1250, "USD"), (None, 1500, "USD")),
        ((None, None, None), (2, 1250, None), (2, None, None)),
    ],
)
def test_merge_fills_only_compatible_known_values(monkeypatch, server_result, local_result, expected):
    monkeypatch.setattr(LocalFirstSync, "_server_column", staticmethod(lambda _server, name: name))
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, rank INTEGER, winnings INTEGER, winningsCurrency TEXT)")
        connection.execute("INSERT INTO TourneysPlayers VALUES (1, ?, ?, ?)", server_result)
        connection.execute("INSERT INTO TourneysPlayers VALUES (2, 9, 99, 'EUR')")
        record = dict(zip(("rank", "winnings", "winningsCurrency"), local_result, strict=True))
        server = SimpleNamespace(connection=connection)
        LocalFirstSync._merge_tournament_result(server, 1, record, "?")
        LocalFirstSync._merge_tournament_result(server, 1, record, "?")
        assert connection.execute("SELECT rank, winnings, winningsCurrency FROM TourneysPlayers WHERE id=1").fetchone() == expected
        assert connection.execute("SELECT rank, winnings, winningsCurrency FROM TourneysPlayers WHERE id=2").fetchone() == (9, 99, "EUR")


def test_push_merges_result_into_mapped_server_entry(monkeypatch):
    monkeypatch.setattr(LocalFirstSync, "_server_column", staticmethod(lambda _server, name: name))
    sync = LocalFirstSync.__new__(LocalFirstSync)
    sync._id_maps = {"Tourneys": {10: 20}, "Players": {11: 21}}
    sync._referenced_ids = lambda table, *_args: [] if table == "Hands" else [12]
    sync._local_rows = lambda table, _ids: [] if table == "Tourneys" else [
        {"id": 12, "tourneyId": 10, "playerId": 11, "entryId": 1, "rank": 3,
         "winnings": 500, "winningsCurrency": "USD"}
    ]

    def find_existing(_server, table, record, _keys, _placeholder):
        assert table == "TourneysPlayers"
        assert (record["tourneyId"], record["playerId"]) == (20, 21)
        sync._id_maps[table] = {record["id"]: 30}

    sync._find_or_insert = find_existing
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, rank INTEGER, winnings INTEGER, winningsCurrency TEXT)")
        connection.execute("INSERT INTO TourneysPlayers VALUES (30, NULL, NULL, NULL)")
        sync._push_tournaments(SimpleNamespace(connection=connection), [1], "?")
        assert connection.execute("SELECT rank, winnings, winningsCurrency FROM TourneysPlayers WHERE id=30").fetchone() == (3, 500, "USD")


def test_summary_queue_commits_retries_and_keeps_newer_versions(monkeypatch):
    schema = """
        CREATE TABLE Sites (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE Players (id INTEGER PRIMARY KEY, name TEXT, siteId INTEGER);
        CREATE TABLE TourneyTypes (id INTEGER PRIMARY KEY, siteId INTEGER, buyIn INTEGER);
        CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, tourneyTypeId INTEGER, sessionId INTEGER,
            siteTourneyNo INTEGER, prizepool INTEGER);
        CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, tourneyId INTEGER, playerId INTEGER,
            entryId INTEGER, rank INTEGER, winnings INTEGER, winningsCurrency TEXT);
    """
    local = sqlite3.connect(":memory:")
    remote = sqlite3.connect(":memory:")
    for connection in (local, remote):
        connection.executescript(schema)
    local.executescript("""
        INSERT INTO Sites VALUES (1, 'Room');
        INSERT INTO Players VALUES (2, 'Hero', 1);
        INSERT INTO TourneyTypes VALUES (3, 1, 100);
        INSERT INTO Tourneys VALUES (4, 3, NULL, 123, NULL);
        INSERT INTO TourneysPlayers VALUES (5, 4, 2, 1, NULL, NULL, NULL);
    """)
    monkeypatch.setattr(LocalFirstSync, "_server_column", staticmethod(lambda _server, name: name))
    monkeypatch.setattr(LocalFirstSync, "_server_bool_columns", lambda *_args: set())
    monkeypatch.setattr(LocalFirstSync, "_last_insert_id", lambda _self, _server, cursor: cursor.lastrowid)
    sync = LocalFirstSync.__new__(LocalFirstSync)
    sync.local_db = SimpleNamespace(connection=local, backend=4, sql=SimpleNamespace(query={"placeholder": "?"}))
    sync._own_conn = None
    sync._outbox_lock = threading.Lock()
    sync._ensure_outbox()

    class Server:
        sql = SimpleNamespace(query={"placeholder": "?"})
        connection = remote
        fail = False
        requeue = False

        @contextmanager
        def transaction(self):
            with remote:
                yield
                if self.fail:
                    raise OSError("interrupted")
            if self.requeue:
                with local:
                    sync.queue_tournament_result(local, 4)

        def close_connection(self):
            pass

    server = Server()
    sync.server_db_factory = lambda: server
    with pytest.raises(RuntimeError), local:
        sync.queue_tournament_result(local, 4)
        raise RuntimeError("import rolled back")
    assert not sync.push_tournament_results_once()
    with local:
        sync.queue_tournament_result(local, 4)
    server.fail = True
    with pytest.raises(OSError):
        sync.push_tournament_results_once()
    assert remote.execute("SELECT COUNT(*) FROM Tourneys").fetchone() == (0,)
    server.fail = False
    server.requeue = True
    assert sync.push_tournament_results_once()
    server.requeue = False
    assert sync.push_tournament_results_once()
    assert not sync.push_tournament_results_once()
    with local:
        local.execute("UPDATE TourneysPlayers SET rank=2, winnings=1250, winningsCurrency='USD'")
        local.execute("UPDATE Tourneys SET prizepool=2500")
        sync.queue_tournament_result(local, 4)
    assert sync.push_tournament_results_once()
    assert remote.execute("SELECT rank, winnings, winningsCurrency FROM TourneysPlayers").fetchall() == [(2, 1250, "USD")]
    assert remote.execute("SELECT COUNT(*) FROM Tourneys").fetchone() == (1,)
    assert remote.execute("SELECT prizepool FROM Tourneys").fetchone() == (2500,)
    with local, remote:
        local.execute("UPDATE TourneyTypes SET buyIn=200")
        local.execute("UPDATE Tourneys SET prizepool=9000")
        remote.execute("UPDATE Tourneys SET prizepool=NULL")
        sync.queue_tournament_result(local, 4)
    assert sync.push_tournament_results_once()
    assert remote.execute("SELECT prizepool FROM Tourneys").fetchone() == (None,)
    _assert_queue_fairness(monkeypatch, sync, local)
    local.close()
    remote.close()


def _assert_queue_fairness(monkeypatch, sync, local):
    with local:
        local.execute("INSERT INTO Tourneys VALUES (6, 3, NULL, 456, NULL)")
        sync.queue_tournament_result(local, 4)
        sync.queue_tournament_result(local, 6)
    push_records = sync._push_tournament_records

    def fail_one(server, tourney_ids, player_ids, placeholder):
        if tourney_ids == [6]:
            raise OSError("unavailable tournament")
        return push_records(server, tourney_ids, player_ids, placeholder)

    monkeypatch.setattr(sync, "_push_tournament_records", fail_one)
    with pytest.raises(OSError):
        sync.push_tournament_results_once()
    assert sync.push_tournament_results_once()
    assert local.execute("SELECT local_tourney_id FROM fpdb_sync_tourney_results").fetchall() == [(6,)]
    monkeypatch.setattr(sync, "_push_tournament_records", push_records)
    assert sync.push_tournament_results_once()
    assert not sync.push_tournament_results_once()


def test_result_merge_on_disposable_servers():
    engines = list(filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(",")))
    if not engines:
        pytest.skip("Set FPDB_ADMISSION_ENGINES to test disposable servers")
    from tools.wave9_database_parity import _server

    for engine in engines:
        if engine not in ("postgresql", "mariadb", "mysql"):
            pytest.fail("Unsupported disposable engine")
        # MySQL's Unix socket path must fit the platform's sockaddr limit.
        with (
            tempfile.TemporaryDirectory(prefix="fpdb-sync-", dir="/tmp") as directory,
            _server(engine, Path(directory), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")) as config,
        ):
            if engine == "postgresql":
                import psycopg

                connection = psycopg.connect(
                    host=config["db-host"], port=config["db-port"], user=config["db-user"],
                    password=config["db-password"], dbname=config["db-name"],
                )
            else:
                import pymysql

                connection = pymysql.connect(
                    host=config["db-host"], port=config["db-port"], user=config["db-user"],
                    password=config["db-password"], database=config["db-name"],
                )
            try:
                cursor = connection.cursor()
                try:
                    rank = "rank" if engine == "postgresql" else "`rank`"
                    cursor.execute(f"CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, {rank} INTEGER, "
                                   "winnings BIGINT, winningsCurrency VARCHAR(4))")
                    cursor.execute("INSERT INTO TourneysPlayers (id) VALUES (1), (2)")
                    connection.commit()
                    server = SimpleNamespace(connection=connection, backend=config["db-backend"])
                    result = {"rank": 2, "winnings": 1250, "winningsCurrency": "USD"}
                    LocalFirstSync._merge_tournament_result(server, 1, result, "%s")
                    LocalFirstSync._merge_tournament_result(server, 1, {**result, "rank": 3}, "%s")
                    connection.commit()
                    cursor.execute(f"SELECT {rank}, winnings, winningsCurrency FROM TourneysPlayers ORDER BY id")
                    assert list(cursor.fetchall()) == [(2, 1250, "USD"), (None, None, None)]
                finally:
                    cursor.close()
            finally:
                connection.close()
