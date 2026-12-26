"""Draw ledger navigation opens the exact verified pre-action frame."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.draw_decision_reference import make_draw_reference, persisted_identity
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.GuiResearchBrowser import _DRAW_SOURCE_ROLE, GuiResearchBrowser, _DrawDecisionLedgerDialog
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, STEP_ACTION


@pytest.fixture
def legacy_config(tmp_path):
    cfg = Configuration.Config(file="HUD_config.xml.example")
    params = cfg.get_db_parameters()
    params.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": str(tmp_path / "synthetic.sqlite3"),
            "db-user": "test",
            "db-password": "test",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "synthetic.sqlite3"),
            "db-path": "",
        }
    )
    cfg.get_db_parameters = lambda: params
    return cfg


SYNTHETIC_HAND = """PokerStars Game #990000156401:  Triple Draw 2-7 Lowball Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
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
Gamma: checks
Alpha: checks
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


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    widgets = []

    def build(_):
        path = tmp_path / "synthetic-draw.txt"
        path.write_text(SYNTHETIC_HAND)
        importer.addImportFile(str(path), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        hand_id = cursor.fetchone()[0]
        assert hand_id is not None
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [int(hand_id)], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        widgets.append(widget)
        return widget

    yield build
    for widget in widgets:
        widget.close()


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


def verified_row(original, step, kind=None):
    hand = original.shared_hand
    identity = persisted_identity(hand, step.actions_applied)
    if identity is None or identity[2] < 1:
        return None
    ref = make_draw_reference(
        database_hand_id=original.shared_hand_id, site_name=hand.sitename, site_hand_id=hand.handid,
        variant="27_3draw", player_id=step.actor, draw_number=identity[2], street=identity[2],
        street_action_index=identity[1] - 1, action_no=step.actions_applied, action_type=step.action,
        source_identity=identity, transition_kind=kind,
    )
    if ref is None:
        return None
    row = {
        "database_hand_id": original.shared_hand_id, "hand_id": hand.handid, "player_id": step.actor,
        "draw_number": ref.draw_number, "street": ref.street, "action_no": ref.action_no,
        "action_type": ref.action_type, "draw_reference": ref.as_dict(),
        "decision_id": list(ref.decision_id),
    }
    if kind:
        row.update(transition_kind=kind, decision_id=[ref.database_hand_id, ref.player_id, ref.draw_number, ref.action_no])
    return row


def test_draw_rows_open_distinct_verified_pre_action_frames(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("draw/triple_draw.txt")
    contexts = original.replay_contexts
    assert contexts.consistent
    by_actor = {}
    for step in contexts.steps:
        if step.kind == STEP_ACTION and step.action in {"checks", "bets", "calls", "raises", "folds"}:
            row = verified_row(original, step)
            if row:
                by_actor.setdefault(step.actor, []).append(row)
    actor, rows = next((actor, rows) for actor, rows in by_actor.items() if len(rows) >= 2)
    rows = rows[:2]
    selected = [row["action_no"] for row in rows]
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, rows)
    qtbot.addWidget(dialog)
    frames = []
    dialog.show()
    qtbot.wait(50)
    try:
        for index, action_no in enumerate(selected):
            item = dialog.table.item(index, 5)
            dialog.table.scrollToItem(item)
            pos = dialog.table.visualItemRect(item).center()
            assert dialog.table.viewport().rect().contains(pos)
            qtbot.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            qtbot.mouseDClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            qtbot.waitUntil(lambda: len(browser.replayers) == index + 1)
            opened = browser.replayers[-1]
            context = opened.replay_contexts.at(opened._frame_on_screen())
            assert context.phase == PHASE_PRE_ACTION
            expected = next(
                step for step in contexts.steps if step.kind == STEP_ACTION and step.actions_applied == action_no
            )
            assert (context.next_action.action_no, context.next_action.actor, context.next_action.street) == (
                action_no,
                actor,
                expected.action_street,
            )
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
    wrong_actor = _DrawDecisionLedgerDialog(
        browser,
        rate,
        [
            {
                "database_hand_id": original.shared_hand_id,
                "action_no": step.actions_applied,
                "player_id": "wrong actor",
            }
        ],
    )
    qtbot.addWidget(wrong_actor)
    wrong_actor.table.itemDoubleClicked.emit(wrong_actor.table.item(0, 0))
    assert "unavailable" in wrong_actor.navigation_status.text().lower()
    assert not browser.replayers


def test_valid_retry_clears_unavailable_status(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("draw/triple_draw.txt")
    row = next(row for step in original.replay_contexts.steps if step.kind == STEP_ACTION
               if (row := verified_row(original, step)) is not None)
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="fold_vs_pat")
    dialog = _DrawDecisionLedgerDialog(
        browser,
        rate,
        [dict(row, player_id="wrong actor"), row],
    )
    qtbot.addWidget(dialog)
    instruction = dialog.navigation_status.text()
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert "unavailable" in dialog.navigation_status.text().lower()
    dialog.table.itemDoubleClicked.emit(dialog.table.item(1, 0))
    assert dialog.navigation_status.text() == instruction
    assert len(browser.replayers) == 1
    browser.replayers[0].close()


def test_transition_row_opens_its_source_action(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("draw/triple_draw.txt")
    step = next(
        step for step in original.replay_contexts.steps
        if step.kind == STEP_ACTION and step.action == "stands pat" and verified_row(original, step, "break_pat")
    )
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    rate = SimpleNamespace(variant="27_3draw", rule_version="test", draw_number=1, metric="break_pat")
    row = verified_row(original, step, "break_pat")
    dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
    qtbot.addWidget(dialog)
    try:
        dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
        opened = browser.replayers[-1]
        context = opened.replay_contexts.at(opened._frame_on_screen())
        assert context.phase == PHASE_PRE_ACTION
        assert (context.next_action.action_no, context.next_action.actor) == (step.actions_applied, step.actor)
    finally:
        for opened in browser.replayers:
            opened.close()


def test_browser_filter_reset_and_sorted_matrix_navigation(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("synthetic")
    browser = GuiResearchBrowser(None, None, None, db=fresh_db)
    qtbot.addWidget(browser)
    browser.conf = legacy_config
    browser.sql = fresh_db.sql
    browser.main_window = MagicMock()
    browser.resize(1280, 720)
    browser.show()
    browser.pane_switcher.set_active(1)
    browser.set_metric("draw_advantage")
    browser.group_edit.clear()

    def run_query():
        browser.run_query()
        qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)

    run_query()
    assert browser.draw_matrix_table.rowCount() > 0
    game = next(row for row in browser._filter_rows if row.spec.name == "game")
    game.value_edit.setText("no such game")
    run_query()
    assert browser.draw_matrix_table.rowCount() == 0
    game.value_edit.clear()
    run_query()
    table = browser.draw_matrix_table
    browser.draw_result_tabs.setCurrentIndex(1)
    browser.draw_matrix_detail_tabs.setCurrentIndex(0)
    table.setSortingEnabled(True)
    table.sortItems(6, Qt.SortOrder.DescendingOrder)
    cell = table.item(0, 6)
    table.scrollToItem(cell)
    qtbot.wait(100)
    assert table.isVisible()
    pos = table.visualItemRect(cell).center()
    assert table.viewport().rect().contains(pos)
    expected = cell.data(_DRAW_SOURCE_ROLE)
    qtbot.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: bool(getattr(browser, "replayers", [])), timeout=5000)
    replay = browser.replayers[-1]
    try:
        assert replay.shared_hand_id == original.shared_hand_id == expected["database_hand_id"]
        # The matrix opens the source hand. Exact decision navigation belongs
        # to the ledger dialog and is checked separately above.
        assert replay.shared_hand is not None
    finally:
        replay.close()
        browser.close()
