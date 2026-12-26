"""Regression controls for exact Draw navigation and stale source evidence."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QWidget

from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _DrawDecisionLedgerDialog
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION, STEP_ACTION
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.qt import test_replayer_frame_selection

make_replayer = test_replayer_frame_selection.make_replayer
pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


class Browser(QWidget):  # pylint: disable=too-many-instance-attributes
    # The harness supplies the widget fields used by the real browser methods.
    _open_in_replayer = GuiResearchBrowser._open_in_replayer
    _open_draw_matrix_hand = GuiResearchBrowser._open_draw_matrix_hand
    _render_draw_matrix = GuiResearchBrowser._render_draw_matrix
    _open_draw_decision_detail = GuiResearchBrowser._open_draw_decision_detail

    def __init__(self, config, db):
        super().__init__()
        self.conf, self.db, self.sql = config, db, db.sql
        self.main_window = MagicMock()
        self.replayers = []
        self.draw_matrix_table = QTableWidget(self)
        self.draw_matrix_summary = QTableWidget(self)
        self.result_note = QLabel(self)
        self.drill_mode_combo = SimpleNamespace(currentIndex=lambda: 0)
        self.draw_matrix_table.itemDoubleClicked.connect(self._open_draw_matrix_hand)


@pytest.fixture
def draw_case(make_replayer, legacy_config, fresh_db, qtbot):
    original = make_replayer("draw/triple_draw.txt")
    report = run_draw_advantage_research(fresh_db, {})
    browser = Browser(legacy_config, fresh_db)
    qtbot.addWidget(browser)
    yield original, report, browser
    for replay in browser.replayers:
        replay.close()
        replay.deleteLater()


def test_matrix_opens_exact_pre_action_after_sort(draw_case):
    _, report, browser = draw_case
    browser._render_draw_matrix(report)
    table = browser.draw_matrix_table
    assert table.rowCount() >= 2
    table.setSortingEnabled(True)
    table.sortItems(4)
    for row in range(table.rowCount()):
        from PySide6.QtCore import Qt

        source = table.item(row, 6).data(Qt.ItemDataRole.UserRole + 3)
        key = source["decision_id"]
        table.itemDoubleClicked.emit(table.item(row, 8))
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert context.phase == PHASE_PRE_ACTION
        assert (
            context.db_hand_id,
            context.next_action.actor,
            context.next_action.street_index,
            context.next_action.street_action_no,
            context.next_action.action_no,
        ) == (key[0], key[1], key[2], key[3] + 1, key[4])
        assert not replay.playing
        assert replay.stateSlider.value() == context.frame_index
        assert len(context.history) == context.next_action.action_no - 1
        assert not hasattr(context.next_action, "action_type")
        replay.close()


def test_contradictory_action_is_refused(draw_case, qtbot):
    original, report, browser = draw_case
    candidates = [r for r in report.decision_ledger if r["metric"] == "fold_vs_pat"]
    assert candidates
    row = dict(candidates[0])
    other = next(
        s
        for s in original.replay_contexts.steps
        if s.kind == STEP_ACTION and s.actor == row["player_id"] and s.actions_applied != row["action_no"]
    )
    row["action_no"] = other.actions_applied
    rate = SimpleNamespace(
        variant=row["variant"], rule_version=row["rule_version"], draw_number=row["draw_number"], metric=row["metric"]
    )
    dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
    qtbot.addWidget(dialog)
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 5))
    assert not browser.replayers, "contradictory action and decision key must not open"
    assert "unavailable" in dialog.navigation_status.text().lower()


def test_wrong_transition_action_is_refused(draw_case, qtbot):
    original, report, browser = draw_case
    row = next(r for r in report.decision_ledger if r["metric"] == "fold_vs_pat")
    other = next(
        s
        for s in original.replay_contexts.steps
        if s.kind == STEP_ACTION and s.actor == row["player_id"] and s.action != "stands pat"
    )
    rate = SimpleNamespace(
        variant=row["variant"], rule_version=row["rule_version"], draw_number=row["draw_number"], metric="break_pat"
    )
    transition = dict(
        row,
        transition_kind="break_pat",
        action_no=other.actions_applied,
        decision_id=[row["database_hand_id"], row["player_id"], row["draw_number"], other.actions_applied],
        action_type="stands pat",
    )
    dialog2 = _DrawDecisionLedgerDialog(browser, rate, [transition])
    qtbot.addWidget(dialog2)
    dialog2.table.itemDoubleClicked.emit(dialog2.table.item(0, 0))
    assert not browser.replayers, "a different action type cannot certify a stand pat"
    assert "unavailable" in dialog2.navigation_status.text().lower()


def test_old_report_rejects_modified_persisted_street_index(draw_case, fresh_db, qtbot):
    original, report, browser = draw_case
    rows = [r for r in report.decision_ledger if r["metric"] == "fold_vs_pat"]
    assert len(rows) >= 2
    row = rows[0]
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT id, streetActionNo FROM HandsActions WHERE handId=? AND actionNo=?",
        (row["database_hand_id"], row["action_no"]),
    )
    action_id, index = cursor.fetchone()
    cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (index + 10, action_id))
    fresh_db.connection.commit()
    refreshed = run_draw_advantage_research(fresh_db, {})
    assert not any(
        r["database_hand_id"] == row["database_hand_id"] and r["action_no"] == row["action_no"]
        for r in refreshed.decision_ledger
    )
    rate = SimpleNamespace(
        variant=row["variant"], rule_version=row["rule_version"], draw_number=row["draw_number"], metric=row["metric"]
    )
    dialog = _DrawDecisionLedgerDialog(browser, rate, [row])
    qtbot.addWidget(dialog)
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert not browser.replayers, "stale persisted identity must not open"
    assert "unavailable" in dialog.navigation_status.text().lower()
    other = next(r for r in rows if r["action_no"] != row["action_no"])
    valid = _DrawDecisionLedgerDialog(browser, rate, [other])
    qtbot.addWidget(valid)
    valid.table.itemDoubleClicked.emit(valid.table.item(0, 0))
    assert browser.replayers, "a local mismatch must not invalidate another decision"
    browser.replayers[-1].close()
    cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (index, action_id))
    fresh_db.connection.commit()
    restored = run_draw_advantage_research(fresh_db, {})
    assert any(
        r["database_hand_id"] == row["database_hand_id"] and r["action_no"] == row["action_no"]
        for r in restored.decision_ledger
    )
    dialog.table.itemDoubleClicked.emit(dialog.table.item(0, 0))
    assert browser.replayers


@pytest.mark.parametrize("mutant", ["M18", "M19", "M20"])
def test_replay_frame_mutations(draw_case, monkeypatch, mutant):
    from fpdb_3_legacy.draw_decision_reference import reference_from_row
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    _, report, browser = draw_case
    cell = next(c for g in report.draw_matrix for c in g["pairwise_cells"] if c["decision_id"][4] == 23)
    ref = reference_from_row(cell, surface="matrix")
    assert ref is not None

    def assert_frame(replay):
        context = replay.replay_context()
        assert (context.phase, context.frame_index, context.next_action.action_no) == (PHASE_PRE_ACTION, 25, 23)
        assert replay.stateSlider.value() == 25 and not replay.playing

    assert browser._open_in_replayer([ref.database_hand_id], decision=ref)
    assert_frame(browser.replayers[-1])
    browser.replayers[-1].close()
    original_seek = GuiReplayer.seek_draw_decision

    def mutated_seek(replay, reference):
        if mutant == "M20":
            return True
        assert original_seek(replay, reference)
        if mutant == "M19":
            replay._seek_slider(26)
        else:
            index = next(
                i
                for i, step in enumerate(replay.replay_contexts.steps)
                if step.kind == STEP_ACTION and step.actions_applied == 24
            )
            replay._seek_slider(index - 1)
        return True

    monkeypatch.setattr(GuiReplayer, "seek_draw_decision", mutated_seek)
    assert browser._open_in_replayer([ref.database_hand_id], decision=ref)
    with pytest.raises(AssertionError):
        assert_frame(browser.replayers[-1])
    browser.replayers[-1].close()


def test_sorted_matrix_wrong_row_mutation_m23(draw_case, monkeypatch):
    from PySide6.QtCore import Qt

    _, report, browser = draw_case
    browser._render_draw_matrix(report)
    table = browser.draw_matrix_table
    table.setSortingEnabled(True)
    table.sortItems(4)
    expected = table.item(0, 6).data(Qt.ItemDataRole.UserRole + 3)["decision_id"][4]
    other = next(
        i
        for i in range(1, table.rowCount())
        if table.item(i, 6).data(Qt.ItemDataRole.UserRole + 3)["decision_id"][4] != expected
    )
    browser._open_draw_matrix_hand(table.item(0, 8))
    assert browser.replayers[-1].replay_context().next_action.action_no == expected
    browser.replayers[-1].close()
    original = browser._open_draw_matrix_hand
    monkeypatch.setattr(browser, "_open_draw_matrix_hand", lambda _item: original(table.item(other, 8)))
    browser._open_draw_matrix_hand(table.item(0, 8))
    with pytest.raises(AssertionError):
        assert browser.replayers[-1].replay_context().next_action.action_no == expected
    browser.replayers[-1].close()


def test_navigation_query_budget(draw_case, fresh_db, capsys):
    from time import perf_counter

    from fpdb_3_legacy.draw_decision_reference import reference_from_row, verified_draw_frame

    _, report, browser = draw_case
    row = next(r for r in report.decision_ledger if r["metric"] == "fold_vs_pat")
    ref = reference_from_row(row, surface="ledger")
    assert ref is not None
    measurements = {}
    for mode in ("hand", "decision"):
        counts = []
        fresh_db.connection.set_trace_callback(
            lambda sql, counts=counts: counts.append(1) if sql.lstrip().upper().startswith("SELECT") else None
        )
        try:
            start = perf_counter()
            assert browser._open_in_replayer([ref.database_hand_id], decision=ref if mode == "decision" else None)
            elapsed = perf_counter() - start
        finally:
            fresh_db.connection.set_trace_callback(None)
        replay = browser.replayers[-1]
        start = perf_counter()
        for _ in range(20):
            assert verified_draw_frame(ref, replay.shared_hand, replay.replay_contexts) is not None
        measurements[mode] = {
            "selects": len(counts),
            "navigation_ms": elapsed * 1000,
            "identity_ms": (perf_counter() - start) * 50,
        }
        replay.close()
    assert measurements["decision"]["selects"] == measurements["hand"]["selects"]
    with capsys.disabled():
        import json

        print("draw_navigation_measurements=" + json.dumps(measurements, sort_keys=True))


def test_all_transition_sources_and_multiway_cells(draw_case, qtbot):
    original, report, browser = draw_case
    transitions = {tuple(r["decision_id"]): r for r in report.transition_details if r.get("draw_reference")}
    assert transitions
    for row in transitions.values():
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
        action_no = row["decision_id"][3]
        expected_type = "stands pat" if row["transition_kind"] == "break_pat" else "calls"
        assert context.next_action.action_no == action_no
        assert original.replay_contexts.stream[action_no - 1].word == expected_type
        assert replay.replay_contexts.stream[action_no - 1].word == expected_type
        replay.close()
        dialog.close()

    browser._render_draw_matrix(report)
    from PySide6.QtCore import Qt

    table = browser.draw_matrix_table
    groups = {}
    for index in range(table.rowCount()):
        cell = table.item(index, 6).data(Qt.ItemDataRole.UserRole + 3)
        groups.setdefault(tuple(cell["decision_id"]), []).append(index)
    multiway = [indices for indices in groups.values() if len(indices) > 1]
    assert multiway
    for indices in multiway:
        frames = []
        for index in indices:
            table.itemDoubleClicked.emit(table.item(index, 8))
            replay = browser.replayers[-1]
            frames.append(replay.replay_context().frame_index)
            replay.close()
        assert len(set(frames)) == 1


def test_native_fixture_actions_23_and_24_open_before_action(draw_case):
    _, report, browser = draw_case
    browser._render_draw_matrix(report)
    table = browser.draw_matrix_table
    expected = {23: ("cypis28", "bets", 25), 24: ("bakter9", "calls", 26)}
    for action_no, (actor, action_type, frame) in expected.items():
        from PySide6.QtCore import Qt

        row = next(
            i
            for i in range(table.rowCount())
            if table.item(i, 6).data(Qt.ItemDataRole.UserRole + 3)["decision_id"][4] == action_no
        )
        table.itemDoubleClicked.emit(table.item(row, 8))
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert (context.frame_index, context.next_action.action_no, context.next_action.actor) == (
            frame,
            action_no,
            actor,
        )
        assert replay.replay_contexts.stream[action_no - 1].word == action_type
        assert len(context.history) == action_no - 1
        assert replay.stateSlider.value() == frame and not replay.playing
        replay.close()


def test_native_fixture_rejects_pat_for_all_in_and_discard_as_break_pat(draw_case):
    from dataclasses import replace

    from fpdb_3_legacy.draw_decision_reference import (
        persisted_identity,
        reference_from_row,
        verified_draw_frame,
    )

    original, report, _ = draw_case
    hand, contexts = original.shared_hand, original.replay_contexts
    cell = next(c for g in report.draw_matrix for c in g["pairwise_cells"] if c["decision_id"][4] == 24)
    ref = reference_from_row(cell, surface="matrix")
    assert ref is not None and verified_draw_frame(ref, hand, contexts) is not None
    pat = persisted_identity(hand, 22)
    discard = persisted_identity(hand, 13)
    assert pat is not None and discard is not None
    assert (pat[3], pat[5], ref.action_type) == (ref.player_id, 9, "calls")
    assert discard[5] == 12
    wrong_pat = replace(ref, action_no=22, street_action_index=pat[1] - 1, source_identity=pat)
    wrong_break = replace(
        ref,
        action_no=13,
        player_id=discard[3],
        street=discard[2],
        street_action_index=discard[1] - 1,
        source_identity=discard,
        action_type="stands pat",
        transition_kind="break_pat",
        opponent_id=None,
    )
    assert verified_draw_frame(wrong_pat, hand, contexts) is None
    assert verified_draw_frame(wrong_break, hand, contexts) is None


def test_detail_does_not_block_replayer_interaction(draw_case, qtbot):
    from PySide6.QtCore import Qt

    _, report, browser = draw_case
    browser._last_result = report
    rate = next(r for r in report.rates if r.metric == "fold_vs_pat")
    browser.show()
    browser._open_draw_decision_detail(rate)
    dialog = browser.findChild(_DrawDecisionLedgerDialog)
    assert dialog is not None and dialog.isVisible()
    assert QApplication.activeModalWidget() is None
    item = dialog.table.item(0, 5)
    dialog.table.scrollToItem(item)
    pos = dialog.table.visualItemRect(item).center()
    qtbot.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseDClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: bool(browser.replayers))
    replay = browser.replayers[-1]
    assert replay.isVisible()
    replay.stateSlider.setValue(0)
    assert replay._frame_on_screen() == 0
    replay.close()
    dialog.close()


def test_real_browser_filter_reset_and_sorted_matrix(make_replayer, legacy_config, fresh_db, qtbot):
    from PySide6.QtCore import Qt

    original = make_replayer("draw/triple_draw.txt")
    browser = GuiResearchBrowser(None, None, None, db=fresh_db)
    qtbot.addWidget(browser)
    browser.conf, browser.sql = legacy_config, fresh_db.sql
    browser.main_window = MagicMock()
    browser.show()
    browser.pane_switcher.set_active(1)
    browser.set_metric("draw_advantage")
    browser.group_edit.clear()

    def run_query():
        browser.run_query()
        qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)

    try:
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
        item = table.item(0, 6)
        source = item.data(Qt.ItemDataRole.UserRole + 3)
        table.itemDoubleClicked.emit(item)
        replay = browser.replayers[-1]
        context = replay.replay_context()
        assert context.db_hand_id == original.shared_hand_id == source["database_hand_id"]
        assert (context.phase, context.next_action.action_no) == (PHASE_PRE_ACTION, source["decision_id"][4])
        assert not replay.playing
    finally:
        for replay in getattr(browser, "replayers", []):
            replay.close()
            replay.deleteLater()
        browser.close()
