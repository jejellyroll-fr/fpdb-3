"""Named date ranges of the shared date filter, in poker days (#942)."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QDate

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.Filters import Filters

NOW = datetime(2026, 12, 3, 10, 30)


@pytest.mark.parametrize(
    ("preset", "expected"),
    [
        (dp.ALL_HISTORY, (date(1970, 1, 1), date(2100, 1, 1))),
        (dp.TODAY, (date(2026, 12, 3), date(2026, 12, 3))),
        (dp.LAST_7_DAYS, (date(2026, 11, 27), date(2026, 12, 3))),
        (dp.THIS_MONTH, (date(2026, 12, 1), date(2026, 12, 3))),
        (dp.THIS_YEAR, (date(2026, 1, 1), date(2026, 12, 3))),
        (dp.CUSTOM, None),
    ],
)
def test_each_preset_names_its_dates(preset, expected) -> None:
    assert dp.preset_range(preset, NOW) == expected


def test_a_session_past_midnight_still_belongs_to_the_previous_poker_day() -> None:
    """At 02:00 with a 04:00 day start, today is still the 2nd."""
    late = datetime(2026, 12, 3, 2, 0)

    assert dp.preset_range(dp.TODAY, late, day_start_hours=4) == (date(2026, 12, 2), date(2026, 12, 2))
    assert dp.preset_range(dp.TODAY, late, day_start_hours=0) == (date(2026, 12, 3), date(2026, 12, 3))


def test_the_first_poker_day_of_a_year_and_a_month() -> None:
    """New Year's night before the day start is still in December's month and year."""
    new_year_night = datetime(2027, 1, 1, 3, 0)

    assert dp.preset_range(dp.THIS_MONTH, new_year_night, day_start_hours=5) == (date(2026, 12, 1), date(2026, 12, 31))
    assert dp.preset_range(dp.THIS_YEAR, new_year_night, day_start_hours=5) == (date(2026, 1, 1), date(2026, 12, 31))


def test_dates_set_from_outside_are_recognised() -> None:
    assert dp.matching_preset(date(2026, 11, 27), date(2026, 12, 3), NOW) == dp.LAST_7_DAYS
    assert dp.matching_preset(date(1970, 1, 1), date(2100, 1, 1), NOW) == dp.ALL_HISTORY
    # The Results Calendar's "This year" sets the whole calendar year: a custom range.
    assert dp.matching_preset(date(2026, 1, 1), date(2026, 12, 31), NOW) == dp.CUSTOM


def test_custom_starts_on_this_month_not_on_1970() -> None:
    assert dp.custom_start_range(NOW) == (date(2026, 12, 1), date(2026, 12, 3))


def test_an_unknown_preset_is_an_error() -> None:
    with pytest.raises(ValueError, match="Unknown date preset"):
        dp.preset_range("fortnight", NOW)


def _sql_bounds(start: date, end: date, day_start: float) -> tuple[str, str]:
    host = SimpleNamespace(
        day_start=day_start,
        start_date=SimpleNamespace(date=lambda: QDate(start.year, start.month, start.day)),
        end_date=SimpleNamespace(date=lambda: QDate(end.year, end.month, end.day)),
    )
    return Filters.getDates(host)


@pytest.mark.parametrize("day_start", [0.0, 4.0])
@pytest.mark.parametrize("preset", [dp.TODAY, dp.LAST_7_DAYS, dp.THIS_MONTH, dp.THIS_YEAR])
def test_a_preset_gives_the_sql_bounds_of_the_same_manual_dates(preset, day_start) -> None:
    start, end = dp.preset_range(preset, NOW, day_start)

    preset_bounds = _sql_bounds(start, end, day_start)
    manual_bounds = _sql_bounds(date(start.year, start.month, start.day), date(end.year, end.month, end.day), day_start)

    assert preset_bounds == manual_bounds
    assert preset_bounds[0] < preset_bounds[1]
