"""Cumulative session samples keep period identity and missing data."""

from datetime import datetime, timedelta

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.longitudinal_curve_widget import curve_bounds
from fpdb_3_legacy.longitudinal_curves import PairedCurves, session_samples
from fpdb_3_legacy.research_longitudinal import HandRow, Window, _report_from_rows
from fpdb_3_legacy.research_longitudinal_paired import PairedConsent, compare_paired_with_series
from tests.helpers import analytics_golden as golden
from tests.test_research_longitudinal import seed_longitudinal_corpus


def hand(number, hour, profit=1600, blind=100):
    return HandRow(number, 1, datetime(2026, 1, 1) + timedelta(hours=hour), profit, profit, False,
                   0, blind, "EUR", "holdem", False)


@pytest.mark.parametrize(("count_a", "count_b"), [(20, 24), (24, 20)])
def test_curves_stop_at_their_own_final_session(count_a, count_b):
    a = [hand(i + 1, i) for i in range(count_a)]
    b = [hand(i + 100, i, profit=3200) for i in range(count_b)]
    curves = PairedCurves(session_samples("A", a), session_samples("B", b))
    assert len(curves.before) == count_a and len(curves.after) == count_b
    assert curves.before[0].quote.open_bb == curves.after[0].quote.open_bb == 0
    assert curves.before[-1].close_bb == _report_from_rows(a, Window()).profit_bb == count_a * 16
    assert curves.after[-1].close_bb == _report_from_rows(b, Window()).profit_bb == count_b * 32
    assert curve_bounds(curves) == (0, max(count_a * 16, count_b * 32), max(count_a, count_b))
    assert curves.sample("A", count_a).hand_ids == (count_a,)
    assert curves.sample("B", count_b + 1) is None


def test_ties_negative_first_and_missing_blinds_do_not_join_across_gap():
    rows = [hand(3, 0, -200), hand(2, 0, -100), hand(4, 1, blind=0), hand(5, 2)]
    samples = session_samples("A", rows)
    assert samples[0].hand_ids == (2, 3)
    assert samples[0].close_bb == -3
    assert samples[1].close_bb is None and samples[2].close_bb is None
    assert samples[2].hand_ids == (5,) and samples[2].unavailable_reason
    assert curve_bounds(PairedCurves(samples, ())) == (-3, 0, 3)


def test_stake_is_shown_only_when_established_for_every_hand():
    samples = session_samples("A", [hand(1, 0), hand(2, 0, blind=200), hand(3, 1, blind=0), hand(4, 2)])
    assert samples[0].stake_status == "mixed" and samples[0].stake_minor is None
    assert samples[1].stake_status == "unknown" and samples[1].profit_bb is None
    assert samples[2].stake_status == "known" and samples[2].stake_minor == 100
    assert samples[2].display_quote.close_bb is None


def test_series_share_authorized_reads_and_stake_filter(tmp_path, monkeypatch):
    import fpdb_3_legacy.research_longitudinal_paired as paired

    db = Database(golden.build_config(tmp_path))
    try:
        db.recreate_tables()
        seed_longitudinal_corpus(db.get_cursor(), "?")
        db.commit()
        reads = []
        read = paired.read_series

        def counted(*args):
            reads.append(args[1])
            return read(*args)

        monkeypatch.setattr(paired, "read_series", counted)
        windows = (Window(datetime(2026, 3, 1), datetime(2026, 3, 2)),
                   Window(datetime(2026, 3, 2), datetime(2026, 3, 4)))
        filters = {"player": ["Hero"], "big_blind": (100, 100)}
        with pytest.raises(ValueError, match="consents|consent|identity"):
            compare_paired_with_series(db, filters, *windows, consent=PairedConsent(False))
        assert not reads
        report, curves = compare_paired_with_series(db, filters, *windows, consent=PairedConsent(True))
        assert len(reads) == 2
        assert curves.before[-1].close_bb == pytest.approx(report.before.profit_bb)
        assert curves.after[-1].close_bb == pytest.approx(report.after.profit_bb)
        assert {hand_id for sample in curves.after for hand_id in sample.hand_ids} == {13, 14}
    finally:
        db.disconnect()
