"""Synthetic PokerStars draw lines retain their observed replacements in SQL."""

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
from tests.helpers.declared_history import NATIVE_POKERSTARS

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


def _history(separator):
    return """PokerStars Hand #991000001614: Single Draw 2-7 Lowball No Limit ($0.05/$0.10 USD) - 2025/01/01 12:00:00 ET
Table 'Synthetic' 6-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Hero ($10 in chips)
Seat 3: Beta ($10 in chips)
Hero: posts small blind $0.05
Beta: posts big blind $0.10
*** DEALING HANDS ***
Dealt to Hero [Ac Jd 5h 8s Kc]
Alpha: folds
Hero: calls $0.05
Beta: checks
""" + ("*** DRAW ***\n" if separator else "") + """Hero: discards 2 cards [5h 8s]
Dealt to Hero [Ac Jd Kc] [2h 7s]
Beta: stands pat
Hero: bets $0.10
Beta: calls $0.10
*** SHOW DOWN ***
Hero: shows [Ac Jd Kc 2h 7s] (a pair)
Beta: mucks hand
Hero collected $0.40 from pot
*** SUMMARY ***
Total pot $0.40 | Rake $0.00
"""


@pytest.mark.parametrize("backend", ENGINES)
@pytest.mark.parametrize("separator", [False, True])
def test_native_replacements_survive_restart_and_export(tmp_path, backend, separator):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-stars-draw-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            source = tmp_path / "synthetic.txt"
            source.write_text(_history(separator), encoding="utf-8")
            for expected in ((1, 0), (0, 1)):
                importer = Importer(None, {"testData": False, "threads": 1}, config)
                importer.database.disconnect()
                importer.database = db
                assert importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
                assert importer.runImport()[:2] == expected
            cursor = db.get_cursor()
            cursor.execute("SELECT id FROM Hands")
            (hand_id,) = cursor.fetchone()
        finally:
            db.disconnect()

        fresh = Database(config)
        try:
            hand = hand_factory(hand_id, config, fresh)
            assert hand.drawReplacementEvidence["DRAWONE", "Hero"] == ("2h", "7s")
            exported = export_hand_to_phh(hand)
            copy = tmp_path / "export.phh"
            copy.write_text(exported, encoding="utf-8")
            parsed = build_hand(next(item for item in iter_documents(copy) if isinstance(item, PHHDocument)))
            assert parsed.drawReplacementEvidence["DRAWONE", "Hero"] == ("2h", "7s")
        finally:
            fresh.disconnect()
