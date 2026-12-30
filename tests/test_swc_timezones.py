"""SwC timestamp evidence, persistence and read-only historical assessment."""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytz

from fpdb_3_legacy import hud_day
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.period_results import local_day
from fpdb_3_legacy.SealsWithClubsToFpdb import SealsWithClubs
from fpdb_3_legacy.session_analytics import build_sessions
from fpdb_3_legacy.swc_time_audit import assess_time, audit_copy
from tests.helpers import analytics_golden as golden

FIXTURE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/SealsWithClubs/Flop/"
    "PLO-8max-mBTC-0.02-0.04-nonword-player-name-20261108.txt"
)


@pytest.mark.parametrize(("wall", "expected"), [
    ("2026/01/15 21:00:00 UTC", "2026-01-15T21:00:00+00:00"),
    ("2026/07/15 21:00:00 UTC", "2026-07-15T21:00:00+00:00"),
    ("2026/01/15 21:00:00 ET", "2026-01-16T02:00:00+00:00"),
    ("2026/07/15 21:00:00 ET", "2026-07-16T01:00:00+00:00"),
    ("2026/03/08 01:59:59 ET", "2026-03-08T06:59:59+00:00"),
    ("2026/03/08 03:00:00 ET", "2026-03-08T07:00:00+00:00"),
    ("2026/11/01 02:00:00 ET", "2026-11-01T07:00:00+00:00"),
    ("2026/06/27 9:30:26 UTC", "2026-06-27T09:30:26+00:00"),
])
def test_explicit_zones_are_host_independent(wall, expected, monkeypatch):
    original = os.environ.get("TZ")
    try:
        for host in ("UTC", "Asia/Tokyo", "America/Los_Angeles"):
            monkeypatch.setenv("TZ", host)
            if hasattr(time, "tzset"):
                time.tzset()
            assert SealsWithClubs._parse_hand_time(wall).isoformat() == expected
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        if hasattr(time, "tzset"):
            time.tzset()


@pytest.mark.parametrize("wall", [
    "2026/03/08 02:30:00 ET", "2026/11/01 01:30:00 ET",
    "2026/01/15 21:00:00", "2026/01/15 21:00:00 XYZ", "not a timestamp",
])
def test_missing_unknown_and_ambiguous_modern_times_are_rejected(wall):
    with pytest.raises(FpdbParseError):
        SealsWithClubs._parse_hand_time(wall)


def test_legacy_preserves_historical_eastern_assumption():
    assert SealsWithClubs._parse_hand_time("2013-04-09 19:37:28", legacy=True).isoformat() == (
        "2013-04-09T23:37:28+00:00"
    )
    assert SealsWithClubs.re_OldGameInfo.search(
        "Hand #5223590-18 - 2013-04-09 19:37:28\n"
        "Game: NL Hold'em (40 - 200) - Blinds 1/2\n",
    )


def test_corrected_instant_uses_local_calendar_day_and_session_gap(monkeypatch):
    eastern = pytz.timezone("US/Eastern")
    monkeypatch.setattr(hud_day, "local_offset", lambda utc: utc.replace(tzinfo=UTC).astimezone(eastern).utcoffset())
    corrected = SealsWithClubs._parse_hand_time("2026/01/15 21:00:00 UTC")
    old = SealsWithClubs._parse_hand_time("2026/01/15 21:00:00 ET")
    assert str(local_day(corrected)) == "2026-01-15"
    assert str(local_day(old)) == "2026-01-15"
    # A different display zone can move the same correction across midnight.
    monkeypatch.setattr(hud_day, "local_offset", lambda _utc: UTC.utcoffset(None))
    assert local_day(corrected) != local_day(old)
    nearby = SealsWithClubs._parse_hand_time("2026/01/15 21:10:00 UTC")
    def rows(stamps):
        return [(i, stamp.timestamp(), 0, 0, 1, "USD") for i, stamp in enumerate(stamps)]

    assert len(build_sessions(rows([corrected, nearby]))) == 1
    assert len(build_sessions(rows([old, nearby]))) == 2


def test_corpus_import_reload_and_duplicate_order(tmp_path):
    config = golden.build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()

    def import_file(path):
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        importer.addImportFile(str(path), "SealsWithClubs")
        importer.runImport()

    bomb = FIXTURE.with_name("PLO-8max-mBTC-0.04-0.08-double-board-bomb-pot-20261108.txt")
    tour = FIXTURE.with_name("Pineapple-8max-tour-20261108.txt")
    for path in (FIXTURE, bomb, tour):
        import_file(path)

    def read():
        cursor = db.get_cursor()
        cursor.execute("SELECT siteHandNo,startTime FROM Hands ORDER BY startTime,id")
        return [(hid, datetime.fromisoformat(str(stamp)).replace(tzinfo=UTC)) for hid, stamp in cursor.fetchall()]

    rows = read()
    expected = {
        305151477: "2026-11-08T17:10:02+00:00",
        305151389: "2026-11-08T17:05:41+00:00",
        305151201: "2026-11-08T16:56:19+00:00",
        305152125: "2026-11-08T17:30:23+00:00",
    }
    assert {hid: stamp.isoformat() for hid, stamp in rows} == expected
    for path in (FIXTURE, bomb, tour):
        import_file(path)
    assert read() == rows
    sessions = build_sessions([(hid, stamp.timestamp(), 0, 0, 1, "mBTC") for hid, stamp in rows])
    assert len(sessions) == 1
    assert [hid for hid, _ in rows] == [305151201, 305151389, 305151477, 305152125]
    assert all(stamp.date().isoformat() == "2026-11-08" for _, stamp in rows)
    db.disconnect()
    report = audit_copy(tmp_path / "golden.sqlite3")
    assert sum(report["hands"].values()) == 4
    assert report["hands"]["affected"] == 0


def test_audit_reports_only_evidenced_changes_without_writing(tmp_path):
    path = tmp_path / "copy.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE Sites(id INTEGER, name TEXT);
            CREATE TABLE Gametypes(id INTEGER, siteId INTEGER, currency TEXT);
            CREATE TABLE Hands(id INTEGER,siteHandNo INTEGER,startTime TEXT,gametypeId INTEGER);
            CREATE TABLE RawHands(handId INTEGER,rawHand TEXT);
            CREATE TABLE HandsPlayers(handId INTEGER,playerId INTEGER);
            INSERT INTO Sites VALUES(1,'SealsWithClubs');
            INSERT INTO Gametypes VALUES(1,1,'USD');
            INSERT INTO Hands VALUES(1,11,'2026-01-16 02:00:00',1),
                (2,22,'2026-01-15 21:10:00',1),(3,33,'2026-01-15 21:20:00',1);
            INSERT INTO HandsPlayers VALUES(1,1),(2,1),(3,2);
            INSERT INTO RawHands VALUES
                (1,'SwCPoker Hand #11: Game - 2026/01/15 21:00:00 UTC'),
                (2,'SwCPoker Hand #22: Game - 2026/01/15 21:10:00 UTC');
        """)
    before = path.read_bytes()
    report = audit_copy(path)
    assert report["hands"] == {"affected": 1, "unaffected": 1, "unverifiable": 1}
    assert report["calendar_day_changes"] == 1
    assert report["changed_session_boundary_markers"] == 1
    assert report["players_skipped_incomplete_evidence"] == 1
    assert audit_copy(path, "America/New_York")["calendar_day_changes"] == 0
    export = tmp_path / "export.txt"
    export.write_text("SwCPoker Hand #33: Game - 2026/01/15 21:20:00 UTC\n")
    assert audit_copy(path, histories=[export])["hands"]["unaffected"] == 2
    conflict = tmp_path / "conflict.txt"
    conflict.write_text("SwCPoker Hand #33: Game - 2026/01/15 21:21:00 UTC\n")
    assert audit_copy(path, histories=[export, conflict])["hands"]["unverifiable"] == 1
    assert path.read_bytes() == before
    # Conflicting archived headers cannot be overridden by a single export.
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO RawHands VALUES(3, 'SwCPoker Hand #33: Game - 2026/01/15 21:20:00 UTC')")
        db.execute("INSERT INTO RawHands VALUES(3, 'SwCPoker Hand #33: Game - 2026/01/15 21:21:00 UTC')")
    conflicted = path.read_bytes()
    assert audit_copy(path, histories=[export])["hands"]["unverifiable"] == 1
    assert path.read_bytes() == conflicted
    assert assess_time(11, "2026-01-16 02:00:00", None).status == "unverifiable"
    assert assess_time(11, "2026-01-16 02:00:00", "SwCPoker Hand #12: Game - 2026/01/15 21:00:00 UTC").status == "unverifiable"
