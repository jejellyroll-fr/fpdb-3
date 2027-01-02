"""Converted imports remain atomic across concurrent writers and failed inserts."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import Mock

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_origin_preview import preview_stars_origins
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_admission_rollback_boundaries_2166 import business_state
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
DECLARATION = SourceDeclaration("PokerBros", SourceKind.CONVERTED, network="Synthetic network",
                                producer="Synthetic converter", id_namespace="PokerBros original hand IDs",
                                preserves_source_ids=True)


def import_file(config, path, declaration, barrier=None, reporter=None):
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    if reporter is not None:
        importer.hand_data_reporter = reporter
    try:
        assert importer.addImportFile(str(path), source_declaration=declaration)
        if barrier is not None:
            barrier.wait(timeout=30)
        return importer.runImport()
    finally:
        importer.close()


def business_counts(db):
    result = counts(db)
    cursor = db.get_cursor()
    try:
        for table, query in (("HandsActions", "SELECT COUNT(*) FROM HandsActions"),
                             ("HandsSituations", "SELECT COUNT(*) FROM HandsSituations")):
            cursor.execute(query)
            result[table] = cursor.fetchone()[0]
    finally:
        cursor.close()
    return result


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
def test_converted_concurrency_conflict_and_rollback(tmp_path, backend, monkeypatch):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(TemporaryDirectory(prefix="fpdb-conv-atomic-", dir="/tmp" if os.name == "posix" else None))
            config.get_db_parameters().update(stack.enter_context(
                _server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY"))
            ))
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        sources = [tmp_path / f"worker-{index}.txt" for index in range(2)]
        for path in sources:
            path.write_text(history("PokerStars", 1001), encoding="utf-8")
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda path: import_file(config, path, DECLARATION, barrier)[:3], sources))
        assert sorted(results) == [(0, 1, 0), (1, 0, 0)]
        before = business_counts(db)
        before_rows = business_state(db)
        assert before["Hands"] == 1 and before["Tourneys"] == 0

        conflicting = replace(DECLARATION, id_namespace="Different synthetic namespace")
        preview = preview_stars_origins(sources[0].read_text(), config, conflicting, lookup_stored=db.stored_hand_identities)
        assert preview.counts["conflicting"] == 1 and business_counts(db) == before
        assert import_file(config, sources[0], conflicting)[:3] == (0, 0, 1)
        assert business_counts(db) == before
        assert business_state(db) == before_rows

        failure = tmp_path / "failure.txt"
        cash = "Hold'em No Limit ($0.05/$0.10 USD) -"
        tournament = "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -"
        failure.write_text("\n".join(history("PokerStars", number).replace(cash, tournament)
                                     for number in (1002, 1003)), encoding="utf-8")
        original = Hand.insertHands
        failed = []

        def fail_second(hand, *args, **kwargs):
            if int(hand.handid) == 1003:
                failed.append(True)
                raise RuntimeError("synthetic insertion failure")
            return original(hand, *args, **kwargs)

        reporter = Mock()
        with monkeypatch.context() as patch:
            patch.setattr(Hand, "insertHands", fail_second)
            assert import_file(config, failure, DECLARATION, reporter=reporter)[4] == 1
        reporter.report_hand_success.assert_not_called()
        assert failed and business_counts(db) == before
        assert business_state(db) == before_rows
        assert import_file(config, failure, DECLARATION)[:3] == (2, 0, 0)
        after = business_counts(db)
        assert after["Hands"] == 3 and after["Tourneys"] == 1
