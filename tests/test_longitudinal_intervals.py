"""Interval presentation uses the paired estimate and its own interval."""

from dataclasses import replace
from datetime import datetime

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.longitudinal_intervals import IntervalRow, interval_description, interval_rows, interval_scale
from fpdb_3_legacy.research_longitudinal import Uncertainty, Window
from fpdb_3_legacy.research_longitudinal_paired import PairedConsent, compare_paired
from tests.helpers import analytics_golden as golden
from tests.test_research_longitudinal import seed_longitudinal_corpus


@pytest.mark.parametrize(("low", "high", "contains"), [
    (1.0, 3.0, False), (-3.0, -1.0, False), (0.0, 2.0, True), (-2.0, 0.0, True),
    (0.0, 0.0, True), (0.00001, 1.0, False), (-1.0, -0.00001, False), (None, None, None),
])
def test_zero_containment_uses_values_before_display_rounding(low, high, contains):
    row = IntervalRow("B − A", 1, Uncertainty("test", "session", low=low, high=high))
    assert row.contains_zero is contains


def test_scale_includes_zero_estimates_outside_intervals_and_degenerate_values():
    interval = Uncertainty("test", "session", low=-2, high=3)
    rows = (IntervalRow("A", 12, interval), IntervalRow("B", None, interval))
    low, high = interval_scale(rows)
    assert low < -2 and high > 12
    assert interval_scale(()) == (-1, 1)
    assert "Interval unavailable" in interval_description(
        IntervalRow("A", None, Uncertainty("unsupported", "session", reason="one usable session")),
    )


def test_change_uses_paired_interval_not_subtracted_marginals(tmp_path):
    db = Database(golden.build_config(tmp_path))
    try:
        db.recreate_tables()
        seed_longitudinal_corpus(db.get_cursor(), "?")
        db.commit()
        args = (db, {"player": ["Hero"]}, Window(datetime(2026, 3, 1), datetime(2026, 3, 2)),
                Window(datetime(2026, 3, 2), datetime(2026, 3, 4)))
        result = compare_paired(*args, consent=PairedConsent(True, "Synthetic"))
        assert compare_paired(*args, consent=PairedConsent(True, "Synthetic")).interval == result.interval
        a = Uncertainty("test", "session", low=-9.6434, high=17.1463, replicates=2000)
        b = Uncertainty("test", "session", low=-2.1409, high=16.0494, replicates=2000)
        paired = Uncertainty("test", "session", low=-4.7317, high=11.0917, replicates=2000)
        result = replace(result, before=replace(result.before, uncertainty=a), after=replace(result.after, uncertainty=b),
                         delta_bb_per_100=3.2, interval=paired)
        rows = interval_rows(result)
        assert rows[2].estimate == 3.2
        assert rows[2].interval == paired
        assert rows[2].interval.low != b.low - a.high
        assert rows[2].contains_zero
    finally:
        db.disconnect()
