"""Draw ledger navigation opens the exact verified pre-action frame."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _DrawDecisionLedgerDialog
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, STEP_ACTION
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.qt import test_replayer_frame_selection

make_replayer = test_replayer_frame_selection.make_replayer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class Browser(QWidget):
    _open_in_replayer = GuiResearchBrowser._open_in_replayer

    def __init__(self, config, db):
        super().__init__()
        self.conf = config
        self.db = db
        self.sql = db.sql
        self.main_window = MagicMock()
        self.replayers = []


def test_draw_rows_open_distinct_verified_pre_action_frames(make_replayer, legacy_config, fresh_db, qtbot):
    make_replayer("draw/triple_draw.txt")
    report = run_draw_advantage_research(fresh_db, {})
    by_actor = {}
    for row in report.decision_ledger:
        if row["metric"] == "fold_vs_pat":
            by_actor.setdefault(row["player_id"], []).append(row)
    actor, rows = next((actor, rows) for actor, rows in by_actor.items() if len(rows) >= 2)
    rows = rows[:2]
    selected = [row["action_no"] for row in rows]
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, rows)
    qtbot.addWidget(dialog)
    frames = []
    try:
        for index, action_no in enumerate(selected):
            dialog.table.itemDoubleClicked.emit(dialog.table.item(index, 5))
            opened = browser.replayers[-1]
            context = opened.replay_contexts.at(opened._frame_on_screen())
            assert context.phase == PHASE_PRE_ACTION
            assert (context.next_action.action_no, context.next_action.actor) == (action_no, actor)
            assert not opened.playing
            frames.append(opened._frame_on_screen())
        assert frames[0] != frames[1]
        assert len(browser.replayers) == 2
    finally:
        for opened in browser.replayers:
            opened.close()


def test_missing_or_mismatched_action_is_reported_without_seeking(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("draw/triple_draw.txt")
    step = next(step for step in original.replay_contexts.steps if step.kind == STEP_ACTION)
    frame = original._frame_on_screen()
    assert not original.seek_before_action(step.actions_applied, "wrong actor")
    assert not original.seek_before_action(0, step.actor)
    assert not original.seek_before_action(True, step.actor)
    assert not original.seek_before_action(999999, step.actor)
    assert original._frame_on_screen() == frame
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, [{"database_hand_id": original.shared_hand_id}])
    qtbot.addWidget(dialog)
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert "unavailable" in dialog.navigation_status.text().lower()
    assert not browser.replayers
    wrong_actor = _DrawDecisionLedgerDialog(browser, rate, [{
        "database_hand_id": original.shared_hand_id, "action_no": step.actions_applied, "player_id": "wrong actor",
    }])
    qtbot.addWidget(wrong_actor)
    wrong_actor.table.itemDoubleClicked.emit(wrong_actor.table.item(0, 0))
    assert "unavailable" in wrong_actor.navigation_status.text().lower()
    assert not browser.replayers


def test_valid_retry_clears_unavailable_status(make_replayer, legacy_config, fresh_db, qtbot):
    make_replayer("draw/triple_draw.txt")
    report = run_draw_advantage_research(fresh_db, {})
    row = next(r for r in report.decision_ledger if r["metric"] == "fold_vs_pat")
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, [dict(row, player_id="wrong actor"), row])
    qtbot.addWidget(dialog)
    instruction = dialog.navigation_status.text()
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert "unavailable" in dialog.navigation_status.text().lower()
    dialog.table.itemDoubleClicked.emit(dialog.table.item(1, 0))
    assert dialog.navigation_status.text() == instruction
    assert len(browser.replayers) == 1
    browser.replayers[0].close()


def test_transition_row_opens_its_source_action(make_replayer, legacy_config, fresh_db, qtbot):
    make_replayer("draw/triple_draw.txt")
    report = run_draw_advantage_research(fresh_db, {})
    row = next(r for r in report.transition_details if r["transition_kind"] == "break_pat")
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="break_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
    qtbot.addWidget(dialog)
    try:
        dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
        opened = browser.replayers[-1]
        context = opened.replay_contexts.at(opened._frame_on_screen())
        assert context.phase == PHASE_PRE_ACTION
        assert (context.next_action.action_no, context.next_action.actor) == (row["decision_id"][3], row["player_id"])
    finally:
        for opened in browser.replayers:
            opened.close()
