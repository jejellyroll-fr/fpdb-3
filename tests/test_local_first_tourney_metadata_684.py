"""Synthetic tournament summaries and retry queue for local-first sync."""

import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.local_first_sync import LocalFirstSync
from tests import test_local_first_sync


def test_summary_fills_missing_fields_without_overwriting_or_mixing_currencies():
    connection = sqlite3.connect(":memory:")
    try:
        connection.executescript("""
            CREATE TABLE TourneyTypes (id INTEGER PRIMARY KEY, currency TEXT);
            INSERT INTO TourneyTypes VALUES (1, 'USD'), (2, 'EUR'), (3, 'USD'), (4, NULL);
            CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, entries INTEGER, totalRebuyCount INTEGER,
                totalAddOnCount INTEGER, startTime TEXT, endTime TEXT, prizepool INTEGER,
                added INTEGER, addedCurrency TEXT);
            INSERT INTO Tourneys (id) VALUES (10), (11), (12), (13);
            UPDATE Tourneys SET entries = 7, prizepool = 900, addedCurrency = 'EUR' WHERE id = 12;
        """)
        server = SimpleNamespace(connection=connection)
        sync = LocalFirstSync.__new__(LocalFirstSync)
        record = {"tourneyTypeId": 1, "entries": 5, "totalRebuyCount": 2, "totalAddOnCount": 1,
                  "startTime": "2025-01-01", "endTime": "2025-01-02", "prizepool": 1000,
                  "added": 50, "addedCurrency": "USD"}
        for tourney_id, target_type in ((10, 3), (11, 2), (12, 1), (13, 4)):
            sync._fill_tournament_metadata(server, tourney_id, record, target_type, "?")
            sync._fill_tournament_metadata(server, tourney_id, record, target_type, "?")
        rows = connection.execute(
            "SELECT id, entries, totalRebuyCount, totalAddOnCount, startTime, endTime, prizepool, added, "
            "addedCurrency FROM Tourneys ORDER BY id"
        ).fetchall()
        common = (5, 2, 1, "2025-01-01", "2025-01-02")
        assert rows == [(10, *common, 1000, 50, "USD"), (11, *common, None, 50, "USD"),
                        (12, 7, 2, 1, "2025-01-01", "2025-01-02", 900, None, "EUR"),
                        (13, *common, None, 50, "USD")]
    finally:
        connection.close()


def test_summary_queue_runs_without_pending_hands_and_retries(tmp_path, monkeypatch):
    connection = sqlite3.connect(tmp_path / "local.sqlite")
    try:
        connection.executescript("""
            CREATE TABLE Hands (id INTEGER PRIMARY KEY, tourneyId INTEGER);
            CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, entries INTEGER, prizepool INTEGER,
                startTime TEXT, endTime TEXT, totalRebuyCount INTEGER, totalAddOnCount INTEGER,
                added INTEGER, addedCurrency TEXT);
            INSERT INTO Hands VALUES (10, 1), (11, 2);
            INSERT INTO Tourneys (id) VALUES (1), (2);
        """)
        server = SimpleNamespace(sql=SimpleNamespace(query={"placeholder": "?"}),
                                 transaction=nullcontext, close_connection=lambda: None)
        sync = LocalFirstSync(SimpleNamespace(connection=connection, backend=4), lambda: server)
        sync.mark([10])
        connection.execute("UPDATE fpdb_sync_outbox SET pushed = 1")
        connection.execute("UPDATE Tourneys SET entries = 5")
        connection.commit()
        assert connection.execute("SELECT tourney_id, hand_id FROM fpdb_sync_tourney_metadata").fetchall() == [(1, 10)]
        monkeypatch.setattr(sync, "_push_referentials", lambda *_: None)

        def fail(*_):
            raise RuntimeError("synthetic failure")

        monkeypatch.setattr(sync, "_push_tournaments", fail)
        with pytest.raises(RuntimeError, match="synthetic failure"):
            sync.push_once()
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_metadata").fetchone() == (1,)

        def change_during_push(_server, hands, _placeholder):
            assert hands == [10]
            connection.execute("UPDATE Tourneys SET prizepool = 100 WHERE id = 1")
            connection.commit()

        monkeypatch.setattr(sync, "_push_tournaments", change_during_push)
        assert sync.push_once() == 0
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_metadata").fetchone() == (1,)
        monkeypatch.setattr(sync, "_push_tournaments", lambda *_: None)
        assert sync.push_once() == 0
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_metadata").fetchone() == (0,)
        connection.execute("UPDATE Tourneys SET prizepool = 100 WHERE id = 1")
        connection.commit()
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_metadata").fetchone() == (0,)
    finally:
        connection.close()


def test_summary_merge_on_disposable_backend(sync_destination):
    server = sync_destination()
    cursor = server.connection.cursor()
    try:
        cursor.execute("CREATE TEMPORARY TABLE TourneyTypes (id INTEGER PRIMARY KEY, currency VARCHAR(4))")
        cursor.execute("INSERT INTO TourneyTypes VALUES (1, 'USD'), (2, 'EUR')")
        cursor.execute("CREATE TEMPORARY TABLE Tourneys (id INTEGER PRIMARY KEY, entries INTEGER, "
                       "totalRebuyCount INTEGER, totalAddOnCount INTEGER, startTime TIMESTAMP, endTime TIMESTAMP, "
                       "prizepool BIGINT, added BIGINT, addedCurrency VARCHAR(4))")
        cursor.execute("INSERT INTO Tourneys (id) VALUES (10), (11)")
        cursor.execute("UPDATE Tourneys SET entries = 7, prizepool = 900 WHERE id = 11")
        sync = LocalFirstSync.__new__(LocalFirstSync)
        record = {"tourneyTypeId": 1, "entries": 5, "totalRebuyCount": 2, "totalAddOnCount": 1,
                  "prizepool": 1000, "added": 50, "addedCurrency": "USD"}
        for tourney_id, target_type in ((10, 1), (11, 2)):
            sync._fill_tournament_metadata(server, tourney_id, record, target_type, server.sql.query["placeholder"])
        cursor.execute("SELECT id, entries, totalRebuyCount, totalAddOnCount, prizepool, added, addedCurrency "
                       "FROM Tourneys ORDER BY id")
        assert [tuple(row) for row in cursor.fetchall()] == [(10, 5, 2, 1, 1000, 50, "USD"),
                                                            (11, 7, 2, 1, 900, 50, "USD")]
    finally:
        cursor.close()
        server.disconnect()


sync_destination = test_local_first_sync.sync_destination
