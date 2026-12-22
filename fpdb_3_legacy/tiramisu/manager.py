"""The local build inventory inside Tiramisu (#1471).

This widget only displays records and emits explicit user choices. It never
inspects, launches or changes a selected installation by itself.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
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
from fpdb_3_legacy.tiramisu.settings import DEVELOPMENT, RELEASE, RegisteredInstallation

_IDENTIFIER_ROLE = Qt.ItemDataRole.UserRole


class _InstallationList(QListWidget):
    """List where Enter previews the selected target without activating a launch action."""

    enter_pressed = Signal(object)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API  # pylint: disable=invalid-name
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self.currentItem()
            if item is not None:
                self.enter_pressed.emit(item)
            event.accept()
            return
        super().keyPressEvent(event)


class BuildManager(QWidget):  # pylint: disable=too-many-instance-attributes
    """Filter and explicitly act on the known source and packaged copies."""

    add_root_requested = Signal()
    rescan_requested = Signal()
    cancel_requested = Signal()
    assign_requested = Signal(str, str)
    open_requested = Signal(str)
    relink_requested = Signal(str)
    activated = Signal(str)
    visibility_changed = Signal(bool)

    def __init__(self, visible: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._records: dict[str, RegisteredInstallation] = {}
        self._inspections: dict[str, installs.Installation] = {}
        self._assignments: dict[str, tuple[str, ...]] = {}
        self._items: dict[str, QListWidgetItem] = {}

        self.toggle = QToolButton()
        self.toggle.setText("System Build Manager")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if visible else Qt.ArrowType.RightArrow)
        self.toggle.setChecked(visible)
        self.toggle.setAccessibleName("Show or hide the System Build Manager")

        self.content = QWidget()
        self.filter = QLineEdit()
        self.filter.setClearButtonEnabled(True)
        self.filter.setPlaceholderText("Filter installations by name, path or source…")
        self.filter.setAccessibleName("Filter registered installations")
        self.source_list = self._list("Source installations")
        self.packaged_list = self._list("Packaged releases")
        self.details = QLabel("Choose an installation to see its location and status.")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setAccessibleName("Selected installation details")

        self.add_root_button = QPushButton("Add folder…")
        self.rescan_button = QPushButton("Rescan nearby and added folders")
        self.cancel_button = QPushButton("Cancel scan")
        self.cancel_button.setVisible(False)
        self.use_a_button = QPushButton("Use for Copy A")
        self.use_b_button = QPushButton("Use for Copy B")
        self.open_button = QPushButton("Open folder")
        self.relink_button = QPushButton("Relink missing installation…")
        self.status = QLabel("Scanning is read-only. It never runs a discovered copy.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)

        self._build_ui(visible)

    def _build_ui(self, visible: bool) -> None:
        columns = QHBoxLayout()
        columns.addWidget(self._section("Source installations", self.source_list), 1)
        columns.addWidget(self._section("Packaged releases", self.packaged_list), 1)
        actions = QHBoxLayout()
        for button in (
            self.add_root_button,
            self.rescan_button,
            self.cancel_button,
            self.use_a_button,
            self.use_b_button,
            self.open_button,
            self.relink_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)
        content_layout = QVBoxLayout(self.content)
        content_layout.addWidget(self.filter)
        content_layout.addLayout(columns)
        content_layout.addWidget(self.details)
        content_layout.addLayout(actions)
        content_layout.addWidget(self.status)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.toggle)
        layout.addWidget(self.content)
        self.content.setVisible(visible)

        self.toggle.toggled.connect(self._visibility_toggled)
        self.filter.textChanged.connect(self._apply_filter)
        self.source_list.currentItemChanged.connect(self._selection_changed)
        self.packaged_list.currentItemChanged.connect(self._selection_changed)
        self.source_list.itemActivated.connect(self._item_activated)
        self.packaged_list.itemActivated.connect(self._item_activated)
        self.source_list.enter_pressed.connect(self._item_activated)
        self.packaged_list.enter_pressed.connect(self._item_activated)
        self.add_root_button.clicked.connect(self.add_root_requested)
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
    def _section(title: str, contents: QWidget) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(title)
        heading.setStyleSheet("font-weight: 600;")
        layout.addWidget(heading)
        layout.addWidget(contents, 1)
        return section

    def _visibility_toggled(self, visible: bool) -> None:
        self.content.setVisible(visible)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if visible else Qt.ArrowType.RightArrow)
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
            widget.clear()
            widget.blockSignals(False)
        ordered = sorted(
            records.values(), key=lambda record: (self._name(record).casefold(), record.location.casefold())
        )
        for record in ordered:
            widget = self.packaged_list if record.kind == installs.PACKAGED else self.source_list
            item = QListWidgetItem(self._item_text(record))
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
        if not Path(record.location).is_dir():
            return "Unavailable"
        found = self._inspections.get(record.identifier)
        if found is None:
            return "Not checked"
        if not found.launchable:
            return "Needs attention"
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
        self._selection_changed()

    def selected_identifier(self) -> str | None:
        for widget in (self.source_list, self.packaged_list):
            item = widget.currentItem()
            if item is not None:
                identifier = item.data(_IDENTIFIER_ROLE)
                return identifier if isinstance(identifier, str) else None
        return None

    def _selection_changed(self, *_args: object) -> None:
        identifier = self.selected_identifier()
        record = self._records.get(identifier or "")
        enabled = record is not None
        self.use_a_button.setEnabled(enabled)
        self.use_b_button.setEnabled(enabled)
        self.open_button.setEnabled(enabled and Path(record.location).is_dir())
        self.relink_button.setEnabled(enabled and self._status(record) == "Unavailable")
        if record is None:
            self.details.setText("Choose an installation to see its location and status.")
            return
        found = self._inspections.get(record.identifier)
        details = self._item_text(record)
        if found is not None:
            details += "\n" + "\n".join(f"{check.state}: {check.message}" for check in found.checks)
        self.details.setText(f"{details}\nLocation: {record.location}")

    def _assign(self, slot: str) -> None:
        identifier = self.selected_identifier()
        if identifier is not None:
            self.assign_requested.emit(slot, identifier)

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
        self.status.setText(message)
        self.rescan_button.setEnabled(not scanning)
        self.add_root_button.setEnabled(not scanning)
        self.cancel_button.setVisible(scanning)
