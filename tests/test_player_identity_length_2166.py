"""Synthetic admission checks for names that exceed the Players column."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_admission import classify_hands
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history


def sample(name):
    return history("PokerStars", 1001).replace("Aster", name)


def import_declared(config, path):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        return importer.runImport()[:3]
    finally:
        importer.close()


def test_names_with_common_stored_prefix_cannot_be_duplicates(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    first = parser.processHand(sample("A" * 32 + "X"))
    second = parser.processHand(sample("A" * 32 + "Y"))
    assert first.players[0][1] != second.players[0][1]
    assert classify_hands([first, second], []) == ([], 0, 2)


def test_overlong_names_do_not_create_business_rows(tmp_path, importer, fresh_db):
    before = counts(fresh_db)
    path = tmp_path / "overlong.txt"
    path.write_text(sample("A" * 32 + "X"))
    assert importer.addImportFile(str(path))
    result = importer.runImport()
    assert result[0] == 0 and result[2] == 1
    assert counts(fresh_db) == before

    path = tmp_path / "boundary.txt"
    path.write_text(sample("A" * 32))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
def test_lossless_player_boundary_on_disposable_backends(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-names-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            before = counts(db)
            path = tmp_path / "names.txt"
            for suffix in ("X", "Y"):
                path.write_text(sample("A" * 32 + suffix), encoding="utf-8")
                assert import_declared(config, path) == (0, 0, 1)
                assert counts(db) == before
            path.write_text(sample("A" * 32), encoding="utf-8")
            assert import_declared(config, path) == (1, 0, 0)
            stored = counts(db)
            assert import_declared(config, path) == (0, 1, 0)
            assert counts(db) == stored
        finally:
            db.disconnect()
