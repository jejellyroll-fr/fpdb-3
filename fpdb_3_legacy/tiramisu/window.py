"""The launcher's window: two copies of fpdb, the data each would use, and one click (#1360).

It decides nothing itself. Reading folders runs on a worker thread, because git and a
slow disk can take seconds, and comes back through a signal: widgets are touched only
here, on the window's own thread.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.tiramisu import env_setup, installs, launch, profiles, report, updates
from fpdb_3_legacy.tiramisu import settings as store
from fpdb_3_legacy.tiramisu.archive_dialog import ArchiveDialog, ArchiveKey
from fpdb_3_legacy.tiramisu.installs import short
from fpdb_3_legacy.tiramisu.manager import BuildManager
from fpdb_3_legacy.tiramisu.settings import DEVELOPMENT, RELEASE, SLOTS
from fpdb_3_legacy.tiramisu.setup_dialog import SetupDialog
from fpdb_3_legacy.tiramisu.workshop import WORKSHOP
from fpdb_3_legacy.tiramisu.workshop_window import WorkshopDialog

TITLES = {RELEASE: "Copy A", DEVELOPMENT: "Copy B"}
KINDS = {RELEASE: installs.PACKAGED, DEVELOPMENT: installs.SOURCE}
MARKS = {installs.OK: "✓", installs.PROBLEM: "✗", installs.UNSURE: "?"}
STATES = {
    launch.STARTING: "Opening…",
    launch.RUNNING: "Open",
    launch.CLOSED: "Closed",
    launch.FAILED: "Ended with an error",
}
_POLL_MILLISECONDS = 1000


class _BuildChangedError(launch.LaunchRefusedError):
    def __init__(self, slot: str, installation: installs.Installation) -> None:
        super().__init__([f"{TITLES[slot]} changed since it was checked. Check the folders before opening it."])
        self.slot = slot
        self.installation = installation


class _Signals(QObject):
    done = Signal(object, object)  # (callback, result)


class _Job(QRunnable):
    """One slow read. Whatever it returns or raises is handed to the window's thread."""

    def __init__(self, work: Callable[[], Any], callback: Callable[[Any], None], signals: _Signals) -> None:
        super().__init__()
        self._work, self._callback, self._signals = work, callback, signals

    def run(self) -> None:
        try:
            result = self._work()
        except Exception as exc:  # noqa: BLE001 - shown by the callback; a worker has nobody to raise to
            result = exc
        self._signals.done.emit(self._callback, result)


def nearby_folders() -> list[Path]:
    """Where a first start looks: beside the launcher, and no further."""
    if getattr(sys, "frozen", False):
        program = Path(sys.executable).resolve()
        bundle = next((folder for folder in program.parents if folder.suffix == ".app"), None)
        own = (bundle or program).parent
    else:
        own = Path(__file__).resolve().parents[2]
    return [own, own.parent]


def _source_metadata(copy: installs.Installation) -> dict[str, str]:
    """Keep build provenance useful for identifying copies, without retaining local paths."""
    if copy.kind == installs.UNKNOWN:
        return {}
    return {
        "version": copy.identity.version,
        "channel": copy.identity.channel,
        "revision": copy.revision,  # empty rather than absent, so that an older one is not kept
        "git_checkout": str(copy.git_checkout).lower(),
    }


def _registered_inspection(copy: installs.Installation, interpreter: str | None) -> installs.Installation:
    """Use a registered build's chosen Python when inspecting nearby discoveries."""
    if not interpreter:
        return copy
    return installs.inspect(copy.root, interpreter) or installs.missing(copy.root)


@dataclass(frozen=True)
class FolderCheckResult:
    """The selected slots to display and every nearby copy to remember."""

    selected: dict[str, installs.Installation]
    discovered: tuple[installs.Installation, ...]


@dataclass(frozen=True)
class ManagerScanResult:
    """A bounded, read-only inventory scan; cancelled scans never publish partial results."""

    discovered: tuple[installs.Installation, ...] = ()
    cancelled: bool = False
    registered: tuple[tuple[store.RegisteredInstallation, installs.Installation], ...] = ()


_MAX_MANAGER_ROOTS = 64


class CopyPanel(QGroupBox):  # pylint: disable=too-many-instance-attributes  # the widgets it fills
    """One copy: what it is, what is wrong with it, which data it will use."""

    def __init__(self, slot: str) -> None:
        super().__init__(TITLES[slot])
        self.slot = slot
        self.installation: installs.Installation | None = None

        self.build_label = QLabel()
        self.build_label.setStyleSheet("font-weight: 600;")
        self.path_label = self._text()
        self.runtime_label = self._text()
        self.checks_label = self._text()
        self.data_label = self._text()
        self.state_label = self._text()
        self.installation_choice = QComboBox()
        self.installation_choice.setAccessibleName(f"Installation for {TITLES[slot]}")
        self.installation_choice.setToolTip("Choose any registered FPDB installation for this comparison slot.")
        self.normal_data = QRadioButton("My normal fpdb data")
        self.test_profile = QRadioButton("A test profile, apart from my data")
        self.choose_button = QPushButton("Choose the folder…")
        self.python_button = QPushButton("Choose its Python…")
        self.python_button.setVisible(False)
        self.find_button = QPushButton("Find where it went…")
        self.open_button = QPushButton(f"Open {TITLES[slot]}")

        buttons = QHBoxLayout()
        for button in (self.choose_button, self.python_button, self.find_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        for widget in (
            self.installation_choice,
            self.build_label,
            self.path_label,
            self.runtime_label,
            self.checks_label,
        ):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        for widget in (self.normal_data, self.test_profile, self.data_label, self.open_button, self.state_label):
            layout.addWidget(widget)
        layout.addStretch(1)
        self.show_installation(None)

    def show_installations(self, records: dict[str, store.RegisteredInstallation], selected: str | None) -> None:
        """Offer every known build while keeping this slot's selected registry record."""
        self.installation_choice.blockSignals(True)
        self.installation_choice.clear()
        for identifier, record in sorted(
            records.items(), key=lambda item: (item[1].alias.casefold(), item[1].location.casefold())
        ):
            title = record.alias or Path(record.location).name or record.location
            kind = record.kind.capitalize()
            self.installation_choice.addItem(f"{title} · {kind}", identifier)
            self.installation_choice.setItemData(
                self.installation_choice.count() - 1, record.location, Qt.ItemDataRole.ToolTipRole
            )
        index = self.installation_choice.findData(selected)
        self.installation_choice.setCurrentIndex(index)
        self.installation_choice.blockSignals(False)
        self.installation_choice.setEnabled(self.installation_choice.count() > 0)

    @staticmethod
    def _text() -> QLabel:
        label = QLabel()
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)  # a folder's name is not markup
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def show_installation(self, found: installs.Installation | None) -> None:
        self.installation = found
        gone = found is not None and found.kind == installs.UNKNOWN
        self.find_button.setVisible(gone)
        self.python_button.setVisible(found is not None and found.kind == installs.SOURCE)
        if found is None:
            self.build_label.setText("Not chosen yet")
            self.path_label.setText("")
            self.runtime_label.setText("")
            self.checks_label.setText("Choose the folder that holds this copy of fpdb.")
            return
        self.build_label.setText("Not found" if gone else found.label)
        self.path_label.setText(short(found.root))
        if found.kind == installs.SOURCE and found.interpreter is not None:
            self.runtime_label.setText(f"Python: {short(found.interpreter)}")
        elif found.kind == installs.PACKAGED:
            self.runtime_label.setText(f"Bundled application: {short(found.entry)}")
        else:
            self.runtime_label.setText("Interpreter: not known")
        self.checks_label.setText(
            "\n".join(
                f"{MARKS[check.state]} {check.message} {check.repair}".rstrip()
                for check in sorted(found.checks, key=lambda check: check.state == installs.OK)
            )
        )

    def wants_profile(self) -> bool:
        return self.test_profile.isChecked()


class ReportDialog(QDialog):
    """The support report, to read before it is copied or saved. Nothing is sent."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Report for support")
        self.text = QPlainTextEdit(text)
        self.text.setReadOnly(True)
        self.copy_button = QPushButton("Copy")
        self.save_button = QPushButton("Save…")
        close_button = QPushButton("Close")
        self.copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        self.save_button.clicked.connect(self._save)
        close_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        for button in (self.copy_button, self.save_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text)
        layout.addLayout(buttons)
        self.resize(620, 480)

    def _save(self) -> None:
        name, _filter = QFileDialog.getSaveFileName(self, "Save the report", "tiramisu-report.txt", "Text (*.txt)")
        if name:
            try:
                Path(name).write_text(self.text.toPlainText(), encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "Save the report", f"It could not be saved: {exc.strerror}.")


class LauncherWindow(QWidget):  # pylint: disable=too-many-instance-attributes  # the widgets it fills
    """Choose a copy, see what it would touch, open it."""

    def __init__(self, settings: store.Settings | None = None, starter: launch.Starter | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Tiramisu, a launcher for fpdb")
        self.settings = settings if settings is not None else store.load()
        self.starter = starter or launch.Starter()
        self._pool = QThreadPool(self)
        self._signals = _Signals(self)
        self._signals.done.connect(lambda callback, result: callback(result))
        self._folder_check_generation = 0
        self._selection_generation = dict.fromkeys(SLOTS, 0)
        self._manager_scan_generation = 0
        self._manager_cancel: Event | None = None
        self._manager_relink_cancel: Event | None = None
        self._manager_inspections: dict[str, installs.Installation] = {}
        self._dismissed_archives: set[ArchiveKey] = set(self.settings.dismissed_archives)
        self._setup_pending = False
        self._preparing: set[str] = set()  # the slots whose launch is being checked on the worker thread
        self._data_notice = ""

        self.panels = {slot: CopyPanel(slot) for slot in SLOTS}
        for slot, panel in self.panels.items():
            panel.show_installations(self.settings.installations, self.settings.selections.get(slot))
        self.both_button = QPushButton("Open both, each in its own test profile")
        self.both_label = CopyPanel._text()
        self.check_button = QPushButton("Check the folders")
        self.check_on_start = QCheckBox("Check the folders when the launcher opens")
        self.check_on_start.setChecked(self.settings.check_on_start)
        self.reset_button = QPushButton("Empty the test profiles…")
        self.report_button = QPushButton("Report for support…")
        self.workshop_button = QPushButton("Table skin workshop…")
        self._workshop: WorkshopDialog | None = None
        self.updates_button = QPushButton("Look for new versions")
        self.updates_on_start = QCheckBox("Look when the launcher opens")
        self.updates_on_start.setChecked(self.settings.updates_on_start)
        asked = "Asks GitHub for the latest release and the tip of development. Nothing about your copies is sent."
        for widget in (self.updates_button, self.updates_on_start):
            widget.setToolTip(asked)
        self.releases_button = QPushButton("Releases page")
        self.development_button = QPushButton("Development page")
        self.updates_label = CopyPanel._text()
        self.upstream = updates.load()
        self._asked = False
        self._comparison_generation = 0
        self.quit_button = QPushButton("Close")
        self.message = CopyPanel._text()
        self.manager = BuildManager(self.settings.manager_visible, preferences=self.settings.inventory_preferences)
        self.manager.set_records(self.settings.installations, self._manager_inspections, self.settings.selections)
        self._lay_out()
        # Before the signals: the first panel restored would save the choices without the second.
        self._restore_data_choices()
        self._connect()
        self._watch_copies()
        self.open_folders()
        if self.settings.updates_on_start:
            self.look_for_updates(automatic=True)

    # -- building --------------------------------------------------------------------------------------------------

    def _restore_data_choices(self) -> None:
        for slot, panel in self.panels.items():
            chosen = panel.test_profile if slot in self.settings.test_profiles else panel.normal_data
            chosen.setChecked(True)
            self._show_data(panel)

    def _watch_copies(self) -> None:
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MILLISECONDS)
        self._timer.timeout.connect(self.refresh_states)
        self._timer.start()

    def _lay_out(self) -> None:
        inner = QWidget()
        self.page = QVBoxLayout(inner)
        self.page.setContentsMargins(0, 0, 0, 0)
        copies = QHBoxLayout()
        for panel in self.panels.values():
            copies.addWidget(panel, 1)
        self.page.addLayout(copies)
        self.page.addWidget(self.manager)
        self._share_height(self.settings.manager_visible)
        # A long path or a long repair takes the lines it needs, and so does the open manager:
        # the page scrolls before a panel is squeezed or cut.
        self.scroll = QScrollArea()
        self.scroll.setWidget(inner)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        tools = QHBoxLayout()
        self.tools = tools
        for widget in (self.check_button, self.check_on_start, self.reset_button):
            tools.addWidget(widget)
        news = QHBoxLayout()
        for widget in (self.updates_button, self.updates_on_start, self.releases_button, self.development_button):
            news.addWidget(widget)
        news.addStretch(1)
        tools.addStretch(1)
        last = QHBoxLayout()
        last.addWidget(self.workshop_button)
        last.addWidget(self.report_button)
        last.addStretch(1)
        last.addWidget(self.quit_button)
        self.body = QVBoxLayout(self)
        self.body.addWidget(self.scroll, 1)
        self.body.addWidget(self.manager.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        for widget in (self.both_button, self.both_label, self.message):
            self.body.addWidget(widget)
        self.body.addWidget(self.updates_label)
        self.body.addLayout(news)
        self.body.addLayout(tools)
        self.body.addLayout(last)
        self.resize(920, 700)

    def _connect(self) -> None:
        for slot, panel in self.panels.items():
            panel.choose_button.clicked.connect(lambda _=False, slot=slot: self._choose_folder(slot))
            panel.installation_choice.currentIndexChanged.connect(
                lambda _index, slot=slot: self._installation_changed(slot)
            )
            panel.python_button.clicked.connect(lambda _=False, slot=slot: self._choose_python(slot))
            panel.find_button.clicked.connect(lambda _=False, slot=slot: self._find_moved(slot))
            panel.open_button.clicked.connect(lambda _=False, slot=slot: self.open_one(slot))
            panel.test_profile.toggled.connect(lambda _=False, slot=slot: self._data_changed(slot))
        self.both_button.clicked.connect(self.open_both)
        self.check_button.clicked.connect(self._check_clicked)
        self.check_on_start.toggled.connect(lambda on: self._remember(check_on_start=on))
        self.reset_button.clicked.connect(self._reset_profiles)
        self.report_button.clicked.connect(self.show_report)
        self.workshop_button.clicked.connect(self.open_workshop)
        self.updates_button.clicked.connect(self.look_for_updates)
        self.updates_on_start.toggled.connect(lambda on: self._remember(updates_on_start=on))
        self.releases_button.clicked.connect(lambda: self._browse(self.upstream.release_page))
        self.development_button.clicked.connect(lambda: self._browse(updates.DEVELOPMENT_PAGE))
        self.quit_button.clicked.connect(self.close)
        self.manager.visibility_changed.connect(self._manager_visibility_changed)
        self.manager.add_root_requested.connect(self._add_manager_root)
        self.manager.install_archive_requested.connect(self._install_manager_archive)
        self.manager.inventory_preferences_changed.connect(lambda preferences: self._remember(inventory_preferences=preferences))
        self.manager.setup_requested.connect(self._setup_manager_installation)
        self.manager.rescan_requested.connect(self._rescan_manager)
        self.manager.cancel_requested.connect(self._cancel_manager_scan)
        self.manager.assign_requested.connect(self._assign_manager_installation)
        self.manager.open_requested.connect(self._open_manager_folder)
        self.manager.relink_requested.connect(self._relink_manager_installation)
        self.manager.activated.connect(self._show_manager_target)
        # The numbers of the original launcher's menu, for the hands that know them.
        self._shortcuts = [QShortcut(QKeySequence(key), self, action) for key, action in self.shortcuts().items()]

    def shortcuts(self) -> dict[str, Callable[[], Any]]:
        return {
            "1": self.panels[RELEASE].open_button.click,
            "2": self.panels[DEVELOPMENT].open_button.click,
            "3": self.both_button.click,
            "4": self.check_button.click,
            "5": self.check_on_start.toggle,
            "6": self.updates_button.click,
            "7": self.updates_on_start.toggle,
            "8": self.close,
            "Esc": self.close,
        }

    # -- the copies ------------------------------------------------------------------------------------------------

    def _run(self, work: Callable[[], Any], callback: Callable[[Any], None]) -> None:
        self._pool.start(_Job(work, callback, self._signals))

    def open_folders(self) -> None:
        """What the window shows first: the saved folders, else what lies beside the launcher."""
        if self.settings.check_on_start:
            self.check_folders()
        else:
            for slot, folder in self.settings.folders.items():
                self.panels[slot].build_label.setText("Not checked")
                self.panels[slot].path_label.setText(short(Path(folder)))
                self.panels[slot].checks_label.setText("Use “Check the folders” before opening it.")
            self.refresh_states()

    def _check_clicked(self) -> None:
        self.check_folders()

    def check_folders(self, changed: Iterable[str] = SLOTS) -> None:
        """Read the folders again. A launch being prepared for a ``changed`` slot is dropped."""
        for slot in changed:
            self._selection_generation[slot] += 1
        self._folder_check_generation += 1
        generation = self._folder_check_generation
        self.check_button.setEnabled(False)
        self.message.setText("Reading the folders…")
        folders, pythons = dict(self.settings.folders), dict(self.settings.interpreters)
        known_installations = store.Settings(installations=dict(self.settings.installations))

        def read() -> FolderCheckResult:
            found = {}
            for slot, folder in folders.items():
                selected = installs.inspect(folder, pythons.get(slot)) or installs.missing(folder)
                known = known_installations.find(selected.root)
                saved_interpreter = pythons.get(slot, "") or (known.interpreter if known else "")
                if saved_interpreter and not pythons.get(slot):
                    selected = installs.inspect(selected.root, saved_interpreter) or selected
                found[slot] = selected
            nearby = installs.discover(nearby_folders())
            inspected_nearby = []
            for copy in nearby:
                known = known_installations.find(copy.root)
                inspected_nearby.append(_registered_inspection(copy, known.interpreter if known is not None else None))
            if len(found) < len(SLOTS):
                for slot in SLOTS:
                    match = next((copy for copy in inspected_nearby if copy.kind == KINDS[slot]), None)
                    if slot not in found and match is not None:
                        found[slot] = match
            return FolderCheckResult(found, tuple(inspected_nearby))

        self._run(read, lambda found: self._folders_read(found, generation))

    def _folders_read(
        self, result: FolderCheckResult | dict[str, installs.Installation] | Exception, generation: int
    ) -> None:
        if generation != self._folder_check_generation:
            return
        self.check_button.setEnabled(True)
        if isinstance(result, Exception):
            self.message.setText(f"The folders could not be read: {type(result).__name__}.")
            return
        if isinstance(result, FolderCheckResult):
            found = result.selected
            discovered = result.discovered
        else:
            # Kept for callers that supply a completed scan directly (including Qt tests).
            found = result
            discovered = tuple(result.values())
        for slot, now in found.items():
            self._protect_replaced(slot, now)
        self.message.setText(self._take_data_notice())
        inspections = dict(self._manager_inspections)
        for copy in discovered:
            known = self.settings.find(copy.root)
            record = self.settings.register(
                copy.root,
                kind=copy.kind,
                interpreter=None if known is not None else copy.interpreter,
                source_metadata=_source_metadata(copy),
            )
            inspections[record.identifier] = copy
        for slot in tuple(self.settings.folders):
            selected = found.get(slot)
            if selected is not None:
                selected, interpreter = self._restore_selected_interpreter(slot, selected)
                found[slot] = selected
                # inspect() may resolve a selected archive's outer folder to a copy
                # nested inside it. Persist the actual root so discovery and selection
                # merge into one stable registry entry.
                self.settings.folders[slot] = str(selected.root)
                if interpreter:
                    self.settings.interpreters[slot] = interpreter
                record = self.settings.register(
                    selected.root,
                    kind=selected.kind,
                    interpreter=interpreter or None,
                    source_metadata=_source_metadata(selected),
                    slot=slot,
                )
                inspections[record.identifier] = selected
        try:
            store.save(self.settings)
        except OSError as exc:
            self.message.setText(f"The launcher's settings could not be saved: {exc.strerror or str(exc)}.")
        self._manager_inspections = {
            identifier: installation
            for identifier, installation in inspections.items()
            if identifier in self.settings.installations
        }
        self._refresh_manager()
        self._show_found(found)
        self._compare_with_upstream()

    def _protect_replaced(self, slot: str, now: installs.Installation) -> None:
        """Leave the user's data when a read finds another build where nobody chose one.

        A side that was never chosen follows what lies beside the launcher, and a folder can be
        given a build of another kind or channel. A release upgraded in place, or a checkout with
        new commits, is still the installation the user chose their data for.
        """
        shown, known = self.panels[slot].installation, self.settings.find(now.root)
        moved = shown is not None and shown.root.resolve() != now.root.resolve()
        channel = now.identity.channel
        # The registry outlives the window; what is shown outlives a record the other side has refreshed.
        before = []
        if known is not None:
            before.append((known.kind, known.source_metadata.get("channel", channel)))
        if shown is not None:
            before.append((shown.kind, shown.identity.channel))
        swapped = now.kind != installs.UNKNOWN and any(
            kind != installs.UNKNOWN and (kind, was) != (now.kind, channel) for kind, was in before
        )
        if moved or swapped:
            self._leave_normal_data(slot)

    def _protect_users(self, now: installs.Installation) -> None:
        """Before the record of a folder is refreshed: both sides may use it, and compare with it."""
        root = now.root.resolve()
        for slot, panel in self.panels.items():
            shown, folder = panel.installation, self.settings.folders.get(slot)
            uses = {path.resolve() for path in (shown and shown.root, folder and Path(folder)) if path}
            if root in uses:
                self._protect_replaced(slot, now)

    def _show_found(self, found: dict[str, installs.Installation]) -> None:
        for slot, panel in self.panels.items():
            if found.get(slot) != panel.installation:
                self._selection_generation[slot] += 1  # a launch prepared from what was shown before is stale
            panel.show_installation(found.get(slot))
            panel.show_installations(self.settings.installations, self.settings.selections.get(slot))
        self.refresh_states()

    def _refresh_manager(self) -> None:
        self.manager.set_records(self.settings.installations, self._manager_inspections, self.settings.selections)

    def _share_height(self, manager_visible: bool) -> None:
        """The height to spare goes to the lists of the open manager, else to the panels."""
        self.manager.setVisible(manager_visible)  # hidden, it leaves no empty line under the panels
        self.page.setStretch(0, 0 if manager_visible else 1)
        self.page.setStretch(1, 1 if manager_visible else 0)

    def _manager_visibility_changed(self, visible: bool) -> None:
        self._remember(manager_visible=visible)
        self._share_height(visible)
        if visible:
            # It opens below the panels, maybe out of sight: give the page its new height, then go there.
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
            self.scroll.ensureWidgetVisible(self.manager, 0, 0)

    def _manager_roots(self) -> list[Path]:
        """Beside the launcher, then the folders the user added (at most 64), and nowhere else."""
        candidates = [*nearby_folders(), *(Path(folder) for folder in self.settings.manager_roots)]
        roots: list[Path] = []
        seen: set[str] = set()
        for folder in candidates:
            path = Path(folder).expanduser().absolute()
            key = os.path.normcase(os.path.realpath(path))
            if key not in seen:
                seen.add(key)
                roots.append(path)
        return roots

    def _add_manager_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder to scan for FPDB installations", str(Path.home()))
        if not folder:
            return
        path = str(Path(folder).expanduser().absolute())
        key = os.path.normcase(os.path.realpath(path))
        if any(
            os.path.normcase(os.path.realpath(Path(saved).expanduser().absolute())) == key
            for saved in self.settings.manager_roots
        ):
            self.manager.status.setText("That folder is already in the scan list.")
            return
        if len(self.settings.manager_roots) >= _MAX_MANAGER_ROOTS:
            self.manager.status.setText(f"The scan list is limited to {_MAX_MANAGER_ROOTS} added folders.")
            return
        self._remember(manager_roots=[*self.settings.manager_roots, path])
        self._rescan_manager()

    def _install_manager_archive(self) -> None:
        dialog = ArchiveDialog(self._register_archive, self._dismissed_archives, self, self._dismiss_archive)
        dialog.exec()

    def _dismiss_archive(self, key: ArchiveKey) -> None:
        recent = [item for item in self.settings.dismissed_archives if item != key]
        self._remember(dismissed_archives=[*recent[-1999:], key])
        self._dismissed_archives.clear()
        self._dismissed_archives.update(self.settings.dismissed_archives)

    def _register_archive(self, path: Path, kind: str) -> None:
        """Save exactly the verified installation without changing either launch slot."""
        draft = deepcopy(self.settings)
        record = draft.register(path, kind=kind)
        store.save(draft)
        self.settings.installations = draft.installations
        self._refresh_manager()
        self.manager.status.setText(f"Registered {path}. No copy was selected or launched.")

        def inspected(result: Any) -> None:
            if isinstance(result, installs.Installation) and record.identifier in self.settings.installations:
                self._manager_inspections[record.identifier] = result
                self._refresh_manager()

        self._run(lambda: installs.inspect(path), inspected)

    def _setup_manager_installation(self, identifier: str) -> None:
        record = self.settings.installations.get(identifier)
        if self._setup_pending or record is None or record.kind != installs.SOURCE:
            return
        root = Path(record.location)
        if installs.layout_kind(root) != installs.SOURCE:
            self.manager.status.setText("This source installation is no longer available.")
            return
        if env_setup.needs_recovery(root):
            self._recover_manager_setup(identifier, root)
            return
        initial = record.interpreter or ("" if getattr(sys, "frozen", False) else sys.executable)
        python, _ = QFileDialog.getOpenFileName(self, "Choose a Python outside the target .venv", initial)
        if not python:
            return
        self._setup_pending = True
        self.manager.status.setText("Reviewing the selected source and tools…")

        def prepare():
            if env_setup.target_running(root.resolve()):
                raise env_setup.SetupError("Close the selected source before setup.")
            return env_setup.plan_setup(root, python)

        def prepared(result) -> None:
            self._setup_pending = False
            if isinstance(result, Exception):
                self.manager.status.setText(f"Setup could not be prepared. {result}")
            elif self._setup_selected(identifier, record.location):
                self._setup_pending = True
                try:
                    SetupDialog(result, lambda: self._setup_selected(identifier, record.location), self).exec()
                finally:
                    self._setup_pending = False
                self._refresh_setup_installation(identifier, root)

        self._run(prepare, prepared)

    def _setup_selected(self, identifier: str, location: str) -> bool:
        current = self.settings.installations.get(identifier)
        return current is not None and current.location == location and self.manager.selected_identifier() == identifier

    def _recover_manager_setup(self, identifier: str, root: Path) -> None:
        answer = QMessageBox.question(
            self, "Recover interrupted setup",
            "Restore the previous environment or finish cleanup of a verified one? "
            "A partial .venv may be removed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._setup_pending = True
        self.manager.status.setText("Recovering the interrupted environment…")

        def recovered(result) -> None:
            self._setup_pending = False
            self.manager.status.setText(f"Recovery failed. {result}" if isinstance(result, Exception)
                                        else "Recovery finished. Review setup again if needed.")
            self._refresh_setup_installation(identifier, root)

        self._run(lambda: env_setup.recover_setup(root, confirmed=True), recovered)

    def _refresh_setup_installation(self, identifier: str, root: Path) -> None:
        def refreshed(result) -> None:
            record = self.settings.installations.get(identifier)
            if record and Path(record.location) == root and isinstance(result, installs.Installation):
                self._manager_inspections[identifier] = result
                self._refresh_manager()
                for slot, panel in self.panels.items():
                    if self.settings.selections.get(slot) == identifier:
                        self._selection_generation[slot] += 1
                        panel.show_installation(result)
                self.refresh_states()

        record = self.settings.installations.get(identifier)
        interpreter = record.interpreter if record else None
        self._run(lambda: _registered_inspection(installs.inspect(root) or installs.missing(root), interpreter), refreshed)

    def _rescan_manager(self) -> None:
        if self._manager_cancel is not None or self._manager_relink_cancel is not None:
            self.manager.status.setText("A folder scan is already running.")
            return
        roots = self._manager_roots()
        known_records = tuple(self.settings.installations.values())
        cancel = Event()
        self._manager_cancel = cancel
        self._manager_scan_generation += 1
        generation = self._manager_scan_generation
        self.manager.set_scanning(True, "Scanning nearby and added folders. No discovered code is run.")

        def scan() -> ManagerScanResult:
            discovered: dict[str, installs.Installation] = {}
            for root in roots:
                if cancel.is_set():
                    return ManagerScanResult(cancelled=True)
                for found in installs.discover((root,), cancelled=cancel.is_set):
                    key = os.path.normcase(os.path.realpath(found.root))
                    discovered.setdefault(key, found)
            registered = []
            for record in known_records:
                if cancel.is_set():
                    return ManagerScanResult(cancelled=True)
                interpreter = Path(record.interpreter) if record.interpreter else None
                found = installs.inspect(record.location, interpreter) or installs.missing(record.location)
                registered.append((record, found))
            if cancel.is_set():
                return ManagerScanResult(cancelled=True)
            return ManagerScanResult(tuple(discovered.values()), registered=tuple(registered))

        self._run(scan, lambda result: self._manager_scan_finished(result, generation))

    def _cancel_manager_scan(self) -> None:
        if self._manager_cancel is not None:
            self._manager_cancel.set()
        if self._manager_relink_cancel is not None:
            self._manager_relink_cancel.set()
        if self._manager_cancel is not None or self._manager_relink_cancel is not None:
            self.manager.set_scanning(True, "Cancellation requested; waiting for the current folder check to finish.")

    def _manager_scan_finished(self, result: ManagerScanResult | Exception, generation: int) -> None:
        if generation != self._manager_scan_generation:
            return
        self._manager_cancel = None
        if isinstance(result, Exception):
            self.manager.set_scanning(False, f"The installation scan failed: {type(result).__name__}.")
            return
        if result.cancelled:
            self.manager.set_scanning(False, "Scan cancelled. The previous inventory and assignments were kept.")
            return
        # What the user changed while the folders were read is newer than what was read.
        current = {
            record.identifier: found
            for record, found in result.registered
            if (now := self.settings.installations.get(record.identifier)) is not None
            and (now.location, now.interpreter) == (record.location, record.interpreter)
        }
        # A build updated in place is named after its registry record, even outside the scanned folders.
        for identifier, found in current.items():
            self._protect_users(found)
            self.settings.register(
                self.settings.installations[identifier].location,
                kind=found.kind,
                source_metadata=_source_metadata(found),
            )
        for copy in result.discovered:
            known = self.settings.find(copy.root)
            found = current.get(known.identifier, copy) if known is not None else copy
            self._protect_users(found)
            record = self.settings.register(
                copy.root,
                kind=found.kind,
                interpreter=None if known is not None else copy.interpreter,
                source_metadata=_source_metadata(found),
            )
            if known is None:
                self._manager_inspections[record.identifier] = copy
        self._manager_inspections.update(current)
        if self._data_notice:
            self.message.setText(self._take_data_notice())
        try:
            store.save(self.settings)
        except OSError as exc:
            self.message.setText(f"The launcher's settings could not be saved: {exc.strerror or str(exc)}.")
        self._refresh_manager()
        for slot, panel in self.panels.items():
            panel.show_installations(self.settings.installations, self.settings.selections.get(slot))
        self.refresh_states()
        self.manager.set_scanning(False, f"Scan complete: {len(result.discovered)} installation(s) found.")

    def _assign_manager_installation(self, slot: str, identifier: str) -> None:
        record = self.settings.installations.get(identifier)
        if record is None:
            self.manager.status.setText("That installation is no longer registered. Rescan the folders.")
            return
        if self.starter.running(slot):
            self.message.setText(f"Close {TITLES[slot]} before changing its installation.")
            return
        another = self.settings.selections.get(slot) != identifier
        self.settings.select(slot, identifier)
        self._remember(selections=dict(self.settings.selections), folders=dict(self.settings.folders))
        if another:
            self._leave_normal_data(slot)
        self._show_unread((slot,))
        self._refresh_manager()
        self.message.setText(f"{TITLES[slot]} is checking {record.location}. Nothing has been launched.")
        self.check_folders((slot,))

    def _open_manager_folder(self, identifier: str) -> None:
        record = self.settings.installations.get(identifier)
        if record is None or not Path(record.location).is_dir():
            self.manager.status.setText("That folder is unavailable. Relink the installation or choose another folder.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(record.location)):
            self.manager.status.setText("The folder could not be opened by the file manager.")

    def _show_manager_target(self, identifier: str) -> None:
        record = self.settings.installations.get(identifier)
        if record is not None:
            self.message.setText(
                f"Selected {record.alias or Path(record.location).name}. Target: {record.location}. No process was started."
            )

    def _relink_manager_installation(self, identifier: str) -> None:
        if self._manager_cancel is not None or self._manager_relink_cancel is not None:
            self.manager.status.setText("Wait for the current folder operation to finish first.")
            return
        record = self.settings.installations.get(identifier)
        if record is None or record.kind == installs.UNKNOWN:
            self.manager.status.setText("This installation has no known type. Choose its folder to identify it.")
            return
        roots = [Path(record.location).parent, *self._manager_roots()]  # renamed in place, most of the time
        generation = self._manager_scan_generation
        cancel = Event()
        self._manager_relink_cancel = cancel
        self.manager.set_scanning(True, "Searching nearby and added folders, and where it was, for this installation…")

        def offer(found: list[installs.Installation] | Exception) -> None:
            self._finish_manager_relink(identifier, record, found, cancel, generation)

        self._run(lambda: installs.relink(record.location, record.kind, roots, cancelled=cancel.is_set), offer)

    def _finish_manager_relink(
        self,
        identifier: str,
        record: store.RegisteredInstallation,
        found: list[installs.Installation] | Exception,
        cancel: Event,
        generation: int,
    ) -> None:
        if generation != self._manager_scan_generation:
            return
        if cancel.is_set():
            self._manager_relink_cancel = None
            self.manager.set_scanning(False, "Relink search cancelled. No installation was changed.")
            return
        self.manager.set_scanning(False, "Relink search complete.")
        if self.manager.selected_identifier() != identifier:
            self._manager_relink_cancel = None
            return
        if isinstance(found, Exception) or not found:
            self._manager_relink_cancel = None
            self.manager.status.setText("No matching installation was found in the nearby or added folders.")
            return
        choices = [f"{item.root.name} — {item.root}" for item in found]
        choice, accepted = QInputDialog.getItem(self, "Relink installation", "Use this folder?", choices, 0, False)
        if accepted:
            self._apply_manager_relink(identifier, record, found[choices.index(choice)], cancel)
        else:
            self._manager_relink_cancel = None

    def _apply_manager_relink(
        self,
        identifier: str,
        record: store.RegisteredInstallation,
        selected: installs.Installation,
        cancel: Event,
    ) -> None:
        current_record = self.settings.installations.get(identifier)
        if current_record is None:
            self._manager_relink_cancel = None
            self.manager.status.setText("This installation is no longer registered; scan again before relinking.")
            return
        record = current_record
        destination = self.settings.find(selected.root)
        affected = {identifier} | ({destination.identifier} if destination is not None else set())
        active = [
            TITLES[slot]
            for slot, selected_id in self.settings.selections.items()
            if selected_id in affected and self.starter.running(slot)
        ]
        if active:
            self._manager_relink_cancel = None
            self.manager.status.setText(f"Close {' and '.join(active)} before relinking this installation.")
            return
        saved_python = Path(record.interpreter) if record.interpreter else None
        if record.kind == installs.SOURCE and saved_python is not None and saved_python.is_file():
            candidate = selected

            def reinspect(result: installs.Installation | Exception) -> None:
                self._manager_relink_cancel = None
                if cancel.is_set():
                    self.manager.set_scanning(False, "Relink check cancelled. No installation was changed.")
                    return
                latest_record = self.settings.installations.get(identifier)
                latest_python = Path(latest_record.interpreter) if latest_record and latest_record.interpreter else None
                if latest_python != saved_python:
                    self.manager.set_scanning(False, "Python changed during the relink check. Run relink again.")
                    return
                self.manager.set_scanning(False, "Relink check complete.")
                if isinstance(result, Exception):
                    self.manager.status.setText(
                        f"The moved installation could not be checked: {type(result).__name__}."
                    )
                    return
                self._commit_manager_relink(identifier, result or candidate, saved_python)

            self.manager.set_scanning(True, "Checking the moved installation with its saved Python…")
            self._run(lambda: installs.inspect(candidate.root, saved_python) or candidate, reinspect)
            return
        self._manager_relink_cancel = None
        self._commit_manager_relink(identifier, selected, selected.interpreter)

    def _commit_manager_relink(
        self,
        identifier: str,
        selected: installs.Installation,
        interpreter: str | Path | None,
    ) -> None:
        destination = self.settings.find(selected.root)
        affected = {identifier} | ({destination.identifier} if destination is not None else set())
        active = [
            TITLES[slot]
            for slot, selected_id in self.settings.selections.items()
            if selected_id in affected and self.starter.running(slot)
        ]
        if active:
            self.manager.status.setText(f"Close {' and '.join(active)} before relinking this installation.")
            return
        targets = [slot for slot in SLOTS if self.settings.selections.get(slot) in affected]
        for slot in targets:
            self._protect_replaced(slot, selected)
        self._leave_for_folder(targets, selected.root)
        self.settings.relink(
            identifier,
            selected.root,
            kind=selected.kind,
            interpreter=interpreter,
            source_metadata=_source_metadata(selected),
        )
        if destination is not None and destination.identifier != identifier:
            self._manager_inspections.pop(destination.identifier, None)
        self._manager_inspections[identifier] = selected
        try:
            store.save(self.settings)
        except OSError as exc:
            self.message.setText(f"The launcher's settings could not be saved: {exc.strerror or str(exc)}.")
        self._refresh_manager()
        self._show_unread(targets)
        self.check_folders()

    def _restore_selected_interpreter(
        self, slot: str, selected: installs.Installation
    ) -> tuple[installs.Installation, str]:
        known = self.settings.find(selected.root)
        interpreter = self.settings.interpreters.get(slot, "") or (known.interpreter if known else "")
        return selected, interpreter

    def _choose_folder(self, slot: str) -> None:
        start = self.settings.folders.get(slot) or str(nearby_folders()[1])
        folder = QFileDialog.getExistingDirectory(self, f"The folder of {TITLES[slot]}", start)
        if folder:
            self.use_folder(slot, folder)

    def _installation_changed(self, slot: str) -> None:
        """Revalidate a registered build when A or B changes selection."""
        panel = self.panels[slot]
        identifier = panel.installation_choice.currentData()
        if not isinstance(identifier, str) or identifier == self.settings.selections.get(slot):
            return
        self._selection_generation[slot] += 1
        if self.starter.running(slot):
            panel.show_installations(self.settings.installations, self.settings.selections.get(slot))
            self.message.setText(f"Close {TITLES[slot]} before changing its installation.")
            return
        try:
            self.settings.select(slot, identifier)
        except KeyError:
            self.message.setText("That installation is no longer in the registry. Check the folders and try again.")
            panel.show_installations(self.settings.installations, self.settings.selections.get(slot))
            self.refresh_states()
            return
        self._remember(selections=dict(self.settings.selections), folders=dict(self.settings.folders))
        self._leave_normal_data(slot)
        # Until the fresh inspection returns, the previous installation is not A/B's target.
        self._show_unread((slot,))
        self.check_folders((slot,))

    def _show_unread(self, slots: Iterable[str]) -> None:
        """Nothing can be opened, or compared with GitHub, in place of a target that is still being read."""
        for slot in slots:
            self.panels[slot].show_installation(None)
        self.refresh_states()
        self._compare_with_upstream()

    def _leave_normal_data(self, slot: str) -> None:
        """Another build never inherits the user's own data: they choose it again for that build."""
        panel = self.panels[slot]
        if not panel.wants_profile():
            panel.test_profile.setChecked(True)
            notice = (
                f"{TITLES[slot]} now uses its test profile. Choose your normal data again if this build should have it."
            )
            self._data_notice = "\n".join(filter(None, (self._data_notice, notice)))

    def _leave_for_folder(self, slots: Iterable[str], folder: Path) -> None:
        for slot in slots:
            before = self.settings.folders.get(slot)
            if before is None or Path(before).resolve() != folder.resolve():
                self._leave_normal_data(slot)

    def _take_data_notice(self) -> str:
        notice, self._data_notice = self._data_notice, ""
        return notice

    def use_folder(self, slot: str, folder: str, *, relink_identifier: str | None = None) -> None:
        """Keep a chosen folder, and read it.

        A relinked installation keeps its registry entry, but only the user's word says that the
        folder holds the same build: like any other folder, it does not inherit their own data.
        """
        targets = [
            each
            for each in SLOTS
            if each == slot
            or (relink_identifier is not None and self.settings.selections.get(each) == relink_identifier)
        ]
        self._leave_for_folder(targets, Path(folder))
        interpreter = self.settings.interpreters.get(slot, "")
        interpreters = dict(self.settings.interpreters)
        if relink_identifier is not None:
            if not Path(interpreter).is_file():
                interpreter = ""
            self.settings.relink(relink_identifier, folder, interpreter=interpreter)
            if interpreter:
                interpreters[slot] = interpreter
            else:
                interpreters.pop(slot, None)
        else:
            interpreters.pop(slot, None)  # it belonged to the folder before
        self._remember(folders={**self.settings.folders, slot: folder}, interpreters=interpreters)
        # Until the fresh inspection returns, the previous build is not the target.
        self._show_unread(targets)
        # Both slots may hold the installation that was relinked.
        self.check_folders((slot,) if relink_identifier is None else SLOTS)

    def _choose_python(self, slot: str) -> None:
        python, _filter = QFileDialog.getOpenFileName(self, "The Python that has fpdb's packages")
        found = self.panels[slot].installation
        folder = self.settings.folders.get(slot) or (str(found.root) if found is not None else "")
        if python and folder:
            self._remember(
                folders={**self.settings.folders, slot: folder},
                interpreters={**self.settings.interpreters, slot: python},
            )
            self.check_folders((slot,))
        elif python:
            self.message.setText("Choose the folder of this copy first.")

    def _find_moved(self, slot: str) -> None:
        lost = self.settings.folders.get(slot)
        if lost is None:
            return
        around = [*nearby_folders(), Path(lost).parent]
        self.message.setText(f"Looking for {TITLES[slot]} beside the launcher and where it was…")
        selected = self.panels[slot].installation
        identifier = self.settings.selections.get(slot)
        record = self.settings.installations.get(identifier) if identifier else None
        if identifier is None:
            self.message.setText(f"Choose an installation for {TITLES[slot]} first.")
            return
        kind = record.kind if record is not None else (selected.kind if selected is not None else installs.UNKNOWN)
        generation = self._selection_generation[slot]

        def found(candidates: list[installs.Installation] | Exception) -> None:
            if (
                self.settings.selections.get(slot) != identifier
                or self._selection_generation[slot] != generation
                or self.starter.running(slot)
            ):
                return
            self._offer_moved(slot, identifier, candidates)

        self._run(lambda: installs.relink(lost, kind, around), found)

    def _offer_moved(self, slot: str, identifier: str, found: list[installs.Installation] | Exception) -> None:
        if self.settings.selections.get(slot) != identifier or self.starter.running(slot):
            return
        self.message.setText("")
        if isinstance(found, Exception) or not found:
            self.message.setText(f"Nothing that looks like {TITLES[slot]}. Choose its folder.")
            return
        folders = [str(copy.root) for copy in found]
        folder, chosen = QInputDialog.getItem(self, "Found", "Use this folder from now on?", folders, 0, False)
        if chosen and self.settings.selections.get(slot) == identifier and not self.starter.running(slot):
            self.use_folder(slot, folder, relink_identifier=identifier)

    def _remember(self, **changes: Any) -> None:
        for name, value in changes.items():
            setattr(self.settings, name, value)
        try:
            store.save(self.settings)
        except OSError as exc:
            self.message.setText(f"The launcher's settings could not be saved: {exc.strerror}.")

    # -- the data --------------------------------------------------------------------------------------------------

    def _data_changed(self, slot: str) -> None:
        wanted = [name for name in SLOTS if self.panels[name].wants_profile()]
        if sorted(wanted) != sorted(self.settings.test_profiles):
            self._remember(test_profiles=wanted)
        self._show_data(self.panels[slot])

    def _show_data(self, panel: CopyPanel) -> None:
        """The folder a click would write to, before the click."""
        found = panel.installation
        capable = found is not None and found.capabilities.data_dir is True
        if panel.wants_profile():
            folder = short(profiles.profile(panel.slot).data)
            why = "" if capable or found is None else " This build cannot use one: choose your normal data."
            panel.data_label.setText(f"It starts empty and is kept between starts, in {folder}.{why}")
            return
        supported = found.capabilities.data_dir if found is not None else None
        panel.data_label.setText(
            f"It will read and change your own fpdb: {short(profiles.normal_data_dir(supported))}."
        )

    def _reset_profiles(self) -> None:
        own = [profiles.profile(slot) for slot in (*SLOTS, WORKSHOP)]
        question = "Delete everything in the launcher's test profiles? Your normal fpdb data is not in them."
        if QMessageBox.question(self, "Empty the test profiles", question) != QMessageBox.StandardButton.Yes:
            return
        problems = []
        for each in own:
            try:
                each.reset()
            except (profiles.ProfileError, OSError) as exc:
                problems.append(str(exc))
        self.message.setText(" ".join(problems) or "The test profiles are empty.")

    # -- new versions ----------------------------------------------------------------------------------------------

    def look_for_updates(self, _checked: bool = False, *, automatic: bool = False) -> None:
        """Ask GitHub on the worker thread; every start stays available meanwhile."""
        self.updates_button.setEnabled(False)
        self.updates_label.setText("Asking GitHub…")
        self._run(lambda: updates.ask(automatic=automatic), self._updates_answered)

    def _updates_answered(self, known: updates.Upstream | Exception) -> None:
        self.updates_button.setEnabled(True)
        self._asked = True
        if not isinstance(known, Exception):
            self.upstream = known
        self._compare_with_upstream()

    def _compare_with_upstream(self) -> None:
        """What the last answer means for each copy. git reads the history: on the worker thread."""
        if not self._asked:
            return
        self._comparison_generation += 1
        generation = self._comparison_generation
        known = self.upstream
        copies = {slot: panel.installation for slot, panel in self.panels.items()}
        self.updates_label.setText("Comparing with the last answer from GitHub…")

        def compare() -> list[str]:
            return [
                f"{TITLES[slot]}: {updates.compare(found.kind, found, known).message}"
                for slot, found in copies.items()
                if found is not None and found.kind != installs.UNKNOWN
            ]

        self._run(compare, lambda lines: self._show_comparison(known, lines, generation))

    def _show_comparison(self, known: updates.Upstream, lines: list[str] | Exception, generation: int) -> None:
        if generation != self._comparison_generation:
            return  # it is about an older answer, or about a build that is no longer shown
        told = [] if isinstance(lines, Exception) else lines
        if not told:
            told = [f"Latest release: {known.release or 'not known'}."]
        self.updates_label.setText("\n".join([updates.checked(known), *told]))

    @staticmethod
    def _browse(page: str) -> None:
        QDesktopServices.openUrl(QUrl(page))

    def show_report(self) -> None:
        text = report.build({slot: panel.installation for slot, panel in self.panels.items()}, self.starter)
        ReportDialog(text, self).exec()

    # -- opening ---------------------------------------------------------------------------------------------------

    def plan(self, slot: str, *, test_profile: bool | None = None) -> launch.Plan:
        """The plan of a panel, or the refusal that explains why there is none."""
        panel = self.panels[slot]
        if panel.installation is None:
            raise launch.LaunchRefusedError([f"Choose an installation for {TITLES[slot]} first."])
        selected = panel.installation
        inspected = installs.inspect(selected.root, selected.interpreter)
        if inspected is None:
            raise launch.LaunchRefusedError(
                [f"{TITLES[slot]} is no longer a usable FPDB installation. Check the folders."]
            )
        old_identity = (
            selected.root.resolve(),
            selected.kind,
            selected.entry.resolve(),
            selected.interpreter.resolve() if selected.interpreter is not None else None,
            selected.identity,
            selected.revision,
        )
        new_identity = (
            inspected.root.resolve(),
            inspected.kind,
            inspected.entry.resolve(),
            inspected.interpreter.resolve() if inspected.interpreter is not None else None,
            inspected.identity,
            inspected.revision,
        )
        if new_identity != old_identity:
            raise _BuildChangedError(slot, inspected)
        wanted = panel.wants_profile() if test_profile is None else test_profile
        return launch.plan(slot, inspected, profiles.profile(slot) if wanted else None)

    def open_one(self, slot: str) -> None:
        if slot in self._preparing:
            return
        generation = self._selection_generation[slot]
        test_profile = self.panels[slot].wants_profile()
        self._preparing.add(slot)
        self.refresh_states()

        def prepared(plan: launch.Plan | Exception) -> None:
            self._preparing.discard(slot)
            if generation != self._selection_generation[slot]:
                self.message.setText(f"{TITLES[slot]} changed while it was checked. Open the selected build again.")
            elif self.panels[slot].wants_profile() != test_profile:
                self.message.setText(f"The data choice for {TITLES[slot]} changed while it was checked. Try again.")
            elif isinstance(plan, Exception):
                self._apply_build_change(plan)
                self._show_launch_error(plan)
            else:
                try:
                    self.starter.start(plan)
                    self.message.setText("")
                except launch.LaunchRefusedError as exc:
                    self._show_launch_error(exc)
            self.refresh_states()

        self._run(lambda: self.plan(slot, test_profile=test_profile), prepared)

    def open_both(self) -> None:
        """Two copies, always in test profiles: the panels' own choice is for opening one."""
        if self._preparing:
            return
        generations = dict(self._selection_generation)
        self._preparing.update(SLOTS)
        self.refresh_states()

        def prepare() -> tuple[launch.Plan, launch.Plan]:
            first, second = (self.plan(slot, test_profile=True) for slot in SLOTS)
            return first, second

        def prepared(plans: tuple[launch.Plan, launch.Plan] | Exception) -> None:
            self._preparing.clear()
            if generations != self._selection_generation:
                self.message.setText("An installation changed while the comparison was checked. Try again.")
                self.refresh_states()
                return
            if isinstance(plans, Exception):
                self._apply_build_change(plans)
                reasons = self._launch_reasons(plans)
                told = ["Neither copy was opened.", *reasons, self._take_data_notice()]
                self.message.setText("\n".join(filter(None, told)))
                self.refresh_states()
                return
            try:
                started, failure = self.starter.start_pair(*plans)
            except launch.LaunchRefusedError as exc:
                self.message.setText("\n".join(["Neither copy was opened.", *exc.reasons]))
            else:
                if failure is None:
                    self.message.setText("")
                else:
                    opened = " and ".join(TITLES[instance.plan.slot] for instance in started)
                    self.message.setText("\n".join([f"Only {opened} was opened.", *failure.reasons]))
            self.refresh_states()

        self._run(prepare, prepared)

    @staticmethod
    def _launch_reasons(error: Exception) -> list[str]:
        if isinstance(error, launch.LaunchRefusedError):
            return error.reasons
        return [f"Could not inspect the selected build: {type(error).__name__}."]

    def _show_launch_error(self, error: Exception) -> None:
        self.message.setText("\n".join(filter(None, [*self._launch_reasons(error), self._take_data_notice()])))
        self.refresh_states()

    def _apply_build_change(self, error: Exception) -> None:
        if isinstance(error, _BuildChangedError):
            now = error.installation
            self._protect_replaced(error.slot, now)
            self._protect_users(now)
            record = self.settings.register(now.root, kind=now.kind, source_metadata=_source_metadata(now))
            self._remember()
            self._manager_inspections[record.identifier] = now
            self._refresh_manager()
            self.panels[error.slot].show_installation(now)
            self.refresh_states()
            self._compare_with_upstream()

    def _why_not_both(self) -> str:
        """The reason the comparison is not offered, or "" when it is."""
        if all(self.starter.running(slot) for slot in SLOTS):
            return "Both copies are open. Close each from its own window."
        for slot, panel in self.panels.items():
            label = TITLES[slot]
            found = panel.installation
            if found is None:
                return f"To compare, choose an installation for {label}."
            if not found.launchable:
                return f"To compare, repair {label} first."
            if found.capabilities.data_dir is not True:
                return (
                    f"{label} ({found.label}) is not known to keep its data in a test profile, so it could "
                    "change your own. Compare with a build made after 3.11.1; this one still opens alone."
                )
            if self.starter.running(slot):
                return f"To compare, close {label} first."
        return ""

    def refresh_states(self) -> None:
        """What runs, what can be opened, and why not."""
        for slot, panel in self.panels.items():
            instance = self.starter.instances.get(slot)
            running = self.starter.running(slot)
            found = panel.installation
            ready = found is not None and found.launchable and not running
            panel.open_button.setEnabled(ready and slot not in self._preparing)
            panel.state_label.setText("" if instance is None else self._state_text(instance))
            for choice in (panel.normal_data, panel.test_profile, panel.choose_button, panel.python_button):
                choice.setEnabled(not running)
            panel.installation_choice.setEnabled(not running and panel.installation_choice.count() > 0)
            self._show_data(panel)
            panel.data_label.setVisible(not running)  # while it runs, its state says which data it has
        reason = self._why_not_both()
        self.both_button.setEnabled(not reason and not self._preparing)
        self.both_label.setText(reason)
        self.reset_button.setEnabled(not any(self.starter.running(slot) for slot in self.starter.instances))

    def open_workshop(self) -> None:
        """The skin workshop, beside this window: fpdb is opened from both."""
        if self._workshop is None:
            self._workshop = WorkshopDialog(self.settings, self.starter, self._remember, self)
        self._workshop.offer([panel.installation for panel in reversed(self.panels.values())])
        self._workshop.show()
        self._workshop.raise_()

    def _state_text(self, instance: launch.Instance) -> str:
        state = instance.state(self.starter.now())
        plan = instance.plan
        data = "your normal data" if plan.profile is None else f"the test profile “{plan.profile.name}”"
        text = f"{STATES[state]}, on {data}: {short(plan.data_dir)}"
        if state == launch.FAILED:
            text += f"\nError {instance.exit_code}. What it printed is in {short(plan.log)}"
        return text

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt API
        """Closing the launcher closes the launcher: the copies it opened stay open."""
        self._timer.stop()
        self._cancel_manager_scan()
        if self._workshop is not None:
            self._workshop.close()
        self._pool.waitForDone(10_000)
        super().closeEvent(event)
