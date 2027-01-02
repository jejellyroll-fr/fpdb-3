"""A cash/tournament collision must leave only the winning import's rows."""

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Barrier

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_failure_boundaries_2166 import _snapshot
from tests.test_stars_room_boundaries_2163 import history
from tools.wave9_database_parity import _server

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
DECLARATION = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)


def _import(config, path):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    importer.callHud = True
    importer.zmq_sender = Sender()
    try:
        assert importer.addImportFile(str(path), source_declaration=DECLARATION)
        result = importer.runImport()
        return result[:3], sent
    finally:
        importer.close()


def _reference_counts(tmp_path, source):
    directory = tmp_path / "reference"
    directory.mkdir()
    config = build_config(directory, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.disconnect()
    assert _import(config, source)[0] == (1, 0, 0)
    return {table: len(rows) for table, rows in _snapshot(config).items()}


@pytest.mark.parametrize("backend", ENGINES)
def test_concurrent_conflicting_tournament_leaves_no_orphans(tmp_path, backend, monkeypatch):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-race-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(directory), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        cash = history("PokerStars", 1001)
        tournament = cash.replace("Aster", "OtherA").replace("Beryl", "OtherB").replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )
        paths = [tmp_path / "cash.txt", tmp_path / "tournament.txt"]
        for path, content in zip(paths, (cash, tournament), strict=True):
            path.write_text(content, encoding="utf-8")
        barrier = Barrier(2)
        original_lock = Database.lock_hand_admission

        def simultaneous_admission(db):
            barrier.wait(timeout=30)
            return original_lock(db)

        with monkeypatch.context() as patch:
            patch.setattr(Database, "lock_hand_admission", simultaneous_admission)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda path: _import(config, path), paths))
        assert sorted(result for result, _ in results) == [(0, 0, 1), (1, 0, 0)]
        winner = next(i for i, (result, _) in enumerate(results) if result[0])
        assert [len(sent) for _, sent in results] == ([1, 0] if winner == 0 else [0, 1])

        db = Database(config)
        try:
            cursor = db.get_cursor()
            cursor.execute("SELECT p.name FROM Players p ORDER BY p.name")
            assert [row[0] for row in cursor.fetchall()] == (["Aster", "Beryl"] if winner == 0 else ["OtherA", "OtherB"])
            cursor.execute("SELECT tourneyId FROM Hands")
            hands = cursor.fetchall()
            assert len(hands) == 1 and (hands[0][0] is not None) == (winner == 1)
            cursor.execute("SELECT COUNT(*) FROM Tourneys")
            assert cursor.fetchone()[0] == winner
            cursor.close()
        finally:
            db.disconnect()
        before = _snapshot(config)
        assert {table: len(rows) for table, rows in before.items()} == _reference_counts(tmp_path, paths[winner])
        assert _import(config, paths[winner]) == ((0, 1, 0), [])
        assert _import(config, paths[1 - winner]) == ((0, 0, 1), [])
        assert _snapshot(config) == before
