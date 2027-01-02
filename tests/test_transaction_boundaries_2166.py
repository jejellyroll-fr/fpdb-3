"""Verify rollback and retry after writes at distinct import boundaries."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.helpers.analytics_golden import build_config
from tests.test_mpl_suprema_matrix_2165 import _import
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
TABLES = (
    ("Hands", "SELECT * FROM Hands"), ("HandsPlayers", "SELECT * FROM HandsPlayers"),
    ("HandsActions", "SELECT * FROM HandsActions"), ("HandsSituations", "SELECT * FROM HandsSituations"),
    ("HandsPots", "SELECT * FROM HandsPots"), ("Players", "SELECT * FROM Players"),
    ("Gametypes", "SELECT * FROM Gametypes"), ("Tourneys", "SELECT * FROM Tourneys"),
    ("TourneyTypes", "SELECT * FROM TourneyTypes"), ("TourneysPlayers", "SELECT * FROM TourneysPlayers"),
    ("HudCache", "SELECT * FROM HudCache"), ("CardsCache", "SELECT * FROM CardsCache"),
    ("PositionsCache", "SELECT * FROM PositionsCache"),
    ("Boards", "SELECT * FROM Boards"), ("BoardFeatures", "SELECT * FROM BoardFeatures"),
    ("PlayerAutoNotes", "SELECT * FROM PlayerAutoNotes"),
    ("Sessions", "SELECT * FROM Sessions"), ("SessionsCache", "SELECT * FROM SessionsCache"),
    ("TourneysCache", "SELECT * FROM TourneysCache"),
)


def _snapshot(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        rows = {}
        for table, query in TABLES:
            cursor.execute(query)
            rows[table] = sorted(map(repr, cursor.fetchall()))
        return rows
    finally:
        db.disconnect()


def _tournament(number, tournament):
    return history("PokerStars", number).replace(
        "Hold'em No Limit ($0.05/$0.10 USD) -",
        f"Tournament #{tournament}, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
    )


@pytest.mark.parametrize("backend", ENGINES)
def test_import_failure_boundaries_leave_no_partial_rows(tmp_path, backend, monkeypatch):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-rollback-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            db_params = config.get_db_parameters()
            db_params.update(params)
            config.get_db_parameters = lambda: db_params
        import_params = config.get_import_parameters()
        import_params["cacheSessions"] = True
        config.get_import_parameters = lambda: import_params
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        source = tmp_path / "synthetic.txt"
        source.write_text(history("PokerStars", 1000), encoding="utf-8")
        assert _import(config, source, declaration) == (1, 0, 0)

        for index, boundary in enumerate(("insertHands", "insertHandsPlayers", "insertHandsActions", "provenance")):
            before = _snapshot(config)
            source.write_text("\n".join(
                _tournament(2000 + index * 2 + offset, 9000 + index) for offset in range(2)
            ), encoding="utf-8")
            with monkeypatch.context() as patch:
                calls = []
                if boundary == "provenance":
                    import fpdb_3_legacy.hand_provenance as provenance

                    original = provenance.store_hand_provenance

                    fail = failing_provenance_write(original, calls)

                    patch.setattr(provenance, "store_hand_provenance", fail)
                else:
                    original = getattr(Hand, boundary)

                    fail = failing_hand_write(original, calls)

                    patch.setattr(Hand, boundary, fail)
                assert _import(config, source, declaration)[0] == 0
                assert calls
            assert _snapshot(config) == before
            assert _import(config, source, declaration) == (2, 0, 0)
            after = _snapshot(config)
            assert len(after["Hands"]) == len(before["Hands"]) + 2
            assert len(after["Tourneys"]) == len(before["Tourneys"]) + 1
            assert _import(config, source, declaration) == (0, 2, 0)
            assert _snapshot(config) == after


def failing_provenance_write(original, calls):
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        calls.append(True)
        raise RuntimeError("synthetic rollback")
    return fail


def failing_hand_write(original, calls):
    def fail(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError("synthetic rollback")
        return result
    return fail
