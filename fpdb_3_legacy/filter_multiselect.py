"""Searchable, model-backed multi-select for the filter sidebar (#951, #1089).

A closed summary button (All, None, one label, or N selected) opens a popup
with a search box, a checkable list, and explicitly named bulk actions. The
list is a model, so a long list (tournament ids, stakes) costs no widget per
value. Bulk "visible" actions only touch rows that match the search; "all"
actions touch every row.

The closed button has to look like what it is -- a list that opens -- so it shows
a dropdown arrow, the name of its criterion and the value it holds, with its
hover and focus state drawn by the theme (#1089). What it says is one line and
the whole of it: the line is the text, the list of values is the tooltip and the
accessible description, and the accessible name is the criterion and its value
together ("Games: 2 selected"). The search takes what the user types literally,
because a stake is "$1/$2" and a tournament name holds punctuation: `.*` matches
a literal dot and star, never "anything" (#1089).

Selection semantics come from :mod:`fpdb_3_legacy.filter_model`: ALL means
unrestricted (it follows options discovered later), NONE matches nothing, a
SUBSET is explicit and is never widened to ALL by a refresh.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import (
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRegularExpression,
    QSize,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QFont, QKeyEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.filter_model import Selection
from fpdb_3_legacy.filter_model.state import Mode, reconcile
from fpdb_3_legacy.filter_presentation import ALL, Summary, summarize
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.ThemeManager import ThemeManager

__all__ = ["MultiSelect", "Option"]

ID_ROLE = Qt.ItemDataRole.UserRole
HEADER_ROLE = Qt.ItemDataRole.UserRole + 1
GROUP_ROLE = Qt.ItemDataRole.UserRole + 2

#: Room a closed button keeps for its arrow, so the value never runs under it.
ARROW_ROOM = 22


@dataclass(frozen=True)
class Option:
    """One selectable value. ``id`` is canonical and never translated."""

    id: str
    label: str
    group: str | None = None
    sort_key: tuple | None = None


class _SearchProxy(QSortFilterProxyModel):
    """Case-insensitive label/group search; a group header stays while one of its rows matches.

    What is searched is the text the user typed, never a pattern: a stake reads
    "$5.50 ($5.00 + $0.50)" and a tournament's name holds brackets, so the needle
    is taken literally and every one of those characters matches itself (#1089).
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._needle = ""

    def set_search(self, text: str) -> None:
        """Narrow the list to the rows holding ``text``; empty text shows all of them."""
        self._needle = text.casefold()
        # The model still filters through a regular expression, so the text is escaped
        # for it: filterAcceptsRow reads the needle, never the compiled pattern.
        self.setFilterRegularExpression(QRegularExpression.escape(text))

    def filterAcceptsRow(self, row: int, parent: QModelIndex | QPersistentModelIndex) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        model = self.sourceModel()
        needle = self._needle
        if not needle:
            return True

        def matches(index: QModelIndex) -> bool:
            # The group (betting structure, currency) is searchable too.
            haystack = f"{index.data(Qt.ItemDataRole.DisplayRole)} {index.data(GROUP_ROLE) or ''}"
            return needle in haystack.casefold()

        index = model.index(row, 0, parent)
        if not index.data(HEADER_ROLE):
            return matches(index)
        group = index.data(GROUP_ROLE)
        rows = (model.index(r, 0, parent) for r in range(model.rowCount(parent)))
        return any(i.data(GROUP_ROLE) == group and not i.data(HEADER_ROLE) and matches(i) for i in rows)


class _SearchField(QLineEdit):
    """The search box: typing narrows the list, Escape takes back one thing at a time.

    Escape clears what was typed before it closes the list -- the first press is
    how a reader gets back to the whole list, the second closes it, and neither
    leaves a search behind for the next time the list is opened (#1089). Down
    reaches the list, so the keyboard never needs the mouse to pick a value.
    """

    def __init__(self, owner: MultiSelect) -> None:
        super().__init__(owner)
        self._owner = owner
        self.setClearButtonEnabled(True)
        self.setPlaceholderText(_("Search"))
        self.setAccessibleName(_("Search options"))
        self.setAccessibleDescription(_("Type to narrow the list of values"))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        key = event.key()
        if key == Qt.Key.Key_Down:
            self._owner.focus_list()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._owner.focus_list()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            if self.text():
                self.clear()
            else:
                self._owner.close_popup()
            event.accept()
            return
        super().keyPressEvent(event)


class _Popup(QFrame):
    def __init__(self, owner: MultiSelect) -> None:
        super().__init__(owner, Qt.WindowType.Popup)
        self.setObjectName("filterMultiSelectPopup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.search = _SearchField(owner)
        self.list = QListView()
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName(_("Options"))
        self.list.setAccessibleDescription(_("Space toggles the current value, Escape closes the list"))
        self.buttons = {
            "all": QPushButton(_("Select all")),
            "clear": QPushButton(_("Clear all")),
            "visible": QPushButton(_("Select visible")),
            "clear_visible": QPushButton(_("Clear visible")),
        }
        # The two pairs have to stay told apart: what the search shows, and the list.
        self.buttons["all"].setToolTip(_("Every value, including the ones the search hides"))
        self.buttons["clear"].setToolTip(_("Every value, including the ones the search hides"))
        self.buttons["visible"].setToolTip(_("Only the values the search shows"))
        self.buttons["clear_visible"].setToolTip(_("Only the values the search shows"))
        for key, button in self.buttons.items():
            button.setAccessibleName(button.text())
            button.setAccessibleDescription(button.toolTip())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.buttons[key] = button
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        row1.addWidget(self.buttons["all"])
        row1.addWidget(self.buttons["clear"])
        row2.addWidget(self.buttons["visible"])
        row2.addWidget(self.buttons["clear_visible"])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)
        layout.addWidget(self.search)
        layout.addWidget(self.list)
        layout.addLayout(row1)
        layout.addLayout(row2)
        self.search.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setTabOrder(self.search, self.list)
        self.refresh_theme(ThemeManager().get_legacy_palette())

    def refresh_theme(self, colors: dict[str, str], _theme_colors: dict[str, str] | None = None) -> None:
        """Draw the popup; ``ThemeManager.apply_legacy_polish`` calls this on a theme switch.

        The popup is a window of its own, outside the sidebar's stylesheet: it carries
        its own (#1089). The list takes the theme's roles: its text is the theme's, and
        the system palette's ground left it white on white under a dark theme (#1151).
        """
        self.setStyleSheet(
            "QFrame#filterMultiSelectPopup { border: 1px solid palette(mid); background: palette(window); }"
            "QLineEdit { background: palette(base); border: 1px solid palette(mid);"
            " border-radius: 3px; padding: 2px 4px; }"
            "QLineEdit:focus { border-color: palette(highlight); }"
            f"QListView {{ background: {colors['base']}; alternate-background-color: {colors['panel']};"
            " border: 1px solid palette(mid); }"
            f"QListView::item {{ color: {colors['text']}; padding: 2px 4px; }}"
            f"QListView::item:hover, QListView::item:selected {{ background: {colors['selection']};"
            f" color: {colors['highlighted_text']}; selection-color: {colors['highlighted_text']}; }}"
            "QPushButton { background: palette(base); border: 1px solid palette(mid);"
            " border-radius: 3px; padding: 2px 6px; }"
            "QPushButton:hover, QPushButton:focus { border-color: palette(highlight); }",
        )

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


class MultiSelect(QToolButton):
    """Closed summary button plus searchable popup."""

    selectionChanged = Signal()  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = QStandardItemModel(self)
        self._proxy = _SearchProxy(self)
        self._proxy.setSourceModel(self._model)
        self._mode = Mode.ALL
        self._options: list[Option] = []
        self._items: dict[str, QStandardItem] = {}
        self._criterion_name = ""
        self._summary: Summary = summarize(ALL, ())
        self._popup = _Popup(self)
        self._popup.list.setModel(self._proxy)
        self.setObjectName("filterMultiSelect")
        # An arrow beside the value, drawn by the style: a closed selector that looks
        # like static text is the complaint this answers (#1089). It is the button's
        # own indicator, so the text stays the value for a test and a screen reader.
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setArrowType(Qt.ArrowType.DownArrow)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.clicked.connect(self.show_popup)
        self._popup.search.textChanged.connect(self._on_search)
        self._model.itemChanged.connect(self._on_item_changed)
        b = self._popup.buttons
        b["all"].clicked.connect(lambda: self._bulk(visible_only=False, checked=True))
        b["clear"].clicked.connect(lambda: self._bulk(visible_only=False, checked=False))
        b["visible"].clicked.connect(lambda: self._bulk(visible_only=True, checked=True))
        b["clear_visible"].clicked.connect(lambda: self._bulk(visible_only=True, checked=False))
        self._updating = False
        self._refresh_summary()

    # -- public API ----------------------------------------------------
    def set_options(self, options: Iterable[Option]) -> tuple[str, ...]:
        """Replace the options, keeping the current selection.

        ALL follows the new options; a SUBSET keeps what still exists and is
        never widened. Returns the ids of the selected values that vanished.
        """
        previous = self.selection()
        self._options = sorted(options, key=self._order)
        self._rebuild()
        fitted, lost = reconcile(previous, [o.id for o in self._options])
        self._apply(fitted)
        return lost

    def option_ids(self) -> list[str]:
        return [o.id for o in self._options]

    def selection(self) -> Selection:
        checked = [o.id for o in self._options if self._items[o.id].checkState() == Qt.CheckState.Checked]
        if self._mode is Mode.ALL:
            return Selection.all()
        return Selection.subset(checked) if checked else Selection.none()

    def set_selection(self, selection: Selection) -> None:
        self._apply(selection)
        self.selectionChanged.emit()

    def summary(self) -> Summary:
        """What the closed button says, and the whole of what it stands for (#1089)."""
        return self._summary

    def summary_text(self) -> str:
        """The value the button holds, in words: All, None, one label or N selected."""
        return self._summary.text

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """The summary elides as the sidebar narrows; it need not set its minimum width."""
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self.fontMetrics().horizontalAdvance("…") + ARROW_ROOM), hint.height())

    def setAccessibleName(self, name: str) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """The criterion's own name; what it holds is said with it (#1089).

        A screen reader then announces "Games: 2 selected" for the closed button and
        the values themselves as its description, so which of the four states it is in
        never rests on a count alone.
        """
        self._criterion_name = name
        super().setAccessibleName(name)
        self._refresh_summary()

    def show_popup(self) -> None:
        self._popup.search.clear()
        self._popup.setMinimumWidth(max(self.width(), 220))
        self._popup.resize(self._popup.minimumWidth(), 280)
        self._popup.move(self.mapToGlobal(self.rect().bottomLeft()))
        self._popup.show()
        self._popup.search.setFocus()

    def close_popup(self) -> None:
        """Close the list; the selection it was editing stays as it was."""
        self._popup.close()

    def focus_list(self) -> None:
        """Give the list the keyboard, on its first value that the search still shows."""
        rows = (r for r in range(self._proxy.rowCount()) if not self._proxy.index(r, 0).data(HEADER_ROLE))
        first = next(rows, None)
        if first is not None:
            self._popup.list.setCurrentIndex(self._proxy.index(first, 0))
        self._popup.list.setFocus()

    # -- internals -----------------------------------------------------
    @staticmethod
    def _order(option: Option) -> tuple:
        return (option.group or "", option.sort_key if option.sort_key is not None else (), option.label.casefold())

    def _labels(self, ids: Sequence[str]) -> list[str]:
        by_id = {o.id: o.label for o in self._options}
        return [by_id.get(i, i) for i in ids]

    def _rebuild(self) -> None:
        self._updating = True
        self._model.clear()
        self._items = {}
        current_group: str | None = object()  # type: ignore[assignment]
        bold = QFont()
        bold.setBold(True)
        for option in self._options:
            if option.group is not None and option.group != current_group:
                header = QStandardItem(option.group)
                header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                header.setFont(bold)
                header.setData(True, HEADER_ROLE)
                header.setData(option.group, GROUP_ROLE)
                self._model.appendRow(header)
            current_group = option.group
            item = QStandardItem(option.label)
            item.setCheckable(True)
            item.setEditable(False)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            item.setData(option.id, ID_ROLE)
            item.setData(option.group, GROUP_ROLE)
            item.setData(False, HEADER_ROLE)
            self._model.appendRow(item)
            self._items[option.id] = item
        self._updating = False

    def _apply(self, selection: Selection) -> None:
        self._updating = True
        self._mode = selection.mode
        for option_id, item in self._items.items():
            item.setCheckState(Qt.CheckState.Checked if selection.contains(option_id) else Qt.CheckState.Unchecked)
        self._updating = False
        self._refresh_summary()

    def _on_search(self, text: str) -> None:
        self._proxy.set_search(text)

    def _on_item_changed(self, _item: QStandardItem) -> None:
        if self._updating:
            return
        self._sync_mode()
        self._refresh_summary()
        self.selectionChanged.emit()

    def _sync_mode(self) -> None:
        """Every row checked is ALL (as the legacy getters report it); none is NONE."""
        states = [i.checkState() == Qt.CheckState.Checked for i in self._items.values()]
        if states and all(states):
            self._mode = Mode.ALL
        elif any(states):
            self._mode = Mode.SUBSET
        else:
            self._mode = Mode.NONE

    def _bulk(self, *, visible_only: bool, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        if visible_only:
            targets = [self._proxy.mapToSource(self._proxy.index(r, 0)).row() for r in range(self._proxy.rowCount())]
            rows = [self._model.item(r) for r in targets]
        else:
            rows = [self._model.item(r) for r in range(self._model.rowCount())]
        self._updating = True
        for item in rows:
            if item is not None and not item.data(HEADER_ROLE):
                item.setCheckState(state)
        self._updating = False
        if visible_only:
            self._sync_mode()
        else:
            # "Select all" / "Clear" are explicit about the whole list, even an empty one: with no
            # options yet there is nothing to derive the mode from, and ALL must still follow
            # the options discovered later.
            self._mode = Mode.ALL if checked else Mode.NONE
        self._refresh_summary()
        self.selectionChanged.emit()

    def _refresh_summary(self) -> None:
        selection = self.selection()
        self._summary = summarize(selection.mode.value, self._labels(selection.values))
        self.setToolTip(self._summary.detail or self._summary.text)
        super().setAccessibleName(self._summary.named(self._criterion_name))
        self.setAccessibleDescription(self._summary.detail or self._summary.text)
        self._show_summary()

    def _show_summary(self) -> None:
        """Draw the value, shortened with an ellipsis when the column is too narrow.

        A language with longer words, or a reader who enlarged the text, shortens the
        value instead of losing it: the whole of it stays in the tooltip and in the
        accessible description (#1088, #1089).
        """
        text = self._summary.text
        room = self.width() - ARROW_ROOM
        if room > 0:
            text = self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room)
        if text != self.text():
            self.setText(text)

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self._show_summary()
