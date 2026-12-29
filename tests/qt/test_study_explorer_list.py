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
