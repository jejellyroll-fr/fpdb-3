"""Converted Stars-format hands require explicit original-ID evidence."""

import os
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.import_origin_preview import preview_stars_origins
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
DECLARATION = SourceDeclaration("PokerBros", SourceKind.CONVERTED, producer="Synthetic converter",
                                network="Synthetic network", id_namespace="PokerBros original hand IDs",
                                preserves_source_ids=True)


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
def test_attested_conversion_preview_import_and_reload(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(TemporaryDirectory(prefix="fpdb-conversion-", dir="/tmp" if os.name == "posix" else None))
            config.get_db_parameters().update(stack.enter_context(
                _server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY"))
            ))
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        source = tmp_path / "synthetic.txt"
        source.write_text(history("PokerStars", 1001), encoding="utf-8")
        preview = preview_stars_origins(source.read_text(), config, DECLARATION, lookup_stored=db.stored_hand_identities)
        assert preview.counts["declared"] == 1
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = db
        try:
            assert importer.addImportFile(str(source), "PokerStars", source_declaration=DECLARATION)
            assert importer.runImport()[0] == 1
            cursor = db.get_cursor()
            try:
                cursor.execute("SELECT h.id, s.name FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                               "JOIN Sites s ON s.id=g.siteId")
                hand_id, site = cursor.fetchone()
            finally:
                cursor.close()
            assert site == "PokerBros"
            decision = load_hand_provenance(db, hand_id)
            assert decision.resolved and decision.kind == SourceKind.CONVERTED
            assert decision.id_namespace == DECLARATION.id_namespace
            assert decision.network == DECLARATION.network
            assert decision.source_hand_id == "1001" and "original_id_attestation" in decision.evidence
        finally:
            importer.database = None
            importer.close()
        fresh = Database(config)
        try:
            assert load_hand_provenance(fresh, hand_id) == decision
        finally:
            fresh.disconnect()


def test_conversion_requires_attestation_and_rejects_conflicting_headers(legacy_config):
    for declaration in (replace(DECLARATION, preserves_source_ids=False), replace(DECLARATION, id_namespace=None)):
        parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=declaration)
        with pytest.raises(FpdbParseError, match="lossless provenance"):
            parser.processHand(history("PokerStars", 1001))
        assert parser.provenance_counts == {SourceReason.REFUSED.value: 1}
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=DECLARATION)
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(history("PokerMaster", 1001))


@pytest.mark.parametrize("token", ["01001", "9223372036854775808"])
def test_conversion_refuses_ids_that_cannot_be_stored_losslessly(legacy_config, token):
    text = history("PokerStars", 1001).replace("#1001:", f"#{token}:", 1)
    preview = preview_stars_origins(text, legacy_config, DECLARATION)
    assert preview.counts["declared"] == 0
    assert preview.counts["conflicting"] + preview.counts["unsupported"] == 1


@pytest.mark.parametrize("declaration,changed,expected", [
    (replace(DECLARATION, producer="Another synthetic converter"), False, "duplicate"),
    (replace(DECLARATION, id_namespace="Different ID system"), False, "conflicting"),
    (replace(DECLARATION, network="Different network"), False, "conflicting"),
    (DECLARATION, True, "conflicting"),
])
def test_conversion_reimport_after_restart_preserves_identity(
    tmp_path, legacy_config, importer, fresh_db, declaration, changed, expected
):
    source = tmp_path / "first.txt"
    source.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(source), source_declaration=DECLARATION)
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    repeat = tmp_path / "repeat.txt"
    repeat.write_text(source.read_text().replace("Aster", "OtherA") if changed else source.read_text())
    restarted = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
    try:
        preview = preview_stars_origins(repeat.read_text(), legacy_config, declaration,
                                       lookup_stored=restarted.database.stored_hand_identities)
        assert preview.counts[expected] == 1
        assert counts(fresh_db) == before
        assert restarted.addImportFile(str(repeat), source_declaration=declaration)
        result = restarted.runImport()
        assert result[:3] == ((0, 1, 0) if expected == "duplicate" else (0, 0, 1))
        assert counts(fresh_db) == before
    finally:
        restarted.close()
