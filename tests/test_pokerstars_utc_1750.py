"""PokerStars timestamp zones belong to the selected timestamp."""

import datetime
import time
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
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


@pytest.mark.parametrize(
    ("zone", "expected"),
    [("HDT", "2026-07-16T06:00:00+00:00"), ("HST", "2026-07-16T07:00:00+00:00"),
     ("CST", "2026-07-16T03:00:00+00:00"), ("CDT", "2026-07-16T02:00:00+00:00"),
     ("ACST", "2026-07-15T11:30:00+00:00")],
)
def test_explicit_abbreviations_keep_the_stated_offset(zone, expected):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, f"2026/07/15 21:00:00 {zone}", hand)
    assert hand.startTime == datetime.datetime.fromisoformat(expected)


def test_missing_timestamp_and_unselected_unknown_zone(caplog):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, "no timestamp", hand)
    assert hand.startTime == datetime.datetime(2000, 1, 1, 5, tzinfo=datetime.UTC)
    PokerStars._processDateTime(parser, "2026/01/15 21:00:00 XYZ [2026/01/15 21:00:00 UTC]", hand)
    assert hand.startTime == datetime.datetime(2026, 1, 15, 21, tzinfo=datetime.UTC)
    assert "Unknown PokerStars timestamp zone" not in caplog.text


def test_generic_eastern_spring_gap_uses_standard_offset():
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, "2026/03/08 02:30:00 ET", hand)
    assert hand.startTime == datetime.datetime(2026, 3, 8, 7, 30, tzinfo=datetime.UTC)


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
        importer.addImportFile(str(path), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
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


@pytest.mark.parametrize(
    ("wall", "summer", "winter", "utc_summer", "utc_winter"),
    [
        pytest.param("2026/11/01 01:30:00", "EDT", "EST", "2026-11-01T05:30:00+00:00",
                     "2026-11-01T06:30:00+00:00", id="new-york-edt-est"),
        pytest.param("2026/11/01 01:30:00", "PDT", "PST", "2026-11-01T08:30:00+00:00",
                     "2026-11-01T09:30:00+00:00", id="los-angeles-pdt-pst"),
        pytest.param("2026/10/25 02:30:00", "CEST", "CET", "2026-10-25T00:30:00+00:00",
                     "2026-10-25T01:30:00+00:00", id="berlin-cest-cet"),
    ],
)
def test_explicit_zones_distinguish_repeated_hour(wall, summer, winter, utc_summer, utc_winter):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    actual = []
    for zone in (summer, winter):
        hand = SimpleNamespace()
        PokerStars._processDateTime(parser, f"{wall} {zone}", hand)
        actual.append(hand.startTime)
    assert all(t.utcoffset() == datetime.timedelta(0) for t in actual)
    assert actual == [datetime.datetime.fromisoformat(x) for x in (utc_summer, utc_winter)]
    assert actual[1] - actual[0] == datetime.timedelta(hours=1)


@pytest.mark.parametrize(
    ("wall", "zones", "expected"),
    [
        ("2026/11/01 01:30:00", ("EDT", "EST"), ("2026-11-01 05:30:00", "2026-11-01 06:30:00")),
        ("2026/11/01 01:30:00", ("PDT", "PST"), ("2026-11-01 08:30:00", "2026-11-01 09:30:00")),
        ("2026/10/25 02:30:00", ("CEST", "CET"), ("2026-10-25 00:30:00", "2026-10-25 01:30:00")),
    ],
)
def test_explicit_zones_survive_import_and_rebuild(tmp_path, wall, zones, expected):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.analytics_golden import build_config

    template = """PokerStars Hand #{number}: Hold\x27em No Limit ($0.05/$0.10 USD) - {wall} {zone}
Table \x27UTC test\x27 2-max Seat #1 is the button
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
    path.write_text("\n".join(template.format(number=90017510 + i, wall=wall, zone=zone)
                              for i, zone in enumerate(zones)), encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()

    def import_file():
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "PokerStars",
                                   source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
            return importer.runImport()[0]
        finally:
            importer.close()

    assert import_file() == 2
    db = Database(config)
    try:
        def rows():
            return db.connection.execute("SELECT startTime, sessionId FROM Hands ORDER BY siteHandNo").fetchall()

        before = rows()
        assert [row[0].replace(tzinfo=None) for row in before] == [
            datetime.datetime.fromisoformat(value) for value in expected
        ]
        db.rebuild_sessions()
        sessions = rows()
        # The example configuration has a 30-minute session timeout.
        assert all(row[1] is not None for row in sessions)
        assert sessions[0][1] != sessions[1][1]
        db.rebuild_cache(None, None, "HudCache")
        cache_count = db.connection.execute("SELECT count(*) FROM HudCache").fetchone()[0]
        assert cache_count > 0
    finally:
        db.close_connection()
    assert import_file() == 0
    db = Database(config)
    try:
        assert rows() == sessions
        assert db.connection.execute("SELECT count(*) FROM HudCache").fetchone()[0] == cache_count
    finally:
        db.close_connection()


def test_explicit_offset_wins_and_selected_date_owns_zone(caplog):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, "2026/07/15 21:00:00 PDT [2026/07/15 15:00:00 EST]", hand)
    assert hand.startTime == datetime.datetime(2026, 7, 15, 20, tzinfo=datetime.UTC)
    assert not [r for r in caplog.records if "Unknown PokerStars timestamp zone" in r.message]


@pytest.mark.parametrize(("zone", "expected"), [
    ("EET", "2026-01-15T19:00:00+00:00"),
    ("WET", "2026-01-15T21:00:00+00:00"),
    ("MSK", "2026-01-15T18:00:00+00:00"),
    ("JST", "2026-01-15T12:00:00+00:00"),
    ("CT", "2026-01-16T03:00:00+00:00"),
])
def test_supported_selected_zones_do_not_fall_back_to_eastern(zone, expected, caplog):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, f"2026/01/15 21:00:00 {zone}", hand)
    assert hand.startTime == datetime.datetime.fromisoformat(expected)
    assert not [r for r in caplog.records if "Unknown PokerStars timestamp zone" in r.message]


def test_unselected_unknown_zone_does_not_warn(caplog):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, "2026/01/15 21:00:00 XYZ [2026/01/15 15:00:00 ET]", hand)
    assert hand.startTime == datetime.datetime(2026, 1, 15, 20, tzinfo=datetime.UTC)
    assert not [r for r in caplog.records if "Unknown PokerStars timestamp zone" in r.message]


@pytest.mark.parametrize(("header", "expected"), [
    ("2026/01/15 21:00:00 UTC", "2026-01-15T21:00:00+00:00"),
    ("2026/07/15 21:00:00 UTC", "2026-07-15T21:00:00+00:00"),
    ("2026/07/15 21:00:00 CST", "2026-07-16T03:00:00+00:00"),
    ("2026/07/15 21:00:00 HDT", "2026-07-16T06:00:00+00:00"),
    ("2026/03/08 02:30:00 ET", "2026-03-08T07:30:00+00:00"),
    ("2026/01/15 21:00:00", "2026-01-16T02:00:00+00:00"),
    ("no timestamp", "2000-01-01T05:00:00+00:00"),
])
def test_explicit_and_fallback_offsets(header, expected):
    parser = SimpleNamespace(siteId=32, re_date_time1=PokerStars.re_date_time1)
    hand = SimpleNamespace()
    PokerStars._processDateTime(parser, header, hand)
    assert hand.startTime == datetime.datetime.fromisoformat(expected)
