"""Public databases retain one hand per observed Hero seat."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_PUBLIC_2166_ENGINES", "").split(","))])
def public_db(request, legacy_config):
    from tools.wave9_database_parity import _server

    original = legacy_config.get_import_parameters
    legacy_config.get_import_parameters = lambda: {**original(), "publicDB": True}
    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-public-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_public_hero_seats_survive_restart_and_conflicts(public_db, legacy_config, tmp_path):
    declaration = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    first = history("PokerStars", 1001)
    second = first.replace("Dealt to Aster", "Dealt to Beryl")
    conflict = second.replace("Seat 1: Aster ($10.00", "Seat 1: Aster ($11.00")

    def import_text(db, name, text):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        try:
            assert importer.addImportFile(str(path), source_declaration=declaration)
            return importer.runImport()
        finally:
            importer.database = None
            importer.close()

    assert import_text(public_db, "first.txt", first)[:2] == (1, 0)
    assert import_text(public_db, "second.txt", second)[:2] == (1, 0)
    public_db.commit()
    before = counts(public_db)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute("SELECT siteHandNo, heroSeat FROM Hands ORDER BY heroSeat")
        assert list(cursor.fetchall()) == [(1001, 1), (1001, 2)]
        cursor.close()
        assert import_text(fresh, "first-retry.txt", first)[:2] == (0, 1)
        assert import_text(fresh, "second-retry.txt", second)[:2] == (0, 1)
        assert import_text(fresh, "conflict.txt", conflict)[:3] == (0, 0, 1)
        assert counts(fresh) == before
    finally:
        fresh.disconnect()
