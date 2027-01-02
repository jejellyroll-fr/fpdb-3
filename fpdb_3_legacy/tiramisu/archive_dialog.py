"""Guided local archive installation. Discovery and execution are always explicit."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import QFile, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from fpdb_3_legacy.tiramisu import archive_install, installs
from fpdb_3_legacy.tiramisu.archive_plan import (
    ArchiveIdentity,
    ArchivePlan,
    archive_digest,
    archive_identity,
    plan_archive,
)

ArchiveKey = tuple[str, int, int]


def _trash_reviewed_archive(path: Path, checksum: str, identity: ArchiveIdentity | None,  # noqa: C901 - existing cohesive routine
                            cancelled: Callable[[], bool]) -> None:
    """Move only the unchanged reviewed archive to the system trash."""
    def check(info: os.stat_result, claimed: bool = False) -> None:
        actual = archive_identity(info)
        # Renaming may update ctime. The file identity and content must match.
        matches = identity is not None and (actual[:4] == identity[:4] if claimed else actual == identity)
        if identity is None or not stat.S_ISREG(info.st_mode) or not matches or not identity[1]:
            raise ValueError("The archive changed since review. It was kept.")

    def verify(candidate: Path, claimed: bool = False) -> None:
        check(candidate.lstat(), claimed)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(candidate, flags), "rb") as stream:
            before = os.fstat(stream.fileno())
            check(before, claimed)
            if archive_digest(stream) != checksum:
                raise ValueError("The archive changed since review. It was kept.")
            if archive_identity(os.fstat(stream.fileno())) != archive_identity(before):
                raise ValueError("The archive changed since review. It was kept.")

    verify(path)
    if cancelled():
        raise ValueError("Cleanup cancelled. The archive was kept.")
    check(path.lstat())
    # Claim the pathname before passing it to Qt. A replacement racing the
    # rename is verified in staging and returned without overwriting anything.
    directory = Path(tempfile.mkdtemp(prefix=".fpdb-trash-", dir=path.parent))
    staged = directory / path.name
    try:
        archive_install._publish(path, staged, lambda: False)
        verify(staged, claimed=True)
        if cancelled():
            raise ValueError("Cleanup cancelled. The archive was kept.")
        moved = QFile.moveToTrash(str(staged))
        if not moved:
            raise OSError("The system trash is unavailable. The archive was kept.")
    finally:
        if os.path.lexists(staged):
            try:
                archive_install._publish(staged, path, lambda: False)
            except OSError as exc:
                raise OSError(f"The archive was kept at {staged}; its original path is unavailable.") from exc
        directory.rmdir()



@dataclass(frozen=True)
class _TrashFailure:
    error: Exception
    identity: ArchiveIdentity


def _restored_identity(path: Path, checksum: str, original: ArchiveIdentity | None) -> ArchiveIdentity | None:
    """Refresh ctime only for the same, fully verified file after restoration."""
    if original is None:
        return None
    try:
        info = path.lstat()
        current = archive_identity(info)
        if not stat.S_ISREG(info.st_mode) or current[:4] != original[:4]:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if archive_identity(os.fstat(stream.fileno())) != current or archive_digest(stream) != checksum:
                return None
            if archive_identity(os.fstat(stream.fileno())) != current:
                return None
        return current if archive_identity(path.lstat()) == current else None
    except OSError:
        return None


def _trash_with_retry(path: Path, plan: ArchivePlan, cancelled: Callable[[], bool]) -> _TrashFailure | None:
    try:
        _trash_reviewed_archive(path, plan.sha256, plan.identity, cancelled)
    except (OSError, ValueError) as error:
        identity = _restored_identity(path, plan.sha256, plan.identity)
        if identity is not None:
            return _TrashFailure(error, identity)
        raise
    return None


def folder_tree(entries: tuple[str, ...], root: str, limit: int = 200) -> str:
    """Render a bounded tree of the selected root, including implicit folders."""
    prefix = "" if root == "." else root + "/"
    selected = [entry[len(prefix):] for entry in entries if entry.startswith(prefix) and entry != prefix]
    lines = [root]
    seen: set[tuple[str, ...]] = set()
    for entry in selected[:limit]:
        parts = tuple(entry.rstrip("/").split("/"))
        for depth in range(1, len(parts) + 1):
            part = parts[:depth]
            if part in seen:
                continue
            seen.add(part)
            directory = depth < len(parts) or entry.endswith("/")
            lines.append("  " * depth + part[-1] + ("/" if directory else ""))
    if len(selected) > limit:
        lines.append(f"… {len(selected) - limit} more archive entries")
    return "\n".join(lines)


def discover_archives(folder: Path, dismissed: set[ArchiveKey], limit: int = 200) -> list[tuple[Path, ArchiveKey]]:
    """Scan only the chosen folder, with a bound on entries and no symlink traversal."""
    found = []
    with os.scandir(folder) as entries:
        for index, entry in enumerate(entries):
            if index >= limit:
                break
            if not entry.name.lower().endswith((".zip", ".tar.gz", ".tgz")) or not entry.is_file(follow_symlinks=False):
                continue
            info = entry.stat(follow_symlinks=False)
            path = Path(entry.path).absolute()
            key = (str(path), info.st_size, info.st_mtime_ns)
            if key not in dismissed:
                found.append((path, key))
    return sorted(found, key=lambda item: str(item[0]).casefold())


class _Signals(QObject):
    done = Signal(object)


class _Task(QRunnable):
    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__()
        self.work = work
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result = self.work()
        except Exception as exc:  # noqa: BLE001 - report worker errors to the dialog
            result = exc
        self.signals.done.emit(result)


class ArchiveDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """Review, install, then optionally register one local archive."""

    def __init__(
        self,
        register: Callable[[Path, str], None],
        dismissed: set[ArchiveKey] | None = None,
        parent=None,
        on_dismiss: Callable[[ArchiveKey], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Install a local FPDB archive")
        self.resize(620, 560)
        self.register = register
        self.dismissed = dismissed if dismissed is not None else set()
        self.on_dismiss = on_dismiss
        self.archive: Path | None = None
        self.plan: ArchivePlan | None = None
        self.installed: Path | None = None
        self._registered = False
        self._trashed = False
        self._task: _Task | None = None
        self._operation = ""
        self._cancel = Event()
        self._closing = False
        self._candidates: list[tuple[Path, ArchiveKey]] = []

        self.choose = QPushButton("Choose archive…")
        self.discovery = QCheckBox("Discover archives in a chosen folder")
        self.scan = QPushButton("Choose folder and scan…")
        self.candidates = QComboBox()
        self.use = QPushButton("Review selected archive")
        self.dismiss = QPushButton("Dismiss selected")
        self.scan.setEnabled(False)
        self.discovery.toggled.connect(self.scan.setEnabled)
        self.scan.clicked.connect(self._scan_folder)
        self.choose.clicked.connect(self._choose_file)
        self.use.clicked.connect(self._use_candidate)
        self.dismiss.clicked.connect(self._dismiss_candidate)
        self.candidates.currentIndexChanged.connect(self._update)

        self.root = QComboBox()
        self.root.setAccessibleName("Installation root inside archive")
        self.root.currentIndexChanged.connect(self._show_tree)
        self.tree = QPlainTextEdit()
        self.tree.setReadOnly(True)
        self.tree.setAccessibleName("Proposed installation folder tree")
        self.destination = QLineEdit()
        self.destination.setAccessibleName("New installation directory")
        self.browse = QPushButton("Choose parent folder…")
        self.browse.clicked.connect(self._choose_parent)
        self.status = QLabel("Choose a local ZIP or tar.gz. Discovery is off until you enable it.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.install = QPushButton("Install reviewed archive…")
        self.install.clicked.connect(self._install)
        self.register_button = QPushButton("Register installation")
        self.register_button.clicked.connect(self._register)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        self._build_layout()
        self._update()

    def _build_layout(self) -> None:
        self.trash_button = QPushButton("Move archive to trash…")
        self.trash_button.clicked.connect(self._trash)
        layout = QVBoxLayout(self)
        layout.addWidget(self.choose)
        layout.addWidget(self.discovery)
        layout.addWidget(self.scan)
        candidates = QHBoxLayout()
        for widget in (self.candidates, self.use, self.dismiss):
            candidates.addWidget(widget)
        layout.addLayout(candidates)
        layout.addWidget(QLabel("Installation root in archive"))
        layout.addWidget(self.root)
        layout.addWidget(self.tree, 1)
        layout.addWidget(QLabel("New destination directory"))
        destination = QHBoxLayout()
        destination.addWidget(self.destination, 1)
        destination.addWidget(self.browse)
        layout.addLayout(destination)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        for widget in (self.install, self.register_button, self.trash_button, self.close_button):
            actions.addWidget(widget)
        layout.addLayout(actions)

    def _update(self, *_args) -> None:
        busy = self._task is not None
        editable = not busy and self.installed is None
        for widget in (self.choose, self.discovery, self.root, self.destination, self.browse):
            widget.setEnabled(editable)
        self.scan.setEnabled(editable and self.discovery.isChecked())
        self.candidates.setEnabled(editable and bool(self._candidates))
        for widget in (self.use, self.dismiss):
            widget.setEnabled(editable and self.candidates.currentIndex() >= 0)
        self.install.setEnabled(editable and self.plan is not None and self.root.currentIndex() >= 0)
        self.register_button.setEnabled(not busy and self.installed is not None and not self._registered)
        self.trash_button.setVisible(self._registered and not self._trashed)
        self.trash_button.setEnabled(not busy)
        self.close_button.setText("Cancel operation" if busy else "Close")

    def _start(self, operation: str, work: Callable[[], Any]) -> None:
        if self._task is not None:
            return
        self._cancel.clear()
        self._operation = operation
        task = _Task(work)
        task.signals.done.connect(self._done, Qt.ConnectionType.QueuedConnection)
        self._task = task
        self.status.setText(f"{operation}…")
        self._update()
        QThreadPool.globalInstance().start(task)

    def _done(self, result: Any) -> None:  # noqa: C901 - existing cohesive routine
        operation = self._operation
        self._task = None
        if operation == "Trash" and isinstance(result, _TrashFailure):
            if self.plan is not None:
                self.plan = replace(self.plan, identity=result.identity)
            self.status.setText(f"{operation} failed. {result.error}")
        elif isinstance(result, Exception):
            self.status.setText(f"{operation} failed. {result}")
        elif operation == "Install":
            self.installed = result
            self.status.setText(f"Installed and verified at {result}. Register it to add it to the manager.")
        elif operation == "Trash":
            self._trashed = True
            self.status.setText("Archive moved to the system trash. The installation remains registered.")
        elif not self._closing:
            if operation == "Discover":
                self._candidates = result
                self.candidates.clear()
                self.candidates.addItems([str(path) for path, _key in result])
                self.status.setText(f"Found {len(result)} candidate archive(s) in the first 200 entries.")
            elif operation == "Review":
                self.plan = result
                self.root.clear()
                self.root.addItems(list(result.roots))
                if len(result.roots) != 1:
                    self.root.setCurrentIndex(-1)
                self._show_tree()
                self.status.setText(
                    f"{result.entry_count} entries, {result.expanded_bytes:,} expanded bytes. "
                    f"{len(result.roots)} candidate root(s). Review the tree and destination."
                )
        self._update()
        if self._closing and self.installed is None:
            super().reject()
        self._closing = False

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a local FPDB archive", str(Path.home()),
                                              "Archives (*.zip *.tar.gz *.tgz)")
        if path:
            self._review(Path(path))

    def _scan_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to scan", str(Path.home() / "Downloads"))
        if folder:
            self._start("Discover", lambda: discover_archives(Path(folder), self.dismissed.copy()))

    def _use_candidate(self) -> None:
        if self.candidates.currentIndex() >= 0:
            self._review(self._candidates[self.candidates.currentIndex()][0])

    def _dismiss_candidate(self) -> None:
        index = self.candidates.currentIndex()
        if index >= 0:
            _path, key = self._candidates.pop(index)
            self.dismissed.add(key)
            if self.on_dismiss is not None:
                self.on_dismiss(key)
            self.candidates.removeItem(index)
            self._update()

    def _review(self, path: Path) -> None:
        self.archive, self.plan = path, None
        self.root.clear()
        self.tree.clear()
        self.destination.clear()
        self._start("Review", lambda: plan_archive(path))

    def _show_tree(self, *_args) -> None:
        if self.plan is None or self.root.currentIndex() < 0:
            self.tree.clear()
            self._update()
            return
        root = self.root.currentText()
        self.tree.setPlainText(folder_tree(self.plan.entries, root))
        if self.archive:
            name = self.archive.name
            for suffix in (".tar.gz", ".tgz", ".zip"):
                if name.lower().endswith(suffix):
                    name = name[:-len(suffix)]
                    break
            if root != ".":
                name = root.rsplit("/", 1)[-1]
            self.destination.setText(str(self.archive.parent / (name + "-installed" if not name.endswith(".app")
                                                               else name)))
        self._update()

    def _choose_parent(self) -> None:
        current = Path(self.destination.text()) if self.destination.text() else Path.home()
        folder = QFileDialog.getExistingDirectory(self, "Choose the destination parent", str(current.parent))
        if folder:
            self.destination.setText(str(Path(folder) / (current.name or "fpdb-installed")))

    def _install(self) -> None:
        if not self.plan or not self.archive or self.root.currentIndex() < 0 or not self.destination.text().strip():
            return
        destination = Path(self.destination.text().strip()).expanduser()
        if not destination.is_absolute() or destination.exists() or destination.is_symlink():
            self.status.setText("Choose an absolute, new destination directory.")
            return
        try:
            free = f"{shutil.disk_usage(destination.parent).free:,} bytes available"
        except OSError:
            self.status.setText("The destination parent is unavailable. Choose an existing folder.")
            return
        answer = QMessageBox.question(
            self, "Confirm installation",
            f"Install the reviewed root into {destination}?\n"
            f"Archive expanded size at most {self.plan.expanded_bytes:,} bytes, {free}.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        archive, plan, root = self.archive, self.plan, self.root.currentText()
        self._start("Install", lambda: archive_install.install_archive(
            archive, destination, expected=plan, root=root, cancelled=self._cancel.is_set,
        ))

    def _register(self) -> None:
        if self.installed is None:
            return
        kind = installs.layout_kind(self.installed)
        if kind is None:
            self.status.setText("The installed layout has changed. Registration was not performed.")
            return
        try:
            self.register(self.installed, kind)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Installation remains at {self.installed}. Registration failed. {exc}")
            return
        next_step = (
            " Set up its Python environment separately before opening it."
            if kind == installs.SOURCE else " The packaged copy is available in the manager."
        )
        self.status.setText(f"Registered {self.installed}. No copy was selected or launched.{next_step}")
        self._registered = True
        self._update()

    def _trash(self) -> None:
        if not self._registered or self._trashed or not self.archive or not self.plan:
            return
        answer = QMessageBox.question(
            self, "Move original archive to trash", "Move the reviewed original archive to the system trash?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            archive, plan = self.archive, self.plan
            self._start("Trash", lambda: _trash_with_retry(archive, plan, self._cancel.is_set))

    def reject(self) -> None:
        if self._task is not None:
            self._closing = True
            self._cancel.set()
            self.status.setText("Cancelling. Waiting for the current operation to finish…")
            return
        super().reject()
