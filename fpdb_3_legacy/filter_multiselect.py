"""Searchable, model-backed multi-select for the filter sidebar (#951).

A closed summary button (All, None, one label, or N selected) opens a popup
with a search box, a checkable list, and explicitly named bulk actions. The
list is a model, so a long list (tournament ids, stakes) costs no widget per
value. Bulk "visible" actions only touch rows that match the search; "all"
actions touch every row.

Selection semantics come from :mod:`fpdb_3_legacy.filter_model`: ALL means
unrestricted (it follows options discovered later), NONE matches nothing, a
SUBSET is explicit and is never widened to ALL by a refresh.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QFont, QStandardItem, QStandardItemModel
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
from fpdb_3_legacy.i18n import gettext as _

__all__ = ["MultiSelect", "Option"]

ID_ROLE = Qt.ItemDataRole.UserRole
HEADER_ROLE = Qt.ItemDataRole.UserRole + 1
GROUP_ROLE = Qt.ItemDataRole.UserRole + 2


@dataclass(frozen=True)
class Option:
    """One selectable value. ``id`` is canonical and never translated."""

    id: str
    label: str
    group: str | None = None
    sort_key: tuple | None = None


class _SearchProxy(QSortFilterProxyModel):
    """Case-insensitive label/group search; a group header stays while one of its rows matches."""

    def filterAcceptsRow(self, row: int, parent: QModelIndex | QPersistentModelIndex) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        model = self.sourceModel()
        text = self.filterRegularExpression().pattern()
        if not text:
            return True
        needle = text.casefold()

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


class _Popup(QFrame):
    def __init__(self, owner: MultiSelect) -> None:
        super().__init__(owner, Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(_("Search"))
        self.search.setAccessibleName(_("Search options"))
        self.list = QListView()
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName(_("Options"))
        self.buttons = {
            "all": QPushButton(_("Select all")),
            "clear": QPushButton(_("Clear all")),
            "visible": QPushButton(_("Select visible")),
            "clear_visible": QPushButton(_("Clear visible")),
        }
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

    def keyPressEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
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
        self._popup = _Popup(self)
        self._popup.list.setModel(self._proxy)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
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

    def summary_text(self) -> str:
        selection = self.selection()
        if selection.mode is Mode.ALL:
            return _("All")
        if selection.mode is Mode.NONE:
            return _("None")
        labels = self._labels(selection.values)
        if len(labels) == 1:
            return labels[0]
        return _("{n} selected").format(n=len(labels))

    def show_popup(self) -> None:
        self._popup.search.clear()
        self._popup.setMinimumWidth(max(self.width(), 220))
        self._popup.resize(self._popup.minimumWidth(), 280)
        self._popup.move(self.mapToGlobal(self.rect().bottomLeft()))
        self._popup.show()
        self._popup.search.setFocus()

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
        self._proxy.setFilterRegularExpression(text)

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
        text = self.summary_text()
        self.setText(text)
        selection = self.selection()
        if selection.mode is Mode.SUBSET:
            labels = self._labels(selection.values)
            self.setToolTip("\n".join(labels))  # the full list, for a long selection
        else:
            self.setToolTip(text)
        self.setAccessibleDescription(text)
