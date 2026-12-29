"""Grouped, sortable inventory of registered installations (#1686)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from fpdb_3_legacy.tiramisu import installs
from fpdb_3_legacy.tiramisu.settings import RELEASE, RegisteredInstallation

GROUPS = ("Packaged releases", "Git checkouts", "Other source copies", "Unknown installations")
COLUMNS = ("Alias", "Location", "Version", "Revision", "Date", "Readiness", "A/B")
STATUSES = ("Ready", "Broken environment", "Unsupported platform", "Unavailable", "Missing files", "Needs attention",
            "Not checked")
RECOVERY = {
    "Ready": "Ready to open or assign to Copy A or Copy B.",
    "Broken environment": "Create or repair the Python environment, or choose another Python.",
    "Unsupported platform": "This build targets another operating system. Download a build for this platform.",
    "Unavailable": "The folder is unavailable. Relink it to its new location.",
    "Missing files": "FPDB files are missing. Relink the installation or choose another folder.",
    "Needs attention": "Review the checks in System Build Manager before opening.",
    "Not checked": "Rescan in System Build Manager to inspect this installation.",
}
_ID = Qt.ItemDataRole.UserRole


def group_for(record: RegisteredInstallation) -> str:
    if record.kind == installs.PACKAGED:
        return GROUPS[0]
    if record.kind == installs.SOURCE:
        return GROUPS[1] if record.source_metadata.get("git_checkout") == "true" else GROUPS[2]
    return GROUPS[3]


def column_values(record: RegisteredInstallation, status: str, slots: tuple[str, ...]) -> tuple[str, ...]:
    metadata = record.source_metadata
    return (
        record.alias or Path(record.location).name or record.location,
        record.location,
        metadata.get("version") or "Unknown",
        metadata.get("revision") or "Unknown",
        metadata.get("date") or metadata.get("commit_date") or "Unknown",
        status,
        ", ".join("Copy A" if slot == RELEASE else "Copy B" for slot in slots) or "—",
    )


class _Row(QTreeWidgetItem):
    def __lt__(self, other: QTreeWidgetItem) -> bool:
        tree = self.treeWidget()
        column = tree.sortColumn() if tree else 0
        left, right = self.text(column), other.text(column)
        # Exact path and ID resolve case-folded and duplicate-name ties.
        return (left.casefold(), left, self.text(1), str(self.data(0, _ID))) < (
            right.casefold(), right, other.text(1), str(other.data(0, _ID))
        )


class _Group(QTreeWidgetItem):
    def __lt__(self, other: QTreeWidgetItem) -> bool:
        left, right = GROUPS.index(self.data(0, _ID)), GROUPS.index(other.data(0, _ID))
        tree = self.treeWidget()
        if tree and tree.header().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder:
            return left > right
        return left < right


class InventoryDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """A read-only inventory until an explicit action is chosen."""

    action_requested = Signal(str, str)
    preferences_changed = Signal(object)

    def __init__(self, preferences: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("System Build Manager inventory")
        self.resize(900, 520)
        self._records: dict[str, RegisteredInstallation] = {}
        self._statuses: dict[str, str] = {}
        self._slots: dict[str, tuple[str, ...]] = {}
        self._groups: dict[str, _Group] = {}
        self._rows: dict[str, _Row] = {}
        self._search: dict[str, str] = {}
        self._row_groups: dict[str, str] = {}
        self._building = False
        self._scanning = False
        self._preferences = self._normalize(preferences)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name, path, version or revision…")
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All statuses", *STATUSES])
        self.columns = QToolButton()
        self.columns.setText("Columns")
        self.columns.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.column_menu = QMenu(self.columns)
        self.columns.setMenu(self.column_menu)
        for index, name in enumerate(COLUMNS):
            action = self.column_menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name in self._preferences["columns"])
            action.setEnabled(index != 0)
            action.toggled.connect(lambda checked, i=index: self._column_changed(i, checked))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemExpanded.connect(lambda item: self._expanded(item, True))
        self.tree.itemCollapsed.connect(lambda item: self._expanded(item, False))
        self.tree.header().sortIndicatorChanged.connect(self._sort_changed)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.filter.textChanged.connect(self._apply_filter)
        self.status_filter.currentIndexChanged.connect(self._apply_filter)
        self._build_actions()
        self._selection_changed()

    def _build_actions(self) -> None:
        self.count = QLabel()
        self.buttons = {}
        actions = QHBoxLayout()
        for key, label in (("release", "Use for Copy A"), ("development", "Use for Copy B"),
                           ("open", "Open folder"), ("copy", "Copy path"), ("relink", "Relink…"),
                           ("setup", "Repair Python…")):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, action=key: self._action(action))
            self.buttons[key] = button
            actions.addWidget(button)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        actions.addStretch(1)
        actions.addWidget(close)
        search = QHBoxLayout()
        for widget in (self.filter, self.status_filter, self.columns):
            search.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.addLayout(search)
        layout.addWidget(self.count)
        layout.addWidget(self.tree, 1)
        self.details = QLabel()
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        layout.addLayout(actions)
        self._copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, self.tree)
        self._copy_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._copy_shortcut.activated.connect(lambda: self._action("copy"))
        self._menu_shortcuts = []
        for key in ("Shift+F10", "Menu"):
            shortcut = QShortcut(QKeySequence(key), self.tree)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._keyboard_menu)
            self._menu_shortcuts.append(shortcut)
        for index, name in enumerate(COLUMNS):
            self.tree.setColumnHidden(index, name not in self._preferences["columns"])
        self.tree.sortItems(self._preferences["sort_column"], Qt.SortOrder(self._preferences["sort_order"]))
        self._selection_changed()

    @staticmethod
    def _normalize(prefs: dict) -> dict:
        columns = prefs.get("columns", COLUMNS)
        columns = [name for name in COLUMNS if isinstance(columns, (list, tuple)) and name in columns]
        if "Alias" not in columns:
            columns.insert(0, "Alias")
        column = prefs.get("sort_column", 0)
        order = prefs.get("sort_order", 0)
        expanded = prefs.get("expanded", GROUPS)
        return {"columns": columns, "sort_column": column if isinstance(column, int) and not isinstance(column, bool)
                and 0 <= column < len(COLUMNS) else 0,
                "sort_order": order if isinstance(order, int) and not isinstance(order, bool) and order in (0, 1) else 0,
                "expanded": [group for group in GROUPS if isinstance(expanded, (list, tuple)) and group in expanded]}

    def set_records(self, records: dict[str, RegisteredInstallation], statuses: dict[str, str],
                    slots: dict[str, tuple[str, ...]]) -> None:
        self._records, self._statuses, self._slots = dict(records), dict(statuses), dict(slots)
        self._rebuild()

    def set_scanning(self, scanning: bool) -> None:
        self._scanning = scanning
        self._selection_changed()

    def _save(self) -> None:
        if not self._building:
            self.preferences_changed.emit(dict(self._preferences))

    def _column_changed(self, index: int, checked: bool) -> None:
        self.tree.setColumnHidden(index, not checked)
        if not checked and self.tree.sortColumn() == index:
            self.tree.sortItems(0, self.tree.header().sortIndicatorOrder())
        self._preferences["columns"] = [name for i, name in enumerate(COLUMNS) if not self.tree.isColumnHidden(i)]
        self._save()

    def _sort_changed(self, column: int, order: Qt.SortOrder) -> None:
        if self._building:
            return
        self._preferences.update(sort_column=column, sort_order=order.value)
        self._save()

    def _expanded(self, item: QTreeWidgetItem, expanded: bool) -> None:
        if self._building:
            return
        group = item.data(0, _ID)
        if group not in GROUPS:
            return
        groups = set(self._preferences["expanded"])
        if expanded:
            groups.add(group)
        else:
            groups.discard(group)
        self._preferences["expanded"] = [name for name in GROUPS if name in groups]
        self._save()
        self._selection_changed()

    def selected_id(self) -> str | None:
        item = self.tree.currentItem()
        if item is None or not item.isSelected() or item.isHidden() or item.parent() is None or not item.parent().isExpanded():
            return None
        identifier = item.data(0, _ID)
        return identifier if identifier in self._records else None

    def _rebuild(self, *_args) -> None:
        selected = self.selected_id()
        self._building = True
        self.tree.setUpdatesEnabled(False)
        self.tree.setSortingEnabled(False)
        try:
            self.tree.clear()
            self._groups, self._rows, self._search, self._row_groups = {}, {}, {}, {}
            for name in GROUPS:
                item = _Group(self.tree)
                item.setData(0, _ID, name)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                self._groups[name] = item
            for identifier, record in self._records.items():
                group = group_for(record)
                values = column_values(record, self._statuses.get(identifier, "Not checked"), self._slots.get(identifier, ()))
                row = _Row(self._groups[group])
                self._rows[identifier] = row
                self._row_groups[identifier] = group
                self._search[identifier] = " ".join(values).casefold()
                row.setText(0, values[0])
                row.setData(0, _ID, identifier)
                for index, value in enumerate(values[1:], 1):
                    row.setText(index, value)
                row.setToolTip(1, record.location)
            for name, item in self._groups.items():
                item.setExpanded(name in self._preferences["expanded"])
            self._apply_filter()
            if selected in self._rows:
                row = self._rows[selected]
                if not row.isHidden() and self._groups[self._row_groups[selected]].isExpanded():
                    self.tree.setCurrentItem(row)
        finally:
            self.tree.setSortingEnabled(True)
            self.tree.sortItems(self._preferences["sort_column"], Qt.SortOrder(self._preferences["sort_order"]))
            self.tree.setUpdatesEnabled(True)
            self._building = False
        self._selection_changed()

    def _apply_filter(self, *_args) -> None:
        needle, status = self.filter.text().casefold().strip(), self.status_filter.currentText()
        counts = {name: [0, 0] for name in GROUPS}
        selected = self.selected_id()
        for identifier, row in self._rows.items():
            group = self._row_groups[identifier]
            matches = (not needle or needle in self._search[identifier]) and (
                status == "All statuses" or self._statuses.get(identifier, "Not checked") == status
            )
            counts[group][1] += 1
            counts[group][0] += int(matches)
            row.setHidden(not matches)
        for name, item in self._groups.items():
            shown, total = counts[name]
            item.setText(0, f"{name} ({shown}/{total})")
        self.count.setText(f"{sum(count[0] for count in counts.values())} of {len(self._records)} installations")
        if selected is not None and self._rows[selected].isHidden():
            self.tree.setCurrentItem(None)
        if not self._building:
            self._selection_changed()

    def _selection_changed(self) -> None:
        record = self._records.get(self.selected_id() or "")
        status = self._statuses.get(record.identifier, "Not checked") if record else ""
        for key, button in self.buttons.items():
            enabled = record is not None
            if key == "relink":
                enabled = status in {"Unavailable", "Missing files"}
            elif key == "setup":
                enabled = (record is not None and record.kind == installs.SOURCE
                           and status == "Broken environment" and not self._scanning)
            elif key == "open":
                enabled = record is not None and status not in {"Unavailable", "Unsupported platform"}
            button.setEnabled(enabled)
        self.details.setText(f"{RECOVERY.get(status, '')}\n{record.location}" if record else "Select an installation to see its location and next step.")

    def _action(self, action: str) -> None:
        identifier = self.selected_id()
        if identifier is None:
            return
        if action in self.buttons and not self.buttons[action].isEnabled():
            return
        if action == "copy":
            QGuiApplication.clipboard().setText(self._records[identifier].location)
        else:
            self.action_requested.emit(action, identifier)

    def _context_menu(self, point) -> None:
        item = self.tree.itemAt(point)
        if item is None or item.parent() is None:
            return
        self.tree.setCurrentItem(item)
        if self.selected_id() is None:
            return
        menu = QMenu(self)
        for action, label in (("open", "Open folder"), ("copy", "Copy path")):
            menu.addAction(label, lambda _checked=False, key=action: self._action(key))
        menu.exec(self.tree.viewport().mapToGlobal(point))

    def _keyboard_menu(self) -> None:
        if self.selected_id() is not None:
            self._context_menu(self.tree.visualItemRect(self.tree.currentItem()).center())
