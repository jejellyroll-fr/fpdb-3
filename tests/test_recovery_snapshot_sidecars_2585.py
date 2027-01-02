"""Recovery previews require a closed, standalone SQLite snapshot."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from fpdb_3_legacy.import_recovery_preview import UnverifiableIdentity
from fpdb_3_legacy.import_recovery_snapshot import recovery_snapshot


def _snapshot(path):
    return recovery_snapshot(path, None, namespace="synthetic", room="Synthetic")


@pytest.mark.parametrize("suffix", ["-wal", "-journal", "-shm"])
def test_recovery_refuses_empty_sidecars(tmp_path, suffix):
    path = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    sidecar = Path(str(path) + suffix)
    sidecar.touch()
    before = hashlib.sha256(path.read_bytes()).digest()
    with pytest.raises(UnverifiableIdentity, match="sidecar"), _snapshot(path):
        pass
    assert sidecar.exists()
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_recovery_discards_preview_if_sidecar_appears(tmp_path):
    path = tmp_path / "snapshot.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    with pytest.raises(UnverifiableIdentity, match="sidecar"), _snapshot(path):
        Path(str(path) + "-shm").touch()


def test_recovery_refuses_live_wal_and_invalid_files(tmp_path):
    live_path = tmp_path / "live.sqlite"
    backup_path = tmp_path / "backup.sqlite"
    with closing(sqlite3.connect(live_path)) as live:
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("CREATE TABLE Hands(id INTEGER)")
        live.commit()
        with pytest.raises(UnverifiableIdentity), _snapshot(live_path):
            pass
        with closing(sqlite3.connect(backup_path)) as backup:
            live.backup(backup)
        with _snapshot(backup_path) as lookup:
            assert lookup.connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0] == 0
    invalid = tmp_path / "invalid.sqlite"
    invalid.write_bytes(b"")
    with pytest.raises(UnverifiableIdentity, match="existing SQLite"), _snapshot(invalid):
        pass
