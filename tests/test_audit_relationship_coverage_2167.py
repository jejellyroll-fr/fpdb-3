"""Synthetic controls for orphan audit coverage and legitimate summary-only tournaments."""

import hashlib
import json
import sqlite3
from contextlib import closing

from tools.audit_hand_provenance import audit_snapshot, summarize


def test_orphan_children_and_summary_only_tournaments_are_distinguished(tmp_path):
    path = tmp_path / "synthetic.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE Hands(id INTEGER, tourneyId INTEGER);
            CREATE TABLE Players(id INTEGER);
            CREATE TABLE HandsPlayers(handId INTEGER, playerId INTEGER);
            CREATE TABLE HandsActions(handId INTEGER, playerId INTEGER);
            CREATE TABLE HandsSituations(handId INTEGER);
            CREATE TABLE HandsStove(handId INTEGER);
            CREATE TABLE HandStates(handId INTEGER);
            CREATE TABLE HandsCashout(handId INTEGER);
            CREATE TABLE HandsShowdown(handId INTEGER);
            CREATE TABLE Tourneys(id INTEGER);
            CREATE TABLE TourneysPlayers(tourneyId INTEGER, playerId INTEGER);
            INSERT INTO Hands VALUES (1, 10);
            INSERT INTO Players VALUES (2), (3);
            INSERT INTO HandsPlayers VALUES (1, 2);
            INSERT INTO HandsActions VALUES (1, 2), (1, 3), (999, 2), (NULL, 2);
            INSERT INTO HandsSituations VALUES (1), (999);
            INSERT INTO HandsStove VALUES (999);
            INSERT INTO HandStates VALUES (999);
            INSERT INTO HandsCashout VALUES (999);
            INSERT INTO HandsShowdown VALUES (999);
            INSERT INTO Tourneys VALUES (10), (11);
            INSERT INTO TourneysPlayers VALUES (10, 2), (11, 3), (999, 2), (10, 999);
        """)
    digest = hashlib.sha256(path.read_bytes()).digest()
    report = audit_snapshot(path)
    checks = report["checks"]
    for table in ("handsactions", "handssituations", "handsstove", "handstates", "handscashout", "handsshowdown"):
        assert checks["missing_hand_" + table]["count"] == 1
        assert checks["missing_hand_" + table]["confidence"] == "relationship_conflict"
    assert checks["missing_tourney_player_tourney"]["count"] == 1
    assert checks["missing_tourney_player_player"]["count"] == 1
    assert checks["action_without_hand_player"] == {"coverage": "complete", "confidence": "candidate", "count": 1}
    assert audit_snapshot(path) == report
    assert hashlib.sha256(path.read_bytes()).digest() == digest
    assert list(tmp_path.iterdir()) == [path]
    assert str(path) not in json.dumps(report) + summarize(report)


def test_missing_optional_tables_are_unavailable(tmp_path):
    path = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE Hands(id INTEGER)")
    checks = audit_snapshot(path)["checks"]
    assert checks["missing_hand_handsactions"] == {
        "coverage": "unavailable", "confidence": "relationship_conflict", "count": None,
    }
    assert checks["missing_tourney_player_tourney"]["coverage"] == "unavailable"
