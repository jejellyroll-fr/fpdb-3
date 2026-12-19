"""The reader's search UI (#1133, tranche 2): find-in-page bar and global dialog.

These cases drive the reader through its public surface and locate widgets by
objectName, so on the base commit -- which has no search UI -- every case fails
behaviourally (no bar, no dialog, no counter) rather than on an import error.
Strings are the catalogued ones, so no locale file is involved.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QListWidget, QPushButton, QWidget

from fpdb_3_legacy import help_reader, help_topics

pytestmark = pytest.mark.qt


class _Recorder:
    """Stands in for the desktop, so a test never opens a real browser."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    def __call__(self, url) -> bool:
        self.opened.append(url.toString())
        return True


@pytest.fixture
def recorder() -> _Recorder:
    return _Recorder()


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    """A docs directory named with the real registry filenames."""
    root = tmp_path / "docs"
    root.mkdir()
    (root / "filters.md").write_text(
        "# Filters\n\nintro line\n\n## Period\n\nperiod body needle\n\n## Density\n\ndensity body needle\n",
        encoding="utf-8",
    )
    (root / "research-quick-start.md").write_text(
        "# Research\n\n## Start\n\nstart body otherneedle\n", encoding="utf-8"
    )
    return root


@pytest.fixture
def window(qtbot, docs: Path, recorder: _Recorder):
    reader = help_reader.HelpReader(docs, opener=recorder)
    qtbot.addWidget(reader)
    reader.resize(900, 600)
    reader.show()
    qtbot.waitForWindowShown(reader)
    return reader


def _find(window: QWidget, name: str, cls=QWidget):
    widget = window.findChild(cls, name)
    assert widget is not None, f"no widget named {name} -- the search UI is missing"
    return widget


def _open_find(window, qtbot) -> None:
    QTest.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    qtbot.wait(10)


def test_find_spans_align_with_document_positions(window, qtbot, docs: Path) -> None:
    """Plain-text offsets must equal document positions for the highlight to land."""
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    text = window.browser.toPlainText()
    offset = text.find("period body")
    assert offset > 0
    cursor = window.browser.document().find("period body")
    assert not cursor.isNull()
    assert cursor.selectionStart() == offset


def test_ctrl_f_opens_the_find_bar_and_typing_counts_matches(window, qtbot, docs: Path) -> None:
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    find_bar = _find(window, "helpFindBar")
    assert find_bar.isVisible(), "Ctrl+F must show the find bar"
    field = _find(window, "helpFindField", QLineEdit)
    field.setText("needle")
    qtbot.wait(10)
    counter = _find(window, "helpFindCounter", QLabel)
    assert counter.text() == "1 / 2", counter.text()
    assert len(window.browser.extraSelections()) == 2, "every match highlights at once"


def test_find_next_and_previous_cycle_with_wraparound(window, qtbot, docs: Path) -> None:
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    _find(window, "helpFindField", QLineEdit).setText("needle")
    qtbot.wait(10)
    counter = _find(window, "helpFindCounter", QLabel)
    _find(window, "helpFindNext", QPushButton).click()
    qtbot.wait(10)
    assert counter.text() == "2 / 2"
    _find(window, "helpFindNext", QPushButton).click()  # wraps to the first match
    qtbot.wait(10)
    assert counter.text() == "1 / 2"
    _find(window, "helpFindPrevious", QPushButton).click()  # wraps back to the last
    qtbot.wait(10)
    assert counter.text() == "2 / 2"


def test_find_with_no_match_shows_a_zero_counter(window, qtbot, docs: Path) -> None:
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    _find(window, "helpFindField", QLineEdit).setText("zzzqqq")
    qtbot.wait(10)
    assert _find(window, "helpFindCounter", QLabel).text() == "0 / 0"
    assert window.browser.extraSelections() == []


def test_escape_closes_the_find_bar_not_the_window(window, qtbot, docs: Path) -> None:
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    assert _find(window, "helpFindBar").isVisible()
    QTest.keyClick(window, Qt.Key.Key_Escape)
    qtbot.wait(10)
    assert not window.findChild(QWidget, "helpFindBar").isVisible(), "Escape closes the bar first"
    assert window.isVisible(), "Escape must not close the reader while the bar is open"
    assert window.browser.extraSelections() == [], "closing the bar clears the highlights"


def test_the_find_bar_refreshes_when_the_page_turns(window, qtbot, docs: Path) -> None:
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    _find(window, "helpFindField", QLineEdit).setText("needle")
    qtbot.wait(10)
    assert _find(window, "helpFindCounter", QLabel).text() == "1 / 2"
    assert window.show_document(docs / "research-quick-start.md", title="Research")
    qtbot.wait(20)
    assert _find(window, "helpFindCounter", QLabel).text() == "1 / 1", "the new page has one match"


def test_the_search_button_opens_the_global_dialog(window, qtbot) -> None:
    _find(window, "helpReaderSearchButton", QPushButton).click()
    qtbot.wait(10)
    dialog = _find(window, "helpSearchDialog", QDialog)
    assert dialog.isVisible()


def test_global_search_lists_results_and_jumps_to_the_section(window, qtbot) -> None:
    _find(window, "helpReaderSearchButton", QPushButton).click()
    qtbot.wait(10)
    dialog = _find(window, "helpSearchDialog", QDialog)
    field = dialog.findChild(QLineEdit, "helpSearchField")
    results = dialog.findChild(QListWidget, "helpSearchResults")
    field.setText("needle")
    qtbot.wait(10)
    assert results.count() == 3, "two filter sections and one research section match"
    first = results.item(0)
    assert "Filters" in first.text() and "Period" in first.text(), first.text()
    results.itemActivated.emit(first)
    qtbot.wait(20)
    assert not dialog.isVisible(), "activating a result closes the dialog"
    assert window._current_path is not None and window._current_path.name == "filters.md"  # noqa: SLF001
    assert window._current_anchor == "period", window._current_anchor  # noqa: SLF001
    assert "period body needle" in window.browser.toPlainText()


def test_global_search_shows_search_failed_when_nothing_matches(window, qtbot) -> None:
    _find(window, "helpReaderSearchButton", QPushButton).click()
    qtbot.wait(10)
    dialog = _find(window, "helpSearchDialog", QDialog)
    dialog.findChild(QLineEdit, "helpSearchField").setText("zzzqqq")
    qtbot.wait(10)
    status = dialog.findChild(QLabel, "helpSearchStatus")
    assert status.text() == "Search failed"
    assert dialog.findChild(QListWidget, "helpSearchResults").count() == 0


def test_global_search_skips_guides_the_bundle_rejects(tmp_path, qtbot, recorder, monkeypatch) -> None:
    """A packaged build searches only what its manifest carries intact (#1224)."""
    from fpdb_3_legacy import help_manifest

    src = tmp_path / "src" / "docs"
    src.mkdir(parents=True)
    (src / "filters.md").write_text("# Filters\n\n## Period\n\nperiod body needle\n", encoding="utf-8")
    (src / "research-quick-start.md").write_text("# Research\n\n## Start\n\nstart body needle\n", encoding="utf-8")
    manifest = help_manifest.build_manifest(src, help_topics.TOPICS, version="test", revision="v1.0.0")
    staged = help_manifest.stage_bundle(manifest, src, tmp_path / "pkg" / "help")
    tampered = staged / "docs" / "filters.md"
    tampered.write_text(tampered.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
    monkeypatch.setattr(help_manifest, "candidate_bundle_roots", lambda: [tmp_path / "pkg"])

    reader = help_reader.HelpReader(opener=recorder)
    qtbot.addWidget(reader)
    reader.show()
    qtbot.waitForWindowShown(reader)
    _find(reader, "helpReaderSearchButton", QPushButton).click()
    qtbot.wait(10)
    dialog = _find(reader, "helpSearchDialog", QDialog)
    dialog.findChild(QLineEdit, "helpSearchField").setText("needle")
    qtbot.wait(10)
    results = dialog.findChild(QListWidget, "helpSearchResults")
    texts = [results.item(i).text() for i in range(results.count())]
    assert texts and all("Filters" not in text for text in texts), texts
    assert any("Research" in text for text in texts)

    reader.open_search_result("filters.md", "filters")  # the rejected guide, asked directly
    qtbot.wait(20)
    assert "not installed in this build" in reader.browser.toPlainText()


def test_escape_with_the_page_focused_dismisses_the_bar_first(window, qtbot, docs: Path) -> None:
    """A click on the guide moves the focus into the page, and the page's own
    Escape handler used to close the whole reader instead of the bar (review on
    PR #1285). The key is driven at the browser, not at the reader, so the
    page-level path is the one under test."""
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    _find(window, "helpFindField", QLineEdit).setText("needle")
    qtbot.wait(10)
    window.browser.setFocus()
    qtbot.wait(10)
    assert QApplication.focusWidget() is window.browser

    QTest.keyClick(window.browser, Qt.Key.Key_Escape)
    qtbot.wait(10)

    assert not window.findChild(QWidget, "helpFindBar").isVisible(), "Escape dismisses the bar first"
    assert window.isVisible(), "Escape with the page focused must not close the reader while the bar is open"


def test_a_match_after_an_emoji_highlights_at_the_right_position(window, qtbot, docs: Path) -> None:
    """find_matches counts Unicode code points but QTextCursor counts UTF-16
    code units, so a non-BMP character before a match used to shift every
    highlight and the current-match cursor early (review on PR #1285)."""
    guide = docs / "filters.md"
    guide.write_text("# Filters\n\nAn emoji 🎉 sits before the needle here.\n", encoding="utf-8")
    assert window.show_document(guide, title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    _find(window, "helpFindField", QLineEdit).setText("needle")
    qtbot.wait(10)

    selections = window.browser.extraSelections()
    assert len(selections) == 1
    assert selections[0].cursor.selectedText() == "needle", selections[0].cursor.selectedText()
    assert window.browser.textCursor().selectedText() == "needle", window.browser.textCursor().selectedText()


def test_the_search_widgets_carry_accessible_names(window, qtbot) -> None:
    """Every interactive search widget answers a screen reader with its
    catalogued name (#1134 tranche 1). A placeholder or an icon is not a
    name: on the base commit every one of these is empty."""
    _open_find(window, qtbot)
    expected = {
        "helpFindField": "Search",
        "helpFindPrevious": "◀ Previous",
        "helpFindNext": "Next ▶",
        "helpFindClose": "Close",
        "helpReaderSearchButton": "Search",
    }
    for objname, name in expected.items():
        widget = window.findChild(QWidget, objname)
        assert widget is not None, f"no widget named {objname}"
        assert widget.accessibleName() == name, f"{objname} announces {widget.accessibleName()!r}"

    _find(window, "helpReaderSearchButton", QPushButton).click()
    qtbot.wait(10)
    dialog = _find(window, "helpSearchDialog", QDialog)
    for objname, name in {"helpSearchField": "Search", "helpSearchResults": "Results"}.items():
        widget = dialog.findChild(QWidget, objname)
        assert widget is not None, f"no widget named {objname}"
        assert widget.accessibleName() == name, f"{objname} announces {widget.accessibleName()!r}"


def test_the_icon_only_find_close_button_is_announced(window, qtbot) -> None:
    """The find bar's close control draws an icon and no text, so without an
    explicit accessible name a screen reader has nothing to announce (#1134)."""
    _open_find(window, qtbot)
    close_button = _find(window, "helpFindClose", QPushButton)
    assert close_button.text() == "", "the control under test is the icon-only one"
    assert close_button.accessibleName() == "Close", close_button.accessibleName()


def test_the_find_bar_is_walkable_with_the_keyboard_alone(window, qtbot, docs: Path) -> None:
    """Visible focus, keyboard only (#1134): from the field, Tab walks the
    whole bar -- previous, next, close -- and every stop accepts tab focus."""
    assert window.show_document(docs / "filters.md", title="Filters")
    qtbot.wait(20)
    _open_find(window, qtbot)
    field = _find(window, "helpFindField", QLineEdit)
    assert QApplication.focusWidget() is field, "opening the bar puts the keyboard in the field"

    stops = []
    for _ in range(3):
        QTest.keyClick(field, Qt.Key.Key_Tab)
        qtbot.wait(10)
        stops.append(QApplication.focusWidget())
    names = [stop.objectName() for stop in stops]
    assert names == ["helpFindPrevious", "helpFindNext", "helpFindClose"], names
    for stop in stops:
        assert stop.focusPolicy() & Qt.FocusPolicy.TabFocus, f"{stop.objectName()} cannot be tabbed to"


def test_the_search_dialog_is_walkable_with_the_keyboard_alone(window, qtbot) -> None:
    """Visible focus, keyboard only (#1134): the dialog opens with the keyboard
    in the field and Tab reaches the results list."""
    _find(window, "helpReaderSearchButton", QPushButton).click()
    qtbot.wait(10)
    dialog = _find(window, "helpSearchDialog", QDialog)
    field = dialog.findChild(QLineEdit, "helpSearchField")
    assert QApplication.focusWidget() is field, "the dialog opens with the keyboard in the field"

    QTest.keyClick(field, Qt.Key.Key_Tab)
    qtbot.wait(10)
    focused = QApplication.focusWidget()
    assert focused is dialog.findChild(QListWidget, "helpSearchResults"), (
        focused.objectName() if focused is not None else None
    )
