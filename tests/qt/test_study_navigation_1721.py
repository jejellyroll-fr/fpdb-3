"""Study Explorer navigation and readable rows across window sizes."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont

from fpdb_3_legacy.color_contrast import contrast_ratio, readable_on, theme_ink
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.GuiStudyExplorerList import _wrapped_lines
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = pytest.mark.qt


@pytest.fixture
def explorer(qtbot, tmp_path):
    widget = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    widget.resize(1440, 900)
    widget.show()
    return widget


@pytest.mark.parametrize("size", [(2048, 1152), (1440, 900), (1366, 768),
                                   (1024, 768), (960, 1040), (705, 920)])
def test_navigation_and_results_fit(explorer, qtbot, size):
    explorer.resize(*size)
    qtbot.waitUntil(lambda: explorer.width() == size[0])
    assert explorer.search_edit.isVisibleTo(explorer)
    assert explorer.game_combo.isVisibleTo(explorer)
    assert explorer.format_combo.isVisibleTo(explorer)
    assert explorer.navigation.isVisibleTo(explorer) != explorer.navigation_combo.isVisibleTo(explorer)
    assert explorer.study_list.isVisibleTo(explorer)
    for button in (explorer.advanced_button, explorer.differences_button, explorer.longitudinal_button):
        assert button.isVisibleTo(explorer)
        assert explorer.rect().contains(button.mapTo(explorer, button.rect().bottomRight()))


def test_thresholds_and_explicit_spot_reset(explorer, qtbot):
    unit = max(1.0, explorer.fontMetrics().height() / 16)
    for threshold in (int(900 * unit), int(1180 * unit)):
        for width in (threshold - 1, threshold, threshold + 1):
            explorer.resize(width, 800)
            qtbot.waitUntil(lambda: explorer.width() == width)
            assert explorer.pane_switcher.is_switching() == (width < int(900 * unit))
            assert explorer.navigation.isVisibleTo(explorer) == (width >= int(1180 * unit))
    explorer.resize(1024, 768)
    index = next(i for i in range(explorer.navigation_combo.count())
                 if explorer.navigation_combo.itemData(i) == ("category", "preflop"))
    explorer.navigation_combo.setCurrentIndex(index)
    assert explorer._category_id == "preflop"
    assert explorer.clear_spot_button.isEnabled()
    explorer.clear_spot_button.click()
    assert explorer._category_id is None
    assert explorer.navigation_combo.currentData() == ("collection", "all")
    assert not explorer.clear_spot_button.isEnabled()


def test_input_returns_to_results_without_stealing_focus(explorer, qtbot):
    explorer.resize(705, 920)
    explorer.study_list.itemClicked.emit(explorer.study_list.item(0))
    assert explorer.pane_switcher.active() == 1
    explorer._refresh_studies()
    assert explorer.pane_switcher.active() == 1
    explorer.search_edit.setFocus()
    explorer.search_edit.setText("c-bet")
    assert explorer.pane_switcher.active() == 0
    assert explorer.search_edit.hasFocus()
    explorer.study_list.setFocus()
    qtbot.keyClick(explorer.study_list, Qt.Key.Key_Return)
    assert explorer.pane_switcher.active() == 1
    qtbot.keyClick(explorer.detail.panels, Qt.Key.Key_Escape)
    assert explorer.pane_switcher.active() == 0


def test_wrapped_rows_keep_top_item_and_selection_on_resize(explorer, qtbot):
    explorer.search_edit.setText("c-bet")
    listing = explorer.study_list
    assert explorer.study_rows.select_id("plo_srp_pfr_ip_flop")
    listing.scrollToItem(listing.currentItem())
    qtbot.waitUntil(lambda: listing.itemAt(QPoint(1, 1)) is not None)
    top_id = listing.itemAt(QPoint(1, 1)).data(Qt.ItemDataRole.UserRole)
    selected = explorer.study_rows.selected_id()
    explorer.resize(1024, 768)
    qtbot.waitUntil(lambda: explorer.width() == 1024)
    assert explorer.study_rows.selected_id() == selected
    assert listing.itemAt(QPoint(1, 1)).data(Qt.ItemDataRole.UserRole) == top_id
    lines = _wrapped_lines("A long title with a card 🂡 and more words", QFont(), 50)
    assert len(lines) > 1
    assert "🂡" in "".join(lines)


def test_theme_switch_preserves_populated_navigation(explorer):
    with application_state():
        explorer.search_edit.setText("c-bet")
        selected = explorer.study_rows.selected_id()
        for theme in ("dark_teal.xml", "light_blue.xml"):
            switch_theme_like_the_app(theme)
            explorer.refresh_theme()
            assert explorer.study_rows.selected_id() == selected
            assert explorer.study_list.count() > 0
            assert not explorer.grab().isNull()


def test_panel_rows_keep_readable_theme_pairs_after_switch(explorer, qtbot):
    with application_state():
        explorer.search_edit.setText("c-bet")
        assert explorer.study_rows.select_id("srp_pfr_ip_flop")
        panels = explorer.detail.panels
        assert panels.count() >= 3
        panels.setCurrentRow(0)
        qtbot.mouseMove(explorer.search_edit)
        for theme in ("light_blue.xml", "dark_teal.xml", "light_blue.xml"):
            switch_theme_like_the_app(theme)
            qtbot.wait(20)
            palette = get_theme_palette()
            ink = readable_on(theme_ink(palette, "text"), (palette["base"], palette["panel"]), 5)
            selected = readable_on(palette["highlighted_text"], palette["selection"])
            assert contrast_ratio(ink, palette["base"]) >= 5
            assert contrast_ratio(ink, palette["panel"]) >= 5
            assert contrast_ratio(selected, palette["selection"]) >= 4.5
            assert ink in panels.styleSheet()
            assert selected in panels.styleSheet()
            image = panels.viewport().grab().toImage()
            for row, expected in ((0, palette["selection"]), (1, palette["panel"]), (2, palette["base"])):
                rect = panels.visualItemRect(panels.item(row))
                assert rect.isValid()
                point = rect.center()
                point.setX(rect.right() - 10)
                scale = image.devicePixelRatio()
                assert image.pixelColor(round(point.x() * scale), round(point.y() * scale)).name() == expected
