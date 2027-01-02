"""A failure after any import write stage must leave business tables unchanged."""

import os
import tempfile
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
STAGES = [
    "prepInsert",
    "assembleHand",
    "getHandId",
    "updateSessionsCache",
    "insertHands",
    "updateCardsCache",
    "updatePositionsCache",
    "updateHudCache",
    "insertHandsPlayers",
    "insertPlayerAutoNotes",
    "updateTourneyResults",
    "insertHandsActions",
    "insertHandsStove",
    "insertHandsSituations",
    "insertHandStates",
    "insertHandsShowdown",
    "insertHandsCashout",
    "store_hand_provenance",
    "store_replacements",
]


def business_state(db):
    cursor = db.get_cursor()
    if db.backend == db.SQLITE:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    elif db.backend == db.PGSQL:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema() "
            "AND table_type='BASE TABLE'"
        )
    else:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE() AND table_type='BASE TABLE'"
        )
    tables = [row[0] for row in cursor.fetchall() if row[0].casefold() not in {"files", "importlogs"}]
    result = {}
    for table in tables:
        quote = '"' if db.backend in (db.SQLITE, db.PGSQL) else "`"
        quoted = quote + table.replace(quote, quote * 2) + quote
        cursor.execute(f"SELECT * FROM {quoted}")
        result[table] = sorted(cursor.fetchall(), key=repr)
    return result


@pytest.mark.parametrize("stage", STAGES)
def test_failure_after_write_stage_rolls_back(tmp_path, importer, fresh_db, monkeypatch, stage):
    from fpdb_3_legacy import draw_replacement_storage, hand_provenance

    seed = tmp_path / "existing.txt"
    seed.write_text(history("PokerStars", 1000), encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    assert importer.addImportFile(str(seed), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    before = business_state(fresh_db)
    owner = (
        hand_provenance
        if stage == "store_hand_provenance"
        else (draw_replacement_storage if stage == "store_replacements" else Hand)
    )
    original = getattr(owner, stage)
    reached = []

    def fail_after_write(*args, **kwargs):
        original(*args, **kwargs)
        reached.append(True)
        raise RuntimeError("synthetic failure after " + stage)

    monkeypatch.setattr(owner, stage, fail_after_write)
    importer.hand_data_reporter = MagicMock()
    sender = MagicMock()
    monkeypatch.setattr(import_module("fpdb_3_legacy.Importer"), "ZMQSender", sender)
    importer.callHud = True
    path = tmp_path / "tournament.txt"
    path.write_text(
        history("PokerStars", 1001).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        ),
        encoding="utf-8",
    )
    assert importer.addImportFile(str(path), source_declaration=declaration)
    result = importer.runImport()
    assert result[0] == 0
    assert reached
    assert business_state(fresh_db) == before
    importer.hand_data_reporter.report_hand_success.assert_not_called()
    sender.assert_not_called()

    monkeypatch.setattr(owner, stage, original)
    importer.callHud = False
    retry = tmp_path / "retry.txt"
    retry.write_bytes(path.read_bytes())
    assert importer.addImportFile(str(retry), source_declaration=declaration)
    assert importer.runImport()[0] == 1


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
@pytest.mark.parametrize("converted", [False, True], ids=["native", "converted"])
def test_rollback_stages_on_disposable_backends(tmp_path, monkeypatch, backend, converted):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-rollback-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            importer = Importer(None, {"testData": False, "threads": 1}, config)
            importer.database.disconnect()
            importer.database = db
            declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
            incoming = (
                SourceDeclaration(
                    "PokerBros", SourceKind.CONVERTED, network="Synthetic network",
                    producer="Synthetic converter", id_namespace="PokerBros original hand IDs",
                    preserves_source_ids=True,
                )
                if converted else declaration
            )
            seed = tmp_path / "existing.txt"
            seed.write_text(history("PokerStars", 1000), encoding="utf-8")
            assert importer.addImportFile(str(seed), source_declaration=declaration)
            assert importer.runImport()[0] == 1
            before = business_state(db)
            sample = history("PokerStars", 1001).replace(
                "Hold'em No Limit ($0.05/$0.10 USD) -",
                "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
            )
            for stage in STAGES:
                from fpdb_3_legacy import draw_replacement_storage, hand_provenance

                owner = (
                    hand_provenance
                    if stage == "store_hand_provenance"
                    else (draw_replacement_storage if stage == "store_replacements" else Hand)
                )
                original = getattr(owner, stage)
                reached = []

                def fail_after_write(*args, **kwargs):
                    original(*args, **kwargs)
                    reached.append(True)
                    raise RuntimeError("synthetic failure after " + stage)

                path = tmp_path / (stage + ".txt")
                path.write_text(sample, encoding="utf-8")
                with monkeypatch.context() as patch:
                    patch.setattr(owner, stage, fail_after_write)
                    sender = MagicMock()
                    patch.setattr(import_module("fpdb_3_legacy.Importer"), "ZMQSender", sender)
                    importer.hand_data_reporter = MagicMock()
                    importer.callHud = True
                    assert importer.addImportFile(str(path), source_declaration=incoming)
                    assert importer.runImport()[0] == 0
                    assert reached, stage
                    assert business_state(db) == before, stage
                    importer.hand_data_reporter.report_hand_success.assert_not_called()
                    sender.assert_not_called()
                importer.callHud = False
        finally:
            db.disconnect()
