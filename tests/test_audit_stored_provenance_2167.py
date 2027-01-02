"""Read-only impact counts distinguish invalid and historical source records."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, resolve_provenance
from tools.audit_hand_provenance import audit_snapshot


def test_invalid_utf8_does_not_abort_stored_provenance_audit(tmp_path):
    path = tmp_path / "damaged.sqlite"
    decision = resolve_provenance(
        text_format="PokerStars", declaration=SourceDeclaration("Room A", SourceKind.NATIVE),
    )
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE Hands(id INTEGER, sourceProvenance TEXT, sourceResolved)")
        db.execute("INSERT INTO Hands VALUES (1, CAST(x'80' AS TEXT), 1)")
        db.execute("INSERT INTO Hands VALUES (2, ?, 1)", (json.dumps(decision.to_record()),))
    counts = audit_snapshot(path)["stored_provenance"]["counts"]
    assert counts == {"historical_unknown": 0, "resolved": 1, "unresolved": 0, "invalid": 1}


def test_stored_provenance_counts_are_private_and_read_only(tmp_path):
    path = tmp_path / "synthetic.sqlite"
    resolved = resolve_provenance(
        text_format="PokerStars", declaration=SourceDeclaration("Private room", SourceKind.NATIVE),
    )
    unknown = resolve_provenance(text_format="PokerStars")
    valid = json.dumps(resolved.to_record())
    duplicate = valid.replace('"room":', '"room": "Other", "room":', 1)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE Hands(id INTEGER, sourceProvenance TEXT, sourceResolved BOOLEAN)")
        db.executemany("INSERT INTO Hands VALUES (?, ?, ?)", [
            (1, None, None), (2, valid, 1), (3, json.dumps(unknown.to_record()), 0),
            (4, duplicate, 1), (5, valid, 0), (6, None, 1), (7, "x" * 17000, 1),
        ])
    before = hashlib.sha256(path.read_bytes()).digest()
    report = audit_snapshot(path)
    assert report["report_version"] == 3
    assert report["stored_provenance"] == {
        "coverage": "complete",
        "counts": {"historical_unknown": 1, "resolved": 1, "unresolved": 1, "invalid": 4},
    }
    assert "Private room" not in json.dumps(report)
    assert hashlib.sha256(path.read_bytes()).digest() == before
    script = Path(__file__).resolve().parents[1] / "tools" / "audit_hand_provenance.py"
    # The interpreter and script are fixed by the test environment.
    result = subprocess.run([sys.executable, str(script), "--database", str(path), "--format", "json"],  # nosec B603  # nosemgrep
                            capture_output=True, text=True, check=True, cwd=tmp_path)
    assert json.loads(result.stdout)["stored_provenance"] == report["stored_provenance"]


def test_old_schema_does_not_claim_provenance_coverage(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    assert audit_snapshot(path)["stored_provenance"] == {"coverage": "unavailable", "counts": None}


def test_stored_room_comparison_preserves_ambiguous_joins(tmp_path):
    path = tmp_path / "rooms.sqlite"
    decision = resolve_provenance(
        text_format="PokerStars", declaration=SourceDeclaration("Room A", SourceKind.NATIVE),
    )
    payload = json.dumps(decision.to_record())
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE Hands(id INTEGER, gametypeId INTEGER, sourceProvenance TEXT, sourceResolved BOOLEAN);
            CREATE TABLE Gametypes(id INTEGER, siteId INTEGER);
            CREATE TABLE Sites(id INTEGER, name TEXT);
            INSERT INTO Sites VALUES (1,' room a '), (2,'Room B'), (3,'Room A'), (3,'Room B');
            INSERT INTO Gametypes VALUES (1,1), (2,2), (3,3), (4,1), (4,2);
        """)
        db.executemany("INSERT INTO Hands VALUES (?, ?, ?, ?)", [
            (1, 1, payload, 1), (2, 2, payload, 1), (3, 3, payload, 1),
            (4, 4, payload, 1), (5, 999, payload, 1), (6, 1, "invalid", 1), (7, 1, payload, 0),
        ])
    before = hashlib.sha256(path.read_bytes()).digest()
    report = audit_snapshot(path)
    assert report["stored_room_comparison"] == {
        "coverage": "complete",
        "counts": {"consistent": 1, "mismatch_candidate": 1, "unverifiable": 1, "ambiguous": 2},
    }
    assert hashlib.sha256(path.read_bytes()).digest() == before
    assert "Room A" not in json.dumps(report)


def test_text_resolution_flag_is_not_counted_as_a_room_match(tmp_path):
    path = tmp_path / "invalid-flag.sqlite"
    decision = resolve_provenance(
        text_format="PokerStars", declaration=SourceDeclaration("Room A", SourceKind.NATIVE),
    )
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE Hands(id INTEGER, gametypeId INTEGER, sourceProvenance TEXT, sourceResolved TEXT);
            CREATE TABLE Gametypes(id INTEGER, siteId INTEGER);
            CREATE TABLE Sites(id INTEGER, name TEXT);
            INSERT INTO Gametypes VALUES (1, 1);
            INSERT INTO Sites VALUES (1, 'Room A');
        """)
        db.execute("INSERT INTO Hands VALUES (1, 1, ?, '1')", (json.dumps(decision.to_record()),))
    report = audit_snapshot(path)
    assert report["stored_provenance"]["counts"]["invalid"] == 1
    assert not any(report["stored_room_comparison"]["counts"].values())
