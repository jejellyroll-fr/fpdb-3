import hashlib
import os
import sqlite3
from contextlib import closing

import pytest

from fpdb_3_legacy import import_recovery_snapshot
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.import_recovery_journal import capture_record
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_snapshot import UnverifiableIdentity, _revision, recovery_snapshot
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from tests.test_stars_room_boundaries_2163 import history


def _copy(config, destination):
    with closing(sqlite3.connect(config.get_db_parameters()["db-databaseName"])) as source:
        with closing(sqlite3.connect(destination)) as target:
            source.backup(target)


def _assert_wrong_room_is_conflicting(source, snapshot, config, parser):
    rejected = capture_record(source, "stars-com", 0, len(source.read_bytes()), "utf-8",
                              "PokerStars", "stars-r0", "partial", "rejected")
    with recovery_snapshot(snapshot, config, namespace="stars-com", room="PokerStars.FR") as lookup:
        result = preview_recovery(rejected, parser, lookup, parser_name="PokerStars", parser_version="stars-r1")
        assert result.status == "conflicting"
        with pytest.raises(UnverifiableIdentity):
            lookup("stars-com", "PokerStars.COM", "1002", 1)


def test_snapshot_rewrite_with_restored_mtime_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Example (value INTEGER)")
        db.execute("INSERT INTO Example VALUES (1)")
        db.commit()
    before = path.stat()
    monkeypatch.setattr(import_recovery_snapshot, "_CHECK_SNAPSHOT_CONTENT", True)
    original_digest = import_recovery_snapshot._snapshot_digest(path)
    with pytest.raises(UnverifiableIdentity, match="Snapshot changed"):
        with recovery_snapshot(path, None, namespace="stars-com", room="PokerStars.COM") as lookup:
            assert lookup.connection.execute("SELECT value FROM Example").fetchone() == (1,)
            with closing(sqlite3.connect(path)) as db:
                db.execute("UPDATE Example SET value=2")
                db.commit()
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = path.stat()
            assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
                before.st_ino, before.st_size, before.st_mtime_ns
            )
            assert import_recovery_snapshot._snapshot_digest(path) != original_digest


def test_revision_includes_tournament_results_and_player_caches():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript("""
            CREATE TABLE Hands (id, gametypeId, tourneyId);
            CREATE TABLE HandsPlayers (handId, playerId);
            CREATE TABLE Players (id);
            CREATE TABLE Gametypes (id, siteId);
            CREATE TABLE Sites (id, name);
            CREATE TABLE Tourneys (id, tourneyTypeId);
            CREATE TABLE TourneyTypes (id);
            CREATE TABLE TourneysPlayers (tourneyId, playerId, winnings);
            CREATE TABLE HudCache (playerId, n);
            INSERT INTO Hands VALUES (1, 2, 3);
            INSERT INTO HandsPlayers VALUES (1, 4);
            INSERT INTO Players VALUES (4);
            INSERT INTO Gametypes VALUES (2, 5);
            INSERT INTO Sites VALUES (5, 'Stars');
            INSERT INTO Tourneys VALUES (3, 6);
            INSERT INTO TourneyTypes VALUES (6);
            INSERT INTO TourneysPlayers VALUES (3, 4, 100);
            INSERT INTO HudCache VALUES (4, 1);
        """)
        original = _revision(connection, 1)
        connection.execute("UPDATE TourneysPlayers SET winnings=101")
        tournament_changed = _revision(connection, 1)
        assert tournament_changed != original
        connection.execute("UPDATE HudCache SET n=2")
        assert _revision(connection, 1) != tournament_changed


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
        (saved,) = lookup("stars-com", "PokerStars.COM", "1001", 1)
        assert saved.state.room == "PokerStars.COM"
        result = preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                  expected_revision=saved.revision)
        assert saved.state == result.new
        assert result.status == "unchanged"
        assert result.old is not None and result.new is not None
        assert preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                expected_revision="wrong").status == "conflicting"
        assert not lookup("stars-com", "PokerStars.COM", "1002", 1)
        with pytest.raises(UnverifiableIdentity):
            lookup("other", "PokerStars.COM", "1001", 1)
        with pytest.raises(sqlite3.OperationalError):
            lookup.connection.execute("DELETE FROM Hands")
        with pytest.raises(sqlite3.OperationalError):
            lookup.connection.execute("INSERT INTO Tourneys (id) VALUES (-999)")
    assert hashlib.sha256(snapshot.read_bytes()).digest() == before
    assert not list(tmp_path.glob("snapshot.sqlite-*"))
    _assert_wrong_room_is_conflicting(source, snapshot, legacy_config, parser)
    assert hashlib.sha256(snapshot.read_bytes()).digest() == before
    cursor = fresh_db.get_cursor()
    cursor.execute("INSERT INTO HudCache (gametypeId,playerId,styleKey,n) "
                   "SELECT h.gametypeId,p.playerId,'A000000',1 FROM Hands h "
                   "JOIN HandsPlayers p ON p.handId=h.id WHERE p.seatNo=1")
    fresh_db.commit()
    cache_edited = tmp_path / "cache.sqlite"
    _copy(legacy_config, cache_edited)
    with recovery_snapshot(cache_edited, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        (changed,) = lookup("stars-com", "PokerStars.COM", "1001", 1)
        assert changed.revision != saved.revision
    cursor.execute("UPDATE HandsPlayers SET totalProfit=totalProfit+1 WHERE seatNo=1")
    fresh_db.commit()
    edited = tmp_path / "edited.sqlite"
    _copy(legacy_config, edited)
    with recovery_snapshot(edited, legacy_config, namespace="stars-com", room="PokerStars.COM") as lookup:
        (changed,) = lookup("stars-com", "PokerStars.COM", "1001", 1)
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
            lookup("stars-com", "PokerStars.COM", "1001", 1)
    (tmp_path / "snapshot.sqlite-wal").write_bytes(b"pending")
    with pytest.raises(UnverifiableIdentity):
        with recovery_snapshot(snapshot, legacy_config, namespace="stars-com", room="PokerStars.COM"):
            pass
