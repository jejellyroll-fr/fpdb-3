"""Phenom explicit replacements survive SQL and supported PHH export."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.phh_export import export_hand_to_phh
from fpdb_3_legacy.phh_import import PHHDocument, build_hand, iter_documents
from tests.helpers.analytics_golden import build_config
from tests.test_phenom_converter import HISTORY

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_explicit_phenom_replacements_survive_reload(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-phenom-draw-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = db
        try:
            verify_replacements(tmp_path, importer, db, config)
        finally:
            importer.database = None
            importer.close()


def verify_replacements(tmp_path, importer, fresh_db, config):
    source = tmp_path / "synthetic.txt"
    # PHH cannot express rake separately, so use a zero-rake synthetic control.
    control = (HISTORY.replace("Seat #2 is the button", "Seat #1 is the button")
               .replace("Seat 2: Aster", "Seat 1: Cobalt ($20.00 in chips)\nSeat 2: Aster")
               .replace("Aster: raises", "Cobalt: folds\nAster: raises", 1)
               .replace("Beryl: discards 2 cards\nAster: stands pat",
                        "Aster: stands pat\nBeryl: discards 2 cards")
               .replace("Beryl: discards 1 card\nAster: discards 2 cards [5s Jh]",
                        "Aster: discards 2 cards [5s Jh]\nBeryl: discards 1 card")
               .replace("Beryl: draws 1 card\nAster: draws [3c 8d]",
                        "Aster: draws [3c 8d]\nBeryl: draws 1 card")
               .replace("Beryl: stands pat\nAster: discards 1 card [8d]",
                        "Aster: discards 1 card [8d]\nBeryl: stands pat")
               .replace("Beryl: checks\nAster: bets", "Aster: bets")
               .replace("collected $9.90", "collected $10.00").replace("Rake $0.10", "Rake $0.00"))
    source.write_text(control, encoding="utf-8")
    assert importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, config, fresh_db)
    expected = {("DRAWTWO", "Aster"): ("3c", "8d"), ("DRAWTHREE", "Aster"): ("6d",)}
    assert hand.drawReplacementEvidence == expected
    fresh_db.rebuild_cache(None, None, "HudCache")
    hand = hand_factory(hand_id, config, fresh_db)
    assert hand.drawReplacementEvidence == expected
    exported = tmp_path / "export.phh"
    exported.write_text(export_hand_to_phh(hand), encoding="utf-8")
    parsed = build_hand(next(item for item in iter_documents(exported) if isinstance(item, PHHDocument)))
    assert parsed.drawReplacementEvidence == {
        **expected, ("DRAWONE", "Beryl"): ("0x", "0x"), ("DRAWTWO", "Beryl"): ("0x",),
    }
    importer.clearFileList()
    assert importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[:2] == (0, 1)
