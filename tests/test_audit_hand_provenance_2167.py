import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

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
    result = subprocess.run([sys.executable, str(script), "--database", str(missing)], capture_output=True, text=True)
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
