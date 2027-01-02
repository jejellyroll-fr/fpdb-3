"""A declared PokerStars skin cannot belong to a conflicting network."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def test_stars_skin_rejects_conflicting_network_before_storage(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    parser.source_declaration = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, network="GGPoker")
    with pytest.raises(FpdbParseError, match="network"):
        parser.processHand(history("PokerStars", 1001))
    assert parser.provenance_counts == {SourceReason.CONFLICT.value: 1}

    parser.source_declaration = SourceDeclaration(
        "PokerStars.FR", SourceKind.NATIVE, network="PokerStars", id_namespace="stars-fr"
    )
    hand = parser.processHand(history("PokerStars", 1001))
    assert hand.sitename == "PokerStars.FR"
    assert hand.source_provenance.network == "PokerStars"
    assert hand.source_provenance.id_namespace == "stars-fr"


def test_conflicting_network_cannot_create_business_rows(tmp_path, importer, fresh_db):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001), encoding="utf-8")
    assert importer.addImportFile(
        str(path), source_declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, network="GGPoker")
    )
    assert importer.runImport()[0] == 0
    cursor = fresh_db.get_cursor()
    try:
        for query in ("SELECT COUNT(*) FROM Hands", "SELECT COUNT(*) FROM HandsPlayers",
                      "SELECT COUNT(*) FROM Tourneys", "SELECT COUNT(*) FROM HudCache"):
            cursor.execute(query)
            assert cursor.fetchone() == (0,)
    finally:
        cursor.close()


def test_network_conflict_on_disposable_engines(tmp_path):
    import os
    import tempfile
    from contextlib import ExitStack
    from pathlib import Path

    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config
    from tools.wave9_database_parity import _server

    engines = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
    assert all(engine in ("sqlite", "postgresql", "mariadb", "mysql") for engine in engines)
    root = Path(__file__).resolve().parents[1]
    for engine in engines:
        with ExitStack() as stack:
            profile = tmp_path / engine
            profile.mkdir()
            config = build_config(profile, config_file=root / "HUD_config.xml.example")
            if engine != "sqlite":
                directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-stars-", dir="/tmp"))
                params = stack.enter_context(_server(engine, Path(directory), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
                config.get_db_parameters().update(params)
            db = Database(config)
            try:
                db.recreate_tables()
                path = profile / "synthetic.txt"
                path.write_text(history("PokerStars", 1001), encoding="utf-8")
                importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
                importer.database.disconnect()
                importer.database = db
                try:
                    assert importer.addImportFile(
                        str(path), source_declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, network="GGPoker")
                    )
                    assert importer.runImport()[0] == 0
                    cursor = db.get_cursor()
                    try:
                        for table in ("Hands", "HandsPlayers", "Tourneys", "HudCache"):
                            cursor.execute(f"SELECT COUNT(*) FROM {table}")  # nosec B608
                            assert cursor.fetchone() == (0,)
                    finally:
                        cursor.close()
                finally:
                    importer.database = None
                    importer.close()
            finally:
                db.disconnect()
