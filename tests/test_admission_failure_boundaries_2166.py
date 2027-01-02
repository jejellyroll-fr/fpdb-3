"""Verify rollback after each import write phase on disposable databases."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "Hands", "Players", "Gametypes", "Tourneys", "TourneyTypes", "TourneysPlayers",
    "HandsPlayers", "HandsActions", "HandsPots", "Boards", "BoardFeatures",
    "HandsSituations", "HandStates", "HandsShowdown", "HandsCashout", "HandsStove",
    "HudCache", "CardsCache", "PositionsCache", "SessionsCache", "Sessions",
)
PHASES = (
    "prepInsert", "updateSessionsCache", "insertHands", "updateCardsCache",
    "updatePositionsCache", "updateHudCache", "insertHandsPlayers", "insertPlayerAutoNotes",
    "updateTourneyResults", "insertHandsActions", "insertHandsStove", "insertHandsSituations",
    "insertHandStates", "insertHandsShowdown", "insertHandsCashout",
)


BUSINESS_QUERIES = {
    "Hands": "SELECT * FROM Hands",
    "Players": "SELECT * FROM Players",
    "Gametypes": "SELECT * FROM Gametypes",
    "Tourneys": "SELECT * FROM Tourneys",
    "TourneyTypes": "SELECT * FROM TourneyTypes",
    "TourneysPlayers": "SELECT * FROM TourneysPlayers",
    "HandsPlayers": "SELECT * FROM HandsPlayers",
    "HandsActions": "SELECT * FROM HandsActions",
    "HandsPots": "SELECT * FROM HandsPots",
    "Boards": "SELECT * FROM Boards",
    "BoardFeatures": "SELECT * FROM BoardFeatures",
    "HandsSituations": "SELECT * FROM HandsSituations",
    "HandStates": "SELECT * FROM HandStates",
    "HandsShowdown": "SELECT * FROM HandsShowdown",
    "HandsCashout": "SELECT * FROM HandsCashout",
    "HandsStove": "SELECT * FROM HandsStove",
    "HudCache": "SELECT * FROM HudCache",
    "CardsCache": "SELECT * FROM CardsCache",
    "PositionsCache": "SELECT * FROM PositionsCache",
    "SessionsCache": "SELECT * FROM SessionsCache",
    "Sessions": "SELECT * FROM Sessions",
}

def failure_after_write(original, reached):
    def fail(self, *args, **kwargs):
        original(self, *args, **kwargs)
        reached.append(True)
        raise RuntimeError("synthetic phase failure")
    return fail


def business_rows(database):
    cursor = database.get_cursor()
    try:
        rows = {}
        for table in TABLES:
            # Fixed table names above, never user input.
            cursor.execute(BUSINESS_QUERIES[table])
            rows[table] = sorted(cursor.fetchall(), key=repr)
        return rows
    finally:
        cursor.close()
        database.rollback()


def run_import(config, path, *, observe=False):
    database = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = database
    reporter, sender = Mock(), Mock()
    if observe:
        importer.hand_data_reporter = reporter
        importer.callHud = True
        importer.zmq_sender = sender
    try:
        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
        assert importer.addImportFile(str(path), source_declaration=declaration)
        result = importer.runImport()
        return result, reporter, sender
    finally:
        importer.close()


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mariadb", "mysql84"])
def test_each_write_phase_rolls_back_and_retry_is_clean(tmp_path, backend, request, monkeypatch):
    if backend == "sqlite":
        config = request.getfixturevalue("legacy_config")
        database = request.getfixturevalue("fresh_db")
    else:
        config, database = open_disposable_server(tmp_path, backend, ROOT)
        database.recreate_tables()
    try:
        seed = tmp_path / "seed.txt"
        seed.write_text(history("PokerStars", 9001), encoding="utf-8")
        assert run_import(config, seed)[0][0] == 1
        before = business_rows(database)
        path = tmp_path / "tournament.txt"
        path.write_text(history("PokerStars", 1001).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        ), encoding="utf-8")
        for phase in PHASES:
            original = getattr(Hand, phase)
            reached = []

            fail_after_write = failure_after_write(original, reached)

            with monkeypatch.context() as patch:
                patch.setattr(Hand, phase, fail_after_write)
                result, reporter, sender = run_import(config, path, observe=True)
            assert reached, (phase, result)
            assert result[4] == 1, phase
            reporter.report_hand_success.assert_not_called()
            sender.send_hand_id.assert_not_called()
            assert business_rows(database) == before, phase
        result, reporter, sender = run_import(config, path, observe=True)
        assert result[0] == 1
        reporter.report_hand_success.assert_called_once()
        sender.send_hand_id.assert_called_once()
        after = business_rows(database)
        assert len(after["Hands"]) == len(before["Hands"]) + 1
        assert len(after["Tourneys"]) == len(before["Tourneys"]) + 1
        assert run_import(config, path)[0][:2] == (0, 1)
        assert business_rows(database) == after
    finally:
        if backend != "sqlite":
            try:
                database.drop_tables()
            finally:
                database.disconnect()
