"""Independent action annotations for a synthetic three-player triple draw."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _DrawDecisionLedgerDialog
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

# Global numbering includes the two blind posts. Draw actions precede betting
# on each street. The annotations below are counted from this source text.
HAND = """PokerStars Game #990000156401:  Triple Draw 2-7 Lowball Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Synthetic' 3-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
Seat 3: Gamma ($10 in chips)
Beta: posts small blind $0.05
Gamma: posts big blind $0.10
*** DEALING HANDS ***
Dealt to Alpha [2c 3d 4h 7s 9c]
Alpha: raises $0.10 to $0.20
Beta: calls $0.15
Gamma: calls $0.10
*** FIRST DRAW ***
Beta: discards 1 card
Gamma: discards 2 cards
Alpha: stands pat
Beta: checks
Gamma: bets $0.05
Alpha: calls $0.05
Beta: calls $0.05
*** SECOND DRAW ***
Beta: discards 1 card
Gamma: stands pat
Alpha: discards 1 card
Beta: checks
Gamma: bets $0.10
Alpha: calls $0.10
Beta: calls $0.10
*** THIRD DRAW ***
Beta: stands pat
Gamma: discards 1 card
Alpha: stands pat
Beta: checks
Gamma: checks
Alpha: checks
*** SHOW DOWN ***
Alpha: shows [2c 3d 4h 7s 9c] (a 9,7,4,3,2 low)
Alpha collected $0.75 from pot
*** SUMMARY ***
Total pot $0.75 | Rake $0
Seat 1: Alpha showed [2c 3d 4h 7s 9c] and won ($0.75) with a 9,7,4,3,2 low
Seat 2: Beta mucked
Seat 3: Gamma mucked
"""

DECISIONS = {
    9: ("Beta", 1, "checks"),
    10: ("Gamma", 1, "bets"),
    11: ("Alpha", 1, "calls"),
    12: ("Beta", 1, "calls"),
    16: ("Beta", 2, "checks"),
    17: ("Gamma", 2, "bets"),
    18: ("Alpha", 2, "calls"),
}
TRANSITIONS = {
    8: ("Alpha", "break_pat", "stands pat"),
    18: ("Alpha", "call_then_pat", "calls"),
    14: ("Gamma", "break_pat", "stands pat"),
    20: ("Beta", "break_pat", "stands pat"),
}


class Browser(QWidget):
    _open_in_replayer = GuiResearchBrowser._open_in_replayer
    _open_draw_matrix_hand = GuiResearchBrowser._open_draw_matrix_hand
    _render_draw_matrix = GuiResearchBrowser._render_draw_matrix

    def __init__(self, config, db):
        super().__init__()
        from PySide6.QtWidgets import QLabel, QTableWidget

        self.conf, self.db, self.sql = config, db, db.sql
        self.main_window = MagicMock()
        self.replayers = []
        self.draw_matrix_table = QTableWidget(self)
        self.draw_matrix_summary = QTableWidget(self)
        self.result_note = QLabel(self)
        self.drill_mode_combo = SimpleNamespace(currentIndex=lambda: 0)


def check_matrix(browser, report, expected):
    browser._render_draw_matrix(report)
    table = browser.draw_matrix_table
    table.setSortingEnabled(True)
    table.sortItems(4, Qt.SortOrder.DescendingOrder)
    found = set()
    for index in range(table.rowCount()):
        cell = table.item(index, 6).data(Qt.ItemDataRole.UserRole + 3)
        action = cell["decision_id"][4]
        if action not in expected:
            continue
        actor, _draw, word = expected[action]
        browser._open_draw_matrix_hand(table.item(index, 8))
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert (context.phase, context.next_action.action_no, context.next_action.actor) == (
            PHASE_PRE_ACTION,
            action,
            actor,
        )
        assert replay.replay_contexts.stream[action - 1].word == word
        assert replay.stateSlider.value() == context.frame_index and not replay.playing
        found.add(action)
        replay.close()
    assert found == set(expected)


def test_multiround_ledger_matrix_and_transitions(importer, fresh_db, legacy_config, tmp_path, qtbot):
    path = tmp_path / "synthetic.txt"
    path.write_text(HAND, encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)

    def check(row, action, actor, kind, expected_type):
        rate = SimpleNamespace(
            variant=row["variant"],
            rule_version=row["rule_version"],
            draw_number=row["draw_number"],
            metric=row["metric"],
        )
        dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
        qtbot.addWidget(dialog)
        dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert context.phase == PHASE_PRE_ACTION
        assert (context.next_action.action_no, context.next_action.actor) == (action, actor)
        assert replay.replay_contexts.stream[action - 1].word == expected_type
        assert len(context.history) == action - 1
        assert replay.stateSlider.value() == context.frame_index and not replay.playing
        if kind == "transition":
            assert row["transition_kind"] == TRANSITIONS[action][1]
        replay.close()

    try:
        for filtered in (False, True):
            report = run_draw_advantage_research(fresh_db, {})
            ledger = {r["action_no"]: r for r in report.decision_ledger if not filtered or r["draw_number"] == 2}
            expected = {n: v for n, v in DECISIONS.items() if not filtered or v[1] == 2}
            for action, (actor, _draw, word) in expected.items():
                check(ledger[action], action, actor, "ledger", word)
            check_matrix(browser, report, expected)
            transitions = {r["decision_id"][3]: r for r in report.transition_details}
            for action, (actor, _kind, word) in TRANSITIONS.items():
                check(transitions[action], action, actor, "transition", word)
    finally:
        for replay in browser.replayers:
            replay.close()
            replay.deleteLater()
