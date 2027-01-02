"""A provenance audit must not treat a live SQLite database as a snapshot."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from tools import audit_hand_provenance as audit


@pytest.mark.parametrize("suffix", ["-wal", "-journal", "-shm"])
def test_empty_sidecars_are_refused(tmp_path, suffix):
    path = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    sidecar = Path(str(path) + suffix)
    sidecar.touch()
    before = hashlib.sha256(path.read_bytes()).digest()
    with pytest.raises(audit.AuditError, match="sidecar"):
        audit.audit_snapshot(path)
    assert sidecar.exists()
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_dangling_sidecar_symlink_is_refused(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    sidecar = Path(str(path) + "-wal")
    try:
        sidecar.symlink_to(tmp_path / "missing")
    except OSError:
        pytest.skip("Symlink creation is unavailable")
    with pytest.raises(audit.AuditError, match="sidecar"):
        audit.audit_snapshot(path)
    assert sidecar.is_symlink()


def test_live_wal_requires_a_separately_closed_backup(tmp_path):
    path = tmp_path / "live.sqlite"
    snapshot = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as live:
        assert live.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        live.execute("CREATE TABLE Hands(id INTEGER)")
        live.execute("INSERT INTO Hands VALUES (1)")
        live.commit()
        with pytest.raises(audit.AuditError):
            audit.audit_snapshot(path)
        with closing(sqlite3.connect(snapshot)) as backup:
            live.backup(backup)
        before = hashlib.sha256(snapshot.read_bytes()).digest()
        report = audit.audit_snapshot(snapshot)
        assert report["checks"]["hands"]["count"] == 1
        assert hashlib.sha256(snapshot.read_bytes()).digest() == before
        assert live.execute("SELECT COUNT(*) FROM Hands").fetchone()[0] == 1


def test_sidecar_appearing_during_audit_discards_report(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    checks = audit._checks

    def introduce_sidecar(*args):
        result = checks(*args)
        Path(str(path) + "-shm").touch()
        return result

    monkeypatch.setattr(audit, "_checks", introduce_sidecar)
    with pytest.raises(audit.AuditError, match="sidecar"):
        audit.audit_snapshot(path)
