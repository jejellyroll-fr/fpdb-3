import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, resolve_provenance
from tools import audit_hand_provenance
from tools.audit_hand_provenance import AuditError, audit_snapshot, summarize


def snapshot(path):
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE Settings(version INTEGER);
            INSERT INTO Settings VALUES (171);
            CREATE TABLE Sites(id INTEGER, name TEXT);
            INSERT INTO Sites VALUES (1,'Room A'), (2,'Room B');
            CREATE TABLE Gametypes(id INTEGER, siteId INTEGER);
            INSERT INTO Gametypes VALUES (1,1), (2,2);
            CREATE TABLE Hands(id INTEGER, siteHandNo INTEGER, gametypeId INTEGER, tourneyId INTEGER, heroSeat INTEGER);
            INSERT INTO Hands VALUES (1,100,1,NULL,1), (2,100,2,NULL,1), (3,100,1,NULL,2), (4,200,99,999,1);
            CREATE TABLE Players(id INTEGER, siteId INTEGER);
            INSERT INTO Players VALUES (1,1), (2,2);
            CREATE TABLE HandsPlayers(handId INTEGER, playerId INTEGER);
            INSERT INTO HandsPlayers VALUES (1,1), (2,2), (3,2), (999,999);
            CREATE TABLE Tourneys(id INTEGER, tourneyTypeId INTEGER);
            CREATE TABLE TourneyTypes(id INTEGER, siteId INTEGER);
        """)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_stored_provenance_is_compared_without_disclosing_claims(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("ALTER TABLE Hands ADD COLUMN sourceProvenance TEXT")
        records = [
            json.dumps(resolve_provenance(text_format="test", declaration=SourceDeclaration(" room a ", SourceKind.NATIVE)).to_record()),
            json.dumps(resolve_provenance(text_format="test", header_room="Room A").to_record()),
            json.dumps(resolve_provenance(text_format="test").to_record()),
            '{"version":1,"version":1,"room":"Room B","reason":"declared"}',
        ]
        db.executemany("UPDATE Hands SET sourceProvenance=? WHERE id=?", ((raw, i) for i, raw in enumerate(records, 1)))
        db.execute("INSERT INTO Hands VALUES (5,300,1,NULL,1,NULL)")
        db.execute("INSERT INTO Hands VALUES (6,301,1,NULL,1,?)", ("x" * 16385,))
        db.execute("INSERT INTO Hands VALUES (7,302,1,NULL,1,CAST(x'ff' AS TEXT))")
        db.execute("INSERT INTO Hands VALUES (8,303,1,NULL,1,?)", (b"{}",))
        db.execute("INSERT INTO Hands VALUES (9,304,1,NULL,1,?)", ('{"version":1,"room":"Room A","reason":"declared"}',))
        db.execute("INSERT INTO Hands VALUES (10,305,1,NULL,1,?)", ("\0" + "x" * 70000,))
        db.commit()
    before = digest(path)
    report = audit_snapshot(path)
    assert report["stored_provenance"] == {
        "coverage": "available", "confidence": "declaration-based candidates",
        "missing": 1, "invalid": 6, "unverifiable": 1,
        "compared": 2, "room_mismatch_candidates": 1,
    }
    assert digest(path) == before
    output = json.dumps(report) + summarize(report)
    assert "Room A" not in output and "Room B" not in output


def test_stored_provenance_unavailable_and_utf16_snapshot(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    before = digest(path)
    assert audit_snapshot(path)["stored_provenance"]["coverage"] == "unavailable"
    assert digest(path) == before

    encoded = tmp_path / "utf16.sqlite"
    with closing(sqlite3.connect(encoded)) as db:
        db.execute("PRAGMA encoding='UTF-16le'")
        db.executescript("""
            CREATE TABLE Sites(id INTEGER, name TEXT);
            INSERT INTO Sites VALUES (1,'Room A');
            CREATE TABLE Gametypes(id INTEGER, siteId INTEGER);
            INSERT INTO Gametypes VALUES (1,1);
            CREATE TABLE Hands(id INTEGER, gametypeId INTEGER, sourceProvenance TEXT);
        """)
        record = resolve_provenance(text_format="test", declaration=SourceDeclaration("Room A", SourceKind.NATIVE))
        db.execute("INSERT INTO Hands VALUES (1,1,?)", (json.dumps(record.to_record()),))
        db.commit()
    before = digest(encoded)
    assert audit_snapshot(encoded)["stored_provenance"]["compared"] == 1
    assert digest(encoded) == before


def test_snapshot_rewrite_with_restored_mtime_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    before = path.stat()
    monkeypatch.setattr(audit_hand_provenance, "_CHECK_SNAPSHOT_CONTENT", True)
    original_digest = audit_hand_provenance._snapshot_digest(path)
    evidence = audit_hand_provenance._evidence

    def rewrite(*args):
        result = evidence(*args)
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE Settings SET version=172")
            db.commit()
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = path.stat()
        assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
            before.st_ino, before.st_size, before.st_mtime_ns
        )
        assert audit_hand_provenance._snapshot_digest(path) != original_digest
        return result

    monkeypatch.setattr(audit_hand_provenance, "_evidence", rewrite)
    with pytest.raises(AuditError, match="Snapshot changed"):
        audit_snapshot(path)


def test_readonly_aggregate_and_independent_evidence(tmp_path):
    path = tmp_path / "private.sqlite"
    snapshot(path)
    evidence = tmp_path / "private.jsonl"
    evidence.write_text(
        "\n".join(
            json.dumps(item)
            for item in [
                {"hand_id": 1, "room": "Room B", "confidence": "explicit", "expected_legacy_id": 101},
                {"hand_id": 2, "room": "Room A", "confidence": "candidate"},
                {"hand_id": 999, "room": "Room A", "confidence": "explicit"},
            ]
        )
    )
    before = digest(path)
    report = audit_snapshot(path, evidence)
    assert audit_snapshot(path, evidence) == report
    assert digest(path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["private.jsonl", "private.sqlite"]
    assert report["schema_version"] == 171
    assert report["checks"]["missing_hand_game"]["count"] == 1
    assert report["checks"]["missing_hand_player_playerid"]["count"] == 1
    assert report["checks"]["cross_site_id_groups"] == {
        "coverage": "complete",
        "confidence": "candidate",
        "count": 1,
    }
    assert report["checks"]["player_site_mismatch"]["count"] == 1
    assert report["independent_evidence"] == {
        "coverage": "supplied",
        "matched": 2,
        "unverifiable": 1,
        "explicit_room_conflicts": 1,
        "room_candidates": 1,
        "possible_id_mismatches": 1,
        "id_mismatch_candidates": 0,
        "by_confidence": {
            "explicit": {"matched": 1, "unverifiable": 1, "room_conflicts": 1, "id_mismatches": 1},
            "candidate": {"matched": 1, "unverifiable": 0, "room_conflicts": 1, "id_mismatches": 0},
        },
    }
    output = json.dumps(report) + summarize(report)
    assert all(value not in output for value in (str(path), "Room A", "Room B", str(evidence)))


def test_old_schema_and_missing_inputs_fail_safely(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    report = audit_snapshot(path)
    assert report["schema_version"] is None
    assert report["checks"]["hands"]["count"] == 0
    assert report["checks"]["player_site_mismatch"]["coverage"] == "unavailable"
    missing = tmp_path / "missing.sqlite"
    with pytest.raises(OSError):
        audit_snapshot(missing)
    assert not missing.exists()
    (tmp_path / "old.sqlite-wal").write_bytes(b"pending")
    with pytest.raises(AuditError):
        audit_snapshot(path)


def test_cli_refusal_does_not_disclose_inputs(tmp_path):
    script = Path(__file__).resolve().parents[1] / "tools" / "audit_hand_provenance.py"
    missing = tmp_path / "sensitive.sqlite"
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(
        [sys.executable, str(script), "--database", str(missing)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 1
    assert str(missing) not in result.stderr
    assert not missing.exists()


def test_duplicate_evidence_is_refused(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "evidence.jsonl"
    evidence.write_text('{"hand_id":1}\n{"hand_id":1}\n')
    with pytest.raises(AuditError):
        audit_snapshot(path, evidence)


@pytest.mark.parametrize("record", [
    b'{"hand_id":1,"room":"Room A","room":"Room B","confidence":"explicit"}',
    b'{"hand_id":1,"extra":{"a":1,"a":2}}',
    b'{"hand_id":1,"extra":NaN}',
    b'{"hand_id":1,"room":"\xff"}',
    b'{"hand_id":1,"extra":"' + b'x' * 65536 + b'"}',
    b' ' * 65537,
])
def test_ambiguous_or_oversized_evidence_is_refused_without_writes(tmp_path, record):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "evidence.jsonl"
    evidence.write_bytes(record)
    before = digest(path)
    with pytest.raises(AuditError, match="Invalid or repeated evidence record"):
        audit_snapshot(path, evidence)
    assert digest(path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["evidence.jsonl", "snapshot.sqlite"]


def test_evidence_preserves_identifier_representation_and_unicode(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "evidence.jsonl"
    evidence.write_text('{"hand_id":1,"room":"Rööm A","expected_legacy_id":"00100"}', encoding="utf-8")
    report = audit_snapshot(path, evidence)["independent_evidence"]
    assert report["room_candidates"] == 1
    assert report["id_mismatch_candidates"] == 1


def test_id_evidence_is_independent_of_room_and_confidence(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "evidence.jsonl"
    evidence.write_text(
        '{"hand_id":4,"expected_legacy_id":201,"confidence":"explicit"}\n'
        '{"hand_id":1,"expected_legacy_id":101,"confidence":"candidate"}\n'
    )
    counts = audit_snapshot(path, evidence)["independent_evidence"]
    assert counts["possible_id_mismatches"] == 1
    assert counts["id_mismatch_candidates"] == 1
    assert counts["by_confidence"]["explicit"]["id_mismatches"] == 1
    assert counts["by_confidence"]["candidate"]["id_mismatches"] == 1


def test_partial_schema_still_compares_room(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(
            "CREATE TABLE Hands(id INTEGER, gametypeId INTEGER); INSERT INTO Hands VALUES(1,1);"
            "CREATE TABLE Gametypes(id INTEGER, siteId INTEGER); INSERT INTO Gametypes VALUES(1,1);"
            "CREATE TABLE Sites(id INTEGER, name TEXT); INSERT INTO Sites VALUES(1,'Room A');"
        )
    evidence = tmp_path / "evidence.jsonl"
    evidence.write_text('{"hand_id":1,"room":"Room B","confidence":"explicit"}')
    assert audit_snapshot(path, evidence)["independent_evidence"]["explicit_room_conflicts"] == 1


def test_room_name_comparison_ignores_case_and_outer_whitespace_only(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "evidence.jsonl"
    evidence.write_text("\n".join(json.dumps(record) for record in (
        {"hand_id": 1, "room": "  rOoM a  ", "confidence": "explicit"},
        {"hand_id": 2, "room": "Room A", "confidence": "explicit"},
        {"hand_id": 3, "room": "Room A FR", "confidence": "candidate"},
    )))
    report = audit_snapshot(path, evidence)["independent_evidence"]
    assert report["matched"] == 3
    assert report["explicit_room_conflicts"] == 1
    assert report["room_candidates"] == 1


@pytest.mark.parametrize("record", [
    '{"hand_id":1,"room":"  ","confidence":"explicit"}',
    '[' * 2000 + '0' + ']' * 2000,
])
def test_invalid_evidence_has_safe_actionable_error(tmp_path, record):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "secret.jsonl"
    evidence.write_text(record)
    script = Path(__file__).resolve().parents[1] / "tools" / "audit_hand_provenance.py"
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(
        [sys.executable, str(script), "--database", str(path), "--evidence", str(evidence)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "Invalid or repeated evidence" in result.stderr
    assert str(path) not in result.stderr and str(evidence) not in result.stderr


def test_symlink_loop_and_journal_are_safe(tmp_path):
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    with pytest.raises(AuditError, match="symlink loop"):
        audit_snapshot(loop)
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    Path(str(path) + "-wal").write_bytes(b"pending")
    with pytest.raises(AuditError, match="nonempty journal or WAL"):
        audit_snapshot(path)


@pytest.mark.parametrize("replace", [False, True])
def test_evidence_changed_during_audit_is_refused(tmp_path, monkeypatch, replace):
    from tools import audit_hand_provenance as audit

    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "private.jsonl"
    original = b'{"hand_id":1,"room":"Room A"}\n'
    evidence.write_bytes(original)
    before = digest(path)
    parse = audit._evidence_record

    def change_after_read(line, seen):
        changed = original.replace(b"Room A", b"Room B")
        if replace:
            replacement = tmp_path / "replacement.jsonl"
            replacement.write_bytes(changed)
            try:
                replacement.replace(evidence)
            except PermissionError:
                pytest.skip("Filesystem prevents replacing an open file")
        elif sys.platform == "win32":
            with pytest.raises(PermissionError):
                evidence.write_bytes(changed)
        else:
            evidence.write_bytes(changed)
        return parse(line, seen)

    monkeypatch.setattr(audit, "_evidence_record", change_after_read)
    if sys.platform == "win32" and not replace:
        audit_snapshot(path, evidence)
    else:
        with pytest.raises(AuditError, match="Evidence changed during the audit"):
            audit_snapshot(path, evidence)
    assert digest(path) == before


def test_evidence_rewrite_with_restored_time_is_refused(tmp_path, monkeypatch):
    evidence = tmp_path / "private.jsonl"
    original = b'{"hand_id":1,"room":"Room A"}\n'
    evidence.write_bytes(original)
    before = evidence.stat()
    monkeypatch.setattr(audit_hand_provenance, "_CHECK_EVIDENCE_CONTENT", True)
    # Model filesystems where ctime is creation time.
    monkeypatch.setattr(audit_hand_provenance, "_evidence_identity",
                        lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns))
    lines = audit_hand_provenance._evidence_lines(evidence)
    assert next(lines).encode() == original
    try:
        evidence.write_bytes(original.replace(b"Room A", b"Room B"))
        os.utime(evidence, ns=(before.st_atime_ns, before.st_mtime_ns))
    except PermissionError:
        pytest.skip("Filesystem prevents changing an open file")
    with pytest.raises(AuditError, match="Evidence changed during the audit"):
        list(lines)


@pytest.mark.skipif(not hasattr(os, "mkfifo") or not hasattr(os, "O_NONBLOCK"), reason="requires POSIX FIFOs")
def test_evidence_replaced_by_fifo_does_not_block(tmp_path, monkeypatch):
    evidence = tmp_path / "private.jsonl"
    evidence.write_bytes(b'{"hand_id":1}\n')
    original_open = os.open

    def replace_before_open(path, flags, *args, **kwargs):
        assert flags & os.O_NONBLOCK
        evidence.unlink()
        os.mkfifo(evidence)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises(AuditError, match="regular file"):
        list(audit_hand_provenance._evidence_lines(evidence))


def test_audit_has_no_network_or_publisher_imports(tmp_path, monkeypatch):
    import socket

    def forbidden(*args, **kwargs):
        raise AssertionError("Network access is forbidden")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    before = set(sys.modules)
    audit_snapshot(path)
    assert not any("publisher" in name.lower() or "hud" in name.lower() for name in set(sys.modules) - before)


def test_public_seats_are_distinct_and_audit_never_creates_a_backup(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO Hands VALUES (5,100,1,NULL,1)")
    before = digest(path)
    connect = sqlite3.connect
    connections = []

    class ReadOnlyConnection(sqlite3.Connection):
        def backup(self, *args, **kwargs):
            raise AssertionError("Audit must not create a backup")

    def readonly_connect(database, **kwargs):
        connections.append(database)
        assert database.endswith("?mode=ro&immutable=1") and kwargs["uri"]
        return connect(database, factory=ReadOnlyConnection, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", readonly_connect)
    report = audit_snapshot(path)
    assert len(connections) == 1
    assert report["checks"]["cross_site_id_groups"]["count"] == 1
    assert report["checks"]["same_site_id_groups"]["count"] == 1
    assert report["checks"]["same_site_id_and_seat_groups"]["count"] == 1
    assert digest(path) == before
    assert list(tmp_path.iterdir()) == [path]


def test_live_wal_is_refused_without_checkpoint_or_backup(tmp_path):
    path = tmp_path / "live.sqlite"
    writer = sqlite3.connect(path)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("CREATE TABLE Hands(id INTEGER)")
        writer.execute("INSERT INTO Hands VALUES (1)")
        writer.commit()
        before = {p.name: digest(p) for p in tmp_path.iterdir()}
        assert before["live.sqlite-wal"]
        with pytest.raises(AuditError, match="nonempty journal or WAL"):
            audit_snapshot(path)
        assert {p.name: digest(p) for p in tmp_path.iterdir()} == before
        assert writer.execute("SELECT COUNT(*) FROM Hands").fetchone() == (1,)
    finally:
        writer.close()

def test_evidence_path_and_descriptor_timestamps_may_differ(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tools import audit_hand_provenance as audit

    evidence = tmp_path / "evidence.jsonl"
    evidence.write_bytes(b'{"hand_id":1}\n')
    original_stat = Path.stat

    def different_ctime(path, *args, **kwargs):
        info = original_stat(path, *args, **kwargs)
        if path == evidence:
            return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev, st_ino=info.st_ino,
                                   st_size=info.st_size, st_mtime_ns=info.st_mtime_ns,
                                   st_ctime_ns=info.st_ctime_ns + 1)
        return info

    monkeypatch.setattr(Path, "stat", different_ctime)
    assert list(audit._evidence_lines(evidence)) == ['{"hand_id":1}\n']


def test_evidence_symlink_replacement_is_refused(tmp_path):
    from tools import audit_hand_provenance as audit

    first, second = tmp_path / "first", tmp_path / "second"
    first.write_bytes(b'{"hand_id":1}\n')
    second.write_bytes(b'{"hand_id":2}\n')
    link, replacement = tmp_path / "evidence", tmp_path / "replacement"
    try:
        link.symlink_to(first)
        replacement.symlink_to(second)
    except OSError:
        pytest.skip("Symlinks are unavailable")
    lines = audit._evidence_lines(link)
    assert next(lines) == '{"hand_id":1}\n'
    replacement.replace(link)
    with pytest.raises(AuditError, match="Evidence changed during the audit"):
        list(lines)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing semantics")
def test_evidence_rejects_an_open_writer_on_windows(tmp_path):
    from tools import audit_hand_provenance as audit

    evidence = tmp_path / "evidence"
    with evidence.open("wb"):
        with pytest.raises(AuditError, match="Evidence cannot be opened safely"):
            list(audit._evidence_lines(evidence))
