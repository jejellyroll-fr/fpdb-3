"""Priced-only EV, display precision and disclosure on synthetic hands."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.localized_formats import get_format_locale, set_format_locale
from fpdb_3_legacy.longitudinal_summary import ev_text, rake_text, rewards_text
from fpdb_3_legacy.research_longitudinal import EvCoverage, Window, _report_from_rows
from tests.test_research_longitudinal import _row


def test_coverage_counts_rates_and_stake_selection():
    a = [replace(_row(i), all_in_ev_calculated=i < 200, all_in_ev_minor=200) for i in range(10_000)]
    b = [
        replace(_row(i), all_in_ev_calculated=(i < 208 or 8_000 <= i < 8_104),
                all_in_ev_minor=200, big_blind_minor=100 if i < 8_000 else 200)
        for i in range(12_000)
    ]
    first, second = (_report_from_rows(rows, Window()) for rows in (a, b))
    selected = _report_from_rows([row for row in b if row.big_blind_minor == 100], Window())
    assert (first.ev.calculated_hands, first.ev.hands) == (200, 10_000)
    assert (second.ev.calculated_hands, second.ev.hands) == (312, 12_000)
    assert (selected.ev.calculated_hands, selected.ev.hands) == (208, 8_000)
    assert first.ev.ev_bb_per_100 == pytest.approx(200)
    assert selected.ev.ev_bb_per_100 == pytest.approx(200)
    assert "200/10,000 (2.0%)" in ev_text(first.ev)
    assert "312/12,000 (2.6%)" in ev_text(second.ev)
    assert "208/8,000 (2.6%)" in ev_text(selected.ev)
    changed = [replace(row, profit_minor=999_999, all_in_ev_minor=999_999)
               if not row.all_in_ev_calculated else row for row in a]
    assert _report_from_rows(changed, Window()).ev == first.ev


@pytest.mark.parametrize(("priced", "total", "expected"), [
    (42, 20_160, "0.2083%"), (50, 30_000, "0.1667%"),
    (1, 10_000, "0.0100%"), (0, 100, "0.0%"), (100, 100, "100.0%"),
])
def test_coverage_precision(priced, total, expected):
    assert expected in ev_text(EvCoverage(priced, total, 0.0 if priced else None, "priced", priced))


def test_localized_counts_and_unusable_blinds():
    previous = get_format_locale()
    try:
        set_format_locale("fr_FR")
        row = replace(_row(1), all_in_ev_calculated=True, all_in_ev_minor=200, big_blind_minor=0)
        report = _report_from_rows([row], Window())
        assert report.ev.calculated_hands == 1
        assert report.ev.bb_calculated_hands == 0
        assert report.ev.ev_bb_per_100 is None
        assert "Unavailable" in ev_text(report.ev)
        assert "2,6%" in ev_text(EvCoverage(312, 12_000, 0.0, "priced", 312))
    finally:
        set_format_locale(previous)


def test_missing_rewards_and_mixed_currency_are_not_zero():
    report = _report_from_rows([_row(1), replace(_row(2), currency="EUR")], Window())
    assert report.profit_minor is None
    assert report.rake_minor is None
    assert "Withheld" in rake_text(report)
    assert rewards_text(report) == "Not recorded"
    assert report.ev.ev_bb_per_100 is None
