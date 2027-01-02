"""Exercise first imports in every room order across separate connections."""

import itertools
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_provenance_server_restarts_2163 import _owners
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
ROOMS = (("PokerStars", "PokerStars.COM"), ("PokerBros", "PokerBros"), ("PokerMaster", "PokerMaster"))


def import_declared(config, path, room):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        declaration = SourceDeclaration(room, SourceKind.NATIVE)
        assert importer.addImportFile(str(path), source_declaration=declaration)
        return importer.runImport()[:3]
    finally:
        importer.close()


@pytest.mark.parametrize("backend", ENGINES)
def test_split_room_orders_and_reloads(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-split-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        expected = []
        invalid = history("888Poker", 9999).replace("Hold'em No Limit", "Unknown No Limit")
        for index, order in enumerate(itertools.permutations(ROOMS)):
            paths = []
            for position, (room, stored_room) in enumerate(order):
                number = 1000 + index * 10 + position
                path = tmp_path / f"split-{index}-{position}.txt"
                sample = history(room, number)
                path.write_text(
                    "\n".join((invalid, sample) if position % 2 == 0 else (sample, invalid)), encoding="utf-8"
                )
                assert import_declared(config, path, stored_room)[:2] == (1, 0)
                expected.append((number, stored_room))
                paths.append((path, stored_room))
            owners, baseline_counts = _owners(config)
            assert owners == tuple(sorted(expected))
            for path, room in reversed(paths):
                # Replay the valid hand alone after the mixed-file import.
                replay = path.with_name("replay-" + path.name)
                replay.write_text(
                    next(
                        part
                        for part in path.read_text(encoding="utf-8").split("\n\n")
                        if "Unknown No Limit" not in part
                    ),
                    encoding="utf-8",
                )
                result = import_declared(config, replay, room)
                assert result[:2] == (0, 1), (path.name, result)
            assert _owners(config) == (owners, baseline_counts)

            db = Database(config)
            try:
                cursor = db.get_cursor()
                cursor.execute("SELECT id,siteHandNo FROM Hands ORDER BY siteHandNo")
                rows = cursor.fetchall()
                for (hand_id, number), (_, room) in zip(rows, owners, strict=True):
                    hand = hand_factory(hand_id, config, db)
                    assert hand.sitename == room
                    assert {player[1] for player in hand.players} == {"Aster", "Beryl"}
            finally:
                db.disconnect()


def test_unverified_stars_replay_does_not_establish_origin(tmp_path, importer, fresh_db):
    first = tmp_path / "unverified-first.txt"
    replay = tmp_path / "unverified-replay.txt"
    sample = history("PokerStars", 3001)
    first.write_text(sample, encoding="utf-8")
    replay.write_text(sample, encoding="utf-8")
    assert importer.addImportFile(str(first))
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    assert importer.addImportFile(str(replay))
    assert importer.runImport()[:3] == (0, 0, 1)
    assert counts(fresh_db) == before
