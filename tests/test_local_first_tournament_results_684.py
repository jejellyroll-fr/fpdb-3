"""Conservative result merges use only isolated synthetic tournament rows."""

import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace

from fpdb_3_legacy.local_first_sync import LocalFirstSync
from tests import test_local_first_sync as _fixture_module

sync_destination = _fixture_module.sync_destination


def test_fill_missing_results_preserves_conflicts_and_currency():
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, rank INTEGER, winnings INTEGER, winningsCurrency TEXT)"
        )
        connection.executemany("INSERT INTO TourneysPlayers VALUES (?, ?, ?, ?)", [
            (1, None, None, None), (2, 7, 100, "USD"), (3, None, None, "EUR"),
            (4, None, None, "USD"), (5, None, None, None), (6, 9, None, None),
        ])
        server = SimpleNamespace(connection=connection, backend=4)
        sync = LocalFirstSync.__new__(LocalFirstSync)
        result = {"rank": 2, "winnings": 0, "winningsCurrency": "USD"}
        for server_id in (1, 2, 3, 4, 6):
            sync._fill_tournament_result(server, server_id, result, "?")
            sync._fill_tournament_result(server, server_id, result, "?")
        sync._fill_tournament_result(server, 5, {"rank": None, "winnings": 50}, "?")
        assert connection.execute("SELECT * FROM TourneysPlayers ORDER BY id").fetchall() == [
            (1, 2, 0, "USD"), (2, 7, 100, "USD"), (3, 2, None, "EUR"),
            (4, 2, 0, "USD"), (5, None, None, None), (6, 9, None, None),
        ]
    finally:
        connection.close()


def test_result_merge_on_disposable_backend(sync_destination):
    server = sync_destination()
    cursor = server.connection.cursor()
    sync = LocalFirstSync.__new__(LocalFirstSync)
    placeholder = server.sql.query["placeholder"]
    rank = sync._server_column(server, "rank")
    try:
        # A session-local table shadows the empty disposable schema's table.
        cursor.execute(f"CREATE TEMPORARY TABLE TourneysPlayers "
                       f"(id INTEGER PRIMARY KEY, {rank} INTEGER, winnings BIGINT, winningsCurrency VARCHAR(4))")
        cursor.execute("INSERT INTO TourneysPlayers (id) VALUES (1), (2)")
        cursor.execute(f"UPDATE TourneysPlayers SET {rank} = 7, winnings = 100, winningsCurrency = 'EUR' WHERE id = 2")
        for server_id in (1, 2):
            sync._fill_tournament_result(server, server_id, {"rank": 2, "winnings": 0, "winningsCurrency": "USD"},
                                         placeholder)
        cursor.execute(f"SELECT id, {rank}, winnings, winningsCurrency FROM TourneysPlayers ORDER BY id")
        assert [tuple(row) for row in cursor.fetchall()] == [(1, 2, 0, "USD"), (2, 7, 100, "EUR")]
    finally:
        cursor.close()
        server.disconnect()


def test_push_uses_mapped_tournament_player_for_result_merge(monkeypatch):
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, rank INTEGER, winnings INTEGER, "
                           "winningsCurrency TEXT)")
        connection.executemany("INSERT INTO TourneysPlayers (id) VALUES (?)", [(50,), (51,)])
        server = SimpleNamespace(connection=connection, backend=4)
        sync = LocalFirstSync.__new__(LocalFirstSync)
        sync._id_maps = {"Players": {8: 80}}
        sync._tourney_types = {}
        monkeypatch.setattr(sync, "_referenced_ids", lambda table, *_: [1] if table == "Hands" else [2])
        monkeypatch.setattr(sync, "_local_rows", lambda table, _: (
            [{"id": 1, "tourneyTypeId": 3, "siteTourneyNo": 42}] if table == "Tourneys" else
            [{"id": 2, "tourneyId": 1, "playerId": 8, "entryId": 1, "rank": 2,
              "winnings": 120, "winningsCurrency": "USD"}]
        ))
        monkeypatch.setattr(sync, "_existing_tournament", lambda *_: (40, 3))

        def find_or_insert(_server, table, record, _keys, _placeholder):
            sync._id_maps.setdefault(table, {})[record["id"]] = 50

        monkeypatch.setattr(sync, "_find_or_insert", find_or_insert)
        sync._push_tournaments(server, [10], "?")
        assert connection.execute("SELECT * FROM TourneysPlayers ORDER BY id").fetchall() == [
            (50, 2, 120, "USD"), (51, None, None, None),
        ]
    finally:
        connection.close()


def test_result_queue_retries_and_keeps_changes_during_push(tmp_path, monkeypatch):
    connection = sqlite3.connect(tmp_path / "local.sqlite")
    try:
        connection.executescript("""
            CREATE TABLE Hands (id INTEGER PRIMARY KEY);
            CREATE TABLE HandsPlayers (handId INTEGER, tourneysPlayersId INTEGER);
            CREATE TABLE TourneysPlayers (id INTEGER PRIMARY KEY, rank INTEGER,
                                          winnings INTEGER, winningsCurrency TEXT);
            INSERT INTO Hands VALUES (10), (11);
            INSERT INTO HandsPlayers VALUES (10, 1), (11, 2);
            INSERT INTO TourneysPlayers VALUES (1, NULL, NULL, NULL), (2, NULL, NULL, NULL);
        """)
        server = SimpleNamespace(sql=SimpleNamespace(query={"placeholder": "?"}),
                                 transaction=nullcontext, close_connection=lambda: None)
        sync = LocalFirstSync(SimpleNamespace(connection=connection, backend=4), lambda: server)
        sync.mark([10])
        connection.execute("UPDATE fpdb_sync_outbox SET pushed = 1 WHERE local_hand_id = 10")
        connection.execute("UPDATE TourneysPlayers SET rank = 2")
        connection.commit()
        assert connection.execute("SELECT player_id, hand_id FROM fpdb_sync_tourney_results").fetchall() == [(1, 10)]
        monkeypatch.setattr(sync, "_push_referentials", lambda *_: None)

        def fail(*_):
            raise RuntimeError("synthetic failure")

        monkeypatch.setattr(sync, "_push_tournaments", fail)
        import pytest

        with pytest.raises(RuntimeError, match="synthetic failure"):
            sync._push_tournament_results()
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_results").fetchone() == (1,)

        def change_during_push(_server, hands, _placeholder):
            assert hands == [10]
            connection.execute("UPDATE TourneysPlayers SET winnings = 120, winningsCurrency = 'USD' WHERE id = 1")
            connection.commit()

        monkeypatch.setattr(sync, "_push_tournaments", change_during_push)
        sync._push_tournament_results()
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_results").fetchone() == (1,)
        monkeypatch.setattr(sync, "_push_tournaments", lambda *_: None)
        sync._push_tournament_results()
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_results").fetchone() == (0,)
        connection.execute("UPDATE TourneysPlayers SET rank = 2 WHERE id = 1")
        connection.commit()
        assert connection.execute("SELECT COUNT(*) FROM fpdb_sync_tourney_results").fetchone() == (0,)
    finally:
        connection.close()


def test_failed_hand_batch_still_attempts_result_updates(tmp_path, monkeypatch):
    import pytest

    connection = sqlite3.connect(tmp_path / "local.sqlite")
    try:
        def fail_server():
            raise RuntimeError("hand batch failed")

        sync = LocalFirstSync(SimpleNamespace(connection=connection, backend=4), fail_server)
        monkeypatch.setattr(sync, "pending", lambda: [10])
        attempts = []
        monkeypatch.setattr(sync, "_push_tournament_results", lambda: attempts.append(True))
        with pytest.raises(RuntimeError, match="hand batch failed"):
            sync.push_once()
        assert attempts == [True]
    finally:
        connection.close()
