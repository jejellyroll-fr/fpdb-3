"""Source hands activate exactly once through the focused table."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QLineEdit, QTableWidgetItem

from fpdb_3_legacy.GuiDrillDown import SourceHandsPane

pytestmark = pytest.mark.qt


@pytest.fixture
def pane(qtbot):
    widget = SourceHandsPane(db=None)
    qtbot.addWidget(widget)
    table = widget.table
    table.setColumnCount(2)
    table.setRowCount(3)
    for row, hand in enumerate((302, 101, 205)):
        item = QTableWidgetItem(str(hand))
        item.setData(Qt.ItemDataRole.UserRole, hand)
        table.setItem(row, 0, item)
        table.setItem(row, 1, QTableWidgetItem(f"Hand {hand}"))
    widget.resize(600, 400)
    widget.show()
    qtbot.waitExposed(widget)
    return widget


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_keyboard_opens_selected_hand_once_after_sort_and_column_change(pane, key):
    table = pane.table
    table.sortItems(0, Qt.SortOrder.AscendingOrder)
    table.setCurrentCell(1, 1)
    table.setFocus()
    spy = QSignalSpy(pane.hand_activated)
    opened = []
    pane.hand_activated.connect(opened.append)
    QTest.keyClick(table, key)
    assert spy.count() == 1
    assert spy.at(0) == [205]
    assert opened == [205]
    QTest.keyClick(table, key)
    assert spy.count() == 2
    assert opened == [205, 205]


def test_double_click_opens_once_and_selection_does_not(pane):
    table = pane.table
    spy = QSignalSpy(pane.hand_activated)
    item = table.item(2, 1)
    table.scrollToItem(item)
    pos = table.visualItemRect(item).center()
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert spy.count() == 0
    QTest.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert spy.count() == 1
    assert spy.at(0) == [205]


@pytest.mark.parametrize("value", [None, "", "invalid", "0", -1, True])
def test_invalid_or_empty_rows_never_open(pane, value):
    table = pane.table
    table.setCurrentCell(0, 1)
    item = table.item(0, 0)
    item.setText("" if value is None else str(value))
    item.setData(Qt.ItemDataRole.UserRole, value)
    spy = QSignalSpy(pane.hand_activated)
    QTest.keyClick(table, Qt.Key.Key_Return)
    table.setRowCount(0)
    QTest.keyClick(table, Qt.Key.Key_Return)
    assert spy.count() == 0


def test_search_and_modified_keys_do_not_open(pane, qtbot):
    search = QLineEdit()
    qtbot.addWidget(search)
    search.show()
    pane.table.setCurrentCell(0, 0)
    spy = QSignalSpy(pane.hand_activated)
    QTest.keyClick(search, Qt.Key.Key_Return)
    QTest.keyClick(pane.table, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert spy.count() == 0


@pytest.mark.parametrize("side", ["hero", "field"])
@pytest.mark.parametrize("page", [0, 1, 0])
def test_repointed_rows_open_current_hand(pane, side, page):
    # A new page replaces the table contents, including after returning.
    hand = (100 if side == "hero" else 200) + page
    table = pane.table
    table.setRowCount(1)
    table.setItem(0, 0, QTableWidgetItem(str(hand)))
    table.item(0, 0).setData(Qt.ItemDataRole.UserRole, hand)
    table.setCurrentCell(0, 0)
    spy = QSignalSpy(pane.hand_activated)
    QTest.keyClick(table, Qt.Key.Key_Enter)
    assert spy.count() == 1
    assert spy.at(0) == [hand]


def test_real_page_render_and_dashboard_replayer_receive_sorted_hand(pane, monkeypatch):
    from fpdb_3_legacy import GuiReplayer
    from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard

    opened = []

    def make_replayer(_conf, _sql, _window, hand_ids, **_kwargs):
        player = Mock(spec=["play_hand", "raise_", "activateWindow"])
        player.play_hand.side_effect = lambda index: opened.append(hand_ids[index])
        return player

    monkeypatch.setattr(GuiReplayer, "GuiReplayer", make_replayer)
    host = SimpleNamespace(conf=None, sql=None, main_window=None, db=None,
                           _replayers=[], source_hands=pane)
    pane.hand_activated.connect(lambda hand: GuiStudyDashboard._open_in_replayer(host, hand))
    for ids in ((302, 101), (205, 404), (302, 101)):
        pane._page_done(SimpleNamespace(rows=[{"handId": hand} for hand in ids],
                                        page_note="page", card_coverage_note="",
                                        has_previous=False, has_more=False), pane._serial)
        pane.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        pane.table.setCurrentCell(0, 1)
        QTest.keyClick(pane.table, Qt.Key.Key_Return)
    assert opened == [101, 205, 101]
    assert len(host._replayers) == 3


@pytest.mark.parametrize("event", ["return", "enter", "double-click"])
@pytest.mark.parametrize("transition", ["page", "side", "context"])
def test_source_hand_inactive_while_loading(pane, monkeypatch, event, transition):
    """Hold page delivery to exercise the exact interval with stale selection."""
    table = pane.table
    table.setCurrentCell(0, 1)
    table.setFocus()
    assert table.currentItem().isSelected()
    pending = []
    monkeypatch.setattr(pane, "_start", pending.append)
    hero = SimpleNamespace(id="hero_population", label="Hero", side="hero", numerator_only=False)
    field = SimpleNamespace(id="field_population", label="Field", side="field", numerator_only=False)
    pane._context = SimpleNamespace(label="Original")
    pane._target = hero
    spy = QSignalSpy(pane.hand_activated)

    def activate():
        if event == "double-click":
            item = table.item(0, 1)
            pos = table.visualItemRect(item).center() if item is not None else table.viewport().rect().center()
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
            QTest.mouseDClick(table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        else:
            QTest.keyClick(table, Qt.Key.Key_Return if event == "return" else Qt.Key.Key_Enter)

    if transition == "page":
        pane._step(1)
    elif transition == "side":
        pane._choose(field)
    else:
        monkeypatch.setattr(pane, "_targets_for", lambda *_: (hero,))
        monkeypatch.setattr(pane, "_render_targets", lambda: None)
        pane.set_context(SimpleNamespace(label="Updated"), counts=object())

    assert len(pending) == 1
    activate()
    assert spy.count() == 0
    page = SimpleNamespace(
        rows=[{"handId": 901}], page_note="", card_coverage_note="", has_previous=False, has_more=False,
    )
    pending[0].finished_ok.emit(page, pending[0].serial)
    table.setCurrentCell(0, 1)
    table.setFocus()
    activate()
    assert spy.count() == 1
    assert spy.at(0) == [901]


def test_missing_target_rejects_late_page_and_failure(pane, monkeypatch):
    pending = []
    monkeypatch.setattr(pane, "_start", pending.append)
    pane._context = SimpleNamespace(label="Original")
    pane._target = SimpleNamespace(side="hero", numerator_only=False)
    pane._load()
    worker = pending[0]
    pane._target = None
    pane._load()
    worker.finished_ok.emit(SimpleNamespace(rows=[{"handId": 901}]), worker.serial)
    worker.failed.emit("obsolete failure", worker.serial)
    assert pane.page is None
    assert pane.table.rowCount() == 0
    assert pane.note_label.text() != "obsolete failure"
