"""Synthetic KingsClub 2-7 Razz histories retain rule-specific showdown values."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy import derived_stats_allin
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_1581_TEST_ENGINES", "").split(","))]


HISTORY = """#1581001: Limit 2-7 Razz - 0.04/0.08
2026-01-01 12:00:00
Table 'Synthetic' 2-max
Seat 1: Aster ($10)
Seat 2: Beryl ($10)
Aster: posts ante $0.01
Beryl: posts ante $0.01
*** 3RD STREET ***
Dealt to Aster: [As 2d 3c]
Dealt to Beryl: [4h]
Aster bets $0.04
Beryl calls $0.04
*** 4TH STREET ***
Dealt to Aster: [4s]
Dealt to Beryl: [6h]
Aster checks
Beryl checks
*** 5TH STREET ***
Dealt to Aster: [5h]
Dealt to Beryl: [8d]
Aster checks
Beryl checks
*** 6TH STREET ***
Dealt to Aster: [7c]
Dealt to Beryl: [9s]
Aster checks
Beryl checks
*** 7TH STREET ***
Dealt to Aster: [Kd]
Aster checks
Beryl checks
*** SHOW DOWN ***
Aster shows [As 2d 3c 4s 5h 7c Kd]
Beryl shows [2c 3d 4c 4h 6h 8d 9s]
Aster wins (0.10) from pot
*** SUMMARY ***
Total pot 0.10 | Rake 0
"""


@pytest.mark.parametrize("backend", ENGINES)
def test_native_27_razz_showdown_survives_reload_without_external_evaluator(tmp_path, backend, monkeypatch):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-razz-", dir="/tmp"))
            config.get_db_parameters().update(stack.enter_context(
                _server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY"))
            ))
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        _check_showdown(tmp_path, config, db, monkeypatch)


def _check_showdown(tmp_path, config, fresh_db, monkeypatch):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY, encoding="utf-8")
    parsed = KingsClub(config, in_path=str(source), autostart=True).getProcessedHands()
    assert len(parsed) == 1 and parsed[0].gametype["category"] == "27_razz"
    declaration = SourceDeclaration("KingsClub", SourceKind.NATIVE)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = fresh_db
    try:
        assert importer.addImportFile(str(source), "KingsClub", source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 0)
    finally:
        importer.database = None
        importer.close()
    fresh_db.commit()
    fresh_db.disconnect()
    reopened = Database(config)
    try:
        _check_reload(config, reopened, monkeypatch)
        # Release PostgreSQL's read locks before the importer opens its own
        # connection and checks the schema.
        reopened.commit()
        _check_disabled_import(source, config, reopened, declaration)
    finally:
        reopened.disconnect()


def _check_disabled_import(source, config, db, declaration):
    source.write_text(HISTORY.replace("#1581001", "#1581002"), encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(source), "KingsClub", source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 0)
    finally:
        importer.database = None
        importer.close()
    db.commit()
    cursor = db.get_cursor()
    try:
        def facts(number):
            cursor.execute(
                "SELECT p.name,s.streetId,s.hiLo,s.rankId,s.value,s.cards FROM HandsStove s "
                "JOIN Hands h ON h.id=s.handId JOIN Players p ON p.id=s.playerId "
                f"WHERE h.siteHandNo={number} ORDER BY p.name,s.streetId"
            )
            values = list(cursor.fetchall())
            cursor.execute(
                "SELECT p.name,hp.totalProfit FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
                f"JOIN Players p ON p.id=hp.playerId WHERE h.siteHandNo={number} ORDER BY p.name"
            )
            return values, list(cursor.fetchall())

        assert facts(1581001) == facts(1581002)
    finally:
        cursor.close()


def _check_reload(config, fresh_db, monkeypatch):
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        cursor.execute(
            "SELECT p.name,s.hiLo,s.rankId,s.value,s.cards FROM HandsStove s "
            "JOIN Players p ON p.id=s.playerId ORDER BY p.name,s.streetId"
        )
        stored = cursor.fetchall()
        assert stored
        hand = hand_factory(hand_id, config, fresh_db)
        monkeypatch.setattr(derived_stats_allin, "pokereval", None)
        hand.prepInsert(fresh_db)
        hand.assembleHand()
        cursor.execute("SELECT playerId,streetId,boardId,hiLo,rankId,value,cards FROM HandsStove")
        assert sorted(tuple(row) for row in cursor.fetchall()) == sorted(tuple(row[1:8]) for row in hand.handsstove)
        final = {name: (side, value, cards) for name, side, _, value, cards in stored}
        assert final == {"Aster": ("l", 0x53210, "75432"), "Beryl": ("l", 0x64210, "86432")}
        cursor.execute(
            "SELECT p.name,hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId ORDER BY p.name"
        )
        assert list(cursor.fetchall()) == [("Aster", 5), ("Beryl", -5)]
    finally:
        cursor.close()
