"""Regression checks for optional navigation and preview identity."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QItemSelectionModel, QObject, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QCheckBox, QComboBox, QMenu, QPushButton, QTableView, QWidget

from fpdb_3_legacy.hand_preview import HandListPane, preview_net
from fpdb_3_legacy.nav_sidebar import NAVIGATION, LayoutChooser, NavigationHost
from fpdb_3_legacy.quick_filter_bar import QuickFilterBar
from fpdb_3_legacy.results_calendar import make_calendar

pytestmark = pytest.mark.qt


def test_quick_filters_rebind_after_import_and_apply_once(qtbot):
    class Filters(QObject):
        controlsRebuilt = Signal()

    class Collapse(QObject):
        collapsedChanged = Signal(bool)
        collapsed = False

        def set_collapsed(self, value, *, remember=True):
            self.collapsed = value
            self.collapsedChanged.emit(value)

        def toggle(self):
            self.set_collapsed(not self.collapsed)

    filters = Filters()
    filters.display = {"UseType": "ring"}
    filters.conf = SimpleNamespace(get_navigation_layout=lambda: "classic")
    filters.heroList = QComboBox()
    filters.heroList.addItems(["A", "B"])
    filters.date_preset = QComboBox()
    filters.date_preset.addItems(["All", "Today"])
    old = QCheckBox("Hold'em")
    filters.cbGames = {"holdem": old}
    filters.apply_button = 1
    filters.Button1 = QPushButton()
    loads = []
    filters.Button1.clicked.connect(lambda: loads.append(True))
    bar = QuickFilterBar(filters, Collapse())
    qtbot.addWidget(bar)
    bar.set_modern(True)
    menu = QMenu(bar)
    bar._populate(menu, "cbGames")
    menu.actions()[0].trigger()
    assert old.isChecked()
    replacement = QCheckBox("Hold'em")
    filters.cbGames = {"holdem": replacement}
    filters.controlsRebuilt.emit()
    bar._populate(menu, "cbGames")
    menu.actions()[0].trigger()
    assert replacement.isChecked()
    assert not loads
    bar.refresh.click()
    assert loads == [True]


def test_layout_switch_preserves_tabs_and_selection(qtbot):
    tabs = QWidget()
    host = NavigationHost(tabs)
    qtbot.addWidget(host)
    host.resize(1366, 768)
    host.show()
    host.set_modern(True)
    entry = NAVIGATION[0].entries[0]
    host.sidebar.set_current(entry)
    assert host.sidebar.button(entry).property("current")
    host.set_modern(False)
    assert tabs.parentWidget() is host
    host.set_modern(True)
    assert host.sidebar.button(entry).property("current")


def test_cancel_layout_choice_does_not_change_config(qtbot):
    chooser = LayoutChooser("classic")
    qtbot.addWidget(chooser)
    chooser.sidebar.setChecked(True)
    chooser.reject()
    assert chooser.result() == 0


def test_preview_actions_follow_selection_not_current_index(qtbot, monkeypatch):
    model = QStandardItemModel()
    for hand_id in (101, 102):
        model.appendRow([QStandardItem(str(hand_id))])
    view = QTableView()
    view.setModel(model)
    view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    viewer = SimpleNamespace(
        view=view,
        filterModel=model,
        colnum={"HandId": 0},
        hands={101: object(), 102: object()},
        config=SimpleNamespace(get_navigation_layout=lambda: "classic"),
        cardImages=[],
        row_activated=Mock(),
        annotations=Mock(),
    )
    pane = HandListPane(viewer)
    qtbot.addWidget(pane)
    pane.show()

    def show_hand(hand_id, _hand):
        pane.preview.hand_id = hand_id

    monkeypatch.setattr(pane.preview, "show_hand", show_hand)
    pane.toggle.setChecked(True)
    selection = view.selectionModel()
    selection.setCurrentIndex(model.index(0, 0), QItemSelectionModel.SelectionFlag.ClearAndSelect)
    assert pane.preview.hand_id == 101
    selection.setCurrentIndex(model.index(1, 0), QItemSelectionModel.SelectionFlag.NoUpdate)
    assert pane.preview.hand_id == 101
    pane._open()
    assert viewer.row_activated.call_args.args[0].data() == "101"
    model.removeRow(0)
    pane._open()
    assert viewer.row_activated.call_count == 1


def test_control_down_moves_current_row_without_changing_preview(qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    model = QStandardItemModel()
    for hand_id in (101, 102):
        model.appendRow([QStandardItem(str(hand_id))])
    view = QTableView()
    view.setModel(model)
    view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    viewer = SimpleNamespace(view=view, filterModel=model, colnum={"HandId": 0}, hands={101: object(), 102: object()},
                             config=SimpleNamespace(get_navigation_layout=lambda: "classic"), cardImages=[])
    pane = HandListPane(viewer)
    qtbot.addWidget(pane)
    monkeypatch.setattr(pane.preview, "show_hand", lambda hand_id, _: setattr(pane.preview, "hand_id", hand_id))
    pane.show()
    pane.toggle.setChecked(True)
    view.selectRow(0)
    modifier = (Qt.KeyboardModifier.MetaModifier if QApplication.platformName() == "cocoa"
                else Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(view, Qt.Key.Key_Down, modifier=modifier)
    assert view.selectionModel().currentIndex().row() == 1
    assert [index.row() for index in view.selectionModel().selectedRows()] == [0]
    assert pane.preview.hand_id == 101


def test_preview_net_includes_common_ante_without_adding_returned_bets():
    hand = SimpleNamespace(
        net_collected={"Hero": -100}, pot=SimpleNamespace(common={"Hero": 10}, stp=0), splashWinnings={}
    )
    assert preview_net(hand, "Hero") == -110
    hand.splashWinnings = {"Hero": 25}
    assert preview_net(hand, "Hero") == -85


def test_calendar_keeps_two_lines_and_long_amounts_scrollable(qtbot):
    grid = make_calendar()
    qtbot.addWidget(grid)
    from PySide6.QtWidgets import QTableWidgetItem

    grid.setItem(0, 0, QTableWidgetItem("28\n-123456789.12345"))
    grid.update_cell_geometry()
    grid.resize(300, 180)
    grid.show()
    assert grid.verticalHeader().minimumSectionSize() >= 2 * grid.fontMetrics().lineSpacing()
    assert grid.horizontalScrollBar().maximum() > 0
    assert grid.verticalScrollBar().maximum() > 0


def test_preview_renders_a_real_imported_hand(qtbot, legacy_config, importer, fresh_db, tmp_path):
    from fpdb_3_legacy import Hand
    from fpdb_3_legacy.hand_preview import HandPreview
    from fpdb_3_legacy.replay_render import _load_card_images

    fixture = Path(__file__).resolve().parents[1] / "fixtures/hands/pokerstars/holdem/cash_nl_6max.txt"
    copy = tmp_path / fixture.name
    copy.write_bytes(fixture.read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    hand = Hand.hand_factory(hand_id, legacy_config, fresh_db)
    cursor.execute(
        "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
        "WHERE hp.handId=? AND hp.totalProfit IS NOT NULL",
        (hand_id,),
    )
    for name, stored in cursor.fetchall():
        assert preview_net(hand, name) == Decimal(str(stored)) / 100
    hand.hero = hand.players[0][1]
    cards = _load_card_images(legacy_config.graphics_path, "simple", 1.0)
    preview = HandPreview(legacy_config, cards)
    qtbot.addWidget(preview)
    preview.resize(480, 750)
    preview.show()
    preview.show_hand(hand_id, hand)
    assert preview.model is not None
    assert preview.actions.count() == len(preview.model.states)
    preview._go(preview.actions.count() - 1)
    assert preview.step == len(preview.model.states) - 1
    assert not preview.canvas.grab().isNull()
    preview._toggle_play()
    assert preview.timer.isActive()
    preview.hide()
    assert not preview.timer.isActive()


@pytest.mark.parametrize("name", ["graphite.xml", "graphite_felt.xml", "graphite_ledger.xml"])
def test_bundled_palette_loads_with_qt_material(qapp, name):
    from xml.etree import ElementTree

    from qt_material import apply_stylesheet

    from fpdb_3_legacy.ThemeManager import BUNDLED_THEMES_DIR

    path = BUNDLED_THEMES_DIR / name
    assert ElementTree.parse(path).getroot().tag == "resources"
    before = qapp.styleSheet()
    try:
        apply_stylesheet(qapp, theme=str(path))
        assert qapp.styleSheet()
    finally:
        qapp.setStyleSheet(before)
