"""Synthetic server result reconciliation for local-first sync (#684)."""

import sqlite3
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
