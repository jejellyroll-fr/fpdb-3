"""Keyboard navigation keeps the current desktop state and never starts import."""

from types import MethodType, SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QLineEdit, QMainWindow, QTabWidget, QWidget

from fpdb_3_legacy import navigation_palette as palette
from fpdb_3_legacy.nav_sidebar import NAVIGATION
from tests.test_maintenance_lock import _method

pytestmark = pytest.mark.qt


def _entry(handler):
    return next(entry for group in NAVIGATION for entry in group.entries if entry.handler == handler)


def _window(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.nb = QTabWidget()
    window.setCentralWidget(window.nb)
    window.nb.addTab(QWidget(), "Hand Viewer")
    window.nb.addTab(QWidget(), "Study Explorer")
    window.tab_hand_viewer = Mock()
    window.tab_study_explorer = Mock()
    window.tab_auto_import = Mock()
    open_entry = _method("_open_navigation_entry", {})
    open_entry.__kwdefaults__ = {"allow_autostart": True}
    window._open_navigation_entry = MethodType(open_entry, window)
    window.show()
    return window


def test_search_returns_to_existing_tab_and_escape_preserves_focus(qtbot):
    window = _window(qtbot)
    editor = QLineEdit("private draft", window.nb.widget(0))
    editor.setReadOnly(True)
    editor.show()
    editor.setFocus()
    seen = []

    def cancel():
        dialog = window._navigation_palette
        seen.append(dialog)
        dialog.search.setText("study explorer")
        assert dialog.results.count() == 1
        dialog.reject()

    QTimer.singleShot(0, cancel)
    palette.show_navigation_palette(window)
    assert len(seen) == 1 and editor.text() == "private draft"
    assert window.nb.currentIndex() == 0
    window.tab_study_explorer.assert_not_called()

    def choose():
        dialog = window._navigation_palette
        dialog.search.setText("study explorer")
        dialog._choose()

    QTimer.singleShot(0, choose)
    palette.show_navigation_palette(window)
    assert window.nb.currentIndex() == 1
    window.tab_study_explorer.assert_not_called()
    assert editor.text() == "private draft"


def test_shortcut_conflict_and_unavailable_destination(qtbot):
    window = _window(qtbot)
    first, second = QAction("first", window), QAction("palette", window)
    first.setShortcut("Ctrl+K")
    assert not palette.assign_palette_shortcut(second, [first, second])
    assert second.shortcut().isEmpty()
    first.setShortcut("")
    assert palette.assign_palette_shortcut(second, [first, second])
    dialog = palette.NavigationPalette(window)
    qtbot.addWidget(dialog)
    dialog.search.setText("opponents")
    assert dialog.results.count() == 1
    assert "unavailable" in dialog.results.item(0).text().lower()
    dialog._choose()
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_shortcut_opens_once_and_search_ignores_accents(qtbot, monkeypatch):
    window = _window(qtbot)
    action = QAction("Find a screen", window)
    window.addAction(action)
    assert palette.assign_palette_shortcut(action, [action])
    action.triggered.connect(lambda: palette.show_navigation_palette(window))
    monkeypatch.setattr(palette, "_", lambda text: "Étude" if text == "Study explorer" else text)
    opened = []

    def inspect():
        dialog = window._navigation_palette
        opened.append(dialog)
        dialog.search.setText("etude")
        assert dialog.results.count() == 1
        palette.show_navigation_palette(window)
        dialog.reject()

    window.activateWindow()
    window.setFocus()
    qtbot.waitActive(window, timeout=3000)
    qtbot.wait(50)
    QTimer.singleShot(0, inspect)
    qtbot.keyClick(window.nb, Qt.Key.Key_K, modifier=Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: len(opened) == 1, timeout=3000)
    assert window._navigation_palette is None


def test_auto_import_navigation_never_autostarts(qtbot):
    window = _window(qtbot)
    options = SimpleNamespace(autoimport=True)
    opened = SimpleNamespace(startButton=Mock())
    window.open_tab = Mock(return_value=opened)
    window.tab_auto_import = MethodType(_method("tab_auto_import", {"options": options}), window)
    window._open_navigation_entry(_entry("tab_auto_import"), allow_autostart=False)
    assert options.autoimport
    opened.startButton.setChecked.assert_not_called()
    window.open_tab.assert_called_once()
    window._open_navigation_entry(_entry("tab_auto_import"))
    assert not options.autoimport
    opened.startButton.setChecked.assert_called_once_with(True)
