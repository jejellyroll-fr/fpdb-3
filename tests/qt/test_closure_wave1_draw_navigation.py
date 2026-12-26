"""Draw ledger navigation opens the exact verified pre-action frame."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _DrawDecisionLedgerDialog
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, STEP_ACTION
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
    original = make_replayer("draw/triple_draw.txt")
    contexts = original.replay_contexts
    assert contexts.consistent
    by_actor = {}
    for step in contexts.steps:
        if step.kind == STEP_ACTION and step.action in {"checks", "bets", "calls", "raises", "folds"}:
            by_actor.setdefault(step.actor, []).append(step.actions_applied)
    actor, actions = next((actor, actions) for actor, actions in by_actor.items() if len(actions) >= 2)
    selected = actions[:2]
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    rows = [
        {"database_hand_id": original.shared_hand_id, "action_no": n, "player_id": actor}
        for n in selected
    ]
    dialog = _DrawDecisionLedgerDialog(browser, rate, rows)
    qtbot.addWidget(dialog)
    frames = []
    try:
        for index, action_no in enumerate(selected):
            dialog.table.itemDoubleClicked.emit(dialog.table.item(index, 5))
            opened = browser.replayers[-1]
            qtbot.addWidget(opened)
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
    original = make_replayer("draw/triple_draw.txt")
    step = next(step for step in original.replay_contexts.steps if step.kind == STEP_ACTION)
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, [
        {"database_hand_id": original.shared_hand_id, "action_no": step.actions_applied, "player_id": "wrong actor"},
        {"database_hand_id": original.shared_hand_id, "action_no": step.actions_applied, "player_id": step.actor},
    ])
    qtbot.addWidget(dialog)
    instruction = dialog.navigation_status.text()
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert "unavailable" in dialog.navigation_status.text().lower()
    dialog.table.itemDoubleClicked.emit(dialog.table.item(1, 0))
    assert dialog.navigation_status.text() == instruction
    assert len(browser.replayers) == 1
    qtbot.addWidget(browser.replayers[0])
    browser.replayers[0].close()


def test_transition_row_opens_its_source_action(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("draw/triple_draw.txt")
    step = next(
        step for step in original.replay_contexts.steps
        if step.kind == STEP_ACTION and step.action in {"stands pat", "discards"}
    )
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="break_pat")
    row = {
        "database_hand_id": original.shared_hand_id,
        "player_id": step.actor,
        "draw_number": 1,
        "transition_kind": "break_pat",
        "decision_id": [original.shared_hand_id, step.actor, 1, step.actions_applied],
    }
    dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
    qtbot.addWidget(dialog)
    try:
        dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
        opened = browser.replayers[-1]
        qtbot.addWidget(opened)
        context = opened.replay_contexts.at(opened._frame_on_screen())
        assert context.phase == PHASE_PRE_ACTION
        assert (context.next_action.action_no, context.next_action.actor) == (step.actions_applied, step.actor)
    finally:
        for opened in browser.replayers:
            opened.close()
