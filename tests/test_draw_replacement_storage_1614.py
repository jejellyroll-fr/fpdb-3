"""Explicit partial draw replacements survive SQL without guessing hidden cards."""

import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.draw_replacement_storage import ReplacementLoadState, _decode, decode_replacements
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.phh_export import export_hand_to_phh, phh_export_capability
from tests.helpers.analytics_golden import build_config
from tests.test_phh_draw_unknown_1614 import partial_draw_document

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_partial_replacements_reload_and_legacy_refusal(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-draw-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = db
        source = tmp_path / "source.phh"
        source.write_text(partial_draw_document(), encoding="utf-8")
        assert importer.addImportFile(str(source))
        assert importer.runImport()[0] == 1
        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        retry = Importer(None, {"testData": False, "threads": 1}, config)
        retry.database.disconnect()
        retry.database = db
        assert retry.addImportFile(str(source))
        assert retry.runImport()[:2] == (0, 1)
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 1
        fresh = Database(config)
        stack.callback(fresh.disconnect)
        hand = hand_factory(hand_id, config, fresh)
        assert hand.drawReplacementEvidence["DRAWONE", "p3"] == ("Kh", "0x")
        exported = export_hand_to_phh(hand)
        assert '"d dh p3 Kh??"' in exported
        copy = tmp_path / "exported.phh"
        copy.write_text(exported, encoding="utf-8")
        from fpdb_3_legacy.phh_import import PHHDocument, build_hand, iter_documents

        reparsed = build_hand(next(item for item in iter_documents(copy) if isinstance(item, PHHDocument)))
        assert reparsed.drawReplacementEvidence["DRAWONE", "p3"] == ("Kh", "0x")
        update = {"?": "UPDATE Hands SET drawReplacementEvidence=? WHERE id=?",
                  "%s": "UPDATE Hands SET drawReplacementEvidence=%s WHERE id=%s"}
        for invalid in ("Ac", "8h"):
            altered = json.dumps({"version": 1, "draws": [["DRAWONE", "p3", [invalid, "0x"]]]})
            cursor.execute(update[db.sql.query["placeholder"]], (altered, hand_id))
            db.commit()
            assert not phh_export_capability(hand_factory(hand_id, config, fresh)).supported
        clear = {"?": "UPDATE Hands SET drawReplacementEvidence=NULL WHERE id=?",
                 "%s": "UPDATE Hands SET drawReplacementEvidence=NULL WHERE id=%s"}
        cursor.execute(clear[db.sql.query["placeholder"]], (hand_id,))
        db.commit()
        legacy = hand_factory(hand_id, config, fresh)
        assert not phh_export_capability(legacy).supported


@pytest.mark.parametrize("draws", [
    [["DRAWONE", "p3", ["Kh", "Kh"]]],
    [["DRAWONE", "p3", ["Kh"]], ["DRAWONE", "p3", ["Ac"]]],
    [["RIVER", "p3", ["Kh"]]],
    [["DRAWONE", "p3", ["invalid"]]],
])
def test_invalid_stored_evidence_is_never_used(draws):
    assert not _decode(json.dumps({"version": 1, "draws": draws}))


@pytest.mark.parametrize("raw", [
    '{"version":true,"draws":[["DRAWONE","p3",["Kh"]]]}',
    '{"version":1.0,"draws":[["DRAWONE","p3",["Kh"]]]}',
    '{"version":0,"version":1,"draws":[["DRAWONE","p3",["Kh"]]]}',
    '{"version":1,"draws":[],"extra":NaN}',
    '[' * 2000 + '0' + ']' * 2000,
])
def test_ambiguous_stored_records_remain_invalid(raw):
    assert decode_replacements(raw) == (ReplacementLoadState.INVALID, {})
