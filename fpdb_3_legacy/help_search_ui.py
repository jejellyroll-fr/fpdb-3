"""The reader's search widgets (#1133, tranche 2): find-in-page bar, global dialog.

Both reuse catalogued strings only -- ``Search``, ``◀ Previous``, ``Next ▶``,
``Search failed``, ``Close`` -- plus a numeric match counter and icon buttons,
so no catalogue entry is added and no locale file changes. Matching folds case,
accents and punctuation through :mod:`help_search`. The widgets never import the
reader -- the reader wires them and passes callbacks -- so no import cycle can
form between the two modules.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import help_search
from fpdb_3_legacy.help_search import SearchIndex
from fpdb_3_legacy.i18n import gettext as _

#: Background colour for every match highlight on the page.
MATCH_COLOR: Final = QColor("#fff2a8")


def _document_position(text: str, offset: int) -> int:
    """Map a code-point offset in *text* to a Qt document position.

    :func:`help_search.find_matches` counts Unicode code points, but
    ``QTextCursor.setPosition`` counts UTF-16 code units: a non-BMP character
    such as an emoji occupies two units, so every match after one would land
    early by one unit per preceding character. Encoding the prefix measures
    the difference exactly.
    """
    return len(text[:offset].encode("utf-16-le")) // 2


def make_search_button(slot: Callable[[], None]) -> QPushButton:
    """The footer button that opens the global search, with its catalogued label."""
    button = QPushButton(_("Search"))
    button.setObjectName("helpReaderSearchButton")
    button.setAccessibleName(_("Search"))
    button.clicked.connect(slot)
    return button


class FindBar(QWidget):
    """The Ctrl+F find-in-page bar: field, previous/next, counter, close (#1133).

    Matches are computed on the rendered page text with
    :func:`help_search.find_matches`, so case, accents and punctuation fold;
    the code-point offsets are converted to UTF-16 document positions (a
    non-BMP character takes two units), so the spans select and scroll the
    browser directly. Every match highlights at once; the current one is
    selected and scrolled into view.
    """

    def __init__(self, browser: QTextBrowser, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._browser = browser
        self._spans: list[tuple[int, int]] = []
        self._current = -1
        self.setObjectName("helpFindBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(6)
        self.field = QLineEdit(self)
        self.field.setObjectName("helpFindField")
        self.field.setPlaceholderText(_("Search"))
        self.field.setAccessibleName(_("Search"))
        self.counter = QLabel("", self)
        self.counter.setObjectName("helpFindCounter")
        self.counter.setAccessibleName(_("Results"))
        previous_button = QPushButton(_("◀ Previous"), self)
        previous_button.setObjectName("helpFindPrevious")
        previous_button.setAccessibleName(_("◀ Previous"))
        next_button = QPushButton(_("Next ▶"), self)
        next_button.setObjectName("helpFindNext")
        next_button.setAccessibleName(_("Next ▶"))
        close_button = QPushButton(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogCloseButton), "", self)
        close_button.setObjectName("helpFindClose")
        close_button.setToolTip(_("Close"))
        # The only icon-only control of the bar: without an explicit name a
        # screen reader announces nothing at all for it (#1134).
        close_button.setAccessibleName(_("Close"))
        close_button.setFlat(True)
        layout.addWidget(self.field, 1)
        layout.addWidget(self.counter)
        layout.addWidget(previous_button)
        layout.addWidget(next_button)
        layout.addWidget(close_button)
        self.field.textChanged.connect(self.refresh)
        self.field.returnPressed.connect(self.next_match)
        previous_button.clicked.connect(self.previous_match)
        next_button.clicked.connect(self.next_match)
        close_button.clicked.connect(self.close_bar)
        self.hide()

    def open_bar(self) -> None:
        """Show the bar and put the keyboard in the field."""
        self.show()
        self.field.setFocus(Qt.FocusReason.OtherFocusReason)
        self.field.selectAll()
        self.refresh()

    def close_bar(self) -> None:
        """Hide the bar, clear the highlights, hand the keyboard back to the page."""
        self._spans = []
        self._current = -1
        self._browser.setExtraSelections([])
        self._set_counter("")
        self.hide()
        self._browser.setFocus(Qt.FocusReason.OtherFocusReason)

    def refresh(self) -> None:
        """Recompute the matches on the current page text (typing, page turn)."""
        query = self.field.text()
        self._spans = help_search.find_matches(self._browser.toPlainText(), query) if query.strip() else []
        self._current = 0 if self._spans else -1
        self._apply()

    def next_match(self) -> None:
        """Jump to the next match, wrapping around at the end of the page."""
        self._step(1)

    def previous_match(self) -> None:
        """Jump to the previous match, wrapping around at the top of the page."""
        self._step(-1)

    def _step(self, delta: int) -> None:
        if not self._spans:
            return
        self._current = (self._current + delta) % len(self._spans)
        self._apply()

    def _apply(self) -> None:
        text = self._browser.toPlainText()
        spans = [(_document_position(text, start), _document_position(text, end)) for start, end in self._spans]
        selections: list[QTextEdit.ExtraSelection] = []
        for start, end in spans:
            cursor = QTextCursor(self._browser.document())
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            selection = QTextEdit.ExtraSelection()
            selection.cursor = cursor
            selection.format.setBackground(MATCH_COLOR)
            selections.append(selection)
        self._browser.setExtraSelections(selections)
        if 0 <= self._current < len(spans):
            start, end = spans[self._current]
            cursor = self._browser.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            self._browser.setTextCursor(cursor)
            self._browser.ensureCursorVisible()
        query = self.field.text().strip()
        if not query:
            self._set_counter("")
        elif self._spans:
            self._set_counter(f"{self._current + 1} / {len(self._spans)}")
        else:
            self._set_counter("0 / 0")

    def _set_counter(self, text: str) -> None:
        """Keep the accessible value in sync and politely announce changed results."""
        if text == self.counter.text():
            return
        self.counter.setText(text)
        label = _("Results")
        description = f"{label}: {text}" if text else ""
        self.counter.setAccessibleDescription(description)
        if description and self.isVisible():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self.counter, description))


class SearchDialog(QDialog):
    """The global guide search dialog (#1133): field, ranked results, jump.

    Results come from a :class:`~help_search.SearchIndex` the reader builds
    from the wired bundle; activating one calls ``open_result(doc_id, anchor)``
    back into the reader, which opens the document at the section. Strings are
    the catalogued ones, so no locale file changes. Escape closes the dialog
    (QDialog's own handling); the reader stays usable behind it.
    """

    def __init__(
        self, index: SearchIndex, open_result: Callable[[str, str], None], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._index = index
        self._open_result = open_result
        self.setObjectName("helpSearchDialog")
        self.setWindowTitle(_("Search"))
        layout = QVBoxLayout(self)
        self.field = QLineEdit(self)
        self.field.setObjectName("helpSearchField")
        self.field.setPlaceholderText(_("Search"))
        self.field.setAccessibleName(_("Search"))
        self.results = QListWidget(self)
        self.results.setObjectName("helpSearchResults")
        self.results.setAccessibleName(_("Results"))
        self.status = QLabel("", self)
        self.status.setObjectName("helpSearchStatus")
        layout.addWidget(self.field)
        layout.addWidget(self.results, 1)
        layout.addWidget(self.status)
        self.field.textChanged.connect(self._search)
        self.field.returnPressed.connect(self._activate_current)
        self.results.itemActivated.connect(self._activate)
        # Some native styles only emit itemActivated on a double click.
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.results)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._activate_current)
        self.resize(560, 420)

    def popup(self) -> None:
        """Show the dialog with the keyboard in the field and results refreshed."""
        self._search()
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus(Qt.FocusReason.OtherFocusReason)
        self.field.selectAll()

    def _search(self) -> None:
        query = self.field.text()
        self.results.clear()
        if not query.strip():
            self.status.setText("")
            return
        found = self._index.search(query)
        self.status.setText("" if found else _("Search failed"))
        for result in found:
            item = QListWidgetItem(f"{result.guide_title} — {result.section_title}\n{result.excerpt}")
            item.setData(Qt.ItemDataRole.UserRole, (result.doc_id, result.section_anchor))
            item.setToolTip(result.excerpt)
            self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)

    def _activate_current(self) -> None:
        item = self.results.currentItem()
        if item is not None:
            self._activate(item)

    def _activate(self, item: QListWidgetItem) -> None:
        doc_id, anchor = item.data(Qt.ItemDataRole.UserRole)
        self.hide()
        self._open_result(doc_id, anchor)
