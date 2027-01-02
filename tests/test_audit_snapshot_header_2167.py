"""An empty file is not an existing SQLite snapshot."""

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from tools.audit_hand_provenance import AuditError, audit_snapshot


@pytest.mark.parametrize("contents", [b"", b"not a database", b"SQLite format 3"])
def test_non_snapshot_is_refused_without_writes_or_path_disclosure(tmp_path, contents):
    path = tmp_path / "private.sqlite"
    path.write_bytes(contents)
    with pytest.raises(AuditError, match="existing SQLite snapshot"):
        audit_snapshot(path)
    script = Path(__file__).resolve().parents[1] / "tools" / "audit_hand_provenance.py"
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(
        ["python", str(script), "--database", str(path), "--format", "json"],
        executable=sys.executable,
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1 and not result.stdout
    assert str(path) not in result.stderr
    assert path.read_bytes() == contents
    assert list(tmp_path.iterdir()) == [path]


def test_initialized_sqlite_without_hand_tables_reports_unavailable(tmp_path):
    path = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version=1")
    report = audit_snapshot(path)
    assert report["checks"]["hands"]["coverage"] == "unavailable"
    assert report["stored_provenance"]["coverage"] == "unavailable"
