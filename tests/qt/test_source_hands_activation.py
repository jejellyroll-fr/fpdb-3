"""Source hands activate exactly once through the focused table."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QLineEdit, QTableWidgetItem

from fpdb_3_legacy.GuiDrillDown import SourceHandsPane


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
    from types import SimpleNamespace

    from fpdb_3_legacy import GuiReplayer
    from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard

    opened = []

    class Replayer:
        def __init__(self, _conf, _sql, _window, hand_ids, **_kwargs):
            self.hand_ids = hand_ids

        def play_hand(self, index):
            opened.append(self.hand_ids[index])

        def raise_(self):
            pass

        def activateWindow(self):
            pass

    monkeypatch.setattr(GuiReplayer, "GuiReplayer", Replayer)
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
