"""Qt interactions for compact study rows."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFontMetrics

from fpdb_3_legacy.GuiStudyExplorerList import GuiStudyExplorerList, _StudyRowDelegate
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

pytestmark = pytest.mark.qt


@pytest.fixture
def catalog(qtbot, tmp_path):
    model = StudyExplorerModel(state_path=tmp_path / "history.json")
    widget = GuiStudyExplorerList()
    qtbot.addWidget(widget)
    widget.resize(380, 240)
    widget.set_rows(model.browse_rows())
    widget.show()
    return widget, model


def test_select_star_and_activate_are_distinct(catalog, qtbot):
    widget, model = catalog
    selected, opened, favorites = [], [], []
    widget.study_selected.connect(selected.append)
    widget.study_activated.connect(opened.append)
    widget.favorite_toggled.connect(favorites.append)
    listing = widget.list_widget
    item = listing.item(1)
    study_id = item.data(Qt.ItemDataRole.UserRole)
    rect = listing.visualItemRect(item)
    star = _StudyRowDelegate.star_rect(rect, QFontMetrics(listing.font()))
    qtbot.mouseClick(listing.viewport(), Qt.MouseButton.LeftButton, pos=star.center())
    assert favorites == [study_id]
    assert not selected and not opened
    qtbot.mouseClick(listing.viewport(), Qt.MouseButton.LeftButton, pos=rect.center() - QPoint(20, 0))
    assert selected == [study_id]
    assert not opened
    listing.setFocus()
    qtbot.keyClick(listing, Qt.Key.Key_Space)
    assert favorites == [study_id, study_id]
    qtbot.keyClick(listing, Qt.Key.Key_Return)
    assert opened == [study_id]
    assert model.history.recent == []


def test_refresh_preserves_identity_scroll_and_focus_without_opening(catalog, qtbot):
    widget, model = catalog
    listing = widget.list_widget
    target = model.browse_rows()[12].study_id
    assert widget.select_id(target)
    listing.setFocus()
    qtbot.waitUntil(listing.hasFocus)
    scroll = listing.verticalScrollBar().value()
    selected, opened = [], []
    widget.study_selected.connect(selected.append)
    widget.study_activated.connect(opened.append)
    widget.set_rows(model.browse_rows())
    assert widget.selected_id() == target
    assert listing.hasFocus()
    assert listing.verticalScrollBar().value() == scroll
    assert not selected and not opened
    assert not widget.select_id("deleted")


def test_accessible_full_title_and_favorite_state(catalog):
    widget, model = catalog
    target = "plo_river_srp_bb_facing_barrel"
    assert widget.select_id(target)
    item = widget.list_widget.currentItem()
    assert "BB faces the third barrel" in item.data(Qt.ItemDataRole.AccessibleTextRole)
    assert model.registry.get(target).description in item.toolTip()
    widget.set_favorite(target, True)
    assert item.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "Favorite"
    widget.set_favorite(target, False)
    assert item.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "Not a favorite"


def test_large_unchanged_catalog_keeps_items_and_refreshes_favorites(qtbot):
    from dataclasses import replace

    from fpdb_3_legacy.research_study_explorer import StudyListRow

    rows = tuple(StudyListRow(str(i), f"Study {i}", "NLHE", f"Study {i}", False) for i in range(2000))
    widget = GuiStudyExplorerList()
    qtbot.addWidget(widget)
    widget.resize(380, 240)
    widget.set_rows(rows)
    widget.show()
    assert widget.select_id("1200")
    listing = widget.list_widget
    listing.scrollToItem(listing.currentItem())
    scroll = listing.verticalScrollBar().value()
    item = listing.currentItem()
    widget.set_rows(rows, "1200")
    assert listing.currentItem() is item
    assert listing.verticalScrollBar().value() == scroll
    widget.set_favorite("1200", True)
    widget.set_rows(rows, "1200")
    assert listing.currentItem().data(Qt.ItemDataRole.AccessibleDescriptionRole) == "Not a favorite"
    updated = (*rows[:1200], replace(rows[1200], favorite=True), *rows[1201:])
    widget.set_rows(updated, "1200")
    assert listing.currentItem().data(Qt.ItemDataRole.AccessibleDescriptionRole) == "Favorite"


def test_large_catalog_resize_and_keyboard_use_stable_items(qtbot, monkeypatch):
    from fpdb_3_legacy.research_study_explorer import StudyListRow

    rows = tuple(
        StudyListRow(str(i), f"Study {i} with a descriptive title", f"Game {i % 4}", f"Study {i}", False)
        for i in range(2000)
    )
    widget = GuiStudyExplorerList()
    qtbot.addWidget(widget)
    widget.resize(600, 400)
    widget.set_rows(rows)
    widget.show()
    listing = widget.list_widget

    def no_python_row_scan(_index):
        raise AssertionError("catalog navigation should use the existing item")

    monkeypatch.setattr(listing, "item", no_python_row_scan)
    assert widget.select_id("1790")
    selected = listing.currentItem()
    listing.scrollToItem(selected)
    qtbot.waitUntil(lambda: listing.itemAt(QPoint(1, 1)) is not None)
    anchor = listing.itemAt(QPoint(1, 1))
    listing.setFocus()
    qtbot.waitUntil(listing.hasFocus)
    for width in (380, 600):
        widget.resize(width, 400)
        qtbot.waitUntil(lambda width=width: widget.width() == width)
        assert listing.currentItem() is selected
        assert listing.itemAt(QPoint(1, 1)) is anchor
        assert listing.hasFocus()
    widget.set_favorite("1790", True)
    assert selected.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "Favorite"
    opened = []
    widget.study_activated.connect(opened.append)
    qtbot.keyClick(listing, Qt.Key.Key_Return)
    assert opened == ["1790"]
    qtbot.keyClick(listing, Qt.Key.Key_Down)
    assert widget.selected_id() == "1791"
    widget.set_rows(rows[:10])
    assert not widget.select_id("1790")
