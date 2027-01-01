"""Synthetic P0 checks for unsupported headers amid valid room imports."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_mpl_suprema_matrix_2165 import _import
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
CASH = "Hold'em No Limit ($0.05/$0.10 USD) -"
TOURNAMENT = "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -"


def _snapshot(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute("SELECT h.siteHandNo,s.name,h.sourceResolved FROM Hands h "
                       "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId "
                       "ORDER BY h.siteHandNo,s.name")
        identities = [(number, room, bool(resolved)) for number, room, resolved in cursor.fetchall()]
        cursor.execute("SELECT COALESCE(SUM(n),0) FROM HudCache")
        hud = cursor.fetchone()[0]
        return counts(db), identities, hud
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ENGINES)
def test_unknown_tournament_and_lossy_id_do_not_leak_into_other_rooms(tmp_path, backend):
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

        unknown = history("MysteryPoker", 1001).replace(CASH, TOURNAMENT)
        lossy = history("PokerStars", "001002").replace(CASH, TOURNAMENT)
        invalid = tmp_path / "invalid.txt"
        invalid.write_text("\n".join((unknown, lossy)), encoding="utf-8")
        before = _snapshot(config)
        _import(config, invalid, None)
        assert _snapshot(config) == before

        valid = history("PokerBros", 1001)
        declared = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
        mixed = tmp_path / "mixed.txt"
        for index, parts in enumerate(((unknown, valid, lossy), (lossy, valid, unknown))):
            mixed.write_text("\n".join(parts), encoding="utf-8")
            result = _import(config, mixed, None)
            assert result[0] == (1 if index == 0 else 0)
            current, identities, hud = _snapshot(config)
            assert identities == [(1001, "PokerBros", False)]
            assert current["Tourneys"] == current["TourneyTypes"] == current["TourneysPlayers"] == 0
            assert hud == 0

        native = tmp_path / "native.txt"
        native.write_text(history("PokerStars", 1001), encoding="utf-8")
        assert _import(config, native, declared)[:2] == (1, 0)
        assert _import(config, native, declared)[:2] == (0, 1)
        current, identities, hud = _snapshot(config)
        assert identities == [(1001, "PokerBros", False), (1001, "PokerStars.FR", True)]
        assert current["Tourneys"] == current["TourneyTypes"] == current["TourneysPlayers"] == 0
