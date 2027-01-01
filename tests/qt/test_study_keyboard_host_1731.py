"""Keyboard-only focus traversal in the assembled Study Explorer host."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from tests.qt import test_study_assembled_acceptance as assembled
from tests.qt.test_study_assembled_acceptance import _open_host

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(scope="module")
def study_config(tmp_path_factory):
    yield from assembled.study_config.__wrapped__(tmp_path_factory)


def _tab_to(qtbot, target):
    visited = set()
    for _ in range(100):
        focused = QApplication.focusWidget()
        if focused is target:
            return
        assert focused is not None, "keyboard focus was lost"
        visited.add(focused)
        qtbot.keyClick(focused, Qt.Key.Key_Tab)
        QApplication.processEvents()
    pytest.fail(f"{type(target).__name__} unreachable by Tab; visited {[type(w).__name__ for w in visited]}")


@pytest.fixture
def all_controls_tab_navigation(qapp):
    # macOS may default to text-only tab navigation. Exercise the supported
    # full keyboard navigation setting and restore the application setting.
    hints = qapp.styleHints()
    previous = hints.tabFocusBehavior()
    hints.setTabFocusBehavior(Qt.TabFocusBehavior.TabFocusAllControls)
    yield
    hints.setTabFocusBehavior(previous)


@pytest.mark.usefixtures("all_controls_tab_navigation")
@pytest.mark.parametrize(("width", "height"), [(705, 920), (1024, 768), (1440, 900)])
def test_study_controls_are_reachable_by_keyboard(
    qtbot, tmp_path, monkeypatch, study_config, width, height
):
    host = _open_host(qtbot, tmp_path, monkeypatch, study_config, width, height)
    explorer = host.nb.currentWidget()
    host.activateWindow()
    if QApplication.platformName() == "cocoa" and not host.isActiveWindow():
        # A Python process launched from a terminal may not become the
        # foreground application on macOS. Establish Qt activation for this
        # synthetic keyboard traversal without requiring an OS focus change.
        QApplication.setActiveWindow(host)
    explorer.search_edit.setFocus()
    qtbot.waitUntil(explorer.search_edit.hasFocus)
    assert explorer.search_edit.accessibleName()
    qtbot.keyClicks(explorer.search_edit, "First in")
    qtbot.waitUntil(lambda: explorer.study_list.count() > 0)

    navigation = explorer.navigation if explorer.navigation.isVisibleTo(host) else explorer.navigation_combo
    for control in (explorer.game_combo, explorer.format_combo, navigation, explorer.study_list):
        _tab_to(qtbot, control)
        assert control.accessibleName()

    selected = explorer.study_list.currentItem().data(Qt.ItemDataRole.UserRole)
    if explorer.pane_switcher.is_switching():
        qtbot.keyClick(explorer.study_list, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: explorer.pane_switcher.active() == 1)
    _tab_to(qtbot, explorer.open_button)
    assert explorer.open_button.isEnabled()
    assert explorer.open_button.accessibleName() or explorer.open_button.text()
    if explorer.pane_switcher.is_switching():
        qtbot.keyClick(explorer.open_button, Qt.Key.Key_Escape)
        qtbot.waitUntil(lambda: explorer.pane_switcher.active() == 0)
        assert explorer.study_list.currentItem().data(Qt.ItemDataRole.UserRole) == selected
        assert explorer.study_list.hasFocus()
