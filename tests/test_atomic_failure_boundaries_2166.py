"""Rollback after real writes at each admission stage on disposable databases."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
TABLE_QUERIES = {
    'Hands': "SELECT * FROM Hands",
    'Players': "SELECT * FROM Players",
    'Gametypes': "SELECT * FROM Gametypes",
    'Tourneys': "SELECT * FROM Tourneys",
    'TourneyTypes': "SELECT * FROM TourneyTypes",
    'TourneysPlayers': "SELECT * FROM TourneysPlayers",
    'HandsPlayers': "SELECT * FROM HandsPlayers",
    'HandsActions': "SELECT * FROM HandsActions",
    'HandsSituations': "SELECT * FROM HandsSituations",
    'HandsStove': "SELECT * FROM HandsStove",
    'HudCache': "SELECT * FROM HudCache",
    'CardsCache': "SELECT * FROM CardsCache",
    'PositionsCache': "SELECT * FROM PositionsCache",
    'Sessions': "SELECT * FROM Sessions",
    'SessionsCache': "SELECT * FROM SessionsCache",
    'TourneysCache': "SELECT * FROM TourneysCache",
}
BOUNDARIES = (
    "prepInsert", "updateSessionsCache", "insertHands", "updateCardsCache", "updatePositionsCache",
    "updateHudCache", "insertHandsPlayers", "insertHandsActions", "store_hand_provenance",
)
DECLARATION = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
CONVERTED = SourceDeclaration("PokerBros", SourceKind.CONVERTED, network="Synthetic network",
                              producer="Synthetic converter", id_namespace="PokerBros original hand IDs",
                              preserves_source_ids=True)


def _snapshot(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        result = {}
        for table, query in TABLE_QUERIES.items():
            cursor.execute(query)
            result[table] = sorted((tuple(row) for row in cursor.fetchall()), key=repr)
        return result
    finally:
        db.disconnect()


def _import(config, source, sent, declaration=DECLARATION):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    importer.callHud = True
    importer.zmq_sender = Sender()
    try:
        assert importer.addImportFile(str(source), source_declaration=declaration)
        return importer.runImport()
    finally:
        importer.close()


@pytest.mark.parametrize("backend", ENGINES)
@pytest.mark.parametrize("declaration", [DECLARATION, CONVERTED], ids=["native", "converted"])
def test_failures_after_each_write_restore_all_business_rows(tmp_path, backend, declaration, monkeypatch):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        options = config.get_import_parameters()
        options["cacheSessions"] = True
        config.get_import_parameters = lambda: options
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-boundary-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        baseline = tmp_path / "baseline.txt"
        baseline.write_text(history("PokerStars", 1001), encoding="utf-8")
        sent = []
        assert _import(config, baseline, sent, declaration)[0] == 1
        # PokerStars-format offline rooms are never published to the live HUD.
        assert len(sent) == (1 if declaration.kind == SourceKind.NATIVE else 0)
        before = _snapshot(config)
        source = tmp_path / "tournaments.txt"
        source.write_text("\n".join(
            history("PokerStars", number).replace(
                "Hold'em No Limit ($0.05/$0.10 USD) -",
                "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
            ) for number in (1002, 1003)
        ), encoding="utf-8")
        original_bytes = source.read_bytes()
        for boundary in BOUNDARIES:
            import fpdb_3_legacy.hand_provenance as provenance

            owner = provenance if boundary == "store_hand_provenance" else Hand
            original = getattr(owner, boundary)
            reached = []

            def make_failure(original, reached, boundary):
                def fail_after(*args, **kwargs):
                    result = original(*args, **kwargs)
                    reached.append(True)
                    if boundary == "store_hand_provenance" or len(reached) == 2:
                        raise RuntimeError("synthetic failure after write")
                    return result
                return fail_after

            sent.clear()
            with monkeypatch.context() as patch:
                patch.setattr(owner, boundary, make_failure(original, reached, boundary))
                result = _import(config, source, sent, declaration)
            assert reached, boundary
            assert result[0] == 0 and result[4] == 1, boundary
            assert not sent, boundary
            assert _snapshot(config) == before, boundary
            assert source.read_bytes() == original_bytes
        assert _import(config, source, sent, declaration)[0] == 2
        assert len(sent) == (2 if declaration.kind == SourceKind.NATIVE else 0)
