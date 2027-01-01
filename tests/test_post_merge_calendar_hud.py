"""Regression contracts for the calendar and replay HUD after #2542 and #2543."""

from __future__ import annotations

import calendar
import os
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from importlib.resources import files
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from fpdb_3_legacy import hud_day
from fpdb_3_legacy import period_results as pr
from fpdb_3_legacy import replay_hud_reader as reader
from tests.helpers.hud_point_in_time import HERO, seed

pytestmark = pytest.mark.qt


def _zone(zone):
    try:
        return ZoneInfo(zone)
    except ZoneInfoNotFoundError:
        # Windows may have no system IANA database. pytz ships the same TZif
        # format, which zoneinfo can read without changing the host timezone.
        resource = files("pytz.zoneinfo").joinpath(*zone.split("/"))
        with resource.open("rb") as stream:
            return ZoneInfo.from_file(stream, key=zone)


def _zone_offset(zone, instant):
    return instant.replace(tzinfo=UTC).astimezone(_zone(zone)).utcoffset()


def _probe(zone, mode):
    # Windows does not implement TZ/tzset. Exercise the portable offset adapter
    # there; POSIX additionally checks the actual machine-offset implementation.
    if hasattr(time, "tzset"):
        time.tzset()
    else:
        hud_day.local_offset = lambda instant: _zone_offset(zone, instant)
    if mode == "offsets":
        instants = [
            datetime(2025, 12, 31, 23, 59, 59), datetime(2026, 1, 1, 0),
            datetime(2026, 1, 15, 4, 30), datetime(2026, 7, 15, 4, 30),
            datetime(2026, 3, 8, 6, 59, 59), datetime(2026, 3, 8, 7),
            datetime(2026, 11, 1, 5, 59, 59), datetime(2026, 11, 1, 6),
        ]
        for instant in instants:
            offset = _zone_offset(zone, instant)
            assert hud_day.local_offset(instant) == offset
            for start in (0, 2.5, 4, 5.75):
                expected = (instant.replace(tzinfo=UTC).astimezone(_zone(zone))
                            - timedelta(hours=start)).date()
                assert pr.local_day(instant, start) == expected
    else:
        for month in (1, 7):
            for hour, minute in ((4, 0), (4, 30)):
                boundary = datetime(2026, month, 15, hour, minute, tzinfo=_zone(zone))
                for delta, expected in ((-1, date(2026, month, 14)), (0, date(2026, month, 15))):
                    instant = (boundary + timedelta(seconds=delta)).astimezone(UTC).replace(tzinfo=None)
                    assert hud_day.local_offset(instant) == _zone_offset(zone, instant)
                    assert pr.local_day(instant, hour + minute / 60) == expected


def _run_probe(zone, mode):
    env = dict(os.environ, TZ=zone)
    result = subprocess.run(  # noqa: S603  # nosec B603  # nosemgrep  # fixed probe module
        [sys.executable, "-m", "tests.test_post_merge_calendar_hud", zone, mode],
        env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_t01_local_days_match_zoneinfo():
    for zone in ("UTC", "America/New_York", "Asia/Kathmandu"):
        _run_probe(zone, "offsets")


def test_t02_local_year_and_opportunity_rates(monkeypatch):
    monkeypatch.setattr(hud_day, "local_offset", lambda instant: _zone_offset("America/New_York", instant))
    rows = [
        (1, datetime(2026, 1, 1, 4, 30), 0, 0, False, 10, "USD", None, 10, 3, 8, 3),
        (2, datetime(2026, 1, 1, 5, 30), 0, 0, False, 10, "USD", None, 0, 0, 0, 0),
    ]
    years = pr.build_results(rows).periods[pr.YEAR]
    assert [(y.start.year, y.hands) for y in years] == [(2025, 1), (2026, 1)]
    assert years[0].vpip_percent == 30
    assert years[0].pfr_percent == 37.5
    assert years[1].vpip_percent is None
    assert years[1].pfr_percent is None


def test_t03_session_guard_strict_boundary(fresh_db, monkeypatch):
    seed(fresh_db)
    last = calendar.timegm((2026, 5, 1, 14, 0, 0))
    assert reader.live_session_reason(fresh_db, [], now=last) == ""
    for seconds in (0, 600, 1799, 1800):
        assert reader.live_session_reason(fresh_db, [HERO], now=last + seconds)
    assert reader.live_session_reason(fresh_db, [HERO], now=last + 1801) == ""

    def broken(*_args):
        raise RuntimeError("synthetic read failure")

    monkeypatch.setattr(reader.session_guard, "fetch_since", broken)
    assert reader.live_session_reason(fresh_db, [HERO], now=last)


def test_t06_fractional_day_start_boundaries():
    for zone in ("America/New_York", "Asia/Kathmandu"):
        _run_probe(zone, "boundaries")


if __name__ == "__main__":
    _probe(sys.argv[1], sys.argv[2])
