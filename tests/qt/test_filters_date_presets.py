"""The date frame of a real Filters widget: presets, a hidden 1970..2100, inline calendars (#942)."""

# pylint: disable=protected-access  # the tests fix the clock through Filters._now

from __future__ import annotations

from datetime import datetime

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDateEdit, QGroupBox, QWidget

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.Filters import Filters

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

NOW = datetime(2026, 12, 3, 10, 30)


@pytest.fixture
def frame(qtbot, monkeypatch):
    """A Filters with only its date frame, the way make_filter builds it."""
    filters = Filters.__new__(Filters)  # pylint: disable=no-value-for-parameter
    QWidget.__init__(filters)
    qtbot.addWidget(filters)
    filters.day_start = 0.0
    filters.start_date = QDateEdit(QDate(1970, 1, 1))
    filters.end_date = QDateEdit(QDate(2100, 1, 1))
    monkeypatch.setattr(filters, "_now", lambda: NOW)
    box = QGroupBox(filters)
    filters.fillDateFrame(box)
    filters.show()
    return filters


def _dates(filters) -> tuple[str, str]:
    return filters.start_date.date().toString("yyyy-MM-dd"), filters.end_date.date().toString("yyyy-MM-dd")


def _choose(filters, preset: str) -> None:
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(preset))


def test_all_history_is_the_default_and_hides_its_bounds(frame) -> None:
    assert frame.date_preset.currentData() == dp.ALL_HISTORY
    assert _dates(frame) == ("1970-01-01", "2100-01-01")
    assert not frame.start_date.isVisible()
    assert not frame.end_date.isVisible()


def test_a_preset_sets_both_dates(frame) -> None:
    _choose(frame, dp.LAST_7_DAYS)

    assert _dates(frame) == ("2026-11-27", "2026-12-03")
    assert not frame.start_date.isVisible()


def test_custom_shows_full_years_and_an_inline_calendar(frame) -> None:
    _choose(frame, dp.CUSTOM)

    assert _dates(frame) == ("2026-12-01", "2026-12-03")  # this month, not 1970
    assert frame.start_date.isVisible() and frame.end_date.isVisible()
    assert frame.start_date.calendarPopup() and frame.end_date.calendarPopup()
    assert "yyyy" in frame.start_date.displayFormat()


def test_back_to_all_history_restores_the_open_bounds(frame) -> None:
    _choose(frame, dp.CUSTOM)
    _choose(frame, dp.ALL_HISTORY)

    assert _dates(frame) == ("1970-01-01", "2100-01-01")
    assert not frame.start_date.isVisible()


def test_dates_set_by_another_view_show_as_custom(frame) -> None:
    """The Results Calendar's This year sets the dates straight on the fields."""
    frame.start_date.setDate(QDate(2026, 1, 1))
    frame.end_date.setDate(QDate(2026, 12, 31))

    assert frame.date_preset.currentData() == dp.CUSTOM
    assert _dates(frame) == ("2026-01-01", "2026-12-31")
    assert frame.start_date.isVisible()


def test_dates_moved_from_a_preset_onto_another_select_it(frame) -> None:
    _choose(frame, dp.TODAY)

    frame.start_date.setDate(QDate(2026, 11, 27))

    assert frame.date_preset.currentData() == dp.LAST_7_DAYS
    assert not frame.start_date.isVisible()


def test_editing_a_custom_range_onto_a_preset_stays_custom(frame) -> None:
    _choose(frame, dp.CUSTOM)

    frame.start_date.setDate(QDate(2026, 11, 27))

    assert frame.date_preset.currentData() == dp.CUSTOM
    assert frame.start_date.isVisible()


def test_a_range_is_never_inverted(frame) -> None:
    _choose(frame, dp.CUSTOM)

    frame.start_date.setDate(QDate(2026, 12, 20))
    assert _dates(frame) == ("2026-12-20", "2026-12-20")

    frame.end_date.setDate(QDate(2026, 12, 5))
    assert _dates(frame) == ("2026-12-05", "2026-12-05")
    start, end = frame.getDates()
    assert start < end


def test_the_day_start_moves_today(frame, monkeypatch) -> None:
    frame.day_start = 4.0
    monkeypatch.setattr(frame, "_now", lambda: datetime(2026, 12, 3, 2, 0))

    _choose(frame, dp.TODAY)

    assert _dates(frame) == ("2026-12-02", "2026-12-02")


def test_a_relative_preset_follows_the_next_poker_day_when_queried(frame, monkeypatch) -> None:
    """A tab left open overnight: Refresh asks getDates, which moves Today along."""
    _choose(frame, dp.TODAY)
    monkeypatch.setattr(frame, "_now", lambda: datetime(2026, 12, 4, 9, 0))

    start, end = frame.getDates()

    assert _dates(frame) == ("2026-12-04", "2026-12-04")
    assert frame.date_preset.currentData() == dp.TODAY
    assert start.startswith("2026-12-0") and start < end


def test_a_custom_range_is_not_moved_when_queried(frame, monkeypatch) -> None:
    _choose(frame, dp.CUSTOM)
    frame.start_date.setDate(QDate(2026, 3, 1))
    frame.end_date.setDate(QDate(2026, 3, 31))
    monkeypatch.setattr(frame, "_now", lambda: datetime(2027, 6, 1, 9, 0))

    frame.getDates()

    assert _dates(frame) == ("2026-03-01", "2026-03-31")
