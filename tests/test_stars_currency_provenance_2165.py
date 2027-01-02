"""Currency and reused hand IDs cannot establish or override a Stars room."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_hand_ids
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from tests.helpers.analytics_golden import build_config
from tests.test_mpl_suprema_matrix_2165 import _import
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_native_currency_and_provisional_identity_after_reimport(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-currency-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        cases = (
            ("PokerStars.FR", 1001, "USD", "$", True),
            ("PokerStars.FR", 1002, "EUR", "€", True),
            ("PokerStars.FR", 1003, "INR", "₹", True),
            ("PokerStars.COM", 1001, "USD", "$", True),
            ("PokerStars.COM", 1004, "INR", "₹", False),
        )
        jobs = []
        for index, (room, number, currency, symbol, declared) in enumerate(cases):
            path = tmp_path / f"synthetic-{index}.txt"
            path.write_text(history("PokerStars", number).replace("$", symbol).replace("USD", currency), encoding="utf-8")
            declaration = SourceDeclaration(room, SourceKind.NATIVE) if declared else None
            jobs.append((path, declaration))
        for path, declaration in jobs:
            assert _import(config, path, declaration) == (1, 0, 0)
        for path, declaration in reversed(jobs):
            assert _import(config, path, declaration) == (0, 1, 0)

        db = Database(config)
        try:
            cursor = db.get_cursor()
            cursor.execute("SELECT h.id,s.name,h.siteHandNo,g.currency FROM Hands h "
                           "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId")
            rows = cursor.fetchall()
            assert len(rows) == len(cases)
            by_key = {(room, number, currency): hand_id for hand_id, room, number, currency in rows}
            assert set(by_key) == {(room, number, currency) for room, number, currency, _, _ in cases}
            eligible = set()
            for room, number, currency, _, declared in cases:
                hand_id = by_key[room, number, currency]
                provenance = load_hand_provenance(db, hand_id)
                assert provenance.resolved is declared
                assert provenance.reason == (SourceReason.DECLARED if declared else SourceReason.COMPATIBILITY)
                if declared:
                    eligible.add(hand_id)
            query = Query("opportunities")
            assert set(run_hand_ids(db, query)) == eligible
            db.rebuild_hand_caches()
            assert set(run_hand_ids(db, query)) == eligible
            cursor.execute("SELECT COALESCE(SUM(n),0) FROM HudCache")
            assert cursor.fetchone()[0] == 2 * len(eligible)
            cursor.close()
        finally:
            db.disconnect()
