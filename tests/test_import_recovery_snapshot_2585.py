import hashlib
import sqlite3
from contextlib import closing

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_journal import capture_record
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_snapshot import UnverifiableIdentity, recovery_snapshot
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from tests.test_stars_room_boundaries_2163 import history


def _copy(config, destination):
    with closing(sqlite3.connect(config.get_db_parameters()["db-databaseName"])) as source:
        with closing(sqlite3.connect(destination)) as target:
            source.backup(target)


def test_snapshot_scoped_lookup_and_revision_are_readonly(tmp_path, importer, fresh_db, legacy_config):
    source = tmp_path / "source.txt"
    text = history("PokerStars", 1001)
    source.write_text(text, encoding="utf-8")
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com")
    assert importer.addImportFile(str(source), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    snapshot = tmp_path / "snapshot.sqlite"
    _copy(legacy_config, snapshot)
    before = hashlib.sha256(snapshot.read_bytes()).digest()
    record = capture_record(source, "stars-com", 0, len(source.read_bytes()), "utf-8",
                            "PokerStars", "stars-r0", "partial", "partial")
    parser = stars_recovery_parser(legacy_config, declaration)
    with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        (saved,) = lookup("stars-com", "1001", 1)
        assert saved.state.room == "PokerStars.COM"
        result = preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                  expected_revision=saved.revision)
        assert result.status in {"unchanged", "recoverable"}
        assert result.old is not None and result.new is not None
        assert preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                expected_revision="wrong").status == "conflicting"
        assert lookup("stars-com", "1002", 1) == ()
        with pytest.raises(UnverifiableIdentity):
            lookup("other", "1001", 1)
        with pytest.raises(sqlite3.OperationalError):
            lookup.connection.execute("DELETE FROM Hands")
    assert hashlib.sha256(snapshot.read_bytes()).digest() == before
    assert not list(tmp_path.glob("snapshot.sqlite-*"))
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsPlayers SET totalProfit=totalProfit+1 WHERE seatNo=1")
    fresh_db.commit()
    edited = tmp_path / "edited.sqlite"
    _copy(legacy_config, edited)
    with recovery_snapshot(edited, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        (changed,) = lookup("stars-com", "1001", 1)
        assert changed.revision != saved.revision
        assert preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                expected_revision=saved.revision).status == "conflicting"


def test_unknown_origin_and_active_journal_are_refused(tmp_path, importer, legacy_config):
    source = tmp_path / "source.txt"
    source.write_text(history("PokerStars", 1001), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    snapshot = tmp_path / "snapshot.sqlite"
    _copy(legacy_config, snapshot)
    with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        with pytest.raises(UnverifiableIdentity):
            lookup("stars-com", "1001", 1)
    (tmp_path / "snapshot.sqlite-wal").write_bytes(b"pending")
    with pytest.raises(UnverifiableIdentity):
        with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM"):
            pass
