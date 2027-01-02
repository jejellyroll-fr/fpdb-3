"""Mixed-room import permutations and collisions across fresh connections (#2163)."""

import itertools
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


def _import(config, path):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path))
        return importer.runImport()[:3]
    finally:
        importer.close()


def _owners(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute("SELECT h.siteHandNo, s.name FROM Hands h "
                       "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId "
                       "ORDER BY h.siteHandNo, s.name")
        owners = tuple(cursor.fetchall())
        cursor.execute("SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
                       "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId "
                       "WHERE p.siteId<>g.siteId")
        assert cursor.fetchone()[0] == 0
        return owners, counts(db)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ENGINES)
def test_mixed_rooms_restart_and_colliding_ids(tmp_path, backend):  # noqa: PLR0915 - existing cohesive routine
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-room-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        samples = [history("PokerStars", 1001), history("PokerBros", 1002), history("PokerMaster", 1003)]
        invalid = history("888Poker", 1004).replace("Hold'em No Limit", "Unknown No Limit")
        expected = ((1001, "PokerStars.COM"), (1002, "PokerBros"), (1003, "PokerMaster"))
        baseline = None
        for index, order in enumerate(itertools.permutations(samples)):
            path = tmp_path / f"mixed-{index}.txt"
            path.write_text("\n".join((invalid, *order)), encoding="utf-8")
            result = _import(config, path)
            assert result[:2] == ((3, 0) if index == 0 else (0, 3))
            owners, current = _owners(config)
            assert owners == expected
            if baseline is None:
                baseline = current
            else:
                assert current == baseline

        collision = tmp_path / "collision.txt"
        collision.write_text(history("PokerBros", 1001), encoding="utf-8")
        assert _import(config, collision) == (1, 0, 0)
        owners, after_collision = _owners(config)
        assert owners == ((1001, "PokerBros"), *expected)
        collision.write_text(history("PokerBros", 1001).replace("Beryl", "Different"), encoding="utf-8")
        assert _import(config, collision) == (0, 0, 1)
        assert _owners(config) == (owners, after_collision)

        tournaments = [history(room, number).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        ) for room, number in (("PokerBros", 2001), ("PokerStars", 2002))]
        for index, order in enumerate((tournaments, tournaments[::-1])):
            path = tmp_path / f"tournaments-{index}.txt"
            path.write_text("\n".join(order), encoding="utf-8")
            assert _import(config, path)[:2] == ((2, 0) if index == 0 else (0, 2))
            db = Database(config)
            try:
                cursor = db.get_cursor()
                cursor.execute("SELECT h.siteHandNo, hs.name, ts.name FROM Hands h "
                               "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites hs ON hs.id=g.siteId "
                               "JOIN Tourneys t ON t.id=h.tourneyId JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
                               "JOIN Sites ts ON ts.id=tt.siteId ORDER BY h.siteHandNo")
                rows = tuple(cursor.fetchall())
                assert rows == ((2001, "PokerBros", "PokerBros"), (2002, "PokerStars.COM", "PokerStars.COM"))
                assert counts(db)["Tourneys"] == 2
            finally:
                db.disconnect()
