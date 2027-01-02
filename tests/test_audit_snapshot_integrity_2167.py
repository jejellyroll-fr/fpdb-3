"""Verify audit refusal when a closed synthetic snapshot changes."""

import os
import sqlite3
from pathlib import Path

import pytest

from tests.test_audit_hand_provenance_2167 import snapshot
from tools import audit_hand_provenance as audit


def test_snapshot_digest_detects_rewrite_with_identical_metadata(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.sqlite"
    path.write_bytes(b"synthetic-A")
    original_stat = path.stat()
    before = audit._snapshot_state(path)
    path.write_bytes(b"synthetic-B")
    os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    real_stat = Path.stat

    def unchanged_metadata(self, *args, **kwargs):
        return original_stat if self == path else real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", unchanged_metadata)
    after = audit._snapshot_state(path)
    assert before[0] == after[0]
    assert before[1] != after[1]


def test_audit_refuses_snapshot_changed_during_evidence_review(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.sqlite"
    snapshot(path)
    original_stat = path.stat()
    original_evidence = audit._evidence

    def change_after_evidence(*args):
        result = original_evidence(*args)
        with sqlite3.connect(path) as writer:
            writer.execute("UPDATE Settings SET version=172")
        os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        return result

    monkeypatch.setattr(audit, "_evidence", change_after_evidence)
    with pytest.raises(audit.AuditError, match="Snapshot changed"):
        audit.audit_snapshot(path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["snapshot.sqlite"]
