"""Compare split and mixed explicit-room imports with isolated imports."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_mpl_suprema_matrix_2165 import _import
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("room", ["MysteryPoker", "MysteryPokerStars", "Mystery PokerStars", "Unknown Poker Network"])
@pytest.mark.parametrize("title", ["Hand", "Game", "GAME", "Home Game", "Home Game Hand", "Zoom Hand", "Rush Hand"])
def test_unknown_header_cannot_match_a_known_suffix(legacy_config, room, title):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbParseError):
        parser.processHand(history(room, 1001).replace(" Hand #", f" {title} #", 1))


def _snapshot(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT h.siteHandNo,s.name,g.category,g.currency,h.sourceResolved "
            "FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo,s.name"
        )
        hands = tuple(cursor.fetchall())
        cursor.execute(
            "SELECT h.siteHandNo,s.name,p.name,hp.seatNo FROM HandsPlayers hp "
            "JOIN Hands h ON h.id=hp.handId JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Sites s ON s.id=g.siteId JOIN Players p ON p.id=hp.playerId "
            "WHERE p.siteId=g.siteId ORDER BY h.siteHandNo,s.name,hp.seatNo"
        )
        players = tuple(cursor.fetchall())
        cursor.execute(
            "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId "
            "WHERE p.siteId<>g.siteId"
        )
        assert cursor.fetchone()[0] == 0
        return hands, players, counts(db)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ENGINES)
def test_split_mixed_rooms_match_isolated_imports(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-mixed-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)

        def reset():
            db = Database(config)
            try:
                db.recreate_tables()
            finally:
                db.disconnect()

        samples = [
            history("MPLPoker", 1001),
            history("SupremaPoker", 1001),
            history("888Poker", 1002),
            history("Hive Poker", 1003),
            history("PokerBros", 1004),
            history("PokerStars", 1005),
        ]
        invalid = history("MysteryPoker", 1006)
        spoofed = history("Mystery PokerStars", 1007).replace(" Hand #", " Game #", 1)
        path = tmp_path / "synthetic.txt"
        reset()
        for sample in samples:
            path.write_text(sample, encoding="utf-8")
            assert _import(config, path, None) == (1, 0, 0)
        baseline = _snapshot(config)
        assert len(baseline[0]) == 6 and len(baseline[1]) == 12
        assert [(number, room) for number, room, *_ in baseline[0]] == [
            (1001, "MPLPoker"), (1001, "SupremaPoker"), (1002, "888Poker"),
            (1003, "Hive Poker"), (1004, "PokerBros"), (1005, "PokerStars.COM"),
        ]

        reset()
        for index, batch in enumerate((samples[:3], samples[3:][::-1])):
            path.write_text("\n".join((invalid, *batch, spoofed)), encoding="utf-8")
            assert _import(config, path, None)[:2] == (3, 0)
            if index == 0:
                assert len(_snapshot(config)[0]) == 3
        assert _snapshot(config) == baseline
        path.write_text("\n".join((*samples[::-1], invalid)), encoding="utf-8")
        assert _import(config, path, None) == (0, 6, 1)
        assert _snapshot(config) == baseline
