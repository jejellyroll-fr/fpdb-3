"""The local build inventory inside Tiramisu (#1471).

This widget only displays records and emits explicit user choices. It never
inspects, launches or changes a selected installation by itself.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.tiramisu import installs
from fpdb_3_legacy.tiramisu.inventory import InventoryDialog
from fpdb_3_legacy.tiramisu.settings import DEVELOPMENT, RELEASE, RegisteredInstallation

_IDENTIFIER_ROLE = Qt.ItemDataRole.UserRole


class _InstallationList(QListWidget):
    """List where Enter previews the selected target without activating a launch action."""

    enter_pressed = Signal(object)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API  # pylint: disable=invalid-name
        """A few rows: it asks for no more, and takes the height the window has to spare."""
        return QSize(super().sizeHint().width(), self.minimumHeight())

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API  # pylint: disable=invalid-name
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self.currentItem()
            if item is not None:
                self.enter_pressed.emit(item)
            event.accept()
            return
        super().keyPressEvent(event)


class BuildManager(QWidget):  # pylint: disable=too-many-instance-attributes
    """Filter and explicitly act on the known source and packaged copies.

    ``toggle`` is left to the window to place: the manager can scroll, the button that opens it cannot.
    """

    add_root_requested = Signal()
    install_archive_requested = Signal()
    setup_requested = Signal(str)
    inventory_preferences_changed = Signal(object)
    rescan_requested = Signal()
    cancel_requested = Signal()
    assign_requested = Signal(str, str)
    open_requested = Signal(str)
    relink_requested = Signal(str)
    activated = Signal(str)
    visibility_changed = Signal(bool)

    def __init__(self, visible: bool = False, parent: QWidget | None = None, *, preferences: dict | None = None) -> None:
        super().__init__(parent)
        self._records: dict[str, RegisteredInstallation] = {}
        self._inspections: dict[str, installs.Installation] = {}
        self._assignments: dict[str, tuple[str, ...]] = {}
        self._items: dict[str, QListWidgetItem] = {}
        self._active_list: QListWidget | None = None
        self._scanning = False
        self._inventory_preferences = preferences or {}
        self._inventory: InventoryDialog | None = None

        self.toggle = QToolButton()
        self.toggle.setText("System Build Manager")
        self.toggle.setCheckable(True)
        self.toggle.setAutoRaise(True)  # raised, macOS paints it light grey under the white text of its dark mode
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(self._arrow(visible))
        self.toggle.setChecked(visible)
        self.toggle.setAccessibleName("Show or hide the System Build Manager")

        self.content = QWidget()
        self.filter = QLineEdit()
        self.filter.setClearButtonEnabled(True)
        self.filter.setPlaceholderText("Filter installations by name, path or source…")
        self.filter.setAccessibleName("Filter registered installations")
        self.source_list = self._list("Source installations")
        self.packaged_list = self._list("Packaged releases")
        self.source_empty = QLabel("No source installations found.")
        self.packaged_empty = QLabel("No packaged releases found.")
        self.details = QLabel("Choose an installation to see its location and status.")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setAccessibleName("Selected installation details")

        self.add_root_button = QPushButton("Add folder…")
        self.install_archive_button = QPushButton("Install archive…")
        self.inventory_button = QPushButton("Inventory table…")
        self.rescan_button = QPushButton("Rescan nearby and added folders")
        self.cancel_button = QPushButton("Cancel scan")
        self.cancel_button.setVisible(False)
        self.use_a_button = QPushButton("Use for Copy A")
        self.use_b_button = QPushButton("Use for Copy B")
        self.open_button = QPushButton("Open folder")
        self.relink_button = QPushButton("Relink missing installation…")
        self.setup_button = QPushButton("Set up Python…")
        self.status = QLabel("Scanning is read-only. It never runs a discovered copy.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)

        self._build_ui(visible)

    def _build_ui(self, visible: bool) -> None:
        columns = QHBoxLayout()
        columns.addWidget(self._section("Source installations", self.source_list, self.source_empty), 1)
        columns.addWidget(self._section("Packaged releases", self.packaged_list, self.packaged_empty), 1)
        search = QHBoxLayout()
        search.addWidget(self.filter, 1)
        for button in (self.add_root_button, self.install_archive_button, self.inventory_button,
                       self.rescan_button, self.cancel_button):
            search.addWidget(button)
        actions = QHBoxLayout()
        for button in (self.use_a_button, self.use_b_button, self.open_button, self.relink_button, self.setup_button):
            actions.addWidget(button)
        actions.addStretch(1)
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addLayout(search)
        content_layout.addLayout(columns, 1)
        # Above the details, whose length depends on the row: a button must not move away when one is chosen.
        content_layout.addLayout(actions)
        content_layout.addWidget(self.details)
        content_layout.addWidget(self.status)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.content)
        self.content.setVisible(visible)

        self.toggle.toggled.connect(self._visibility_toggled)
        self.filter.textChanged.connect(self._apply_filter)
        self.source_list.currentItemChanged.connect(
            lambda item, _previous: self._list_selection_changed(self.source_list, item)
        )
        self.packaged_list.currentItemChanged.connect(
            lambda item, _previous: self._list_selection_changed(self.packaged_list, item)
        )
        self.source_list.itemActivated.connect(self._item_activated)
        self.packaged_list.itemActivated.connect(self._item_activated)
        self.source_list.enter_pressed.connect(self._item_activated)
        self.packaged_list.enter_pressed.connect(self._item_activated)
        self.add_root_button.clicked.connect(self.add_root_requested)
        self.install_archive_button.clicked.connect(self.install_archive_requested)
        self.inventory_button.clicked.connect(self._show_inventory)
        self.setup_button.clicked.connect(self._setup_selected)
        self.rescan_button.clicked.connect(self.rescan_requested)
        self.cancel_button.clicked.connect(self.cancel_requested)
        self.use_a_button.clicked.connect(lambda: self._assign(RELEASE))
        self.use_b_button.clicked.connect(lambda: self._assign(DEVELOPMENT))
        self.open_button.clicked.connect(self._open_selected)
        self.relink_button.clicked.connect(self._relink_selected)
        self._selection_changed()

    @staticmethod
    def _list(name: str) -> QListWidget:
        result = _InstallationList()
        result.setAccessibleName(name)
        result.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        result.setMinimumHeight(130)
        result.setUniformItemSizes(True)
        result.setAlternatingRowColors(True)
        return result

    @staticmethod
    def _section(title: str, contents: QWidget, empty: QLabel) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(title)
        heading.setStyleSheet("font-weight: 600;")
        layout.addWidget(heading)
        empty.setTextFormat(Qt.TextFormat.PlainText)
        empty.setStyleSheet("padding: 4px;")
        layout.addWidget(empty)
        layout.addWidget(contents, 1)
        return section

    @staticmethod
    def _arrow(visible: bool) -> Qt.ArrowType:
        """Where the manager goes: it opens above its button."""
        return Qt.ArrowType.DownArrow if visible else Qt.ArrowType.UpArrow

    def _visibility_toggled(self, visible: bool) -> None:
        self.content.setVisible(visible)
        self.toggle.setArrowType(self._arrow(visible))
        self.visibility_changed.emit(visible)

    def set_records(
        self,
        records: dict[str, RegisteredInstallation],
        inspections: dict[str, installs.Installation],
        assignments: dict[str, str],
    ) -> None:
        """Refresh both lists without changing the selected row or A/B assignments."""
        previous = self.selected_identifier()
        self._records = dict(records)
        self._inspections = dict(inspections)
        self._assignments = {
            identifier: tuple(slot for slot in (RELEASE, DEVELOPMENT) if assignments.get(slot) == identifier)
            for identifier in records
        }
        self._items.clear()
        for widget in (self.source_list, self.packaged_list):
            widget.blockSignals(True)
            widget.setUpdatesEnabled(False)
            widget.clear()
            widget.setUpdatesEnabled(True)
            widget.blockSignals(False)
        self._active_list = None
        ordered = sorted(
            records.values(), key=lambda record: (self._name(record).casefold(), record.location.casefold())
        )
        for record in ordered:
            widget = self.packaged_list if record.kind == installs.PACKAGED else self.source_list
            item = QListWidgetItem(f"{self._item_text(record)}\n{installs.short(Path(record.location))}")
            item.setData(_IDENTIFIER_ROLE, record.identifier)
            item.setToolTip(f"{self._item_text(record)}\n{record.location}")
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{self._item_text(record)}. {record.location}")
            widget.addItem(item)
            self._items[record.identifier] = item
        if previous in self._items:
            self._items[previous].setSelected(True)
            self._items[previous].listWidget().setCurrentItem(self._items[previous])
        self._apply_filter(self.filter.text())
        self._selection_changed()
        self._refresh_inventory()

    def _refresh_inventory(self) -> None:
        if self._inventory is not None:
            statuses = {identifier: self._status(record) for identifier, record in self._records.items()}
            self._inventory.set_records(self._records, statuses, self._assignments)

    def _show_inventory(self) -> None:
        if self._inventory is None:
            self._inventory = InventoryDialog(self._inventory_preferences, self)
            self._inventory.preferences_changed.connect(self._inventory_changed)
            self._inventory.action_requested.connect(self._inventory_action)
        self._inventory.set_scanning(self._scanning)
        self._refresh_inventory()
        self._inventory.show()
        self._inventory.raise_()
        self._inventory.activateWindow()

    def _inventory_changed(self, preferences: dict) -> None:
        self._inventory_preferences = preferences
        self.inventory_preferences_changed.emit(preferences)

    def _inventory_action(self, action: str, identifier: str) -> None:
        if identifier not in self._records:
            return
        item = self._items.get(identifier)
        if item is None:
            return
        if item.isHidden():
            self.filter.clear()
        widget = item.listWidget()
        if widget is None:
            return
        widget.setCurrentItem(item)
        self._list_selection_changed(widget, item)
        if action in (RELEASE, DEVELOPMENT):
            self.assign_requested.emit(action, identifier)
        elif action == "open":
            self.open_requested.emit(identifier)
        elif action == "relink":
            self.relink_requested.emit(identifier)
        elif action == "setup" and not self._scanning:
            self.setup_requested.emit(identifier)

    @staticmethod
    def _name(record: RegisteredInstallation) -> str:
        version = record.source_metadata.get("version", "")
        revision = record.source_metadata.get("revision", "")
        if record.alias:
            return record.alias
        if version:
            return f"{version} · {revision[:8]}" if revision else version
        return Path(record.location).name or record.location

    def _status(self, record: RegisteredInstallation) -> str:
        found = self._inspections.get(record.identifier)
        if found is None:
            return "Not checked"
        if found.kind == installs.UNKNOWN:
            message = " ".join(check.message for check in found.problems).casefold()
            return "Unavailable" if "folder is not there" in message or "cannot be read" in message else "Missing files"
        if any(check.code == "unsupported_platform" for check in found.checks):
            return "Unsupported platform"
        if not found.launchable:
            return "Broken environment" if found.kind == installs.SOURCE else "Needs attention"
        return "Ready"

    def _item_text(self, record: RegisteredInstallation) -> str:
        slots = self._assignments.get(record.identifier, ())
        assignment = f" · {', '.join('Copy A' if slot == RELEASE else 'Copy B' for slot in slots)}" if slots else ""
        kind = (
            "Source"
            if record.kind == installs.SOURCE
            else "Packaged"
            if record.kind == installs.PACKAGED
            else "Unknown type"
        )
        return f"{self._name(record)} · {kind} · {self._status(record)}{assignment}"

    def _apply_filter(self, value: str) -> None:
        needle = value.casefold().strip()
        for identifier, item in self._items.items():
            record = self._records[identifier]
            searchable = " ".join((item.text(), record.location, record.alias, record.kind)).casefold()
            item.setHidden(bool(needle and needle not in searchable))
        self._empty_state(self.source_list, self.source_empty, "source installations", needle)
        self._empty_state(self.packaged_list, self.packaged_empty, "packaged releases", needle)
        if self._active_list is not None:
            current = self._active_list.currentItem()
            if current is not None and current.isHidden():
                self._active_list.blockSignals(True)
                self._active_list.setCurrentItem(None)
                self._active_list.blockSignals(False)
                self._active_list = None
        self._selection_changed()

    @staticmethod
    def _empty_state(widget: QListWidget, label: QLabel, category: str, needle: str) -> None:
        visible = any(not widget.item(index).isHidden() for index in range(widget.count()))
        label.setVisible(not visible)
        if not visible:
            label.setText(f"No installations match “{needle}”." if needle else f"No {category} found.")

    def _list_selection_changed(self, widget: QListWidget, item: QListWidgetItem | None) -> None:
        if item is not None:
            self._active_list = widget
            other = self.packaged_list if widget is self.source_list else self.source_list
            other.blockSignals(True)
            other.setCurrentItem(None)
            other.blockSignals(False)
        elif widget is self._active_list:
            self._active_list = None
        self._selection_changed()

    def selected_identifier(self) -> str | None:
        item = self._active_list.currentItem() if self._active_list is not None else None
        if item is None or item.isHidden():
            return None
        identifier = item.data(_IDENTIFIER_ROLE)
        return identifier if isinstance(identifier, str) else None

    def _selection_changed(self, *_args: object) -> None:
        identifier = self.selected_identifier()
        record = self._records.get(identifier or "")
        status = self._status(record) if record is not None else ""
        self.use_a_button.setEnabled(record is not None)
        self.use_b_button.setEnabled(record is not None)
        self.open_button.setEnabled(status not in {"", "Unavailable", "Unsupported platform"})
        self.relink_button.setEnabled(status in {"Unavailable", "Missing files"})
        self.setup_button.setEnabled(record is not None and record.kind == installs.SOURCE and not self._scanning)
        if record is None:
            self.details.setText("Choose an installation to see its location and status.")
            return
        found = self._inspections.get(record.identifier)
        details = self._item_text(record)
        if found is not None:
            details += "\n" + "\n".join(f"{check.state}: {check.message}" for check in found.checks)
        next_step = {
            "Ready": "Ready to open; assign it to Copy A or Copy B when you want to use it.",
            "Unavailable": "The folder is unavailable. Use Relink missing installation… to find its new location.",
            "Not checked": "Rescan nearby and added folders to inspect this installation.",
            "Broken environment": "Create or repair its Python environment, or choose another Python.",
            "Unsupported platform": "Download a build for this operating system from the releases.",
            "Missing files": "No FPDB application files were found here. Relink it or choose another folder.",
            "Needs attention": "Review the checks below and follow the repair instruction shown there.",
        }.get(status, "Review the checks below.")
        self.details.setText(f"{details}\nNext step: {next_step}\nLocation: {record.location}")

    def _assign(self, slot: str) -> None:
        identifier = self.selected_identifier()
        if identifier is not None:
            self.assign_requested.emit(slot, identifier)

    def _setup_selected(self) -> None:
        identifier = self.selected_identifier()
        if identifier is not None:
            self.setup_requested.emit(identifier)

    def _open_selected(self) -> None:
        identifier = self.selected_identifier()
        if identifier is not None:
            self.open_requested.emit(identifier)

    def _relink_selected(self) -> None:
        identifier = self.selected_identifier()
        if identifier is not None:
            self.relink_requested.emit(identifier)

    def _item_activated(self, item: QListWidgetItem) -> None:
        identifier = item.data(_IDENTIFIER_ROLE)
        if isinstance(identifier, str):
            self.activated.emit(identifier)

    def set_scanning(self, scanning: bool, message: str) -> None:
        self._scanning = scanning
        if self._inventory is not None:
            self._inventory.set_scanning(scanning)
        self.status.setText(message)
        self.rescan_button.setEnabled(not scanning)
        self.add_root_button.setEnabled(not scanning)
        self.install_archive_button.setEnabled(not scanning)
        record = self._records.get(self.selected_identifier() or "")
        self.setup_button.setEnabled(not scanning and record is not None and record.kind == installs.SOURCE)
        self.cancel_button.setVisible(scanning)
