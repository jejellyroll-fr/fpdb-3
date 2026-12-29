"""PokerStars timestamp zones belong to the selected timestamp."""

import datetime
import time
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("2026/01/15 21:00:00 UTC", "2026-01-15T21:00:00+00:00"),
        ("2026/07/15 21:00:00 UTC", "2026-07-15T21:00:00+00:00"),
        ("2026/01/15 21:00:00 ET", "2026-01-16T02:00:00+00:00"),
        ("2026/07/15 21:00:00 ET", "2026-07-16T01:00:00+00:00"),
        ("2026/03/08 01:59:59 ET", "2026-03-08T06:59:59+00:00"),
        ("2026/03/08 03:00:00 ET", "2026-03-08T07:00:00+00:00"),
        ("2026/11/01 01:30:00 ET", "2026-11-01T06:30:00+00:00"),
        ("2026/11/01 02:00:00 ET", "2026-11-01T07:00:00+00:00"),
        ("2026/01/15 21:00:00 CET [2026/01/15 15:00:00 ET]", "2026-01-15T20:00:00+00:00"),
        ("2026/01/15 21:00:00 (UTC)", "2026-01-15T21:00:00+00:00"),
        ("2026/01/15 21:00:00 XYZ", "2026-01-16T02:00:00+00:00"),
        ("2026/01/15 21:00:00", "2026-01-16T02:00:00+00:00"),
    ],
)
def test_timestamp_zone_is_bound_to_selected_date(header, expected):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, header, hand)
    assert hand.startTime == datetime.datetime.fromisoformat(expected)
    assert hand.startTime.utcoffset() == datetime.timedelta(0)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="tzset is unavailable")
def test_timestamp_is_independent_of_machine_zone(monkeypatch):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    try:
        for zone in ("Pacific/Honolulu", "Asia/Tokyo"):
            monkeypatch.setenv("TZ", zone)
            time.tzset()
            hand = SimpleNamespace()
            PokerStars._processDateTime(parser, "2026/07/15 21:00:00 UTC", hand)
            assert hand.startTime == datetime.datetime(2026, 7, 15, 21, tzinfo=datetime.UTC)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_import_reload_preserves_utc_day_boundaries(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    template = """PokerStars Hand #{number}: Hold'em No Limit ($0.05/$0.10 USD) - {date} UTC
Table 'UTC test' 2-max Seat #1 is the button
Seat 1: Alice ($10 in chips)
Seat 2: Bob ($10 in chips)
Alice: posts small blind $0.05
Bob: posts big blind $0.10
*** HOLE CARDS ***
Alice: folds
Uncalled bet ($0.05) returned to Bob
Bob collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0
Seat 1: Alice (button) (small blind) folded before Flop
Seat 2: Bob (big blind) collected ($0.10)
"""
    path = tmp_path / "stars.txt"
    path.write_text("\n".join(
        template.format(number=number, date=date)
        for number, date in ((90017501, "2026/01/15 23:59:59"), (90017502, "2026/01/16 00:00:01"))
    ), encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), "PokerStars")
        assert importer.runImport()[0] == 2
    finally:
        importer.close()
    db = Database(config)
    try:
        def timestamps():
            return db.connection.execute("SELECT startTime FROM Hands ORDER BY siteHandNo").fetchall()

        before = timestamps()
        assert [row[0].replace(tzinfo=None) for row in before] == [
            datetime.datetime(2026, 1, 15, 23, 59, 59), datetime.datetime(2026, 1, 16, 0, 0, 1)
        ]
        db.rebuild_sessions()
        sessions = db.connection.execute("SELECT sessionId FROM Hands ORDER BY siteHandNo").fetchall()
        assert sessions[0][0] is not None and sessions[0] == sessions[1]
        db.rebuild_cache(None, None, "HudCache")
        assert timestamps() == before
        assert db.connection.execute("SELECT sessionId FROM Hands ORDER BY siteHandNo").fetchall() == sessions
    finally:
        db.close_connection()
