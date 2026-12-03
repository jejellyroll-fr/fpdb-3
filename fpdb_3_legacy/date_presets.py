"""Named date ranges for the shared date filter (#942).

The filter used to show its "no limit" bounds as dates -- 1/1/70 to 1/1/00 -- with a
Cal and a Reset button for each end, and no way to ask for "last week" but typing
two dates. These presets name the usual ranges; the filter turns one into the two
dates of its From/To fields, and recognises them back when another view sets the
dates itself.

Everything here is Qt-free and works in *poker days*: a day that starts at the
configured ``day_start`` hour (``Filters.getDates`` adds the same offset when it
turns the dates into SQL bounds). At 02:00 with a 04:00 day start, "today" is still
yesterday's session.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

ALL_HISTORY = "all"
TODAY = "today"
LAST_7_DAYS = "last7"
THIS_MONTH = "this_month"
THIS_YEAR = "this_year"
CUSTOM = "custom"

#: Display order of the selector.
PRESETS: tuple[str, ...] = (ALL_HISTORY, TODAY, LAST_7_DAYS, THIS_MONTH, THIS_YEAR, CUSTOM)

#: The bounds "All history" stands for. The query still uses them; the filter no
#: longer shows them.
ALL_HISTORY_START = date(1970, 1, 1)
ALL_HISTORY_END = date(2100, 1, 1)


def poker_today(now: datetime, day_start_hours: float) -> date:
    """The poker day ``now`` belongs to, for a day that starts at ``day_start_hours``."""
    return (now - timedelta(hours=day_start_hours)).date()


def preset_range(preset: str, now: datetime, day_start_hours: float = 0.0) -> tuple[date, date] | None:
    """The From/To dates of ``preset``; None for ``CUSTOM``, whose dates are the user's."""
    if preset == ALL_HISTORY:
        return ALL_HISTORY_START, ALL_HISTORY_END
    if preset == CUSTOM:
        return None
    today = poker_today(now, day_start_hours)
    if preset == TODAY:
        return today, today
    if preset == LAST_7_DAYS:
        return today - timedelta(days=6), today
    if preset == THIS_MONTH:
        return today.replace(day=1), today
    if preset == THIS_YEAR:
        return today.replace(month=1, day=1), today
    msg = f"Unknown date preset: {preset!r}"
    raise ValueError(msg)


def matching_preset(start: date, end: date, now: datetime, day_start_hours: float = 0.0) -> str:
    """The preset whose dates are ``start``..``end`` today, else ``CUSTOM``.

    A view that sets the dates itself (the Results Calendar's "This year" sets the
    whole calendar year) gets the preset it matches, or Custom with its dates shown.
    """
    for preset in PRESETS:
        if preset != CUSTOM and preset_range(preset, now, day_start_hours) == (start, end):
            return preset
    return CUSTOM


def custom_start_range(now: datetime, day_start_hours: float = 0.0) -> tuple[date, date]:
    """Where Custom starts when chosen from All history: this month so far, not 1970."""
    today = poker_today(now, day_start_hours)
    return today.replace(day=1), today
