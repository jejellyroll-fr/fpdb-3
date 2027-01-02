"""Synthetic recovery evidence. No live database or external history is used."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_journal import RecoveryJournal, capture_record, verify_record
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_snapshot import UnverifiableIdentity, recovery_snapshot
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from tests.test_import_recovery_snapshot_2585 import _copy
from tests.test_stars_room_boundaries_2163 import history


def test_relocation_rewrite_and_boundaries_survive_restart(tmp_path):
    source = tmp_path / "original" / "hands.txt"
    source.parent.mkdir()
    source.write_bytes(b"prefix|HAND-0001|suffix")
    record = capture_record(source, "native-A", 7, 9, "utf-8", "Parser", "r0", "partial", "partial")
    journal = RecoveryJournal(tmp_path, enabled=True)
    journal.add(record)
    restored, = RecoveryJournal(tmp_path, enabled=True).records()
    assert replace(restored, id=None) == record
    relocated = tmp_path / "moved" / "hands.txt"
    relocated.parent.mkdir()
    source.rename(relocated)
    assert verify_record(restored, (relocated,)) == ("relocated", relocated, b"HAND-0001")
    relocated.write_bytes(b"prefix|HAND-0001|SUFFIX")
    assert verify_record(restored, (relocated,)) == ("modified", None, None)
    relocated.write_bytes(b"prefix|HAND-0002|suffix")
    assert verify_record(restored, (relocated,)) == ("modified", None, None)
    relocated.write_bytes(b"prefix|HAND-0001|suffix")
    for offset in (6, 8):
        assert verify_record(replace(restored, offset=offset), (relocated,)) == ("modified", None, None)


def test_tournament_preview_preserves_all_rows_and_rechecks_origin_and_revision(tmp_path, importer, fresh_db, legacy_config):
    source = tmp_path / "tournament.txt"
    text = history("PokerStars", 1001).replace(
        "Hold'em No Limit ($0.05/$0.10 USD) -",
        "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
    )
    source.write_text(text, encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    assert importer.addImportFile(str(source), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    record = capture_record(source, "stars-com", 0, source.stat().st_size, "utf-8", "PokerStars",
                            "stars-r0", "partial", "partial")
    snapshot = tmp_path / "snapshot.sqlite"
    _copy(legacy_config, snapshot)
    digest = hashlib.sha256(snapshot.read_bytes()).digest()
    with closing(sqlite3.connect(legacy_config.get_db_parameters()["db-databaseName"])) as db:
        before = tuple(db.iterdump())
        with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
            saved, = lookup("stars-com", "PokerStars.COM", "1001", 1)
            result = preview_recovery(record, stars_recovery_parser(legacy_config, declaration), lookup,
                                      parser_name="PokerStars", parser_version="stars-r1", expected_revision=saved.revision)
            assert result.status == "unchanged"
            assert result.old == result.new
            assert result.new.tournament == "987654321"
        with recovery_snapshot(snapshot, legacy_config, namespace="other-origin", room="PokerStars.COM") as lookup:
            with pytest.raises(UnverifiableIdentity):
                lookup("other-origin", "PokerStars.COM", "1001", 1)
        assert tuple(db.iterdump()) == before
    assert hashlib.sha256(snapshot.read_bytes()).digest() == digest
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsPlayers SET totalProfit=totalProfit+1 WHERE seatNo=1")
    fresh_db.commit()
    corrected = tmp_path / "corrected.sqlite"
    _copy(legacy_config, corrected)
    with recovery_snapshot(corrected, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        result = preview_recovery(record, stars_recovery_parser(legacy_config, declaration), lookup,
                                  parser_name="PokerStars", parser_version="stars-r1", expected_revision=saved.revision)
        assert result.status == "conflicting"
