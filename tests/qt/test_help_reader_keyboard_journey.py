"""Keyboard-only help-reader journeys (#1134).

Once the synthetic guide has opened, all interaction goes through the
currently focused widget. No mouse clicks or direct navigation callbacks.
"""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QListWidget, QPushButton, QWidget

from fpdb_3_legacy.help_reader import HelpReader
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(params=("light_blue.xml", "dark_teal.xml"))
def theme(request):
    with application_state():
        switch_theme_like_the_app(request.param)
        yield request.param


@pytest.fixture
def journey(qtbot, tmp_path: Path, theme):
    (tmp_path / "filters.md").write_text(
        "# Filters\n\n"
        "Needle appears here. Another needle appears here.\n\n"
        "[Next guide](research-quick-start.md#details)\n\n"
        "![First diagram](first.svg)\n\n"
        "![Second diagram](second.svg)\n",
        encoding="utf-8",
    )
    (tmp_path / "research-quick-start.md").write_text(
        "# Research\n\n## Details\n\nUniquequasar evidence.\n",
        encoding="utf-8",
    )
    for name in ("first", "second"):
        (tmp_path / f"{name}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="120">'
            '<rect width="300" height="120" fill="#ffffff"/>'
            '<circle cx="60" cy="60" r="30" fill="#202020"/></svg>',
            encoding="utf-8",
        )
    caller = QWidget()
    field = QLineEdit(caller)
    field.move(10, 10)
    qtbot.addWidget(caller)
    caller.show()
    caller.activateWindow()
    field.setFocus()
    qtbot.wait(20)
    reader = HelpReader(tmp_path)
    qtbot.addWidget(reader)
    assert reader.show_topic("filters")
    qtbot.wait(30)
    qtbot.waitUntil(lambda: QApplication.focusWidget() is reader.browser)
    return reader, caller, field, theme


def _focused():
    widget = QApplication.focusWidget()
    assert widget is not None, "keyboard focus was lost"
    return widget


def _key(key, modifiers=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(_focused(), key, modifiers)
    QApplication.processEvents()


def _sequence(sequence):
    QTest.keySequence(_focused(), QKeySequence(sequence))
    QApplication.processEvents()


def _capture(theme, name):
    output = os.environ.get("FPDB_HELP_KEYBOARD_QA_DIR")
    if output:
        target = Path(output)
        target.mkdir(parents=True, exist_ok=True)
        assert _focused().window().grab().save(str(target / f"{theme.removesuffix('.xml')}-{name}.png"))


def _tab_to(target, *, backwards=False, limit=40):
    seen = []
    for _ in range(limit):
        current = _focused()
        if current is target:
            return
        seen.append(current.objectName() or type(current).__name__)
        _key(Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier if backwards else Qt.KeyboardModifier.NoModifier)
    pytest.fail(f"{target.objectName()} was unreachable by keyboard; visited {seen}")


def test_find_follow_history_zoom_and_return_to_caller(journey, qtbot) -> None:
    reader, caller, caller_field, theme = journey
    _sequence(QKeySequence.StandardKey.Find)
    qtbot.wait(20)
    field = _focused()
    assert field.objectName() == "helpFindField"
    _capture(theme, "find-focused")
    QTest.keyClicks(field, "needle")
    _key(Qt.Key.Key_Return)
    assert reader.find_bar.counter.text() == "2 / 2"
    _key(Qt.Key.Key_Escape)
    qtbot.wait(20)
    assert _focused() is reader.browser
    assert not reader.find_bar.isVisible()

    # QTextBrowser traverses its link with Tab; Enter follows the local guide.
    _key(Qt.Key.Key_Tab)
    _key(Qt.Key.Key_Return)
    qtbot.wait(30)
    assert "Uniquequasar" in reader.browser.toPlainText()
    _sequence(QKeySequence.StandardKey.Back)
    qtbot.wait(20)
    assert "Needle appears" in reader.browser.toPlainText()
    _sequence(QKeySequence.StandardKey.Forward)
    qtbot.wait(20)
    assert "Uniquequasar" in reader.browser.toPlainText()
    _sequence("Alt+Home")
    qtbot.wait(20)
    assert "Needle appears" in reader.browser.toPlainText()

    _sequence(QKeySequence.StandardKey.ZoomIn)
    qtbot.wait(20)
    assert reader.browser.reading_zoom == 125
    _sequence(QKeySequence.StandardKey.ZoomOut)
    qtbot.wait(20)
    assert reader.browser.reading_zoom == 100
    _sequence(QKeySequence.StandardKey.ZoomIn)
    _sequence("Ctrl+0")
    assert reader.browser.reading_zoom == 100
    _key(Qt.Key.Key_Escape)
    qtbot.wait(30)
    assert not reader.isVisible()
    assert caller.isActiveWindow()
    assert _focused() is caller_field


def test_keyboard_selects_and_inspects_diagram_then_returns_focus(journey, qtbot) -> None:
    reader, _, _, theme = journey
    picker = reader.findChild(QComboBox, "helpReaderDiagramPicker")
    button = reader.findChild(QPushButton, "helpReaderOpenDiagram")
    assert picker is not None and button is not None
    _tab_to(picker)
    _capture(theme, "diagram-picker-focused")
    assert picker.currentText().endswith("First diagram")
    _key(Qt.Key.Key_Down)
    assert picker.currentText().endswith("Second diagram")
    _tab_to(button)
    _key(Qt.Key.Key_Space)
    qtbot.wait(30)
    viewer = reader.browser.diagram_viewer
    assert isinstance(viewer, QDialog) and viewer.isVisible()
    assert viewer.description == "Second diagram"
    _capture(theme, "diagram-viewer-focused")
    _sequence(QKeySequence.StandardKey.ZoomIn)
    qtbot.wait(20)
    assert viewer.zoom_percent == 125
    _sequence("Ctrl+0")
    assert viewer.zoom_percent == 100
    _key(Qt.Key.Key_Escape)
    qtbot.wait(30)
    assert not viewer.isVisible()
    assert _focused() is button
    _capture(theme, "diagram-return-focused")
    _tab_to(picker, backwards=True)
    assert _focused() is picker


@pytest.mark.parametrize("activate_key", (Qt.Key.Key_Return, Qt.Key.Key_Enter))
def test_global_search_dialog_can_be_used_without_mouse(journey, qtbot, activate_key) -> None:
    reader, _, _, theme = journey
    _tab_to(reader.search_button)
    _key(Qt.Key.Key_Space)
    qtbot.wait(30)
    field = _focused()
    assert field.objectName() == "helpSearchField"
    QTest.keyClicks(field, "Uniquequasar")
    qtbot.wait(20)
    _key(Qt.Key.Key_Tab)
    results = _focused()
    assert isinstance(results, QListWidget) and results.objectName() == "helpSearchResults"
    assert results.count() == 1
    _capture(theme, "search-results-focused")
    _key(Qt.Key.Key_Down)
    _key(activate_key)
    qtbot.wait(30)
    assert "Uniquequasar" in reader.browser.toPlainText()
    assert _focused() is reader.browser


@pytest.mark.parametrize("activate_key", (Qt.Key.Key_Return, Qt.Key.Key_Enter))
def test_sidebar_navigation_by_keyboard(journey, qtbot, activate_key) -> None:
    reader, _, _, theme = journey
    _tab_to(reader.sidebar)
    _capture(theme, "sidebar-focused")
    _key(Qt.Key.Key_Home)
    for _ in range(20):
        item = reader.sidebar.currentItem()
        if item is not None and item.text(0) == "Research Browser":
            break
        _key(Qt.Key.Key_Down)
    else:
        pytest.fail("Research Browser was unreachable in the sidebar")
    _key(activate_key)
    qtbot.wait(30)
    assert "Uniquequasar" in reader.browser.toPlainText()
    _sequence(QKeySequence.StandardKey.Back)
    qtbot.wait(20)
    assert "Needle appears" in reader.browser.toPlainText()
