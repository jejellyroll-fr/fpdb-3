"""Offscreen Research drill-down for observed draw transitions."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy import GuiResearchBrowser as gui
from fpdb_3_legacy.research_draw_advantage import DrawAdvantageResearchReport, _transition_research_rows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_transition_rate_drilldown_shows_next_draw_and_opens_source(qtbot, monkeypatch):
    from fpdb_3_legacy.draw_decision_reference import DrawDecisionReference

    reference = DrawDecisionReference(
        81,
        "PokerStars",
        90001,
        "27_3draw",
        "A",
        1,
        1,
        2,
        5,
        "stands pat",
        (5, 3, 1, "A", 10, 9, 0, 0, 0, False),
        transition_kind="break_pat",
    )
    source = {
        "draw_reference": reference.as_dict(),
        "database_hand_id": 81,
        "site_hand_id": 90001,
        "variant": "27_3draw",
        "rule_version": "synthetic-v1",
        "kind": "break_pat",
        "player_id": "A",
        "draw_number": 1,
        "source_action_no": 5,
        "next_action_no": 12,
        "previous_count": 0,
        "next_count": 2,
        "outcome": "break",
        "pressure_exposures": ({"kind": "raise", "aggressor": "B", "aggression_action_no": 8},),
        "bettor": None,
        "bettor_next_count": None,
        "facing_kind": None,
        "reason": None,
    }
    summary = [
        {
            "metric": "break_pat_vs_raise",
            "variant": "27_3draw",
            "rule_version": "synthetic-v1",
            "draw_number": 1,
            "facing_kind": "all",
            "numerator": 1,
            "denominator": 1,
            "unknown": 0,
            "folds": 0,
            "terminal": 0,
            "excluded": 0,
        }
    ]
    rates, details = _transition_research_rows([source], summary, 1)
    rate = rates[0]
    details = [row for row in details if row["metric"] == rate.metric]
    browser = QWidget()
    qtbot.addWidget(browser)
    browser._last_result = DrawAdvantageResearchReport({}, 1, tuple(rates), {}, transition_details=tuple(details))
    browser.drill_mode_combo = SimpleNamespace(currentIndex=lambda: 0)
    opened = []

    def open_decision(ids, *, decision):
        opened.append((ids, decision))
        return True

    browser._open_in_replayer = open_decision
    seen = []

    class InspectDialog(gui._DrawDecisionLedgerDialog):
        def show(self):
            seen.append(self)

    monkeypatch.setattr(gui, "_DrawDecisionLedgerDialog", InspectDialog)
    gui.GuiResearchBrowser._open_draw_decision_detail(browser, rate)
    dialog = seen[0]
    headers = [dialog.table.horizontalHeaderItem(i).text() for i in range(dialog.table.columnCount())]
    assert dialog.table.item(0, headers.index("Next action")).text() == "12"
    assert dialog.table.item(0, headers.index("Next draw")).text() == "2"
    assert dialog.table.item(0, headers.index("Outcome")).text() == "break"
    assert dialog.table.item(0, headers.index("Raise exposures")).text() == "raise B #8"
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert opened == [([81], reference)]
    dialog.close()


def test_draw_detail_routes_legacy_and_transition_ledgers_separately(qtbot, monkeypatch):
    browser = QWidget()
    qtbot.addWidget(browser)
    browser.drill_mode_combo = SimpleNamespace(currentIndex=lambda: 0)
    legacy = {"variant": "27_3draw", "rule_version": "v1", "draw_number": 2, "metric": "fold_vs_pat"}
    transition = {**legacy, "metric": "break_pat", "transition_kind": "break_pat"}
    browser._last_result = DrawAdvantageResearchReport(
        {}, 1, (), {}, decision_ledger=(legacy,), transition_details=(transition,)
    )
    captured = []

    def capture_dialog(_parent, _rate, rows):
        captured.append(rows)
        dialog = QWidget()
        qtbot.addWidget(dialog)
        return dialog

    monkeypatch.setattr(gui, "_DrawDecisionLedgerDialog", capture_dialog)
    for metric in ("fold_vs_pat", "break_pat"):
        rate = SimpleNamespace(variant="27_3draw", rule_version="v1", draw_number=2, metric=metric)
        gui.GuiResearchBrowser._open_draw_decision_detail(browser, rate)
    assert captured == [[legacy], [transition]]


def test_research_labels_distinguish_opening_bet_coverage(qtbot, legacy_config, fresh_db):
    browser = gui.GuiResearchBrowser(legacy_config, None, None, db=fresh_db)
    qtbot.addWidget(browser)
    report = DrawAdvantageResearchReport(
        filters={},
        min_sample=1,
        rates=(),
        coverage={"candidate_hands": 1, "opening_advantage_known": 0, "opening_advantage_unknown": 2},
    )
    browser._render_draw_advantage(report)
    assert browser.sample_label.text() == "1 candidate hands; 0 known opening-bet opportunities; 2 opening-bet unknown"
    headers = [browser.result_table.horizontalHeaderItem(i).text() for i in range(browser.result_table.columnCount())]
    assert "Events / opportunities" in headers
