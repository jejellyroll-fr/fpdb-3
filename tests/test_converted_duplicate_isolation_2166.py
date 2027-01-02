"""Refused converted histories must not change an existing native hand."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_failure_boundaries_2166 import _snapshot
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


def import_source(config, path, declaration):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    importer.callHud = True
    importer.zmq_sender = Sender()
    try:
        assert importer.addImportFile(str(path), source_declaration=declaration)
        result = importer.runImport()
        return result, dict(importer.provenance_counts), sent
    finally:
        importer.close()


@pytest.mark.parametrize("backend", ENGINES)
def test_converted_collision_cannot_publish_or_change_native_rows(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-converted-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        native = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        converted = SourceDeclaration("PokerStars.COM", SourceKind.CONVERTED, producer="Synthetic converter")
        source = tmp_path / "native.txt"
        source.write_text(history("PokerStars", 92001), encoding="utf-8")
        result, _, sent = import_source(config, source, native)
        assert result[0] == 1 and len(sent) == 1
        before = _snapshot(config)
        converted_path = tmp_path / "converted.txt"
        converted_path.write_text(history("PokerStars", 92001).replace("Beryl", "Other"), encoding="utf-8")
        original_bytes = converted_path.read_bytes()
        result, reasons, sent = import_source(config, converted_path, converted)
        assert result[0] == 0 and reasons == {"conversion_requires_storage": 1}
        assert not sent and _snapshot(config) == before
        assert converted_path.read_bytes() == original_bytes

        # A conflicting explicit room cannot inherit the prior native declaration.
        foreign = tmp_path / "foreign.txt"
        foreign.write_text(history("MPLPoker", 92001), encoding="utf-8")
        result, reasons, sent = import_source(config, foreign, native)
        assert result[0] == 0 and reasons == {"conflicting_evidence": 1}
        assert not sent and _snapshot(config) == before

        result, _, sent = import_source(config, source, native)
        assert result[:2] == (0, 1) and not sent and _snapshot(config) == before
