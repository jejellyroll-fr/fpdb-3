"""GuiBulkImport module for FPDB bulk import functionality.

Copyright 2008-2011 Steffen Schaumburg
This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published by
the Free Software Foundation, version 3 of the License.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program. If not, see <http://www.gnu.org/licenses/>.
In the "official" distribution you can find the license in agpl-3.0.txt.
"""

#    Standard Library modules
from __future__ import annotations

import os
import sys
from contextlib import suppress
from pathlib import Path
from time import time
from typing import Any

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import Configuration, Database, Importer, interlocks
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, native_room_names
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.import_review import ImportReviewBatch
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.RegressionFileComparator import compare_importer_sidecars, write_hand_sidecars

#    fpdb/FreePokerTools modules


if __name__ == "__main__":
    Configuration.set_logfile("fpdb-log.txt")
# logging has been set up in fpdb.py or HUD_main.py, use their settings:
log = get_logger("gui_bulk_import")

#: How long a closing tab waits for a running import, in milliseconds. Bounded
#: on purpose and matching GuiAutoImport's: the wait runs on the UI thread, and
#: one against an unresponsive database would freeze the window instead of
#: closing the tab.
STOP_WAIT_MS = 5000


# Shared with auto-import, which watches the same folders.
_cannot_list = Importer.cannot_list_directory


class _BulkResultRelay(QObject):
    """Deliver a worker result only to the operation that started it."""

    def __init__(self, tab, lease):
        super().__init__(tab)
        self.tab = tab
        self.lease = lease
        self.enabled = True

    def _deliver(self, callback, value):
        try:
            if self.enabled and self.lease.active and self.tab._bulk_lease is self.lease:
                try:
                    callback(value)
                finally:
                    # Even a failing UI update must give back this acquisition.
                    self.lease.release()
        finally:
            self.deleteLater()

    @Slot(tuple)
    def finished(self, payload):
        self._deliver(self.tab.import_finished, payload)

    @Slot(str)
    def error(self, message):
        self._deliver(self.tab.import_error, message)


class BulkImportThread(QThread):
    """Worker thread to run bulk import off the main GUI thread."""

    # Signal emitted when the import is complete, returning (file_count, results tuple)
    finished = Signal(tuple)
    # Signal emitted when an error occurs
    error = Signal(str)
    # Thread-safe progress signals
    progress_started = Signal(int)
    progress_updated = Signal(str, str)
    progress_completed = Signal()

    def __init__(self, importer, import_sources, declared_source=None, preview_file=None) -> None:
        super().__init__()
        self.importer = importer
        self.import_sources = import_sources
        self.declared_source = declared_source
        self.preview_file = preview_file

    def _check_preview_file(self):
        if self.preview_file is None:
            return
        from fpdb_3_legacy.gui_import_origin import file_stamp

        path, stamp = self.preview_file
        try:
            unchanged = file_stamp(path) == stamp
        except (OSError, ValueError, OverflowError):
            unchanged = False
        if not unchanged:
            raise ValueError("The selected file changed. Preview it again before importing.")

    def run(self) -> None:
        try:
            self._check_preview_file()
            self.importer.clearFileList()
            for import_dir, site in self.import_sources:
                if self.preview_file is not None and import_dir == self.preview_file[0]:
                    declaration = self.declared_source[1] if self.declared_source else None
                    if not self.importer.addImportFile(
                        import_dir, site=site, source_declaration=declaration,
                        expected_source_digest=self.preview_file[1][-1],
                    ):
                        raise ValueError("Could not queue the previewed hand-history file")
                elif self.declared_source and import_dir == self.declared_source[0]:
                    if not self.importer.addImportFile(import_dir, site=site, source_declaration=self.declared_source[1]):
                        raise ValueError("Could not queue the declared hand-history file")
                else:
                    self.importer.addBulkImportImportFileOrDir(import_dir, site=site)
            # os.walk swallows a refused listing, so a folder macOS keeps fpdb
            # out of looks empty (#662). Name those apart from empty ones.
            unreadable = [src for src, _ in self.import_sources if _cannot_list(src)]
            if unreadable:
                log.warning("Bulk import cannot list these folders (permission denied): %s", unreadable)

            # Number of importable files actually discovered in the selected
            # sources. When this is 0 the directories were empty (or only held
            # ignored files such as archives), which otherwise looks exactly
            # like a broken importer to the user.
            file_count = len(getattr(self.importer, "filelist", {}) or {})
            if file_count == 0:
                log.warning(
                    "Bulk import found no importable files in the selected sources: %s",
                    [src for src, _ in self.import_sources],
                )

            # Configure progress callbacks
            self.importer.set_progress_callbacks(
                start_cb=self.progress_started.emit,
                update_cb=self.progress_updated.emit,
                end_cb=self.progress_completed.emit,
            )

            # Run the actual import
            self._check_preview_file()
            res = self.importer.runImport()
            self.finished.emit((file_count, res, unreadable))
        except Exception as e:  # intentional broad catch: Qt worker thread surfaces any failure via the error signal
            log.exception("Bulk import background thread failed")
            self.error.emit(str(e))


class GuiBulkImport(QWidget):
    """Widget for bulk importing hand history files."""

    review_batch: ImportReviewBatch | None
    _bulk_lease: interlocks.ImportLockLease | None

    def load_clicked(self) -> None:
        """Handle load button click event by spawning a background thread."""
        if getattr(self, "_origin_preview_required", False):
            from fpdb_3_legacy.gui_import_origin import file_stamp

            try:
                current = self._origin_preview_stamp == file_stamp(self.importDir.text())
            except (OSError, ValueError, OverflowError):
                current = False
            if not current or not self._single_preview_file():
                QMessageBox.warning(self, _("Bulk Import"), _("Preview the selected file again before importing."))
                return
        if self.declare_native.isChecked() and not self._valid_declared_file():
            QMessageBox.warning(
                self, _("Bulk Import"),
                _("Select one history file and a native room. Unselect configured directories first."),
            )
            return
        # Does the lock acquisition need to be more sophisticated for multiple dirs?
        # (see comment above about what to do if pipe already open)
        if self.settings["global_lock"].acquire(
            wait=False,
            source="GuiBulkImport",
        ):  # returns false immediately if lock not acquired
            self._bulk_lease = interlocks.ImportLockLease(self.settings["global_lock"])
            try:
                started = self._start_bulk_import()
            except Exception:
                # No worker owns the lock if setup or start failed.
                self._bulk_lease.release()
                raise
            if not started:
                self._bulk_lease.release()
                QMessageBox.information(
                    self,
                    _("Bulk Import"),
                    _("Select at least one configured directory, or choose a folder to import."),
                )
        else:
            log.warning("bulk import aborted - global lock not available")

    def _valid_declared_file(self) -> bool:
        root = self.import_tree.invisibleRootItem()
        return (Path(self.importDir.text()).is_file() and bool(self.declared_room.currentData())
                and all(root.child(i).checkState(0) != Qt.CheckState.Checked for i in range(root.childCount())))

    def _single_preview_file(self):
        root = self.import_tree.invisibleRootItem()
        return (Path(self.importDir.text()).is_file()
                and all(root.child(i).checkState(0) != Qt.CheckState.Checked for i in range(root.childCount())))

    def _preview_origin_clicked(self):
        from fpdb_3_legacy.gui_import_origin import ImportOriginDialog

        if not self._single_preview_file():
            QMessageBox.information(self, _("Bulk Import"), _("Select one history file and unselect configured directories first."))
            return
        dialog = ImportOriginDialog(self.importDir.text(), self.config, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        declaration = dialog.declaration
        self.declare_native.setChecked(declaration is not None)
        if declaration is not None:
            self.declared_room.setCurrentIndex(self.declared_room.findData(declaration.room))
        else:
            self.declared_room.setCurrentIndex(0)
        self._origin_preview_required = True
        self._origin_preview_stamp = dialog.stamp

    def _invalidate_origin_preview(self, *_):
        if getattr(self, "_origin_preview_required", False):
            self._origin_preview_stamp = None

    def _start_bulk_import(self) -> bool:
        import_sources = []
        root = self.import_tree.invisibleRootItem()
        for i in range(root.childCount()):
            item = root.child(i)
            if item.checkState(0) == Qt.CheckState.Checked:
                site_name = item.text(0).removesuffix(" (Tourney)")
                path = item.text(1)  # Path is in the second column
                import_sources.append((path, site_name))

        custom_dir = self.importDir.text()
        if not self.declare_native.isChecked() and not getattr(self, "_origin_preview_required", False):
            custom_dir = custom_dir.strip()
        if custom_dir and custom_dir != Configuration.MISSING_DEFAULT_PATH:
            import_sources.append((custom_dir, "auto"))

        if not import_sources:
            log.warning("No import directories selected.")
            return False

        self.review_batch = ImportReviewBatch()
        self.importer.review_batch = self.review_batch
        self.review_button.setVisible(False)
        debugger = getattr(self.main_window, "parser_debugger", None)
        if debugger is not None:
            try:
                debugger.clear_review_batch()
            except RuntimeError:  # deleted Qt window
                pass

        self.load_button.setEnabled(False)
        self.load_button.setText(_("Importing..."))
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)

        self.importer.setHandsInDB(self.n_hands_in_db)
        self.importer.setMode("bulk")
        # Equity workers ahead of the import (#443), as the command line does.
        self.importer.setThreads(-1)
        self.importer.setCallHud(False)
        self._apply_move_settings()

        self.starttime = time()

        # Create progress dialog on Main Thread (safe for UI)
        self.progress_dialog = Importer.ImportProgressDialog(0, self)
        self.progress_dialog.resize(500, 200)

        # Create and start worker thread to do import off UI thread
        declared_source = None
        if self.declare_native.isChecked():
            declared_source = (
                custom_dir, SourceDeclaration(self.declared_room.currentData(), SourceKind.NATIVE)
            )
        preview_file = None
        if getattr(self, "_origin_preview_required", False):
            preview_file = (self.importDir.text(), self._origin_preview_stamp)
        self.import_thread = BulkImportThread(self.importer, import_sources, declared_source, preview_file)
        self._bulk_relay = _BulkResultRelay(self, self._bulk_lease)
        self.import_thread.finished.connect(self._bulk_relay.finished, Qt.ConnectionType.QueuedConnection)
        self.import_thread.error.connect(self._bulk_relay.error, Qt.ConnectionType.QueuedConnection)

        # Connect thread-safe progress signals to Main Thread slots
        self.import_thread.progress_started.connect(self.on_progress_started)
        self.import_thread.progress_updated.connect(self.on_progress_updated)
        self.import_thread.progress_completed.connect(self.on_progress_completed)

        self.import_thread.start()
        return True

    def on_progress_started(self, total: int) -> None:
        """Initialize and show progress dialog on the main thread."""
        self.progress_dialog.total = total
        if hasattr(self.progress_dialog, "pbar"):
            self.progress_dialog.pbar.setRange(0, total)
        self.progress_dialog.show()

    def on_progress_updated(self, filename: str, handcount: str) -> None:
        """Update progress dialog display on the main thread."""
        self.progress_dialog.progress_update(filename, handcount)

    def on_progress_completed(self) -> None:
        """Close progress dialog on the main thread."""
        self.progress_dialog.accept()

    def import_finished(self, payload: tuple) -> None:
        """Handle successful import completion in background thread."""
        if getattr(self, "_origin_preview_required", False):
            self._reset_native_declaration()
        file_count, results, unreadable = payload
        stored, dups, partial, skipped, errs, ttime = results
        elapsed = time() - self.starttime
        if elapsed == 0:
            elapsed = 1

        completion_message = (
            f"Bulk import done: Files: {file_count}, Stored: {stored}, Duplicates: {dups}, "
            f"Partial: {partial}, Skipped: {skipped}, Errors: {errs}, "
            f"Time: {elapsed:.2f} seconds, Stored/second: {stored / elapsed:.0f}"
        )
        log.info(completion_message)
        # PHH files (#381) say more than the totals: what was unsupported, what malformed.
        phh = self.importer.phh_summary()
        self.importer.review_batch = None
        batch = getattr(self, "review_batch", None)
        count = len(batch.items()) if batch else 0
        self.review_button.setText(_("Review errors ({count} entries)").format(count=count))
        self.review_button.setVisible(count > 0)

        self.importer.clearFileList()
        if self._bulk_lease is not None:
            self._bulk_lease.release()

        self.load_button.setEnabled(True)
        self.load_button.setText(_("Bulk Import"))
        self.progress_bar.setVisible(False)

        # Always give the user explicit feedback. Without this, a run that finds
        # no importable files (empty history folders, archives only, etc.) looks
        # identical to a broken importer.
        if unreadable:
            # Same words as the site preferences use for the same refusal (#661).
            QMessageBox.warning(
                self,
                _("Folder access needed"),
                _(
                    "macOS does not let fpdb read this folder:\n%s\n\n"
                    "Allow the app that launches fpdb (your terminal, or fpdb itself) in System Settings > "
                    "Privacy & Security > Full Disk Access, then restart fpdb. Until then, its hands cannot be imported."
                )
                % "\n".join(unreadable),
            )
        if file_count == 0 and unreadable:
            pass  # the folders are out of reach, not empty: said above
        elif file_count == 0:
            QMessageBox.warning(
                self,
                _("Bulk Import"),
                _(
                    "No importable hand-history files were found in the selected "
                    "directories.\n\nCheck that the configured paths contain hand "
                    "histories (plain text files), not just archives or exports.",
                ),
            )
        else:
            message = _(
                "Import complete.\n\n"
                "Files processed: {files}\n"
                "Stored: {stored}\n"
                "Duplicates: {dups}\n"
                "Partial: {partial}\n"
                "Skipped: {skipped}\n"
                "Errors: {errs}\n"
                "Time: {elapsed}s",
            ).format(
                files=format_number(file_count, 0),
                stored=format_number(stored, 0),
                dups=format_number(dups, 0),
                partial=format_number(partial, 0),
                skipped=format_number(skipped, 0),
                errs=format_number(errs, 0),
                elapsed=format_number(elapsed),
            ) + (self._phh_lines(phh) if phh is not None else "")
            if count:
                box = QMessageBox(QMessageBox.Icon.Information, _("Bulk Import"), message, parent=self)
                review = box.addButton(_("Review errors"), QMessageBox.ButtonRole.ActionRole)
                box.addButton(QMessageBox.StandardButton.Ok)
                box.exec()
                if box.clickedButton() is review:
                    self.review_errors()
            else:
                QMessageBox.information(
                    self,
                    _("Bulk Import"),
                    message,
                )

        main_window = getattr(self, "main_window", None) or self.parent()
        if main_window is not None and hasattr(main_window, "refresh_after_import"):
            main_window.refresh_after_import(data_changed=stored > 0)

    @staticmethod
    def _phh_lines(phh) -> str:
        """The PHH part of the completion message: the counts the totals fold together."""
        lines = "\n\n" + _(
            "PHH hands found: {found}\n"
            "Imported: {imported}\n"
            "Duplicates: {dups}\n"
            "Partial (history stops early): {partial}\n"
            "Unsupported variants: {unsupported}\n"
            "Malformed: {malformed}\n"
            "PHH import time: {seconds}s",
        ).format(
            found=format_number(phh.discovered, 0),
            imported=format_number(phh.imported, 0),
            dups=format_number(phh.duplicates, 0),
            partial=format_number(phh.partial, 0),
            unsupported=format_number(phh.unsupported, 0),
            malformed=format_number(phh.malformed, 0),
            seconds=format_number(phh.seconds),
        )
        if phh.internal:
            # Not the source's fault, so not among the malformed: the log has the details (#1536).
            lines += "\n" + _("Failed in fpdb or its database (see the log): {count}").format(
                count=format_number(phh.internal, 0)
            )
        return lines

    def import_error(self, error_msg: str) -> None:
        """Handle error from background import thread."""
        if getattr(self, "_origin_preview_required", False):
            self._reset_native_declaration()
        log.error(f"Bulk import background thread failed: {error_msg}")
        self.importer.review_batch = None
        self.review_batch = None
        self.review_button.setVisible(False)
        if hasattr(self, "progress_dialog"):
            self.progress_dialog.reject()
        self.importer.clearFileList()
        if self._bulk_lease is not None:
            self._bulk_lease.release()

        self.load_button.setEnabled(True)
        self.load_button.setText(_("Bulk Import"))
        self.progress_bar.setVisible(False)
        QMessageBox.warning(self, _("Bulk Import Error"), error_msg)

    def get_vbox(self) -> QVBoxLayout:
        """Return the main widget container."""
        return self.main_layout

    def review_errors(self) -> None:
        batch = getattr(self, "review_batch", None)
        window = self.main_window
        if not batch or not window or not hasattr(window, "show_parser_debugger"):
            return
        window.show_parser_debugger()
        dialog = getattr(window, "parser_debugger", None)
        if dialog is not None:
            directories = tuple(
                Path(self.importer.settings[key])
                for key in ("moveFailedFilesDir", "moveImportedFilesDir")
                if self.importer.settings.get(key)
            )
            dialog.show_review_batch(batch, directories)

    def _failed_import_paths(self) -> list[Path]:
        """Return paths for files with incomplete imports, including relocated files."""
        paths = []
        for original, result in getattr(self.importer, "file_results", {}).items():
            errors = getattr(result, "errors", 0)
            incomplete = errors or getattr(result, "partial", 0) or getattr(result, "skipped", 0)
            if not incomplete:
                continue

            source = Path(original)
            if source.is_file():
                paths.append(source)
                continue

            # Partial/skipped imports are counted as incomplete for debugging,
            # but the importer relocates them with successful files unless it
            # recorded an actual error.
            failed = bool(errors)
            enabled_key, directory_key = (
                ("movefailedfiles", "moveFailedFilesDir") if failed else ("moveimportedfiles", "moveImportedFilesDir")
            )
            directory = self.importer.settings.get(directory_key)
            if self.importer.settings.get(enabled_key) and directory:
                relocated = Path(directory) / source.name
                if relocated.is_file():
                    paths.append(relocated)
        return paths

    def __init__(self, settings: Any, config: Any, sql: Any = None, parent: Any = None) -> None:
        """Initialize the bulk import widget."""
        QWidget.__init__(self, parent)
        # Keep an explicit handle on the main window: once this widget is added to
        # the tab notebook, Qt reparents it, so self.parent() no longer returns it.
        self.main_window = parent
        self._bulk_lease = None
        self.review_batch = None
        self.settings = settings
        self.config = config

        self.importer = Importer.Importer(self, self.settings, config, sql, self)

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)

        # Configured import directories
        self.import_tree = QTreeWidget()
        self.import_tree.setColumnCount(2)
        self.import_tree.setHeaderLabels([_("Site"), _("Path")])
        self.import_tree.setColumnWidth(0, 200)
        # A click anywhere on a row picks it (#662). The check box alone was the
        # only way in, and dark themes draw an unchecked one dark on dark: the
        # row highlighted, looked picked, and was left out of the import.
        self.import_tree.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)

        # The project icons directory is located at the root of the project (parent of fpdb_3_legacy)
        icons_dir = Path(__file__).parent.parent / "icons"

        for site_name, site in self.config.supported_sites.items():
            if site.enabled:
                icon_path = icons_dir / f"{site_name.lower()}.png"
                icon = QIcon(str(icon_path)) if icon_path.exists() else QIcon()

                if site.HH_path and site.HH_path not in ["", "0"]:
                    self._add_import_row(site_name, site.HH_path, icon)

                if site.TS_path and site.TS_path not in ["", "0"]:
                    self._add_import_row(f"{site_name} (Tourney)", site.TS_path, icon)

        self.import_tree.itemSelectionChanged.connect(self._check_selected_rows)

        self.main_layout.addWidget(QLabel(_("Configured Import Directories:")))
        self.main_layout.addWidget(self.import_tree)
        self.room_policy_notice = QLabel(
            _(
                "GGPoker prohibits third-party import or conversion from tables or PokerCraft. "
                "Closing the client does not grant permission. CoinPoker supports personal study "
                "subject to its rules. Neither room supports the fpdb HUD or Auto Import."
            )
        )
        self.room_policy_notice.setWordWrap(True)
        self.main_layout.addWidget(self.room_policy_notice)

        # Custom import directory
        custom_dir_layout = QHBoxLayout()
        default_dir = self.settings.get("bulkImport-defaultPath", "")
        if default_dir == Configuration.MISSING_DEFAULT_PATH:
            default_dir = ""
        self.importDir = QLineEdit(default_dir)
        custom_dir_layout.addWidget(self.importDir)
        self.chooseButton = QPushButton(_("Browse..."))

        browse_icon_path = icons_dir / "16x16" / "cil-folder-open.png"
        self.chooseButton.setIcon(QIcon(str(browse_icon_path)) if browse_icon_path.exists() else QIcon())
        self.chooseButton.clicked.connect(self.browseClicked)
        custom_dir_layout.addWidget(self.chooseButton)
        self.choose_file_button = QPushButton(_("Choose file..."))
        self.choose_file_button.clicked.connect(self.browse_file_clicked)
        custom_dir_layout.addWidget(self.choose_file_button)
        self.main_layout.addLayout(custom_dir_layout)

        declaration_layout = QHBoxLayout()
        self.declare_native = QCheckBox(_("I confirm this file is native to"))
        self.declared_room = QComboBox()
        self.declared_room.addItem(_("Select a room"), None)
        for room in sorted(native_room_names(self.config)):
            self.declared_room.addItem(room, room)
        self.declared_room.setEnabled(False)
        self.declare_native.toggled.connect(self.declared_room.setEnabled)
        self.declare_native.toggled.connect(self._invalidate_origin_preview)
        self.declared_room.currentIndexChanged.connect(self._invalidate_origin_preview)
        self.importDir.textChanged.connect(self._reset_native_declaration)
        declaration_layout.addWidget(self.declare_native)
        declaration_layout.addWidget(self.declared_room)
        self.preview_origin_button = QPushButton(_("Preview import origin…"))
        self.preview_origin_button.clicked.connect(self._preview_origin_clicked)
        declaration_layout.addWidget(self.preview_origin_button)
        self.main_layout.addLayout(declaration_layout)

        # Optional: relocate files once processed (backend in Importer).
        self.moveImportedCheck, self.moveImportedDir = self._build_move_row(
            _("Move imported files to:"),
            checked=bool(self.settings.get("moveimportedfiles")),
            directory=self.settings.get("moveImportedFilesDir", ""),
        )
        self.moveFailedCheck, self.moveFailedDir = self._build_move_row(
            _("Move failed files to:"),
            checked=bool(self.settings.get("movefailedfiles")),
            directory=self.settings.get("moveFailedFilesDir", ""),
        )

        self.load_button = QPushButton(_("Bulk Import"))

        download_icon_path = icons_dir / "16x16" / "cil-cloud-download.png"
        self.load_button.setIcon(QIcon(str(download_icon_path)) if download_icon_path.exists() else QIcon())
        self.load_button.clicked.connect(self.load_clicked)
        self.main_layout.addWidget(self.load_button)
        self.review_button = QPushButton(_("Review errors"))
        self.review_button.setVisible(False)
        self.review_button.clicked.connect(self.review_errors)
        self.main_layout.addWidget(self.review_button)

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        self.main_layout.addWidget(self.progress_bar)

        #    see how many hands are in the db and adjust accordingly
        tcursor = self.importer.database.cursor
        tcursor.execute("Select count(1) from Hands")
        row = tcursor.fetchone()
        tcursor.close()
        self.importer.database.rollback()
        self.n_hands_in_db = row[0]

    def _add_import_row(self, label: str, path: str, icon: QIcon) -> None:
        """Add a configured directory to the tree, unpicked.

        The check box only shows the row's state: the selection sets it (see
        _check_selected_rows), so the item is not user-checkable, or a click on
        the box would toggle it a second time.
        """
        item = QTreeWidgetItem(self.import_tree, [label, path])
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Unchecked)
        item.setIcon(0, icon)

    def _check_selected_rows(self) -> None:
        """Tick exactly the selected rows: they are the ones load_clicked imports."""
        root = self.import_tree.invisibleRootItem()
        for i in range(root.childCount()):
            item = root.child(i)
            item.setCheckState(0, Qt.CheckState.Checked if item.isSelected() else Qt.CheckState.Unchecked)

    def browseClicked(self) -> None:
        """Handle browse button click to select import directory."""
        newdir = QFileDialog.getExistingDirectory(
            self,
            _("Please choose the path that you want to Auto Import"),
            self.importDir.text(),
        )
        if newdir:
            self.importDir.setText(newdir)

    def browse_file_clicked(self) -> None:
        """Select a single history for an explicit source declaration."""
        filename, _filter = QFileDialog.getOpenFileName(self, _("Choose a hand-history file"), self.importDir.text())
        if filename:
            self.importDir.setText(filename)

    def _reset_native_declaration(self, _text: str = "") -> None:
        """A changed path needs a fresh confirmation for that file."""
        self.declare_native.setChecked(False)
        self.declared_room.setCurrentIndex(0)
        self._origin_preview_required = False
        self._origin_preview_stamp = None

    def _build_move_row(self, label: str, *, checked: bool, directory: str) -> tuple[QCheckBox, QLineEdit]:
        """Build a "move files to <dir>" row (checkbox + path field + Browse) and add it.

        Returns the checkbox and line edit so load_clicked can read them.
        """
        row = QHBoxLayout()
        checkbox = QCheckBox(label)
        checkbox.setChecked(checked)
        row.addWidget(checkbox)
        line_edit = QLineEdit(directory)
        row.addWidget(line_edit)
        browse = QPushButton(_("Browse..."))
        browse.clicked.connect(lambda: self._browse_into(line_edit))
        row.addWidget(browse)
        self.main_layout.addLayout(row)
        return checkbox, line_edit

    def _browse_into(self, line_edit: QLineEdit) -> None:
        """Open a directory chooser and write the result into ``line_edit``."""
        newdir = QFileDialog.getExistingDirectory(self, _("Choose a destination directory"), line_edit.text())
        if newdir:
            line_edit.setText(newdir)

    def _apply_move_settings(self) -> None:
        """Push the move-files widget state into the importer before running an import."""
        self.importer.setMoveImportedFiles(self.moveImportedCheck.isChecked(), self.moveImportedDir.text())
        self.importer.setMoveFailedFiles(self.moveFailedCheck.isChecked(), self.moveFailedDir.text())

    def shutdown_workers(self) -> None:
        """Wait for a running import before this tab is destroyed (#347).

        A widget removed from the tab notebook gets no ``closeEvent``, so this
        is the only place a closing Bulk Import tab can notice that its worker
        is still going. The wait is bounded, for the same reason the rest of
        the application bounds its stops: it runs on the UI thread, and one
        against an unresponsive database would freeze the window rather than
        close the tab. An overrunning import is left to finish on its own.
        """
        thread = getattr(self, "import_thread", None)
        self.review_batch = None
        if thread is None or not thread.isRunning():
            self.importer.review_batch = None
            if (lease := getattr(self, "_bulk_lease", None)) is not None:
                lease.release()
            return
        if thread.wait(STOP_WAIT_MS):
            self.importer.review_batch = None
            if (lease := getattr(self, "_bulk_lease", None)) is not None:
                lease.release()
            return
        # It outlives the tab, so the cleanup has to as well. import_finished
        # and import_error are the only paths that release the global lock, and
        # they are slots of a widget about to be deleted; a lock held past this
        # tab blocks every later import until the application is restarted
        # (#347). They are disconnected first, so exactly one path releases it.
        log.warning("Bulk Import tab closed while an import was still running; adopting it to clean up after.")
        relay = self._bulk_relay
        relay.enabled = False  # Disconnection does not cancel already queued Qt deliveries.
        for signal, slot in ((thread.finished, relay.finished), (thread.error, relay.error)):
            with suppress(RuntimeError, TypeError):
                signal.disconnect(slot)
        Importer.adopt_orphaned_import(thread, self._detached_cleanup())

    def _detached_cleanup(self):
        """What an overrunning import still owes, with no widget left in it."""
        importer = self.importer
        lease = self._bulk_lease

        def _cleanup() -> None:
            with suppress(Exception):
                importer.review_batch = None
                importer.clearFileList()
            try:
                importer.close()
            finally:
                with suppress(Exception):
                    if lease is not None:
                        lease.release()

        return _cleanup

    def close_owned_database(self) -> None:
        """Give back the connections this tab's importer opened (#282, #347).

        An importer holds one connection for itself and one per writer thread,
        and every open of this tab builds a new one. ``close_tab`` calls this
        after :meth:`shutdown_workers`, so an import has had its chance to
        finish; one that overran still holds the importer, and closing
        underneath it would hand it a dead handle, so it keeps what it holds.
        """
        importer = getattr(self, "importer", None)
        if importer is None:
            return
        thread = getattr(self, "import_thread", None)
        if thread is not None and thread.isRunning():
            log.warning("Bulk Import: an import is still running; its database connections stay open.")
            return
        importer.close()


def _compare_regression_sidecars(filename: str, importer, *, quiet: bool) -> int:
    """Compare each imported file with its THP sidecars; return the mismatch count."""
    paths = [Path(filename)]
    if paths[0].is_dir():
        paths = [p for p in paths[0].rglob("*") if p.suffix.lower() in {".txt", ".xml"}]
    mismatches = 0
    for path in paths:
        try:
            report = compare_importer_sidecars(path, importer)
        except (OSError, ValueError) as exc:
            # An unreadable sidecar is a problem with that file, not a reason to
            # abandon the rest of the comparison.
            mismatches += 1
            log.warning("Regression compare %s: could not read sidecars: %s", path, exc)
            continue
        mismatches += len(report.issues)
        if not quiet and report.compared:
            status = "ok" if report.passed else f"{len(report.issues)} mismatch(es)"
            print(f"Regression compare {path}: {status}")
    return mismatches


def _write_regression_sidecars(filename: str, importer, *, overwrite: bool) -> list[Path]:
    """Write sidecars from the single hand retained by this importer run."""
    path = Path(filename)
    hhc = importer.getCachedHHC(str(path)) or importer.getCachedHHC()
    hands = hhc.getProcessedHands() if hhc is not None else []
    return write_hand_sidecars(path, hands, overwrite=overwrite)


def _validate_cli_args(args, parser, config=None) -> int | None:
    """Validate headless-import options before touching the database."""
    if not args.xtables:
        # Interactive GUI mode is launched by fpdb.pyw; there is nothing to do
        # when this module is run directly without the CLI flag.
        parser.print_help()
        return 0
    if not args.filename:
        log.error("CLI bulk import (-x) requires -f <file|dir>")
        return 2
    if not os.path.exists(args.filename):
        log.error("Import path does not exist: %s", args.filename)
        return 2
    if args.declare_native_room:
        if args.declare_native_room not in native_room_names(config):
            log.error("Unsupported declared native room")
            return 2
    recovery_profile = getattr(args, "recovery_profile", None)
    source_namespace = getattr(args, "source_namespace", None)
    if recovery_profile or source_namespace:
        from fpdb_3_legacy.import_recovery_journal import _TOKEN

        if (not recovery_profile or not Path(recovery_profile).is_dir()
                or not source_namespace or not _TOKEN.fullmatch(source_namespace)
                or not args.declare_native_room):
            log.error("Recovery capture requires an existing profile, a valid namespace and a declared native room")
            return 2
    requirements = (
        (
            args.overwrite_regression_sidecars and not args.write_regression_sidecars,
            "--overwrite-regression-sidecars requires --write-regression-sidecars",
        ),
        (
            args.write_regression_sidecars and not args.accept_current_output_as_expected,
            "--write-regression-sidecars requires --accept-current-output-as-expected",
        ),
        (
            args.accept_current_output_as_expected and not args.write_regression_sidecars,
            "--accept-current-output-as-expected requires --write-regression-sidecars",
        ),
        (
            args.write_regression_sidecars and not Path(args.filename).is_file(),
            "--write-regression-sidecars requires one hand-history file, not a directory",
        ),
        (
            args.declare_native_room and not Path(args.filename).is_file(),
            "--declare-native-room requires one hand-history file, not a directory",
        ),
    )
    for invalid, message in requirements:
        if invalid:
            log.error(message)
            return 2
    return None


def _write_sidecars_after_import(args, importer, *, errs: int, partial: int, skipped: int) -> int:
    """Write reviewed expected values only after a clean import."""
    if not args.write_regression_sidecars:
        return 0
    if errs or partial or skipped:
        reason = f"import did not complete cleanly (partial={partial}, skipped={skipped}, errors={errs})"
        log.warning("Regression sidecars %s: %s", args.filename, reason)
        print(f"Regression sidecars {args.filename}: could not write: {reason}")
        return 1
    try:
        paths = _write_regression_sidecars(args.filename, importer, overwrite=args.overwrite_regression_sidecars)
    except (OSError, ValueError, AttributeError) as exc:
        log.warning("Regression sidecars %s: could not write expected values: %s", args.filename, exc)
        print(f"Regression sidecars {args.filename}: could not write: {exc}")
        return 1
    if not args.quiet:
        print("Regression sidecars written: " + ", ".join(str(path) for path in paths))
    return 0


def _queue_cli_import(importer, args) -> bool:
    if args.declare_native_room:
        declaration = SourceDeclaration(args.declare_native_room, SourceKind.NATIVE,
                                        id_namespace=getattr(args, "source_namespace", None))
        return importer.addImportFile(args.filename, site=args.site, source_declaration=declaration)
    importer.addBulkImportImportFileOrDir(args.filename, site=args.site)
    return True


def _configure_recovery(importer, args):
    if args.recovery_profile:
        importer.enable_recovery_journal(args.recovery_profile)


def main(argv=None) -> int:
    """CLI entry point for headless bulk import.

    This restores the command-line entry point required by the TestHandsPlayers
    (THP) regression workflow (GitHub issue #106). Example:

        ./GuiBulkImport.py -x -C HUD_config.test.xml -c PokerStars -f hands.txt

    Returns a process exit code: 0 on success, 1 if the import reported
    errors, 2 on a usage/argument problem.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="GuiBulkImport.py",
        description="FPDB bulk hand-history importer.",
    )
    parser.add_argument("-x", "--xtables", action="store_true", help="run a headless (no-GUI) bulk import")
    parser.add_argument("-c", "--site", default="auto", help="site name for the files (default: auto-detect)")
    parser.add_argument("-f", "--file", dest="filename", help="hand-history file or directory to import")
    parser.add_argument("-C", "--config", dest="config", help="path to the HUD config XML file")
    parser.add_argument(
        "--declare-native-room",
        metavar="ROOM",
        help="explicitly declare the native room for this single file",
    )
    parser.add_argument("--recovery-profile", type=Path, help="opt in to failure metadata in this private profile directory")
    parser.add_argument("--source-namespace", help="independently verified ID namespace for recovery capture")
    parser.add_argument(
        "--recreate-tables",
        action="store_true",
        help="drop and recreate all DB tables before importing (THP clean slate)",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="only print the final summary line")
    parser.add_argument(
        "--provenance-json",
        action="store_true",
        help="also print a versioned JSON summary of recorded source decisions",
    )
    parser.add_argument(
        "--compare-regression",
        action="store_true",
        help="compare imported hands with adjacent .hands/.hp/.gt THP sidecar files",
    )
    parser.add_argument(
        "--write-regression-sidecars",
        action="store_true",
        help="write .hands/.hp/.gt from this import's single parsed hand",
    )
    parser.add_argument(
        "--accept-current-output-as-expected",
        action="store_true",
        help="confirm that you independently reviewed this parser output before saving it as a baseline",
    )
    parser.add_argument(
        "--overwrite-regression-sidecars",
        action="store_true",
        help="allow --write-regression-sidecars to replace existing expected values",
    )
    args = parser.parse_args(argv)

    Configuration.set_logfile("fpdb-log.txt")
    config = Configuration.Config(file=args.config) if args.config else Configuration.Config()

    validation_error = _validate_cli_args(args, parser, config)
    if validation_error is not None:
        return validation_error

    settings = {"os": "windows" if os.name == "nt" else "linuxmac"}
    settings.update(config.get_db_parameters())
    settings.update(config.get_import_parameters())
    settings.update(config.get_default_paths())
    lock = interlocks.InterProcessLock(name="fpdb_global_lock")
    settings["global_lock"] = lock
    settings["cl_options"] = ".".join(sys.argv[1:])

    try:
        acquired = lock.acquire(wait=False, source="Bulk import CLI")
    except interlocks.LockUndeterminedError:
        log.exception("Could not check the global import lock")
        return 1
    if not acquired:
        log.error("Bulk import aborted: global lock not available")
        return 1

    importer = None
    try:
        if args.recreate_tables:
            Database.Database(config).recreate_tables()
            if not args.quiet:
                print("Database tables recreated.")

        importer = Importer.Importer(caller=None, settings=settings, config=config)
        _configure_recovery(importer, args)
        importer.setThreads(-1)
        importer.setCallHud(False)
        if args.compare_regression or args.write_regression_sidecars:
            # The comparison reads the parsed hands back off the converter, which the
            # importer only keeps when this is on; without it the flag crashed.
            importer.setFakeCacheHHC(True)
        if not _queue_cli_import(importer, args):
            log.error("Could not queue the declared hand-history file")
            return 2

        starttime = time()
        (stored, dups, partial, skipped, errs, _ttime) = importer.runImport()
        elapsed = (time() - starttime) or 1

        phh = importer.phh_summary()
        comparison_errors = 0
        sidecar_write_errors = 0
        sidecar_write_errors = _write_sidecars_after_import(args, importer, errs=errs, partial=partial, skipped=skipped)
        if args.compare_regression:
            comparison_errors = _compare_regression_sidecars(args.filename, importer, quiet=args.quiet)

        importer.clearFileList()

        print(
            f"Bulk import done: Stored: {format_number(stored, 0)}, "
            f"Duplicates: {format_number(dups, 0)}, Partial: {format_number(partial, 0)}, "
            f"Skipped: {format_number(skipped, 0)}, Errors: {format_number(errs, 0)}, "
            f"Regression mismatches: {format_number(comparison_errors, 0)}, "
            f"Sidecar write errors: {format_number(sidecar_write_errors, 0)}, "
            f"Time: {format_number(elapsed, 3)}s, Stored/second: {format_number(stored / elapsed, 0)}",
        )
        _print_phh_summary(phh, quiet=args.quiet)
        _print_provenance_json(importer, enabled=args.provenance_json)
        return 0 if errs == 0 and comparison_errors == 0 and sidecar_write_errors == 0 else 1

    finally:
        try:
            if importer is not None:
                importer.close()
        finally:
            lock.release()


def _print_provenance_json(importer, *, enabled: bool) -> None:
    if enabled:
        import json

        print(json.dumps({"hand_provenance": importer.provenance_report()}, sort_keys=True))


def _print_phh_summary(phh, *, quiet: bool) -> None:
    """PHH files (#381): found, imported, duplicates, unsupported, malformed -- and why."""
    if phh is None:
        return
    print(phh.summary())
    if not quiet:
        for error in phh.errors:
            print(f"  {error}")


if __name__ == "__main__":
    sys.exit(main())
