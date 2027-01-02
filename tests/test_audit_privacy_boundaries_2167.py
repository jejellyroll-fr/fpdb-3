"""Exercise snapshot refusal and privacy with entirely synthetic databases."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tools import audit_hand_provenance as audit

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "audit_hand_provenance.py"


def snapshot(path):
    with sqlite3.connect(path) as db:
        db.executescript(
            "CREATE TABLE Hands(id INTEGER, siteHandNo TEXT, gametypeId INTEGER, heroSeat INTEGER);"
            "CREATE TABLE Sites(id INTEGER, name TEXT);"
            "CREATE TABLE Gametypes(id INTEGER, siteId INTEGER);"
            "INSERT INTO Sites VALUES (1,'PrivateRoomA'), (2,'PrivateRoomB');"
            "INSERT INTO Gametypes VALUES (1,1), (2,2);"
            "INSERT INTO Hands VALUES (1,'100',1,1), (2,'100',2,1), (3,'100',1,2);"
        )


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def test_snapshot_is_opened_readonly_without_backup_or_private_output(tmp_path, monkeypatch):
    path = tmp_path / "private # snapshot.sqlite"
    snapshot(path)
    evidence = tmp_path / "secret evidence.jsonl"
    evidence.write_text(
        '\n'.join(json.dumps(item) for item in (
            {"hand_id": 1, "room": "PrivateRoomB", "confidence": "candidate"},
            {"hand_id": 2, "room": "PrivateRoomB", "confidence": "explicit"},
            {"hand_id": 3, "expected_legacy_id": "00100", "confidence": "candidate"},
        )), encoding="utf-8",
    )
    existing_backup = tmp_path / "existing-backup.sqlite"
    existing_backup.write_bytes(b"synthetic backup sentinel")
    before = {p.name: digest(p) for p in tmp_path.iterdir()}
    connect = sqlite3.connect
    opened = []

    def checked_connect(database_uri, **kwargs):
        opened.append(database_uri)
        assert database_uri == path.resolve().as_uri() + "?mode=ro&immutable=1"
        assert kwargs["uri"]
        connection = connect(database_uri, **kwargs)
        # Even with the additional query-only guard disabled, SQLite must
        # reject writes at the connection level.
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("CREATE TABLE forbidden(id INTEGER)")
        return connection

    monkeypatch.setattr(audit.sqlite3, "connect", checked_connect)
    report = audit.audit_snapshot(path, evidence)
    assert len(opened) == 1
    assert report["checks"]["cross_site_id_groups"]["count"] == 1
    assert report["checks"]["same_site_id_and_seat_groups"]["count"] == 0
    result = report["independent_evidence"]
    assert result["explicit_room_conflicts"] == 0
    assert result["room_candidates"] == 1
    assert result["id_mismatch_candidates"] == 1
    assert result["possible_id_mismatches"] == 0
    output = json.dumps(report) + audit.summarize(report)
    assert all(secret not in output for secret in (str(path), str(evidence), "PrivateRoomA", "PrivateRoomB"))
    assert {p.name: digest(p) for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize("suffix", ["-wal", "-journal"])
def test_pending_sidecar_is_refused_without_touching_files(tmp_path, suffix):
    path = tmp_path / "private.sqlite"
    snapshot(path)
    sidecar = Path(str(path) + suffix)
    sidecar.write_bytes(b"synthetic pending journal")
    before = {p.name: digest(p) for p in tmp_path.iterdir()}
    with pytest.raises(audit.AuditError, match="nonempty journal or WAL"):
        audit.audit_snapshot(path)
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--database", str(path), "--format", "json"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1 and not result.stdout
    assert str(path) not in result.stderr and suffix not in result.stderr
    assert {p.name: digest(p) for p in tmp_path.iterdir()} == before


def test_snapshot_replacement_during_audit_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "private.sqlite"
    snapshot(path)
    original = audit._checks

    def replace_after_checks(db, tables):
        result = original(db, tables)
        replacement = tmp_path / "replacement.sqlite"
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
        return result

    monkeypatch.setattr(audit, "_checks", replace_after_checks)
    with pytest.raises(audit.AuditError, match="Snapshot changed during the audit"):
        audit.audit_snapshot(path)
