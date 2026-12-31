"""A comparison belongs to the applied study, and cannot outlive it."""

import pytest

from fpdb_3_legacy.chip_flow_study import StudyCohort, compare_periods
from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("change", ["filters", "study", "sample"])
def test_comparison_closes_when_its_context_changes(qtbot, monkeypatch, change):
    unit = FlowUnit("cash", "EUR")
    report = aggregate_flows([HandLedger(11, unit, (SeatLedger(1, 1, 100, 0),
                                                   SeatLedger(2, 2, 100, 195)), 200, 5)])
    cohort = StudyCohort((11,), unit, 1, {}, 10)
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_start_query", lambda _filters: None)
    window._study = (cohort, cohort)
    window._comparison = compare_periods(cohort, report, cohort, report)
    window._compare_periods()
    dialog = window._comparison_dialog
    assert dialog.isVisible()
    if change == "filters":
        window._filters_changed()
    elif change == "study":
        window.load_study(StudyCohort((12,), unit, 1, {}, 10))
    else:
        window.load()
    assert not dialog.isVisible()
    assert window._comparison_dialog is None
