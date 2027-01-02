"""Compare a recovery parse with independent clean imports on disposable SQL engines."""

import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import HandProvenance, SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser, state_from_hand
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_board_admission_2166 import _flop
from tests.test_stars_room_boundaries_2163 import history
from tools.wave9_database_parity import _server

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("engine", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
def test_recovery_parse_matches_clean_import(engine, tmp_path):
    assert engine in {"sqlite", "postgresql", "mariadb", "mysql"}
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    source = tmp_path / "synthetic.txt"
    hands = (history("PokerStars", 1201), _flop("As Kd 2c").replace("#1001", "#1202"))
    source.write_text("\n".join(hands), encoding="utf-8")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if engine != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-recovery-", dir="/tmp"))
            config.get_db_parameters().update(stack.enter_context(
                _server(engine, Path(directory), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY"))
            ))
        database = Database(config)
        stack.callback(database.disconnect)
        database.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = database
        try:
            assert importer.addImportFile(str(source), source_declaration=declaration)
            assert importer.runImport()[0] == 2
        finally:
            importer.database = None
            importer.close()
        cursor = database.get_cursor()
        cursor.execute("SELECT id,sourceProvenance FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        cursor.close()
        assert len(rows) == len(hands)
        parse = stars_recovery_parser(config, declaration)
        for (hand_id, provenance), text in zip(rows, hands, strict=True):
            stored = hand_factory(hand_id, config, database)
            stored.source_provenance = HandProvenance.from_record(json.loads(provenance))
            parsed = parse(text.encode(), "utf-8")
            assert parsed.status == "accepted"
            actual = state_from_hand(stored, "stars-com", stored=True)
            assert actual == parsed.state, (actual, parsed.state)
