"""Explicit partial draw replacements survive SQL without guessing hidden cards."""

import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.draw_replacement_storage import _decode
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.phh_export import export_hand_to_phh, phh_export_capability
from tests.helpers.analytics_golden import build_config
from tests.test_phh_draw_unknown_1614 import partial_draw_document

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


def assert_invalid_and_missing_evidence_is_refused(db, cursor, hand_id, config, fresh):
    update = {"?": "UPDATE Hands SET drawReplacementEvidence=? WHERE id=?",
              "%s": "UPDATE Hands SET drawReplacementEvidence=%s WHERE id=%s"}
    for invalid in ("Ac", "8h"):
        altered = json.dumps({"version": 1, "draws": [["DRAWONE", "p3", [invalid, "0x"]]]})
        cursor.execute(update[db.sql.query["placeholder"]], (altered, hand_id))
        db.commit()
        assert not phh_export_capability(hand_factory(hand_id, config, fresh)).supported
    orphan = json.dumps({"version": 1, "draws": [["DRAWTWO", "p3", ["Kh"]]]})
    cursor.execute(update[db.sql.query["placeholder"]], (orphan, hand_id))
    db.commit()
    assert not phh_export_capability(hand_factory(hand_id, config, fresh)).supported
    clear = {"?": "UPDATE Hands SET drawReplacementEvidence=NULL WHERE id=?",
             "%s": "UPDATE Hands SET drawReplacementEvidence=NULL WHERE id=%s"}
    cursor.execute(clear[db.sql.query["placeholder"]], (hand_id,))
    db.commit()
    assert not phh_export_capability(hand_factory(hand_id, config, fresh)).supported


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
            db_params = config.get_db_parameters()
            db_params.update(params)
            config.get_db_parameters = lambda: db_params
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
        assert_invalid_and_missing_evidence_is_refused(db, cursor, hand_id, config, fresh)


@pytest.mark.parametrize("draws", [
    [["DRAWONE", "p3", ["Kh", "Kh"]]],
    [["DRAWONE", "p3", ["Kh"]], ["DRAWONE", "p3", ["Ac"]]],
    [["RIVER", "p3", ["Kh"]]],
    [["DRAWONE", "p3", ["invalid"]]],
])
def test_invalid_stored_evidence_is_never_used(draws):
    assert not _decode(json.dumps({"version": 1, "draws": draws}))


@pytest.mark.parametrize("with_discards", [False, True])
def test_embedded_native_draws_keep_each_player_in_the_first_round(
    tmp_path, importer, fresh_db, legacy_config, with_discards
):
    source = tmp_path / "synthetic.txt"
    text = """PokerStars Hand #171: Single Draw 2-7 Lowball No Limit ($0.50/$1 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 3-max Seat #3 is the button
Seat 1: Aster ($100.00 in chips)
Seat 2: Beryl ($100.00 in chips)
Seat 3: Cinder ($100.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 5s Jh]
Dealt to Beryl [3c 6d 8h 9s Qh]
Cinder: folds
Aster: calls $0.50
Beryl: checks
Aster: discards 2 cards [5s Jh]
Beryl: discards 2 cards [9s Qh]
Dealt to Beryl [3c 6d 8h] [Ad Ks]
Dealt to Aster [2c 4d 7h] [Ac Kd]
Aster: checks
Beryl: checks
Aster collected $2.00 from pot
*** SUMMARY ***
Total pot $2.00 | Rake $0.00
Seat 1: Aster collected ($2.00)
Seat 2: Beryl mucked
Seat 3: Cinder folded before Draw
"""
    if not with_discards:
        text = text.replace("Aster: discards 2 cards [5s Jh]\nBeryl: discards 2 cards [9s Qh]\n", "")
    source.write_text(text, encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
    finally:
        cursor.close()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    assert hand.drawReplacementEvidence == {
        ("DRAWONE", "Aster"): ("Ac", "Kd"), ("DRAWONE", "Beryl"): ("Ad", "Ks"),
    }
    renamed = tmp_path / "renamed.txt"
    renamed.write_bytes(source.read_bytes())
    assert importer.addImportFile(str(renamed))
    assert importer.runImport()[:2] == (0, 1)
    if not with_discards:
        capability = phh_export_capability(hand)
        assert not capability.supported and "no matching discard action" in capability.reason
    else:
        exported = export_hand_to_phh(hand)
        assert "AcKd" in exported and "AdKs" in exported
        from fpdb_3_legacy.phh_import import PHHDocument, build_hand, iter_documents

        output = tmp_path / "exported.phh"
        output.write_text(exported, encoding="utf-8")
        restored = build_hand(next(item for item in iter_documents(output) if isinstance(item, PHHDocument)))
        assert restored.drawReplacementEvidence == hand.drawReplacementEvidence
